"""One English narrator and word-aligned captions."""

import asyncio
import re


async def narrate(lines):
    import edge_tts

    audio = bytearray()
    words = []
    speaker = edge_tts.Communicate(
        " ".join(lines), "en-IN-PrabhatNeural", rate="-4%", boundary="WordBoundary"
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


def voice(lines):
    return asyncio.run(narrate(lines))
