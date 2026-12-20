"""Live 60 FPS low-poly 3D Ultron Sentinel Head with high-contrast metallic texture & cursor tracking."""

from __future__ import annotations

import ctypes
import math
import sys
import time
from ctypes import wintypes

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def _cursor_xy() -> tuple[float, float]:
    if sys.platform != "win32":
        return 0.0, 0.0
    try:
        pt = _POINT()
        if ctypes.WinDLL("user32", use_last_error=True).GetCursorPos(ctypes.byref(pt)):
            return float(pt.x), float(pt.y)
    except Exception:
        pass
    return 0.0, 0.0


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


def build_high_contrast_metal_texture(size: int = 512) -> QPixmap:
    """Synthesize a high-resolution high-contrast brushed-titanium procedural metal texture."""
    rng = np.random.default_rng(42)
    base = np.full((size, size), 128.0, dtype=np.float32)

    # Anisotropic horizontal brushed metal streaks
    row_noise = rng.normal(0.0, 26.0, size=(size, 1)).astype(np.float32)
    fine_noise = rng.normal(0.0, 12.0, size=(size, size // 4)).astype(np.float32)
    fine_stretched = np.repeat(fine_noise, 4, axis=1)
    base += row_noise + fine_stretched

    # Sharp diagonal armor panel micro-seams & specular flecks
    yy, xx = np.mgrid[0:size, 0:size]
    diag = np.sin((xx * 0.065 + yy * 0.032))
    seam_mask = np.abs(diag) > 0.992
    base[seam_mask] -= 72.0
    grid_mask = ((xx % 64) == 0) | ((yy % 96) == 0)
    base[grid_mask] -= 38.0
    flecks = rng.random((size, size)) > 0.994
    base[flecks] = 248.0

    # High-contrast S-curve mapping darks to obsidian & speculars to razor-chrome
    norm = np.clip(base / 255.0, 0.0, 1.0)
    contrasted = np.clip((norm - 0.5) * 1.85 + 0.5, 0.0, 1.0)
    gray = (contrasted * 255.0).astype(np.uint8)

    rgba = np.empty((size, size, 4), dtype=np.uint8)
    rgba[:, :, 0] = np.clip(gray.astype(np.int16) - 8, 0, 255).astype(np.uint8)
    rgba[:, :, 1] = gray
    rgba[:, :, 2] = np.clip(gray.astype(np.int16) + 12, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = 92  # translucent overlay blended over physically shaded facets

    img = QImage(rgba.data, size, size, size * 4, QImage.Format.Format_RGBA8888).copy()
    return QPixmap.fromImage(img)


def build_ultron_mesh() -> tuple[np.ndarray, list[tuple[list[int], str]], np.ndarray]:
    """Return `(vertices [N,3], faces [(idx_list, material)], jaw_mask [N])` for low-poly Ultron Prime."""
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[list[int], str]] = []
    jaw_flags: list[bool] = []

    def v(x: float, y: float, z: float, jaw: bool = False) -> int:
        idx = len(verts)
        verts.append((float(x), float(y), float(z)))
        jaw_flags.append(jaw)
        return idx

    def tri(a: int, b: int, c: int, mat: str) -> None:
        faces.append(([a, b, c], mat))

    def mirror_quad(
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        mat: str,
        jaw: bool = False,
    ) -> None:
        i0, i1, i2, i3 = v(*p0, jaw), v(*p1, jaw), v(*p2, jaw), v(*p3, jaw)
        tri(i0, i1, i2, mat)
        tri(i0, i2, i3, mat)
        # Mirror across X=0 with reversed winding
        m0 = v(-p0[0], p0[1], p0[2], jaw)
        m1 = v(-p1[0], p1[1], p1[2], jaw)
        m2 = v(-p2[0], p2[1], p2[2], jaw)
        m3 = v(-p3[0], p3[1], p3[2], jaw)
        tri(m0, m2, m1, mat)
        tri(m0, m3, m2, mat)

    def mirror_tri(
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        mat: str,
        jaw: bool = False,
    ) -> None:
        i0, i1, i2 = v(*p0, jaw), v(*p1, jaw), v(*p2, jaw)
        tri(i0, i1, i2, mat)
        m0 = v(-p0[0], p0[1], p0[2], jaw)
        m1 = v(-p1[0], p1[1], p1[2], jaw)
        m2 = v(-p2[0], p2[1], p2[2], jaw)
        tri(m0, m2, m1, mat)

    # Central sagittal chrome crest & cranium dome
    c_top_f = (0.0, 0.86, 0.56)
    c_top_m = (0.0, 1.02, 0.08)
    c_top_b = (0.0, 0.82, -0.58)
    c_brow = (0.0, 0.28, 0.82)
    c_nose = (0.0, -0.02, 0.90)
    c_lip_u = (0.0, -0.18, 0.80)

    mirror_quad(c_brow, (0.20, 0.34, 0.78), (0.18, 0.80, 0.52), c_top_f, "chrome_crest")
    mirror_quad(c_top_f, (0.18, 0.80, 0.52), (0.26, 0.92, 0.05), c_top_m, "chrome_crest")
    mirror_quad(c_top_m, (0.26, 0.92, 0.05), (0.22, 0.76, -0.52), c_top_b, "titanium_armor")

    # Side cranium armor plates
    mirror_quad((0.20, 0.34, 0.78), (0.58, 0.36, 0.52), (0.60, 0.70, 0.28), (0.18, 0.80, 0.52), "titanium_armor")
    mirror_quad((0.18, 0.80, 0.52), (0.60, 0.70, 0.28), (0.62, 0.74, -0.22), (0.26, 0.92, 0.05), "titanium_armor")
    mirror_quad((0.26, 0.92, 0.05), (0.62, 0.74, -0.22), (0.52, 0.54, -0.58), (0.22, 0.76, -0.52), "obsidian_recess")
    mirror_quad((0.58, 0.36, 0.52), (0.72, 0.16, 0.16), (0.74, 0.52, -0.16), (0.60, 0.70, 0.28), "titanium_armor")
    mirror_quad((0.60, 0.70, 0.28), (0.74, 0.52, -0.16), (0.62, 0.74, -0.22), (0.62, 0.74, -0.22), "obsidian_recess")
    mirror_quad((0.72, 0.16, 0.16), (0.66, -0.14, -0.34), (0.52, 0.54, -0.58), (0.74, 0.52, -0.16), "obsidian_recess")

    # Unmistakable angled menacing brow ridge
    mirror_quad(c_brow, (0.26, 0.24, 0.80), (0.56, 0.30, 0.56), (0.20, 0.34, 0.78), "chrome_crest")
    mirror_quad((0.26, 0.24, 0.80), (0.54, 0.20, 0.54), (0.58, 0.36, 0.52), (0.56, 0.30, 0.56), "titanium_armor")

    # Dark recessed eye socket cavity
    mirror_quad((0.11, 0.12, 0.76), (0.52, 0.12, 0.50), (0.54, 0.22, 0.52), (0.22, 0.25, 0.78), "obsidian_recess")
    mirror_quad((0.11, 0.12, 0.76), (0.14, 0.03, 0.77), (0.50, 0.05, 0.50), (0.52, 0.12, 0.50), "obsidian_recess")

    # Twin searing crimson optical visor lenses + blazing inner optic cores
    mirror_quad((0.15, 0.15, 0.79), (0.48, 0.18, 0.56), (0.49, 0.23, 0.57), (0.17, 0.21, 0.80), "crimson_visor")
    mirror_quad((0.22, 0.17, 0.80), (0.37, 0.19, 0.69), (0.37, 0.22, 0.70), (0.23, 0.20, 0.81), "crimson_core")

    # Sharp nasal bridge & armored cheek plates
    mirror_quad(c_brow, c_nose, (0.14, 0.03, 0.82), (0.11, 0.12, 0.78), "chrome_crest")
    mirror_quad(c_nose, c_lip_u, (0.20, -0.16, 0.76), (0.14, 0.03, 0.82), "titanium_armor")
    mirror_quad((0.14, 0.03, 0.82), (0.20, -0.16, 0.76), (0.54, -0.10, 0.48), (0.50, 0.05, 0.52), "chrome_crest")
    mirror_quad((0.50, 0.05, 0.52), (0.54, -0.10, 0.48), (0.72, -0.02, 0.12), (0.72, 0.16, 0.16), "titanium_armor")

    # Glowing sub-malar crimson vent slots
    mirror_quad((0.36, -0.12, 0.61), (0.56, -0.08, 0.44), (0.58, -0.13, 0.42), (0.38, -0.17, 0.59), "crimson_visor")

    # Cheek-to-temple armor skirt
    mirror_quad((0.54, -0.10, 0.48), (0.64, -0.32, 0.12), (0.72, -0.02, 0.12), (0.72, -0.02, 0.12), "titanium_armor")

    # Lateral sentinel cowl / ear antenna fins
    mirror_quad((0.72, 0.06, 0.08), (0.94, 0.18, -0.08), (0.86, 0.64, -0.18), (0.66, 0.48, 0.04), "chrome_crest")
    mirror_quad((0.72, 0.06, 0.08), (0.66, 0.48, 0.04), (0.72, 0.42, -0.24), (0.90, 0.10, -0.22), "obsidian_recess")
    mirror_tri((0.86, 0.64, -0.18), (0.98, 0.78, -0.26), (0.72, 0.42, -0.24), "crimson_visor")

    # Upper inner mouth recess (glowing plasma core visible when jaw opens)
    mirror_quad((0.0, -0.18, 0.74), (0.0, -0.34, 0.66), (0.34, -0.28, 0.54), (0.36, -0.16, 0.64), "jaw_grille")

    # Articulated LOWER JAW / MANDIBLE sub-mesh (jaw=True rotates around hinge pivot!)
    j_chin_t = (0.0, -0.32, 0.78)
    j_chin_b = (0.0, -0.66, 0.64)
    mirror_quad(j_chin_t, j_chin_b, (0.24, -0.62, 0.54), (0.28, -0.30, 0.68), "jaw_armor", jaw=True)
    mirror_quad((0.28, -0.30, 0.68), (0.24, -0.62, 0.54), (0.50, -0.46, 0.24), (0.54, -0.24, 0.34), "jaw_armor", jaw=True)
    mirror_quad((0.54, -0.24, 0.34), (0.50, -0.46, 0.24), (0.60, -0.22, -0.06), (0.60, -0.14, 0.02), "obsidian_recess", jaw=True)
    # Glowing crimson mandible slits
    mirror_quad((0.06, -0.33, 0.79), (0.06, -0.46, 0.75), (0.14, -0.45, 0.73), (0.14, -0.32, 0.77), "jaw_grille", jaw=True)
    mirror_quad((0.18, -0.32, 0.75), (0.18, -0.44, 0.71), (0.25, -0.43, 0.67), (0.25, -0.31, 0.71), "jaw_grille", jaw=True)
    # Under-chin bevel closing mandible silhouette
    mirror_quad(j_chin_b, (0.0, -0.68, 0.22), (0.26, -0.58, 0.16), (0.24, -0.62, 0.54), "obsidian_recess", jaw=True)

    # Armored neck column base (stationary relative to cranium)
    mirror_quad((0.0, -0.56, 0.18), (0.0, -0.96, 0.12), (0.34, -0.94, 0.06), (0.32, -0.54, 0.12), "obsidian_recess")
    mirror_quad((0.32, -0.54, 0.12), (0.34, -0.94, 0.06), (0.48, -0.90, -0.24), (0.44, -0.50, -0.22), "titanium_armor")
    mirror_quad((0.06, -0.64, 0.19), (0.06, -0.88, 0.15), (0.16, -0.88, 0.14), (0.16, -0.64, 0.18), "crimson_visor")

    # Back skull cap closing silhouette during head turns
    mirror_quad(c_top_b, (0.22, 0.76, -0.52), (0.52, 0.54, -0.58), (0.0, 0.30, -0.78), "obsidian_recess")
    mirror_quad((0.0, 0.30, -0.78), (0.52, 0.54, -0.58), (0.66, -0.14, -0.34), (0.0, -0.36, -0.62), "obsidian_recess")

    return np.array(verts, dtype=np.float32), faces, np.array(jaw_flags, dtype=bool)


def transform_ultron_vertices(
    base_verts: np.ndarray,
    jaw_mask: np.ndarray,
    *,
    yaw: float = 0.0,
    pitch: float = 0.0,
    roll: float = 0.0,
    jaw_open: float = 0.0,
) -> np.ndarray:
    """Apply jaw hinge rotation + head yaw/pitch/roll in vectorized numpy."""
    v = base_verts.copy()
    if jaw_open > 1e-4:
        pivot = np.array([0.0, -0.22, -0.06], dtype=np.float32)
        jv = v[jaw_mask] - pivot
        ca, sa = math.cos(jaw_open), math.sin(jaw_open)
        ry = jv[:, 1] * ca - jv[:, 2] * sa
        rz = jv[:, 1] * sa + jv[:, 2] * ca
        jv[:, 1] = ry
        jv[:, 2] = rz
        v[jaw_mask] = jv + pivot

    cy, sy = math.cos(yaw), math.sin(yaw)
    cx, sx = math.cos(pitch), math.sin(pitch)
    cz, sz = math.cos(roll), math.sin(roll)

    ry_m = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float32)
    rx_m = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float32)
    rz_m = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
    rot = ry_m @ rx_m @ rz_m
    return v @ rot.T


