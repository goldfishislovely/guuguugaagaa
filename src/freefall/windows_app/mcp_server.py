"""Built-in newline-delimited JSON-RPC 2.0 stdio MCP server for FREEFALL // ULTRON."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
from typing import Any

from .assistant_tools import get_system_status
from .executor import WindowsExecutor
from .perception import format_element_manifest
from .permissions import PermissionManager
from .settings import AppSettings

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "desktop_observe",
        "description": "Capture a Set-of-Mark annotated desktop screenshot + numbered UI element manifest.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "click_element",
        "description": "Click a numbered Set-of-Mark element [1..48] with 120 Hz smooth glide.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "clicks": {"type": "integer"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "desktop_act",
        "description": "Run a desktop tool (click, move_mouse, drag, scroll, type_text, press_keys, open_app, focus_window, action_block).",
        "inputSchema": {
            "type": "object",
            "properties": {"action": {"type": "string"}, "args": {"type": "object"}},
            "required": ["action"],
        },
    },
    {
        "name": "guide_highlight",
        "description": "Draw a non-intrusive visual highlight ring or box on screen without clicking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "label": {"type": "string"},
                "kind": {"type": "string", "enum": ["circle", "box"]},
            },
            "required": ["x", "y", "label"],
        },
    },
    {
        "name": "run_shell",
        "description": "Execute a PowerShell or CMD command respecting Freefall safety gates.",
        "inputSchema": {
            "type": "object",
            "properties": {"command": {"type": "string"}, "shell": {"type": "string"}},
            "required": ["command"],
        },
    },
    {
        "name": "run_workflow",
        "description": "Execute a saved multi-step workflow macro by name.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    },
    {
        "name": "session_status",
        "description": "Read stop state and live Windows CPU/RAM/battery telemetry.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "session_stop",
        "description": "Trigger immediate emergency stop.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def handle_mcp_request(req: dict[str, Any], executor: WindowsExecutor) -> dict[str, Any] | None:
    """Pure JSON-RPC 2.0 request handler (unit-testable)."""
    req_id = req.get("id")
    method = str(req.get("method") or "")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "freefall-ultron", "version": "2.0.0"},
        }
    elif method == "tools/list":
        result = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        name = str(params.get("name") or "")
        args = dict(params.get("arguments") or {})
        result = asyncio.run(_call_tool(name, args, executor))
    else:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown method: {method}"}}

    if req_id is None:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


async def _call_tool(name: str, args: dict[str, Any], executor: WindowsExecutor) -> dict[str, Any]:
    if name == "desktop_observe":
        try:
            frame, _geom, elements, _title = executor.capture_annotated_frame(1280, 75)
            return {
                "content": [
                    {"type": "image", "mimeType": "image/jpeg", "data": base64.b64encode(frame.jpeg).decode("ascii")},
                    {"type": "text", "text": format_element_manifest(elements) or f"{frame.width}x{frame.height}"},
                ]
            }
        except Exception as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    if name == "desktop_act":
        res = await executor.dispatch_tool(str(args.get("action") or ""), dict(args.get("args") or {}))
        return {"content": [{"type": "text", "text": json.dumps(res)}]}
    if name in {"click_element", "guide_highlight", "run_shell", "run_workflow"}:
        res = await executor.dispatch_tool(name, args)
        return {"content": [{"type": "text", "text": json.dumps(res)}]}
    if name == "session_status":
        st = get_system_status()
        return {"content": [{"type": "text", "text": json.dumps({"stopped": executor.stopped, "system": st})}]}
    if name == "session_stop":
        await executor.kill_active_processes()
        return {"content": [{"type": "text", "text": "Emergency stop triggered."}]}
    return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {name}"}]}


def print_mcp_config() -> None:
    print(
        json.dumps(
            {
                "mcpServers": {
                    "freefall-ultron": {
                        "command": sys.executable,
                        "args": ["-m", "freefall.windows_app", "--mcp"],
                    }
                }
            },
            indent=2,
        )
    )


def serve_stdio(settings: AppSettings) -> int:
    executor = WindowsExecutor(PermissionManager(settings))
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except ValueError:
            continue
        resp = handle_mcp_request(req, executor)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0
