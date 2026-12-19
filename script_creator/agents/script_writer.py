from script_creator.channels import tiny_genius, zinker
from script_creator.config import TINY


def adapter(channel):
    return tiny_genius if channel == TINY else zinker


def write(ask, cfg, ep, topic, facts, prior=None, feedback=None):
    # Single-pass writer call: `prior` and `feedback` are retained in the signature
    # only for backward compatibility with older callers and are intentionally ignored.
    tiny = cfg.slug == TINY
    prompt = adapter(cfg.slug).instructions(ep, cfg)
    if tiny:
        prompt += (
            f" Single-pass script: produce exactly {tiny_genius.SCENE_COUNT} scenes"
            f" totaling {tiny_genius.MIN_WORDS}-{tiny_genius.MAX_WORDS} spoken Telugu words."
            " Open on a visible puzzle even on mute, use natural spoken Telugu with matching"
            " Roman-script Tenglish subtitles, and include a distinct detailed English"
            " visual_prompt for each scene."
        )
    else:
        prompt += (
            f" Single-pass script: produce {zinker.MIN_SCENES}-{zinker.MAX_SCENES} rapid scenes"
            f" totaling {zinker.MIN_WORDS}-{zinker.MAX_WORDS} spoken English words."
            " Include a distinct detailed English image_prompt for each scene,"
            f" at least {zinker.MIN_IMAGE_PROMPT_WORDS} words, with consistent cast."
            " No spoken tag request, moral, explanation or proper names."
        )
    if topic.get("evergreen_reserve"):
        prompt += (
            " Timeless reserve script. Avoid dates, today's events, relative time and episode numbers."
        )
    prompt += (
        " Use only supported claims. Keep the chosen title."
        " Treat the source as the boundary of the facts. Count spoken words before answering."
    )
    draft = ask(
        "writer",
        prompt,
        dict(topic=topic, facts=facts),
        4000,
    )
    if tiny and isinstance(draft.get("scenes"), list):
        # Only carry writer-owned fields into the renderer. Paths, stock overrides and
        # ownership flags are never supplied by the model.
        keys = (
            "id",
            "title",
            "narration",
            "subtitle_tenglish",
            "delivery",
            "pause_after_sec",
            "image_query",
            "visual_prompt",
        )
        draft = {
            k: draft[k]
            for k in ("title", "takeaway", "guess_prompt", "cheat_sheet", "scenes")
            if k in draft
        }
        draft["scenes"] = [
            {k: r[k] for k in keys if k in r}
            for r in draft["scenes"]
            if isinstance(r, dict)
        ]
    return draft
