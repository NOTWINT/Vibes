"""Local faster-whisper SpeechEngine with Windows CUDA DLL discovery and automatic CPU fallback."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import site
import sys
import threading
from typing import Callable

import numpy as np

from vibes.voice.audio_fx import condition_mic_audio, is_whisper_hallucination
from vibes.voice.stt_base import SpeechEngine

logger = logging.getLogger("vibes.stt_local")

_DLL_HANDLES: list[object] = []
_DLL_DIRS_ADDED = False


def register_nvidia_dll_directories() -> list[str]:
    """Add pip-installed nvidia/*/bin (cublas, cudnn, etc.) to Windows DLL search path."""
    global _DLL_DIRS_ADDED
    if _DLL_DIRS_ADDED or sys.platform != "win32":
        return []
    _DLL_DIRS_ADDED = True

    added: list[str] = []
    candidate_roots: list[Path] = []
    for sp in site.getsitepackages():
        candidate_roots.append(Path(sp) / "nvidia")
    venv_sp = Path(sys.executable).resolve().parent.parent / "Lib" / "site-packages" / "nvidia"
    candidate_roots.append(venv_sp)

    seen: set[Path] = set()
    for nvidia_dir in candidate_roots:
        if not nvidia_dir.exists():
            continue
        for bin_dir in sorted(nvidia_dir.glob("*/bin")):
            resolved = bin_dir.resolve()
            if not resolved.is_dir() or resolved in seen:
                continue
            seen.add(resolved)
            s_dir = str(resolved)
            try:
                if hasattr(os, "add_dll_directory"):
                    _DLL_HANDLES.append(os.add_dll_directory(s_dir))
                cur_path = os.environ.get("PATH", "")
                if s_dir not in cur_path:
                    os.environ["PATH"] = s_dir + os.pathsep + cur_path
                added.append(s_dir)
            except Exception as exc:
                logger.debug("Failed to add DLL directory %s: %s", s_dir, exc)

    if added:
        logger.info("Registered NVIDIA DLL directories: %s", added)
    return added


def detect_compute_device() -> tuple[str, str]:
    """Detect CUDA availability via ctranslate2; fallback cleanly to CPU int8."""
    register_nvidia_dll_directories()
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", "float16"
    except Exception as exc:
        logger.debug("CUDA detection failed, using CPU: %s", exc)
    return "cpu", "int8"


def _is_cuda_runtime_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("cublas", "cudnn", "cuda", "nvrtc", "curand", "cufft"))


class LocalWhisperEngine(SpeechEngine):
    """Preloads faster-whisper on a background thread with runtime CUDA->CPU fallback."""

    def __init__(
        self,
        model_name: str = "base.en",
        language_mode: str = "english",
        mic_conditioning: bool = True,
        prompt_provider: Callable[[], str] | None = None,
    ) -> None:
        self.model_name = model_name
        self.language_mode = language_mode
        self.mic_conditioning = mic_conditioning
        self.prompt_provider = prompt_provider
        self._lock = threading.Lock()
        self._model = None
        self._device = "cpu"
        self._compute_type = "int8"
        self._loading = False
        self._error: str | None = None

    def set_language_mode(self, language_mode: str) -> None:
        self.language_mode = language_mode

    def preload(self) -> None:
        with self._lock:
            if self._model is not None or self._loading:
                return
            self._loading = True
        t = threading.Thread(target=self._load_model, daemon=True, name="WhisperPreload")
        t.start()

    def _load_model(self, force_cpu: bool = False) -> None:
        register_nvidia_dll_directories()
        device, compute_type = ("cpu", "int8") if force_cpu else detect_compute_device()
        try:
            from faster_whisper import WhisperModel

            try:
                model = WhisperModel(self.model_name, device=device, compute_type=compute_type)
            except Exception as cuda_exc:
                if device == "cuda":
                    logger.warning(
                        "CUDA WhisperModel init failed (%s); falling back to CPU int8.",
                        cuda_exc,
                    )
                    device, compute_type = "cpu", "int8"
                    model = WhisperModel(self.model_name, device=device, compute_type=compute_type)
                else:
                    raise

            with self._lock:
                self._model = model
                self._device = device
                self._compute_type = compute_type
                self._error = None
                self._loading = False
            logger.info(
                "Loaded faster-whisper '%s' on %s (%s).",
                self.model_name,
                device,
                compute_type,
            )
        except Exception as exc:
            with self._lock:
                self._error = str(exc)
                self._loading = False
            logger.error("Failed to load faster-whisper '%s': %s", self.model_name, exc)

    def _ensure_loaded(self):
        if self._model is None and not self._loading:
            self._load_model()
        while self._loading:
            threading.Event().wait(0.05)
        if self._model is None:
            raise RuntimeError(f"Whisper model unavailable: {self._error or 'unknown error'}")
        return self._model

    def _run_transcribe(self, model, audio: np.ndarray) -> str:
        lang = "en" if self.language_mode == "english" else None
        beam = 5 if self._device == "cuda" else 1
        default_prompt = (
            "YouTube, Apple, GitHub, Gmail, WhatsApp, ChatGPT, Spotify, "
            "Edge, Chrome, VS Code, volume, brightness, open, click, scroll, pin window, Hey Jarvis."
        )
        initial_prompt = default_prompt
        if self.prompt_provider is not None:
            try:
                custom = (self.prompt_provider() or "").strip()
                if custom:
                    initial_prompt = custom[:190]
            except Exception:
                pass
        segments, _info = model.transcribe(
            audio,
            beam_size=beam,
            language=lang,
            vad_filter=True,
            initial_prompt=initial_prompt,
            condition_on_previous_text=False,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text).strip()

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        if audio.size < int(sample_rate * 0.15):
            return ""
        raw_audio = np.asarray(audio, dtype=np.float32)
        proc_audio = (
            condition_mic_audio(raw_audio, sample_rate=sample_rate)
            if self.mic_conditioning
            else raw_audio
        )
        model = self._ensure_loaded()
        try:
            text = self._run_transcribe(model, proc_audio)
        except Exception as exc:
            if self._device == "cuda" and _is_cuda_runtime_error(exc):
                logger.warning(
                    "CUDA transcription failed (%s); reloading '%s' on CPU (int8) and retrying.",
                    exc,
                    self.model_name,
                )
                self._load_model(force_cpu=True)
                cpu_model = self._ensure_loaded()
                text = self._run_transcribe(cpu_model, proc_audio)
            else:
                raise
        if is_whisper_hallucination(text, raw_audio, sample_rate=sample_rate):
            logger.debug("Filtered Whisper phantom hallucination: %r", text)
            return ""
        return text

    def status(self) -> str:
        if self._model is not None:
            return f"Ready ({self.model_name} | {self._device.upper()} {self._compute_type})"
        if self._loading:
            return f"Loading {self.model_name}..."
        if self._error:
            return f"Error: {self._error[:60]}"
        return f"Not loaded ({self.model_name})"
