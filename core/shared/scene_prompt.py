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
    suffix = (
        f"{compact(_FRAMING.sub(' ', style), 420)}. {frame}. "
        "Keep the lower edge clear. No text, logos, watermarks or speech bubbles."
    )
    subject = compact(_FRAMING.sub(" ", action), limit - len(suffix) - 2)
    return f"{subject}. {suffix}" if subject else suffix
