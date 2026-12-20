"""Zero-LLM <5 ms local voice & text reflex router for FREEFALL // ULTRON."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_APP_TARGETS: dict[str, str] = {
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "vs code": "code",
    "vscode": "code",
    "code": "code",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "powershell": "powershell.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "settings": "ms-settings:",
    "task manager": "taskmgr.exe",
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
}

_CLICK_NUM_RE = re.compile(
    r"^(?:(double|right)\s+)?(?:click|tap|press|hit|select)\s+(?:number\s+|element\s+|#)?(\d{1,3})$"
)
_OPEN_RE = re.compile(r"^(?:open|launch|start)\s+(.+)$")
_RUN_WF_RE = re.compile(r"^(?:run|execute|start)\s+(?:workflow|macro)\s+(.+)$")
_WANDER_RE = re.compile(
    r"^(?:move|dance|wave|wander|glide)\s+(?:the\s+)?(?:mouse|cursor|pointer)\s+(?:around|randomly|freely)(?:\s+for\s+(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?))?$"
)
_SHAPE_RE = re.compile(
    r"^(?:move|trace|draw|glide)\s+(?:the\s+)?(?:mouse|cursor|pointer)\s+(?:around\s+)?(?:in\s+)?(?:an?\s+)?"
    r"(triangle|square|rectangle|diamond|pentagon|hexagon|octagon|star|circle|ellipse|oval|figure\s*8|figure\s+eight|infinity|spiral|heart|sine|wave|lissajous|zigzag)"
    r"(?:\s+shape)?(?:\s+for\s+(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?))?$"
)


@dataclass(frozen=True)
class InstantAction:
    kind: str
    tool: str
    args: dict[str, Any]
    reply: str


def match_instant_command(text: str) -> InstantAction | None:
    """Return a deterministic local action if `text` matches a fast built-in command."""
    s = re.sub(r"[.!?,]+$", "", (text or "").strip().lower())
    s = re.sub(r"\s+", " ", s)
    if not s:
        return None

    # Safety / Stop
    if s in {"stop", "halt", "abort", "cancel", "emergency stop", "freeze"}:
        return InstantAction("stop", "_stop", {}, "Halted.")

    # Overlay / Mode toggles
    if s in {"show numbers", "numbers on", "show badges", "show labels", "label screen"}:
        return InstantAction("mode", "_set_numbers", {"visible": True}, "Numbers on.")
    if s in {"hide numbers", "numbers off", "hide badges", "hide labels"}:
        return InstantAction("mode", "_set_numbers", {"visible": False}, "Numbers off.")
    if s in {"guide mode", "show me mode", "switch to guide"}:
        return InstantAction("mode", "_set_mode", {"guide_mode": True}, "Guide mode active.")
    if s in {"drive mode", "do mode", "switch to drive"}:
        return InstantAction("mode", "_set_mode", {"guide_mode": False, "dry_run": False}, "Drive mode active.")
    if s in {"dry run", "dry run mode", "preview mode", "switch to dry run"}:
        return InstantAction("mode", "_set_mode", {"dry_run": True}, "Dry-run active.")
    if s in {"turbo mode", "switch to turbo"}:
        return InstantAction("mode", "_set_mode", {"permission_mode": "turbo", "dry_run": False}, "Turbo engaged.")
    if s in {"smart mode", "switch to smart"}:
        return InstantAction("mode", "_set_mode", {"permission_mode": "smart", "dry_run": False}, "Smart mode active.")

    # Niche / Hacker News fact reflexes
    if s in {"drop a fact", "tell me a fact", "random fact", "niche fact", "give me a fact"}:
        return InstantAction("intel", "drop_niche_fact", {"source": "auto"}, "Fetching an insight.")
    if s in {"hacker news", "whats on hacker news", "what's on hacker news", "check hacker news"}:
        return InstantAction("intel", "drop_niche_fact", {"source": "hackernews"}, "Scanning Hacker News.")
    if s in {"open that article", "open that story", "open hacker news story", "open last fact"}:
        return InstantAction("intel", "open_last_fact_url", {}, "Opening that link.")

    # Geometry & timed cursor motion reflexes
    m_wander = _WANDER_RE.match(s)
    if m_wander:
        dur = float(m_wander.group(1)) if m_wander.group(1) else 8.0
        dur = max(1.0, min(120.0, dur))
        return InstantAction(
            "geometry",
            "move_in_shape",
            {"shape": "wander", "duration_s": dur},
            f"Gliding across your display for {dur:g} seconds.",
        )

    m_shape = _SHAPE_RE.match(s)
    if m_shape:
        raw_shape = m_shape.group(1).replace(" ", "_")
        dur = float(m_shape.group(2)) if m_shape.group(2) else 4.5
        dur = max(1.0, min(120.0, dur))
        return InstantAction(
            "geometry",
            "move_in_shape",
            {"shape": raw_shape, "duration_s": dur},
            f"Tracing a clean {raw_shape.replace('_', ' ')}.",
        )

    # Numbered Set-of-Mark clicking: "click 4", "double click 2", "right click 7"
    m_click = _CLICK_NUM_RE.match(s)
    if m_click:
        modifier = m_click.group(1) or ""
        el_id = int(m_click.group(2))
        button = "right" if modifier == "right" else "left"
        clicks = 2 if modifier == "double" else 1
        return InstantAction(
            "som_click",
            "click_element",
            {"id": el_id, "button": button, "clicks": clicks},
            f"Clicked {el_id}.",
        )

    # Workflow macro shortcut
    m_wf = _RUN_WF_RE.match(s)
    if m_wf:
        wf_name = m_wf.group(1).strip()
        return InstantAction("workflow", "run_workflow", {"name": wf_name}, f"Running workflow {wf_name}.")

    # Fast app / site launcher
    m_open = _OPEN_RE.match(s)
    if m_open:
        target_key = m_open.group(1).strip()
        if target_key in _APP_TARGETS:
            return InstantAction("app", "open_app", {"target": _APP_TARGETS[target_key]}, f"Opening {target_key}.")

    # Deterministic scroll / navigation / editing / media grammar
    exact: dict[str, tuple[str, dict[str, Any], str]] = {
        "scroll down": ("scroll", {"x": 500, "y": 500, "delta_y": -5}, "Scrolled down."),
        "scroll way down": ("scroll", {"x": 500, "y": 500, "delta_y": -14}, "Scrolled down."),
        "scroll up": ("scroll", {"x": 500, "y": 500, "delta_y": 5}, "Scrolled up."),
        "scroll way up": ("scroll", {"x": 500, "y": 500, "delta_y": 14}, "Scrolled up."),
        "page down": ("press_keys", {"keys": "pagedown"}, "Page down."),
        "page up": ("press_keys", {"keys": "pageup"}, "Page up."),
        "go back": ("press_keys", {"keys": "alt+left"}, "Back."),
        "go forward": ("press_keys", {"keys": "alt+right"}, "Forward."),
        "refresh": ("press_keys", {"keys": "ctrl+r"}, "Refreshed."),
        "reload": ("press_keys", {"keys": "ctrl+r"}, "Reloaded."),
        "new tab": ("press_keys", {"keys": "ctrl+t"}, "New tab."),
        "close tab": ("press_keys", {"keys": "ctrl+w"}, "Closed tab."),
        "next tab": ("press_keys", {"keys": "ctrl+tab"}, "Next tab."),
        "previous tab": ("press_keys", {"keys": "ctrl+shift+tab"}, "Previous tab."),
        "reopen tab": ("press_keys", {"keys": "ctrl+shift+t"}, "Reopened tab."),
        "switch window": ("press_keys", {"keys": "alt+tab"}, "Switched window."),
        "minimize": ("press_keys", {"keys": "win+down"}, "Minimized."),
        "maximize": ("press_keys", {"keys": "win+up"}, "Maximized."),
        "close window": ("press_keys", {"keys": "alt+f4"}, "Closed window."),
        "copy": ("press_keys", {"keys": "ctrl+c"}, "Copied."),
        "paste": ("press_keys", {"keys": "ctrl+v"}, "Pasted."),
        "cut": ("press_keys", {"keys": "ctrl+x"}, "Cut."),
        "undo": ("press_keys", {"keys": "ctrl+z"}, "Undone."),
        "redo": ("press_keys", {"keys": "ctrl+y"}, "Redone."),
        "select all": ("press_keys", {"keys": "ctrl+a"}, "Selected all."),
        "save": ("press_keys", {"keys": "ctrl+s"}, "Saved."),
        "press enter": ("press_keys", {"keys": "enter"}, "Enter."),
        "press escape": ("press_keys", {"keys": "esc"}, "Escape."),
        "volume up": ("press_keys", {"keys": "volume_up"}, "Volume up."),
        "volume down": ("press_keys", {"keys": "volume_down"}, "Volume down."),
        "mute": ("press_keys", {"keys": "volume_mute"}, "Toggled mute."),
        "unmute": ("press_keys", {"keys": "volume_mute"}, "Toggled mute."),
        "play": ("press_keys", {"keys": "media_play_pause"}, "Play/pause."),
        "pause": ("press_keys", {"keys": "media_play_pause"}, "Play/pause."),
        "next track": ("press_keys", {"keys": "media_next"}, "Next track."),
        "previous track": ("press_keys", {"keys": "media_prev"}, "Previous track."),
    }
    if s in exact:
        tool, args, reply = exact[s]
        return InstantAction("instant", tool, args, reply)
    return None
