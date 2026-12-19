import copy
import logging
import re
from script_creator.agents.web_researcher import safe
from script_creator.config import knowledge, TINY, VERSION
from script_creator.state import digest

logger = logging.getLogger(__name__)

# Leave headroom below downstream provider slices:
# - tinygenius/visual_fetcher.py slices the combined prompt (visual_prompt + focus + style) at 950 chars
# - zinker/flux_visuals.py slices the combined prompt (image_prompt + cast + world + style) at 1200 chars
TINY_PROMPT_MAX = 920
ZINKER_PROMPT_MAX = 1050
CONTINUITY_MAX = 160
FRAME_SUFFIX = "Vertical 9:16, clear lower quarter, no lettering."


def _trim_words(text, limit):
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip().rstrip(".")
    if limit <= 0 or not cleaned:
        return ""
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut if len(cut) >= min(16, len(cleaned)) else cleaned[:limit].rstrip(" ,;:-")


def _fit_prompt(anchor, shot, continuity, max_len):
    """Assemble anchor + shot + continuity + framing suffix inside `max_len` without dropping the deity anchor."""
    anchor = str(anchor or "").strip().rstrip(".")
    shot = str(shot or "").strip().rstrip(".")
    continuity = _trim_words(continuity, CONTINUITY_MAX)

    def _join(s, c):
        parts = [p for p in (anchor, s, c) if p]
        return ". ".join(parts) + f". {FRAME_SUFFIX}"

    candidate = _join(shot, continuity)
    if len(candidate) <= max_len:
        return candidate

    # Trim continuity first so deity iconography and scene action stay intact.
    base_len = len(_join(shot, ""))
    cont_budget = max_len - base_len - 2  # account for ". " before continuity
    trimmed_cont = _trim_words(continuity, cont_budget) if cont_budget >= 20 else ""
    candidate = _join(shot, trimmed_cont)
    if len(candidate) <= max_len:
        logger.debug(
            "Trimmed visual continuity from %d to %d chars to fit %d-char limit",
            len(continuity),
            len(trimmed_cont),
            max_len,
        )
        return candidate

    # If anchor + shot + suffix still exceeds max_len, trim shot at a word boundary while preserving anchor and suffix.
    fixed_len = len(_join("", ""))
    shot_budget = max_len - fixed_len - 2
    trimmed_shot = _trim_words(shot, shot_budget)
    if trimmed_shot:
        logger.debug(
            "Trimmed visual shot from %d to %d chars (anchor %d chars) to fit %d-char limit",
            len(shot),
            len(trimmed_shot),
            len(anchor),
            max_len,
        )
        return _join(trimmed_shot, "")
    return _join(shot, "")


def camera_language(text):
    """Use unambiguous wording in both safety checks and the image request."""
    text = re.sub(
        r"\b(close-up|close|wide|medium|establishing|tracking|long|reaction|camera|angle|aerial|overhead|detail|portrait|macro|full|shoulder|up|crane|panoramic|dolly|drone|pov|reverse|insert|frontal|tilt|zoom|low-angle|high-angle) shot\b",
        r"\1 view",
        text,
        flags=re.I,
    )
    return re.sub(
        r"\b(beams|sunbeams|light rays|rays of light|sunlight) shooting (from|across|through|toward)\b",
        r"\1 streaming \2",
        text,
        flags=re.I,
    )


def compose(channel, category, draft, art):
    story = copy.deepcopy(draft)
    bible = knowledge("deity_bible")
    tiny = channel == TINY
    key = "visual_prompt" if tiny else "image_prompt"
    max_len = TINY_PROMPT_MAX if tiny else ZINKER_PROMPT_MAX
    seen = set()
    rows = story["scenes"]
    if not 1 <= art["reveal_id"] <= len(rows) or not art["continuity"].strip():
        raise ValueError("Invalid continuity or reveal")
    for sc, plan in zip(rows, art["scenes"], strict=True):
        shot = camera_language(plan["shot"].strip())
        identity = plan.get("deity") or ""
        query = plan.get("query") or ""
        if identity and (not tiny or identity not in bible):
            raise ValueError("Unknown deity reference")
        if sc["id"] != plan["id"] or shot.casefold() in seen or len(shot.split()) < 15:
            raise ValueError(
                f"Scene {sc['id']} needs a distinct, ordered description of at least 15 words"
            )
        if not safe(shot + " " + art["continuity"] + " " + query):
            raise ValueError(
                f"Scene {sc['id']} failed safety review. Use clear child-safe visual language."
            )
        seen.add(shot.casefold())
        anchor = (
            bible.get(identity, "")
            if tiny
            else "Watercolor stickman doodle, white heads and black ink limbs"
        )
        if not tiny and category == "space":
            anchor += ", clear bubble astronaut helmets"
        sc[key] = _fit_prompt(anchor, shot, art["continuity"], max_len)
        sc["visual_version"] = digest([VERSION, bible, art["continuity"]])[:12]
        sc["review_image"] = bool(
            identity or sc["id"] in (1, art["reveal_id"], len(rows))
        )
        if tiny:
            if not 2 <= len(query.split()) <= 4:
                raise ValueError("Need 2-4 word query")
            sc.update(image_query=query, deity=identity)
    if category == "devotional" and not any(s["deity"] for s in rows):
        raise ValueError("Devotional episode lacks a supported deity form")
    return story
