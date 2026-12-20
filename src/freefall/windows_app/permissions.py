"""Granular action classification and Smart / Per-Action / Turbo permission engine."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .settings import AppSettings, DEFAULT_PER_ACTION_RULES

Decision = Literal["allow", "ask", "deny", "dry_run"]


class ActionCategory:
    MOUSE = "mouse"
    KEYBOARD = "keyboard"
    APPS = "apps"
    SHELL_READONLY = "shell_readonly"
    SHELL_WRITE = "shell_write"
    DESTRUCTIVE = "destructive"

    ALL = (MOUSE, KEYBOARD, APPS, SHELL_READONLY, SHELL_WRITE, DESTRUCTIVE)

    LABELS = {
        MOUSE: "Mouse (Click / Move / Drag / Scroll)",
        KEYBOARD: "Keyboard (Type / Hotkeys)",
        APPS: "Apps & Windows (Launch / Focus)",
        SHELL_READONLY: "Shell — Read-Only Commands",
        SHELL_WRITE: "Shell — Write / Install / Mutate",
        DESTRUCTIVE: "Destructive (Delete / Kill / Shutdown / Reset)",
    }


_DESTRUCTIVE_PATTERNS = [
    re.compile(r"(?:^|[\s;|&(])(?:remove-item|ri|rm|del|erase|rd|rmdir)(?:\s|$)", re.I),
    re.compile(r"(?:^|[\s;|&(])(?:format-volume|format(?:\s+[a-z]:|\s+/)|diskpart|bcdedit|cipher\s+/w)\b", re.I),
    re.compile(r"(?:^|[\s;|&(])(?:stop-computer|restart-computer|shutdown)\b", re.I),
    re.compile(r"(?:^|[\s;|&(])(?:taskkill|stop-process|kill)\b", re.I),
    re.compile(r"\breg\s+delete\b", re.I),
    re.compile(r"\bremove-itemproperty\b", re.I),
    re.compile(r"\bclear-content\b", re.I),
    re.compile(r"\bnet\s+user\b", re.I),
    re.compile(r"\bgit\s+(?:reset\s+--hard|clean\s+-[a-z]*f|push\s+(?:--force|-f))\b", re.I),
    re.compile(r"\b(?:icacls|takeown|send-mailmessage)\b", re.I),
    re.compile(r"\bcurl\b.*\s(?:-X|--request)\s*DELETE\b", re.I),
]

_WRITE_PATTERNS = [
    re.compile(r"(?<!\d)>>?(?!&)"),  # file redirection (> or >>)
    re.compile(r"(?:^|[\s;|&(])(?:set-content|add-content|out-file|new-item|mkdir|md|copy-item|cp|copy|move-item|mv|move|rename-item|ren|start-service|stop-service|restart-service)\b", re.I),
    re.compile(r"\b(?:pip|pip3|uv|npm|pnpm|yarn|winget|choco|scoop)\s+(?:install|uninstall|upgrade|update|remove|add)\b", re.I),
    re.compile(r"\bgit\s+(?:commit|push|pull|merge|rebase|checkout|switch|add|tag|stash)\b", re.I),
    re.compile(r"\b(?:invoke-webrequest|iwr|wget|curl)\b.*(?:-OutFile|-o\s|--output)\b", re.I),
    re.compile(r"\breg\s+add\b", re.I),
    re.compile(r"\bset-[a-z]+\b", re.I),
    re.compile(r"`|\$\("),  # subshell / backtick expansion
]

_READONLY_EXACT = {
    "dir",
    "ls",
    "gci",
    "get-childitem",
    "get-content",
    "cat",
    "type",
    "get-process",
    "ps",
    "get-service",
    "get-date",
    "get-location",
    "pwd",
    "whoami",
    "hostname",
    "ipconfig",
    "systeminfo",
    "ver",
    "echo",
    "write-output",
    "where",
    "where.exe",
    "get-command",
    "get-volume",
    "get-psdrive",
    "findstr",
    "select-string",
    "select-object",
    "select",
    "sort-object",
    "sort",
    "measure-object",
    "format-table",
    "format-list",
    "head",
    "tail",
    "tasklist",
    "netstat",
    "arp",
    "route",
    "tree",
    "env",
    "get-childitem",
}


def _is_readonly_segment(seg: str) -> bool:
    s = seg.strip()
    if not s:
        return True
    tokens = s.split()
    head = tokens[0].lower().rstrip(";")
    if head in _READONLY_EXACT:
        return True
    if head == "git" and len(tokens) >= 2 and tokens[1].lower() in {"status", "log", "diff", "branch", "show", "rev-parse"}:
        return True
    if head in {"python", "python3", "py", "node", "npm", "cargo", "rustc"} and len(tokens) >= 2 and tokens[1] in {"--version", "-V", "-v"}:
        return True
    return False


def classify_shell_command(command: str) -> str:
    """Classify a PowerShell or CMD command as shell_readonly, shell_write, or destructive."""
    text = (command or "").strip()
    if not text:
        return ActionCategory.SHELL_READONLY
    for pat in _DESTRUCTIVE_PATTERNS:
        if pat.search(text):
            return ActionCategory.DESTRUCTIVE
    for pat in _WRITE_PATTERNS:
        if pat.search(text):
            return ActionCategory.SHELL_WRITE
    # Split chains and pipelines; every segment must be strictly read-only.
    segments = re.split(r"\s*(?:&&|\|\||;|\|)\s*", text)
    if segments and all(_is_readonly_segment(seg) for seg in segments):
        return ActionCategory.SHELL_READONLY
    return ActionCategory.SHELL_WRITE


@dataclass
class PermissionManager:
    settings: AppSettings

    def rule_for(self, category: str) -> str:
        mode = self.settings.permission_mode
        if mode == "turbo":
            return "auto"
        if mode == "smart":
            return "auto" if category in {
                ActionCategory.MOUSE,
                ActionCategory.KEYBOARD,
                ActionCategory.APPS,
                ActionCategory.SHELL_READONLY,
            } else "ask"
        return self.settings.per_action_rules.get(
            category, DEFAULT_PER_ACTION_RULES.get(category, "ask")
        )

    def decide(self, category: str, detail: str = "") -> Decision:
        if self.settings.dry_run:
            return "dry_run"
        rule = self.rule_for(category)
        if rule == "auto":
            return "allow"
        if rule == "deny":
            return "deny"
        return "ask"

    def allow_category_always(self, category: str) -> None:
        if category not in ActionCategory.ALL:
            return
        if self.settings.permission_mode == "smart":
            # Promote Smart defaults into per_action and switch this category to auto.
            self.settings.per_action_rules = {
                ActionCategory.MOUSE: "auto",
                ActionCategory.KEYBOARD: "auto",
                ActionCategory.APPS: "auto",
                ActionCategory.SHELL_READONLY: "auto",
                ActionCategory.SHELL_WRITE: "ask",
                ActionCategory.DESTRUCTIVE: "ask",
            }
            self.settings.permission_mode = "per_action"
        self.settings.per_action_rules[category] = "auto"
        self.settings.save()
