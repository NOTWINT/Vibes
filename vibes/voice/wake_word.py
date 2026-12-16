"""Hands-Free Wake Word listener (openwakeword ONNX) with two-phase adaptive VAD & follow-up window."""

from __future__ import annotations

from collections import deque
import logging
from pathlib import Path
import threading
import time
from typing import Callable

import numpy as np

from vibes.config import get_app_data_dir, get_bundle_dir, is_frozen
from vibes.voice.recorder import AudioHub, SAMPLE_RATE, trim_silence

logger = logging.getLogger("vibes.wake_word")

WAKE_FRAME_SAMPLES = 1280  # 80ms at 16kHz
FRAME_MS = 80.0


class HandsFreeListener:
    """Listens for wake word on shared AudioHub and captures two-phase VAD endpointed utterances."""

    def __init__(
        self,
        audio_hub: AudioHub,
        model_name: str = "hey_jarvis",
        custom_model_path: str = "",
        threshold: float = 0.55,
        silence_timeout_sec: float = 1.6,
        min_utterance_sec: float = 0.4,
        max_utterance_sec: float = 15.0,
        follow_up_window_enabled: bool = True,
        follow_up_window_sec: float = 6.0,
        post_wake_discard_ms: int = 0,
        initial_speech_wait_sec: float = 4.5,
        speech_confirm_ms: int = 80,
        trailing_silence_sec: float | None = None,
        max_command_sec: float | None = None,
        min_rms_floor: float = 0.012,
        on_wake: Callable[[], None] | None = None,
        on_rms: Callable[[float], None] | None = None,
        on_utterance: Callable[[np.ndarray, bool], None] | None = None,
        on_follow_up_expired: Callable[[], None] | None = None,
        on_no_speech: Callable[[], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_barge_in: Callable[[], None] | None = None,
    ) -> None:
        self._hub = audio_hub
        self.model_name = model_name
        self.custom_model_path = custom_model_path
        self.threshold = threshold
        self.trailing_silence_sec = float(
            trailing_silence_sec if trailing_silence_sec is not None else silence_timeout_sec
        )
        self.silence_timeout_sec = self.trailing_silence_sec
        self.min_utterance_sec = min_utterance_sec
        self.max_command_sec = float(
            max_command_sec if max_command_sec is not None else max_utterance_sec
        )
        self.max_utterance_sec = self.max_command_sec
        self.follow_up_window_enabled = follow_up_window_enabled
        self.follow_up_window_sec = follow_up_window_sec

        self.post_wake_discard_ms = int(post_wake_discard_ms)
        self.initial_speech_wait_sec = float(initial_speech_wait_sec)
        self.speech_confirm_ms = int(speech_confirm_ms)
        self.min_rms_floor = float(min_rms_floor)

        self.on_wake = on_wake
        self.on_rms = on_rms
        self.on_utterance = on_utterance
        self.on_follow_up_expired = on_follow_up_expired
        self.on_no_speech = on_no_speech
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

        # Frame accumulation for 1280-sample openwakeword chunks & pre-roll
        self._pending = np.zeros(0, dtype=np.float32)
        self._preroll: deque[np.ndarray] = deque(maxlen=4)  # 4 * 80ms = 320ms
        self._phase1_preroll: deque[np.ndarray] = deque(maxlen=4)
        self._ambient_rms_hist: deque[float] = deque(maxlen=30)

        # Two-phase VAD capture state
        self._capturing = False
        self._in_follow_up = False
        self._follow_up_deadline = 0.0
        self._discard_until = 0.0
        self._capture_chunks: list[np.ndarray] = []
        self._capture_start_ts = 0.0
        self._speech_start_ts = 0.0
        self._last_speech_ts = 0.0
        self._speech_detected = False
        self._speech_confirm_elapsed_ms = 0.0
        self._peak_rms = 0.0

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def is_capturing(self) -> bool:
        return self._capturing

    @property
    def workshop_mode(self) -> bool:
        return self._workshop_mode

    def current_noise_threshold(self) -> float:
        if not self._ambient_rms_hist:
            return self.min_rms_floor
        ambient = float(np.median(list(self._ambient_rms_hist)))
        return min(0.04, max(self.min_rms_floor, ambient * 2.4))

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
        try:
            self._hub.subscribe("hands_free", self._on_audio_frame)
        except Exception as exc:
            with self._lock:
                self._enabled = False
            logger.warning("HandsFreeListener could not open microphone: %s", exc)
            if self.on_status:
                self.on_status(f"Mic unavailable: {exc}")
            return
        self._ensure_model_async()
        logger.info("HandsFreeListener started (model=%s, threshold=%.2f)", self.model_name, self.threshold)

    def stop(self) -> None:
        with self._lock:
            self._enabled = False
            self._capturing = False
            self._in_follow_up = False
            self._capture_chunks.clear()
        self._hub.unsubscribe("hands_free")
        logger.info("HandsFreeListener stopped.")

    def _begin_capture_locked(self, now: float, follow_up: bool, seed_speech: bool = False) -> None:
        self._capturing = True
        self._in_follow_up = follow_up
        self._capture_chunks = []
        self._phase1_preroll = deque(self._preroll, maxlen=4)
        self._capture_start_ts = now
        self._discard_until = now if follow_up else (now + self.post_wake_discard_ms / 1000.0)
        self._speech_start_ts = now if seed_speech else 0.0
        self._last_speech_ts = now
        self._speech_detected = seed_speech
        self._speech_confirm_elapsed_ms = float(self.speech_confirm_ms) if seed_speech else 0.0
        self._peak_rms = 0.0
        if follow_up:
            self._follow_up_deadline = now + self.follow_up_window_sec
        else:
            self._follow_up_deadline = self._discard_until + self.initial_speech_wait_sec

    def trigger_wake_capture(self, now_ts: float | None = None) -> None:
        """Start a two-phase wake-word capture window (used by wake model and tests)."""
        now = now_ts if now_ts is not None else time.monotonic()
        with self._lock:
            self._begin_capture_locked(now, follow_up=False, seed_speech=False)

    def open_follow_up_window(self) -> None:
        if not self._enabled or not self.follow_up_window_enabled:
            return
        with self._lock:
            self._begin_capture_locked(time.monotonic(), follow_up=True, seed_speech=False)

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
                bundled_onnx = None
                if not target:
                    for base in (get_bundle_dir() / "models" / "openwakeword", get_app_data_dir() / "models" / "openwakeword"):
                        if base.is_dir():
                            matches = sorted(base.glob(f"{self.model_name}*.onnx"))
                            if matches:
                                bundled_onnx = str(matches[0])
                                break

                if target and Path(target).exists():
                    if not is_frozen():
                        try:
                            openwakeword.utils.download_models(model_names=[])
                        except Exception as dl_exc:
                            logger.warning("Wake word feature download skipped/offline (%s)", dl_exc)
                    models = [target]
                elif bundled_onnx:
                    models = [bundled_onnx]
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
                    self._enabled = False
                try:
                    self._hub.unsubscribe("hands_free")
                except Exception:
                    pass
                if self.on_status:
                    self.on_status(f"Wake word unavailable offline: {exc}")
                logger.warning("Wake word disabled (missing/offline model): %s", exc)

        threading.Thread(target=_loader, daemon=True, name="WakeWordLoader").start()

    def _on_audio_frame(self, mono: np.ndarray) -> None:
        if not self._enabled:
            return
        self._pending = np.concatenate([self._pending, mono])
        while self._pending.size >= WAKE_FRAME_SAMPLES:
            frame = self._pending[:WAKE_FRAME_SAMPLES]
            self._pending = self._pending[WAKE_FRAME_SAMPLES:]
            self._process_80ms_frame(frame)

    def _process_80ms_frame(self, frame_f32: np.ndarray, now_ts: float | None = None) -> None:
        now = now_ts if now_ts is not None else time.monotonic()
        rms = float(np.sqrt(np.mean(frame_f32 ** 2)))

        with self._lock:
            if not self._enabled or self._ptt_override:
                return
            if self._tts_speaking:
                if self._workshop_mode and rms >= self.barge_in_rms_threshold:
                    self._tts_speaking = False
                    self._paused_until = 0.0
                    self._begin_capture_locked(now, follow_up=True, seed_speech=True)
                    self._capture_chunks = list(self._preroll) + [frame_f32]
                    if self.on_barge_in:
                        threading.Thread(target=self.on_barge_in, daemon=True).start()
                return
            if now < self._paused_until and not self._workshop_mode:
                return

            threshold = self.current_noise_threshold()
            is_speech = rms >= threshold

            if self._capturing:
                if self.on_rms:
                    try:
                        self.on_rms(min(1.0, rms * 10.0))
                    except Exception:
                        pass

                # Discard Phase (0..post_wake_discard_ms): drain wake-word tail + chime echo
                if now < self._discard_until:
                    return

                self._peak_rms = max(self._peak_rms, rms)

                # Phase 1: Wait for confirmed speech (speech_confirm_ms)
                if not self._speech_detected:
                    self._phase1_preroll.append(frame_f32)
                    if is_speech:
                        self._speech_confirm_elapsed_ms += FRAME_MS
                        if self._speech_confirm_elapsed_ms >= self.speech_confirm_ms:
                            self._speech_detected = True
                            self._speech_start_ts = now
                            self._last_speech_ts = now
                            self._capture_chunks = list(self._phase1_preroll)
                    else:
                        self._speech_confirm_elapsed_ms = 0.0

                    # Timeout waiting for initial speech -> clean cancel back to IDLE
                    wait_deadline = (
                        self._follow_up_deadline
                        if self._in_follow_up
                        else (self._discard_until + self.initial_speech_wait_sec)
                    )
                    if not self._speech_detected and not self._workshop_mode and now >= wait_deadline:
                        total_ms = int(round((now - self._capture_start_ts) * 1000))
                        peak = self._peak_rms
                        was_follow_up = self._in_follow_up
                        self._capturing = False
                        self._in_follow_up = False
                        self._capture_chunks.clear()
                        self._phase1_preroll.clear()
                        logger.info(
                            "[WAKE_VAD] reason=no_speech_timeout speech_ms=0 total_ms=%d floor=%.4f peak=%.4f",
                            total_ms,
                            threshold,
                            peak,
                        )
                        cb = self.on_follow_up_expired if was_follow_up and self.on_follow_up_expired else self.on_no_speech
                        if cb:
                            threading.Thread(target=cb, daemon=True).start()
                    return

                # Phase 2: Active Speech recording
                self._capture_chunks.append(frame_f32)
                if is_speech:
                    self._last_speech_ts = now

                elapsed = now - self._capture_start_ts
                silence_dur = now - self._last_speech_ts

                reason = ""
                if silence_dur >= self.trailing_silence_sec and (now - self._speech_start_ts) >= min(0.2, self.min_utterance_sec):
                    reason = "silence_end"
                elif elapsed >= self.max_command_sec:
                    reason = "max_len"

                if reason:
                    audio = np.concatenate(self._capture_chunks).astype(np.float32, copy=False)
                    was_follow_up = self._in_follow_up
                    speech_ms = int(round((self._last_speech_ts - self._speech_start_ts) * 1000))
                    total_ms = int(round(elapsed * 1000))
                    peak = self._peak_rms
                    self._capturing = False
                    self._in_follow_up = False
                    self._capture_chunks.clear()
                    self._phase1_preroll.clear()
                    logger.info(
                        "[WAKE_VAD] reason=%s speech_ms=%d total_ms=%d floor=%.4f peak=%.4f",
                        reason,
                        max(0, speech_ms),
                        total_ms,
                        threshold,
                        peak,
                    )
                    trimmed = trim_silence(audio, sample_rate=SAMPLE_RATE)
                    if trimmed.size >= int(SAMPLE_RATE * 0.25) and self.on_utterance:
                        threading.Thread(
                            target=self.on_utterance,
                            args=(trimmed, was_follow_up),
                            daemon=True,
                        ).start()
                    elif self.on_no_speech:
                        threading.Thread(target=self.on_no_speech, daemon=True).start()
                return

            # Not capturing: update rolling ambient noise floor & pre-roll
            self._ambient_rms_hist.append(rms)
            self._preroll.append(frame_f32)
            if self._workshop_mode:
                if rms >= max(threshold, 0.018):
                    self._begin_capture_locked(now, follow_up=True, seed_speech=True)
                    self._capture_chunks = list(self._preroll)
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
                self._begin_capture_locked(now, follow_up=False, seed_speech=False)
                try:
                    model.reset()
                except Exception:
                    pass
            logger.info("[WAKE] Wake word triggered (score=%.2f)", max_score)
            if self.on_wake:
                threading.Thread(target=self.on_wake, daemon=True).start()
