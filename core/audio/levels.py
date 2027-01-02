"""Shared speech normalization with channel-specific levels supplied by callers."""

import numpy as np


def normalize_active_speech_rms(
    speech: np.ndarray,
    target_rms: float,
    max_peak: float,
) -> np.ndarray:
    """Scale active speech regions consistently so TTS voices stay upfront regardless of transient peaks."""
    if len(speech) == 0:
        return speech
    out = np.asarray(speech, dtype=np.float32).copy()
    active = out[np.abs(out) > 0.015]
    if active.size < 64:
        active = out
    rms = float(np.sqrt(np.mean(active**2))) if active.size else 0.0
    if rms > 1e-5:
        out *= target_rms / rms
    peak = float(np.max(np.abs(out)))
    if peak > max_peak:
        excess = np.maximum(0.0, np.abs(out) - max_peak)
        capped = max_peak + 0.06 * np.tanh(excess / 0.12)
        out = np.where(np.abs(out) > max_peak, np.sign(out) * capped, out)
        p2 = float(np.max(np.abs(out)))
        if p2 > 0.94:
            out *= 0.94 / p2
    return out.astype(np.float32)
