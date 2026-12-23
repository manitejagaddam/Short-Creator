import math
import re

from zinker import story_engine as engine
from zinker.name_scrub import scrub_episode_overrides
from zinker.story_voice import MODE_DIRECTION


MIN_SCENES = 8
MAX_SCENES = 8

MIN_WORDS = 80
MAX_WORDS = 115

MIN_DURATION_HINT = 3.0
MAX_DURATION_HINT = 8.0
MIN_PAUSE_SEC = 0.30
MAX_PAUSE_SEC = 0.55
MAX_SENTENCE_WORDS = 23

MIN_IMAGE_PROMPT_WORDS = 22
MAX_IMAGE_PROMPT_WORDS = 36
MAX_IMAGE_PROMPT_CHARS = 260
MAX_CAPTION_WORDS = 3
MAX_CAPTION_CHARS = 18

VALID_SPEAKERS = {
    "Narrator",
}

_SPACE_HINT_RE = re.compile(
    r"\b(space|spaceship|spacecraft|rocket|astronaut|zero[- ]?gravity|orbit|moon|lunar|mars|planet|galaxy|alien|cosmos)\b",
    re.IGNORECASE,
)


def context(ep, cfg):
    return engine.build_generation_context(
        ep,
        ep["runtime_mode"],
        channel_cfg=cfg,
        allow_network_context=False,
    )


def _is_space_ep(ep):
    blob = " ".join(
        str(ep.get(k) or "")
        for k in ("title", "setting_hint", "genre", "hook_line", "problem")
    )
    return bool(_SPACE_HINT_RE.search(blob))


