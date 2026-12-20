"""Local quantized Gradium Phonon (`ptts`) and Windows SAPI TTS engine."""

from __future__ import annotations

import math
import os
import re
import subprocess
import tempfile
import threading
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..live.base import resample_pcm16
from .settings import AppSettings, SecretsStore, repo_root

OUT_RATE = 24_000
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def _split_sentences(text: str) -> list[str]:
    """Split reply into clean speakable sentences while merging short fragments (<20 chars)."""
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split((text or "").strip()) if p.strip()]
    if len(parts) <= 1:
        return parts
    merged: list[str] = []
    for p in parts:
        if merged and (len(merged[-1]) < 20 or len(p) < 20):
            merged[-1] = f"{merged[-1]} {p}"
        else:
            merged.append(p)
    return merged


def generate_wake_chime(theme: str = "ultron", sample_rate: int = OUT_RATE) -> bytes:
    """Short 180 ms futuristic harmonic wake chime (24 kHz PCM16)."""
    dur = 0.18
    t = np.linspace(0.0, dur, int(sample_rate * dur), endpoint=False, dtype=np.float32)
    env = np.minimum(1.0, t / 0.015) * np.exp(-14.0 * t)
    f1, f2 = (392.0, 587.33) if theme == "jarvis" else (220.0, 329.63)
    sig = (0.55 * np.sin(2.0 * math.pi * f1 * t) + 0.45 * np.sin(2.0 * math.pi * f2 * t)) * env
    pcm = np.clip(sig * 0.45 * 32767.0, -32768.0, 32767.0).astype(np.int16)
    return pcm.tobytes()


def _sapi_synthesize_pcm24k(text: str) -> bytes | None:
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    tmp_wav: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp_wav = Path(tf.name)
        safe_text = cleaned.replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = -1; "
            "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
            f"$s.SetOutputToWaveFile('{str(tmp_wav)}', $fmt); "
            f"$s.Speak('{safe_text}'); "
            "$s.Dispose()"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            timeout=12,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and tmp_wav.exists() and tmp_wav.stat().st_size > 44:
            with wave.open(str(tmp_wav), "rb") as wf:
                if wf.getframerate() == OUT_RATE and wf.getnchannels() == 1 and wf.getsampwidth() == 2:
                    return wf.readframes(wf.getnframes())
    except Exception:
        return None
    finally:
        if tmp_wav is not None:
            try:
                tmp_wav.unlink(missing_ok=True)
            except OSError:
                pass
    return None


class LocalTTSEngine:
    """Streams quantized Gradium Phonon or Windows SAPI as 24 kHz PCM16 chunks."""

    def __init__(self, settings: AppSettings, secrets: SecretsStore) -> None:
        self.settings = settings
        self.secrets = secrets
        self._lock = threading.Lock()
        self._phonon_key: tuple[str, str] | None = None
        self._phonon_tts = None
        self._custom_voice_loaded: str = ""

    def update_settings(self, settings: AppSettings) -> None:
        self.settings = settings

    def _ensure_hf_env(self) -> None:
        hf_dir = repo_root() / ".cache" / "huggingface"
        hf_dir.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_HOME", str(hf_dir))
        token = self.secrets.get("HF_TOKEN")
        if token:
            os.environ["HF_TOKEN"] = token

    def _get_phonon(self):
        import ptts

        self._ensure_hf_env()
        model_id = (self.settings.phonon_model or "hf://gradium/phonon-31m-en").strip()
        if model_id == "hf://gradium/phonon-31m-en":
            model_id = ptts.DEFAULT_MODEL
        quant = (self.settings.phonon_quant or "q4_0").strip()
        if quant not in ptts.available_quants():
            quant = "q4_0"

        with self._lock:
            if self._phonon_tts is None or self._phonon_key != (model_id, quant):
                self._phonon_tts = ptts.TTS(model_id, lang="en", quant=quant)
                self._phonon_key = (model_id, quant)
                self._custom_voice_loaded = ""
            vpath = (self.settings.phonon_voice_path or "").strip()
            if vpath and Path(vpath).exists() and vpath != self._custom_voice_loaded:
                try:
                    self._phonon_tts.add_voice("ultron_custom", vpath)
                    self._custom_voice_loaded = vpath
                except Exception:
                    pass
            return self._phonon_tts

    def preload(self, on_note: Callable[[str], None] | None = None) -> bool:
        if self.settings.local_tts_engine != "phonon":
            return False
        try:
            self._get_phonon()
            if on_note is not None:
                on_note(f"Phonon local voice model ready ({self.settings.phonon_quant}).")
            return True
        except Exception as exc:
            if on_note is not None:
                on_note(f"Phonon preload note ({exc}); SAPI fallback active.")
            return False

    def speak_stream(
        self,
        text: str,
        *,
        on_chunk: Callable[[bytes], None],
        on_note: Callable[[str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> str:
        """Synthesize `text` and emit 24 kHz PCM16 chunks. Returns engine actually used."""
        cleaned = (text or "").strip()
        if not cleaned:
            return "none"

        if self.settings.local_tts_engine == "phonon":
            try:
                tts = self._get_phonon()
                voice_arg = None
                if self._custom_voice_loaded:
                    voice_arg = "ultron_custom"
                elif (self.settings.phonon_voice or "").strip():
                    voice_arg = self.settings.phonon_voice.strip()
                else:
                    voices = list(getattr(tts, "voices", []) or [])
                    if voices:
                        voice_arg = voices[0]
                sr = int(getattr(tts, "sample_rate", OUT_RATE) or OUT_RATE)
                kwargs = {"voice": voice_arg} if voice_arg else {}
                for sentence in _split_sentences(cleaned):
                    if cancel_check is not None and cancel_check():
                        break
                    for fchunk in tts.stream(sentence, **kwargs):
                        if cancel_check is not None and cancel_check():
                            break
                        arr = np.asarray(fchunk, dtype=np.float32)
                        if arr.size == 0:
                            continue
                        pcm = np.clip(arr * 32767.0, -32768.0, 32767.0).astype(np.int16).tobytes()
                        if sr != OUT_RATE:
                            pcm = resample_pcm16(pcm, sr, OUT_RATE)
                        on_chunk(pcm)
                return "phonon"
            except Exception as exc:
                if on_note is not None:
                    on_note(f"Phonon unavailable ({exc}); falling back to Windows SAPI.")

        for sentence in _split_sentences(cleaned):
            if cancel_check is not None and cancel_check():
                break
            pcm = _sapi_synthesize_pcm24k(sentence)
            if pcm:
                on_chunk(pcm)
        return "sapi"
