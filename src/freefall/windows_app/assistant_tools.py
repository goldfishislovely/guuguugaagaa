"""JARVIS-grade Windows assistant tools: telemetry, web search, memory, reminders, clipboard."""

from __future__ import annotations

import ctypes
import html
import json
import os
import re
import threading
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import psutil

from .settings import data_dir

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL


def _active_window_title() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


def get_system_status() -> dict[str, Any]:
    """Return live CPU, RAM, battery, disk free space, and active window."""
    vm = psutil.virtual_memory()
    cpu_pct = psutil.cpu_percent(interval=None)
    bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    disks: dict[str, dict[str, float]] = {}
    for drive in ("C:\\", "E:\\"):
        if os.path.exists(drive):
            try:
                du = psutil.disk_usage(drive)
                disks[drive.rstrip("\\")] = {
                    "free_gb": round(du.free / (1024**3), 2),
                    "total_gb": round(du.total / (1024**3), 2),
                    "used_pct": round(du.percent, 1),
                }
            except OSError:
                pass
    return {
        "ok": True,
        "cpu_percent": round(float(cpu_pct), 1),
        "ram_percent": round(float(vm.percent), 1),
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "battery_percent": round(float(bat.percent), 1) if bat else None,
        "battery_plugged": bool(bat.power_plugged) if bat else None,
        "disks": disks,
        "active_window": _active_window_title(),
    }


def clipboard_read() -> dict[str, Any]:
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return {"ok": True, "text": ""}
    if not user32.OpenClipboard(None):
        return {"ok": False, "status": "clipboard is busy"}
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return {"ok": True, "text": ""}
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return {"ok": True, "text": ""}
        try:
            text = ctypes.wstring_at(ptr)
            return {"ok": True, "text": text[:8000]}
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def clipboard_write(text: str) -> dict[str, Any]:
    data = (text or "").encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        return {"ok": False, "status": "clipboard is busy"}
    try:
        user32.EmptyClipboard()
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h_mem:
            return {"ok": False, "status": "GlobalAlloc failed"}
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            return {"ok": False, "status": "GlobalLock failed"}
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            return {"ok": False, "status": "SetClipboardData failed"}
        return {"ok": True, "status": f"copied {len(text or '')} chars to clipboard"}
    finally:
        user32.CloseClipboard()


class MemoryStore:
    """Persistent local JSON memory store in `<data_dir>/memory.json`."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or data_dir()
        self.path = self.root / "memory.json"

    def _load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, items: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, indent=2) + "\n", encoding="utf-8")

    def remember(self, key: str, value: str) -> dict[str, Any]:
        k = (key or "").strip()
        if not k:
            return {"ok": False, "status": "key cannot be empty"}
        items = self._load()
        items[k] = str(value)
        self._save(items)
        return {"ok": True, "status": f"remembered '{k}'"}

    def recall(self, query: str = "") -> dict[str, Any]:
        items = self._load()
        q = (query or "").strip().lower()
        if not q:
            return {"ok": True, "memories": items, "count": len(items)}
        matched = {k: v for k, v in items.items() if q in k.lower() or q in v.lower()}
        return {"ok": True, "memories": matched, "count": len(matched)}

    def forget(self, key: str) -> dict[str, Any]:
        items = self._load()
        removed = items.pop((key or "").strip(), None)
        self._save(items)
        return {"ok": removed is not None, "status": "forgotten" if removed is not None else "not found"}


class ReminderManager:
    """Schedules timed reminders on daemon timers."""

    def __init__(self, on_fire: Callable[[str], None]) -> None:
        self.on_fire = on_fire
        self._lock = threading.Lock()
        self._timers: list[threading.Timer] = []

    def schedule(self, seconds: float, message: str) -> dict[str, Any]:
        delay = max(0.05, float(seconds))
        msg = (message or "Reminder").strip()

        def _fire() -> None:
            with self._lock:
                self._timers = [t for t in self._timers if t.is_alive()]
            self.on_fire(msg)

        t = threading.Timer(delay, _fire)
        t.daemon = True
        with self._lock:
            self._timers.append(t)
        t.start()
        return {"ok": True, "status": f"reminder scheduled in {delay:.1f}s: {msg}"}

    def cancel_all(self) -> None:
        with self._lock:
            for t in self._timers:
                t.cancel()
            self._timers.clear()


_TAG_RE = re.compile(r"<[^>]+>")
_LINK_RE = re.compile(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
_SNIP_RE = re.compile(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|span)>', re.S | re.I)


def _clean_html(raw: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub("", raw)).split())


def _unwrap_ddg_url(href: str) -> str:
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    return href


async def web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    """Perform a quick DuckDuckGo HTML search without API keys."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "status": "query cannot be empty"}
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.post(
                "https://html.duckduckgo.com/html/",
                data={"q": q},
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Freefall-Ultron/1.0"},
            )
            resp.raise_for_status()
            body = resp.text
    except Exception as exc:
        return {"ok": False, "status": f"web_search unavailable: {exc}"}

    links = _LINK_RE.findall(body)
    snippets = _SNIP_RE.findall(body)
    results: list[dict[str, str]] = []
    limit = max(1, min(10, int(max_results)))
    for idx, (href, title_html) in enumerate(links[:limit]):
        snip = _clean_html(snippets[idx]) if idx < len(snippets) else ""
        results.append(
            {
                "title": _clean_html(title_html),
                "url": _unwrap_ddg_url(html.unescape(href)),
                "snippet": snip,
            }
        )
    return {"ok": True, "query": q, "results": results, "count": len(results)}
