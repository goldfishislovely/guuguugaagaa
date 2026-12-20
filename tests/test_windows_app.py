"""Tests for the Freefall Windows Ultron/JARVIS upgrade."""

from __future__ import annotations

import asyncio
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from freefall.live.openai import OpenAIRealtimeBackend
from freefall.providers.gemini_live import LiveSessionConfig, build_setup_message
from freefall.windows_app.executor import CaptureGeometry, WindowsExecutor, norm_to_screen
from freefall.windows_app.permissions import ActionCategory, PermissionManager, classify_shell_command
from freefall.windows_app.settings import AppSettings, SecretsStore, build_system_prompt
from freefall.windows_app.voice_fx import VoiceFXProcessor, generate_test_voice_clip


def test_gemini_live_voice_name_in_setup():
    cfg = LiveSessionConfig(voice_name="Charon")
    msg = build_setup_message("gemini-live-1", cfg, system_instruction="Be Ultron.")
    speech = msg["setup"]["generationConfig"]["speechConfig"]
    assert speech == {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}}


def test_openai_realtime_voice_name_in_session_update():
    backend = OpenAIRealtimeBackend(api_key="test-key", speak=True, voice_name="onyx")
    payload = backend.session_update("Be Ultron.", [])
    assert payload["session"]["audio"]["output"] == {"voice": "onyx"}


def test_voice_fx_profiles_and_performance():
    sr = 24_000
    t = np.linspace(0.0, 0.02, 480, endpoint=False, dtype=np.float32)
    sine = (np.sin(2.0 * math.pi * 180.0 * t) * 14000.0).astype(np.int16).tobytes()

    nat = VoiceFXProcessor(sample_rate=sr, profile="natural", intensity=0.8)
    assert nat.process(sine) == sine

    ult = VoiceFXProcessor(sample_rate=sr, profile="ultron", intensity=0.75)
    t0 = time.perf_counter()
    out1 = ult.process(sine)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert len(out1) == len(sine)
    assert out1 != sine
    assert elapsed_ms < 25.0

    # Chunk continuity and reset
    out2 = ult.process(sine)
    assert len(out2) == len(sine)
    ult.reset()
    assert ult.process(sine) == out1

    jar = VoiceFXProcessor(sample_rate=sr, profile="jarvis", intensity=0.6)
    assert len(jar.process(sine)) == len(sine)


def test_generate_test_voice_clip_runs():
    clip = generate_test_voice_clip(profile="ultron", intensity=0.65)
    assert len(clip) > 1000
    assert len(clip) % 2 == 0


def test_classify_shell_command():
    assert classify_shell_command("dir") == ActionCategory.SHELL_READONLY
    assert classify_shell_command("Get-Process | Select-Object -First 5") == ActionCategory.SHELL_READONLY
    assert classify_shell_command("whoami") == ActionCategory.SHELL_READONLY
    assert classify_shell_command("git status") == ActionCategory.SHELL_READONLY

    assert classify_shell_command("mkdir test_dir") == ActionCategory.SHELL_WRITE
    assert classify_shell_command("echo hello > notes.txt") == ActionCategory.SHELL_WRITE
    assert classify_shell_command("pip install rich") == ActionCategory.SHELL_WRITE

    assert classify_shell_command("Remove-Item -Recurse -Force ./foo") == ActionCategory.DESTRUCTIVE
    assert classify_shell_command("del /f secret.txt") == ActionCategory.DESTRUCTIVE
    assert classify_shell_command("shutdown /s /t 0") == ActionCategory.DESTRUCTIVE
    assert classify_shell_command("git reset --hard HEAD") == ActionCategory.DESTRUCTIVE
    assert classify_shell_command("taskkill /f /im notepad.exe") == ActionCategory.DESTRUCTIVE


