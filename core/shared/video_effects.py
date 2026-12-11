"""Shared zero-dependency OpenCV visual effects used across Shorts renderers."""

from __future__ import annotations

import cv2
import numpy as np


def apply_opening_hook_burst(
    frame_bgr: np.ndarray,
    t: float,
    burst_sec: float = 0.30,
    max_zoom: float = 0.055,
    contrast_boost: float = 0.07,
) -> np.ndarray:
    """Apply a subtle punch-in zoom and contrast pop across t in [0.0, burst_sec].

    At Frame 0 (t=0.0), the frame gets a ~5.5% center zoom and gentle contrast lift so
    vertical feed autoplay and thumb_offset=0 covers open with immediate visual energy,
    easing smoothly back to 1.0x by `burst_sec`.
    """
    if frame_bgr is None or burst_sec <= 0.0 or t < 0.0 or t >= burst_sec:
        return frame_bgr

    h, w = frame_bgr.shape[:2]
    if h < 16 or w < 16:
        return frame_bgr

    progress = max(0.0, min(1.0, float(t) / float(burst_sec)))
    strength = (1.0 - progress) ** 1.6
    zoom = 1.0 + max(0.0, float(max_zoom)) * strength

    out = frame_bgr
    if zoom > 1.001:
        crop_w = max(8, int(round(w / zoom)))
        crop_h = max(8, int(round(h / zoom)))
        x0 = max(0, (w - crop_w) // 2)
        y0 = max(0, (h - crop_h) // 2)
        roi = frame_bgr[y0 : y0 + crop_h, x0 : x0 + crop_w]
        out = cv2.resize(roi, (w, h), interpolation=cv2.INTER_LINEAR)

    alpha = 1.0 + max(0.0, float(contrast_boost)) * strength
    beta = 4.0 * strength
    if alpha > 1.001 or beta > 0.1:
        out = cv2.convertScaleAbs(out, alpha=alpha, beta=beta)
    return out
