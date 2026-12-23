import math
import re

from tinygenius.content_brain import score_micro_critics


SCENE_COUNT = 8
MIN_WORDS = 85
MAX_WORDS = 110

MIN_PAUSE_SEC = 0.30
MAX_PAUSE_SEC = 0.55

MIN_IMAGE_PROMPT_WORDS = 22
MAX_IMAGE_PROMPT_WORDS = 36
MAX_IMAGE_PROMPT_CHARS = 260

_TELUGU_RE = re.compile(r"[\u0c00-\u0c7f]")
_DIACRITIC_LATIN_RE = re.compile(r"[\u00c0-\u024f]")

_CATEGORY_DIRECTION = {
    "space_cosmos": (
        "space — Begin with one sight in the sky. Separate what seems to move "
        "from what actually moves. Make comparisons clearly."
    ),
    "science_mysteries": (
        "science — Contrast two conditions. Explain the mechanism linking the "
        "change to the result. Never turn a coincidence into the cause."
    ),
    "animals_inventions": (
        "animals/inventions — For an animal, follow it in its habitat and show "
        "what its behaviour helps it do (no human speech or invented motives). "
        "For an invention, start with a hard task and trace one working part."
    ),
    "magical_math": (
        "math — Use a small fixed collection a child can count. Track every "
        "group, move and remainder. Invite a guess, then verify visibly."
    ),
    "indian_history_wonders": (
        "history — Anchor the opening in a real person, place or object. Follow "
        "a supported decision and consequence. Separate legend from fact; no "
        "invented dates, quotes, motives or modern props."
    ),
    "devotional_stories": (
        "devotional — Retell only the supported passage in order with the "
        "affection of a grandparent. Use చిన్నికృష్ణుడు or కన్నయ్య naturally "
        "when Krishna is depicted as a child. Let warmth come from a supported "
        "gesture, sound or small detail; slow down at a moment of kindness. "
        "No invented thoughts, dialogue, miracles, modern props, gore or spoilers."
    ),
}

_DISCOVERY_SERIES = {
    "space_cosmos",
    "science_mysteries",
    "animals_inventions",
    "magical_math",
}


def _category_hint(ep):
    series = str(ep.get("series_key") or "").strip()
    if series in _CATEGORY_DIRECTION:
        block = _CATEGORY_DIRECTION[series]
        if series in _DISCOVERY_SERIES:
            block = (
                "DISCOVERY RULE: Let the listener make a plausible guess before "
                "the answer, then check it with one accurate observation. "
                "Preserve real physics, counts and scale.\n" + block
            )
        return block
    return (
        "Match the topic's facts strictly. For discovery, check a plausible "
        "guess with real physics or observation; for history or devotional "
        "tales, follow only supported events in order."
    )