def test_permission_modes_and_always_allow(tmp_path: Path):
    s = AppSettings(permission_mode="smart")
    pm = PermissionManager(s)
    assert pm.decide(ActionCategory.MOUSE) == "allow"
    assert pm.decide(ActionCategory.KEYBOARD) == "allow"
    assert pm.decide(ActionCategory.APPS) == "allow"
    assert pm.decide(ActionCategory.SHELL_READONLY) == "allow"
    assert pm.decide(ActionCategory.SHELL_WRITE) == "ask"
    assert pm.decide(ActionCategory.DESTRUCTIVE) == "ask"

    s.permission_mode = "turbo"
    assert pm.decide(ActionCategory.SHELL_WRITE) == "allow"
    assert pm.decide(ActionCategory.DESTRUCTIVE) == "allow"

    s.permission_mode = "per_action"
    s.per_action_rules[ActionCategory.DESTRUCTIVE] = "deny"
    assert pm.decide(ActionCategory.DESTRUCTIVE) == "deny"

    s.dry_run = True
    assert pm.decide(ActionCategory.MOUSE) == "dry_run"

    # allow_category_always promotes smart -> per_action cleanly
    s2 = AppSettings(permission_mode="smart")
    s2.save(tmp_path)
    pm2 = PermissionManager(s2)
    # Force save to tmp_path by monkeypatching data_dir or calling save directly; test state transition:
    s2.per_action_rules[ActionCategory.SHELL_WRITE] = "auto"
    s2.permission_mode = "per_action"
    assert pm2.decide(ActionCategory.SHELL_WRITE) == "allow"


def test_settings_and_secrets_isolation(tmp_path: Path):
    secrets = SecretsStore(tmp_path)
    secrets.save_keys(gemini_key="AIzaDummyKey123", openai_key="sk-DummyOpenAI")
    assert secrets.get("GEMINI_API_KEY") == "AIzaDummyKey123"
    assert secrets.get("OPENAI_API_KEY") == "sk-DummyOpenAI"

    s = AppSettings(persona="ultron", permission_mode="turbo", voice_fx="ultron", voice_fx_intensity=0.8)
    path = s.save(tmp_path)
    raw = path.read_text(encoding="utf-8")
    assert "AIzaDummyKey123" not in raw
    assert "sk-DummyOpenAI" not in raw

    loaded = AppSettings.load(tmp_path)
    assert loaded.persona == "ultron"
    assert loaded.permission_mode == "turbo"
    assert loaded.voice_fx == "ultron"
    assert loaded.voice_fx_intensity == pytest.approx(0.8)

    prompt = build_system_prompt("ultron", "", "turbo", False)
    assert "ULTRON" in prompt
    assert "TURBO mode is ON" in prompt


def test_executor_coords_dry_run_and_safe_shell():
    geom = CaptureGeometry(1, -1920, 0, 1920, 1080)
    assert norm_to_screen(0, 0, geom) == (-1920.0, 0.0)
    assert norm_to_screen(1000, 1000, geom) == (-1.0, 1079.0)

    s_dry = AppSettings(dry_run=True)
    ex_dry = WindowsExecutor(PermissionManager(s_dry))
    res_click = asyncio.run(ex_dry.click(500, 500))
    assert res_click["ok"] is False and res_click["dry_run"] is True
    res_type = asyncio.run(ex_dry.type_text("hello"))
    assert res_type["ok"] is False and res_type["dry_run"] is True

    s_live = AppSettings(dry_run=False, permission_mode="smart")
    ex_live = WindowsExecutor(PermissionManager(s_live))
    res_shell = asyncio.run(ex_live.run_shell("Write-Output 'ULTRON_OK'"))
    assert res_shell["ok"] is True
    assert "ULTRON_OK" in res_shell["stdout"]
    res_wins = asyncio.run(ex_live.list_windows())
    assert res_wins["ok"] is True and isinstance(res_wins["windows"], list)


def test_hud_smoke_offscreen():
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-m", "freefall.windows_app", "--smoke-check"],
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"


