from script_creator.channels import tiny_genius, zinker
from script_creator.config import TINY

# Sized to keep total (input + max_tokens) safely inside both
# Groq 8,000 TPM and Gemini 10,000 TPM ceilings while giving ~2.5x
# headroom above a realistic 7-10 scene JSON response.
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
    """High-density storytelling + image-prompt craft layered cleanly over channel.instructions."""
    tiny = cfg.slug == TINY
    if tiny:
        channel_block = (
            f"TINY GENIUS SINGLE-PASS CRAFT ({tiny_genius.SCENE_COUNT} scenes exact, "
            f"{tiny_genius.MIN_WORDS}-{tiny_genius.MAX_WORDS} spoken Telugu words total):\n"
            "- Hook (Scene 1): start straight inside a mute-readable visual puzzle, contrast, or surprise; zero greeting/setup filler.\n"
            "- Spine: link beats by cause-and-effect ('therefore / but', never 'and then'); include one mid-video aha turn, clear payoff at the reveal, and a crisp closing echo/question.\n"
            "- Voice: warm, curious, everyday spoken Telugu (avoid stiff textbook/Sanskritized prose); mirror every spoken line in clean Roman-script Tenglish (zero Telugu chars) with matching rhythm.\n"
            "- Image prompts (`visual_prompt`): write each like ONE cinematic 9:16 film still — concrete subject + single frozen action + clear facial emotion + authentic Indian setting/prop + physical proof of the beat + camera view (vary distance/angle across consecutive scenes: wide/medium/close-up/low/overhead) + directional light & color mood + uncluttered lower quarter. Lock cast clothes, props, and time of day across scenes. Never write vague labels ('shows gravity') or baked text/numbers/signage/UI."
        )
    else:
        channel_block = (
            f"ZINKER SINGLE-PASS CRAFT ({zinker.MIN_SCENES}-{zinker.MAX_SCENES} rapid scenes, "
            f"{zinker.MIN_WORDS}-{zinker.MAX_WORDS} spoken English words total):\n"
            "- Hook (Scene 1): open mid-problem on a visual gag or deadpan contradiction readable even on mute; zero preamble.\n"
            "- Comedy spine: escalate one relatable premise beat-by-beat with 'therefore / but' momentum, flip expectations on the payoff beat, and end on a sharp tag/loop-back laugh (no moral, lecture, explanation, or tag request).\n"
            "- Dialogue: snappy spoken banter across 2+ distinct roles, short punchy reactions (2-5 words), tight <=3-word on-screen captions.\n"
            f"- Image prompts (`image_prompt`, >={zinker.MIN_IMAGE_PROMPT_WORDS} words each): stage ONE readable 2D doodle freeze-frame per scene — consistent nameless stickman silhouettes/props/room/light, bold exaggerated pose & brows/expression, clear hero-prop scale/physics, distinct foreground-background depth, and varied framing across consecutive beats so every panel feels freshly cut. Zero text bubbles, labels, logos, realistic humans, or proper names."
        )

    parts = [
        channel_block,
        (
            "ACCURACY & SELF-CHECK (silent, single-pass):\n"
            "- Keep the chosen topic/title premise and treat supplied `facts` as the strict boundary for real-world claims, numbers, dates, and mechanisms; paraphrase naturally without inventing stats or quotes.\n"
            "- Make every beat understandable both audio-only and on mute. Count ONLY spoken narration/dialogue words.\n"
            "- Silently verify scene count, spoken word count, subtitle/caption rules, distinct non-repeating visual framing, and exact JSON schema; return exactly one valid JSON object."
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
