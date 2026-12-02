"""Hands-Free Wake Word listener (openwakeword ONNX) with auto-endpointing & follow-up window."""

from __future__ import annotations

from collections import deque
import logging
from pathlib import Path
import threading
import time
from typing import Callable

import numpy as np

from vibes.voice.recorder import AudioHub, SAMPLE_RATE, trim_silence

logger = logging.getLogger("vibes.wake_word")

WAKE_FRAME_SAMPLES = 1280  # 80ms at 16kHz


class HandsFreeListener:
    """Listens for wake word on shared AudioHub and captures auto-endpointed utterances."""

    def __init__(
        self,
        audio_hub: AudioHub,
        model_name: str = "hey_jarvis",
        custom_model_path: str = "",
        threshold: float = 0.55,
        silence_timeout_sec: float = 1.2,
        min_utterance_sec: float = 0.4,
        max_utterance_sec: float = 20.0,
        follow_up_window_enabled: bool = True,
        follow_up_window_sec: float = 6.0,
        on_wake: Callable[[], None] | None = None,
        on_rms: Callable[[float], None] | None = None,
        on_utterance: Callable[[np.ndarray, bool], None] | None = None,
        on_follow_up_expired: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_barge_in: Callable[[], None] | None = None,
    ) -> None:
        self._hub = audio_hub
        self.model_name = model_name
        self.custom_model_path = custom_model_path
        self.threshold = threshold
        self.silence_timeout_sec = silence_timeout_sec
        self.min_utterance_sec = min_utterance_sec
        self.max_utterance_sec = max_utterance_sec
        self.follow_up_window_enabled = follow_up_window_enabled
        self.follow_up_window_sec = follow_up_window_sec

        self.on_wake = on_wake
        self.on_rms = on_rms
        self.on_utterance = on_utterance
        self.on_follow_up_expired = on_follow_up_expired
        self.on_status = on_status
        self.on_barge_in = on_barge_in

        self._lock = threading.Lock()
        self._enabled = False
        self._workshop_mode = False
        self._tts_speaking = False
        self.barge_in_rms_threshold = 0.045
        self._model = None
        self._loading = False
        self._paused_until = 0.0
        self._ptt_override = False

        # Frame accumulation for 1280-sample openwakeword chunks & 400ms pre-roll
        self._pending = np.zeros(0, dtype=np.float32)
        self._preroll: deque[np.ndarray] = deque(maxlen=5)  # 5 * 80ms = 400ms

        # Auto-endpointing capture state
        self._capturing = False
        self._in_follow_up = False
        self._follow_up_deadline = 0.0
        self._capture_chunks: list[np.ndarray] = []
        self._capture_start_ts = 0.0
        self._last_speech_ts = 0.0
        self._speech_detected = False

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def is_capturing(self) -> bool:
        return self._capturing

    @property
    def workshop_mode(self) -> bool:
        return self._workshop_mode

    def set_tts_speaking(self, speaking: bool) -> None:
        with self._lock:
            self._tts_speaking = bool(speaking)

    def set_workshop_mode(self, enabled: bool) -> bool:
        want = bool(enabled)
        with self._lock:
            self._workshop_mode = want
            if not want and self._capturing:
                self._capturing = False
                self._in_follow_up = False
                self._capture_chunks.clear()
        if want and not self._enabled:
            self.start()
        logger.info("Workshop Mode %s", "ENABLED" if want else "DISABLED")
        return want

    def set_ptt_override(self, active: bool) -> None:
        with self._lock:
            self._ptt_override = active
            if active and self._capturing:
                self._capturing = False
                self._in_follow_up = False
                self._capture_chunks.clear()

    def mute_for(self, seconds: float) -> None:
        """Acoustic self-trigger protection during TTS / audio cues + cooldown."""
        with self._lock:
            self._paused_until = max(self._paused_until, time.monotonic() + seconds)

    def start(self) -> None:
        with self._lock:
            if self._enabled:
                return
            self._enabled = True
        self._ensure_model_async()
        self._hub.subscribe("hands_free", self._on_audio_frame)
        logger.info("HandsFreeListener started (model=%s, threshold=%.2f)", self.model_name, self.threshold)

    def stop(self) -> None:
        with self._lock:
            self._enabled = False
            self._capturing = False
            self._in_follow_up = False
            self._capture_chunks.clear()
        self._hub.unsubscribe("hands_free")
        logger.info("HandsFreeListener stopped.")

    def open_follow_up_window(self) -> None:
        if not self._enabled or not self.follow_up_window_enabled:
            return
        with self._lock:
            self._capturing = True
            self._in_follow_up = True
            self._capture_chunks = []
            now = time.monotonic()
            self._capture_start_ts = now
            self._last_speech_ts = now
            self._speech_detected = False
            self._follow_up_deadline = now + self.follow_up_window_sec

    def _ensure_model_async(self) -> None:
        with self._lock:
            if self._model is not None or self._loading:
                return
            self._loading = True

        def _loader() -> None:
            try:
                import openwakeword
                from openwakeword.model import Model

                target = self.custom_model_path.strip()
                if target and Path(target).exists():
                    try:
                        openwakeword.utils.download_models(model_names=[])
                    except Exception as dl_exc:
                        logger.warning("Wake word feature download skipped/offline (%s)", dl_exc)
                    models = [target]
                else:
                    try:
                        openwakeword.utils.download_models(model_names=[self.model_name])
                    except Exception as dl_exc:
                        logger.warning("Wake word download skipped/offline (%s)", dl_exc)
                    models = [self.model_name]

                model = Model(
                    wakeword_models=models,
                    inference_framework="onnx",
                    vad_threshold=0.5,
                )
                with self._lock:
                    self._model = model
                    self._loading = False
                if self.on_status:
                    self.on_status(f"Hands-Free Ready ({self.model_name})")
                logger.info("Loaded openwakeword model '%s' (ONNX).", self.model_name)
            except Exception as exc:
                with self._lock:
                    self._loading = False
                if self.on_status:
                    self.on_status(f"Wake word error: {exc}")
                logger.error("Failed to initialize openwakeword: %s", exc)

        threading.Thread(target=_loader, daemon=True, name="WakeWordLoader").start()

    def _on_audio_frame(self, mono: np.ndarray) -> None:
        if not self._enabled:
            return
        self._pending = np.concatenate([self._pending, mono])
        while self._pending.size >= WAKE_FRAME_SAMPLES:
            frame = self._pending[:WAKE_FRAME_SAMPLES]
            self._pending = self._pending[WAKE_FRAME_SAMPLES:]
            self._process_80ms_frame(frame)

    def _process_80ms_frame(self, frame_f32: np.ndarray) -> None:
        now = time.monotonic()
        rms = float(np.sqrt(np.mean(frame_f32 ** 2)))
        is_speech = rms >= 0.015

        with self._lock:
            if not self._enabled or self._ptt_override:
                return
            if self._tts_speaking:
                if self._workshop_mode and rms >= self.barge_in_rms_threshold:
                    self._tts_speaking = False
                    self._paused_until = 0.0
                    self._capturing = True
                    self._in_follow_up = True
                    self._capture_chunks = list(self._preroll) + [frame_f32]
                    self._capture_start_ts = now
                    self._last_speech_ts = now
                    self._speech_detected = True
                    if self.on_barge_in:
                        threading.Thread(target=self.on_barge_in, daemon=True).start()
                return
            if now < self._paused_until and not self._workshop_mode:
                return

            if self._capturing:
                self._capture_chunks.append(frame_f32)
                if self.on_rms:
                    try:
                        self.on_rms(min(1.0, rms * 10.0))
                    except Exception:
                        pass

                if is_speech:
                    self._speech_detected = True
                    self._last_speech_ts = now

                elapsed = now - self._capture_start_ts
                silence_dur = now - self._last_speech_ts

                # Follow-up window expiration with no speech (disabled during Workshop Mode)
                if (
                    self._in_follow_up
                    and not self._workshop_mode
                    and not self._speech_detected
                    and now >= self._follow_up_deadline
                ):
                    self._capturing = False
                    self._in_follow_up = False
                    self._capture_chunks.clear()
                    if self.on_follow_up_expired:
                        threading.Thread(target=self.on_follow_up_expired, daemon=True).start()
                    return

                # Auto-endpoint when speech finished (post-speech silence) or max cap reached
                should_stop = False
                if self._speech_detected and elapsed >= self.min_utterance_sec and silence_dur >= self.silence_timeout_sec:
                    should_stop = True
                elif elapsed >= self.max_utterance_sec:
                    should_stop = True

                if should_stop:
                    audio = np.concatenate(self._capture_chunks).astype(np.float32, copy=False)
                    was_follow_up = self._in_follow_up
                    self._capturing = False
                    self._in_follow_up = False
                    self._capture_chunks.clear()
                    trimmed = trim_silence(audio, sample_rate=SAMPLE_RATE)
                    if trimmed.size >= int(SAMPLE_RATE * 0.25) and self.on_utterance:
                        threading.Thread(
                            target=self.on_utterance,
                            args=(trimmed, was_follow_up),
                            daemon=True,
                        ).start()
                    elif was_follow_up and not self._workshop_mode and self.on_follow_up_expired:
                        threading.Thread(target=self.on_follow_up_expired, daemon=True).start()
                return

            # Not capturing: maintain 400ms pre-roll
            self._preroll.append(frame_f32)
            if self._workshop_mode:
                if rms >= 0.018:
                    self._capturing = True
                    self._in_follow_up = True
                    self._capture_chunks = list(self._preroll)
                    self._capture_start_ts = now
                    self._last_speech_ts = now
                    self._speech_detected = True
                    if self.on_wake:
                        threading.Thread(target=self.on_wake, daemon=True).start()
                return
            model = self._model

        if model is None:
            return

        pcm16 = (np.clip(frame_f32, -1.0, 1.0) * 32767.0).astype(np.int16)
        try:
            preds = model.predict(pcm16)
        except Exception as exc:
            logger.debug("Wake word predict error: %s", exc)
            return

        max_score = max((float(v) for v in preds.values()), default=0.0)
        if max_score >= self.threshold:
            with self._lock:
                if self._capturing or not self._enabled or self._ptt_override:
                    return
                self._capturing = True
                self._in_follow_up = False
                self._capture_chunks = list(self._preroll)
                self._capture_start_ts = now
                self._last_speech_ts = now
                self._speech_detected = True
                try:
                    model.reset()
                except Exception:
                    pass
            logger.info("[WAKE] Wake word triggered (score=%.2f)", max_score)
            if self.on_wake:
                threading.Thread(target=self.on_wake, daemon=True).start()