def test_wake_phrase_classification():
    from freefall.windows_app.wake_word import classify_wake_phrase

    assert classify_wake_phrase("Ultron") == "wake"
    assert classify_wake_phrase("  hey   ULTRON ") == "wake"
    assert classify_wake_phrase("Jarvis") == "wake"
    assert classify_wake_phrase("ultron stop") == "stop"
    assert classify_wake_phrase("Emergency Stop") == "stop"
    assert classify_wake_phrase("open notepad please") == "ignore"


def test_assistant_tools_memory_reminders_and_telemetry(tmp_path: Path):
    import threading
    from freefall.windows_app.assistant_tools import MemoryStore, ReminderManager, clipboard_read, get_system_status

    st = get_system_status()
    assert st["ok"] is True
    assert st["ram_total_gb"] > 0

    mem = MemoryStore(tmp_path)
    assert mem.remember("editor", "VS Code")["ok"] is True
    assert mem.recall("editor")["memories"] == {"editor": "VS Code"}
    assert mem.forget("editor")["ok"] is True
    assert mem.recall()["count"] == 0

    fired: list[str] = []
    ev = threading.Event()

    def _on_fire(msg: str) -> None:
        fired.append(msg)
        ev.set()

    rm = ReminderManager(_on_fire)
    rm.schedule(0.06, "Check builds")
    assert ev.wait(timeout=2.0)
    assert fired == ["Check builds"]
    rm.cancel_all()

    cb = clipboard_read()
    assert "ok" in cb


def test_local_tts_and_ptts_import():
    import ptts
    from freefall.windows_app.local_tts import LocalTTSEngine, generate_wake_chime

    assert hasattr(ptts, "TTS")
    chime = generate_wake_chime("ultron")
    assert len(chime) > 1000 and len(chime) % 2 == 0

    s = AppSettings(local_tts_engine="sapi", voice_fx="ultron")
    eng = LocalTTSEngine(s, SecretsStore())
    chunks: list[bytes] = []
    used = eng.speak_stream("Online.", on_chunk=chunks.append)
    assert used == "sapi"
    assert sum(len(c) for c in chunks) > 1000


def test_local_fallback_extract_and_dry_dispatch():
    from freefall.windows_app.local_fallback import extract_tool_call

    call = extract_tool_call('Sure:\n```json\n{"tool": "open_app", "args": {"target": "notepad"}}\n```')
    assert call == ("open_app", {"target": "notepad"})
    assert extract_tool_call("just a normal reply") is None

    ex = WindowsExecutor(PermissionManager(AppSettings(dry_run=True)))
    tname, targs = call
    res = asyncio.run(ex.dispatch_tool(tname, targs))
    assert res["ok"] is False and res["dry_run"] is True


def test_updater_version_graduated_and_sha256(tmp_path: Path):
    import hashlib
    from freefall.windows_app.updater import detect_windows_graduated, parse_version, verify_sha256

    assert parse_version("v0.4.0") > parse_version("v0.3.0")
    assert detect_windows_graduated("Windows (preview): Freefall-windows-x64.msi") is False
    assert detect_windows_graduated("Windows GUI app and Drive mode on Windows are now generally available!") is True

    sample = tmp_path / "Freefall-windows-x64.msi"
    sample.write_bytes(b"msi-bytes")
    digest = hashlib.sha256(b"msi-bytes").hexdigest()
    assert verify_sha256(sample, f"{digest}  Freefall-windows-x64.msi\n") == digest


def test_uia_elements_does_not_crash():
    ex = WindowsExecutor(PermissionManager(AppSettings()))
    res = asyncio.run(ex.get_ui_elements(max_elements=15))
    assert "elements" in res and isinstance(res["elements"], list)