def instructions(ep, cfg):
    ep = ep if isinstance(ep, dict) else {}
    ctx = context(ep, cfg)
    mode = str(ep.get("runtime_mode") or "daily_short").strip()
    mode_note = MODE_DIRECTION.get(mode, MODE_DIRECTION["daily_short"])
    framework = ctx.get("hook_framework") or "cold_open"
    formula = (
        ctx.get("frameworks", {})
        .get(framework, {})
        .get("formula", "")
    )
    space_note = (
        "\nSPACE COMEDY: Keep the Indian student comedy inside a playful "
        "spacecraft, orbital classroom or space hostel with clear spherical "
        "bubble helmets and drifting everyday props tied to the gag."
        if _is_space_ep(ep)
        else ""
    )

    return (
        f"Tell a cosy English bedtime comedy story for Indian students and "
        f"families in exactly {MIN_SCENES} connected scenes. Use one warm "
        f"third-person narrator; picture a child tucked in beside you. No "
        f"character dialogue, first-person narration (I/we/my/our), quoted "
        f"speech, role labels, proper names, outfit words in speech, forced "
        f"slang, greetings, morals, recaps, spoken CTAs, goodnights or "
        f"next-episode teases.\n\n"
        f"VOICE & ARC:\n"
        f"- Open on one familiar slightly unusual detail, optionally with one "
        f"gentle invitation (Do you know why ...? / Have you ever wondered ...?). "
        f"Use at most one question; let events answer it.\n"
        f"- Silently pick the payoff first so its clue is visible at the start. "
        f"Keep one setting, one small problem and the same people throughout.\n"
        f"- Beats 1-2: odd choice and honest purpose, planting the clue. "
        f"3-4: first fix almost works, physical consequence forces next move. "
        f"5-6: clever adjustment and brief apparent success. "
        f"7: final piece of evidence, meaning left open. "
        f"8: return to the opening detail with a gentle surprise ending in '.'.\n"
        f"- Complete every thought before the pause (end with '.', '?' or '!'). "
        f"No fragments, trailing dots or repeated 'Then he' starts. Max "
        f"{MAX_SENTENCE_WORDS} words per sentence; {MIN_WORDS}-{MAX_WORDS} "
        f"spoken words total (aim 90-104). Audio-only must make full sense.\n\n"
        f"MODE:\n{mode_note}{space_note}\n\n"
        f"CAST & VISUALS (watercolor stickmen only):\n"
        f"- Keep visual identifiers out of narration. In image_prompt use exact "
        f"phrases for visible cast only: lead = orange scarf, calm friend = "
        f"round glasses, lively friend = green paper crown. Start every "
        f"prop-only image_prompt with 'Still life'.\n"
        f"- image_prompt: {MIN_IMAGE_PROMPT_WORDS}-{MAX_IMAGE_PROMPT_WORDS} "
        f"English words, <= {MAX_IMAGE_PROMPT_CHARS} chars, one visible instant, "
        f"positive phrasing: subject, precise action/pose, physical clue, "
        f"setting and one directional light/colour cue. Vary distance/angle "
        f"across neighbours, keep faces/hands/clues above the bottom quarter, "
        f"and exclude text, numbers, labels, logos, borders, aspect ratio and "
        f"rendering words.\n\n"
        f"TIMING & METADATA:\n"
        f"- speaker: always \"Narrator\" (nameless STORY voice).\n"
        f"- on_screen_text: 1-{MAX_CAPTION_WORDS} words, <= {MAX_CAPTION_CHARS} "
        f"chars, never spoiling the reveal.\n"
        f"- duration_hint: {MIN_DURATION_HINT:.1f}-{MAX_DURATION_HINT:.1f}s "
        f"matched to line length.\n"
        f"- pause_after_sec: {MIN_PAUSE_SEC:.2f}-{MAX_PAUSE_SEC:.2f}s (slightly "
        f"longer before payoff).\n"
        f"- camera_motion: {list(engine.VALID_CAMERA_MOTIONS)}. "
        f"transition: {list(engine.VALID_TRANSITIONS)}.\n"
        f"- Keep title short/specific without spoiling the turn. comment_cta "
        f"(one relevant question) and end_card_text (short callback) are non-spoken.\n\n"
        f"CONTEXT: runtime_mode={mode}; hook_framework={framework} ({formula}); "
        f"avoid recent openers={ctx.get('recent_openers', [])[-4:]}; "
        f"banned cliches={ctx.get('banned_cliches', [])[:12]}.\n\n"
        f"OUTPUT JSON ONLY (no Markdown, commentary or extra keys):\n"
        f'{{"title":"...","hook":"...","hook_framework":"{framework}",'
        f'"comment_cta":"...","end_card_text":"...",'
        f'"scenes":[{{"id":1,"name":"...","speaker":"Narrator","narration":"...",'
        f'"on_screen_text":"...","delivery":"softly curious",'
        f'"camera_motion":"zoom_punch_in","transition":"whip_pan",'
        f'"duration_hint":5.5,"pause_after_sec":0.35,"image_prompt":"..."}}]}}\n'
        f"Exactly {MIN_SCENES} scenes (id 1..{MAX_SCENES}), "
        f"{MIN_WORDS}-{MAX_WORDS} spoken English words, zero proper names."
    )


def count_words(value):
    """Count conversational words, including contractions."""
    return len(re.findall(r"\b[\w]+(?:['’\-][\w]+)*\b", value))


def validate_number(value, field, index):
    """Validate a finite, non-negative numeric field."""
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError(
            f"Scene {index}: '{field}' must be a finite, non-negative number."
        )


