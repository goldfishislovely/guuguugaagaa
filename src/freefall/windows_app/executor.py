"""Windows desktop executor: screen capture, Win32 SendInput mouse/keyboard, apps, and shell."""

from __future__ import annotations

import asyncio
import ctypes
import io
import os
import subprocess
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import mss
import numpy as np
from PIL import Image

from .._win32 import ensure_dpi_aware
from ..act.events import OSEvent
from ..act.interrupt_win import WM_QUIT, run_hook
from ..act.keys import MODIFIERS, parse_combo
from ..act.windows import WindowsBackend
from ..types import Frame
from .assistant_tools import (
    MemoryStore,
    ReminderManager,
    clipboard_read,
    clipboard_write,
    get_system_status,
    web_search,
)
from .motion_geometry import (
    generate_shape_plan,
    interpolate_catmull_rom_polyline,
    smootherstep,
)
from .niche_intel import NicheIntelEngine
from .perception import (
    UIElement,
    annotate_som_image,
    collect_uia_elements,
    format_element_manifest,
)
from .permissions import ActionCategory, PermissionManager, classify_shell_command
from .privacy import PrivacyGuard, get_foreground_window_info
from .settings import repo_root
from .workflows import AuditLog, WorkflowStore

ConfirmCallback = Callable[[str, str, str], Awaitable[bool]]
VisualActionCallback = Callable[[float, float, str], None]
CursorTrailCallback = Callable[[float, float], None]
GuideActionCallback = Callable[[float, float, str, str], None]


class _HighResTimer:
    """Scoped Windows 1 ms multimedia timer for jitter-free 120 Hz cursor gliding."""

    def __init__(self) -> None:
        self._active = False
        self._winmm: Any = None

    def __enter__(self) -> "_HighResTimer":
        try:
            self._winmm = ctypes.WinDLL("winmm")
            self._active = int(self._winmm.timeBeginPeriod(1)) == 0
        except Exception:
            self._active = False
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._active and self._winmm is not None:
            try:
                self._winmm.timeEndPeriod(1)
            except Exception:
                pass
            self._active = False

VK_ESCAPE = 0x1B
SW_RESTORE = 9

user32 = ctypes.WinDLL("user32", use_last_error=True)
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


@dataclass(frozen=True)
class CaptureGeometry:
    monitor_index: int
    left: int
    top: int
    width: int
    height: int


_mss_tls = threading.local()


def _get_mss() -> mss.MSS:
    sct = getattr(_mss_tls, "sct", None)
    if sct is None:
        sct = mss.MSS()
        _mss_tls.sct = sct
    return sct


def _reset_mss() -> mss.MSS:
    old = getattr(_mss_tls, "sct", None)
    if old is not None:
        try:
            old.close()
        except Exception:
            pass
    sct = mss.MSS()
    _mss_tls.sct = sct
    return sct


def list_monitors() -> list[CaptureGeometry]:
    """Return physical virtual-screen monitor rectangles (1-indexed)."""
    ensure_dpi_aware()
    out: list[CaptureGeometry] = []
    sct = _get_mss()
    try:
        mons = sct.monitors
    except Exception:
        sct = _reset_mss()
        mons = sct.monitors
    for idx, m in enumerate(mons[1:], start=1):
        out.append(
            CaptureGeometry(
                monitor_index=idx,
                left=int(m["left"]),
                top=int(m["top"]),
                width=int(m["width"]),
                height=int(m["height"]),
            )
        )
    return out


def _grab_monitor(monitor_index: int) -> tuple[Any, CaptureGeometry]:
    ensure_dpi_aware()
    sct = _get_mss()
    try:
        monitors = sct.monitors
        if len(monitors) <= 1:
            raise RuntimeError("No display monitors detected")
        idx = max(1, min(int(monitor_index), len(monitors) - 1))
        mon = monitors[idx]
        shot = sct.grab(mon)
    except Exception:
        sct = _reset_mss()
        monitors = sct.monitors
        if len(monitors) <= 1:
            raise RuntimeError("No display monitors detected")
        idx = max(1, min(int(monitor_index), len(monitors) - 1))
        mon = monitors[idx]
        shot = sct.grab(mon)
    geom = CaptureGeometry(
        monitor_index=idx,
        left=int(mon["left"]),
        top=int(mon["top"]),
        width=int(mon["width"]),
        height=int(mon["height"]),
    )
    return shot, geom


