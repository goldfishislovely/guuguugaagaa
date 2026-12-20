"""Background asyncio Live controller bridging AudioEngine, WakeWord, LocalTTS, Ollama, and WindowsExecutor."""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import io
import re
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from PIL import Image

from ..live.agent import diff_box
from ..live.gemini import GeminiLiveBackend
from ..live.openai import OpenAIRealtimeBackend
from ..types import Frame, ToolSpec
from .assistant_tools import MemoryStore, ReminderManager
from .audio_io import AudioEngine, IN_RATE
from .executor import KillSwitchMonitor, WindowsExecutor, capture_frame_fast
from .hybrid_agent import ContinuousLocalDictation, GeminiHybridAgent
from .instant_commands import match_instant_command
from .local_fallback import OllamaLocalAgent, listen_once_offline_sapi
from .local_tts import LocalTTSEngine, generate_wake_chime
from .perception import format_element_manifest
from .permissions import PermissionManager
from .niche_intel import NicheIntelEngine
from .settings import AppSettings, SecretsStore, build_system_prompt
from .wake_word import WakeWordListener
from .workflows import AuditLog, WorkflowStore


def _normalize_utterance(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9 ]+", "", (text or "").lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def _is_duplicate_utterance(candidate_prefix: str, previous_full: str) -> bool:
    """Detect verbatim or near-verbatim post-tool echo/repeat from Gemini Live."""
    cand = _normalize_utterance(candidate_prefix)
    prev = _normalize_utterance(previous_full)
    if len(cand) < 8 or len(prev) < 8:
        return False
    if len(cand) >= 10 and prev.startswith(cand[: min(len(cand), 16)]):
        return True
    if cand.startswith(prev[: min(len(prev), 16)]):
        return True
    window = prev[: max(len(cand), 20)]
    return difflib.SequenceMatcher(None, cand, window).ratio() >= 0.78

