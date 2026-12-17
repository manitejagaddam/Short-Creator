import copy
import re
from script_creator.agents.web_researcher import safe
from script_creator.config import knowledge, TINY, VERSION
from script_creator.state import digest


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
    seen = set()
    rows = story["scenes"]
    if not 1 <= art["reveal_id"] <= len(rows) or not art["continuity"].strip():
        raise ValueError("Invalid continuity or reveal")
    for sc, plan in zip(rows, art["scenes"], strict=True):
        shot = camera_language(plan["shot"].strip())
        identity = plan.get("deity") or ""
        if identity and (not tiny or identity not in bible):
            raise ValueError("Unknown deity reference")
        if sc["id"] != plan["id"] or shot.casefold() in seen or len(shot.split()) < 15:
            raise ValueError(
                f"Scene {sc['id']} needs a distinct, ordered description of at least 15 words"
            )
        if not safe(shot + " " + art["continuity"] + " " + plan["query"]):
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
        if anchor:
            shot = anchor + ". " + shot
        sc[key] = (
            f"{shot}. {art['continuity'][:160]}. Vertical 9:16, clear lower quarter, no lettering."
        )
        if len(sc[key]) > 800:
            raise ValueError("Shorten shot to fit provider")
        sc["visual_version"] = digest([VERSION, bible, art["continuity"]])[:12]
        sc["review_image"] = bool(
            identity or sc["id"] in (1, art["reveal_id"], len(rows))
        )
        if tiny:
            if not 2 <= len(plan["query"].split()) <= 4:
                raise ValueError("Need 2-4 word query")
            sc.update(image_query=plan["query"], deity=identity)
    if category == "devotional" and not any(s["deity"] for s in rows):
        raise ValueError("Devotional episode lacks a supported deity form")
    return story
