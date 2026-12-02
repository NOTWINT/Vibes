"""OpenAI / Groq-compatible Whisper HTTP API SpeechEngine."""

from __future__ import annotations

import logging
import os

import httpx
import numpy as np

from vibes.voice.stt_base import SpeechEngine, encode_wav_bytes

logger = logging.getLogger("vibes.stt_api")


class ApiWhisperEngine(SpeechEngine):
    """Posts in-memory WAV audio to any OpenAI/Groq Whisper-compatible endpoint."""

    def __init__(
        self,
        base_url: str = "https://api.groq.com/openai/v1",
        api_key: str = "",
        model: str = "whisper-large-v3-turbo",
        timeout_sec: float = 12.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_sec = timeout_sec

    def preload(self) -> None:
        # HTTP API backend requires no local model preload.
        return

    def _resolve_key(self) -> str:
        return (
            self.api_key
            or os.environ.get("GROQ_API_KEY", "")
            or os.environ.get("OPENAI_API_KEY", "")
        )

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        if audio.size < int(sample_rate * 0.15):
            return ""
        key = self._resolve_key()
        if not key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise RuntimeError("Missing API key for Cloud Whisper STT.")

        wav_bytes = encode_wav_bytes(audio, sample_rate=sample_rate)
        url = f"{self.base_url}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        data = {"model": self.model, "response_format": "json"}

        with httpx.Client(timeout=self.timeout_sec) as client:
            resp = client.post(url, headers=headers, files=files, data=data)
            resp.raise_for_status()
            payload = resp.json()
        return str(payload.get("text", "")).strip()

    def status(self) -> str:
        return f"API ({self.model} @ {self.base_url})"

