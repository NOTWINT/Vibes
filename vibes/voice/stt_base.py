"""Abstract SpeechEngine interface and WAV encoding helper."""

from __future__ import annotations

from abc import ABC, abstractmethod
import io
import wave

import numpy as np


def encode_wav_bytes(audio: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encode float32 [-1, 1] mono audio into 16-bit PCM WAV bytes."""
    clipped = np.clip(audio, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


class SpeechEngine(ABC):
    """Pluggable Speech-to-Text backend interface."""

    @abstractmethod
    def preload(self) -> None:
        """Warm up or load model resources in the background."""

    @abstractmethod
    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """Transcribe 16kHz mono float32 audio into text."""

    @abstractmethod
    def status(self) -> str:
        """Return human-readable engine status (device/model/readiness)."""

