"""Offline Ollama local agent fallback + Windows SAPI offline dictation."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from typing import Any

import httpx

from .assistant_tools import get_system_status
from .executor import WindowsExecutor
from .settings import AppSettings, build_system_prompt

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)

OLLAMA_TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Launch a Windows app, path, or URL (e.g. notepad, calc, cmd, chrome, https://...).",
            "parameters": {
                "type": "object",
                "properties": {"target": {"type": "string"}},
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a PowerShell or CMD command on Windows.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "shell": {"type": "string", "enum": ["powershell", "cmd"]},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": "Click at normalized (x, y) 0..1000 coordinates.",
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "number"}, "y": {"type": "number"}, "button": {"type": "string"}},
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type text into the focused window.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "press_enter": {"type": "boolean"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "press_keys",
            "description": "Press key or combo like 'enter', 'win', 'ctrl+c', 'alt+tab'.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "focus_window",
            "description": "Focus a visible window by title substring.",
            "parameters": {
                "type": "object",
                "properties": {"title": {"type": "string"}},
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ui_elements",
            "description": "Inspect interactive UI elements and normalized (x, y) coordinates in the foreground window.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_status",
            "description": "Get live CPU, RAM, battery, disks, and active window.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "Save a persistent note/preference.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string"}, "value": {"type": "string"}},
                "required": ["key", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "Recall saved notes matching optional query.",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": "Set a spoken reminder after N seconds.",
            "parameters": {
                "type": "object",
                "properties": {"seconds": {"type": "number"}, "message": {"type": "string"}},
                "required": ["seconds", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web via DuckDuckGo.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
]


def list_ollama_models(base_url: str = "http://127.0.0.1:11434") -> list[str]:
    url = base_url.rstrip("/") + "/api/tags"
    try:
        with httpx.Client(timeout=3.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
        return [str(m["name"]) for m in (data.get("models") or []) if m.get("name")]
    except Exception:
        return []


def extract_tool_call(text: str) -> tuple[str, dict[str, Any]] | None:
    """Fallback parser for small local models returning `{\"tool\": ..., \"args\": ...}`."""
    raw = (text or "").strip()
    if not raw:
        return None
    candidates = [m.group(1) for m in _FENCE_RE.finditer(raw)]
    if not candidates and raw.startswith("{") and raw.endswith("}"):
        candidates = [raw]
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("tool"), str):
            args = obj.get("args") if isinstance(obj.get("args"), dict) else {}
            return obj["tool"], args
    return None


def listen_once_offline_sapi(timeout_s: float = 8.0) -> str | None:
    """Capture one spoken English phrase offline via Windows SAPI DictationGrammar."""
    ps_cmd = (
        "Add-Type -AssemblyName System.Speech; "
        "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine([System.Globalization.CultureInfo]::new('en-US')); "
        "$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
        "$rec.SetInputToDefaultAudioDevice(); "
        f"$res = $rec.Recognize([TimeSpan]::FromSeconds({max(2, int(timeout_s))})); "
        "if ($res -and $res.Text) { [Console]::Out.WriteLine($res.Text) }; "
        "$rec.Dispose()"
    )
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=max(4, int(timeout_s) + 4),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            txt = (res.stdout or "").strip()
            return txt or None
    except Exception:
        return None
    return None


class OllamaLocalAgent:
    """Local offline/fallback reasoning + PC tool loop via Ollama `/api/chat`."""

    def __init__(self, settings: AppSettings, executor: WindowsExecutor) -> None:
        self.settings = settings
        self.executor = executor
        self._history: list[dict[str, Any]] = []

    def reset(self) -> None:
        self._history.clear()

    async def _run_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return await self.executor.dispatch_tool(name, args)

    async def run_turn(
        self,
        user_text: str,
        *,
        on_log: Callable[[str, str], None] | None = None,
    ) -> str:
        status = get_system_status()
        wins = await self.executor.list_windows()
        sys_prompt = (
            build_system_prompt(
                self.settings.persona,
                self.settings.custom_prompt,
                self.settings.permission_mode,
                self.settings.dry_run,
            )
            + "\n\nLocal mode note: You can call tools directly OR output a single JSON block "
            '```json\n{"tool": "tool_name", "args": {...}}\n``` when acting. '
            f"Current active window: {status.get('active_window')!r}. "
            f"Visible windows count: {wins.get('count', 0)}."
        )

        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        messages.extend(self._history[-6:])
        messages.append({"role": "user", "content": user_text})

        url = self.settings.ollama_url.rstrip("/") + "/api/chat"
        model = self.settings.ollama_model or "qwen3.5:2b"
        final_reply = ""

        async with httpx.AsyncClient(timeout=45.0) as client:
            for _step in range(4):
                payload = {
                    "model": model,
                    "messages": messages,
                    "tools": OLLAMA_TOOL_SPECS,
                    "stream": False,
                }
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                msg = data.get("message") or {}
                content = str(msg.get("content") or "").strip()
                tool_calls = msg.get("tool_calls") or []

                if tool_calls:
                    messages.append(msg)
                    for tc in tool_calls:
                        fn = tc.get("function") or {}
                        tname = str(fn.get("name") or "")
                        targs = fn.get("arguments") or {}
                        if isinstance(targs, str):
                            try:
                                targs = json.loads(targs)
                            except ValueError:
                                targs = {}
                        if on_log:
                            on_log("tool", f"[local] {tname}({targs})")
                        res = await self._run_tool(tname, targs if isinstance(targs, dict) else {})
                        if on_log:
                            on_log("tool_result", f"{tname} -> {res.get('status') or ('ok' if res.get('ok') else 'failed')}")
                        messages.append({"role": "tool", "content": json.dumps(res)})
                    continue

                parsed = extract_tool_call(content)
                if parsed is not None:
                    tname, targs = parsed
                    if on_log:
                        on_log("tool", f"[local] {tname}({targs})")
                    res = await self._run_tool(tname, targs)
                    if on_log:
                        on_log("tool_result", f"{tname} -> {res.get('status') or ('ok' if res.get('ok') else 'failed')}")
                    messages.append({"role": "assistant", "content": content})
                    messages.append({"role": "user", "content": f"Tool result for {tname}: {json.dumps(res)}. Reply concisely."})
                    continue

                final_reply = content
                break

        if not final_reply:
            final_reply = "Task executed."

        self._history.append({"role": "user", "content": user_text})
        self._history.append({"role": "assistant", "content": final_reply})
        return final_reply