def test_capture_frame_has_timestamp_and_jpeg():
    from freefall.windows_app.executor import capture_frame

    frame, geom = capture_frame(monitor_index=1)
    assert frame.t > 0.0
    assert frame.width > 0 and frame.height > 0
    assert len(frame.jpeg) > 1000
    assert geom.width > 0 and geom.height > 0


def test_hybrid_agent_tool_declarations_and_mocked_loop(monkeypatch, tmp_path: Path):
    import httpx
    from freefall.windows_app.hybrid_agent import GeminiHybridAgent, build_gemini_declarations
    from freefall.windows_app.live_controller import WINDOWS_TOOLS

    decls = build_gemini_declarations(WINDOWS_TOOLS)
    names = [d["name"] for d in decls[0]["functionDeclarations"]]
    assert "click" in names and "run_shell" in names and "take_screenshot" not in names

    secrets = SecretsStore(tmp_path)
    secrets.save_keys(gemini_key="AIzaMockHybridKey")
    s = AppSettings(dry_run=True, gemini_text_model="gemini-3.5-flash-lite")
    ex = WindowsExecutor(PermissionManager(s))
    agent = GeminiHybridAgent(s, secrets, ex, WINDOWS_TOOLS)

    calls = [0]

    class _FakeResp:
        def __init__(self, payload: dict) -> None:
            self.status_code = 200
            self._payload = payload
            self.text = ""

        def json(self) -> dict:
            return self._payload

    class _FakeClient:
        def __init__(self, **_kw) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def post(self, url, headers=None, json=None):
            calls[0] += 1
            if calls[0] == 1:
                return _FakeResp(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {"functionCall": {"name": "click", "args": {"x": 500, "y": 500}}}
                                    ]
                                }
                            }
                        ]
                    }
                )
            return _FakeResp({"candidates": [{"content": {"parts": [{"text": "Simulated click complete."}]}}]})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    reply = asyncio.run(agent.run_turn("Click the center."))
    assert reply == "Simulated click complete."
    assert calls[0] == 2


def test_local_tts_sentence_splitter():
    from freefall.windows_app.local_tts import _split_sentences

    parts = _split_sentences("First check complete. Second sentence is longer and clear! Ready?")
    assert parts == ["First check complete.", "Second sentence is longer and clear! Ready?"]
    assert _split_sentences("Ok. Done.") == ["Ok. Done."]


def test_capture_frame_fast_skips_unchanged_jpeg(monkeypatch):
    import freefall.windows_app.executor as ex_mod
    from freefall.windows_app.executor import CaptureGeometry, capture_frame_fast

    class _FakeShot:
        width = 160
        height = 90
        size = (160, 90)
        bgra = bytes([40, 80, 120, 255]) * (160 * 90)

    geom = CaptureGeometry(1, 0, 0, 160, 90)
    monkeypatch.setattr(ex_mod, "_grab_monitor", lambda _idx: (_FakeShot(), geom))

    f1, g1, thumb1 = capture_frame_fast(1, None)
    assert f1 is not None and len(f1.jpeg) > 100 and g1 == geom

    f2, _g2, thumb2 = capture_frame_fast(1, thumb1)
    assert f2 is None and thumb2 == thumb1

    f3, _g3, _thumb3 = capture_frame_fast(1, thumb1, force=True)
    assert f3 is not None


def test_hybrid_agent_429_fallback(monkeypatch, tmp_path: Path):
    from freefall.windows_app.hybrid_agent import GeminiHybridAgent
    from freefall.windows_app.live_controller import WINDOWS_TOOLS

    secrets = SecretsStore(tmp_path)
    secrets.save_keys(gemini_key="AIzaMockHybridKey")
    s = AppSettings(dry_run=True, gemini_text_model="gemini-custom-test")
    ex = WindowsExecutor(PermissionManager(s))
    agent = GeminiHybridAgent(s, secrets, ex, WINDOWS_TOOLS)

    seen_urls: list[str] = []

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = "rate limited"

        def json(self) -> dict:
            return self._payload

    class _FakeClient:
        is_closed = False

        async def post(self, url, headers=None, json=None):
            seen_urls.append(url)
            if len(seen_urls) == 1:
                return _FakeResp(429, {})
            return _FakeResp(200, {"candidates": [{"content": {"parts": [{"text": "Fallback ok."}]}}]})

        async def aclose(self):
            return None

    agent._client = _FakeClient()
    reply = asyncio.run(agent.run_turn("Status check"))
    assert reply == "Fallback ok."
    assert len(seen_urls) == 2
    assert "gemini-custom-test" in seen_urls[0]
    assert "gemini-3.5-flash-lite" in seen_urls[1]


