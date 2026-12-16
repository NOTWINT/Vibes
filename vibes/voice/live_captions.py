"""Live System-Audio Captions & Rolling Summarizer ('Babel Fish') on CPU int8 Whisper."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import logging
import threading
import time
from typing import Any, Callable

import numpy as np

logger = logging.getLogger("vibes.voice.live_captions")


@dataclass
class CaptionSegment:
    timestamp: float
    text: str


class LiveCaptionEngine:
    """Taps WASAPI loopback audio, transcribes 2.5s chunks on CPU int8 Whisper, and keeps a 15m buffer."""

    def __init__(
        self,
        system_audio_listener: Any = None,
        transcribe_fn: Callable[[np.ndarray, int], str] | None = None,
        on_caption_line: Callable[[str], None] | None = None,
        chunk_sec: float = 2.5,
        retention_sec: float = 900.0,
        cpu_threads: int = 4,
    ) -> None:
        self.system_audio_listener = system_audio_listener
        self._custom_transcribe_fn = transcribe_fn
        self.on_caption_line = on_caption_line
        self.chunk_sec = max(1.0, float(chunk_sec))
        self.retention_sec = float(retention_sec)
        self.cpu_threads = max(1, int(cpu_threads))

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._segments: deque[CaptionSegment] = deque()
        self._cpu_model: Any = None

    @property
    def is_running(self) -> bool:
        return self._running

    def add_segment(self, text: str, timestamp: float | None = None) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        now = float(timestamp if timestamp is not None else time.time())
        with self._lock:
            self._segments.append(CaptionSegment(timestamp=now, text=cleaned))
            self._prune_locked(now)
        if self.on_caption_line:
            try:
                self.on_caption_line(cleaned)
            except Exception:
                pass

    def _prune_locked(self, now: float) -> None:
        cutoff = now - self.retention_sec
        while self._segments and self._segments[0].timestamp < cutoff:
            self._segments.popleft()

    def recent_lines(self, limit: int = 2) -> list[str]:
        with self._lock:
            items = list(self._segments)[-limit:]
            return [s.text for s in items]

    def get_transcript(self, minutes: float = 15.0, now_ts: float | None = None) -> str:
        now = float(now_ts if now_ts is not None else time.time())
        cutoff = now - max(0.1, float(minutes)) * 60.0
        with self._lock:
            lines = [s.text for s in self._segments if s.timestamp >= cutoff]
        return "\n".join(lines).strip()

    def summarize_recent(
        self,
        minutes: float = 2.0,
        smart_router: Any = None,
        now_ts: float | None = None,
    ) -> str:
        transcript = self.get_transcript(minutes=minutes, now_ts=now_ts)
        if not transcript:
            return f"No live caption transcript captured in the last {minutes:g} minute(s)."
        if smart_router is not None and hasattr(smart_router, "summarize_text"):
            try:
                res = str(smart_router.summarize_text(transcript) or "").strip()
                if res:
                    return res
            except Exception:
                pass
        if smart_router is not None and hasattr(smart_router, "route"):
            try:
                r = smart_router.route(
                    f"Summarize these live audio captions concisely in bullet points:\n\n{transcript[:4000]}"
                )
                ans = str(getattr(r, "answer", "") or "").strip()
                if ans:
                    return ans
            except Exception:
                pass
        # Deterministic fallback summary
        lines = [ln.strip() for ln in transcript.splitlines() if ln.strip()]
        return "Live Captions Summary:\n" + "\n".join(f"- {ln}" for ln in lines[-8:])

    def _ensure_cpu_model(self):
        if self._cpu_model is not None:
            return self._cpu_model
        from vibes.voice.stt_local import load_whisper_model_offline_first

        self._cpu_model = load_whisper_model_offline_first(
            "base.en",
            device="cpu",
            compute_type="int8",
            cpu_threads=self.cpu_threads,
        )
        return self._cpu_model

    def _transcribe_chunk(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        if self._custom_transcribe_fn is not None:
            return self._custom_transcribe_fn(audio, sample_rate)
        model = self._ensure_cpu_model()
        segments, _ = model.transcribe(
            np.asarray(audio, dtype=np.float32),
            beam_size=1,
            language="en",
            vad_filter=True,
            condition_on_previous_text=False,
        )
        return " ".join(seg.text.strip() for seg in segments if seg.text).strip()

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        if self.system_audio_listener is not None and not getattr(self.system_audio_listener, "is_running", False):
            try:
                self.system_audio_listener.start()
            except Exception as exc:
                logger.warning("Failed to start SystemAudioListener for Live Captions: %s", exc)

        def _loop() -> None:
            while not self._stop_event.wait(self.chunk_sec):
                try:
                    if self.system_audio_listener is None:
                        continue
                    audio = self.system_audio_listener.get_recent_audio(seconds=self.chunk_sec)
                    if audio is None or audio.size < 4000:
                        continue
                    rms = float(np.sqrt(np.mean(audio ** 2)))
                    if rms < 0.005:
                        continue
                    text = self._transcribe_chunk(audio, 16000)
                    if text:
                        self.add_segment(text)
                except Exception as exc:
                    logger.debug("LiveCaptionEngine tick error: %s", exc)

        self._thread = threading.Thread(target=_loop, daemon=True, name="LiveCaptionEngine")
        self._thread.start()
        logger.info("LiveCaptionEngine started (0-VRAM CPU base.en).")

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        logger.info("LiveCaptionEngine stopped.")