def validate_story(draft):
    """Validate structural requirements before running Zinker story engine."""
    if not isinstance(draft, dict):
        raise ValueError("Zinker story must be a JSON object.")

    required_fields = {
        "title",
        "hook",
        "hook_framework",
        "comment_cta",
        "end_card_text",
        "scenes",
    }
    missing_fields = required_fields - set(draft.keys())
    if missing_fields:
        raise ValueError(
            "Missing story fields: " + ", ".join(sorted(missing_fields))
        )

    for field in ("title", "hook", "hook_framework"):
        value = draft[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"Story field '{field}' must be a non-empty string."
            )

    for field in ("comment_cta", "end_card_text"):
        if not isinstance(draft[field], str):
            raise ValueError(f"Story field '{field}' must be a string.")

    scenes = draft["scenes"]
    if not isinstance(scenes, list):
        raise ValueError("Story scenes must be a list.")
    if not MIN_SCENES <= len(scenes) <= MAX_SCENES:
        raise ValueError(
            f"Expected {MIN_SCENES}-{MAX_SCENES} scenes, received {len(scenes)}."
        )

    required_scene_fields = {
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

    total_words = 0
    for index, scene in enumerate(scenes, start=1):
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

        speaker = scene.setdefault("speaker", "Narrator")
        if not isinstance(speaker, str) or speaker not in VALID_SPEAKERS:
            raise ValueError(f"Scene {index}: invalid speaker ID '{speaker}'.")

        for field in (
            "name",
            "narration",
            "delivery",
            "camera_motion",
            "transition",
            "image_prompt",
        ):
            value = scene[field]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"Scene {index}: '{field}' must be a non-empty string."
                )

        narration = scene["narration"].strip()
        if narration[-1] not in ".?!":
            raise ValueError(
                f"Scene {index}: narration must end with '.', '?' or '!'."
            )
        for sentence in re.split(r"[.!?]+", narration):
            if sentence.strip() and count_words(sentence) > MAX_SENTENCE_WORDS:
                raise ValueError(
                    f"Scene {index}: sentence exceeds {MAX_SENTENCE_WORDS} words."
                )

        total_words += count_words(narration)

        if count_words(scene["image_prompt"]) < MIN_IMAGE_PROMPT_WORDS:
            raise ValueError(
                f"Scene {index}: image_prompt must contain at least "
                f"{MIN_IMAGE_PROMPT_WORDS} words."
            )

        caption = scene["on_screen_text"]
        if not isinstance(caption, str):
            raise ValueError(f"Scene {index}: on_screen_text must be a string.")
        if count_words(caption) > MAX_CAPTION_WORDS:
            raise ValueError(
                f"Scene {index}: caption exceeds {MAX_CAPTION_WORDS} words."
            )
        if len(caption.strip()) > MAX_CAPTION_CHARS:
            raise ValueError(
                f"Scene {index}: caption exceeds {MAX_CAPTION_CHARS} characters."
            )

        validate_number(scene["duration_hint"], "duration_hint", index)
        if not MIN_DURATION_HINT <= scene["duration_hint"] <= MAX_DURATION_HINT:
            raise ValueError(
                f"Scene {index}: duration_hint must be between "
                f"{MIN_DURATION_HINT:.1f} and {MAX_DURATION_HINT:.1f} seconds."
            )

        validate_number(scene["pause_after_sec"], "pause_after_sec", index)

    if not MIN_WORDS <= total_words <= MAX_WORDS:
        raise ValueError(
            f"Expected {MIN_WORDS}-{MAX_WORDS} spoken words, "
            f"received {total_words}."
        )

    return draft


def normalize(ep, draft, cfg, assessment=None):
    """Validate draft, normalize via Zinker engine, and score quality."""
    ctx = context(ep, cfg)
    draft = validate_story(draft)

    story = engine._normalize_v2_story(draft, ep, ctx=ctx)
    report = engine.score_v2_script(story, ep, ctx=ctx)
    engine._assert_story_nameless(story)

    if not report["brand_safe"]:
        raise ValueError("Zinker critic: " + " ".join(report["findings"])[:500])

    if assessment is not None:
        assessment.update(
            score=report["overall_score"],
            findings=report["findings"][:4],
        )

    frameworks = ctx.get("frameworks") or {}
    current_fw = str(story.get("hook_framework") or "").strip()
    if current_fw and (
        current_fw in frameworks
        or (not frameworks and current_fw not in {"other", "general", "direct_statement"})
    ):
        story["hook_framework"] = current_fw
    else:
        story["hook_framework"] = (
            ctx.get("hook_framework")
            or ep.get("sunday_target_hook")
            or "cold_open"
        )

    validate_story(story)
    return story


def apply(ep, story):
    """Apply the approved comedy script to the episode."""
    ep.update(
        story_override=story,
        hook_framework=story["hook_framework"],
        hook_line=story["hook"],
        lesson=story.get("lesson", ""),
        comment_cta=story["comment_cta"],
        end_card_text=story["end_card_text"],
        problem=story["hook"],
        escalation=[scene["narration"] for scene in story["scenes"][1:-1]],
        twist=story["scenes"][-1]["narration"],
        next_tease="",
    )
    scrub_episode_overrides(ep)