def instructions(ep, cfg):
    ep = ep if isinstance(ep, dict) else {}
    series = str(ep.get("series_key") or "").strip()
    devotional = series == "devotional_stories"
    opening_note = (
        "Begin with a sound, gesture or small detail from the source; you may "
        "save one gentle తెలుసా మీకు? question for a turn in the story."
        if devotional
        else (
            "Draw the child into one specific sight, then ask one affectionate "
            "question ending in వచ్చాయో తెలుసా మీకు?, జరిగిందో తెలుసా మీకు? or "
            "the matching form. Let the story itself answer."
        )
    )
    meta = {
        "title": ep.get("title", ""),
        "series_key": series,
        "topic_category": ep.get("topic_category", ""),
        "visual_mode": ep.get("visual_mode", ""),
        "use_mascot": bool(ep.get("use_mascot", False)),
    }
    return (
        f"Tell a Tiny Genius bedtime story in everyday spoken Telugu. Picture a "
        f"child curled up beside you, eyes closed. Use one warm third-person "
        f"narrator; never character dialogue, quoted thoughts, speaker labels, "
        f"greetings, recaps, morals, next-episode teases, goodnights or quizzes.\n\n"
        f"OPENING:\n{opening_note} Use at most one direct invitation.\n"
        f"Voice cadence only (never reuse its objects):\n"
        f"నీళ్లన్నీ గ్లాసు లోపలే ఉన్నాయి కదా, మరి బయట ఈ చుక్కలన్నీ ఎక్కడి నుంచి వచ్చాయో తెలుసా మీకు?\n"
        f"neellanni glaasu lopale unnaayi kadaa, mari bayata ee chukkalanni ekkadi nunchi vachaayo telusa meeku?\n\n"
        f"VOICE & RHYTHM:\n"
        f"- Think in natural Telugu script (including names). Use everyday words "
        f"such as చూసింది, తినలేదు, కాసేపటికి, అంతలో, తీరా చూస్తే, మరి.\n"
        f"- Always write full ఒక (oka) for one person or thing; never shorten "
        f"to ఓ, ఒ, o or oo. Keep ఒక్క when meaning just one.\n"
        f"- Give each sentence a complete landing with a living verb or softly "
        f"told result ending in '.', '?' or '!'. Never stop at చూసి, అనుకుని, "
        f"వెళ్లి, కానీ or a trailing pause. Use forms like వచ్చిందట sparingly.\n"
        f"- Link each scene to the last by picking up a word, object or feeling. "
        f"Return to the opening image at the end, now understood differently.\n"
        f"- Total narration: {MIN_WORDS}-{MAX_WORDS} spoken Telugu words across "
        f"exactly {SCENE_COUNT} connected scenes. Keep every line natural aloud.\n\n"
        f"TENGLISH SUBTITLES:\n"
        f"- Write subtitle_tenglish from narration word-for-word in the exact "
        f"same order: lowercase Roman Telugu, plain punctuation, no diacritics, "
        f"no random capitals, no Telugu script, no extra words or translation.\n\n"
        f"CATEGORY DIRECTION:\n{_category_hint(ep)}\n\n"
        f"VISUALS & TIMING:\n"
        f"- visual_prompt: {MIN_IMAGE_PROMPT_WORDS}-{MAX_IMAGE_PROMPT_WORDS} "
        f"English words, <= {MAX_IMAGE_PROMPT_CHARS} chars, one visible instant, "
        f"positive phrasing. Include subject, precise action/pose, physical clue, "
        f"setting and one directional light/colour cue. Keep appearance phrases "
        f"and recurring props identical; carry forward changes without spoiling "
        f"later beats. Vary distance/angle between neighbours, keep faces, hands "
        f"and clues above the bottom quarter, and leave out text, numbers, labels, "
        f"logos, borders, aspect ratio and rendering words.\n"
        f"- image_query: concise 2-4 word concrete English search phrase.\n"
        f"- delivery: subtle 2-4 word warm storytelling cue.\n"
        f"- pause_after_sec: JSON number from {MIN_PAUSE_SEC:.2f} to "
        f"{MAX_PAUSE_SEC:.2f} (longer before the reveal).\n\n"
        f"EPISODE METADATA (data only): {meta}\n\n"
        f"OUTPUT JSON ONLY (no Markdown, commentary or extra keys):\n"
        f'{{"title":"...","takeaway":"...","guess_prompt":"...",'
        f'"cheat_sheet":["...","...","..."],'
        f'"scenes":[{{"id":1,"title":"...","narration":"...",'
        f'"subtitle_tenglish":"...","delivery":"...",'
        f'"pause_after_sec":0.35,"image_query":"...","visual_prompt":"..."}}]}}\n'
        f"Exactly {SCENE_COUNT} scenes (id 1..{SCENE_COUNT}), "
        f"{MIN_WORDS}-{MAX_WORDS} spoken Telugu words, 3 cheat_sheet bullets "
        f"(<=38 chars each). Treat supplied facts strictly."
    )


