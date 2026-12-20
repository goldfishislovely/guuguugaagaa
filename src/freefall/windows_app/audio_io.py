"""Low-latency bidirectional Windows audio engine (16 kHz mic in, 24 kHz Ultron FX out)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np
import sounddevice as sd

from .voice_fx import VoiceFXProcessor

IN_RATE = 16_000
OUT_RATE = 24_000
IN_BLOCK = 480   # 30 ms frames for immediate streaming
OUT_BLOCK = 480  # 20 ms playback frames


def list_audio_devices() -> tuple[list[str], list[str]]:
    """Return deduplicated (input_devices, output_devices) names for the default host API."""
    try:
        devices = sd.query_devices()
        default_api = sd.default.hostapi
    except Exception:
        return [], []

    inputs: list[str] = []
    outputs: list[str] = []
    for pass_default in (True, False):
        for dev in devices:
            if pass_default and dev.get("hostapi") != default_api:
                continue
            name = str(dev.get("name") or "").strip()
            if not name:
                continue
            if int(dev.get("max_input_channels") or 0) > 0 and name not in inputs:
                inputs.append(name)
            if int(dev.get("max_output_channels") or 0) > 0 and name not in outputs:
                outputs.append(name)
        if inputs or outputs:
            break
    return inputs, outputs


def _resolve_device(name: str | None, kind: str) -> int | None:
    if not name:
        return None
    try:
        devices = sd.query_devices()
        default_api = sd.default.hostapi
    except Exception:
        return None
    cap_key = "max_input_channels" if kind == "input" else "max_output_channels"
    for idx, dev in enumerate(devices):
        if dev.get("hostapi") == default_api and int(dev.get(cap_key) or 0) > 0 and dev.get("name") == name:
            return idx
    for idx, dev in enumerate(devices):
        if int(dev.get(cap_key) or 0) > 0 and dev.get("name") == name:
            return idx
    return None


def _rms_norm(samples_i16: np.ndarray) -> float:
    if samples_i16.size == 0:
        return 0.0
    f = samples_i16.astype(np.float32) / 32768.0
    return min(1.0, float(np.sqrt(np.mean(f * f))) * 4.5)


class AudioEngine:
    """Thread-safe mic capture and speaker playback with live Ultron DSP."""

    def __init__(
        self,
        *,
        on_mic_chunk: Callable[[bytes], None] | None = None,
        fx_profile: str = "natural",
        fx_intensity: float = 0.0,
        input_device: str | None = None,
        output_device: str | None = None,
    ) -> None:
        self.on_mic_chunk = on_mic_chunk
        self.fx = VoiceFXProcessor(
            sample_rate=OUT_RATE,
            profile=fx_profile,
            intensity=fx_intensity,
        )
        self.input_device = input_device
        self.output_device = output_device

        self.mic_active = False
        self.input_rms = 0.0
        self.output_rms = 0.0
        self.last_output_at = 0.0

        self._out_lock = threading.Lock()
        self._out_buf = bytearray()
        self._in_stream: sd.RawInputStream | None = None
        self._out_stream: sd.RawOutputStream | None = None

    def set_devices(self, input_device: str | None, output_device: str | None) -> None:
        changed = (input_device != self.input_device) or (output_device != self.output_device)
        self.input_device = input_device
        self.output_device = output_device
        if changed and (self._in_stream is not None or self._out_stream is not None):
            was_mic = self.mic_active
            self.stop()
            self.start(mic_active=was_mic)

    def start(self, *, mic_active: bool = False) -> str | None:
        """Start audio streams. Returns error message if audio hardware fails, else None."""
        self.mic_active = mic_active
        errors: list[str] = []

        if self._out_stream is None:
            try:
                out_idx = _resolve_device(self.output_device, "output")
                self._out_stream = sd.RawOutputStream(
                    samplerate=OUT_RATE,
                    blocksize=OUT_BLOCK,
                    device=out_idx,
                    channels=1,
                    dtype="int16",
                    latency="low",
                    callback=self._out_callback,
                )
                self._out_stream.start()
            except Exception as exc:
                self._out_stream = None
                errors.append(f"Speaker unavailable: {exc}")

        if self._in_stream is None:
            try:
                in_idx = _resolve_device(self.input_device, "input")
                self._in_stream = sd.RawInputStream(
                    samplerate=IN_RATE,
                    blocksize=IN_BLOCK,
                    device=in_idx,
                    channels=1,
                    dtype="int16",
                    latency="low",
                    callback=self._in_callback,
                )
                self._in_stream.start()
            except Exception as exc:
                self._in_stream = None
                errors.append(f"Microphone unavailable: {exc}")

        return "; ".join(errors) if errors else None

    def ensure_output_only(self) -> str | None:
        if self._out_stream is not None:
            return None
        try:
            out_idx = _resolve_device(self.output_device, "output")
            self._out_stream = sd.RawOutputStream(
                samplerate=OUT_RATE,
                blocksize=OUT_BLOCK,
                device=out_idx,
                channels=1,
                dtype="int16",
                latency="low",
                callback=self._out_callback,
            )
            self._out_stream.start()
            return None
        except Exception as exc:
            self._out_stream = None
            return f"Speaker unavailable: {exc}"

    def stop(self) -> None:
        self.mic_active = False
        self.flush_output()
        for attr in ("_in_stream", "_out_stream"):
            stream = getattr(self, attr)
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
                setattr(self, attr, None)
        self.input_rms = 0.0
        self.output_rms = 0.0

    def enqueue_audio(self, pcm_24k: bytes) -> None:
        if not pcm_24k:
            return
        processed = self.fx.process(pcm_24k)
        if not processed:
            return
        with self._out_lock:
            self._out_buf.extend(processed)
            self.last_output_at = time.monotonic()

    def flush_output(self) -> None:
        with self._out_lock:
            self._out_buf.clear()
        self.fx.reset()
        self.output_rms = 0.0

    def is_playing(self) -> bool:
        with self._out_lock:
            return len(self._out_buf) > 0

    def in_playback_window(self, tail_s: float = 0.30) -> bool:
        return self.is_playing() or (time.monotonic() - self.last_output_at) < float(tail_s)

    def _in_callback(self, indata, frames, time_info, status) -> None:
        raw = bytes(indata)
        if not self.mic_active:
            self.input_rms *= 0.65
            return
        arr = np.frombuffer(raw, dtype=np.int16)
        self.input_rms = self.input_rms * 0.45 + _rms_norm(arr) * 0.55
        cb = self.on_mic_chunk
        if cb is not None:
            try:
                cb(raw)
            except Exception:
                pass

    def _out_callback(self, outdata, frames, time_info, status) -> None:
        need = frames * 2
        with self._out_lock:
            avail = len(self._out_buf)
            if avail >= need:
                chunk = bytes(self._out_buf[:need])
                del self._out_buf[:need]
            elif avail > 0:
                chunk = bytes(self._out_buf) + b"\x00" * (need - avail)
                self._out_buf.clear()
            else:
                chunk = b""

        if not chunk:
            outdata[:] = b"\x00" * need
            self.output_rms *= 0.6
            return

        outdata[:] = chunk
        self.last_output_at = time.monotonic()
        arr = np.frombuffer(chunk, dtype=np.int16)
        self.output_rms = self.output_rms * 0.35 + _rms_norm(arr) * 0.65
