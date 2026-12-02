"""Acoustic Mood Sensor: pure-NumPy vocal energy/rate/silence mood classifier."""

from __future__ import annotations

from collections import deque
from datetime import datetime

import numpy as np


class MoodSensor:
    """Classifies speaker mood ('energetic', 'focused', 'tired', 'frustrated') from mic audio."""

    def __init__(self) -> None:
        self._history: deque[str] = deque(maxlen=4)

    @property
    def last_mood(self) -> str:
        return self._history[-1] if self._history else "focused"

    def should_soften_banter(self) -> bool:
        """Return True when tired or frustrated is detected consistently (>=2 of last 3)."""
        recent = list(self._history)[-3:]
        return sum(1 for m in recent if m in ("tired", "frustrated")) >= 2

    def analyze_audio(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        hour: int | None = None,
    ) -> str:
        x = np.asarray(audio, dtype=np.float32).reshape(-1)
        if x.size < 400:
            return "focused"

        cur_hour = datetime.now().hour if hour is None else int(hour)
        is_late_night = cur_hour >= 23 or cur_hour < 5

        frame_len = max(1, int(sample_rate * 0.03))
        n_frames = x.size // frame_len
        if n_frames > 0:
            frames = x[: n_frames * frame_len].reshape(n_frames, frame_len)
            frame_rms = np.sqrt(np.mean(frames * frames, axis=1))
            rms_mean = float(np.mean(frame_rms))
            rms_std = float(np.std(frame_rms))
            silence_ratio = float(np.mean(frame_rms < 0.008))
        else:
            rms_mean = float(np.sqrt(np.mean(x * x)))
            rms_std = 0.0
            silence_ratio = 0.0

        # Zero-crossing rate proxy for speaking speed / vocal tension
        zcr = float(np.mean(np.abs(np.diff(np.signbit(x)))))

        if (is_late_night and rms_mean < 0.05) or (rms_mean < 0.025 and silence_ratio >= 0.45):
            mood = "tired"
        elif rms_std >= 0.08 and rms_mean >= 0.12 and zcr >= 0.14:
            mood = "frustrated"
        elif rms_mean >= 0.08 and silence_ratio < 0.30:
            mood = "energetic"
        else:
            mood = "focused"

        self._history.append(mood)
        return mood

