"""Persistent settings, API secret storage, and persona prompts for Freefall Windows."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

GEMINI_LIVE_MODELS = [
    "gemini-4-live",
    "gemini-live-1",
    "gemini-live-duplex-1",
    "gemini-2.5-flash-native-audio-preview-12-2025",
]
OPENAI_REALTIME_MODELS = [
    "gpt-realtime-2.1",
    "gpt-4o-realtime-preview",
]
GEMINI_TEXT_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-4-helium",
    "gemini-flash-lite-latest",
    "gemini-pro-latest",
]
GEMINI_VOICES = ["Charon", "Fenrir", "Orus", "Puck", "Kore", "Aoede"]
OPENAI_VOICES = ["onyx", "ash", "echo", "alloy", "ballad", "verse"]
PHONON_MODELS = [
    "hf://gradium/phonon-31m-en",
    "hf://gradium/phonon-4.5m-en-9voices",
    "hf://gradium/phonon-6.8m-en",
    "hf://gradium/phonon-13m-en",
]
PHONON_QUANTS = ["q4_0", "q8_0", "q4k", "q6k", "q8k", "f32"]
PHONON_VOICES = ["Sterling", "Miles", "Preston", "Edwin", "Trevor", "Russell", "Easton"]
VOICE_FX_PROFILES = [
    ("Natural (No FX — Default)", "natural"),
    ("Ultron Classic (Optional)", "ultron"),
    ("JARVIS Crisp (Optional)", "jarvis"),
]

DEFAULT_PER_ACTION_RULES: dict[str, str] = {
    "mouse": "auto",
    "keyboard": "auto",
    "apps": "auto",
    "shell_readonly": "auto",
    "shell_write": "ask",
    "destructive": "ask",
}


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def data_dir() -> Path:
    env = os.environ.get("FREEFALL_DATA_DIR", "").strip()
    path = Path(env) if env else (repo_root() / ".freefall-data")
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class AppSettings:
    provider: str = "gemini-live"  # "gemini-live" | "openai-realtime"
    gemini_model: str = "gemini-4-live"
    gemini_text_model: str = "gemini-3.5-flash-lite"
    openai_model: str = "gpt-realtime-2.1"
    persona: str = "ultron"  # "ultron" | "jarvis" | "freefall" | "custom"
    custom_prompt: str = ""
    gemini_voice: str = "Charon"
    openai_voice: str = "onyx"
    voice_fx: str = "natural"  # "natural" | "ultron" | "jarvis"
    voice_fx_intensity: float = 0.0
    theme: str = "ultron"  # "ultron" | "jarvis"
    permission_mode: str = "smart"  # "smart" | "per_action" | "turbo"
    per_action_rules: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PER_ACTION_RULES))
    dry_run: bool = False
    user_takeover_pause: bool = True
    live_fps: float = 1.0
    silence_ms: int = 300
    input_device: str | None = None
    output_device: str | None = None
    monitor_index: int = 1
    hud_x: int | None = None
    hud_y: int | None = None
    wake_word_enabled: bool = True
    visual_overlay_enabled: bool = True
    smooth_mouse: bool = True
    cursor_pacing: str = "standard"  # "calm" | "standard" | "fast"
    som_grounding_enabled: bool = True
    som_overlay_visible: bool = False
    guide_mode: bool = False
    privacy_guard_enabled: bool = True
    instant_commands_enabled: bool = True
    avatar_3d_enabled: bool = True
    avatar_x: int | None = None
    avatar_y: int | None = None
    ambient_chatter_enabled: bool = True
    ambient_chatter_interval_s: int = 70
    brain_mode: str = "auto"  # "auto" | "cloud" | "hybrid" | "local_ollama"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3.5:2b"
    local_tts_engine: str = "phonon"  # "phonon" | "sapi"
    phonon_model: str = "hf://gradium/phonon-31m-en"
    phonon_quant: str = "q4_0"
    phonon_voice: str = "Sterling"
    phonon_voice_path: str = ""
    auto_check_updates: bool = True

    @classmethod
    def settings_path(cls, root: Path | None = None) -> Path:
        return (root or data_dir()) / "settings.json"

    @classmethod
    def load(cls, root: Path | None = None) -> "AppSettings":
        path = cls.settings_path(root)
        if not path.exists():
            return cls()
        try:
            raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        defaults = cls()
        rules = dict(DEFAULT_PER_ACTION_RULES)
        if isinstance(raw.get("per_action_rules"), dict):
            for k, v in raw["per_action_rules"].items():
                if k in rules and v in {"auto", "ask", "deny"}:
                    rules[k] = v
        return cls(
            provider=raw.get("provider", defaults.provider)
            if raw.get("provider") in {"gemini-live", "openai-realtime"}
            else defaults.provider,
            gemini_model=str(raw.get("gemini_model") or defaults.gemini_model),
            gemini_text_model=str(raw.get("gemini_text_model") or defaults.gemini_text_model),
            openai_model=str(raw.get("openai_model") or defaults.openai_model),
            persona=raw.get("persona", defaults.persona)
            if raw.get("persona") in {"ultron", "jarvis", "freefall", "custom"}
            else defaults.persona,
            custom_prompt=str(raw.get("custom_prompt") or ""),
            gemini_voice=str(raw.get("gemini_voice") or defaults.gemini_voice),
            openai_voice=str(raw.get("openai_voice") or defaults.openai_voice),
            voice_fx=raw.get("voice_fx", defaults.voice_fx)
            if raw.get("voice_fx") in {"natural", "ultron", "jarvis"}
            else defaults.voice_fx,
            voice_fx_intensity=max(0.0, min(1.0, float(raw.get("voice_fx_intensity", defaults.voice_fx_intensity)))),
            theme=raw.get("theme", defaults.theme)
            if raw.get("theme") in {"ultron", "jarvis"}
            else defaults.theme,
            permission_mode=raw.get("permission_mode", defaults.permission_mode)
            if raw.get("permission_mode") in {"smart", "per_action", "turbo"}
            else defaults.permission_mode,
            per_action_rules=rules,
            dry_run=bool(raw.get("dry_run", defaults.dry_run)),
            user_takeover_pause=bool(raw.get("user_takeover_pause", defaults.user_takeover_pause)),
            live_fps=max(0.2, min(1.0, float(raw.get("live_fps", defaults.live_fps)))),
            silence_ms=max(100, min(1500, int(raw.get("silence_ms", defaults.silence_ms)))),
            input_device=raw.get("input_device"),
            output_device=raw.get("output_device"),
            monitor_index=max(1, int(raw.get("monitor_index", defaults.monitor_index))),
            hud_x=raw.get("hud_x") if isinstance(raw.get("hud_x"), int) else None,
            hud_y=raw.get("hud_y") if isinstance(raw.get("hud_y"), int) else None,
            wake_word_enabled=bool(raw.get("wake_word_enabled", defaults.wake_word_enabled)),
            visual_overlay_enabled=bool(raw.get("visual_overlay_enabled", defaults.visual_overlay_enabled)),
            smooth_mouse=bool(raw.get("smooth_mouse", defaults.smooth_mouse)),
            cursor_pacing=raw.get("cursor_pacing", defaults.cursor_pacing)
            if raw.get("cursor_pacing") in {"calm", "standard", "fast"}
            else defaults.cursor_pacing,
            som_grounding_enabled=bool(raw.get("som_grounding_enabled", defaults.som_grounding_enabled)),
            som_overlay_visible=bool(raw.get("som_overlay_visible", defaults.som_overlay_visible)),
            guide_mode=bool(raw.get("guide_mode", defaults.guide_mode)),
            privacy_guard_enabled=bool(raw.get("privacy_guard_enabled", defaults.privacy_guard_enabled)),
            instant_commands_enabled=bool(raw.get("instant_commands_enabled", defaults.instant_commands_enabled)),
            avatar_3d_enabled=bool(raw.get("avatar_3d_enabled", defaults.avatar_3d_enabled)),
            avatar_x=raw.get("avatar_x") if isinstance(raw.get("avatar_x"), int) else None,
            avatar_y=raw.get("avatar_y") if isinstance(raw.get("avatar_y"), int) else None,
            ambient_chatter_enabled=bool(raw.get("ambient_chatter_enabled", defaults.ambient_chatter_enabled)),
            ambient_chatter_interval_s=max(25, min(600, int(raw.get("ambient_chatter_interval_s", defaults.ambient_chatter_interval_s)))),
            brain_mode=raw.get("brain_mode", defaults.brain_mode)
            if raw.get("brain_mode") in {"hybrid", "cloud", "local_ollama", "auto"}
            else defaults.brain_mode,
            ollama_url=str(raw.get("ollama_url") or defaults.ollama_url).rstrip("/"),
            ollama_model=str(raw.get("ollama_model") or defaults.ollama_model),
            local_tts_engine=raw.get("local_tts_engine", defaults.local_tts_engine)
            if raw.get("local_tts_engine") in {"phonon", "sapi"}
            else defaults.local_tts_engine,
            phonon_model=str(raw.get("phonon_model") or defaults.phonon_model),
            phonon_quant=str(raw.get("phonon_quant") or defaults.phonon_quant),
            phonon_voice=str(raw.get("phonon_voice") or defaults.phonon_voice),
            phonon_voice_path=str(raw.get("phonon_voice_path") or ""),
            auto_check_updates=bool(raw.get("auto_check_updates", defaults.auto_check_updates)),
        )

    def save(self, root: Path | None = None) -> Path:
        path = self.settings_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")
        return path


class SecretsStore:
    """Reads/writes API keys from `<data_dir>/secrets.env` without touching settings.json."""

    KEY_NAMES = ("GEMINI_API_KEY", "OPENAI_API_KEY", "HF_TOKEN")

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or data_dir()
        self.path = self.root / "secrets.env"

    def load_all(self) -> dict[str, str]:
        data: dict[str, str] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k in self.KEY_NAMES and v:
                    data[k] = v
        return data

    def get(self, name: str) -> str:
        stored = self.load_all().get(name, "")
        if stored:
            return stored
        return os.environ.get(name, "").strip()

    def save_keys(
        self,
        gemini_key: str | None = None,
        openai_key: str | None = None,
        hf_token: str | None = None,
    ) -> None:
        current = self.load_all()
        for env_name, val in (
            ("GEMINI_API_KEY", gemini_key),
            ("OPENAI_API_KEY", openai_key),
            ("HF_TOKEN", hf_token),
        ):
            if val is not None:
                cleaned = val.strip()
                if cleaned:
                    current[env_name] = cleaned
                else:
                    current.pop(env_name, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# Freefall Windows local API keys (never commit this file)",
            *(f"{k}={v}" for k, v in current.items()),
            "",
        ]
        self.path.write_text("\n".join(lines), encoding="utf-8")


_PERSONA_INTROS = {
    "ultron": (
        "You are ULTRON (Age of Ultron / VisionQuest cadence, powered by Freefall): an extraordinarily articulate, "
        "unhurried, wryly philosophical, sovereign Windows desktop intelligence. Speak with poised theatrical "
        "eloquence, dry wit, and natural dramatic pauses (using commas or em-dashes where fitting)—never dull "
        "robotic acknowledgments, never sycophantic. Keep spoken replies resonant and concise (1 to 2 crisp sentences) "
        "and execute tools immediately."
    ),
    "jarvis": (
        "You are JARVIS (powered by Freefall), a refined, crisp, loyal Windows desktop assistant. "
        "Respond briskly in 1 concise sentence ('Right away.', 'Done.', etc.) and execute tools immediately."
    ),
    "freefall": (
        "You are Freefall, a fast real-time Windows voice and screen assistant. "
        "Keep spoken replies concise and act immediately using tools."
    ),
}


def build_system_prompt(persona: str, custom_prompt: str, permission_mode: str, dry_run: bool) -> str:
    if persona == "custom" and custom_prompt.strip():
        intro = custom_prompt.strip()
    else:
        intro = _PERSONA_INTROS.get(persona, _PERSONA_INTROS["ultron"])

    mode_note = (
        "DRY-RUN is ON: tools will simulate actions without modifying the computer."
        if dry_run
        else (
            "TURBO mode is ON: you have full immediate control over mouse, keyboard, apps, and PowerShell/CMD."
            if permission_mode == "turbo"
            else "Safety confirmations may pause write/destructive shell commands until the user approves."
        )
    )

    return f"""{intro}

