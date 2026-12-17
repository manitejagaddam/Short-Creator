import hashlib
import json
from typing import TypedDict


class Deferred(Exception):
    """No eligible content or no remaining provider budget."""


class CreativeState(TypedDict, total=False):
    candidates: list
    selection: list
    job: dict
    facts: list
    draft: dict
    feedback: dict
    ranked_drafts: list
    selected: bool
    ranked_art: list
    prompt_score: float
    revisions: int
    art: dict
    review: dict
    repairs: int
    stage: str


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def fingerprint(ep):
    fields = (
        "title",
        "hook",
        "hook_line",
        "custom_storyline",
        "user_storyline",
        "setting_hint",
        "takeaway",
        "visual_idea",
        "script_override",
        "story_override",
        "series_key",
        "genre",
        "youtube_title",
        "youtube_description",
        "youtube_tags",
        "instagram_caption",
        "quiz_question",
        "script_keywords",
        "facebook_caption",
        "end_card_text",
        "problem",
        "escalation",
        "twist",
        "comment_cta",
        "lesson",
        "guess_prompt",
        "cheat_sheet",
    )
    return digest({k: ep[k] for k in fields if ep.get(k)})
