import math
import re

from script_creator.agents.web_researcher import safe
from script_creator.channels import tiny_genius, zinker
from script_creator.config import TINY

TELUGU_RE = re.compile(r"[\u0c00-\u0c7f]")
DIACRITIC_LATIN_RE = re.compile(r"[\u00c0-\u024f]")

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
    "narration",
    "on_screen_text",
    "delivery",
    "camera_motion",
    "transition",
    "duration_hint",
    "pause_after_sec",
    "image_prompt",
}


def _clamp_pause(raw_pause, lo, hi):
    if raw_pause is None:
        pause = lo
    elif type(raw_pause) in (int, float):
        pause = float(raw_pause)
    else:
        raise ValueError("pause_after_sec must be a non-negative number")
    if not math.isfinite(pause) or pause < 0:
        raise ValueError("pause_after_sec must be a non-negative number")
    return round(max(lo, min(hi, pause)), 2)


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

    total_words = 0

    for i, sc in enumerate(rows, 1):
        if not isinstance(sc, dict):
            raise ValueError(f"Scene {i} must be a JSON object")
        sc["id"] = i
        if not safe(sc["narration"]):
            raise ValueError("Unsafe or missing narration")
        if tiny:
            narration = sc["narration"].strip()
            subtitle = sc["subtitle_tenglish"]
            if (
                not TELUGU_RE.search(narration)
                or not isinstance(subtitle, str)
                or not subtitle.strip()
            ):
                raise ValueError("Missing Telugu or romanized subtitles")
            if narration[-1] not in ".?!":
                raise ValueError(f"Scene {i}: narration must end with '.', '?' or '!'")
            subtitle = subtitle.strip()
            if TELUGU_RE.search(subtitle):
                raise ValueError(
                    "Romanized subtitles must not contain Telugu characters"
                )
            if subtitle != subtitle.lower() or DIACRITIC_LATIN_RE.search(subtitle):
                raise ValueError(
                    "Romanized subtitles must be lowercase plain Roman Telugu without diacritics"
                )
            if abs(len(subtitle.split()) - len(narration.split())) > 2:
                raise ValueError("Match Tenglish subtitles to the spoken words")
            vp = sc.get("visual_prompt")
            if not isinstance(vp, str) or not vp.strip():
                raise ValueError(f"Scene {i}: 'visual_prompt' must be a non-empty string")
            vp_words = len(vp.split())
            if not (
                tiny_genius.MIN_IMAGE_PROMPT_WORDS
                <= vp_words
                <= tiny_genius.MAX_IMAGE_PROMPT_WORDS
            ):
                raise ValueError(
                    f"Scene {i}: visual_prompt must contain "
                    f"{tiny_genius.MIN_IMAGE_PROMPT_WORDS}-{tiny_genius.MAX_IMAGE_PROMPT_WORDS} words"
                )
            if len(vp.strip()) > tiny_genius.MAX_IMAGE_PROMPT_CHARS:
                raise ValueError(
                    f"Scene {i}: visual_prompt exceeds {tiny_genius.MAX_IMAGE_PROMPT_CHARS} characters"
                )
            sc["pause_after_sec"] = _clamp_pause(
                sc.get("pause_after_sec"),
                tiny_genius.MIN_PAUSE_SEC,
                tiny_genius.MAX_PAUSE_SEC,
            )
            total_words += len(narration.split())
        else:
            missing = ZINKER_SCENE_REQUIRED - set(sc.keys())
            if missing:
                raise ValueError(
                    f"Scene {i} missing fields: {', '.join(sorted(missing))}"
                )
            speaker = sc.setdefault("speaker", "Narrator")
            if not isinstance(speaker, str) or speaker not in zinker.VALID_SPEAKERS:
                raise ValueError(f"Scene {i}: invalid speaker ID '{speaker}'")
            for field in ZINKER_TEXT_FIELDS:
                val = sc[field]
                if not isinstance(val, str) or not val.strip():
                    raise ValueError(f"Scene {i}: '{field}' must be a non-empty string")
            narration = sc["narration"].strip()
            if narration[-1] not in ".?!":
                raise ValueError(f"Scene {i}: narration must end with '.', '?' or '!'")
            for sentence in re.split(r"[.!?]+", narration):
                if (
                    sentence.strip()
                    and zinker.count_words(sentence) > zinker.MAX_SENTENCE_WORDS
                ):
                    raise ValueError(
                        f"Scene {i}: sentence exceeds {zinker.MAX_SENTENCE_WORDS} words"
                    )
            ip = sc["image_prompt"].strip()
            ip_words = zinker.count_words(ip)
            if not (
                zinker.MIN_IMAGE_PROMPT_WORDS
                <= ip_words
                <= zinker.MAX_IMAGE_PROMPT_WORDS
            ):
                raise ValueError(
                    f"Scene {i}: image_prompt must contain "
                    f"{zinker.MIN_IMAGE_PROMPT_WORDS}-{zinker.MAX_IMAGE_PROMPT_WORDS} words"
                )
            if len(ip) > zinker.MAX_IMAGE_PROMPT_CHARS:
                raise ValueError(
                    f"Scene {i}: image_prompt exceeds {zinker.MAX_IMAGE_PROMPT_CHARS} characters"
                )
            caption = sc["on_screen_text"]
            if (
                not isinstance(caption, str)
                or zinker.count_words(caption) > zinker.MAX_CAPTION_WORDS
                or len(caption.strip()) > zinker.MAX_CAPTION_CHARS
            ):
                raise ValueError(
                    f"Scene {i}: caption exceeds {zinker.MAX_CAPTION_WORDS} words "
                    f"or {zinker.MAX_CAPTION_CHARS} characters"
                )
            dur = sc["duration_hint"]
            if (
                type(dur) not in (int, float)
                or not math.isfinite(dur)
                or not zinker.MIN_DURATION_HINT <= dur <= zinker.MAX_DURATION_HINT
            ):
                raise ValueError(
                    f"Scene {i}: duration_hint must be between "
                    f"{zinker.MIN_DURATION_HINT:.1f} and {zinker.MAX_DURATION_HINT:.1f} seconds"
                )
            sc["pause_after_sec"] = _clamp_pause(
                sc.get("pause_after_sec"),
                zinker.MIN_PAUSE_SEC,
                zinker.MAX_PAUSE_SEC,
            )
            total_words += zinker.count_words(narration)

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
        if not zinker.MIN_WORDS <= total_words <= zinker.MAX_WORDS:
            raise ValueError(f"Wrong word count: {total_words}")