WINDOWS_TOOLS: list[ToolSpec] = [
    ToolSpec(
        "click_element",
        "Click a numbered Set-of-Mark UI element badge [id] accurately. Prefer this over raw click(x, y) when visible.",
        {
            "type": "object",
            "properties": {
                "id": {"type": "integer", "description": "Numbered badge ID [1..48]."},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "clicks": {"type": "integer", "minimum": 1, "maximum": 3},
            },
            "required": ["id"],
        },
    ),
    ToolSpec(
        "type_into",
        "Click a numbered UI element [id], optionally clear it, and type text.",
        {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "text": {"type": "string"},
                "press_enter": {"type": "boolean"},
                "clear_first": {"type": "boolean"},
            },
            "required": ["id", "text"],
        },
    ),
    ToolSpec(
        "action_block",
        "Execute 1 to 12 deterministic sequential tool steps. Stops on first error.",
        {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 12,
                    "items": {
                        "type": "object",
                        "properties": {
                            "tool": {"type": "string"},
                            "args": {"type": "object"},
                        },
                        "required": ["tool"],
                    },
                }
            },
            "required": ["steps"],
        },
    ),
    ToolSpec(
        "guide_highlight",
        "Draw a non-intrusive visual highlight ring or box at normalized (x, y) without moving the cursor.",
        {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "label": {"type": "string"},
                "kind": {"type": "string", "enum": ["circle", "box"]},
            },
            "required": ["x", "y", "label"],
        },
    ),
    ToolSpec(
        "save_workflow",
        "Save a reusable named multi-step workflow macro.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"tool": {"type": "string"}, "args": {"type": "object"}},
                        "required": ["tool"],
                    },
                },
            },
            "required": ["name", "steps"],
        },
    ),
    ToolSpec(
        "run_workflow",
        "Run a saved named workflow macro.",
        {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    ),
    ToolSpec(
        "list_workflows",
        "List all saved reusable desktop workflows.",
        {"type": "object", "properties": {}},
    ),
    ToolSpec(
        "click",
        "Click or double-click at normalized (x, y) coordinates from 0..1000 on the shared monitor.",
        {
            "type": "object",
            "properties": {
                "x": {"type": "number", "description": "Horizontal position 0..1000."},
                "y": {"type": "number", "description": "Vertical position 0..1000."},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "clicks": {"type": "integer", "minimum": 1, "maximum": 3},
            },
            "required": ["x", "y"],
        },
    ),
    ToolSpec(
        "move_mouse",
        "Smoothly glide the mouse cursor to normalized (x, y) coordinates (0..1000). Optional duration_s for deliberate speed.",
        {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "duration_s": {"type": "number", "minimum": 0.08, "maximum": 30.0},
            },
            "required": ["x", "y"],
        },
    ),
    ToolSpec(
        "move_in_shape",
        "Trace an aspect-ratio-true closed polygon (triangle, square, rectangle, diamond, pentagon, hexagon, octagon, polygon, star, zigzag) or smooth 120 Hz curve (circle, ellipse, figure8, infinity, spiral, heart, sine, lissajous, wander/dance) honoring exact duration_s.",
        {
            "type": "object",
            "properties": {
                "shape": {"type": "string", "description": "triangle, square, circle, star, figure8, spiral, heart, hexagon, pentagon, diamond, polygon, wander"},
                "duration_s": {"type": "number", "minimum": 0.5, "maximum": 120.0},
                "loops": {"type": "integer", "minimum": 1, "maximum": 30},
                "center_x": {"type": "number"},
                "center_y": {"type": "number"},
                "radius": {"type": "number", "description": "Size in 0..1000 relative to min screen dimension (default 240)."},
                "sides": {"type": "integer", "minimum": 3, "maximum": 24},
                "rotation_deg": {"type": "number"},
                "return_to_start": {"type": "boolean"},
            },
            "required": ["shape"],
        },
    ),
    ToolSpec(
        "glide_path",
        "Glide smoothly across 2..32 custom {x, y} normalized waypoints over duration_s. Set close_path=True to close polygons back to start.",
        {
            "type": "object",
            "properties": {
                "points": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 32,
                    "items": {
                        "type": "object",
                        "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                        "required": ["x", "y"],
                    },
                },
                "duration_s": {"type": "number", "minimum": 0.25, "maximum": 120.0},
                "close_path": {"type": "boolean"},
                "smooth_spline": {"type": "boolean"},
                "loops": {"type": "integer", "minimum": 1, "maximum": 30},
            },
            "required": ["points"],
        },
    ),
    ToolSpec(
        "drop_niche_fact",
        "Fetch a fresh live Hacker News (YC), arXiv CS, Wikipedia, or curated hyper-niche engineering/science fact.",
        {
            "type": "object",
            "properties": {
                "source": {"type": "string", "enum": ["auto", "hackernews", "arxiv", "wikipedia", "vault"]},
            },
        },
    ),
    ToolSpec(
        "open_last_fact_url",
        "Open the article URL of the most recent Hacker News / arXiv / Wikipedia fact dropped.",
        {"type": "object", "properties": {}},
    ),
    ToolSpec(
        "drag",
        "Drag mouse from (x1, y1) to (x2, y2) in normalized 0..1000 coordinates.",
        {
            "type": "object",
            "properties": {
                "x1": {"type": "number"},
                "y1": {"type": "number"},
                "x2": {"type": "number"},
                "y2": {"type": "number"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    ),
    ToolSpec(
        "scroll",
        "Scroll mouse wheel at (x, y). Negative delta_y scrolls down; positive delta_y scrolls up.",
        {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "delta_y": {"type": "integer"},
                "delta_x": {"type": "integer"},
            },
            "required": ["x", "y", "delta_y"],
        },
    ),
    ToolSpec(
        "type_text",
        "Type text into the currently focused Windows control.",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}, "press_enter": {"type": "boolean"}},
            "required": ["text"],
        },
    ),
    ToolSpec(
        "press_keys",
        "Press a key or hotkey combo like 'enter', 'esc', 'win', 'ctrl+c', 'alt+tab', 'ctrl+shift+esc'.",
        {
            "type": "object",
            "properties": {"keys": {"type": "string"}},
            "required": ["keys"],
        },
    ),
    ToolSpec(
        "open_app",
        "Launch a Windows application, executable, folder path, or URL.",
        {
            "type": "object",
            "properties": {"target": {"type": "string"}},
            "required": ["target"],
        },
    ),
    ToolSpec(
        "list_windows",
        "List visible Windows desktop windows with titles and process IDs.",
        {"type": "object", "properties": {}},
    ),
    ToolSpec(
        "focus_window",
        "Bring a visible window matching title substring to the foreground.",
        {
            "type": "object",
            "properties": {"title": {"type": "string"}},
            "required": ["title"],
        },
    ),
    ToolSpec(
        "get_ui_elements",
        "Inspect visible buttons, inputs, tabs, and menu items in the foreground window with normalized (x, y) coordinates.",
        {
            "type": "object",
            "properties": {"max_elements": {"type": "integer", "minimum": 1, "maximum": 120}},
        },
    ),
    ToolSpec(
        "run_shell",
        "Run a PowerShell or CMD command on Windows and return exit code, stdout, and stderr.",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "shell": {"type": "string", "enum": ["powershell", "cmd"]},
            },
            "required": ["command"],
        },
    ),
    ToolSpec(
        "system_status",
        "Inspect live CPU %, RAM usage, battery, disk free space, and active foreground window.",
        {"type": "object", "properties": {}},
    ),
    ToolSpec(
        "web_search",
        "Search the web via DuckDuckGo for live facts, weather, news, or documentation.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
    ),
    ToolSpec(
        "remember",
        "Save a persistent note or user preference across sessions.",
        {
            "type": "object",
            "properties": {"key": {"type": "string"}, "value": {"type": "string"}},
            "required": ["key", "value"],
        },
    ),
    ToolSpec(
        "recall",
        "Retrieve persistent saved notes matching an optional query.",
        {
            "type": "object",
            "properties": {"query": {"type": "string"}},
        },
    ),
    ToolSpec(
        "set_reminder",
        "Schedule a spoken reminder after `seconds` seconds.",
        {
            "type": "object",
            "properties": {"seconds": {"type": "number"}, "message": {"type": "string"}},
            "required": ["seconds", "message"],
        },
    ),
    ToolSpec(
        "clipboard_read",
        "Read current text from the Windows clipboard.",
        {"type": "object", "properties": {}},
    ),
    ToolSpec(
        "clipboard_write",
        "Copy text onto the Windows clipboard.",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    ),
    ToolSpec(
        "take_screenshot",
        "Capture and stream a fresh screenshot immediately.",
        {"type": "object", "properties": {}},
    ),
]