class UltronAvatarWindow(QWidget):
    """Floating draggable 3D low-poly Ultron sentinel head with live jaw & HN/niche caption bubble."""

    fact_requested = Signal()
    position_changed = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ULTRON 3D Sentinel")
        self.setFixedSize(244, 326)
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._verts, self._faces, self._jaw_mask = build_ultron_mesh()
        self._metal_tex = build_high_contrast_metal_texture(512)

        self._yaw = 0.0
        self._pitch = 0.0
        self._roll = 0.0
        self._jaw = 0.0
        self._target_jaw = 0.0
        self._energy = 0.15
        self._state = "OFFLINE"
        self._theme = "ultron"
        self._phase = 0.0
        self._caption = ""
        self._caption_until = 0.0
        self._drag_offset: QPoint | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addStretch(1)

        self.fact_btn = QPushButton("⚡ FACT")
        self.fact_btn.setFixedSize(64, 22)
        self.fact_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fact_btn.setToolTip("Drop a fresh Hacker News / niche Ultron insight")
        self.fact_btn.setStyleSheet(
            "QPushButton { background: rgba(18, 12, 16, 220); color: #FF4D5E; "
            "border: 1px solid #FF2A3C; border-radius: 11px; font-size: 9px; font-weight: 800; }"
            "QPushButton:hover { background: #FF2A3C; color: #FFFFFF; }"
        )
        self.fact_btn.clicked.connect(self.fact_requested.emit)
        lay.addWidget(self.fact_btn, 0, Qt.AlignmentFlag.AlignRight)

        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30-60 FPS smooth 3D pose tracking
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        _exclude_from_capture(int(self.winId()))

    def update_live_state(
        self,
        *,
        output_rms: float,
        input_rms: float,
        state: str,
        theme: str = "ultron",
    ) -> None:
        self._state = state
        self._theme = theme
        # Drive jaw openness cleanly from speech energy
        self._target_jaw = min(0.32, max(0.0, float(output_rms) * 0.42)) if (output_rms > 0.03 or state == "SPEAKING") else 0.0
        self._energy = max(0.15, min(1.0, max(float(output_rms), float(input_rms))))

    def set_caption(self, text: str, *, ttl_s: float = 14.0) -> None:
        cleaned = " ".join((text or "").strip().split())
        if not cleaned:
            return
        self._caption = cleaned[:190] + ("…" if len(cleaned) > 190 else "")
        self._caption_until = time.monotonic() + float(ttl_s)
        self.update()

    def _tick(self) -> None:
        dt_phase = 0.09 if self._state in {"SPEAKING", "THINKING", "ACTING"} else 0.035
        self._phase = (self._phase + dt_phase) % (2.0 * math.pi)

        # Live gaze tracking toward mouse cursor
        cx = self.x() + self.width() * 0.5
        cy = self.y() + 120.0
        mx, my = _cursor_xy()
        if mx == 0.0 and my == 0.0:
            tyaw = 0.14 * math.sin(self._phase * 0.45)
            tpitch = 0.05 * math.cos(self._phase * 0.35)
        else:
            dx = (mx - cx) / 700.0
            dy = (my - cy) / 550.0
            tyaw = max(-0.48, min(0.48, dx * 0.46)) + 0.04 * math.sin(self._phase * 0.4)
            tpitch = max(-0.30, min(0.30, -dy * 0.28)) + 0.03 * math.cos(self._phase * 0.3)

        troll = 0.12 if self._state == "THINKING" else 0.03 * math.sin(self._phase * 0.5)
        if self._state == "SPEAKING":
            tpitch += 0.04 * math.sin(self._phase * 2.4)

        self._yaw += (tyaw - self._yaw) * 0.18
        self._pitch += (tpitch - self._pitch) * 0.18
        self._roll += (troll - self._roll) * 0.14
        self._jaw += (self._target_jaw - self._jaw) * 0.36
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self.position_changed.emit(self.x(), self.y())
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.fact_requested.emit()
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        is_jarvis = self._theme == "jarvis"
        accent = QColor("#00E5FF" if is_jarvis else "#FF2A3C")
        accent_bright = QColor("#E0F7FA" if is_jarvis else "#FFE4E6")
        center_x = self.width() * 0.5
        center_y = 122.0 + 4.0 * math.sin(self._phase * 0.7)

        # Backplate crimson/cyan aura halo
        aura = QRadialGradient(center_x, center_y, 110.0)
        c_aura = QColor(accent)
        c_aura.setAlpha(int(48 + 70 * self._energy))
        aura.setColorAt(0.0, c_aura)
        aura.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(aura)
        p.drawEllipse(QRectF(center_x - 110.0, center_y - 110.0, 220.0, 220.0))

        # Transform & project 3D vertices
        tv = transform_ultron_vertices(
            self._verts,
            self._jaw_mask,
            yaw=self._yaw,
            pitch=self._pitch,
            roll=self._roll,
            jaw_open=self._jaw,
        )
        cam_dist = 3.1
        scale = 235.0
        z_cam = cam_dist - tv[:, 2]
        z_cam = np.maximum(0.5, z_cam)
        px = center_x + (tv[:, 0] * scale) / z_cam
        py = center_y - (tv[:, 1] * scale) / z_cam

        # Key & crimson rim lighting vectors
        light_key = np.array([-0.42, 0.58, 0.70], dtype=np.float32)
        light_key /= np.linalg.norm(light_key)
        light_rim = np.array([0.45, -0.68, 0.58], dtype=np.float32)
        light_rim /= np.linalg.norm(light_rim)
        view_dir = np.array([0.0, 0.0, 1.0], dtype=np.float32)
        half_vec = light_key + view_dir
        half_vec /= np.linalg.norm(half_vec)

        draw_list: list[tuple[float, QPolygonF, str, float, float, float]] = []
        for idx_list, mat in self._faces:
            i0, i1, i2 = idx_list
            p0, p1, p2 = tv[i0], tv[i1], tv[i2]
            normal = np.cross(p1 - p0, p2 - p0)
            n_len = float(np.linalg.norm(normal))
            if n_len < 1e-6:
                continue
            n = normal / n_len
            if n[2] <= 0.0 and mat not in {"crimson_visor", "crimson_core", "jaw_grille"}:
                continue
            avg_z = float((p0[2] + p1[2] + p2[2]) / 3.0)
            diff = max(0.0, float(np.dot(n, light_key)))
            spec = max(0.0, float(np.dot(n, half_vec))) ** 16.0
            rim = max(0.0, float(np.dot(n, light_rim)))
            poly = QPolygonF(
                [
                    QPointF(float(px[i0]), float(py[i0])),
                    QPointF(float(px[i1]), float(py[i1])),
                    QPointF(float(px[i2]), float(py[i2])),
                ]
            )
            draw_list.append((avg_z, poly, mat, diff, spec, rim))

        draw_list.sort(key=lambda item: item[0])
        tex_brush = QBrush(self._metal_tex)
        glow_boost = 0.72 + 0.55 * self._energy + 0.12 * math.sin(self._phase * 2.5)

        for _z, poly, mat, diff, spec, rim in draw_list:
            if mat in {"crimson_visor", "crimson_core", "jaw_grille"}:
                c = QColor(accent_bright if mat == "crimson_core" else accent)
                if mat == "jaw_grille":
                    c.setAlpha(int(min(255, (140 + 115 * self._energy) * (0.6 + 1.4 * self._jaw))))
                else:
                    c.setAlpha(int(min(255, 210 + 45 * min(1.0, glow_boost))))
                p.setBrush(c)
                p.setPen(QPen(accent_bright if mat == "crimson_core" else accent, 1.0))
                p.drawPolygon(poly)
                continue

            if mat == "chrome_crest":
                base_l = 42.0 + 185.0 * diff + 120.0 * spec
                r = int(min(255, base_l + 68.0 * rim * (0.15 if is_jarvis else 1.0)))
                g = int(min(255, base_l + 4.0 + (75.0 * rim if is_jarvis else 0.0)))
                b = int(min(255, base_l + 18.0 + (95.0 * rim if is_jarvis else 0.0)))
                edge_c = QColor(235, 240, 250, 150)
            elif mat == "titanium_armor" or mat == "jaw_armor":
                base_l = 24.0 + 148.0 * diff + 92.0 * spec
                r = int(min(255, base_l + 64.0 * rim * (0.1 if is_jarvis else 1.0)))
                g = int(min(255, base_l + 2.0 + (60.0 * rim if is_jarvis else 0.0)))
                b = int(min(255, base_l + 14.0 + (82.0 * rim if is_jarvis else 0.0)))
                edge_c = QColor(180, 192, 210, 95)
            else:  # obsidian_recess
                base_l = 8.0 + 54.0 * diff + 36.0 * spec
                r = int(min(255, base_l + 32.0 * rim * (0.1 if is_jarvis else 1.0)))
                g = int(min(255, base_l + 1.0))
                b = int(min(255, base_l + 8.0))
                edge_c = QColor(110, 120, 138, 70)

            p.setBrush(QColor(r, g, b, 248))
            p.setPen(QPen(edge_c, 0.8))
            p.drawPolygon(poly)

            # High-resolution high-contrast procedural brushed-metal texture overlay
            p.setBrush(tex_brush)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(poly)

        # Eye optic bloom glow
        for side_x in (-0.30, 0.30):
            ev = transform_ultron_vertices(
                np.array([[side_x, 0.18, 0.72]], dtype=np.float32),
                np.array([False]),
                yaw=self._yaw,
                pitch=self._pitch,
                roll=self._roll,
            )[0]
            ez = max(0.5, cam_dist - float(ev[2]))
            ex = center_x + (float(ev[0]) * scale) / ez
            ey = center_y - (float(ev[1]) * scale) / ez
            rg = QRadialGradient(ex, ey, 22.0)
            gc = QColor(accent)
            gc.setAlpha(int(min(220, 110 + 90 * glow_boost)))
            rg.setColorAt(0.0, gc)
            rg.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setBrush(rg)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(ex - 22.0, ey - 22.0, 44.0, 44.0))

        # Floating speech / Hacker News / niche caption ticker card
        now = time.monotonic()
        if self._caption and now < self._caption_until:
            rem = self._caption_until - now
            alpha = int(max(0.0, min(1.0, rem / 1.5)) * 238)
            rect = QRectF(8.0, 232.0, self.width() - 16.0, 68.0)
            bg = QColor(11, 12, 18, alpha)
            border = QColor(accent)
            border.setAlpha(alpha)
            p.setBrush(bg)
            p.setPen(QPen(border, 1.3))
            p.drawRoundedRect(rect, 9.0, 9.0)
            txt_c = QColor(242, 244, 248, alpha)
            p.setPen(txt_c)
            p.setFont(QFont("Segoe UI", 8))
            p.drawText(
                rect.adjusted(8.0, 5.0, -8.0, -5.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap,
                self._caption,
            )
