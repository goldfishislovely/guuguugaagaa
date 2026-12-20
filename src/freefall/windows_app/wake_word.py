"""Offline Windows SAPI wake-word listener for 'Ultron' and 'Ultron stop'."""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable
from typing import Literal

WakeAction = Literal["wake", "stop", "ignore"]

WAKE_PHRASES = (
    "ultron",
    "hey ultron",
    "wake up ultron",
    "jarvis",
    "hey jarvis",
)
STOP_PHRASES = (
    "ultron stop",
    "stop ultron",
    "abort ultron",
    "jarvis stop",
    "emergency stop",
)


def classify_wake_phrase(phrase: str) -> WakeAction:
    norm = " ".join((phrase or "").strip().lower().split())
    if not norm:
        return "ignore"
    if norm in STOP_PHRASES:
        return "stop"
    if norm in WAKE_PHRASES:
        return "wake"
    return "ignore"


_SAPI_WAKE_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine([System.Globalization.CultureInfo]::new('en-US'))
$choices = New-Object System.Speech.Recognition.Choices
$choices.Add([string[]]@('ultron','hey ultron','wake up ultron','jarvis','hey jarvis','ultron stop','stop ultron','abort ultron','jarvis stop','emergency stop'))
$gb = New-Object System.Speech.Recognition.GrammarBuilder
$gb.Culture = [System.Globalization.CultureInfo]::new('en-US')
$gb.Append($choices)
$grammar = New-Object System.Speech.Recognition.Grammar($gb)
$rec.LoadGrammar($grammar)
$rec.SetInputToDefaultAudioDevice()
$rec.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
[Console]::Out.WriteLine('WAKE_READY')
[Console]::Out.Flush()
Register-ObjectEvent -InputObject $rec -EventName SpeechRecognized -Action {
    $res = $Event.SourceEventArgs.Result
    if ($res -and $res.Confidence -ge 0.72) {
        [Console]::Out.WriteLine('WAKE:' + $res.Text)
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


class WakeWordListener:
    """Runs a low-CPU Windows SAPI wake-word process in the background."""

    def __init__(
        self,
        *,
        on_wake: Callable[[str], None],
        on_stop: Callable[[str], None],
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.on_wake = on_wake
        self.on_stop = on_stop
        self.on_status = on_status or (lambda _s: None)
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._paused = False
        self._running = False
        self._lock = threading.Lock()

    @property
    def is_running(self) -> bool:
        return self._running and not self._paused

    def start(self) -> None:
        with self._lock:
            self._paused = False
            if self._proc is not None and self._proc.poll() is None:
                return
            self._running = True
            self._spawn_locked()

    def pause(self) -> None:
        """Stop the wake mic briefly while Live Voice owns the microphone."""
        with self._lock:
            self._paused = True
            self._terminate_locked()

    def resume(self) -> None:
        with self._lock:
            self._paused = False
            if self._running and (self._proc is None or self._proc.poll() is not None):
                self._spawn_locked()

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._paused = False
            self._terminate_locked()

    def _spawn_locked(self) -> None:
        try:
            self._proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _SAPI_WAKE_SCRIPT],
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
            self.on_status(f"Wake word unavailable: {exc}")
            return

        proc = self._proc
        self._thread = threading.Thread(target=self._read_loop, args=(proc,), name="freefall-wake", daemon=True)
        self._thread.start()

    def _terminate_locked(self) -> None:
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
            for line in proc.stdout:
                text = line.strip()
                if not text:
                    continue
                if text == "WAKE_READY":
                    self.on_status("Wake listener armed ('Ultron' / 'Ultron stop').")
                    continue
                if text.startswith("WAKE:"):
                    phrase = text[5:].strip()
                    action = classify_wake_phrase(phrase)
                    if action == "stop":
                        self.on_stop(phrase)
                    elif action == "wake" and not self._paused:
                        self.on_wake(phrase)
        except Exception:
            pass
