"""Build a rolling inventory of original narrations from the private season plan."""

import re
from io import BytesIO

from PIL import Image

from zinker.story_voice import VOICE
from core.shared.ai_quota import workload
from core.shared.cloudflare_flux import DEFAULT_FLUX2_MODEL, call_cloudflare_flux_image
from core.shared.web_search import is_unsafe_visual_prompt
from zinker.manga.render import render
from zinker.manga.voice import voice


def validate(story):
    lines = story["lines"]
    if not story["title"].strip() or not isinstance(lines, list) or len(lines) != 8:
        raise ValueError("Expected a title and eight panels")
    if len(set(lines)) != 8 or not 68 <= len(" ".join(lines).split()) <= 130:
        raise ValueError("Repetition or length issue")
    if any(
        not line.strip()
        or '"' in line
        or ":" in line
        or is_unsafe_visual_prompt(
            re.sub(r"\b(first|second|back|front) row\b", r"\1 bench", line, flags=re.I)
        )
        for line in lines
    ):
        raise ValueError("Unsafe panel or dialogue")
    return story


def read_story(vault, n):
    if n <= 14:
        return vault.read("opening.json")[n - 1]
    return vault.read(f"e{n:03}/script.json")


def write_story(vault, season, n, client):
    import json

    old = read_story(vault, n)
    if old:
        return validate(old)
    prev = read_story(vault, n - 1)
    request = dict(
        cast=season["cast"],
        previous=prev,
        episode=n,
        beat=season["outline"][n - 1],
        next_beat=season["outline"][n : n + 1],
    )
    story, _ = client.generate_json(
        json.dumps(request),
        system_prompt=(
            f"{VOICE}\n"
            "Write original English school comedy for The Last Bench Genius. Return JSON with title and lines only. "
            "lines is an array of exactly eight short strings, one visible event per illustrated panel, "
            "85-110 words total. One third-person storyteller. No dialogue, quotes, names, brands, violence, "
            "headings or stage directions. A specific oddity in the opening, escalation through a choice, "
            "a quiet reaction, a surprising visual payoff in line eight. Follow the beat, preserve continuity "
            "and leave the next episode untouched. Make each episode funny on its own."
        ),
        expect_type=dict,
        max_tokens=1400,
        timeout=100,
    )
    if not story:
        raise RuntimeError("Writer unavailable")
    validate(story)
    vault.put(f"e{n:03}/script.json", story)
    return story


@workload("series")
def replenish(vault, season, done, client):
    # Fill at most two missing future stories per invocation within spare text quota.
    filled = 0
    for n in range(max(15, done + 1), min(len(season["outline"]), done + 14) + 1):
        if not read_story(vault, n):
            write_story(vault, season, n, client)
            filled += 1
            if filled == 2:
                break


def illustrate(cfg, season, story, i, reference):
    line = story["lines"][i]
    who = ", ".join(
        f"{k}: {v}"
        for k, v in season["cast"].items()
        if k == "boy"
        or k in line.lower()
        or (k == "robot" and "machine" in line.lower())
    )
    shot = [
        "wide establishing shot",
        "over the shoulder",
        "close up on the clue",
        "dynamic medium shot",
        "low angle",
        "dramatic perspective",
        "extreme facial reaction",
        "punchline detail",
    ][i]
    prompt = (
        f"One full-colour portrait manga panel. {shot}. Draw this moment only: {line} {season['look']}. "
        f"Cast guide: {who}. Show only people and props required by this beat. "
        "Crisp navy linework, cel shading, expressive faces, teal shadows, golden rim light. "
        "Match the reference character design, wardrobe and palette. Centre the action, "
        "keep faces and important clues inside the middle 75 percent, with quiet lower space for video subtitles. "
        "Full bleed single scene. No dialogue balloons, printed captions, logos, grids or borders."
        + (f" For pronouns only, previous event (do not draw): {story['lines'][i - 1]}" if i else "")
    )
    data = call_cloudflare_flux_image(
        account_id=cfg.setting("CLOUDFLARE_ACCOUNT_ID"),
        api_token=cfg.setting("CLOUDFLARE_API_TOKEN"),
        model=DEFAULT_FLUX2_MODEL,
        prompt=prompt,
        width=768,
        height=1344,
        steps=4,
        ref_image_path=reference,
        max_retries=1,
        timeout=75,
    )
    if not data:
        raise RuntimeError("Panel deferred. Completed artwork is in Supabase")
    with Image.open(BytesIO(data)) as img:
        if img.width >= img.height:
            raise ValueError("Expected portrait artwork")
        buf = BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=85)
        return buf.getvalue()


def materialize(vault, runner, season, n, story, folder):
    key = f"e{n:03}/"
    video = folder / "short.mp4"
    ready = vault.get(key + "short.mp4")
    if ready:
        video.write_bytes(ready)
        return video
    references = {}
    for kind, j in (("boy", 4), ("teacher", 1), ("robot", 7)):
        references[kind] = folder / (kind + ".png")
        references[kind].write_bytes(vault.get(f"e001/p{j}.png"))
    files = []
    for i in range(8):
        name = key + f"p{i}.jpg"
        data = vault.get(name)
        if not data:
            line = story["lines"][i].lower()
            kind = (
                "teacher"
                if "teacher" in line
                else "robot"
                if "robot" in line or "machine" in line
                else "boy"
            )
            data = illustrate(runner.cfg, season, story, i, references[kind])
            vault.put(name, data)
        path = folder / f"p{i}.jpg"
        path.write_bytes(data)
        files.append(path)
    track = vault.get(key + "voice.mp3")
    times = vault.read(key + "times.json")
    if not track or not times:
        track, times = voice(story["lines"])
        vault.put(key + "voice.mp3", track, replace=True)
        vault.put(key + "times.json", times, replace=True)
    audio = folder / "voice.mp3"
    audio.write_bytes(track)
    render(n, story["lines"], files, audio, times, video)
    vault.put(key + "short.mp4", video.read_bytes())
    return video
