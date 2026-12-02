"""Synthesized micro audio cues played non-blockingly via sounddevice."""

from __future__ import annotations

import logging
import threading

import numpy as np
import sounddevice as sd

logger = logging.getLogger("vibes.audio.cues")

CUE_SAMPLE_RATE = 24000


def synthesize_chirp(
    freq_start: float,
    freq_end: float,
    duration_ms: float,
    volume: float = 0.25,
    sample_rate: int = CUE_SAMPLE_RATE,
) -> np.ndarray:
    """Synthesize a smooth sine chirp with raised-cosine fade-in/out envelope."""
    n_samples = max(1, int(sample_rate * duration_ms / 1000.0))
    t = np.linspace(0.0, duration_ms / 1000.0, n_samples, endpoint=False, dtype=np.float32)
    freqs = np.linspace(freq_start, freq_end, n_samples, dtype=np.float32)
    phase = 2.0 * np.pi * np.cumsum(freqs) / float(sample_rate)
    wave = np.sin(phase).astype(np.float32)

    # Smooth fade in/out (20% of duration) to avoid clicks
    fade_len = max(1, n_samples // 5)
    env = np.ones(n_samples, dtype=np.float32)
    env[:fade_len] = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
    env[-fade_len:] = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)

    amp = max(0.0, min(1.0, float(volume))) * 0.35
    return (wave * env * amp).astype(np.float32)


class AudioCuePlayer:
    """Plays short, non-blocking audio cues for PTT start, stop, and error."""

    def __init__(self, enabled: bool = True, volume: float = 0.25) -> None:
        self.enabled = enabled
        self.volume = volume

    def play_start(self) -> None:
        if not self.enabled or self.volume <= 0.0:
            return
        buf = synthesize_chirp(520.0, 780.0, duration_ms=40.0, volume=self.volume)
        self._play_async(buf)

    def play_stop(self) -> None:
        if not self.enabled or self.volume <= 0.0:
            return
        buf = synthesize_chirp(700.0, 460.0, duration_ms=35.0, volume=self.volume)
        self._play_async(buf)

    def play_error(self) -> None:
        if not self.enabled or self.volume <= 0.0:
            return
        buf = synthesize_chirp(240.0, 150.0, duration_ms=60.0, volume=self.volume)
        self._play_async(buf)

    def play_timer_done(self) -> None:
        if not self.enabled or self.volume <= 0.0:
            return
        n1 = synthesize_chirp(523.25, 523.25, duration_ms=90.0, volume=self.volume)
        n2 = synthesize_chirp(659.25, 659.25, duration_ms=90.0, volume=self.volume)
        n3 = synthesize_chirp(783.99, 783.99, duration_ms=160.0, volume=self.volume)
        gap = np.zeros(int(CUE_SAMPLE_RATE * 0.03), dtype=np.float32)
        buf = np.concatenate([n1, gap, n2, gap, n3])
        self._play_async(buf)

    @staticmethod
    def _play_async(buf: np.ndarray) -> None:
        def _worker() -> None:
            try:
                sd.play(buf, samplerate=CUE_SAMPLE_RATE, blocking=False)
            except Exception as exc:
                logger.debug("Audio cue playback skipped: %s", exc)

        threading.Thread(target=_worker, daemon=True).start()

