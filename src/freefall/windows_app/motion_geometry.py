"""Aspect-ratio-true 2D geometry, closed polygon kinematics, parametric curves & pointer etiquette."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


def smootherstep(t: float) -> float:
    """Quintic minimum-jerk easing: zero velocity & acceleration at endpoints."""
    x = max(0.0, min(1.0, float(t)))
    return x * x * x * (x * (6.0 * x - 15.0) + 10.0)


def clamp_polite_pixel(
    px: float,
    py: float,
    geom: Any,
    margin_ratio: float = 0.06,
) -> tuple[float, float]:
    """Keep automated pointer paths politely clear of hot corners, taskbar, and close buttons."""
    mx = max(8.0, float(geom.width) * float(margin_ratio))
    my = max(8.0, float(geom.height) * float(margin_ratio))
    min_x = float(geom.left) + mx
    max_x = float(geom.left + geom.width - 1) - mx
    min_y = float(geom.top) + my
    max_y = float(geom.top + geom.height - 1) - my
    if min_x > max_x:
        min_x = max_x = float(geom.left) + float(geom.width) * 0.5
    if min_y > max_y:
        min_y = max_y = float(geom.top) + float(geom.height) * 0.5
    return max(min_x, min(max_x, float(px))), max(min_y, min(max_y, float(py)))


def _norm_center_to_px(center_x: float, center_y: float, geom: Any) -> tuple[float, float]:
    nx = max(0.0, min(1000.0, float(center_x))) / 1000.0
    ny = max(0.0, min(1000.0, float(center_y))) / 1000.0
    return (
        float(geom.left) + nx * max(1.0, float(geom.width - 1)),
        float(geom.top) + ny * max(1.0, float(geom.height - 1)),
    )


def _normalize_shape_name(shape: str) -> str:
    s = (shape or "wander").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "equilateral_triangle": "triangle",
        "equilateral": "triangle",
        "tri": "triangle",
        "rect": "rectangle",
        "rhombus": "diamond",
        "lozenge": "diamond",
        "orbit": "circle",
        "oval": "ellipse",
        "figure_8": "figure8",
        "figure_eight": "figure8",
        "eight": "figure8",
        "infinity": "figure8",
        "lemniscate": "figure8",
        "wave": "sine",
        "zig_zag": "zigzag",
        "random": "wander",
        "freely": "wander",
        "dance": "wander",
        "patrol": "wander",
        "around": "wander",
        "explore": "wander",
        "roam": "wander",
    }
    return aliases.get(s, s)


@dataclass(frozen=True)
class ShapePlan:
    shape: str
    mode: str  # "polygon" | "parametric"
    duration_s: float
    closed: bool
    vertices: list[tuple[float, float]]
    samples: list[tuple[float, float, float]]  # (px, py, rel_time_s)
    vertex_dwell_s: float = 0.035


def _regular_polygon_vertices(
    cx: float,
    cy: float,
    r_px: float,
    sides: int,
    rotation_deg: float,
    geom: Any,
    margin_ratio: float,
) -> list[tuple[float, float]]:
    n = max(3, min(24, int(sides)))
    rot_rad = math.radians(float(rotation_deg))
    pts: list[tuple[float, float]] = []
    for k in range(n):
        ang = -math.pi / 2.0 + rot_rad + (2.0 * math.pi * k) / n
        pts.append(clamp_polite_pixel(cx + r_px * math.cos(ang), cy + r_px * math.sin(ang), geom, margin_ratio))
    pts.append(pts[0])  # Guarantee exact polygon closure back to V1
    return pts


def _rotate_pt(dx: float, dy: float, rot_rad: float) -> tuple[float, float]:
    c = math.cos(rot_rad)
    s = math.sin(rot_rad)
    return dx * c - dy * s, dx * s + dy * c


def generate_shape_plan(
    shape: str,
    geom: Any,
    *,
    center_x: float = 500.0,
    center_y: float = 500.0,
    radius: float = 240.0,
    duration_s: float = 4.0,
    loops: int = 1,
    sides: int = 3,
    rotation_deg: float = 0.0,
    fps: int = 120,
    margin_ratio: float = 0.07,
) -> ShapePlan:
    """Build an aspect-ratio-true physical pixel motion plan honoring exact `duration_s` and closure."""
    key = _normalize_shape_name(shape)
    dur = max(0.5, min(120.0, float(duration_s)))
    rep = max(1, min(30, int(loops)))
    rate = max(30, min(240, int(fps)))
    rot_rad = math.radians(float(rotation_deg))

    cx, cy = _norm_center_to_px(center_x, center_y, geom)
    min_dim = float(min(max(100, geom.width), max(100, geom.height)))
    r_px = max(24.0, min(min_dim * 0.43, (max(20.0, min(460.0, float(radius))) / 1000.0) * min_dim))

    polygon_shapes = {
        "triangle",
        "right_triangle",
        "square",
        "rectangle",
        "diamond",
        "pentagon",
        "hexagon",
        "heptagon",
        "octagon",
        "polygon",
        "star",
        "zigzag",
    }

    if key in polygon_shapes:
        if key == "triangle":
            base = _regular_polygon_vertices(cx, cy, r_px, 3, rotation_deg, geom, margin_ratio)
        elif key == "right_triangle":
            raw = [(-0.85 * r_px, -0.75 * r_px), (-0.85 * r_px, 0.75 * r_px), (0.95 * r_px, 0.75 * r_px)]
            base = [
                clamp_polite_pixel(cx + rx, cy + ry, geom, margin_ratio)
                for rx, ry in (_rotate_pt(dx, dy, rot_rad) for dx, dy in raw)
            ]
            base.append(base[0])
        elif key == "square":
            half = r_px * 0.85
            raw = [(-half, -half), (half, -half), (half, half), (-half, half)]
            base = [
                clamp_polite_pixel(cx + rx, cy + ry, geom, margin_ratio)
                for rx, ry in (_rotate_pt(dx, dy, rot_rad) for dx, dy in raw)
            ]
            base.append(base[0])
        elif key == "rectangle":
            hx = min(float(geom.width) * 0.36, r_px * 1.35)
            hy = r_px * 0.82
            raw = [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]
            base = [
                clamp_polite_pixel(cx + rx, cy + ry, geom, margin_ratio)
                for rx, ry in (_rotate_pt(dx, dy, rot_rad) for dx, dy in raw)
            ]
            base.append(base[0])
        elif key == "diamond":
            base = _regular_polygon_vertices(cx, cy, r_px, 4, rotation_deg, geom, margin_ratio)
        elif key == "pentagon":
            base = _regular_polygon_vertices(cx, cy, r_px, 5, rotation_deg, geom, margin_ratio)
        elif key == "hexagon":
            base = _regular_polygon_vertices(cx, cy, r_px, 6, rotation_deg, geom, margin_ratio)
        elif key == "heptagon":
            base = _regular_polygon_vertices(cx, cy, r_px, 7, rotation_deg, geom, margin_ratio)
        elif key == "octagon":
            base = _regular_polygon_vertices(cx, cy, r_px, 8, rotation_deg, geom, margin_ratio)
        elif key == "star":
            pts_n = max(4, min(12, int(sides) if int(sides) >= 4 else 5))
            r_in = r_px * 0.382
            base = []
            for k in range(pts_n * 2):
                rad = r_px if (k % 2 == 0) else r_in
                ang = -math.pi / 2.0 + rot_rad + (math.pi * k) / pts_n
                base.append(clamp_polite_pixel(cx + rad * math.cos(ang), cy + rad * math.sin(ang), geom, margin_ratio))
            base.append(base[0])
        elif key == "zigzag":
            w = min(float(geom.width) * 0.38, r_px * 1.5)
            h = r_px * 0.55
            base = []
            for k in range(7):
                x = cx - w + (2.0 * w * k) / 6.0
                y = cy + (-h if k % 2 == 0 else h)
                base.append(clamp_polite_pixel(x, y, geom, margin_ratio))
        else:
            base = _regular_polygon_vertices(cx, cy, r_px, sides, rotation_deg, geom, margin_ratio)

        closed = key != "zigzag"
        vertices = list(base)
        for _ in range(rep - 1):
            vertices.extend(base[1:])

        num_edges = max(1, len(vertices) - 1)
        dwell_s = 0.035 if (dur / num_edges) >= 0.25 else 0.0
        total_dwell = dwell_s * num_edges
        move_total_s = max(0.25, dur - total_dwell)
        edge_dur_s = move_total_s / num_edges
        edge_steps = max(8, int(round(edge_dur_s * rate)))

        samples: list[tuple[float, float, float]] = []
        elapsed = 0.0
        for e_idx in range(num_edges):
            x0, y0 = vertices[e_idx]
            x1, y1 = vertices[e_idx + 1]
            for s_idx in range(1, edge_steps + 1):
                u = s_idx / edge_steps
                e = smootherstep(u)
                t_abs = elapsed + edge_dur_s * u
                samples.append((x0 + (x1 - x0) * e, y0 + (y1 - y0) * e, t_abs))
            elapsed += edge_dur_s
            if dwell_s > 0.0:
                elapsed += dwell_s
                samples.append((x1, y1, elapsed))

        return ShapePlan(
            shape=key,
            mode="polygon",
            duration_s=dur,
            closed=closed,
            vertices=vertices,
            samples=samples,
            vertex_dwell_s=dwell_s,
        )

    # Parametric 120 Hz continuous analytical curves
    total_steps = max(24, int(round(dur * rate)))
    samples = []
    closed = key not in {"spiral", "sine"}
    safe_rx = max(60.0, float(geom.width) * (0.5 - margin_ratio - 0.04))
    safe_ry = max(60.0, float(geom.height) * (0.5 - margin_ratio - 0.04))

    for i in range(total_steps + 1):
        u = i / total_steps
        t_abs = dur * u
        if key == "wander":
            # Multi-harmonic irrational-frequency smooth exploration spanning ~[12%..88%] of display
            w_t = t_abs * 1.15
            px = cx + safe_rx * (
                0.56 * math.sin(w_t * 1.07 + 0.3)
                + 0.30 * math.sin(w_t * 2.39 + 1.1)
                + 0.14 * math.cos(w_t * 3.71 - 0.6)
            )
            py = cy + safe_ry * (
                0.56 * math.cos(w_t * 1.43 - 0.4)
                + 0.30 * math.sin(w_t * 2.83 + 0.7)
                + 0.14 * math.sin(w_t * 4.19 + 1.5)
            )
        else:
            # Smooth cosine ease across overall curve travel while honoring full duration_s
            u_e = 0.5 - 0.5 * math.cos(math.pi * u) if key in {"circle", "ellipse", "figure8", "heart", "lissajous"} else u
            theta = 2.0 * math.pi * rep * u_e
            if key == "circle":
                dx = r_px * math.cos(theta - math.pi / 2.0)
                dy = r_px * math.sin(theta - math.pi / 2.0)
            elif key == "ellipse":
                dx = min(safe_rx, r_px * 1.45) * math.cos(theta - math.pi / 2.0)
                dy = min(safe_ry, r_px * 0.85) * math.sin(theta - math.pi / 2.0)
            elif key == "figure8":
                dx = min(safe_rx, r_px * 1.25) * math.sin(theta)
                dy = min(safe_ry, r_px * 0.65) * math.sin(2.0 * theta)
            elif key == "spiral":
                turns = max(2.5, 2.5 * rep)
                ang = 2.0 * math.pi * turns * u
                rad = r_px * (0.12 + 0.88 * u)
                dx = rad * math.cos(ang)
                dy = rad * math.sin(ang)
            elif key == "heart":
                s = r_px / 17.0
                dx = 16.0 * (math.sin(theta) ** 3) * s
                dy = -(
                    13.0 * math.cos(theta)
                    - 5.0 * math.cos(2.0 * theta)
                    - 2.0 * math.cos(3.0 * theta)
                    - math.cos(4.0 * theta)
                ) * s
            elif key == "sine":
                span_x = min(safe_rx, r_px * 1.65)
                amp_y = min(safe_ry, r_px * 0.65)
                dx = -span_x + 2.0 * span_x * u
                dy = -amp_y * math.sin(2.0 * math.pi * max(2, rep + 1) * u)
            elif key == "lissajous":
                dx = min(safe_rx, r_px * 1.15) * math.sin(3.0 * theta + math.pi / 2.0)
                dy = min(safe_ry, r_px * 0.95) * math.sin(2.0 * theta)
            else:
                # Graceful fallback circle for unknown shape names
                dx = r_px * math.cos(theta - math.pi / 2.0)
                dy = r_px * math.sin(theta - math.pi / 2.0)
            rx, ry = _rotate_pt(dx, dy, rot_rad)
            px, py = cx + rx, cy + ry
        px, py = clamp_polite_pixel(px, py, geom, margin_ratio)
        samples.append((px, py, t_abs))

    return ShapePlan(
        shape=key,
        mode="parametric",
        duration_s=dur,
        closed=closed,
        vertices=[],
        samples=samples,
        vertex_dwell_s=0.0,
    )


def _catmull_rom(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float], t: float) -> tuple[float, float]:
    t2 = t * t
    t3 = t2 * t
    x = 0.5 * (
        (2.0 * p1[0])
        + (-p0[0] + p2[0]) * t
        + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
        + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
    )
    y = 0.5 * (
        (2.0 * p1[1])
        + (-p0[1] + p2[1]) * t
        + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
        + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
    )
    return x, y


def interpolate_catmull_rom_polyline(
    points_px: list[tuple[float, float]],
    duration_s: float,
    *,
    close_path: bool = False,
    smooth_spline: bool = False,
    loops: int = 1,
    fps: int = 120,
) -> list[tuple[float, float, float]]:
    """Interpolate a custom waypoint list with optional auto-closure and Catmull-Rom smoothing."""
    if len(points_px) < 2:
        return [(points_px[0][0], points_px[0][1], 0.0)] if points_px else []
    base = list(points_px)
    if close_path and math.hypot(base[0][0] - base[-1][0], base[0][1] - base[-1][1]) > 1.0:
        base.append(base[0])
    rep = max(1, min(30, int(loops)))
    pts = list(base)
    for _ in range(rep - 1):
        pts.extend(base[1:])

    dur = max(0.25, min(120.0, float(duration_s)))
    rate = max(30, min(240, int(fps)))
    n_seg = len(pts) - 1
    seg_dur = dur / n_seg
    seg_steps = max(6, int(round(seg_dur * rate)))
    out: list[tuple[float, float, float]] = []

    for i in range(n_seg):
        p1 = pts[i]
        p2 = pts[i + 1]
        p0 = pts[i - 1] if i > 0 else (pts[-2] if close_path else p1)
        p3 = pts[i + 2] if i + 2 < len(pts) else (pts[1] if close_path else p2)
        for s in range(1, seg_steps + 1):
            u = s / seg_steps
            if smooth_spline:
                x, y = _catmull_rom(p0, p1, p2, p3, u)
            else:
                e = smootherstep(u)
                x = p1[0] + (p2[0] - p1[0]) * e
                y = p1[1] + (p2[1] - p1[1]) * e
            out.append((x, y, i * seg_dur + seg_dur * u))
    return out
