"""Native diagnostics (`--doctor`) for FREEFALL // ULTRON."""

from __future__ import annotations

import ctypes
import json
import socket
from typing import Any

from .._win32 import ensure_dpi_aware
from .audio_io import list_audio_devices
from .executor import list_monitors
from .privacy import PrivacyGuard
from .settings import AppSettings, SecretsStore


def collect_diagnostics(settings: AppSettings, secrets: SecretsStore) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    # 1. DPI awareness & monitors
    try:
        ensure_dpi_aware()
        mons = list_monitors()
        detail = ", ".join(f"{m.width}x{m.height}@({m.left},{m.top})" for m in mons) or "none"
        checks.append({"name": "Monitors", "ok": bool(mons), "detail": detail})
    except Exception as exc:
        checks.append({"name": "Monitors", "ok": False, "detail": str(exc)})

    # 2. Win32 SendInput availability
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        ok = hasattr(user32, "SendInput") and hasattr(user32, "SetWindowDisplayAffinity")
        checks.append({"name": "Win32 Input & Capture Exclusion", "ok": ok, "detail": "SendInput + WDA_EXCLUDEFROMCAPTURE"})
    except Exception as exc:
        checks.append({"name": "Win32 Input & Capture Exclusion", "ok": False, "detail": str(exc)})

    # 3. Windows 1 ms high-res timer
    try:
        winmm = ctypes.WinDLL("winmm")
        ok = hasattr(winmm, "timeBeginPeriod") and hasattr(winmm, "timeEndPeriod")
        checks.append({"name": "120 Hz High-Res Timer", "ok": ok, "detail": "winmm timeBeginPeriod(1)"})
    except Exception as exc:
        checks.append({"name": "120 Hz High-Res Timer", "ok": False, "detail": str(exc)})

    # 4. Windows UI Automation
    try:
        import comtypes  # noqa: F401
        import comtypes.client  # noqa: F401

        checks.append({"name": "Windows UI Automation (SoM)", "ok": True, "detail": "comtypes + UIAutomationCore.dll"})
    except Exception as exc:
        checks.append({"name": "Windows UI Automation (SoM)", "ok": False, "detail": str(exc)})

    # 5. Audio I/O
    try:
        in_devs, out_devs = list_audio_devices()
        checks.append(
            {
                "name": "Audio I/O",
                "ok": bool(in_devs and out_devs),
                "detail": f"{len(in_devs)} input / {len(out_devs)} output devices",
            }
        )
    except Exception as exc:
        checks.append({"name": "Audio I/O", "ok": False, "detail": str(exc)})

    # 6. PrivacyGuard
    pg = PrivacyGuard(enabled=settings.privacy_guard_enabled)
    blocked, _ = pg.check("1Password Vault", "1password.exe")
    checks.append(
        {
            "name": "PrivacyGuard",
            "ok": (blocked if settings.privacy_guard_enabled else True),
            "detail": "enabled" if settings.privacy_guard_enabled else "disabled",
        }
    )

    # 7. GEMINI_API_KEY presence (boolean only — NEVER prints secret value!)
    has_key = bool(secrets.get("GEMINI_API_KEY"))
    checks.append({"name": "GEMINI_API_KEY", "ok": has_key, "detail": "present" if has_key else "missing"})

    # 8. Gemini endpoint reachability
    try:
        with socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=4.0):
            checks.append({"name": "Gemini Endpoint", "ok": True, "detail": "generativelanguage.googleapis.com:443 reachable"})
    except Exception as exc:
        checks.append({"name": "Gemini Endpoint", "ok": False, "detail": str(exc)})

    all_ok = all(c["ok"] for c in checks)
    return {"status": "ok" if all_ok else "degraded", "checks": checks}


def run_doctor(settings: AppSettings, secrets: SecretsStore, *, as_json: bool = False) -> int:
    report = collect_diagnostics(settings, secrets)
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(f"FREEFALL // ULTRON Doctor — {report['status'].upper()}")
        for c in report["checks"]:
            mark = "OK  " if c["ok"] else "FAIL"
            print(f"  [{mark}] {c['name']}: {c['detail']}")
    return 0 if report["status"] == "ok" else 1
