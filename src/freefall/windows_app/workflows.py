"""Persistent reusable desktop workflows and append-only JSONL action audit log."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .settings import data_dir


class WorkflowStore:
    """Named multi-step voice/desktop automation macros stored locally."""

    def __init__(self, root: Path | None = None) -> None:
        self.path = (root or data_dir()) / "workflows.json"
        self._lock = threading.Lock()

    def _load(self) -> dict[str, list[dict[str, Any]]]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {}
            out: dict[str, list[dict[str, Any]]] = {}
            for k, v in raw.items():
                if isinstance(v, list):
                    out[str(k)] = [s for s in v if isinstance(s, dict) and "tool" in s]
            return out
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def save_workflow(self, name: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        clean_name = (name or "").strip().lower()
        if not clean_name:
            return {"ok": False, "status": "workflow name cannot be empty"}
        clean_steps = [
            {"tool": str(s["tool"]), "args": dict(s.get("args") or {})}
            for s in steps
            if isinstance(s, dict) and s.get("tool")
        ]
        if not clean_steps:
            return {"ok": False, "status": "workflow must include at least one step"}
        with self._lock:
            data = self._load()
            data[clean_name] = clean_steps
            self._save(data)
        return {"ok": True, "name": clean_name, "steps": len(clean_steps)}

    def get_workflow(self, name: str) -> list[dict[str, Any]] | None:
        clean_name = (name or "").strip().lower()
        with self._lock:
            return self._load().get(clean_name)

    def list_workflows(self) -> dict[str, Any]:
        with self._lock:
            data = self._load()
        return {
            "ok": True,
            "workflows": {k: len(v) for k, v in data.items()},
            "count": len(data),
        }

    def delete_workflow(self, name: str) -> dict[str, Any]:
        clean_name = (name or "").strip().lower()
        with self._lock:
            data = self._load()
            removed = data.pop(clean_name, None) is not None
            self._save(data)
        return {"ok": True, "removed": removed}


class AuditLog:
    """Append-only local JSONL execution log for action transparency & replay."""

    def __init__(self, root: Path | None = None) -> None:
        self.path = (root or data_dir()) / "audit.jsonl"
        self._lock = threading.Lock()

    def record(
        self,
        tool: str,
        args: dict[str, Any],
        mode: str,
        ok: bool,
        elapsed_ms: float,
        detail: str = "",
    ) -> None:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "tool": tool,
            "args": args,
            "mode": mode,
            "ok": bool(ok),
            "elapsed_ms": round(float(elapsed_ms), 1),
            "detail": detail[:240],
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    def recent(self, limit: int = 30) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()[-max(1, limit) :]
            out: list[dict[str, Any]] = []
            for ln in lines:
                try:
                    item = json.loads(ln)
                    if isinstance(item, dict):
                        out.append(item)
                except ValueError:
                    continue
            return out
        except OSError:
            return []