def _encode_shot(shot: Any, geom: CaptureGeometry, max_edge: int, quality: int) -> Frame:
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    if max(img.width, img.height) > max_edge:
        scale = max_edge / max(img.width, img.height)
        new_size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        img = img.resize(new_size, Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return Frame(
        jpeg=buf.getvalue(),
        width=img.width,
        height=img.height,
        t=time.monotonic(),
        meta={"monitor": geom.monitor_index},
    )


def capture_frame(monitor_index: int = 1, max_edge: int = 1280, quality: int = 72) -> tuple[Frame, CaptureGeometry]:
    """Capture the selected monitor as a scaled JPEG Frame plus its physical bounds."""
    shot, geom = _grab_monitor(monitor_index)
    return _encode_shot(shot, geom, max_edge=max_edge, quality=quality), geom


def _shot_thumb(shot: Any) -> bytes:
    """Fast 80x45 grayscale thumbnail directly from raw BGRA shot buffer (no JPEG encoding)."""
    arr = np.frombuffer(shot.bgra, dtype=np.uint8).reshape((shot.height, shot.width, 4))
    step_y = max(1, shot.height // 45)
    step_x = max(1, shot.width // 80)
    sub = arr[::step_y, ::step_x, :3]
    gray = (sub[:, :, 2].astype(np.uint16) * 77 + sub[:, :, 1].astype(np.uint16) * 150 + sub[:, :, 0].astype(np.uint16) * 29) >> 8
    return gray.astype(np.uint8).tobytes()


def capture_frame_fast(
    monitor_index: int = 1,
    prev_thumb: bytes | None = None,
    *,
    max_edge: int = 1280,
    quality: int = 72,
    force: bool = False,
) -> tuple[Frame | None, CaptureGeometry, bytes]:
    """Capture screen and skip JPEG encoding if raw thumbnail difference is negligible."""
    shot, geom = _grab_monitor(monitor_index)
    thumb = _shot_thumb(shot)
    if not force and prev_thumb is not None and len(prev_thumb) == len(thumb):
        a = np.frombuffer(prev_thumb, dtype=np.uint8).astype(np.int16)
        b = np.frombuffer(thumb, dtype=np.uint8).astype(np.int16)
        if float(np.mean(np.abs(a - b))) < 1.5:
            return None, geom, thumb
    frame = _encode_shot(shot, geom, max_edge=max_edge, quality=quality)
    return frame, geom, thumb


def norm_to_screen(x: float, y: float, geom: CaptureGeometry) -> tuple[float, float]:
    """Map normalized 0..1000 coordinates to physical virtual-screen pixels."""
    nx = max(0.0, min(1000.0, float(x))) / 1000.0
    ny = max(0.0, min(1000.0, float(y))) / 1000.0
    px = geom.left + nx * max(1, geom.width - 1)
    py = geom.top + ny * max(1, geom.height - 1)
    return px, py


def _enum_visible_windows() -> list[dict[str, Any]]:
    ensure_dpi_aware()
    rows: list[dict[str, Any]] = []

    def cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rows.append({"hwnd": int(hwnd), "pid": int(pid.value), "title": title})
        return True

    proc = _WNDENUMPROC(cb)
    user32.EnumWindows(proc, 0)
    return rows


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND


def _get_cursor_pos() -> tuple[float, float]:
    pt = _POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return float(pt.x), float(pt.y)
    return 0.0, 0.0


def _collect_uia_elements(geom: CaptureGeometry, max_elements: int = 60) -> dict[str, Any]:
    """Read visible interactive controls in the foreground window via Windows UI Automation."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"ok": True, "elements": [], "count": 0}
    try:
        import comtypes
        import comtypes.client

        gen_dir = repo_root() / ".cache" / "comtypes_gen"
        gen_dir.mkdir(parents=True, exist_ok=True)
        comtypes.client.gen_dir = str(gen_dir)

        comtypes.CoInitialize()
        try:
            uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
            uia = comtypes.CreateObject(
                "{ff48dba4-60ef-4201-aa87-54103eef594e}",
                interface=uia_mod.IUIAutomation,
            )
            root = uia.ElementFromHandle(hwnd)
            if not root:
                return {"ok": True, "elements": [], "count": 0}
            items: list[dict[str, Any]] = []
            interactive_types = {50000, 50002, 50003, 50004, 50007, 50011, 50015, 50018, 50019, 50020}
            limit = max(1, min(120, int(max_elements)))

            def _record(el: Any) -> bool:
                try:
                    if el.CurrentIsOffscreen:
                        return False
                    ctype = int(el.CurrentControlType)
                    name = (el.CurrentName or "").strip()
                    if not name and ctype not in interactive_types:
                        return True
                    rect = el.CurrentBoundingRectangle
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    if w > 2 and h > 2 and (name or ctype in interactive_types):
                        cx = (rect.left + rect.right) / 2.0
                        cy = (rect.top + rect.bottom) / 2.0
                        nx = round(max(0.0, min(1000.0, (cx - geom.left) * 1000.0 / max(1, geom.width - 1))), 1)
                        ny = round(max(0.0, min(1000.0, (cy - geom.top) * 1000.0 / max(1, geom.height - 1))), 1)
                        items.append({"name": name[:80], "type_id": ctype, "x": nx, "y": ny})
                    return True
                except Exception:
                    return True

            try:
                walker = uia.ControlViewWalker
                queue: deque[tuple[Any, int]] = deque([(root, 0)])
                visited = 0
                while queue and len(items) < limit and visited < 250:
                    node, depth = queue.popleft()
                    visited += 1
                    keep_children = _record(node)
                    if not keep_children or depth >= 6:
                        continue
                    child = walker.GetFirstChildElement(node)
                    while child and visited + len(queue) < 250:
                        queue.append((child, depth + 1))
                        child = walker.GetNextSiblingElement(child)
            except Exception:
                cond = uia.CreateTrueCondition()
                arr = root.FindAll(uia_mod.TreeScope_Subtree, cond)
                total = arr.Length if arr else 0
                for i in range(min(total, 300)):
                    if len(items) >= limit:
                        break
                    _record(arr.GetElement(i))
            return {"ok": True, "elements": items, "count": len(items)}
        finally:
            comtypes.CoUninitialize()
    except Exception as exc:
        return {"ok": False, "elements": [], "status": f"UIA unavailable: {exc}"}


class KillSwitchMonitor:
    """Global Win32 low-level hook for Esc x2 emergency stop and user takeover."""

    def __init__(
        self,
        *,
        on_emergency_stop: Callable[[], None],
        on_user_takeover: Callable[[], None] | None = None,
        user_takeover_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._on_stop = on_emergency_stop
        self._on_takeover = on_user_takeover
        self._takeover_enabled = user_takeover_enabled or (lambda: True)
        self.agent_acting = False
        self.error: str | None = None
        self._hook_thread_id = 0
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_esc = 0.0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=run_hook, args=(self,), name="freefall-killswitch", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        tid = self._hook_thread_id
        if tid:
            try:
                user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._hook_thread_id = 0

    def handle(self, kind: str, keycode: int | None, tagged: bool) -> None:
        if tagged:
            return
        if kind == "key_down" and keycode == VK_ESCAPE:
            now = time.monotonic()
            if (now - self._last_esc) <= 1.0:
                self._last_esc = 0.0
                self._on_stop()
                return
            self._last_esc = now
        if self.agent_acting and self._takeover_enabled() and self._on_takeover is not None:
            if kind in {"key_down", "mouse_down", "scroll"}:
                self._on_takeover()


class WindowsExecutor:
    """Executes mouse, keyboard, app, and PowerShell/CMD tools gated by PermissionManager."""

    def __init__(
        self,
        permissions: PermissionManager,
        *,
        confirm_cb: ConfirmCallback | None = None,
        on_log: Callable[[str], None] | None = None,
        on_visual_action: VisualActionCallback | None = None,
        on_cursor_trail: CursorTrailCallback | None = None,
        on_guide_action: GuideActionCallback | None = None,
        on_som_updated: Callable[[list[UIElement], CaptureGeometry], None] | None = None,
        memory: MemoryStore | None = None,
        reminders: ReminderManager | None = None,
        workflows: WorkflowStore | None = None,
        audit: AuditLog | None = None,
        niche_intel: NicheIntelEngine | None = None,
        monitor_index: int = 1,
        kill_switch: KillSwitchMonitor | None = None,
    ) -> None:
        self.permissions = permissions
        self.confirm_cb = confirm_cb
        self.on_log = on_log
        self.on_visual_action = on_visual_action
        self.on_cursor_trail = on_cursor_trail
        self.on_guide_action = on_guide_action
        self.on_som_updated = on_som_updated
        self.memory = memory or MemoryStore()
        self.reminders = reminders
        self.workflows = workflows or WorkflowStore()
        self.audit = audit or AuditLog()
        self.niche_intel = niche_intel or NicheIntelEngine()
        self.privacy = PrivacyGuard(enabled=permissions.settings.privacy_guard_enabled)
        self.monitor_index = monitor_index
        self.kill_switch = kill_switch
        self._backend: WindowsBackend | None = None
        self._geom: CaptureGeometry | None = None
        self._last_elements: list[UIElement] = []
        self._active_procs: set[asyncio.subprocess.Process] = set()
        self.stopped = False

    def _emit_visual(self, px: float, py: float, label: str) -> None:
        if self.on_visual_action is not None:
            try:
                self.on_visual_action(px, py, label)
            except Exception:
                pass

    def _emit_trail(self, px: float, py: float) -> None:
        if self.on_cursor_trail is not None:
            try:
                self.on_cursor_trail(px, py)
            except Exception:
                pass

    def _emit_guide(self, px: float, py: float, label: str, kind: str = "circle") -> None:
        if self.on_guide_action is not None:
            try:
                self.on_guide_action(px, py, label, kind)
            except Exception:
                pass

    def compute_glide_path(
        self,
        sx: float,
        sy: float,
        tx: float,
        ty: float,
        *,
        pacing: str | None = None,
        duration_override_s: float | None = None,
    ) -> list[tuple[float, float, float]]:
        """Return `(x, y, rel_time_s)` samples at 120 Hz using quintic minimum-jerk easing."""
        dist = ((tx - sx) ** 2 + (ty - sy) ** 2) ** 0.5
        if dist < 4.0 or (not self.permissions.settings.smooth_mouse and duration_override_s is None):
            return [(tx, ty, 0.0)]
        if duration_override_s is not None:
            duration_ms = max(80.0, min(30_000.0, float(duration_override_s) * 1000.0))
        else:
            mode = pacing or getattr(self.permissions.settings, "cursor_pacing", "standard")
            scale = {"calm": 1.45, "fast": 0.55}.get(mode, 1.0)
            duration_ms = max(150.0, min(340.0, 145.0 + 0.28 * dist)) * scale
        steps = max(12, int(round(duration_ms * 120.0 / 1000.0)))
        samples: list[tuple[float, float, float]] = []
        for i in range(1, steps + 1):
            t = i / steps
            e = smootherstep(t)
            samples.append((sx + (tx - sx) * e, sy + (ty - sy) * e, (duration_ms / 1000.0) * t))
        samples[-1] = (tx, ty, duration_ms / 1000.0)
        return samples

    def _stream_samples(
        self,
        samples: list[tuple[float, float, float]],
        *,
        hold_button: str | None = None,
    ) -> None:
        if not samples:
            return
        backend = self._os_backend()
        ev_kind = "mouse_drag" if hold_button else "mouse_move"
        if self.kill_switch is not None:
            self.kill_switch.agent_acting = True
        try:
            with _HighResTimer():
                t0 = time.perf_counter()
                last_trail = 0.0
                for idx, (nx, ny, rel_s) in enumerate(samples):
                    if self.stopped:
                        raise RuntimeError("stopped by user")
                    wait_s = (t0 + rel_s) - time.perf_counter()
                    if wait_s > 0.0004:
                        time.sleep(wait_s)
                    backend.post(OSEvent(ev_kind, nx, ny))
                    now = time.perf_counter()
                    if (now - last_trail) >= 0.015 or idx == len(samples) - 1:
                        self._emit_trail(nx, ny)
                        last_trail = now
        finally:
            if self.kill_switch is not None:
                self.kill_switch.agent_acting = False

    def _glide_cursor(
        self,
        tx: float,
        ty: float,
        *,
        hold_button: str | None = None,
        duration_override_s: float | None = None,
    ) -> None:
        """Execute a smooth 120 Hz deadline-anchored glide on the OS cursor with 1 ms timer precision."""
        sx, sy = _get_cursor_pos()
        samples = self.compute_glide_path(sx, sy, tx, ty, duration_override_s=duration_override_s)
        self._stream_samples(samples, hold_button=hold_button)

    def _os_backend(self) -> WindowsBackend:
        if self._backend is None:
            self._backend = WindowsBackend()
        return self._backend

    def set_geometry(self, geom: CaptureGeometry) -> None:
        self._geom = geom

    def current_geometry(self) -> CaptureGeometry:
        if self._geom is not None:
            return self._geom
        mons = list_monitors()
        if not mons:
            return CaptureGeometry(1, 0, 0, 1920, 1080)
        idx = max(0, min(self.monitor_index - 1, len(mons) - 1))
        self._geom = mons[idx]
        return self._geom

    async def _gate(self, category: str, title: str, detail: str) -> tuple[bool, str | None]:
        if self.stopped:
            return False, "stopped by user"
        self.privacy.enabled = self.permissions.settings.privacy_guard_enabled
        blocked, reason = self.privacy.check_foreground()
        if blocked:
            return False, f"privacy guard paused action: {reason}"
        decision = self.permissions.decide(category, detail)
        if decision == "dry_run":
            return False, f"dry-run simulated ({category}): {detail}"
        if decision == "deny":
            return False, f"denied by {category} rule"
        if decision == "ask":
            if self.confirm_cb is None:
                return False, f"denied ({category} requires confirmation)"
            approved = await self.confirm_cb(category, title, detail)
            if not approved:
                return False, f"denied by user ({category})"
        if self.stopped:
            return False, "stopped by user"
        return True, None

    def _post_events(self, events: list[OSEvent]) -> None:
        backend = self._os_backend()
        if self.kill_switch is not None:
            self.kill_switch.agent_acting = True
        try:
            for ev in events:
                if self.stopped:
                    raise RuntimeError("stopped by user")
                backend.post(ev)
        finally:
            if self.kill_switch is not None:
                self.kill_switch.agent_acting = False

    def resume_engine(self) -> None:
        self.stopped = False

    def capture_annotated_frame(
        self,
        max_edge: int = 1280,
        quality: int = 76,
        *,
        annotate_som: bool | None = None,
        refresh_uia: bool = True,
    ) -> tuple[Frame, CaptureGeometry, list[UIElement], str]:
        """Capture screen respecting PrivacyGuard, optionally overlaying Set-of-Mark `[1..48]` badges."""
        self.privacy.enabled = self.permissions.settings.privacy_guard_enabled
        title, proc_name = get_foreground_window_info()
        blocked, reason = self.privacy.check(title, proc_name)
        if blocked:
            raise RuntimeError(f"privacy paused: {reason}")

        shot, geom = _grab_monitor(self.monitor_index)
        self._geom = geom
        use_som = self.permissions.settings.som_grounding_enabled if annotate_som is None else bool(annotate_som)
        elements: list[UIElement] = self._last_elements
        if use_som or self.permissions.settings.som_overlay_visible:
            if refresh_uia or not elements:
                elements = collect_uia_elements(geom, max_elements=48, timeout_s=0.28)
                self._last_elements = elements
                if self.on_som_updated is not None:
                    try:
                        self.on_som_updated(elements, geom)
                    except Exception:
                        pass
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if max(img.width, img.height) > max_edge:
            scale = max_edge / max(img.width, img.height)
            new_size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
            img = img.resize(new_size, Image.Resampling.BILINEAR)
        if use_som and elements:
            img = annotate_som_image(img, elements, geom)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=False)
        frame = Frame(
            jpeg=buf.getvalue(),
            width=img.width,
            height=img.height,
            t=time.monotonic(),
            meta={"monitor": geom.monitor_index, "som_count": len(elements) if use_som else 0},
        )
        return frame, geom, elements, title

    async def kill_active_processes(self) -> None:
        self.stopped = True
        for proc in list(self._active_procs):
            try:
                proc.kill()
            except Exception:
                pass

    async def click(self, x: float, y: float, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        btn = button if button in {"left", "right", "middle"} else "left"
        count = max(1, min(3, int(clicks)))
        detail = f"click {btn} x{count} at ({int(x)}, {int(y)})"
        px, py = norm_to_screen(x, y, self.current_geometry())
        if self.permissions.settings.guide_mode:
            self._emit_guide(px, py, f"CLICK {btn.upper()}", "circle")
            return {"ok": True, "guided": True, "status": f"guided click at ({int(px)}, {int(py)})"}
        ok, msg = await self._gate(ActionCategory.MOUSE, "Mouse Click", detail)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        self._emit_visual(px, py, f"CLICK {btn.upper()}")

        def _do_click() -> None:
            self._glide_cursor(px, py)
            evs: list[OSEvent] = [OSEvent("sleep", ms=18)]
            for n in range(1, count + 1):
                if n > 1:
                    evs.append(OSEvent("sleep", ms=45))
                evs.append(OSEvent("mouse_down", px, py, button=btn, click_state=n))
                evs.append(OSEvent("sleep", ms=14))
                evs.append(OSEvent("mouse_up", px, py, button=btn, click_state=n))
            self._post_events(evs)

        await asyncio.to_thread(_do_click)
        return {"ok": True, "status": f"clicked {btn} x{count} at ({int(px)}, {int(py)})"}

    async def move_mouse(self, x: float, y: float, duration_s: float | None = None) -> dict[str, Any]:
        detail = f"move cursor to ({int(x)}, {int(y)})"
        ok, msg = await self._gate(ActionCategory.MOUSE, "Move Mouse", detail)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        px, py = norm_to_screen(x, y, self.current_geometry())
        self._emit_visual(px, py, "MOVE")
        await asyncio.to_thread(self._glide_cursor, px, py, duration_override_s=duration_s)
        return {"ok": True, "status": f"glided to ({int(px)}, {int(py)})"}

    async def move_in_shape(
        self,
        shape: str = "wander",
        duration_s: float = 4.0,
        loops: int = 1,
        center_x: float = 500.0,
        center_y: float = 500.0,
        radius: float = 240.0,
        sides: int = 3,
        rotation_deg: float = 0.0,
        return_to_start: bool = False,
    ) -> dict[str, Any]:
        dur = max(0.5, min(120.0, float(duration_s)))
        rep = max(1, min(30, int(loops)))
        detail = f"move_in_shape {shape} for {dur:.1f}s (loops={rep})"
        ok, msg = await self._gate(ActionCategory.MOUSE, "Geometric Cursor Motion", detail)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}

        geom = self.current_geometry()
        plan = generate_shape_plan(
            shape,
            geom,
            center_x=center_x,
            center_y=center_y,
            radius=radius,
            duration_s=dur,
            loops=rep,
            sides=sides,
            rotation_deg=rotation_deg,
        )
        if not plan.samples:
            return {"ok": False, "status": f"empty trajectory for shape {shape!r}"}

        t_start = time.perf_counter()

        def _execute() -> None:
            start_pt = _get_cursor_pos()
            first_x, first_y = plan.vertices[0] if plan.vertices else (plan.samples[0][0], plan.samples[0][1])
            self._emit_visual(first_x, first_y, plan.shape.upper())
            self._glide_cursor(first_x, first_y, duration_override_s=0.24)
            self._stream_samples(plan.samples)
            if return_to_start and not self.stopped:
                self._glide_cursor(start_pt[0], start_pt[1], duration_override_s=0.25)

        await asyncio.to_thread(_execute)
        elapsed_s = round(time.perf_counter() - t_start, 2)
        return {
            "ok": True,
            "shape": plan.shape,
            "mode": plan.mode,
            "closed": plan.closed,
            "vertices": len(plan.vertices),
            "samples": len(plan.samples),
            "elapsed_s": elapsed_s,
            "status": f"traced {plan.shape} ({'closed' if plan.closed else 'open'}) for {elapsed_s}s",
        }

    async def glide_path(
        self,
        points: list[dict[str, Any]],
        duration_s: float = 3.0,
        close_path: bool = False,
        smooth_spline: bool = False,
        loops: int = 1,
    ) -> dict[str, Any]:
        if not isinstance(points, list) or len(points) < 2:
            return {"ok": False, "status": "glide_path requires at least 2 points"}
        detail = f"glide_path {len(points)} pts ({duration_s:.1f}s, close={close_path})"
        ok, msg = await self._gate(ActionCategory.MOUSE, "Custom Cursor Path", detail)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}

        geom = self.current_geometry()
        pts_px = [norm_to_screen(float(p["x"]), float(p["y"]), geom) for p in points[:32] if isinstance(p, dict) and "x" in p and "y" in p]
        if len(pts_px) < 2:
            return {"ok": False, "status": "glide_path needs valid {x, y} objects"}
        samples = interpolate_catmull_rom_polyline(
            pts_px,
            duration_s=duration_s,
            close_path=close_path,
            smooth_spline=smooth_spline,
            loops=loops,
        )
        t_start = time.perf_counter()

        def _execute() -> None:
            self._emit_visual(pts_px[0][0], pts_px[0][1], "PATH")
            self._glide_cursor(pts_px[0][0], pts_px[0][1], duration_override_s=0.22)
            self._stream_samples(samples)

        await asyncio.to_thread(_execute)
        elapsed_s = round(time.perf_counter() - t_start, 2)
        return {
            "ok": True,
            "points": len(pts_px),
            "closed": bool(close_path),
            "elapsed_s": elapsed_s,
            "status": f"glided {len(pts_px)}-point path ({'closed' if close_path else 'open'}) in {elapsed_s}s",
        }

    async def drop_niche_fact_tool(self, source: str = "auto") -> dict[str, Any]:
        fact = await self.niche_intel.next_fact(source=source)
        return {
            "ok": True,
            "source": fact.source,
            "title": fact.title,
            "text": fact.text,
            "url": fact.url,
            "status": f"[{fact.source}] {fact.title}",
        }

    async def open_last_fact_url_tool(self) -> dict[str, Any]:
        last = self.niche_intel.last_fact
        if last is None or not last.url:
            return {"ok": False, "status": "no recent web fact URL to open"}
        return await self.open_app(last.url)

    async def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict[str, Any]:
        detail = f"drag ({int(x1)}, {int(y1)}) -> ({int(x2)}, {int(y2)})"
        geom = self.current_geometry()
        px1, py1 = norm_to_screen(x1, y1, geom)
        px2, py2 = norm_to_screen(x2, y2, geom)
        if self.permissions.settings.guide_mode:
            self._emit_guide(px2, py2, "DRAG HERE", "box")
            return {"ok": True, "guided": True, "status": f"guided drag to ({int(px2)}, {int(py2)})"}
        ok, msg = await self._gate(ActionCategory.MOUSE, "Mouse Drag", detail)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        self._emit_visual(px2, py2, "DRAG")

        def _do_drag() -> None:
            self._glide_cursor(px1, py1)
            self._post_events([OSEvent("mouse_down", px1, py1), OSEvent("sleep", ms=35)])
            try:
                self._glide_cursor(px2, py2, hold_button="left")
            finally:
                self._post_events([OSEvent("mouse_up", px2, py2)])

        await asyncio.to_thread(_do_drag)
        return {"ok": True, "status": f"dragged to ({int(px2)}, {int(py2)})"}

    async def scroll(self, x: float, y: float, delta_y: int, delta_x: int = 0) -> dict[str, Any]:
        detail = f"scroll at ({int(x)}, {int(y)}) dy={int(delta_y)} dx={int(delta_x)}"
        ok, msg = await self._gate(ActionCategory.MOUSE, "Mouse Scroll", detail)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        px, py = norm_to_screen(x, y, self.current_geometry())
        self._emit_visual(px, py, "SCROLL")

        def _do_scroll() -> None:
            self._glide_cursor(px, py)
            self._post_events([OSEvent("scroll", px, py, dx=int(delta_x), dy=int(delta_y))])

        await asyncio.to_thread(_do_scroll)
        return {"ok": True, "status": f"scrolled dy={int(delta_y)} dx={int(delta_x)}"}

    async def type_text(self, text: str, press_enter: bool = False) -> dict[str, Any]:
        preview = text[:80] + ("..." if len(text) > 80 else "")
        ok, msg = await self._gate(ActionCategory.KEYBOARD, "Type Text", preview)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        evs: list[OSEvent] = []
        chunk = 500
        for i in range(0, len(text), chunk):
            evs.append(OSEvent("unicode", text=text[i : i + chunk]))
        if press_enter:
            evs.append(OSEvent("key_down", key="return"))
            evs.append(OSEvent("key_up", key="return"))
        await asyncio.to_thread(self._post_events, evs)
        return {"ok": True, "status": f"typed {len(text)} chars" + (" + Enter" if press_enter else "")}

    async def press_keys(self, keys: str) -> dict[str, Any]:
        parsed = parse_combo(keys)
        if not parsed:
            return {"ok": False, "status": f"unknown key combo: {keys!r}"}
        ok, msg = await self._gate(ActionCategory.KEYBOARD, "Press Keys", keys)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        mods = [k for k in parsed if k in MODIFIERS]
        mains = [k for k in parsed if k not in MODIFIERS]
        evs: list[OSEvent] = [OSEvent("key_down", key=m) for m in mods]
        for k in mains:
            evs.append(OSEvent("key_down", key=k))
            evs.append(OSEvent("key_up", key=k))
        for m in reversed(mods):
            evs.append(OSEvent("key_up", key=m))
        await asyncio.to_thread(self._post_events, evs)
        return {"ok": True, "status": f"pressed {keys}"}

    async def open_app(self, target: str) -> dict[str, Any]:
        cleaned = (target or "").strip()
        if not cleaned:
            return {"ok": False, "status": "target cannot be empty"}
        ok, msg = await self._gate(ActionCategory.APPS, "Launch App / URL", cleaned)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}

        aliases = {
            "terminal": "wt.exe",
            "windows terminal": "wt.exe",
            "cmd": "cmd.exe",
            "command prompt": "cmd.exe",
            "powershell": "powershell.exe",
            "notepad": "notepad.exe",
            "calculator": "calc.exe",
            "calc": "calc.exe",
            "explorer": "explorer.exe",
            "file explorer": "explorer.exe",
            "task manager": "taskmgr.exe",
            "settings": "ms-settings:",
            "chrome": "chrome.exe",
            "edge": "msedge.exe",
            "vscode": "code",
        }
        launch_target = aliases.get(cleaned.lower(), cleaned)

        def _launch() -> None:
            try:
                os.startfile(launch_target)  # type: ignore[attr-defined]
            except OSError:
                subprocess.Popen(
                    ["cmd.exe", "/c", "start", "", launch_target],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )

        try:
            await asyncio.to_thread(_launch)
            return {"ok": True, "status": f"launched {launch_target}"}
        except Exception as exc:
            return {"ok": False, "status": f"failed to launch {launch_target}: {exc}"}

    async def list_windows(self) -> dict[str, Any]:
        rows = await asyncio.to_thread(_enum_visible_windows)
        return {"ok": True, "windows": rows[:40], "count": len(rows)}

    async def focus_window(self, title: str) -> dict[str, Any]:
        needle = (title or "").strip().lower()
        if not needle:
            return {"ok": False, "status": "window title cannot be empty"}
        ok, msg = await self._gate(ActionCategory.APPS, "Focus Window", title)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        rows = await asyncio.to_thread(_enum_visible_windows)
        match = next((r for r in rows if needle in r["title"].lower()), None)
        if match is None:
            return {"ok": False, "status": f"no visible window matching {title!r}"}

        def _focus(hwnd: int) -> None:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)

        await asyncio.to_thread(_focus, match["hwnd"])
        return {"ok": True, "status": f"focused '{match['title']}'", "pid": match["pid"]}

    async def run_shell(self, command: str, shell: str = "powershell", timeout_s: int = 30) -> dict[str, Any]:
        cmd_text = (command or "").strip()
        if not cmd_text:
            return {"ok": False, "status": "command cannot be empty"}
        category = classify_shell_command(cmd_text)
        label = {
            ActionCategory.SHELL_READONLY: "Shell (Read-Only)",
            ActionCategory.SHELL_WRITE: "Shell (Write / Mutate)",
            ActionCategory.DESTRUCTIVE: "DESTRUCTIVE Shell Command",
        }[category]
        ok, msg = await self._gate(category, label, cmd_text)
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "category": category, "status": msg}

        use_cmd = shell.strip().lower() in {"cmd", "cmd.exe"}
        args = ["cmd.exe", "/c", cmd_text] if use_cmd else ["powershell.exe", "-NoProfile", "-Command", cmd_text]
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._active_procs.add(proc)
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=max(1, int(timeout_s)))
            stdout = stdout_b.decode("utf-8", errors="replace")[:4000]
            stderr = stderr_b.decode("utf-8", errors="replace")[:2000]
            return {
                "ok": proc.returncode == 0,
                "category": category,
                "exit_code": proc.returncode,
                "stdout": stdout,
                "stderr": stderr,
            }
        except asyncio.TimeoutError:
            proc.kill()
            return {"ok": False, "category": category, "status": f"timed out after {timeout_s}s"}
        finally:
            self._active_procs.discard(proc)

    async def get_ui_elements(self, max_elements: int = 60) -> dict[str, Any]:
        return await asyncio.to_thread(_collect_uia_elements, self.current_geometry(), max_elements)

    async def system_status_tool(self) -> dict[str, Any]:
        return await asyncio.to_thread(get_system_status)

    async def web_search_tool(self, query: str, max_results: int = 5) -> dict[str, Any]:
        return await web_search(query, max_results=max_results)

    async def remember_tool(self, key: str, value: str) -> dict[str, Any]:
        return self.memory.remember(key, value)

    async def recall_tool(self, query: str = "") -> dict[str, Any]:
        return self.memory.recall(query)

    async def set_reminder_tool(self, seconds: float, message: str) -> dict[str, Any]:
        if self.reminders is None:
            return {"ok": False, "status": "reminder service unavailable"}
        return self.reminders.schedule(seconds, message)

    async def clipboard_read_tool(self) -> dict[str, Any]:
        return await asyncio.to_thread(clipboard_read)

    async def clipboard_write_tool(self, text: str) -> dict[str, Any]:
        ok, msg = await self._gate(ActionCategory.KEYBOARD, "Write Clipboard", (text or "")[:80])
        if not ok:
            return {"ok": False, "dry_run": self.permissions.settings.dry_run, "status": msg}
        return await asyncio.to_thread(clipboard_write, text)

    async def click_element(self, element_id: int, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        target_id = int(element_id)
        if not self._last_elements:
            geom = self.current_geometry()
            self._last_elements = await asyncio.to_thread(collect_uia_elements, geom, 48, 0.28)
        el = next((e for e in self._last_elements if e.id == target_id), None)
        if el is None:
            return {"ok": False, "status": f"no UI element with badge [{target_id}] on screen"}
        res = await self.click(el.cx_norm, el.cy_norm, button=button, clicks=clicks)
        res["element"] = {"id": el.id, "name": el.name, "type": el.control_type}
        return res

    async def type_into(
        self,
        element_id: int,
        text: str,
        press_enter: bool = False,
        clear_first: bool = False,
    ) -> dict[str, Any]:
        res = await self.click_element(element_id, button="left", clicks=1)
        if not res.get("ok") or res.get("guided"):
            return res
        await asyncio.sleep(0.08)
        if clear_first:
            await self.press_keys("ctrl+a")
            await self.press_keys("backspace")
        return await self.type_text(text, press_enter=press_enter)

    async def action_block(self, steps: list[dict[str, Any]]) -> dict[str, Any]:
        if not isinstance(steps, list) or not steps:
            return {"ok": False, "status": "action_block requires 1..12 steps"}
        results: list[dict[str, Any]] = []
        for idx, step in enumerate(steps[:12], start=1):
            if self.stopped:
                return {"ok": False, "status": "stopped by user", "results": results}
            if not isinstance(step, dict) or not step.get("tool"):
                return {"ok": False, "status": f"invalid step {idx}", "results": results}
            tname = str(step["tool"])
            targs = dict(step.get("args") or {})
            if tname == "action_block":
                return {"ok": False, "status": "nested action_block is disallowed", "results": results}
            r = await self.dispatch_tool(tname, targs)
            results.append({"step": idx, "tool": tname, "result": r})
            if not r.get("ok"):
                return {"ok": False, "status": f"stopped at step {idx} ({tname}): {r.get('status')}", "results": results}
        return {"ok": True, "status": f"completed {len(results)} steps", "results": results}

    async def guide_highlight(self, x: float, y: float, label: str, kind: str = "circle") -> dict[str, Any]:
        px, py = norm_to_screen(x, y, self.current_geometry())
        self._emit_guide(px, py, label, "box" if kind == "box" else "circle")
        return {"ok": True, "guided": True, "status": f"highlighted ({int(px)}, {int(py)}): {label}"}

    async def run_workflow_tool(self, name: str) -> dict[str, Any]:
        steps = self.workflows.get_workflow(name)
        if not steps:
            return {"ok": False, "status": f"workflow {name!r} not found"}
        results: list[dict[str, Any]] = []
        for idx, step in enumerate(steps[:12], start=1):
            if self.stopped:
                return {"ok": False, "status": "stopped by user", "results": results}
            tname = str(step.get("tool") or "")
            targs = dict(step.get("args") or {})
            if tname == "run_workflow":
                return {"ok": False, "status": "recursive run_workflow disallowed", "results": results}
            r = await self.dispatch_tool(tname, targs)
            results.append({"step": idx, "tool": tname, "ok": bool(r.get("ok")), "status": r.get("status", "")})
            if not r.get("ok"):
                return {"ok": False, "status": f"workflow failed at step {idx}: {r.get('status')}", "results": results}
        return {"ok": True, "status": f"workflow '{name}' finished ({len(results)} steps)", "results": results}

    async def dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        mode = "guide" if self.permissions.settings.guide_mode else ("dry_run" if self.permissions.settings.dry_run else self.permissions.settings.permission_mode)
        res = await self._dispatch_inner(name, args)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.audit.record(name, args, mode, bool(res.get("ok")), elapsed_ms, str(res.get("status") or ""))
        return res

    async def _dispatch_inner(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "click_element":
            return await self.click_element(
                int(args["id"]),
                str(args.get("button", "left")),
                int(args.get("clicks", 1)),
            )
        if name == "type_into":
            return await self.type_into(
                int(args["id"]),
                str(args["text"]),
                bool(args.get("press_enter", False)),
                bool(args.get("clear_first", False)),
            )
        if name == "action_block":
            return await self.action_block(list(args.get("steps") or []))
        if name == "guide_highlight":
            return await self.guide_highlight(
                float(args["x"]),
                float(args["y"]),
                str(args.get("label", "")),
                str(args.get("kind", "circle")),
            )
        if name == "save_workflow":
            return self.workflows.save_workflow(str(args["name"]), list(args.get("steps") or []))
        if name == "run_workflow":
            return await self.run_workflow_tool(str(args["name"]))
        if name == "list_workflows":
            return self.workflows.list_workflows()
        if name == "click":
            return await self.click(
                float(args["x"]),
                float(args["y"]),
                str(args.get("button", "left")),
                int(args.get("clicks", 1)),
            )
        if name == "move_mouse":
            dur = float(args["duration_s"]) if args.get("duration_s") is not None else None
            return await self.move_mouse(float(args["x"]), float(args["y"]), duration_s=dur)
        if name == "move_in_shape":
            return await self.move_in_shape(
                shape=str(args.get("shape", "wander")),
                duration_s=float(args.get("duration_s", 4.0)),
                loops=int(args.get("loops", 1)),
                center_x=float(args.get("center_x", 500.0)),
                center_y=float(args.get("center_y", 500.0)),
                radius=float(args.get("radius", 240.0)),
                sides=int(args.get("sides", 3)),
                rotation_deg=float(args.get("rotation_deg", 0.0)),
                return_to_start=bool(args.get("return_to_start", False)),
            )
        if name == "glide_path":
            return await self.glide_path(
                points=list(args.get("points") or []),
                duration_s=float(args.get("duration_s", 3.0)),
                close_path=bool(args.get("close_path", False)),
                smooth_spline=bool(args.get("smooth_spline", False)),
                loops=int(args.get("loops", 1)),
            )
        if name == "drop_niche_fact":
            return await self.drop_niche_fact_tool(str(args.get("source", "auto")))
        if name == "open_last_fact_url":
            return await self.open_last_fact_url_tool()
        if name == "drag":
            return await self.drag(float(args["x1"]), float(args["y1"]), float(args["x2"]), float(args["y2"]))
        if name == "scroll":
            return await self.scroll(
                float(args["x"]), float(args["y"]), int(args["delta_y"]), int(args.get("delta_x", 0))
            )
        if name == "type_text":
            return await self.type_text(str(args["text"]), bool(args.get("press_enter", False)))
        if name == "press_keys":
            return await self.press_keys(str(args["keys"]))
        if name == "open_app":
            return await self.open_app(str(args["target"]))
        if name == "list_windows":
            return await self.list_windows()
        if name == "focus_window":
            return await self.focus_window(str(args["title"]))
        if name == "get_ui_elements":
            return await self.get_ui_elements(int(args.get("max_elements", 60)))
        if name == "run_shell":
            return await self.run_shell(str(args["command"]), str(args.get("shell", "powershell")))
        if name == "system_status":
            return await self.system_status_tool()
        if name == "web_search":
            return await self.web_search_tool(str(args["query"]), int(args.get("max_results", 5)))
        if name == "remember":
            return await self.remember_tool(str(args["key"]), str(args["value"]))
        if name == "recall":
            return await self.recall_tool(str(args.get("query", "")))
        if name == "set_reminder":
            return await self.set_reminder_tool(float(args["seconds"]), str(args["message"]))
        if name == "clipboard_read":
            return await self.clipboard_read_tool()
        if name == "clipboard_write":
            return await self.clipboard_write_tool(str(args["text"]))
        return {"ok": False, "status": f"unknown tool: {name}"}
