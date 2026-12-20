"""Hybrid mode: continuous offline Windows voice input + Gemini Text+Vision tool agent."""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from .executor import WindowsExecutor
from .perception import format_element_manifest
from .settings import AppSettings, SecretsStore, build_system_prompt
from .wake_word import classify_wake_phrase

_DICTATION_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine([System.Globalization.CultureInfo]::new('en-US'))
$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$rec.SetInputToDefaultAudioDevice()
$rec.BabbleTimeout = [TimeSpan]::FromSeconds(0)
$rec.InitialSilenceTimeout = [TimeSpan]::FromSeconds(0)
$rec.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(450)
$rec.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
[Console]::Out.WriteLine('DICT_READY')
[Console]::Out.Flush()
Register-ObjectEvent -InputObject $rec -EventName SpeechRecognized -Action {
    $res = $Event.SourceEventArgs.Result
    if ($res -and $res.Text) {
        [Console]::Out.WriteLine('HEARD:' + $res.Text)
        [Console]::Out.Flush()
    }
} | Out-Null
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line -or $line -eq 'QUIT') { break }
}
$rec.RecognizeAsyncCancel()
$rec.Dispose()
"""


class ContinuousLocalDictation:
    """Persistent low-CPU Windows SAPI dictation loop for continuous voice input."""

    def __init__(
        self,
        *,
        on_utterance: Callable[[str], None],
        on_stop: Callable[[str], None],
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.on_utterance = on_utterance
        self.on_stop = on_stop
        self.on_status = on_status or (lambda _s: None)
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._running = False
        self._muted = False
        self._mute_until = 0.0
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._running

    def set_muted(self, muted: bool, *, cooldown_s: float = 0.35) -> None:
        self._muted = muted
        if not muted and cooldown_s > 0:
            self._mute_until = time.monotonic() + cooldown_s

    def start(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._running = True
                return
            self._running = True
            self._muted = False
            try:
                self._proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _DICTATION_SCRIPT],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception as exc:
                self._proc = None
                self._running = False
                self.on_status(f"Local dictation unavailable: {exc}")
                return
            proc = self._proc
            self._thread = threading.Thread(target=self._read_loop, args=(proc,), name="freefall-dictation", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.write("QUIT\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _read_loop(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                if line == "DICT_READY":
                    self.on_status("Hybrid local voice input active (speak naturally).")
                    continue
                if line.startswith("HEARD:"):
                    text = line[6:].strip()
                    if not text:
                        continue
                    if classify_wake_phrase(text) == "stop":
                        self.on_stop(text)
                        continue
                    if self._muted or time.monotonic() < self._mute_until:
                        continue
                    self.on_utterance(text)
        except Exception:
            pass


_VISUAL_TOOLS = {
    "click",
    "click_element",
    "type_into",
    "move_mouse",
    "drag",
    "scroll",
    "type_text",
    "press_keys",
    "open_app",
    "focus_window",
    "action_block",
}


def build_gemini_declarations(tools: list[Any]) -> list[dict[str, Any]]:
    decls: list[dict[str, Any]] = []
    for t in tools:
        if t.name == "take_screenshot":
            continue
        item: dict[str, Any] = {
            "name": t.name,
            "description": t.description,
        }
        if t.parameters and t.parameters.get("properties"):
            item["parameters"] = t.parameters
        decls.append(item)
    return [{"functionDeclarations": decls}]


class GeminiHybridAgent:
    """Uses Gemini Text+Vision REST `generateContent` for reasoning/tools and local TTS for voice."""

    def __init__(
        self,
        settings: AppSettings,
        secrets: SecretsStore,
        executor: WindowsExecutor,
        tool_specs: list[Any],
    ) -> None:
        self.settings = settings
        self.secrets = secrets
        self.executor = executor
        self.tool_specs = tool_specs
        self._history: list[dict[str, Any]] = []
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or getattr(self._client, "is_closed", False):
            self._client = httpx.AsyncClient(
                timeout=45.0,
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None

    def reset(self) -> None:
        self._history.clear()

    def _candidate_models(self) -> list[str]:
        primary = (self.settings.gemini_text_model or "gemini-3.5-flash-lite").removeprefix("models/")
        out = [primary]
        for fb in ("gemini-3.5-flash-lite", "gemini-4-helium", "gemini-flash-lite-latest"):
            if fb not in out:
                out.append(fb)
        return out

    async def run_turn(
        self,
        user_text: str,
        *,
        on_log: Callable[[str, str], None] | None = None,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    ) -> str:
        key = self.secrets.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("Missing GEMINI_API_KEY.")

        frame, geom, elements, active_title = await asyncio.to_thread(
            self.executor.capture_annotated_frame, 1280, 75
        )
        self.executor.set_geometry(geom)
        manifest = format_element_manifest(elements)
        user_prompt = user_text
        if active_title:
            user_prompt += f"\n\n[Active window: {active_title}]"
        if manifest:
            user_prompt += f"\n\n{manifest}"

        sys_prompt = build_system_prompt(
            self.settings.persona,
            self.settings.custom_prompt,
            self.settings.permission_mode,
            self.settings.dry_run,
        )
        declarations = build_gemini_declarations(self.tool_specs)

        contents: list[dict[str, Any]] = list(self._history[-8:])
        contents.append(
            {
                "role": "user",
                "parts": [
                    {"inlineData": {"mimeType": frame.mime, "data": frame.b64()}},
                    {"text": user_prompt},
                ],
            }
        )

        final_reply = ""
        client = self._get_client()
        models = self._candidate_models()
        model_idx = 0

        for _step in range(6):
            resp = None
            while model_idx < len(models):
                cur_model = models[model_idx]
                gen_cfg: dict[str, Any] = {"temperature": 0.35, "maxOutputTokens": 600}
                if cur_model.startswith("gemini-4-"):
                    gen_cfg["maxOutputTokens"] = 800
                    gen_cfg["thinkingConfig"] = {"thinkingBudget": 256}
                payload = {
                    "systemInstruction": {"parts": [{"text": sys_prompt}]},
                    "contents": contents,
                    "tools": declarations,
                    "generationConfig": gen_cfg,
                }
                url = f"{base_url.rstrip('/')}/models/{cur_model}:generateContent"
                resp = await client.post(url, headers={"x-goog-api-key": key}, json=payload)
                if resp.status_code in {429, 503} and model_idx + 1 < len(models):
                    nxt = models[model_idx + 1]
                    if on_log:
                        on_log("system", f"Gemini {cur_model} returned HTTP {resp.status_code}; switching to {nxt}.")
                    model_idx += 1
                    continue
                break

            assert resp is not None
            if resp.status_code >= 400:
                err_txt = resp.text[:350]
                if key in err_txt:
                    err_txt = err_txt.replace(key, "[REDACTED]")
                raise RuntimeError(f"Gemini API HTTP {resp.status_code}: {err_txt}")

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                break
            content = candidates[0].get("content") or {}
            parts = content.get("parts") or []
            contents.append({"role": "model", "parts": parts})

            fn_calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]
            if not fn_calls:
                texts = [str(p.get("text") or "") for p in parts if isinstance(p, dict) and "text" in p]
                final_reply = " ".join(t.strip() for t in texts if t.strip()).strip()
                break

            response_parts: list[dict[str, Any]] = []
            saw_visual = False
            for fc in fn_calls:
                tname = str(fc.get("name") or "")
                targs = fc.get("args") or {}
                if not isinstance(targs, dict):
                    targs = {}
                if tname in _VISUAL_TOOLS:
                    saw_visual = True
                if on_log:
                    on_log("tool", f"[hybrid] {tname}({targs})")
                res = await self.executor.dispatch_tool(tname, targs)
                if on_log:
                    on_log("tool_result", f"{tname} -> {res.get('status') or ('ok' if res.get('ok') else 'failed')}")
                response_parts.append({"functionResponse": {"name": tname, "response": res}})

            if saw_visual:
                await asyncio.sleep(0.18)
                try:
                    fresh, geom2, fresh_els, _ = await asyncio.to_thread(
                        self.executor.capture_annotated_frame, 1280, 75
                    )
                    self.executor.set_geometry(geom2)
                    response_parts.append({"inlineData": {"mimeType": fresh.mime, "data": fresh.b64()}})
                    fresh_manifest = format_element_manifest(fresh_els)
                    if fresh_manifest:
                        response_parts.append({"text": fresh_manifest})
                except Exception:
                    pass

            contents.append({"role": "user", "parts": response_parts})

        if not final_reply:
            final_reply = "Done."

        self._history.append({"role": "user", "parts": [{"text": user_text}]})
        self._history.append({"role": "model", "parts": [{"text": final_reply}]})
        return final_reply
