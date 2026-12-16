"""Low-latency 16kHz mono audio capture, unified AudioHub fan-out, live RMS, and energy VAD trimming."""

from __future__ import annotations

import logging
import threading
from typing import Callable

import numpy as np
import sounddevice as sd

logger = logging.getLogger("vibes.recorder")

SAMPLE_RATE = 16000
CHANNELS = 1


class AudioDeviceError(RuntimeError):
    """Structured error raised when microphone capture cannot be opened or permitted."""


def trim_silence(
    audio: np.ndarray,
    sample_rate: int = SAMPLE_RATE,
    threshold: float = 0.012,
    frame_ms: int = 20,
    pad_ms: int = 120,
) -> np.ndarray:
    """Trim leading and trailing silence using lightweight frame RMS energy VAD."""
    if audio.size == 0:
        return audio
    frame_len = max(1, int(sample_rate * frame_ms / 1000))
    n_frames = len(audio) // frame_len
    if n_frames == 0:
        return audio

    trimmed = audio[: n_frames * frame_len].reshape(n_frames, frame_len)
    rms = np.sqrt(np.mean(trimmed ** 2, axis=1))
    peak = float(np.max(rms)) if rms.size else 0.0
    if peak < threshold * 0.5:
        return np.zeros(0, dtype=np.float32)

    active = np.where(rms >= min(threshold, peak * 0.25))[0]
    if active.size == 0:
        return np.zeros(0, dtype=np.float32)

    pad_frames = max(1, pad_ms // frame_ms)
    start_frame = max(0, int(active[0]) - pad_frames)
    end_frame = min(n_frames, int(active[-1]) + pad_frames + 1)
    return audio[start_frame * frame_len : end_frame * frame_len].astype(np.float32, copy=False)


class AudioHub:
    """Single shared 16kHz mono InputStream fanning out PCM frames to registered subscribers."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, blocksize: int = 512) -> None:
        self.sample_rate = sample_rate
        self.blocksize = blocksize
        self._lock = threading.Lock()
        self._subscribers: dict[str, Callable[[np.ndarray], None]] = {}
        self._stream: sd.InputStream | None = None

    def subscribe(self, name: str, callback: Callable[[np.ndarray], None]) -> None:
        with self._lock:
            self._subscribers[name] = callback
            if self._stream is None:
                try:
                    stream = sd.InputStream(
                        samplerate=self.sample_rate,
                        channels=CHANNELS,
                        dtype="float32",
                        blocksize=self.blocksize,
                        callback=self._on_audio,
                    )
                    stream.start()
                    self._stream = stream
                except Exception as exc:
                    self._subscribers.pop(name, None)
                    self._stream = None
                    logger.warning("AudioHub failed to open microphone stream: %s", exc)
                    raise AudioDeviceError(f"Microphone unavailable or permission denied: {exc}") from exc

    def unsubscribe(self, name: str) -> None:
        stream_to_close = None
        with self._lock:
            self._subscribers.pop(name, None)
            if not self._subscribers and self._stream is not None:
                stream_to_close = self._stream
                self._stream = None
        if stream_to_close is not None:
            try:
                stream_to_close.stop()
                stream_to_close.close()
            except Exception as exc:
                logger.debug("Error closing AudioHub stream: %s", exc)

    def close_all(self) -> None:
        with self._lock:
            self._subscribers.clear()
            stream_to_close = self._stream
            self._stream = None
        if stream_to_close is not None:
            try:
                stream_to_close.stop()
                stream_to_close.close()
            except Exception:
                pass

    def _on_audio(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.debug("AudioHub status: %s", status)
        mono = indata[:, 0].copy()
        with self._lock:
            cbs = list(self._subscribers.values())
        for cb in cbs:
            try:
                cb(mono)
            except Exception:
                pass


class AudioRecorder:
    """Streams 16kHz mono float32 PCM from the default microphone (or shared AudioHub)."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        on_rms: Callable[[float], None] | None = None,
        audio_hub: AudioHub | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.on_rms = on_rms
        self._hub = audio_hub
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None
        self._recording = False
        self.last_raw_duration_sec: float = 0.0

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start(self) -> None:
        with self._lock:
            if self._recording:
                return
            self._chunks.clear()
            self.last_raw_duration_sec = 0.0
            self._recording = True
        if self._hub is not None:
            self._hub.subscribe("ptt_recorder", self._on_mono_frame)
        else:
            with self._lock:
                self._stream = sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=CHANNELS,
                    dtype="float32",
                    blocksize=512,
                    callback=self._audio_callback,
                )
                self._stream.start()

    def stop(self, trim: bool = True) -> np.ndarray:
        with self._lock:
            if not self._recording:
                return np.zeros(0, dtype=np.float32)
            self._recording = False
            stream = self._stream
            self._stream = None
            chunks = list(self._chunks)
            self._chunks = []

        if self._hub is not None:
            self._hub.unsubscribe("ptt_recorder")
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:
                logger.debug("Error closing audio stream: %s", exc)

        if not chunks:
            self.last_raw_duration_sec = 0.0
            return np.zeros(0, dtype=np.float32)

        audio = np.concatenate(chunks, axis=0).reshape(-1).astype(np.float32, copy=False)
        self.last_raw_duration_sec = len(audio) / float(self.sample_rate)
        if trim:
            audio = trim_silence(audio, sample_rate=self.sample_rate)
        return audio

    def abort(self) -> None:
        self.stop(trim=False)

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info, status) -> None:
        if status:
            logger.debug("Audio input status: %s", status)
        self._on_mono_frame(indata[:, 0].copy())

    def _on_mono_frame(self, mono: np.ndarray) -> None:
        if not self._recording:
            return
        self._chunks.append(mono)
        if self.on_rms is not None:
            rms = float(np.sqrt(np.mean(mono ** 2)))
            norm = min(1.0, rms * 10.0)
            try:
                self.on_rms(norm)
            except Exception:
                pass