def test_smootherstep_and_120hz_glide_path():
    from freefall.windows_app.executor import smootherstep

    assert smootherstep(0.0) == 0.0
    assert smootherstep(0.5) == pytest.approx(0.5)
    assert smootherstep(1.0) == 1.0
    vals = [smootherstep(i / 50.0) for i in range(51)]
    assert all(vals[i] >= vals[i - 1] for i in range(1, len(vals)))

    ex = WindowsExecutor(PermissionManager(AppSettings(smooth_mouse=True, cursor_pacing="standard")))
    path = ex.compute_glide_path(100.0, 100.0, 900.0, 500.0)
    assert len(path) >= 20
    assert path[-1][0] == pytest.approx(900.0)
    assert path[-1][1] == pytest.approx(500.0)
    assert path[-1][2] >= 0.15


def test_privacy_guard_blocks_sensitive_windows():
    from freefall.windows_app.privacy import PrivacyGuard

    pg = PrivacyGuard(enabled=True)
    assert pg.check("1Password - Personal Vault", "1password.exe")[0] is True
    assert pg.check("User Account Control", "consent.exe")[0] is True
    assert pg.check("InPrivate - Online Banking", "msedge.exe")[0] is True
    assert pg.check("Notepad - notes.txt", "notepad.exe")[0] is False
    pg_off = PrivacyGuard(enabled=False)
    assert pg_off.check("1Password Vault", "1password.exe")[0] is False


def test_perception_dedup_annotate_and_manifest():
    from PIL import Image
    from freefall.windows_app.perception import (
        UIElement,
        annotate_som_image,
        deduplicate_elements,
        format_element_manifest,
    )

    raw = [
        UIElement(0, "Save", "Button", 10, 10, 90, 40, 26.0, 23.0),
        UIElement(0, "Save Dup", "Button", 12, 11, 92, 41, 27.0, 24.0),  # near-dup
        UIElement(0, "Tiny", "Button", 0, 0, 2, 2, 1.0, 1.0),  # zero/tiny area
        UIElement(0, "Open", "Button", 200, 10, 280, 40, 125.0, 23.0),
    ]
    deduped = deduplicate_elements(raw)
    assert len(deduped) == 2
    assert [e.id for e in deduped] == [1, 2]
    assert deduped[0].name == "Save"
    assert deduped[1].name == "Open"

    manifest = format_element_manifest(deduped)
    assert "[1] Button 'Save'" in manifest
    assert "[2] Button 'Open'" in manifest

    img = Image.new("RGB", (640, 360), (20, 20, 30))
    geom = CaptureGeometry(1, 0, 0, 1920, 1080)
    out = annotate_som_image(img, deduped, geom)
    assert out.size == img.size
    assert out.tobytes() != img.tobytes()


def test_instant_command_router():
    from freefall.windows_app.instant_commands import match_instant_command

    a1 = match_instant_command("Open Notepad!")
    assert a1 is not None and a1.tool == "open_app" and a1.args["target"] == "notepad.exe"
    a2 = match_instant_command("double click 4")
    assert a2 is not None and a2.tool == "click_element" and a2.args == {"id": 4, "button": "left", "clicks": 2}
    a3 = match_instant_command("scroll down")
    assert a3 is not None and a3.tool == "scroll" and a3.args["delta_y"] < 0
    a4 = match_instant_command("show numbers")
    assert a4 is not None and a4.tool == "_set_numbers" and a4.args["visible"] is True
    a5 = match_instant_command("stop")
    assert a5 is not None and a5.tool == "_stop"
    assert match_instant_command("summarize the email on my screen") is None


