"""Prepare voice levels and make room for narration in the backing track."""

import logging
import subprocess

import numpy as np

from core.audio.levels import normalize_active_speech_rms
from core.shared.media_qa import SAMPLE_RATE


def _trim_start_samples(samples: np.ndarray, threshold: float = 0.008, pre_pad_sec: float = 0.04) -> int:
    """Leading samples removed by `trim_silence` (mirrors its formula) so word timings can be re-based."""
    idx = np.where(np.abs(samples) > threshold)[0]
    if len(idx) == 0:
        return 0
    return max(0, int(idx[0]) - int(pre_pad_sec * SAMPLE_RATE))


def _apply_voice_clarity_eq(voice_mono: np.ndarray, *, long_form: bool = False) -> np.ndarray:
    """Apply broadcast vocal presence EQ, boxiness cleanup, smooth compression & safety limiting."""
    if len(voice_mono) == 0:
        return voice_mono
    raw_in = np.ascontiguousarray(voice_mono, dtype=np.float32).tobytes()
    af = (
        "highpass=f=90,"
        "equalizer=f=245:t=q:w=1.2:g=-2.6,"
        "equalizer=f=2750:t=q:w=1.1:g=2.6,"
        "equalizer=f=6200:t=q:w=1.0:g=1.6,"
        "acompressor=threshold=-18dB:ratio=3.0:attack=8:release=110:makeup=1.5,"
        "alimiter=limit=0.89:attack=3:release=50"
    )
    if long_form:
        af = af.replace("f=2750:t=q:w=1.1:g=2.6", "f=3200:t=q:w=1.1:g=3")
    try:
        res = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "f32le",
                "-ac",
                "1",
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
                "1",
                "-ar",
                str(SAMPLE_RATE),
                "pipe:1",
            ],
            input=raw_in,
            capture_output=True,
            check=True,
        )
        if res.stdout:
            out = np.frombuffer(res.stdout, dtype=np.float32).copy()
            if len(out) >= len(voice_mono):
                return out[: len(voice_mono)]
            padded = np.zeros_like(voice_mono)
            padded[: len(out)] = out
            return padded
    except Exception as exc:
        logging.getLogger("tinygenius.episode_generator").warning(
            "Voice clarity EQ ffmpeg filter failed (%s); falling back to raw speech.", exc
        )
    return voice_mono


def _normalize_active_speech_rms(
    speech: np.ndarray,
    target_rms: float = 0.185,
    max_peak: float = 0.86,
) -> np.ndarray:
    return normalize_active_speech_rms(speech, target_rms, max_peak)


def _shape_bgm_vocal_pocket(music_buf: np.ndarray) -> np.ndarray:
    """Carve a clean mid-band vocal pocket in stereo BGM so narrator consonants never compete with music."""
    if len(music_buf) == 0:
        return music_buf
    raw_in = np.ascontiguousarray(music_buf, dtype=np.float32).tobytes()
    af = "highpass=f=75,equalizer=f=1100:t=q:w=0.8:g=-3.5,lowpass=f=8500"
    try:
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
    except Exception as exc:
        logging.getLogger("tinygenius.episode_generator").warning(
            "BGM vocal pocket ffmpeg filter failed (%s); falling back to unshaped BGM.", exc
        )
    return music_buf
