"""Hybrid perception: fast Windows UI Automation + anti-overlap Set-of-Mark `[1..48]` badges."""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .._win32 import ensure_dpi_aware
from .settings import repo_root

_INTERACTIVE_UIA_TYPES: dict[int, str] = {
    50000: "Button",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Link",
    50007: "ListItem",
    50011: "MenuItem",
    50013: "RadioButton",
    50015: "Slider",
    50018: "TabItem",
    50019: "TabItem",
    50020: "Text",
    50024: "TreeItem",
}

_SOM_COLORS = (
    (255, 42, 60),    # crimson (Ultron)
    (59, 130, 246),   # blue
    (16, 185, 129),   # emerald
    (245, 158, 11),   # amber
    (168, 85, 247),   # violet
    (6, 182, 212),    # cyan
)


@dataclass(frozen=True)
class UIElement:
    id: int
    name: str
    control_type: str
    left: int
    top: int
    right: int
    bottom: int
    cx_norm: float
    cy_norm: float


def deduplicate_elements(
    raw_elements: list[UIElement],
    *,
    min_dist_px: int = 18,
    limit: int = 48,
) -> list[UIElement]:
    """Drop zero-area or overlapping duplicate controls and renumber cleanly 1..N."""
    kept: list[UIElement] = []
    centers: list[tuple[float, float]] = []

    for el in raw_elements:
        w = el.right - el.left
        h = el.bottom - el.top
        if w < 6 or h < 6:
            continue
        cx = (el.left + el.right) / 2.0
        cy = (el.top + el.bottom) / 2.0
        if any(math.hypot(cx - ox, cy - oy) < min_dist_px for ox, oy in centers):
            continue
        centers.append((cx, cy))
        kept.append(
            UIElement(
                id=len(kept) + 1,
                name=el.name[:64].strip(),
                control_type=el.control_type,
                left=el.left,
                top=el.top,
                right=el.right,
                bottom=el.bottom,
                cx_norm=el.cx_norm,
                cy_norm=el.cy_norm,
            )
        )
        if len(kept) >= limit:
            break
    return kept


def collect_uia_elements(
    geom: Any,
    *,
    max_elements: int = 48,
    timeout_s: float = 0.30,
    max_nodes: int = 260,
) -> list[UIElement]:
    """Fast breadth-first Windows UI Automation scan capped by time and node count."""
    import ctypes

    ensure_dpi_aware()
    hwnd = ctypes.WinDLL("user32", use_last_error=True).GetForegroundWindow()
    if not hwnd:
        return []
    deadline = time.monotonic() + max(0.08, timeout_s)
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
                return []

            raw: list[UIElement] = []
            walker = uia.ControlViewWalker
            queue: deque[tuple[Any, int]] = deque([(root, 0)])
            visited = 0

            while queue and visited < max_nodes and time.monotonic() < deadline:
                node, depth = queue.popleft()
                visited += 1
                try:
                    if node.CurrentIsOffscreen:
                        continue
                    ctype = int(node.CurrentControlType)
                    label = _INTERACTIVE_UIA_TYPES.get(ctype)
                    if label is not None and label != "Text":
                        rect = node.CurrentBoundingRectangle
                        if rect.right > rect.left + 6 and rect.bottom > rect.top + 6:
                            if (
                                rect.right > geom.left
                                and rect.left < geom.left + geom.width
                                and rect.bottom > geom.top
                                and rect.top < geom.top + geom.height
                            ):
                                name = (node.CurrentName or "").strip()
                                cx = (rect.left + rect.right) / 2.0
                                cy = (rect.top + rect.bottom) / 2.0
                                nx = round(
                                    max(0.0, min(1000.0, (cx - geom.left) * 1000.0 / max(1, geom.width - 1))),
                                    1,
                                )
                                ny = round(
                                    max(0.0, min(1000.0, (cy - geom.top) * 1000.0 / max(1, geom.height - 1))),
                                    1,
                                )
                                raw.append(
                                    UIElement(
                                        id=0,
                                        name=name,
                                        control_type=label,
                                        left=int(rect.left),
                                        top=int(rect.top),
                                        right=int(rect.right),
                                        bottom=int(rect.bottom),
                                        cx_norm=nx,
                                        cy_norm=ny,
                                    )
                                )
                    if depth < 6 and time.monotonic() < deadline:
                        child = walker.GetFirstChildElement(node)
                        while child and visited + len(queue) < max_nodes and time.monotonic() < deadline:
                            queue.append((child, depth + 1))
                            child = walker.GetNextSiblingElement(child)
                except Exception:
                    continue

            return deduplicate_elements(raw, limit=max_elements)
        finally:
            comtypes.CoUninitialize()
    except Exception:
        return []


def annotate_som_image(
    img: Image.Image,
    elements: list[UIElement],
    geom: Any,
) -> Image.Image:
    """Draw anti-overlap numbered Set-of-Mark badges `[1..N]` onto a copy of `img`."""
    if not elements:
        return img
    canvas = img.copy()
    draw = ImageDraw.Draw(canvas, "RGBA")
    sx = canvas.width / max(1, geom.width)
    sy = canvas.height / max(1, geom.height)
    font = ImageFont.load_default()

    for idx, el in enumerate(elements):
        r, g, b = _SOM_COLORS[idx % len(_SOM_COLORS)]
        x1 = max(0, min(canvas.width - 1, int((el.left - geom.left) * sx)))
        y1 = max(0, min(canvas.height - 1, int((el.top - geom.top) * sy)))
        x2 = max(x1 + 2, min(canvas.width - 1, int((el.right - geom.left) * sx)))
        y2 = max(y1 + 2, min(canvas.height - 1, int((el.bottom - geom.top) * sy)))

        draw.rectangle([x1, y1, x2, y2], outline=(r, g, b, 220), width=2)
        badge = str(el.id)
        tw = max(12, len(badge) * 7 + 6)
        th = 14
        bx = x1
        by = max(0, y1 - th + 2)
        draw.rectangle(
            [bx, by, min(canvas.width - 1, bx + tw), min(canvas.height - 1, by + th)],
            fill=(r, g, b, 235),
        )
        draw.text((bx + 3, by + 1), badge, fill=(255, 255, 255, 255), font=font)
    return canvas


def format_element_manifest(elements: list[UIElement], max_items: int = 40) -> str:
    """Compact text list of numbered UI controls for accurate Gemini element targeting."""
    if not elements:
        return ""
    lines = ["Numbered UI elements (prefer click_element(id) / type_into(id, text)):"]
    for el in elements[:max_items]:
        label = f" '{el.name}'" if el.name else ""
        lines.append(f"[{el.id}] {el.control_type}{label} @ ({int(el.cx_norm)},{int(el.cy_norm)})")
    return "\n".join(lines)
