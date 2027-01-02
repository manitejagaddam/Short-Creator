from script_creator.channels import tiny_genius, zinker
from script_creator.config import TINY

# Sized to keep total (input + max_tokens) safely inside both
# Groq 8,000 TPM and Gemini 10,000 TPM ceilings while giving generous
# headroom above an 8-scene JSON bedtime story response.
WRITER_TOKEN_BUDGET = 3500

TINY_STORY_FIELDS = (
    "title",
    "takeaway",
    "guess_prompt",
    "cheat_sheet",
    "scenes",
)

TINY_SCENE_FIELDS = (
    "id",
    "title",
    "narration",
    "subtitle_tenglish",
    "delivery",
    "pause_after_sec",
    "image_query",
    "visual_prompt",
)


def adapter(channel):
    return tiny_genius if channel == TINY else zinker


def _writer_craft_instructions(cfg, ep, topic):
    """Concise bedtime storytelling craft layered over channel.instructions."""
    tiny = cfg.slug == TINY
    if tiny:
        channel_block = (
            f"TINY GENIUS BEDTIME CRAFT ({tiny_genius.SCENE_COUNT} scenes exact, "
            f"{tiny_genius.MIN_WORDS}-{tiny_genius.MAX_WORDS} spoken Telugu words):\n"
            f"- One warm third-person Telugu storyteller, one connected incident told in everyday Telugu, no literal English translations; full ఒక (oka), complete endings ('.', '?', '!'), "
            f"lowercase diacritic-free subtitle_tenglish matching narration word-for-word.\n"
            f"- Pause {tiny_genius.MIN_PAUSE_SEC:.2f}-{tiny_genius.MAX_PAUSE_SEC:.2f}s; "
            f"visual_prompt {tiny_genius.MIN_IMAGE_PROMPT_WORDS}-{tiny_genius.MAX_IMAGE_PROMPT_WORDS} "
            f"English words (<= {tiny_genius.MAX_IMAGE_PROMPT_CHARS} chars), positive phrasing, "
            f"show one action and its visible clue above the bottom quarter, consistent clothes and props, zero baked text."
        )
    else:
        channel_block = (
            f"ZINKER BEDTIME CRAFT ({zinker.MIN_SCENES} scenes exact, "
            f"{zinker.MIN_WORDS}-{zinker.MAX_WORDS} spoken English words):\n"
            f"- One warm third-person narrator ('Narrator', nameless roles, zero proper names/dialogue/first-person), "
            f"<= {zinker.MAX_SENTENCE_WORDS} words per sentence, complete endings ('.', '?', '!').\n"
            f"- duration_hint {zinker.MIN_DURATION_HINT:.1f}-{zinker.MAX_DURATION_HINT:.1f}s, "
            f"pause_after_sec {zinker.MIN_PAUSE_SEC:.2f}-{zinker.MAX_PAUSE_SEC:.2f}s, "
            f"on_screen_text <= {zinker.MAX_CAPTION_WORDS} words / {zinker.MAX_CAPTION_CHARS} chars.\n"
            f"- Watercolor stickmen (orange scarf / round glasses / green paper crown; 'Still life' for prop-only); "
            f"image_prompt {zinker.MIN_IMAGE_PROMPT_WORDS}-{zinker.MAX_IMAGE_PROMPT_WORDS} words "
            f"(<= {zinker.MAX_IMAGE_PROMPT_CHARS} chars), positive phrasing, zero baked text."
        )

    parts = [
        channel_block,
        (
            "ACCURACY & SELF-CHECK:\n"
            "- Treat supplied `facts` as the strict boundary for real-world claims, numbers and dates.\n"
            "- Count only spoken narration words. Verify scene count, endings, captions, visual continuity "
            "and JSON schema silently; return one valid JSON object only."
        ),
    ]
    if topic.get("evergreen_reserve"):
        parts.append(
            "TIMELESS RESERVE: no current news, today/yesterday/this-week wording, upcoming dates, or episode numbers."
        )
    return "\n\n".join(parts)


def write(ask, cfg, ep, topic, facts, prior=None, feedback=None):
    """Generate one complete channel-specific script in a single LLM pass.

    `prior` and `feedback` stay in the signature for backward compatibility
    and are intentionally ignored.
    """
    tiny = cfg.slug == TINY
    ep_safe = ep if isinstance(ep, dict) else {}
    if not tiny and "runtime_mode" not in ep_safe:
        ep_safe = {**ep_safe, "runtime_mode": ep_safe.get("mode", "")}
    prompt = (
        adapter(cfg.slug).instructions(ep_safe, cfg)
        + "\n\n"
        + _writer_craft_instructions(cfg, ep_safe, topic)
    )
    draft = ask(
        "writer",
        prompt,
        dict(topic=topic, facts=facts),
        WRITER_TOKEN_BUDGET,
    )
    if tiny and isinstance(draft, dict) and isinstance(draft.get("scenes"), list):
        # Carry only writer-owned fields into downstream validation and rendering.
        draft = {k: draft[k] for k in TINY_STORY_FIELDS if k in draft}
        draft["scenes"] = [
            {k: row[k] for k in TINY_SCENE_FIELDS if k in row}
            for row in draft["scenes"]
            if isinstance(row, dict)
        ]
    return draft
