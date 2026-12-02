"""Optional Parakeet TDT 0.6B ONNX SpeechEngine with graceful faster-whisper fallback."""

from __future__ import annotations

import logging
import threading
from typing import Callable

import numpy as np

from vibes.voice.audio_fx import condition_mic_audio
from vibes.voice.stt_base import SpeechEngine
from vibes.voice.stt_local import LocalWhisperEngine

logger = logging.getLogger("vibes.stt_parakeet")


class ParakeetSttEngine(SpeechEngine):
    """Lazy-loads onnx-asr Parakeet TDT 0.6B; falls back to faster-whisper if missing."""

    def __init__(
        self,
        model_id: str = "nemo-parakeet-tdt-0.6b-v2",
        mic_conditioning: bool = True,
        fallback_whisper: LocalWhisperEngine | None = None,
        on_hint: Callable[[str], None] | None = None,
    ) -> None:
        self.model_id = model_id
        self.mic_conditioning = mic_conditioning
        self._fallback = fallback_whisper or LocalWhisperEngine()
        self._on_hint = on_hint
        self._lock = threading.Lock()
        self._model = None
        self._unavailable = False
        self._error: str | None = None

    def set_language_mode(self, language_mode: str) -> None:
        self._fallback.set_language_mode(language_mode)

    def preload(self) -> None:
        t = threading.Thread(target=self._ensure_loaded, daemon=True, name="ParakeetPreload")
        t.start()

    def _ensure_loaded(self):
        with self._lock:
            if self._model is not None or self._unavailable:
                return self._model
            try:
                import onnx_asr  # type: ignore

                self._model = onnx_asr.load_model(self.model_id)
                self._error = None
                logger.info("Loaded Parakeet ONNX model '%s'.", self.model_id)
                return self._model
            except ImportError:
                self._unavailable = True
                self._error = "Install onnx-asr[cpu,hub] for Parakeet TDT ONNX"
                logger.warning(
                    "onnx-asr is not installed (%s). Falling back to faster-whisper.",
                    self._error,
                )
                if self._on_hint:
                    self._on_hint(self._error)
                return None
            except Exception as exc:
                self._unavailable = True
                self._error = str(exc)
                logger.warning("Parakeet ONNX load failed (%s); falling back to faster-whisper.", exc)
                return None

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        if audio.size < int(sample_rate * 0.15):
            return ""
        model = self._ensure_loaded()
        if model is None:
            return self._fallback.transcribe(audio, sample_rate=sample_rate)

        proc = condition_mic_audio(audio, sample_rate=sample_rate) if self.mic_conditioning else audio
        try:
            res = model.recognize(proc, sample_rate=sample_rate)
            return str(res or "").strip()
        except Exception as exc:
            logger.warning("Parakeet transcription failed (%s); falling back to faster-whisper.", exc)
            return self._fallback.transcribe(audio, sample_rate=sample_rate)

    def status(self) -> str:
        if self._model is not None:
            return f"Ready ({self.model_id})"
        if self._unavailable:
            return f"Fallback ({self._fallback.status()})"
        return f"Standby ({self.model_id})"

