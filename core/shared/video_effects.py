"""Shared zero-dependency OpenCV visual effects used across Shorts renderers.

Includes:
  - `apply_opening_hook_burst`: Frame-0 zoom punch-in & contrast pop across t in [0.0, 0.30s].
  - `draw_living_motion_overlays`: Safe, theme-aware OpenCV animated vector/particle
    overlays (shooting stars, orbital glints, glowing embers, comic speed lines,
    curiosity '?' badge, and cut-entry micro-pulse) that turn still illustrations into
    living, GIF-like vertical reels at $0 cost and zero extra image tokens.
"""

from __future__ import annotations

import math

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

    out = frame_bgr.copy()
    if zoom > 1.001:
        crop_w = max(8, int(round(w / zoom)))
        crop_h = max(8, int(round(h / zoom)))
        x0 = max(0, (w - crop_w) // 2)
        y0 = max(0, (h - crop_h) // 2)
        roi = out[y0 : y0 + crop_h, x0 : x0 + crop_w]
        out = cv2.resize(roi, (w, h), interpolation=cv2.INTER_LINEAR)

    alpha = 1.0 + max(0.0, float(contrast_boost)) * strength
    beta = 4.0 * strength
    if alpha > 1.001 or beta > 0.1:
        out = cv2.convertScaleAbs(out, alpha=alpha, beta=beta)
    return out


def _blend_patch_add_safe(
    frame_bgr: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    draw_fn,
    alpha: float,
) -> None:
    """Blend primitives drawn on a compact ROI crop to keep per-frame CPU overhead minimal."""
    if alpha <= 0.01:
        return
    h, w = frame_bgr.shape[:2]
    rx0, ry0 = max(0, x0), max(0, y0)
    rx1, ry1 = min(w, x1), min(h, y1)
    if rx1 <= rx0 or ry1 <= ry0:
        return
    roi = frame_bgr[ry0:ry1, rx0:rx1]
    patch = roi.copy()
    draw_fn(patch, rx0, ry0)
    cv2.addWeighted(patch, min(1.0, alpha), roi, max(0.0, 1.0 - alpha), 0, dst=roi)


def _draw_four_point_glint(
    frame_bgr: np.ndarray,
    cx: int,
    cy: int,
    arm: int,
    color_bgr: tuple[int, int, int],
    alpha: float,
) -> None:
    if arm < 3 or alpha <= 0.02:
        return
    pad = arm + 4

    def _paint(patch: np.ndarray, ox: int, oy: int) -> None:
        lx, ly = cx - ox, cy - oy
        cv2.line(patch, (lx - arm, ly), (lx + arm, ly), color_bgr, 2, lineType=cv2.LINE_AA)
        cv2.line(patch, (lx, ly - arm), (lx, ly + arm), color_bgr, 2, lineType=cv2.LINE_AA)
        diag = max(2, arm // 2)
        cv2.line(patch, (lx - diag, ly - diag), (lx + diag, ly + diag), (255, 255, 255), 1, lineType=cv2.LINE_AA)
        cv2.line(patch, (lx - diag, ly + diag), (lx + diag, ly - diag), (255, 255, 255), 1, lineType=cv2.LINE_AA)
        cv2.circle(patch, (lx, ly), max(2, arm // 4), (255, 255, 255), -1, lineType=cv2.LINE_AA)

    _blend_patch_add_safe(frame_bgr, cx - pad, cy - pad, cx + pad, cy + pad, _paint, alpha)


def _draw_curiosity_badge(frame_bgr: np.ndarray, t: float) -> None:
    """Floating glowing '?' curiosity cue in upper-right safe margin during opening hook."""
    h, w = frame_bgr.shape[:2]
    cx = int(w * 0.87)
    cy = int(285 + 10.0 * math.sin(t * 4.5))
    pulse = 1.0 + 0.08 * math.sin(t * 6.0)
    radius = int(round(40 * pulse))
    fade = min(1.0, t / 0.18) * min(1.0, max(0.0, (3.2 - t) / 0.35))
    if fade <= 0.02:
        return

    def _paint(patch: np.ndarray, ox: int, oy: int) -> None:
        lx, ly = cx - ox, cy - oy
        cv2.circle(patch, (lx, ly), radius + 6, (90, 210, 255), 2, lineType=cv2.LINE_AA)
        cv2.circle(patch, (lx, ly), radius, (24, 34, 68), -1, lineType=cv2.LINE_AA)
        cv2.circle(patch, (lx, ly), radius, (110, 225, 255), 3, lineType=cv2.LINE_AA)
        cv2.putText(
            patch,
            "?",
            (lx - 15, ly + 17),
            cv2.FONT_HERSHEY_DUPLEX,
            1.45,
            (130, 240, 255),
            4,
            lineType=cv2.LINE_AA,
        )

    pad = radius + 12
    _blend_patch_add_safe(frame_bgr, cx - pad, cy - pad, cx + pad, cy + pad, _paint, 0.82 * fade)


def _draw_cut_speed_lines(frame_bgr: np.ndarray, scene_age: float, color_bgr: tuple[int, int, int], alpha_peak: float) -> None:
    """Crisp inward corner speed lines during the first 0.28s after a scene cut."""
    if scene_age < 0.0 or scene_age >= 0.28:
        return
    h, w = frame_bgr.shape[:2]
    fade = (1.0 - scene_age / 0.28) ** 1.3
    alpha = alpha_peak * fade
    cx, cy = w // 2, int(h * 0.48)
    angles_deg = (-158, -142, -38, -22, 18, 34, 146, 162)
    r_outer = int(w * 0.62)
    r_inner = int(w * 0.42 + 28 * (1.0 - fade))

    for deg in angles_deg:
        rad = math.radians(deg)
        x1 = int(cx + r_outer * math.cos(rad))
        y1 = int(cy + r_outer * math.sin(rad))
        x2 = int(cx + r_inner * math.cos(rad))
        y2 = int(cy + r_inner * math.sin(rad))
        # Clamp inside safe vertical corridor (avoid top pill and bottom caption area)
        if y1 < 200 or y2 < 200 or y1 > int(h * 0.62) or y2 > int(h * 0.62):
            continue
        x0, rx1 = min(x1, x2) - 4, max(x1, x2) + 4
        y0, ry1 = min(y1, y2) - 4, max(y1, y2) + 4

        def _line_paint(patch: np.ndarray, ox: int, oy: int, ax=x1, ay=y1, bx=x2, by=y2) -> None:
            cv2.line(patch, (ax - ox, ay - oy), (bx - ox, by - oy), color_bgr, 3, lineType=cv2.LINE_AA)

        _blend_patch_add_safe(frame_bgr, x0, y0, rx1, ry1, _line_paint, alpha)


def draw_living_motion_overlays(
    frame_bgr: np.ndarray,
    t: float,
    *,
    scene_id: int = 1,
    scene_age: float = 0.0,
    series_key: str = "",
    style: str = "tiny_genius",
    in_place: bool = False,
) -> np.ndarray:
    """Add smooth animated vector/particle overlays & subtle cut bounce over rendered frames.

    Operates safely inside outer sky/side margins (y=210..1150) so captions and header
    watermarks stay sharp and unobstructed.
    """
    if frame_bgr is None:
        return frame_bgr

    h, w = frame_bgr.shape[:2]
    out = frame_bgr if in_place else frame_bgr.copy()

    # 1. Cut-entry micro-bounce zoom (adds snappy reel cut momentum on scenes 2..N)
    if scene_id > 1 and 0.0 <= scene_age < 0.16 and t >= 0.30:
        u = scene_age / 0.16
        cut_zoom = 1.0 + 0.024 * math.sin(u * math.pi)
        if cut_zoom > 1.002:
            cw = max(8, int(round(w / cut_zoom)))
            ch = max(8, int(round(h / cut_zoom)))
            x0 = (w - cw) // 2
            y0 = (h - ch) // 2
            out = cv2.resize(out[y0 : y0 + ch, x0 : x0 + cw], (w, h), interpolation=cv2.INTER_LINEAR)

    low = f"{series_key} {style}".lower()

    if style == "zinker":
        # Light paper-safe speed lines on cuts + tiny animated reaction spark near right action edge
        _draw_cut_speed_lines(out, scene_age, (53, 107, 255), alpha_peak=0.36)
        if scene_id in (2, 3, 4) and 0.12 <= (scene_age % 1.8) <= 1.1:
            phase = (scene_age % 1.8) - 0.12
            fade = math.sin(min(1.0, phase / 0.98) * math.pi)
            sx = int(w * 0.11 + 8 * math.sin(t * 5.0))
            sy = int(h * 0.25 + 6 * math.cos(t * 4.0))

            def _spark_paint(patch: np.ndarray, ox: int, oy: int) -> None:
                lx, ly = sx - ox, sy - oy
                cv2.line(patch, (lx - 14, ly - 10), (lx, ly), (24, 19, 17), 4, lineType=cv2.LINE_AA)
                cv2.line(patch, (lx - 18, ly + 8), (lx - 2, ly + 10), (24, 19, 17), 4, lineType=cv2.LINE_AA)
                cv2.line(patch, (lx - 8, ly + 22), (lx + 4, ly + 14), (53, 107, 255), 4, lineType=cv2.LINE_AA)

            _blend_patch_add_safe(out, sx - 26, sy - 18, sx + 14, sy + 28, _spark_paint, 0.55 * fade)
        return out

    scale = h / 1920.0
    # Tiny Genius: curiosity hook badge during scene 1 + theme-matched living motion
    if scene_id == 1 and 0.15 <= t <= 3.2:
        _draw_curiosity_badge(out, t)

    _draw_cut_speed_lines(out, scene_age, (255, 220, 120), alpha_peak=0.28)

    if any(k in low for k in ("space", "cosmos", "science", "planet", "star")):
        # Diagonal shooting star gliding every 3.4s across upper starry corridor
        cycle = t % 3.4
        if cycle < 1.35:
            p = cycle / 1.35
            hx = int(w * (0.92 - 0.78 * p))
            hy = int((240 + 280 * p) * scale)
            tx = int(hx + 88 * scale)
            ty = int(hy - 48 * scale)
            fade = math.sin(p * math.pi)

            def _comet(patch: np.ndarray, ox: int, oy: int) -> None:
                cv2.line(patch, (tx - ox, ty - oy), (hx - ox, hy - oy), (255, 225, 130), 3, lineType=cv2.LINE_AA)
                cv2.circle(patch, (hx - ox, hy - oy), 5, (255, 255, 255), -1, lineType=cv2.LINE_AA)

            _blend_patch_add_safe(
                out,
                min(hx, tx) - 10,
                min(hy, ty) - 10,
                max(hx, tx) + 10,
                max(hy, ty) + 10,
                _comet,
                0.78 * fade,
            )

        # Pulsing star glints in upper/side sky
        glints = (
            (int(w * 0.13), 310, 14, 0.2),
            (int(w * 0.89), 470, 12, 1.7),
            (int(w * 0.16), 780, 10, 2.9),
        )
        for gx, gy, base_arm, ph in glints:
            tw = 0.5 + 0.5 * math.sin(t * 3.8 + ph)
            if tw > 0.25:
                _draw_four_point_glint(out, gx, int(gy * scale), int(base_arm * scale * (0.65 + 0.55 * tw)), (255, 232, 155), 0.72 * tw)

        # Subtle rotating orbital radar arc in upper-left margin on explainer beats
        rot = int((t * 48) % 360)
        ocx, ocy = int(w * 0.12), int(270 * scale)
        _blend_patch_add_safe(
            out,
            ocx - 36,
            ocy - 36,
            ocx + 36,
            ocy + 36,
            lambda p, ox, oy: cv2.ellipse(
                p, (ocx - ox, ocy - oy), (26, 26), 0, rot, rot + 210, (245, 200, 105), 2, cv2.LINE_AA
            ),
            0.35,
        )
    elif any(k in low for k in ("devotional", "indian", "god", "temple")):
        # Warm rising diya embers & soft saffron shimmer orbs
        for idx, (bx, phase_off, speed) in enumerate(((0.12, 0.0, 52.0), (0.88, 1.4, 46.0), (0.18, 2.6, 58.0), (0.84, 3.8, 44.0))):
            y_pos = int(scale * (1120 - ((t * speed + phase_off * 180) % 880)))
            x_pos = int(w * bx + 18 * math.sin(t * 1.8 + phase_off))
            tw = 0.45 + 0.55 * math.sin(t * 2.9 + phase_off)
            rad = round(scale * (5 + (idx % 2) * 2))
            _blend_patch_add_safe(
                out,
                x_pos - 14,
                y_pos - 14,
                x_pos + 14,
                y_pos + 14,
                lambda p, ox, oy, cx=x_pos, cy=y_pos, r=rad: (
                    cv2.circle(p, (cx - ox, cy - oy), r + 4, (90, 195, 255), -1, lineType=cv2.LINE_AA),
                    cv2.circle(p, (cx - ox, cy - oy), r, (185, 240, 255), -1, lineType=cv2.LINE_AA),
                ),
                0.52 * tw,
            )
    else:
        # Math / Invention / Animals: lively drifting wonder sparks + pulsing corner glints
        for gx, gy, base_arm, ph in ((int(w * 0.12), 340, 13, 0.5), (int(w * 0.89), 520, 12, 2.1)):
            tw = 0.5 + 0.5 * math.sin(t * 4.0 + ph)
            if tw > 0.25:
                _draw_four_point_glint(out, gx, int(gy * scale), int(base_arm * scale * (0.7 + 0.5 * tw)), (135, 235, 255), 0.68 * tw)

    return out
