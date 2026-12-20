"""Privacy hard floors: auto-pause screen capture & actions on sensitive windows."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

_SENSITIVE_KEYWORDS = (
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "dashlane",
    "nordpass",
    "proton pass",
    "keeper security",
    "windows security",
    "user account control",
    "credential",
    "authenticator",
    "seed phrase",
    "recovery phrase",
    "recovery key",
    "private browsing",
    "incognito",
    "inprivate",
    "enter password",
    "sign in to your bank",
    "online banking",
    "paypal - log in",
    "wallet recovery",
)

_SENSITIVE_PROCS = (
    "1password.exe",
    "bitwarden.exe",
    "keepass.exe",
    "keepassxc.exe",
    "dashlane.exe",
    "nordpass.exe",
    "consent.exe",
    "credentialuibroker.exe",
)


def get_foreground_window_info() -> tuple[str, str]:
    """Return `(window_title, process_name)` for the active foreground window."""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            try:
                import psutil

                proc_name = psutil.Process(int(pid.value)).name() or ""
            except Exception:
                proc_name = ""
        return title, proc_name
    except Exception:
        return "", ""


class PrivacyGuard:
    """Blocks capture and automated inputs whenever a password manager, UAC, or private window is active."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = bool(enabled)

    def check(self, window_title: str, process_name: str = "") -> tuple[bool, str]:
        if not self.enabled:
            return False, ""
        title_l = (window_title or "").strip().lower()
        proc_l = (process_name or "").strip().lower()
        for sp in _SENSITIVE_PROCS:
            if proc_l == sp or proc_l.endswith("\\" + sp):
                return True, f"Sensitive process active ({sp})"
        for kw in _SENSITIVE_KEYWORDS:
            if kw in title_l:
                return True, f"Sensitive window active ({kw})"
        return False, ""

    def check_foreground(self) -> tuple[bool, str]:
        if not self.enabled:
            return False, ""
        title, proc_name = get_foreground_window_info()
        return self.check(title, proc_name)
