from script_creator.channels import tiny_genius, zinker
from script_creator.config import TINY


def adapter(channel):
    return tiny_genius if channel == TINY else zinker


def write(ask, cfg, ep, topic, facts, prior=None, feedback=None):
    draft = ask(
        "writer",
        adapter(cfg.slug).instructions(ep, cfg)
        + (" Follow the senior creator review: open on a visible puzzle even on mute. "
           "Use a safe household comparison, invite a prediction, show the mechanism and its limits. "
           "Use natural spoken Telugu and short matching captions. No comment request or repeated explanation."
           if cfg.slug == TINY else
           " Follow the senior creator review: show one relatable lie, plant a prop, escalate one joke. "
           "Let the viewer catch the contradiction first. Hold the final visual reaction. "
           "No spoken tag request, second punchline, explanation or proper names.")
        + " Include a distinct detailed English image prompt for each scene, at least 18 words, with consistent cast."
        + (
            " Timeless reserve script. Avoid dates, today's events, relative time and episode numbers."
            if topic.get("evergreen_reserve")
            else ""
        )
        + " Use only supported claims. Keep the chosen title. Treat the source as the boundary of the facts. "
        "Use an everyday visual analogy, a surprising prediction and a satisfying reveal. "
        "Count spoken words before answering. Address every revision note even when starting fresh. "
        "If a draft exists, address the notes, "
        "returning the full script. Preserve strong beats when revising an existing draft.",
        dict(topic=topic, facts=facts, prior=prior, feedback=feedback),
        4000,
    )
    if cfg.slug == TINY and isinstance(draft.get("scenes"), list):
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