class LiveController:
    """Orchestrates Live Voice WebSocket, Wake Word, Local TTS, Ollama Fallback, and WindowsExecutor."""

    def __init__(
        self,
        settings: AppSettings,
        secrets: SecretsStore,
        *,
        on_state: Callable[[str], None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
        on_confirm: Callable[[str, str, str, str], None] | None = None,
        on_visual_action: Callable[[float, float, str], None] | None = None,
        on_cursor_trail: Callable[[float, float], None] | None = None,
        on_guide_action: Callable[[float, float, str, str], None] | None = None,
        on_som_updated: Callable[[list[Any], Any], None] | None = None,
        on_settings_sync: Callable[[AppSettings], None] | None = None,
        on_avatar_caption: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.secrets = secrets
        self.permissions = PermissionManager(settings)
        self.on_state = on_state or (lambda _s: None)
        self.on_log = on_log or (lambda _r, _t: None)
        self.on_confirm = on_confirm
        self.on_visual_action = on_visual_action
        self.on_cursor_trail = on_cursor_trail
        self.on_guide_action = on_guide_action
        self.on_som_updated = on_som_updated
        self.on_settings_sync = on_settings_sync
        self.on_avatar_caption = on_avatar_caption or (lambda _t: None)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

        self.audio = AudioEngine(
            on_mic_chunk=self._enqueue_mic_from_audio_thread,
            fx_profile=settings.voice_fx,
            fx_intensity=settings.voice_fx_intensity,
            input_device=settings.input_device,
            output_device=settings.output_device,
        )
        self.local_tts = LocalTTSEngine(settings, secrets)
        self.memory = MemoryStore(secrets.root)
        self.workflows = WorkflowStore(secrets.root)
        self.audit = AuditLog(secrets.root)
        self.niche_intel = NicheIntelEngine(secrets.root)
        self.reminders = ReminderManager(self._on_reminder_fired)
        self.kill_switch = KillSwitchMonitor(
            on_emergency_stop=self.emergency_stop,
            on_user_takeover=self._on_user_takeover,
            user_takeover_enabled=lambda: self.settings.user_takeover_pause,
        )
        self.executor = WindowsExecutor(
            self.permissions,
            confirm_cb=self._request_confirmation,
            on_visual_action=on_visual_action,
            on_cursor_trail=on_cursor_trail,
            on_guide_action=on_guide_action,
            on_som_updated=on_som_updated,
            memory=self.memory,
            reminders=self.reminders,
            workflows=self.workflows,
            audit=self.audit,
            niche_intel=self.niche_intel,
            monitor_index=settings.monitor_index,
            kill_switch=self.kill_switch,
        )
        self.ollama_agent = OllamaLocalAgent(settings, self.executor)
        self.hybrid_agent = GeminiHybridAgent(settings, secrets, self.executor, WINDOWS_TOOLS)
        self.dictation = ContinuousLocalDictation(
            on_utterance=self._on_hybrid_utterance,
            on_stop=self._on_wake_stop_heard,
            on_status=lambda msg: self.on_log("system", msg),
        )
        self.wake_listener = WakeWordListener(
            on_wake=self._on_wake_heard,
            on_stop=lambda p: self._on_wake_stop_heard(p),
            on_status=lambda msg: self.on_log("system", msg),
        )

        self._backend: GeminiLiveBackend | OpenAIRealtimeBackend | None = None
        self._session_task: asyncio.Task | None = None
        self._hybrid_task: asyncio.Task | None = None
        self._chatter_task: asyncio.Task | None = None
        self._audio_queue: asyncio.Queue[bytes] | None = None
        self._force_frame: asyncio.Event | None = None
        self._active_tool_tasks: set[asyncio.Task] = set()
        self._pending_confirms: dict[str, asyncio.Future[bool]] = {}
        self._connected = False
        self._mic_live = False
        self._muted = False
        self._state = "OFFLINE"
        self._wake_busy = False
        self._last_activity_at = time.monotonic()
        self._next_chatter_at = time.monotonic() + 20.0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, name="freefall-live-loop", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        self.kill_switch.start()
        if self.kill_switch.error:
            self.on_log("system", f"Kill-switch hook note: {self.kill_switch.error}")
        self.on_log("system", "Integrated 120 Hz Win32 motor, UIA Set-of-Mark, PrivacyGuard & reflex router online.")
        if self.settings.wake_word_enabled:
            self.wake_listener.start()
        if self.settings.local_tts_engine == "phonon":
            threading.Thread(
                target=lambda: self.local_tts.preload(on_note=lambda m: self.on_log("system", m)),
                name="freefall-phonon-preload",
                daemon=True,
            ).start()

    def shutdown(self) -> None:
        self.reminders.cancel_all()
        self.dictation.stop()
        self.wake_listener.stop()
        self.kill_switch.stop()
        if self._loop is not None and self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown_async(), self._loop)
            with contextlib.suppress(Exception):
                fut.result(timeout=2.5)
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.audio.stop()

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._audio_queue = asyncio.Queue(maxsize=96)
        self._force_frame = asyncio.Event()
        self._chatter_task = loop.create_task(self._ambient_chatter_loop())
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for t in pending:
                t.cancel()
            with contextlib.suppress(Exception):
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def _set_state(self, state: str) -> None:
        self._state = state
        self.on_state(state)

    def _has_cloud_key(self) -> bool:
        if self.settings.provider == "openai-realtime":
            return bool(self.secrets.get("OPENAI_API_KEY"))
        return bool(self.secrets.get("GEMINI_API_KEY"))

    def apply_settings(self, settings: AppSettings) -> None:
        reconnect_needed = (
            self._connected
            and (
                settings.provider != self.settings.provider
                or settings.gemini_model != self.settings.gemini_model
                or settings.openai_model != self.settings.openai_model
                or settings.persona != self.settings.persona
                or settings.custom_prompt != self.settings.custom_prompt
                or settings.gemini_voice != self.settings.gemini_voice
                or settings.openai_voice != self.settings.openai_voice
                or settings.silence_ms != self.settings.silence_ms
                or settings.dry_run != self.settings.dry_run
            )
        )
        self.settings = settings
        self.permissions.settings = settings
        self.executor.monitor_index = settings.monitor_index
        self.executor.privacy.enabled = settings.privacy_guard_enabled
        self.local_tts.update_settings(settings)
        self.ollama_agent.settings = settings
        self.hybrid_agent.settings = settings
        self.audio.fx.configure(
            profile=settings.voice_fx,
            intensity=settings.voice_fx_intensity,
        )
        self.audio.set_devices(settings.input_device, settings.output_device)

        if settings.local_tts_engine == "phonon":
            threading.Thread(
                target=lambda: self.local_tts.preload(on_note=lambda m: self.on_log("system", m)),
                name="freefall-phonon-preload",
                daemon=True,
            ).start()

        if settings.wake_word_enabled:
            if not self._mic_live and not self.dictation.is_running:
                self.wake_listener.start()
        else:
            self.wake_listener.stop()

        if settings.brain_mode in {"hybrid", "local_ollama"} and self._connected and self._loop is not None:
            asyncio.run_coroutine_threadsafe(self._disconnect_async(), self._loop)
        elif reconnect_needed and self._loop is not None:
            asyncio.run_coroutine_threadsafe(self._reconnect_async(), self._loop)

    def _enqueue_mic_from_audio_thread(self, pcm: bytes) -> None:
        loop = self._loop
        q = self._audio_queue
        if loop is None or q is None or not self._connected or not self._mic_live or self._muted:
            return
        # Acoustic echo gate: ignore laptop speaker bleed while allowing loud deliberate barge-in.
        if self.audio.in_playback_window(0.30) and self.audio.input_rms < max(0.42, self.audio.output_rms * 1.45):
            return

        def _put() -> None:
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(pcm)

        loop.call_soon_threadsafe(_put)

    def set_live_voice(self, enabled: bool) -> None:
        if self._loop is None:
            return
        if self.settings.brain_mode == "hybrid":
            if enabled:
                self.wake_listener.pause()
                self._mic_live = True
                self._muted = False
                self.executor.resume_engine()
                err = self.audio.ensure_output_only()
                if err:
                    self.on_log("error", err)
                self.dictation.start()
                self._set_state("LISTENING")
            else:
                self._mic_live = False
                self.dictation.stop()
                self.audio.flush_output()
                if self.settings.wake_word_enabled:
                    self.wake_listener.resume()
                self._set_state("OFFLINE")
            return
        if enabled:
            if self.settings.brain_mode == "local_ollama" or (
                self.settings.brain_mode == "auto" and not self._has_cloud_key()
            ):
                self._run_offline_voice_turn()
                return
            self.wake_listener.pause()
            self._mic_live = True
            self._muted = False
            self.executor.resume_engine()
            err = self.audio.start(mic_active=True)
            if err:
                self.on_log("error", err)
            if not self._connected:
                asyncio.run_coroutine_threadsafe(self._connect_async(), self._loop)
            else:
                self._set_state("LISTENING")
        else:
            self._mic_live = False
            self.audio.mic_active = False
            asyncio.run_coroutine_threadsafe(self._disconnect_async(), self._loop)
            if self.settings.wake_word_enabled:
                self.wake_listener.resume()

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if self.settings.brain_mode == "hybrid":
            self.dictation.set_muted(muted)
            if self.dictation.is_running:
                self._set_state("MUTED" if muted else "LISTENING")
            return
        self.audio.mic_active = self._mic_live and not muted
        if self._connected:
            self._set_state("MUTED" if muted else "LISTENING")

    def set_ptt(self, active: bool) -> None:
        if self.settings.brain_mode == "hybrid":
            if active and not self.dictation.is_running:
                self.set_live_voice(True)
            elif self.dictation.is_running:
                self.dictation.set_muted(not active)
                self._set_state("LISTENING" if active else "MUTED")
            return
        if self.settings.brain_mode == "local_ollama" or (
            self.settings.brain_mode == "auto" and not self._has_cloud_key()
        ):
            if active:
                self._run_offline_voice_turn()
            return
        if not self._connected:
            if active:
                self.set_live_voice(True)
            return
        self._mic_live = active
        self._muted = False
        self.audio.mic_active = active
        self._set_state("LISTENING" if active else "IDLE")

    def send_text(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned or self._loop is None:
            return
        self.executor.resume_engine()
        self.on_log("user", cleaned)
        asyncio.run_coroutine_threadsafe(self._send_text_async(cleaned), self._loop)

    def emergency_stop(self) -> None:
        self.audio.flush_output()
        if self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._emergency_stop_async(), self._loop)

    def _on_user_takeover(self) -> None:
        self.on_log("system", "User input detected — pausing active tool execution.")
        self.emergency_stop()

    def _on_wake_stop_heard(self, phrase: str) -> None:
        self.on_log("system", f"Voice stop command heard: '{phrase}'")
        self.emergency_stop()

    def _on_wake_heard(self, phrase: str) -> None:
        if self._wake_busy or self._mic_live or self.dictation.is_running:
            return
        self.on_log("system", f"Wake phrase detected: '{phrase}'")
        self._play_wake_chime()
        if self.settings.brain_mode == "local_ollama" or (
            self.settings.brain_mode == "auto" and not self._has_cloud_key()
        ):
            self._run_offline_voice_turn()
        else:
            self.set_live_voice(True)

    def _on_hybrid_utterance(self, text: str) -> None:
        cleaned = (text or "").strip()
        if not cleaned or self._loop is None:
            return
        if self._hybrid_task is not None and not self._hybrid_task.done():
            return
        self.executor.stopped = False
        self.on_log("user", cleaned)

        def _spawn() -> None:
            self._hybrid_task = asyncio.create_task(self._run_hybrid_turn_async(cleaned))

        self._loop.call_soon_threadsafe(_spawn)

    async def _try_instant_command(self, text: str) -> str | None:
        if not self.settings.instant_commands_enabled:
            return None
        action = match_instant_command(text)
        if action is None:
            return None
        if action.tool == "_stop":
            await self._emergency_stop_async()
            return action.reply
        if action.tool == "_set_numbers":
            vis = bool(action.args.get("visible"))
            self.settings.som_overlay_visible = vis
            self.settings.save(self.secrets.root)
            if self.on_settings_sync is not None:
                self.on_settings_sync(self.settings)
            return action.reply
        if action.tool == "_set_mode":
            for k, v in action.args.items():
                setattr(self.settings, k, v)
            self.settings.save(self.secrets.root)
            if self.on_settings_sync is not None:
                self.on_settings_sync(self.settings)
            return action.reply
        self.on_log("tool", f"[reflex] {action.tool}({action.args})")
        res = await self.executor.dispatch_tool(action.tool, action.args)
        self.on_log("tool_result", f"{action.tool} -> {res.get('status') or ('ok' if res.get('ok') else 'failed')}")
        if action.tool == "drop_niche_fact" and res.get("ok") and res.get("text"):
            src = str(res.get("source") or "INTEL")
            txt = str(res["text"])
            self.on_avatar_caption(f"[{src}] {txt}")
            return txt
        return action.reply if res.get("ok") else str(res.get("status") or "Action failed.")

    def trigger_niche_drop_now(self, source: str = "auto") -> None:
        if self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._deliver_niche_fact(source=source, manual=True), self._loop)

    async def _deliver_niche_fact(self, *, source: str = "auto", manual: bool = False) -> None:
        try:
            fact = await self.niche_intel.next_fact(source=source)
        except Exception as exc:
            if manual:
                self.on_log("error", f"Intel fetch error: {exc}")
            return
        self._last_activity_at = time.monotonic()
        self._next_chatter_at = time.monotonic() + max(25.0, float(self.settings.ambient_chatter_interval_s))
        caption = f"[{fact.source}] {fact.text}"
        self.on_avatar_caption(caption)
        self.on_log("assistant", caption)
        if self._connected and self._backend is not None:
            with contextlib.suppress(Exception):
                await self._backend.send_text(
                    f"[NICHE_INTEL_DROP source={fact.source}] Deliver this insight aloud ONCE in 1-2 wry, "
                    f"eloquent Ultron sentences without calling any tools: {fact.text}"
                )
        elif not self._muted:
            await asyncio.to_thread(self._speak_local, fact.text)
            if not self._connected:
                self._set_state("OFFLINE")

    async def _ambient_chatter_loop(self) -> None:
        while True:
            await asyncio.sleep(4.0)
            try:
                if not self.settings.ambient_chatter_enabled:
                    continue
                if self._muted or self._active_tool_tasks or self._pending_confirms:
                    continue
                now = time.monotonic()
                if now < self._next_chatter_at:
                    continue
                if self.audio.in_playback_window(1.0) or self.audio.input_rms >= 0.14:
                    continue
                if (now - self._last_activity_at) < 10.0:
                    continue
                await self._deliver_niche_fact(source="auto", manual=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                self._next_chatter_at = time.monotonic() + 30.0

    async def _run_hybrid_turn_async(self, text: str) -> None:
        was_listening = self.dictation.is_running
        if was_listening:
            self.dictation.set_muted(True, cooldown_s=0.0)
        self._set_state("THINKING")
        try:
            instant_reply = await self._try_instant_command(text)
            if instant_reply is not None:
                self.on_log("assistant", instant_reply)
                await asyncio.to_thread(self._speak_local, instant_reply)
                return
            reply = await self.hybrid_agent.run_turn(text, on_log=self.on_log)
            self.on_log("assistant", reply)
            await asyncio.to_thread(self._speak_local, reply)
            deadline = time.monotonic() + 18.0
            while self.audio.is_playing() and not self.executor.stopped and time.monotonic() < deadline:
                await asyncio.sleep(0.08)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.on_log("error", f"Hybrid error: {exc}")
        finally:
            if was_listening and self.dictation.is_running and not self._muted:
                self.dictation.set_muted(False, cooldown_s=0.45)
                self._set_state("LISTENING")
            elif not self.executor.stopped:
                self._set_state("OFFLINE")

    def _play_wake_chime(self) -> None:
        if self.audio.ensure_output_only() is None:
            chime = generate_wake_chime(self.settings.theme)
            with self.audio._out_lock:
                self.audio._out_buf.extend(chime)

    def _speak_local(self, text: str) -> None:
        if not (text or "").strip():
            return
        err = self.audio.ensure_output_only()
        if err:
            self.on_log("error", err)
            return
        self._set_state("SPEAKING")
        self.local_tts.speak_stream(
            text,
            on_chunk=self.audio.enqueue_audio,
            on_note=lambda m: self.on_log("system", m),
            cancel_check=lambda: self.executor.stopped,
        )

    def _on_reminder_fired(self, message: str) -> None:
        self.on_log("assistant", f"Reminder: {message}")
        self._speak_local(f"Reminder: {message}")
        if not self._connected:
            self._set_state("OFFLINE")

    def _run_offline_voice_turn(self) -> None:
        if self._wake_busy or self._loop is None:
            return
        self._wake_busy = True

        def _worker() -> None:
            try:
                self.wake_listener.pause()
                self._set_state("LISTENING")
                self.on_log("system", "Listening offline (Windows SAPI dictation)...")
                spoken = listen_once_offline_sapi(timeout_s=8.0)
                if not spoken:
                    self.on_log("system", "No speech detected.")
                    self._set_state("OFFLINE")
                    return
                self.on_log("user", spoken)
                if self._loop is not None and self._loop.is_running():
                    fut = asyncio.run_coroutine_threadsafe(self._run_ollama_turn_async(spoken), self._loop)
                    fut.result(timeout=60.0)
            except Exception as exc:
                self.on_log("error", f"Offline voice turn failed: {exc}")
                self._set_state("OFFLINE")
            finally:
                self._wake_busy = False
                if self.settings.wake_word_enabled and not self._mic_live:
                    self.wake_listener.resume()

        threading.Thread(target=_worker, name="freefall-offline-voice", daemon=True).start()

    async def _run_ollama_turn_async(self, text: str) -> None:
        self._set_state("THINKING")
        try:
            reply = await self.ollama_agent.run_turn(text, on_log=self.on_log)
            self.on_log("assistant", reply)
            await asyncio.to_thread(self._speak_local, reply)
        except Exception as exc:
            self.on_log("error", f"Local Ollama error: {exc}")
        finally:
            self._set_state("OFFLINE")

    def resolve_confirmation(self, req_id: str, approved: bool, always_category: str | None = None) -> None:
        if always_category:
            self.permissions.allow_category_always(always_category)
        loop = self._loop
        if loop is None:
            return

        def _set() -> None:
            fut = self._pending_confirms.pop(req_id, None)
            if fut is not None and not fut.done():
                fut.set_result(approved)

        loop.call_soon_threadsafe(_set)

    async def _request_confirmation(self, category: str, title: str, detail: str) -> bool:
        if self.on_confirm is None:
            return False
        loop = asyncio.get_running_loop()
        req_id = uuid.uuid4().hex[:10]
        fut: asyncio.Future[bool] = loop.create_future()
        self._pending_confirms[req_id] = fut
        self.on_confirm(req_id, category, title, detail)
        try:
            return await fut
        finally:
            self._pending_confirms.pop(req_id, None)

    def _build_backend(self) -> GeminiLiveBackend | OpenAIRealtimeBackend:
        prompt = build_system_prompt(
            self.settings.persona,
            self.settings.custom_prompt,
            self.settings.permission_mode,
            self.settings.dry_run,
        )
        if self.settings.provider == "openai-realtime":
            key = self.secrets.get("OPENAI_API_KEY")
            if not key:
                raise RuntimeError("Missing OPENAI_API_KEY. Open Settings (⚙) and add your OpenAI API key.")
            return OpenAIRealtimeBackend(
                model=self.settings.openai_model,
                api_key=key,
                silence_ms=self.settings.silence_ms,
                speak=True,
                voice_name=self.settings.openai_voice,
            )
        key = self.secrets.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("Missing GEMINI_API_KEY. Open Settings (⚙) and paste a Google AI Studio Gemini API key.")
        return GeminiLiveBackend(
            model=self.settings.gemini_model,
            api_key=key,
            silence_ms=self.settings.silence_ms,
            voice_name=self.settings.gemini_voice,
        )

    async def _connect_async(self) -> None:
        if self._connected:
            return
        self._set_state("CONNECTING")
        prompt = build_system_prompt(
            self.settings.persona,
            self.settings.custom_prompt,
            self.settings.permission_mode,
            self.settings.dry_run,
        )
        backend: GeminiLiveBackend | OpenAIRealtimeBackend | None = None
        last_exc: Exception | None = None
        candidates: list[str | None] = [None]
        if (
            self.settings.provider == "gemini-live"
            and self.settings.gemini_model.strip() != "gemini-live-1"
        ):
            candidates.append("gemini-live-1")
        for fallback_model in candidates:
            try:
                if fallback_model is None:
                    cand = self._build_backend()
                else:
                    key = self.secrets.get("GEMINI_API_KEY")
                    cand = GeminiLiveBackend(
                        model=fallback_model,
                        api_key=key,
                        silence_ms=self.settings.silence_ms,
                        voice_name=self.settings.gemini_voice,
                    )
                await cand.connect(prompt, WINDOWS_TOOLS)
                backend = cand
                if fallback_model is not None:
                    self.on_log("system", f"Primary Live model unavailable; connected via fallback {fallback_model}.")
                break
            except Exception as exc:
                last_exc = exc
        if backend is None:
            self._backend = None
            self._connected = False
            self._mic_live = False
            self.audio.mic_active = False
            if self.settings.wake_word_enabled:
                self.wake_listener.resume()
            self._set_state("ERROR")
            self.on_log("error", f"Connection failed: {last_exc}")
            return

        self._backend = backend
        self._connected = True
        self.executor.resume_engine()
        err = self.audio.ensure_output_only()
        if err:
            self.on_log("error", err)
        self._set_state("LISTENING" if self._mic_live and not self._muted else "READY")
        self.on_log("system", f"Connected to {backend.name} ({self.settings.persona.upper()} / 120 Hz + SoM)")
        self._session_task = asyncio.create_task(self._run_session(backend))

    async def _shutdown_async(self) -> None:
        await self._disconnect_async()
        await self.hybrid_agent.close()

    async def _disconnect_async(self) -> None:
        self._connected = False
        self._mic_live = False
        self.audio.mic_active = False
        for fut in list(self._pending_confirms.values()):
            if not fut.done():
                fut.set_result(False)
        self._pending_confirms.clear()
        for t in list(self._active_tool_tasks):
            t.cancel()
        self._active_tool_tasks.clear()
        if self._session_task is not None:
            self._session_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._session_task
            self._session_task = None
        if self._backend is not None:
            with contextlib.suppress(Exception):
                await self._backend.close()
            self._backend = None
        self.audio.flush_output()
        if self.settings.wake_word_enabled:
            self.wake_listener.resume()
        self._set_state("OFFLINE")

    async def _reconnect_async(self) -> None:
        was_mic = self._mic_live
        await self._disconnect_async()
        self._mic_live = was_mic
        self.audio.mic_active = was_mic and not self._muted
        if was_mic:
            self.wake_listener.pause()
        await self._connect_async()

    async def _send_text_async(self, text: str) -> None:
        instant_reply = await self._try_instant_command(text)
        if instant_reply is not None:
            self.on_log("assistant", instant_reply)
            if self.settings.brain_mode == "hybrid":
                await asyncio.to_thread(self._speak_local, instant_reply)
            return
        if self.settings.brain_mode == "hybrid":
            await self._run_hybrid_turn_async(text)
            return
        if self.settings.brain_mode == "local_ollama":
            await self._run_ollama_turn_async(text)
            return

        if not self._connected:
            if self.settings.brain_mode == "auto" and not self._has_cloud_key():
                await self._run_ollama_turn_async(text)
                return
            await self._connect_async()

        if self._backend is None:
            if self.settings.brain_mode == "auto":
                self.on_log("system", "Cloud unavailable — switching seamlessly to local Ollama.")
                await self._run_ollama_turn_async(text)
            return

        try:
            await self._push_frame_once(self._backend)
            self._set_state("THINKING")
            await self._backend.send_text(text)
        except Exception as exc:
            self.on_log("error", f"Send text failed: {exc}")

    async def _emergency_stop_async(self) -> None:
        await self.executor.kill_active_processes()
        if self._hybrid_task is not None and not self._hybrid_task.done():
            self._hybrid_task.cancel()
        for fut in list(self._pending_confirms.values()):
            if not fut.done():
                fut.set_result(False)
        self._pending_confirms.clear()
        for t in list(self._active_tool_tasks):
            t.cancel()
        self._active_tool_tasks.clear()
        self.audio.flush_output()
        self._set_state("STOPPED")
        self.on_log("system", "EMERGENCY STOP — halted active actions and cleared speech.")

    async def _push_frame_once(self, backend: GeminiLiveBackend | OpenAIRealtimeBackend) -> None:
        frame, geom, _elements, _title = await asyncio.to_thread(
            self.executor.capture_annotated_frame, 1280, 75
        )
        self.executor.set_geometry(geom)
        await backend.send_frame(frame)

    async def _run_session(self, backend: GeminiLiveBackend | OpenAIRealtimeBackend) -> None:
        audio_task = asyncio.create_task(self._pump_audio(backend))
        screen_task = asyncio.create_task(self._pump_screen(backend))
        events_task = asyncio.create_task(self._pump_events(backend))
        try:
            done, pending = await asyncio.wait(
                {audio_task, screen_task, events_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for d in done:
                exc = d.exception()
                if exc and not isinstance(exc, asyncio.CancelledError):
                    self.on_log("error", f"Session error: {exc}")
        except asyncio.CancelledError:
            for t in (audio_task, screen_task, events_task):
                t.cancel()
            raise
        finally:
            self._connected = False
            self._mic_live = False
            self.audio.mic_active = False
            if self.settings.wake_word_enabled:
                self.wake_listener.resume()
            if self._state != "STOPPED":
                self._set_state("OFFLINE")

    async def _pump_audio(self, backend: GeminiLiveBackend | OpenAIRealtimeBackend) -> None:
        assert self._audio_queue is not None
        while self._connected:
            chunk = await self._audio_queue.get()
            if not self._connected:
                break
            try:
                await backend.send_audio(chunk, IN_RATE)
            except Exception as exc:
                self.on_log("error", f"Audio send failed: {exc}")
                break

    async def _pump_screen(self, backend: GeminiLiveBackend | OpenAIRealtimeBackend) -> None:
        assert self._force_frame is not None
        prev_thumb: bytes | None = None
        last_sent = 0.0
        last_uia = 0.0
        while self._connected:
            interval = 1.0 / max(0.2, min(1.0, self.settings.live_fps))
            forced = self._force_frame.is_set()
            if forced:
                self._force_frame.clear()
            try:
                now = time.monotonic()
                need_keepalive = (now - last_sent) >= 8.0
                self.executor.privacy.enabled = self.settings.privacy_guard_enabled
                blocked, reason = await asyncio.to_thread(self.executor.privacy.check_foreground)
                if blocked:
                    self.on_log("system", f"PrivacyGuard paused frame capture ({reason}).")
                elif self.settings.som_grounding_enabled or self.settings.som_overlay_visible:
                    if forced or need_keepalive or (now - last_uia) >= 4.0:
                        frame, geom, _els, _title = await asyncio.to_thread(
                            self.executor.capture_annotated_frame, 1280, 75
                        )
                        last_uia = now
                        self.executor.set_geometry(geom)
                        if await backend.send_frame(frame):
                            last_sent = now
                    else:
                        frame, geom, thumb = await asyncio.to_thread(
                            capture_frame_fast,
                            self.settings.monitor_index,
                            prev_thumb,
                            force=False,
                        )
                        self.executor.set_geometry(geom)
                        prev_thumb = thumb
                        if frame is not None and await backend.send_frame(frame):
                            last_sent = now
                else:
                    frame, geom, thumb = await asyncio.to_thread(
                        capture_frame_fast,
                        self.settings.monitor_index,
                        prev_thumb,
                        force=forced or need_keepalive,
                    )
                    self.executor.set_geometry(geom)
                    prev_thumb = thumb
                    if frame is not None and await backend.send_frame(frame):
                        last_sent = now
            except Exception as exc:
                msg = str(exc)
                if "privacy paused" not in msg:
                    self.on_log("error", f"Screen capture error: {msg}")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._force_frame.wait(), timeout=interval)

    async def _pump_events(self, backend: GeminiLiveBackend | OpenAIRealtimeBackend) -> None:
        in_buf: list[str] = []
        out_buf: list[str] = []
        turn_had_tool = False
        last_spoken_text = ""
        last_spoken_at = 0.0
        check_post_tool_dup = False
        suppressing_dup_turn = False
        staged_audio = bytearray()
        max_stage_bytes = 24_000 * 2  # up to 1.0s held briefly to catch post-tool repeats

        async for ev in backend.events():
            if not self._connected:
                break
            if ev.kind == "activity":
                self._last_activity_at = time.monotonic()
                if ev.active:
                    if self.audio.is_playing():
                        self.audio.flush_output()
                    staged_audio.clear()
                    suppressing_dup_turn = False
                    check_post_tool_dup = False
                    self._set_state("LISTENING")
                else:
                    self._set_state("THINKING")
            elif ev.kind == "interrupted":
                self.audio.flush_output()
                staged_audio.clear()
                out_buf.clear()
                suppressing_dup_turn = False
                check_post_tool_dup = False
                self._set_state("LISTENING" if self._mic_live else "READY")
            elif ev.kind == "audio_out":
                self._last_activity_at = time.monotonic()
                if suppressing_dup_turn:
                    continue
                if check_post_tool_dup and len("".join(out_buf).strip()) < 12:
                    staged_audio.extend(ev.audio)
                    if len(staged_audio) > max_stage_bytes:
                        check_post_tool_dup = False
                        self.audio.enqueue_audio(bytes(staged_audio))
                        staged_audio.clear()
                        self._set_state("SPEAKING")
                else:
                    if staged_audio:
                        self.audio.enqueue_audio(bytes(staged_audio))
                        staged_audio.clear()
                    self.audio.enqueue_audio(ev.audio)
                    self._set_state("SPEAKING")
            elif ev.kind == "transcript_in":
                self._last_activity_at = time.monotonic()
                if ev.text:
                    in_buf.append(ev.text)
                if ev.final and in_buf:
                    self.on_log("user", "".join(in_buf).strip())
                    in_buf.clear()
            elif ev.kind == "transcript_out":
                if suppressing_dup_turn:
                    continue
                if ev.text:
                    out_buf.append(ev.text)
                cur_out = "".join(out_buf).strip()
                if check_post_tool_dup and len(cur_out) >= 10:
                    if (time.monotonic() - last_spoken_at) < 25.0 and _is_duplicate_utterance(cur_out, last_spoken_text):
                        suppressing_dup_turn = True
                        check_post_tool_dup = False
                        staged_audio.clear()
                        out_buf.clear()
                        self.audio.flush_output()
                    else:
                        check_post_tool_dup = False
                        if staged_audio:
                            self.audio.enqueue_audio(bytes(staged_audio))
                            staged_audio.clear()
                            self._set_state("SPEAKING")
            elif ev.kind == "turn_complete":
                self._last_activity_at = time.monotonic()
                if in_buf:
                    self.on_log("user", "".join(in_buf).strip())
                    in_buf.clear()
                had_tool = turn_had_tool
                turn_had_tool = False
                if suppressing_dup_turn:
                    suppressing_dup_turn = False
                    staged_audio.clear()
                    out_buf.clear()
                    check_post_tool_dup = False
                else:
                    cur_out = "".join(out_buf).strip()
                    out_buf.clear()
                    if staged_audio:
                        if (
                            check_post_tool_dup
                            and cur_out
                            and (time.monotonic() - last_spoken_at) < 25.0
                            and _is_duplicate_utterance(cur_out, last_spoken_text)
                        ):
                            staged_audio.clear()
                            cur_out = ""
                        else:
                            self.audio.enqueue_audio(bytes(staged_audio))
                            staged_audio.clear()
                    if cur_out:
                        if not ((time.monotonic() - last_spoken_at) < 12.0 and _is_duplicate_utterance(cur_out, last_spoken_text)):
                            self.on_log("assistant", cur_out)
                        last_spoken_text = cur_out
                        last_spoken_at = time.monotonic()
                        check_post_tool_dup = had_tool
                    else:
                        check_post_tool_dup = False
                self._set_state("LISTENING" if (self._mic_live and not self._muted) else "READY")
            elif ev.kind == "tool_call":
                turn_had_tool = True
                if staged_audio:
                    self.audio.enqueue_audio(bytes(staged_audio))
                    staged_audio.clear()
                task = asyncio.create_task(self._handle_tool_call(backend, ev.call_id, ev.name, ev.args))
                self._active_tool_tasks.add(task)
                task.add_done_callback(self._active_tool_tasks.discard)
            elif ev.kind == "tool_cancel":
                for t in list(self._active_tool_tasks):
                    t.cancel()
            elif ev.kind == "error":
                self.on_log("error", ev.text)
            elif ev.kind == "closed":
                break

    async def _handle_tool_call(
        self,
        backend: GeminiLiveBackend | OpenAIRealtimeBackend,
        call_id: str,
        name: str,
        args: dict[str, Any],
    ) -> None:
        self._set_state("ACTING")
        self.on_log("tool", f"{name}({args})")
        result: dict[str, Any]
        try:
            if name == "take_screenshot":
                await self._push_frame_once(backend)
                result = {"ok": True, "status": "fresh screenshot streamed"}
            else:
                result = await self.executor.dispatch_tool(name, args)
        except asyncio.CancelledError:
            result = {"ok": False, "status": "cancelled"}
            raise
        except Exception as exc:
            result = {"ok": False, "status": f"tool error: {exc}"}

        self.on_log("tool_result", f"{name} -> {result.get('status') or ('ok' if result.get('ok') else 'failed')}")
        if self._force_frame is not None:
            self._force_frame.set()
        if self._connected:
            with contextlib.suppress(Exception):
                await backend.send_tool_result(call_id, name, result)

    def test_connection_sync(self, settings: AppSettings, secrets: SecretsStore) -> tuple[bool, str]:
        """Synchronously test WebSocket handshake for the supplied settings & key."""
        if self._loop is None:
            return False, "Controller event loop not running"

        async def _probe() -> tuple[bool, str]:
            try:
                if settings.provider == "openai-realtime":
                    key = secrets.get("OPENAI_API_KEY")
                    if not key:
                        return False, "Missing OPENAI_API_KEY."
                    b = OpenAIRealtimeBackend(
                        model=settings.openai_model,
                        api_key=key,
                        silence_ms=settings.silence_ms,
                        speak=True,
                        voice_name=settings.openai_voice,
                    )
                else:
                    key = secrets.get("GEMINI_API_KEY")
                    if not key:
                        return False, "Missing GEMINI_API_KEY."
                    b = GeminiLiveBackend(
                        model=settings.gemini_model,
                        api_key=key,
                        silence_ms=settings.silence_ms,
                        voice_name=settings.gemini_voice,
                    )
                await asyncio.wait_for(b.connect("Connection test.", WINDOWS_TOOLS[:1]), timeout=12.0)
                await b.close()
                return True, f"Connected successfully to {b.name}!"
            except Exception as exc:
                return False, f"Connection failed: {exc}"

        fut = asyncio.run_coroutine_threadsafe(_probe(), self._loop)
        return fut.result(timeout=15.0)
