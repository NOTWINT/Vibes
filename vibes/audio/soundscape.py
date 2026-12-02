"""Procedural persona-tuned micro-SFX telemetry soundscapes via pure NumPy + sounddevice."""

from __future__ import annotations

import logging
import threading

import numpy as np
import sounddevice as sd

logger = logging.getLogger("vibes.audio.soundscape")

SAMPLE_RATE = 24000

_PALETTES: dict[str, tuple[float, float]] = {
    "karen": (660.0, 990.0),      # warm crystalline fifth
    "homecoming": (660.0, 990.0),
    "jarvis": (523.25, 783.99),   # refined glass bell C5-G5
    "edith": (880.0, 1320.0),     # crisp tactical radar
    "homie": (440.0, 587.33),     # muted synth click-fifth
    "minimal": (587.33, 880.0),
}

_EVENT_PATTERNS: dict[str, list[tuple[float, float, float]]] = {
    # (freq_multiplier, duration_sec, gain)
    "target_lock": [(1.0, 0.055, 0.7), (1.35, 0.075, 0.9)],
    "scanner_sweep": [(0.8, 0.09, 0.6), (1.2, 0.09, 0.7), (1.6, 0.11, 0.5)],
    "workshop_enter": [(0.75, 0.07, 0.6), (1.0, 0.08, 0.8), (1.5, 0.12, 0.9)],
    "workshop_exit": [(1.5, 0.07, 0.7), (1.0, 0.08, 0.6), (0.75, 0.10, 0.5)],
    "evolution_learned": [(1.0, 0.06, 0.7), (1.25, 0.06, 0.8), (1.5, 0.11, 0.9)],
    "process_done": [(1.0, 0.08, 0.8), (1.5, 0.14, 0.9)],
    "instant_kill": [(1.2, 0.06, 0.9), (0.65, 0.12, 0.9)],
}


def generate_soundscape_waveform(
    event: str,
    persona: str = "karen",
    volume: float = 0.20,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Generate a subtle procedural NumPy float32 waveform for a telemetry event."""
    f_base, f_hi = _PALETTES.get(persona.lower(), _PALETTES["karen"])
    steps = _EVENT_PATTERNS.get(event, _EVENT_PATTERNS["target_lock"])
    segments: list[np.ndarray] = []

    for mult, dur, gain in steps:
        n = max(1, int(sample_rate * dur))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        env = np.exp(-t * (18.0 / max(0.04, dur))).astype(np.float32)
        # Smooth 4ms attack to eliminate clicks
        attack_n = min(n, int(sample_rate * 0.004))
        if attack_n > 1:
            env[:attack_n] *= np.linspace(0.0, 1.0, attack_n, dtype=np.float32)

        f1 = f_base * mult
        f2 = f_hi * mult
        if persona.lower() == "homie":
            wave = 0.65 * np.sin(2.0 * np.pi * f1 * t) + 0.35 * np.tanh(2.0 * np.sin(2.0 * np.pi * f2 * t))
        else:
            wave = 0.70 * np.sin(2.0 * np.pi * f1 * t) + 0.30 * np.sin(2.0 * np.pi * f2 * t)
        segments.append((wave * env * gain * volume).astype(np.float32))

    return np.concatenate(segments) if segments else np.zeros(0, dtype=np.float32)


class SoundscapeEngine:
    """Plays procedural persona telemetry micro-SFX."""

    def __init__(self, enabled: bool = True, volume: float = 0.20) -> None:
        self.enabled = enabled
        self.volume = volume

    def play(self, event: str, persona: str = "karen") -> None:
        if not self.enabled:
            return
        wave = generate_soundscape_waveform(event, persona=persona, volume=self.volume)
        if wave.size == 0:
            return

        def _worker() -> None:
            try:
                sd.play(wave, samplerate=SAMPLE_RATE, blocking=True)
            except Exception as exc:
                logger.debug("Soundscape playback skipped: %s", exc)

        threading.Thread(target=_worker, daemon=True, name="VibesSoundscape").start()

