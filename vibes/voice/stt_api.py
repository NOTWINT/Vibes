"""OpenAI / Groq-compatible Whisper HTTP API SpeechEngine."""

from __future__ import annotations

import logging
import os
import threading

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
        language: str = "auto",
        prompt_hint: str = "",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_sec = timeout_sec
        self.language = (language or "auto").strip()
        self.prompt_hint = (prompt_hint or "").strip()
        self._client_lock = threading.Lock()
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        with self._client_lock:
            if self._client is None or getattr(self._client, "is_closed", False):
                self._client = httpx.Client(
                    timeout=self.timeout_sec,
                    limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
                )
            return self._client

    def close(self) -> None:
        """Close the persistent HTTP connection pool cleanly."""
        with self._client_lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:
                    pass
                self._client = None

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
        if self.language and self.language.lower() != "auto":
            data["language"] = self.language
        if self.prompt_hint:
            data["prompt"] = self.prompt_hint

        client = self._get_client()
        resp = client.post(url, headers=headers, files=files, data=data, timeout=self.timeout_sec)
        resp.raise_for_status()
        payload = resp.json()
        return str(payload.get("text", "")).strip()

    def status(self) -> str:
        return f"API ({self.model} @ {self.base_url})"

