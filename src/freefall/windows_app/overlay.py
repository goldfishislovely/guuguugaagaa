"""60 FPS transparent click-through overlay: cursor comet trail, reticles, GUIDE rings & SoM `[1..48]` badges."""

from __future__ import annotations

import ctypes
import sys
import time
from collections import deque
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

_TRAIL_TTL_S = 0.28
_RETICLE_TTL_S = 0.90
_GUIDE_TTL_S = 4.50


def _exclude_from_capture(hwnd: int) -> None:
    if sys.platform != "win32":
        return
    try:
        app = QApplication.instance()
        if app is not None and app.platformName().lower() == "offscreen":
            return
        ctypes.windll.user32.SetWindowDisplayAffinity(int(hwnd), 0x11)
    except Exception:
        pass


class ActionOverlay(QWidget):
    """Frameless, click-through, capture-excluded overlay for ULTRON's live screen visuals."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Freefall // ULTRON Overlay")
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._theme = "ultron"
        self._trail: deque[tuple[float, float, float, str]] = deque(maxlen=22)
        self._reticles: list[tuple[float, float, str, float, str]] = []
        self._guides: list[tuple[float, float, str, str, float, str]] = []
        self._som_elements: list[Any] = []
        self._som_geom: Any = None
        self._som_visible = False

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 FPS smooth visual motion
        self._timer.timeout.connect(self._tick)

        self._sync_geometry()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        _exclude_from_capture(int(self.winId()))

    def _sync_geometry(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.virtualGeometry())

    def _ensure_active(self) -> None:
        has_content = bool(
            self._trail
            or self._reticles
            or self._guides
            or (self._som_visible and self._som_elements)
        )
        if has_content:
            if not self.isVisible():
                self._sync_geometry()
                self.show()
            if not self._timer.isActive():
                self._timer.start()
            self.update()
        else:
            self._timer.stop()
            if self.isVisible():
                self.hide()

    def update_cursor_trail(self, global_x: float, global_y: float, *, theme: str = "ultron") -> None:
        self._theme = theme
        self._trail.append((float(global_x), float(global_y), time.monotonic(), theme))
        self._ensure_active()

    def show_action(self, global_x: float, global_y: float, label: str, *, theme: str = "ultron") -> None:
        self._theme = theme
        self._reticles.append(
            (float(global_x), float(global_y), (label or "ACT").upper()[:28], time.monotonic(), theme)
        )
        self._ensure_active()

    def show_guide(
        self,
        global_x: float,
        global_y: float,
        label: str,
        kind: str = "circle",
        *,
        theme: str = "ultron",
    ) -> None:
        self._guides.append(
            (float(global_x), float(global_y), (label or "")[:56], kind, time.monotonic(), theme)
        )
        self._ensure_active()

    def clear_guides(self) -> None:
        self._guides.clear()
        self._ensure_active()

    def set_som_visible(self, visible: bool) -> None:
        self._som_visible = bool(visible)
        self._ensure_active()

    def update_som_elements(self, elements: list[Any], geom: Any) -> None:
        self._som_elements = list(elements)
        self._som_geom = geom
        if self._som_visible:
            self._ensure_active()

    def _tick(self) -> None:
        now = time.monotonic()
        while self._trail and (now - self._trail[0][2]) > _TRAIL_TTL_S:
            self._trail.popleft()
        self._reticles = [r for r in self._reticles if (now - r[3]) < _RETICLE_TTL_S]
        self._guides = [g for g in self._guides if (now - g[4]) < _GUIDE_TTL_S]
        if not (
            self._trail
            or self._reticles
            or self._guides
            or (self._som_visible and self._som_elements)
        ):
            self._timer.stop()
            self.hide()
            return
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = time.monotonic()
        geo = self.geometry()
        ox, oy = float(geo.left()), float(geo.top())

        # Layer 1: Live Set-of-Mark [1..48] badges when #NUM is toggled ON
        if self._som_visible and self._som_elements and self._som_geom is not None:
            font = QFont("Segoe UI", 8, QFont.Weight.Bold)
            p.setFont(font)
            palette = ("#FF2A3C", "#3B82F6", "#10B981", "#F59E0B", "#A855F7", "#06B6D4")
            for idx, el in enumerate(self._som_elements):
                col = QColor(palette[idx % len(palette)])
                rx = el.left - ox
                ry = el.top - oy
                rw = max(8.0, float(el.right - el.left))
                rh = max(8.0, float(el.bottom - el.top))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(col, 1.8))
                p.drawRect(QRectF(rx, ry, rw, rh))

                badge = str(el.id)
                bw = max(18.0, len(badge) * 8.0 + 8.0)
                bh = 16.0
                p.setBrush(col)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(QRectF(rx, max(0.0, ry - bh + 2.0), bw, bh), 4.0, 4.0)
                p.setPen(QColor("#FFFFFF"))
                p.drawText(QRectF(rx, max(0.0, ry - bh + 2.0), bw, bh), Qt.AlignmentFlag.AlignCenter, badge)

        # Layer 2: Holographic cursor comet trail
        pts = list(self._trail)
        if len(pts) >= 2:
            for i in range(1, len(pts)):
                x0, y0, _t0, _th0 = pts[i - 1]
                x1, y1, t1, th1 = pts[i]
                age = max(0.0, min(1.0, (now - t1) / _TRAIL_TTL_S))
                strength = (1.0 - age) * (i / len(pts))
                col = QColor("#00E5FF" if th1 == "jarvis" else "#FF2A3C")
                col.setAlpha(int(210 * strength))
                pen = QPen(col, 1.5 + 4.5 * strength)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(x0 - ox, y0 - oy), QPointF(x1 - ox, y1 - oy))
            lx, ly, lt, lth = pts[-1]
            age = max(0.0, min(1.0, (now - lt) / _TRAIL_TTL_S))
            head_c = QColor("#00E5FF" if lth == "jarvis" else "#FF6B35")
            head_c.setAlpha(int(220 * (1.0 - age)))
            p.setPen(QPen(head_c, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            hr = 7.0 + 5.0 * age
            p.drawEllipse(QPointF(lx - ox, ly - oy), hr, hr)

        # Layer 3: Expanding dual-ring targeting reticles + action badges
        for gx, gy, label, ts, theme in self._reticles:
            t = max(0.0, min(1.0, (now - ts) / _RETICLE_TTL_S))
            # Ease-out ring expansion
            e = 1.0 - (1.0 - t) ** 3
            accent = QColor("#00E5FF" if theme == "jarvis" else "#FF2A3C")
            accent_alt = QColor("#3B82F6" if theme == "jarvis" else "#FF6B35")
            alpha = int((1.0 - t) * 235)
            cx, cy = gx - ox, gy - oy

            r_outer = 12.0 + 38.0 * e
            c_outer = QColor(accent)
            c_outer.setAlpha(alpha)
            p.setPen(QPen(c_outer, 2.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - r_outer, cy - r_outer, r_outer * 2.0, r_outer * 2.0))

            r_in = 9.0
            c_in = QColor(accent_alt)
            c_in.setAlpha(alpha)
            p.setPen(QPen(c_in, 2.0))
            p.drawEllipse(QRectF(cx - r_in, cy - r_in, r_in * 2.0, r_in * 2.0))
            p.drawLine(int(cx - 16), int(cy), int(cx - 6), int(cy))
            p.drawLine(int(cx + 6), int(cy), int(cx + 16), int(cy))
            p.drawLine(int(cx), int(cy - 16), int(cx), int(cy - 6))
            p.drawLine(int(cx), int(cy + 6), int(cx), int(cy + 16))

            if label:
                font = QFont("Consolas", 9, QFont.Weight.Bold)
                p.setFont(font)
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(label) + 14
                th = fm.height() + 8
                bx = min(self.width() - tw - 8, max(8.0, cx + 18.0))
                by = max(8.0, cy - th - 10.0)
                p.setBrush(QColor(12, 14, 20, int(alpha * 0.92)))
                p.setPen(QPen(c_outer, 1.3))
                p.drawRoundedRect(QRectF(bx, by, tw, th), 5.0, 5.0)
                p.setPen(QColor(245, 247, 250, alpha))
                p.drawText(QRectF(bx, by, tw, th), Qt.AlignmentFlag.AlignCenter, label)

        # Layer 4: Persistent GUIDE tutor highlights
        for gx, gy, label, kind, ts, _theme in self._guides:
            age = max(0.0, min(1.0, (now - ts) / _GUIDE_TTL_S))
            alpha = int(max(0.0, 1.0 - age * 0.72) * 245)
            col = QColor("#10B981")
            col.setAlpha(alpha)
            cx, cy = gx - ox, gy - oy
            p.setBrush(QColor(16, 185, 129, int(alpha * 0.14)))
            p.setPen(QPen(col, 3.0))
            if kind == "box":
                p.drawRoundedRect(QRectF(cx - 46.0, cy - 24.0, 92.0, 48.0), 8.0, 8.0)
            else:
                p.drawEllipse(QPointF(cx, cy), 30.0, 30.0)
            if label:
                bg = QColor(11, 14, 22, alpha)
                p.setBrush(bg)
                p.setPen(QPen(col, 1.3))
                pill = QRectF(cx - 100.0, cy + 36.0, 200.0, 24.0)
                p.drawRoundedRect(pill, 6.0, 6.0)
                p.setPen(QColor(255, 255, 255, alpha))
                p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)