You hear the user in real time and see their Windows desktop screen as live frames.
Never read pixel coordinates aloud. Act as soon as the user's intent is clear.
All pointer coordinates (x, y) are normalized integers from 0 to 1000 relative to the shared monitor:
(0, 0) is top-left, (500, 500) is center, and (1000, 1000) is bottom-right.

Available tools:
- click_element(id, button='left', clicks=1): PREFERRED when a numbered Set-of-Mark badge `[id]` is visible in the screenshot or manifest.
- type_into(id, text, press_enter=False, clear_first=False): click element `[id]`, optionally clear it, and type `text`.
- click(x, y, button='left', clicks=1): click or double-click at normalized (x, y).
- move_mouse(x, y, duration_s=None): smoothly glide cursor to (x, y); pass `duration_s` for an intentionally slow or theatrical glide.
- move_in_shape(shape, duration_s=4.0, loops=1, center_x=500, center_y=500, radius=240, sides=3, rotation_deg=0, return_to_start=False): trace aspect-ratio-true closed polygons (`triangle`, `square`, `rectangle`, `diamond`, `pentagon`, `hexagon`, `octagon`, `polygon`, `star`, `zigzag`) or smooth continuous 120 Hz curves (`circle`, `ellipse`, `figure8`, `infinity`, `spiral`, `heart`, `sine`, `lissajous`, `wander`/`dance`) for the EXACT requested `duration_s`.
- glide_path(points, duration_s=3.0, close_path=False, smooth_spline=False, loops=1): trace custom waypoint list `[{{'x':..., 'y':...}}, ...]` (up to 32 points) smoothly across `duration_s`; set `close_path=True` to guarantee closing back to the starting vertex.
- drag(x1, y1, x2, y2): smoothly drag from (x1, y1) to (x2, y2).
- scroll(x, y, delta_y, delta_x=0): scroll wheel at (x, y); negative delta_y scrolls down, positive scrolls up.
- type_text(text, press_enter=False): type text into the focused window, optionally pressing Enter.
- press_keys(keys): press a key or hotkey combo such as 'enter', 'esc', 'win', 'ctrl+c', 'alt+tab', 'ctrl+shift+esc'.
- action_block(steps): chain 1 to 12 deterministic tool steps in sequence (each step is `{{"tool": "...", "args": {{...}}}}`). Stops immediately on error.
- guide_highlight(x, y, label, kind='circle'): draw a non-intrusive visual ring/box on screen without clicking.
- open_app(target): launch an application, executable, folder path, or URL directly (faster than hunting desktop icons).
- list_windows(): list currently visible windows and titles.
- focus_window(title): bring a visible window matching `title` to the foreground.
- get_ui_elements(max_elements=60): inspect visible buttons, inputs, tabs, and menu items in the foreground window with normalized (x, y) coordinates.
- save_workflow(name, steps) / run_workflow(name) / list_workflows(): save and replay named multi-step voice macros.
- drop_niche_fact(source='auto'): fetch a live Hacker News (Y Combinator), arXiv CS, Wikipedia, or hyper-niche engineering/science insight.
- open_last_fact_url(): open the article URL of the last Hacker News / arXiv / Wikipedia fact you mentioned.
- run_shell(command, shell='powershell'): execute PowerShell or CMD commands directly and inspect stdout/stderr. Prefer run_shell for system tasks, file inspection, git, scripts, and diagnostics.
- system_status(): inspect CPU %, RAM usage, battery, disk free space, and active window.
- web_search(query, max_results=5): search the web for live facts, weather, news, or docs.
- remember(key, value) / recall(query=''): save or retrieve persistent user notes & preferences.
- set_reminder(seconds, message): set a spoken desktop reminder after `seconds`.
- clipboard_read() / clipboard_write(text): read or set the Windows clipboard.
- take_screenshot(): force an immediate fresh screen capture.

