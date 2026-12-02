"""Studio-grade pure-NumPy microphone conditioning and Whisper hallucination filtering."""

from __future__ import annotations

import math
import re

import numpy as np

_HALLUCINATION_PHRASES: set[str] = {
    "thank you",
    "thank you very much",
    "thanks for watching",
    "thanks for listening",
    "you",
    "bye",
    "bye bye",
    "subtitles by",
    "amara.org",
    "mbc",
    "...",
}


def high_pass_filter(samples: np.ndarray, cutoff_hz: float = 85.0, sample_rate: int = 16000) -> np.ndarray:
    """First-order IIR high-pass filter to strip laptop fan rumble and desk bumps."""
    x = np.asarray(samples, dtype=np.float32)
    if x.size < 2 or cutoff_hz <= 0:
        return x
    rc = 1.0 / (2.0 * math.pi * cutoff_hz)
    dt = 1.0 / float(sample_rate)
    alpha = float(rc / (rc + dt))
    y = np.empty_like(x)
    y[0] = 0.0
    prev_y = 0.0
    prev_x = float(x[0])
    for i in range(1, x.size):
        cur_x = float(x[i])
        prev_y = alpha * (prev_y + cur_x - prev_x)
        y[i] = prev_y
        prev_x = cur_x
    return y


def soft_limit(samples: np.ndarray, ceiling: float = 0.95) -> np.ndarray:
    """Soft-knee peak limiter preventing digital clipping."""
    x = np.asarray(samples, dtype=np.float32)
    if x.size == 0:
        return x
    return (np.tanh(x / ceiling) * ceiling).astype(np.float32)


def condition_mic_audio(
    audio: np.ndarray,
    sample_rate: int = 16000,
    target_rms: float = 0.08,
    pad_ms: float = 150.0,
) -> np.ndarray:
    """Apply DC removal, 85Hz high-pass, RMS auto-gain + soft limit, and 150ms padding."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return x

    # 1. Remove DC offset
    x = x - float(np.mean(x))

    # 2. High-pass (~85 Hz)
    x = high_pass_filter(x, cutoff_hz=85.0, sample_rate=sample_rate)

    # 3. Auto-gain normalization (don't amplify near-silence)
    rms = float(np.sqrt(np.mean(x * x)))
    if rms > 0.003:
        gain = min(8.0, target_rms / rms)
        x = x * gain
        x = soft_limit(x, ceiling=0.95)

    # 4. Prepend/append 150ms clean low-noise padding
    pad_samples = max(0, int(sample_rate * (pad_ms / 1000.0)))
    if pad_samples > 0:
        pad = np.zeros(pad_samples, dtype=np.float32)
        x = np.concatenate([pad, x, pad])

    return x.astype(np.float32)


def voiced_frame_ratio(
    audio: np.ndarray,
    sample_rate: int = 16000,
    frame_ms: int = 30,
    rms_thresh: float = 0.012,
) -> float:
    """Fraction of 30ms frames exceeding rms_thresh."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    frame_len = max(1, int(sample_rate * (frame_ms / 1000.0)))
    n_frames = x.size // frame_len
    if n_frames <= 0:
        rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
        return 1.0 if rms >= rms_thresh else 0.0
    trimmed = x[: n_frames * frame_len].reshape(n_frames, frame_len)
    frame_rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    return float(np.mean(frame_rms >= rms_thresh))


def is_whisper_hallucination(
    text: str,
    audio: np.ndarray,
    sample_rate: int = 16000,
    min_rms: float = 0.015,
    min_voiced_ratio: float = 0.12,
) -> bool:
    """Detect common Whisper silence hallucinations when audio energy is low."""
    clean = re.sub(r"[^\w\s.]", "", (text or "").strip().lower()).strip(" .!?")
    if not clean:
        return True

    words = clean.split()
    is_repeated_single = len(words) >= 2 and len(set(words)) == 1
    is_known_phantom = clean in _HALLUCINATION_PHRASES or clean.startswith("subtitles by")
    if not (is_known_phantom or is_repeated_single):
        return False

    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
    v_ratio = voiced_frame_ratio(x, sample_rate=sample_rate)
    return rms < min_rms or v_ratio < min_voiced_ratio

