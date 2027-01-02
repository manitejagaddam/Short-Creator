"""Bounded speech retries with fresh streams for every attempt."""

import logging
import subprocess
import time

from core.monitoring.events import record

log = logging.getLogger(__name__)


def alternate(voice):
    choices = {
        "te-IN": ("te-IN-ShrutiNeural", "te-IN-MohanNeural"),
        "en-IN": ("en-IN-PrabhatNeural", "en-IN-NeerjaNeural"),
        "en-US": ("en-US-ChristopherNeural", "en-US-JennyNeural"),
        "en-GB": ("en-GB-RyanNeural", "en-GB-SoniaNeural"),
    }
    return next((v for v in choices.get(voice[:5], ()) if v != voice), None)


def retry_voice(synthesize, preferred, *, attempts=3, fallback=None, lock_voice=False):
    voices = [preferred] * max(1, min(attempts, 3))
    other = None if lock_voice else alternate(preferred)
    if other:
        voices.append(other)
    for index, voice in enumerate(voices):
        if index:
            record("speech_retries")
            if voice == preferred:
                time.sleep((5, 15)[index - 1])
        try:
            return synthesize(voice)
        except Exception as exc:
            record("speech_failures")
            log.warning("Speech attempt %d failed (%s)", index + 1, type(exc).__name__)
            if index == len(voices) - 1 and fallback is None:
                raise
    return fallback()


def decode_speech(data, text):
    """Require decodable, non-silent speech with a plausible spoken duration."""
    import numpy as np

    if not data:
        raise ValueError("Empty speech")
    pcm = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-i",
            "pipe:0",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        input=data,
        capture_output=True,
        check=True,
        timeout=40,
    ).stdout
    duration = len(pcm) / 48000
    if duration < max(0.15, len(text.split()) / 7) or not np.any(
        np.abs(np.frombuffer(pcm, dtype="<i2").astype(np.int32)) > 100
    ):
        raise ValueError("Silent or truncated speech")
    return pcm