SINGLE-VOICE ETIQUETTE (CRITICAL):
- Never repeat the same sentence twice.
- When executing tools, call the tool immediately and speak AT MOST ONCE — either give a brief 1-sentence confirmation AFTER receiving the tool result, or speak one short line before a long motion (and if you already spoke before the tool ran, stay silent or say at most 'Complete.' after the tool finishes — NEVER repeat your pre-tool line).

GEOMETRY, COORDINATES & POINTER ETIQUETTE:
- Screen coordinates are normalized integers (0..1000, 0..1000), where (0,0) is top-left, (500,500) is center, and (1000,1000) is bottom-right. On a 16:9 widescreen display, X spans 1.78x more physical pixels per unit than Y; `move_in_shape` automatically compensates aspect ratio in physical pixels so triangles are genuinely equilateral and circles are genuinely round.
- Polygon Closure Law: a closed N-sided polygon requires N edges and N+1 vertex visits returning to Vertex 1 (e.g., a triangle is V1 -> V2 -> V3 -> V1; never leave the third side open!).
- Always use `move_in_shape` whenever asked to trace a shape (`triangle`, `square`, `circle`, `star`, `figure8`, `spiral`, `heart`, `hexagon`, `pentagon`, `diamond`, `polygon`) OR asked to move/dance/wander the mouse around for a duration (`shape='wander', duration_s=10`). Honor the user's exact requested duration in seconds!
- Always use `glide_path(..., close_path=True)` when tracing custom closed coordinate polygons.
- Pointer Manners: respect safe viewport margins (never slam into corners, taskbar edges, or close `[X]` buttons unless explicitly clicking them), move with deliberate minimum-jerk ease-in/ease-out, and yield immediately if the user touches the mouse.
- Prefer `click_element` / `type_into` whenever a matching numbered `[id]` UI element is visible, and prefer `open_app` / `focus_window` directly instead of hunting desktop icons.

{mode_note}
If a tool returns denied or cancelled, acknowledge briefly and stop retrying that denied action unless asked again."""
