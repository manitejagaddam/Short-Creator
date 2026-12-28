"""One English narrator and word-aligned captions."""

import asyncio
import re
import hashlib
import math
import subprocess
from pathlib import Path
from core.audio.resilience import retry_voice, decode_speech
from core.monitoring.stages import timed


async def narrate(lines, name="en-IN-PrabhatNeural"):
    import edge_tts

    audio = bytearray()
    words = []
    speaker = edge_tts.Communicate(
        " ".join(lines), name, rate="-4%", boundary="WordBoundary"
    )
    async for chunk in speaker.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
        elif chunk["type"] == "WordBoundary":
            words.append([chunk["offset"] / 1e7, chunk["text"]])
    if not words or not audio:
        raise RuntimeError("Incomplete narration")
    weights = [len(re.findall("[a-z0-9]", line.lower())) for line in lines]
    total = sum(weights)
    boundaries = [0.0]
    chars = 0
    for timestamp, word in words:
        if len(boundaries) < len(lines) and chars >= sum(weights[: len(boundaries)]):
            boundaries.append(timestamp)
        chars += len(re.findall("[a-z0-9]", word.lower()))
    if len(boundaries) != len(lines) or abs(chars - total) > max(5, total * 0.03):
        raise ValueError("Narration did not align to script")
    return bytes(audio), boundaries


def validate_track(track, times, lines):
    duration = len(decode_speech(track, " ".join(lines))) / 48000
    if (
        not isinstance(times, list)
        or len(times) != len(lines)
        or not times
        or times[0] != 0
        or not all(math.isfinite(t) for t in times)
        or any(b <= a for a, b in zip(times, times[1:]))
        or times[-1] + max(0.15, len(lines[-1].split()) / 7) > duration
    ):
        raise ValueError("Invalid panel timing")
    return track, times


def gemini_lines(lines, vault, key, cfg, folder):
    # Use the quota-enforced TTS client. Preserve individual clips across failures.
    from zinker.audio_engine import _synthesize_gemini_tts

    api_key = cfg.setting("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Narration deferred: no fallback key")
    pcm = bytearray()
    times = []
    for index, line in enumerate(lines):
        digest = hashlib.sha256(line.encode()).hexdigest()[:20]
        name = f"{key}voice_{index}_{digest}.mp3"
        clip = vault.get(name)
        if clip:
            try:
                decoded = decode_speech(clip, line)
            except (ValueError, subprocess.CalledProcessError):
                clip = None
        if not clip:
            path = Path(folder) / f"clip_{index}.mp3"
            _synthesize_gemini_tts(line, path, api_key, lang="en-IN", channel_cfg=cfg)
            clip = path.read_bytes()
            decoded = decode_speech(clip, line)
            vault.put(name, clip, replace=True)
        times.append(len(pcm) / 48000)
        pcm.extend(decoded)
    audio = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=bytes(pcm),
        capture_output=True,
        check=True,
        timeout=40,
    ).stdout
    return validate_track(audio, times, lines)


@timed("voice")
def voice(lines, *, vault=None, key=None, cfg=None, folder=None):
    def attempt(name):
        audio, times = asyncio.run(asyncio.wait_for(narrate(lines, name), timeout=65))
        return validate_track(audio, times, lines)

    fallback = None
    if vault is not None and cfg is not None:

        def fallback():
            return gemini_lines(lines, vault, key, cfg, folder)

    return retry_voice(attempt, "en-IN-PrabhatNeural", fallback=fallback)
