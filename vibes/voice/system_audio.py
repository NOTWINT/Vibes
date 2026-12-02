"""System Audio 'Ears': Windows WASAPI loopback listener with 120s rolling ring buffer."""

from __future__ import annotations

from collections import deque
from datetime import datetime
import logging
import threading
import time
from typing import Callable

import numpy as np

logger = logging.getLogger("vibes.voice.system_audio")

TARGET_SAMPLE_RATE = 16000
MAX_RING_SECONDS = 120


def downmix_and_resample(
    samples: np.ndarray | bytes,
    src_rate: int,
    channels: int = 2,
    target_rate: int = TARGET_SAMPLE_RATE,
) -> np.ndarray:
    """Convert interleaved PCM (int16 or float32) to mono float32 at target_rate."""
    if isinstance(samples, (bytes, bytearray)):
        arr = np.frombuffer(samples, dtype=np.int16).astype(np.float32) / 32768.0
    else:
        arr = np.asarray(samples, dtype=np.float32)
        if arr.dtype == np.int16:
            arr = arr.astype(np.float32) / 32768.0

    if arr.size == 0:
        return np.zeros(0, dtype=np.float32)

    if channels > 1:
        usable = (arr.size // channels) * channels
        arr = arr[:usable].reshape(-1, channels).mean(axis=1)

    if src_rate != target_rate and arr.size > 1:
        out_len = max(1, int(round(arr.size * (float(target_rate) / float(src_rate)))))
        x_old = np.linspace(0.0, 1.0, arr.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
        arr = np.interp(x_new, x_old, arr).astype(np.float32)

    return arr.astype(np.float32, copy=False)


class SystemAudioListener:
    """Captures default WASAPI loopback output into a 120-second 16kHz float32 ring buffer."""

    def __init__(
        self,
        is_tts_speaking_fn: Callable[[], bool] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_banter_text: Callable[[str], None] | None = None,
        auto_rebind: bool = True,
    ) -> None:
        self._is_tts_speaking_fn = is_tts_speaking_fn
        self._on_error = on_error
        self._on_banter_text = on_banter_text
        self.auto_rebind = auto_rebind
        self._current_device_sig: tuple[int, str] | None = None

        self._lock = threading.Lock()
        self._ring: deque[np.ndarray] = deque(maxlen=MAX_RING_SECONDS)
        self._pending = np.zeros(0, dtype=np.float32)
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._notes_active = False
        self._notes_stop = threading.Event()
        self._notes_thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_taking_notes(self) -> bool:
        return self._notes_active

    def buffer_seconds(self) -> int:
        with self._lock:
            return len(self._ring)

    def ingest_chunk(self, mono_16k: np.ndarray) -> bool:
        """Append 16kHz mono samples into 1s ring-buffer chunks; returns False if muted by TTS."""
        if self._is_tts_speaking_fn is not None and self._is_tts_speaking_fn():
            return False
        arr = np.asarray(mono_16k, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return False
        with self._lock:
            self._pending = np.concatenate([self._pending, arr])
            while self._pending.size >= TARGET_SAMPLE_RATE:
                sec_chunk = self._pending[:TARGET_SAMPLE_RATE]
                self._pending = self._pending[TARGET_SAMPLE_RATE:]
                self._ring.append(sec_chunk)
        return True

    def get_recent_audio(self, seconds: int = 60) -> np.ndarray:
        """Return up to `seconds` (clamped 15..120s) of recent 16kHz mono loopback audio."""
        clamped = max(15, min(MAX_RING_SECONDS, int(seconds)))
        with self._lock:
            chunks = list(self._ring)[-clamped:]
            if not chunks and self._pending.size > 0:
                return self._pending.copy()
        return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)

    @staticmethod
    def detect_device_change(
        current_sig: tuple[int, str] | None,
        loopback_info: dict | None,
    ) -> tuple[bool, tuple[int, str] | None]:
        """Return (changed, new_signature) when default WASAPI loopback device changes."""
        if not loopback_info:
            return False, current_sig
        new_sig = (int(loopback_info.get("index", -1)), str(loopback_info.get("name", "")))
        if current_sig is None:
            return False, new_sig
        return (new_sig != current_sig), new_sig

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            self._running = True
            self._stop_event.clear()

        def _open_loopback_stream(pa, pyaudio):
            loopback = pa.get_default_wasapi_loopback()
            if not loopback:
                raise RuntimeError("No default WASAPI loopback device found.")
            src_rate = int(loopback.get("defaultSampleRate", 48000))
            channels = max(1, int(loopback.get("maxInputChannels", 2)))
            frames_per_buf = max(512, src_rate // 10)  # 100ms chunks
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=src_rate,
                frames_per_buffer=frames_per_buf,
                input=True,
                input_device_index=int(loopback["index"]),
            )
            sig = (int(loopback["index"]), str(loopback.get("name", "")))
            return stream, src_rate, channels, frames_per_buf, sig

        def _worker() -> None:
            pa = None
            stream = None
            try:
                import pyaudiowpatch as pyaudio  # type: ignore

                pa = pyaudio.PyAudio()
                stream, src_rate, channels, frames_per_buf, sig = _open_loopback_stream(pa, pyaudio)
                self._current_device_sig = sig
                last_rebind_check = time.monotonic()
                logger.info(
                    "SystemAudioListener started on '%s' (%dHz, %dch)",
                    sig[1],
                    src_rate,
                    channels,
                )
                while not self._stop_event.is_set():
                    raw_bytes = stream.read(frames_per_buf, exception_on_overflow=False)
                    mono = downmix_and_resample(raw_bytes, src_rate=src_rate, channels=channels)
                    self.ingest_chunk(mono)

                    if self.auto_rebind and (time.monotonic() - last_rebind_check) >= 2.5:
                        last_rebind_check = time.monotonic()
                        try:
                            cur_lb = pa.get_default_wasapi_loopback()
                            changed, new_sig = self.detect_device_change(self._current_device_sig, cur_lb)
                            if changed:
                                logger.info("WASAPI loopback device changed -> rebinding to %s", new_sig)
                                stream.stop_stream()
                                stream.close()
                                stream, src_rate, channels, frames_per_buf, sig = _open_loopback_stream(pa, pyaudio)
                                self._current_device_sig = sig
                        except Exception as reb_exc:
                            logger.debug("Loopback auto-rebind check skipped: %s", reb_exc)
            except Exception as exc:
                logger.warning("SystemAudioListener failed: %s", exc)
                self._running = False
                if self._on_error:
                    self._on_error(f"System Audio Ears unavailable: {exc}")
            finally:
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass
                if pa is not None:
                    try:
                        pa.terminate()
                    except Exception:
                        pass

        self._thread = threading.Thread(target=_worker, daemon=True, name="VibesSystemAudio")
        self._thread.start()
        return True

    def stop(self) -> None:
        self.stop_audio_notes()
        self._stop_event.set()
        self._running = False
        logger.info("SystemAudioListener stopped.")

    def start_audio_notes(
        self,
        stt_engine,
        notes_vault,
        on_note_appended: Callable[[str], None] | None = None,
    ) -> bool:
        """Start a 20-second chunked transcription loop appending notes to NotesVault."""
        if not self._running and not self.start():
            return False
        if self._notes_active:
            return True
        self._notes_active = True
        self._notes_stop.clear()

        def _notes_loop() -> None:
            while not self._notes_stop.wait(20.0):
                audio = self.get_recent_audio(seconds=20)
                if audio.size < TARGET_SAMPLE_RATE * 2:
                    continue
                if float(np.sqrt(np.mean(audio * audio))) < 0.004:
                    continue
                try:
                    text = (stt_engine.transcribe(audio, sample_rate=TARGET_SAMPLE_RATE) or "").strip()
                except Exception as exc:
                    logger.debug("Audio notes transcribe error: %s", exc)
                    continue
                if not text:
                    continue
                stamp = datetime.now().strftime("%H:%M")
                bullet = f"[{stamp}] {text}"
                if notes_vault is not None:
                    notes_vault.save_note(bullet, app_name="system_audio", tags="audio_notes")
                if on_note_appended:
                    on_note_appended(bullet)

        self._notes_thread = threading.Thread(target=_notes_loop, daemon=True, name="VibesAudioNotes")
        self._notes_thread.start()
        return True

    def stop_audio_notes(self) -> None:
        self._notes_stop.set()
        self._notes_active = False

