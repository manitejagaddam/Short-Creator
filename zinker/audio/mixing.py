"""Prepare voice levels and make room for narration in the backing track."""

import numpy as np

from core.audio.levels import normalize_active_speech_rms
from core.shared.media_qa import SAMPLE_RATE


def _normalize_active_speech_rms(
    speech: np.ndarray,
    target_rms: float = 0.180,
    max_peak: float = 0.84,
) -> np.ndarray:
    return normalize_active_speech_rms(speech, target_rms, max_peak)


def _shape_stereo_bgm_pocket(music_buf: np.ndarray) -> np.ndarray:
    """Carve a clean mid-band vocal pocket out of stereo BGM so dialogue stands crisp on mobile speakers."""
    if len(music_buf) == 0:
        return music_buf
    raw_in = np.ascontiguousarray(music_buf, dtype=np.float32).tobytes()
    af = "highpass=f=75,equalizer=f=1100:t=q:w=0.8:g=-3.5,lowpass=f=8500"
    try:
        import subprocess

        res = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "f32le",
                "-ac",
                "2",
                "-ar",
                str(SAMPLE_RATE),
                "-i",
                "pipe:0",
                "-af",
                af,
                "-f",
                "f32le",
                "-acodec",
                "pcm_f32le",
                "-ac",
                "2",
                "-ar",
                str(SAMPLE_RATE),
                "pipe:1",
            ],
            input=raw_in,
            capture_output=True,
            check=True,
        )
        if res.stdout:
            out = np.frombuffer(res.stdout, dtype=np.float32).reshape(-1, 2).copy()
            if len(out) >= len(music_buf):
                return out[: len(music_buf)]
            padded = np.zeros_like(music_buf)
            padded[: len(out)] = out
            return padded
    except Exception:
        pass
    return music_buf


def _duck_gain_curve(
    voice_mono: np.ndarray,
    *,
    base: float = 0.46,
    depth: float = 0.32,
    hop_sec: float = 0.01,
    window_sec: float = 0.04,
    lookahead_sec: float = 0.08,
    attack_sec: float = 0.025,
    release_sec: float = 0.19,
) -> np.ndarray:
    """Music gain under the voice: cumsum moving-average level, lookahead, fast attack and slow release.

    Replaces the old O(N*K) `np.convolve` with a 7938-sample kernel (symmetric ~0.18s ramps both ways).
    Runs at a 100 Hz control rate (cumsum for the level, a tiny loop for the attack/release smoother) and is
    linearly interpolated back to the sample rate.
    """
    n = len(voice_mono)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    hop = max(1, int(hop_sec * SAMPLE_RATE))
    half = max(1, int(window_sec * SAMPLE_RATE) // 2)
    cs = np.concatenate(([0.0], np.cumsum(np.abs(voice_mono), dtype=np.float64)))
    idx = np.arange(0, n, hop)
    lo = np.clip(idx - half, 0, n)
    hi = np.clip(idx + half, 0, n)
    level = (cs[hi] - cs[lo]) / np.maximum(1, hi - lo)
    activity = np.clip((level - 0.012) / 0.025, 0.0, 1.0)
    la = int(round(lookahead_sec / hop_sec))
    if la > 0 and len(activity) > la:
        activity = np.concatenate((activity[la:], np.zeros(la)))
    a_att = 1.0 - np.exp(-hop_sec / max(1e-3, attack_sec))
    a_rel = 1.0 - np.exp(-hop_sec / max(1e-3, release_sec))
    smoothed = np.empty_like(activity)
    s = 0.0
    for k, a in enumerate(activity):
        s += (a_att if a > s else a_rel) * (a - s)
        smoothed[k] = s
    gain_ctrl = base - depth * smoothed
    gain = np.interp(np.arange(n), idx, gain_ctrl)
    return gain.astype(np.float32)
