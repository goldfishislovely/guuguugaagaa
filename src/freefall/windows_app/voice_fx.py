"""Optional low-latency streaming PCM16 audio FX processor (pass-through by default)."""

from __future__ import annotations

import math
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

VALID_PROFILES = {"natural", "ultron", "jarvis"}


class VoiceFXProcessor:
    """Low-latency stateful int16 PCM processor (pass-through when profile='natural')."""

    def __init__(
        self,
        sample_rate: int = 24_000,
        profile: str = "natural",
        intensity: float = 0.0,
    ) -> None:
        self.sample_rate = max(8_000, int(sample_rate))
        self.profile = profile if profile in VALID_PROFILES else "natural"
        self.intensity = max(0.0, min(1.0, float(intensity)))

        self._buf_len = max(128, int(self.sample_rate * 0.016))
        self._delay_rings = [np.zeros(self._buf_len, dtype=np.float32) for _ in range(4)]
        self._write_ptrs = [0, 0, 0, 0]
        self._lp_tail = np.zeros(63, dtype=np.float32)
        self._phase = 0.0

    def configure(
        self,
        profile: str | None = None,
        intensity: float | None = None,
    ) -> None:
        if profile is not None and profile in VALID_PROFILES:
            self.profile = profile
        if intensity is not None:
            self.intensity = max(0.0, min(1.0, float(intensity)))

    def reset(self) -> None:
        for ring in self._delay_rings:
            ring.fill(0.0)
        self._write_ptrs = [0, 0, 0, 0]
        self._lp_tail.fill(0.0)
        self._phase = 0.0

    def process(self, pcm: bytes) -> bytes:
        if not pcm or self.profile == "natural" or self.intensity <= 0.01:
            return pcm
        usable = len(pcm) - (len(pcm) % 2)
        if usable <= 0:
            return b""
        samples = np.frombuffer(pcm[:usable], dtype=np.int16).astype(np.float32) / 32768.0
        n = len(samples)
        if n == 0:
            return b""

        if self.profile == "jarvis":
            out = self._process_jarvis(samples)
        else:
            out = self._process_ultron_classic(samples)

        out = np.tanh(out * 1.10) * 0.96
        pcm_out = np.clip(out * 32767.0, -32768.0, 32767.0).astype(np.int16)
        return pcm_out.tobytes()

    def _comb_tap(self, samples: np.ndarray, slot: int, delay_samples: int, gain: float) -> np.ndarray:
        """Vectorized circular delay lookup across chunks (handles any chunk length)."""
        n = len(samples)
        buf = self._delay_rings[slot]
        cap = self._buf_len
        d = max(4, min(delay_samples, cap - 1))
        out = np.empty(n, dtype=np.float32)
        write_ptr = self._write_ptrs[slot]
        pos = 0
        while pos < n:
            step = min(n - pos, d)
            read_idx = (write_ptr - d + np.arange(step)) % cap
            delayed = buf[read_idx]
            out[pos : pos + step] = delayed * gain
            write_idx = (write_ptr + np.arange(step)) % cap
            buf[write_idx] = samples[pos : pos + step]
            write_ptr = (write_ptr + step) % cap
            pos += step
        self._write_ptrs[slot] = write_ptr
        return out

    def _lowpass_190(self, samples: np.ndarray) -> np.ndarray:
        n = len(samples)
        alpha = math.exp(-2.0 * math.pi * 190.0 / self.sample_rate)
        kernel = (1.0 - alpha) * (alpha ** np.arange(64, dtype=np.float32))
        conv = np.convolve(samples, kernel)
        lp = conv[:n].copy()
        overlap = min(n, 63)
        lp[:overlap] += self._lp_tail[:overlap]
        new_tail = conv[n : n + 63].astype(np.float32)
        if len(new_tail) < 63:
            padded = np.zeros(63, dtype=np.float32)
            padded[: len(new_tail)] = new_tail
            new_tail = padded
        if n < 63:
            new_tail[: 63 - n] += self._lp_tail[n:]
        self._lp_tail = new_tail
        return lp

    def _process_ultron_classic(self, samples: np.ndarray) -> np.ndarray:
        k = self.intensity
        n = len(samples)
        lp = self._lowpass_190(samples)
        d1 = max(8, int(self.sample_rate * 0.0042))
        d2 = max(12, int(self.sample_rate * 0.0068))
        comb = self._comb_tap(samples, 0, d1, 0.20 * k) + self._comb_tap(samples, 1, d2, 0.11 * k)
        phase_inc = 2.0 * math.pi * 52.0 / self.sample_rate
        phases = self._phase + phase_inc * np.arange(n, dtype=np.float32)
        self._phase = float((self._phase + phase_inc * n) % (2.0 * math.pi))
        ring = samples * np.sin(phases) * (0.11 * k)
        return samples * (1.0 - 0.08 * k) + lp * (0.34 * k) + comb + ring

    def _process_jarvis(self, samples: np.ndarray) -> np.ndarray:
        k = self.intensity
        d1 = max(8, int(self.sample_rate * 0.0024))
        comb = self._comb_tap(samples, 0, d1, 0.09 * k)
        return samples + comb


def _synth_fallback_clip(sample_rate: int = 24_000) -> bytes:
    """Synthesize a crisp dual-tone startup chime clip."""
    dur = 1.15
    t = np.linspace(0.0, dur, int(sample_rate * dur), endpoint=False, dtype=np.float32)
    env = np.minimum(1.0, t / 0.04) * np.exp(-2.2 * np.maximum(0.0, t - 0.12))
    sig = (
        0.45 * np.sin(2.0 * math.pi * 110.0 * t)
        + 0.30 * np.sin(2.0 * math.pi * 220.0 * t)
        + 0.20 * np.sin(2.0 * math.pi * 330.0 * t)
        + 0.12 * np.sin(2.0 * math.pi * (440.0 + 90.0 * np.sin(2.0 * math.pi * 3.0 * t)) * t)
    ) * env
    pcm = np.clip(sig * 0.65 * 32767.0, -32768.0, 32767.0).astype(np.int16)
    return pcm.tobytes()


def generate_test_voice_clip(
    profile: str = "natural",
    intensity: float = 0.0,
    sample_rate: int = 24_000,
    phrase: str = "All systems online, awaiting your command.",
) -> bytes:
    """Generate a test clip (Windows SAPI speech if available, else synth) processed through VoiceFXProcessor."""
    raw_pcm: bytes | None = None
    tmp_wav: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp_wav = Path(tf.name)
        safe_phrase = phrase.replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = -1; "
            "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(24000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
            f"$s.SetOutputToWaveFile('{str(tmp_wav)}', $fmt); "
            f"$s.Speak('{safe_phrase}'); "
            "$s.Dispose()"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and tmp_wav.exists() and tmp_wav.stat().st_size > 44:
            with wave.open(str(tmp_wav), "rb") as wf:
                if wf.getframerate() == sample_rate and wf.getnchannels() == 1 and wf.getsampwidth() == 2:
                    raw_pcm = wf.readframes(wf.getnframes())
    except Exception:
        raw_pcm = None
    finally:
        if tmp_wav is not None:
            try:
                tmp_wav.unlink(missing_ok=True)
            except OSError:
                pass

    if not raw_pcm:
        raw_pcm = _synth_fallback_clip(sample_rate=sample_rate)

    fx = VoiceFXProcessor(
        sample_rate=sample_rate,
        profile=profile,
        intensity=intensity,
    )
    return fx.process(raw_pcm)