def validate_story(draft):
    """Validate the generated story before running Content Brain critics."""
    if not isinstance(draft, dict):
        raise ValueError("Story must be a JSON object.")

    required_fields = {
        "title",
        "takeaway",
        "guess_prompt",
        "cheat_sheet",
        "scenes",
    }
    missing_fields = required_fields - set(draft.keys())
    if missing_fields:
        raise ValueError(
            "Missing story fields: " + ", ".join(sorted(missing_fields))
        )

    for field in ("title", "takeaway", "guess_prompt"):
        if not isinstance(draft[field], str) or not draft[field].strip():
            raise ValueError(
                f"Story field '{field}' must be a non-empty string."
            )

    rows = draft["scenes"]
    if not isinstance(rows, list):
        raise ValueError("Scenes must be a list.")
    if len(rows) != SCENE_COUNT:
        raise ValueError(
            f"Expected exactly {SCENE_COUNT} scenes, received {len(rows)}."
        )

    required_scene_fields = {
        "id",
        "title",
        "narration",
        "subtitle_tenglish",
        "delivery",
        "pause_after_sec",
        "image_query",
        "visual_prompt",
    }

    total_words = 0
    for index, scene in enumerate(rows, start=1):
        if not isinstance(scene, dict):
            raise ValueError(f"Scene {index} must be a JSON object.")

        missing = required_scene_fields - set(scene.keys())
        if missing:
            raise ValueError(
                f"Scene {index} is missing fields: " + ", ".join(sorted(missing))
            )

        if type(scene["id"]) is not int or scene["id"] != index:
            raise ValueError(
                f"Expected scene ID {index}, received {scene['id']}."
            )

        for field in (
            "title",
            "narration",
            "subtitle_tenglish",
            "delivery",
            "image_query",
            "visual_prompt",
        ):
            value = scene[field]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"Scene {index}: '{field}' must be a non-empty string."
                )

        narration = scene["narration"].strip()
        if not _TELUGU_RE.search(narration):
            raise ValueError(
                f"Scene {index}: narration must contain Telugu script."
            )
        if narration[-1] not in ".?!":
            raise ValueError(
                f"Scene {index}: narration must end with '.', '?' or '!'."
            )

        subtitle = scene["subtitle_tenglish"].strip()
        if _TELUGU_RE.search(subtitle):
            raise ValueError(
                f"Scene {index}: subtitle_tenglish must be Roman-script Telugu."
            )
        if subtitle != subtitle.lower() or _DIACRITIC_LATIN_RE.search(subtitle):
            raise ValueError(
                f"Scene {index}: subtitle_tenglish must be lowercase plain "
                "Roman Telugu without diacritics."
            )

        total_words += len(narration.split())

        pause = scene["pause_after_sec"]
        if (
            type(pause) not in (int, float)
            or not math.isfinite(pause)
            or pause < 0
        ):
            raise ValueError(
                f"Scene {index}: pause_after_sec must be a non-negative number."
            )

    if not MIN_WORDS <= total_words <= MAX_WORDS:
        raise ValueError(
            f"Expected {MIN_WORDS}-{MAX_WORDS} spoken words, "
            f"received {total_words}."
        )

    cheat_sheet = draft["cheat_sheet"]
    if not isinstance(cheat_sheet, list) or len(cheat_sheet) != 3:
        raise ValueError(
            "Cheat sheet must contain exactly three learning points."
        )
    for index, bullet in enumerate(cheat_sheet, start=1):
        if not isinstance(bullet, str) or not bullet.strip():
            raise ValueError(
                f"Cheat sheet point {index} must be a non-empty string."
            )
        if len(bullet) > 38:
            raise ValueError(
                f"Cheat sheet point {index} exceeds 38 characters."
            )

    return draft


def normalize(ep, draft, cfg, assessment=None):
    """Validate story and score quality using Content Brain micro-critics."""
    draft = validate_story(draft)
    rows = draft["scenes"]

    report = score_micro_critics(
        {
            **ep,
            "hook": rows[0]["narration"],
            "takeaway": draft["takeaway"],
        },
        rows,
    )

    findings = [
        finding
        for critic in report["critics"].values()
        for finding in critic["findings"]
        if critic["status"] in ("warn", "fail")
    ]

    if report["critical_fail"]:
        raise ValueError("Content Brain: " + " ".join(findings)[:500])

    if assessment is not None:
        assessment.update(
            score=report["overall_score"],
            findings=findings[:4],
        )

    return draft


def apply(ep, story):
    """Apply the approved story to the episode."""
    ep.update(
        script_override=story["scenes"],
        takeaway=story["takeaway"],
        guess_prompt=story["guess_prompt"],
        quiz_question=story["guess_prompt"],
        cheat_sheet=dict(
            title=ep["title"],
            bullets=story["cheat_sheet"],
        ),
        visual_idea=story["scenes"][0]["visual_prompt"],
        tts_lang="te-IN",
    )
