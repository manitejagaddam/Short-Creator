import math
import re
from script_creator.agents.web_researcher import safe
from script_creator.channels import tiny_genius, zinker
from script_creator.config import TINY

TELUGU_RE = re.compile(r"[\u0c00-\u0c7f]")
ZINKER_TEXT_FIELDS = (
    "name",
    "narration",
    "delivery",
    "camera_motion",
    "transition",
    "image_prompt",
)
ZINKER_SCENE_REQUIRED = {
    "id",
    "name",
    "speaker",
    "narration",
    "on_screen_text",
    "delivery",
    "camera_motion",
    "transition",
    "duration_hint",
    "pause_after_sec",
    "image_prompt",
}


def validate(channel, draft):
    if not isinstance(draft, dict):
        raise ValueError("Story must be a JSON object")
    rows = draft["scenes"]
    tiny = channel == TINY
    expected_count = (
        range(tiny_genius.SCENE_COUNT, tiny_genius.SCENE_COUNT + 1)
        if tiny
        else range(zinker.MIN_SCENES, zinker.MAX_SCENES + 1)
    )
    if not isinstance(rows, list) or len(rows) not in expected_count:
        raise ValueError("Wrong scene count")

    if not tiny:
        for field in ("title", "hook", "hook_framework"):
            val = draft.get(field)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"Missing or empty story field: {field}")
        for field in ("comment_cta", "end_card_text"):
            if not isinstance(draft.get(field), str):
                raise ValueError(f"Story field '{field}' must be a string")

    speakers = set()
    short_lines = 0
    total_words = 0

    for i, sc in enumerate(rows, 1):
        if not isinstance(sc, dict):
            raise ValueError(f"Scene {i} must be a JSON object")
        sc["id"] = i
        if not safe(sc["narration"]):
            raise ValueError("Unsafe or missing narration")
        if tiny:
            narration = sc["narration"]
            subtitle = sc["subtitle_tenglish"]
            if (
                not TELUGU_RE.search(narration)
                or not isinstance(subtitle, str)
                or not subtitle.strip()
            ):
                raise ValueError("Missing Telugu or romanized subtitles")
            if TELUGU_RE.search(subtitle):
                raise ValueError(
                    "Romanized subtitles must not contain Telugu characters"
                )
            if abs(len(subtitle.split()) - len(narration.split())) > 2:
                raise ValueError("Match Tenglish subtitles to the spoken words")
            raw_pause = sc.get("pause_after_sec")
            pause = float(0.1 if raw_pause is None else raw_pause)
            if not math.isfinite(pause) or pause < 0:
                raise ValueError("pause_after_sec must be a non-negative number")
            # Keep shorts pacing tight while staying non-negative for tiny_genius.validate_story.
            sc["pause_after_sec"] = min(0.65, pause)
            total_words += len(narration.split())
        else:
            missing = ZINKER_SCENE_REQUIRED - set(sc.keys())
            if missing:
                raise ValueError(
                    f"Scene {i} missing fields: {', '.join(sorted(missing))}"
                )
            speaker = sc["speaker"]
            if not isinstance(speaker, str) or speaker not in zinker.VALID_SPEAKERS:
                raise ValueError(f"Scene {i}: invalid speaker ID '{speaker}'")
            speakers.add(speaker)
            for field in ZINKER_TEXT_FIELDS:
                val = sc[field]
                if not isinstance(val, str) or not val.strip():
                    raise ValueError(f"Scene {i}: '{field}' must be a non-empty string")
            if zinker.count_words(sc["image_prompt"]) < zinker.MIN_IMAGE_PROMPT_WORDS:
                raise ValueError(
                    f"Scene {i}: image_prompt must contain at least "
                    f"{zinker.MIN_IMAGE_PROMPT_WORDS} words"
                )
            caption = sc["on_screen_text"]
            if (
                not isinstance(caption, str)
                or zinker.count_words(caption) > zinker.MAX_CAPTION_WORDS
            ):
                raise ValueError(
                    f"Scene {i}: caption exceeds {zinker.MAX_CAPTION_WORDS} words"
                )
            dur = sc["duration_hint"]
            if type(dur) not in (int, float) or not math.isfinite(dur) or not 1.8 <= dur <= 2.6:
                raise ValueError(
                    f"Scene {i}: duration_hint must be between 1.8 and 2.6 seconds"
                )
            pause = sc["pause_after_sec"]
            if type(pause) not in (int, float) or not math.isfinite(pause) or pause < 0:
                raise ValueError(
                    f"Scene {i}: pause_after_sec must be a non-negative number"
                )
            spoken = zinker.count_words(sc["narration"].strip())
            total_words += spoken
            if 2 <= spoken <= 5:
                short_lines += 1

    if tiny:
        if not tiny_genius.MIN_WORDS <= total_words <= tiny_genius.MAX_WORDS:
            raise ValueError(f"Wrong word count: {total_words}")
        if (
            not isinstance(draft.get("guess_prompt"), str)
            or not draft["guess_prompt"].strip()
            or not isinstance(draft.get("cheat_sheet"), list)
            or len(draft["cheat_sheet"]) != 3
            or not all(
                isinstance(x, str) and 4 <= len(x.strip()) <= 38
                for x in draft["cheat_sheet"]
            )
        ):
            raise ValueError(
                "Need a prediction question and three concise summary bullets"
            )
    else:
        if len(speakers) < 2:
            raise ValueError("Story must contain at least two distinct speakers")
        if not zinker.MIN_WORDS <= total_words <= zinker.MAX_WORDS:
            raise ValueError(f"Wrong word count: {total_words}")
        if short_lines < 2:
            raise ValueError(
                "Story must contain at least two short spoken lines of 2-5 words"
            )
