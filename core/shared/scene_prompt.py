"""Build a single orientation-specific request, reserving space for art direction."""

import re


_FRAMING = re.compile(
    r"\b(?:vertical|horizontal|portrait|widescreen|landscape)?\s*(?:9\s*:\s*16|16\s*:\s*9)"
    r"(?:\s+(?:vertical|horizontal|portrait|widescreen|landscape|framing|composition))*\b"
    r"|\b(?:vertical portrait|horizontal landscape|vertical framing|horizontal framing)\b",
    re.I,
)


def compact(text, limit):
    text = " ".join(str(text or "").split()).strip(" ,;.")
    if len(text) <= limit:
        return text
    return text[:limit + 1].rsplit(" ", 1)[0][:limit].rstrip(" ,;.")


def scene_prompt(action, style, *, landscape, limit=950):
    """Keep the scene first and never truncate the framing or lettering constraint."""
    frame = "16:9 widescreen" if landscape else "9:16 vertical"
    placement = (
        "Stage the action across the middle, leaving side margins for reframing."
        if landscape else "Stack the subject and clue in the middle, away from the right edge."
    )
    tail = (
        f". {frame}. {placement} "
        "Keep the lower edge clear. No text, logos, watermarks or speech bubbles."
    )
    clean_action = " ".join(_FRAMING.sub(" ", str(action or "")).split()).strip(" ,;.")
    clean_style = " ".join(
        re.sub(r"\.\s*\.+", ".", _FRAMING.sub(" ", str(style or ""))).split()
    ).strip(" ,;.")
    # Do not spend the action budget on repeated style sentences from saved drafts.
    sentences = re.split(r"(?<=\.)\s+", clean_style)
    clean_style = " ".join(dict.fromkeys(s for s in sentences if s.rstrip(".") not in clean_action))
    budget = max(0, limit - len(tail))
    # Never slice off Zinker CAST accessories or Space cues when action fits inside limit;
    # when action is oversized, allow up to 560 chars of style while reserving room for action.
    action_len = len(clean_action) + 2 if clean_action else 0
    if action_len + len(clean_style) <= budget:
        style_limit = budget
    else:
        subject_reserve = min(len(clean_action), 260) + 2 if clean_action else 0
        if budget > subject_reserve:
            style_limit = min(budget - subject_reserve, 560)
        else:
            style_limit = min(budget, 420)
    compact_style = compact(clean_style, style_limit)
    suffix = f"{compact_style}{tail}" if compact_style else tail.lstrip(". ")
    subject_limit = max(0, limit - len(suffix) - 2)
    subject = compact(clean_action, subject_limit) if subject_limit else ""
    return f"{subject}. {suffix}" if subject else suffix