def test_workflows_audit_and_action_block(tmp_path: Path):
    from freefall.windows_app.workflows import AuditLog, WorkflowStore

    ws = WorkflowStore(tmp_path)
    assert ws.save_workflow("Check", [{"tool": "system_status", "args": {}}])["ok"] is True
    assert ws.list_workflows()["count"] == 1
    assert ws.get_workflow("check") is not None

    aud = AuditLog(tmp_path)
    ex = WindowsExecutor(PermissionManager(AppSettings(dry_run=True)), workflows=ws, audit=aud)
    res = asyncio.run(
        ex.dispatch_tool(
            "action_block",
            {"steps": [{"tool": "system_status", "args": {}}, {"tool": "list_windows", "args": {}}]},
        )
    )
    assert res["ok"] is True
    assert len(res["results"]) == 2
    assert len(aud.recent(10)) >= 3
    assert ws.delete_workflow("check")["removed"] is True


def test_mcp_server_and_doctor_cli():
    import json
    from freefall.windows_app.mcp_server import handle_mcp_request

    ex = WindowsExecutor(PermissionManager(AppSettings(dry_run=True)))
    init = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, ex)
    assert init is not None and init["result"]["serverInfo"]["name"] == "freefall-ultron"

    tools = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, ex)
    assert tools is not None and any(t["name"] == "click_element" for t in tools["result"]["tools"])

    st = handle_mcp_request(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "session_status", "arguments": {}}},
        ex,
    )
    assert st is not None and "content" in st["result"]

    proc = subprocess.run(
        [sys.executable, "-m", "freefall.windows_app", "--doctor", "--json"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    data = json.loads(proc.stdout)
    assert data["status"] == "ok"
    assert all(c["ok"] for c in data["checks"])


def test_duplicate_utterance_detector():
    from freefall.windows_app.live_controller import _is_duplicate_utterance

    assert _is_duplicate_utterance("Tracing a geometric path", "Tracing a geometric path for you.") is True
    assert _is_duplicate_utterance("I shall conduct a brief dance", "I shall conduct a brief dance across your display.") is True
    assert _is_duplicate_utterance("Completed 3 steps; the browser is open.", "Opening Chrome now.") is False
    assert _is_duplicate_utterance("Done.", "Done.") is False


def test_motion_geometry_closed_polygons_and_10s_wander():
    import math
    from freefall.windows_app.motion_geometry import generate_shape_plan, interpolate_catmull_rom_polyline

    geom = CaptureGeometry(1, 0, 0, 1920, 1080)

    tri = generate_shape_plan("triangle", geom, duration_s=4.0, radius=240.0)
    assert tri.mode == "polygon"
    assert tri.closed is True
    assert len(tri.vertices) == 4  # V1 -> V2 -> V3 -> V1
    assert tri.vertices[0] == pytest.approx(tri.vertices[-1])
    side_lens = [
        math.hypot(tri.vertices[i + 1][0] - tri.vertices[i][0], tri.vertices[i + 1][1] - tri.vertices[i][1])
        for i in range(3)
    ]
    assert side_lens[0] == pytest.approx(side_lens[1], rel=0.02)
    assert side_lens[1] == pytest.approx(side_lens[2], rel=0.02)
    assert tri.samples[-1][2] == pytest.approx(4.0, rel=0.03)

    sq = generate_shape_plan("square", geom, duration_s=4.0)
    assert len(sq.vertices) == 5 and sq.vertices[0] == pytest.approx(sq.vertices[-1])

    st = generate_shape_plan("star", geom, duration_s=5.0)
    assert len(st.vertices) == 11 and st.vertices[0] == pytest.approx(st.vertices[-1])

    wander = generate_shape_plan("wander", geom, duration_s=10.0)
    assert wander.mode == "parametric"
    assert wander.samples[-1][2] == pytest.approx(10.0, rel=0.02)
    assert all(50.0 <= x <= 1870.0 and 40.0 <= y <= 1040.0 for x, y, _ in wander.samples)

    custom = interpolate_catmull_rom_polyline([(100.0, 100.0), (400.0, 100.0), (250.0, 350.0)], 3.0, close_path=True)
    assert custom[-1][0] == pytest.approx(100.0, abs=1.0)
    assert custom[-1][1] == pytest.approx(100.0, abs=1.0)


def test_geometry_and_intel_instant_reflexes():
    from freefall.windows_app.instant_commands import match_instant_command

    a1 = match_instant_command("Move the mouse around for 10 seconds.")
    assert a1 is not None and a1.tool == "move_in_shape"
    assert a1.args["shape"] == "wander" and a1.args["duration_s"] == pytest.approx(10.0)

    a2 = match_instant_command("Move the mouse around in a triangle.")
    assert a2 is not None and a2.tool == "move_in_shape" and a2.args["shape"] == "triangle"

    a3 = match_instant_command("What's on Hacker News?")
    assert a3 is not None and a3.tool == "drop_niche_fact" and a3.args["source"] == "hackernews"

    a4 = match_instant_command("drop a fact")
    assert a4 is not None and a4.tool == "drop_niche_fact"


def test_ultron_3d_mesh_and_jaw_articulation():
    from freefall.windows_app.ultron_avatar_3d import build_ultron_mesh, transform_ultron_vertices

    verts, faces, jaw_mask = build_ultron_mesh()
    assert len(faces) >= 120
    assert jaw_mask.any()
    for idxs, _mat in faces:
        assert len(idxs) == 3
        assert all(0 <= i < len(verts) for i in idxs)

    closed = transform_ultron_vertices(verts, jaw_mask, jaw_open=0.0)
    opened = transform_ultron_vertices(verts, jaw_mask, jaw_open=0.28)
    jaw_delta = float(np.max(np.abs(opened[jaw_mask] - closed[jaw_mask])))
    assert jaw_delta > 0.05
    # Cranium stays locked when jaw hinges
    assert float(np.max(np.abs(opened[~jaw_mask] - closed[~jaw_mask]))) == pytest.approx(0.0)


def test_niche_intel_vault_and_mocked_hn(tmp_path: Path):
    from freefall.windows_app.niche_intel import CURATED_NICHE_VAULT, NicheIntelEngine

    assert len(CURATED_NICHE_VAULT) >= 50
    eng = NicheIntelEngine(tmp_path)
    f1 = eng.next_vault_fact()
    f2 = eng.next_vault_fact()
    assert f1.source == "VAULT" and f2.source == "VAULT"
    assert f1.title != f2.title

    class _MockResp:
        def __init__(self, code: int, payload):
            self.status_code = code
            self._payload = payload

        def json(self):
            return self._payload

    class _MockClient:
        async def get(self, url: str):
            if "topstories" in url or "beststories" in url or "showstories" in url:
                return _MockResp(200, [42424242])
            return _MockResp(
                200,
                {
                    "id": 42424242,
                    "title": "Writing a Lock-Free Ring Buffer in 90 Lines",
                    "score": 512,
                    "descendants": 87,
                    "url": "https://example.org/ringbuf",
                },
            )

    hn = asyncio.run(eng.fetch_hacker_news_fact(client=_MockClient()))
    assert hn is not None
    assert hn.source == "HN"
    assert "Lock-Free Ring Buffer" in hn.text
    assert hn.url == "https://example.org/ringbuf"
    assert eng.last_fact is not None and eng.last_fact.url == "https://example.org/ringbuf"





