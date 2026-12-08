"""Metadata builder for Zinker V2 AI Cinema Shorts (YouTube Shorts & Instagram/FB Reels).

Produces curiosity-driven, kid-safe, mute-friendly metadata completely
isolated from Tiny Genius branding.
"""

from __future__ import annotations

import re
from typing import Any

CHANNEL_NAME = "Zinker"
PLAYLIST_NAME = "Zinker AI Storytime"
MAX_YT_TITLE_LEN = 59  # Strictly < 60 chars
MAX_YT_TAGS_JOINED_LEN = 460


def _clean_text(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _strip_names(text: str) -> str:
    cleaned = str(text or "")
    replacements = (
        (r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)'s\b", "their"),
        (r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)\b", "this doodle buddy"),
    )
    for pat, repl in replacements:
        cleaned = re.sub(pat, repl, cleaned, flags=re.IGNORECASE)
    return _clean_text(cleaned)


def _format_yt_title(raw_title: str) -> str:
    """Return a curiosity-driven nameless title strictly < 60 chars ending in `#shorts`."""
    base = _strip_names(raw_title)
    base = re.sub(r"\s*#shorts\b", "", base, flags=re.IGNORECASE).strip(" -|:")
    if not base:
        base = "Stickman Doodle Story Surprise!"
    suffix = " #shorts"
    max_base = MAX_YT_TITLE_LEN - len(suffix)
    if len(base) > max_base:
        clipped = base[:max_base].rsplit(" ", 1)[0].rstrip(" ,;:-")
        if len(clipped) < 15:
            clipped = base[:max_base].rstrip()
        if base.endswith("?!") and len(clipped) + 2 <= max_base:
            clipped = f"{clipped}?!"
        elif base.endswith("?") and len(clipped) + 1 <= max_base:
            clipped = f"{clipped}?"
        base = clipped
    return f"{base}{suffix}"


def _build_hashtags(ep: dict[str, Any]) -> list[str]:
    genre = _clean_text(ep.get("genre")).lower()
    slot = _clean_text(ep.get("slot")).lower()
    tags = [
        "#Zinker",
        "#StickmanComedy",
        "#AnimatedShorts",
        "#DoodleAnimation",
    ]
    if any(tok in genre for tok in ("cringe", "teas", "roast")) or slot == "afternoon_1430":
        tags.extend(["#FriendRoast", "#RelatableFriends", "#TagYourFriend"])
    elif "comedy" in genre or "slapstick" in genre:
        tags.extend(["#FunnyShorts", "#SchoolComedy"])
    elif "science" in genre or "puzzle" in genre or "what if" in genre:
        tags.extend(["#CuriousMinds", "#FunShorts"])
    elif "kindness" in genre or "moral" in genre:
        tags.extend(["#FriendshipGoals", "#FamilyFriendly"])
    else:
        tags.extend(["#DailyLife", "#RelatableShorts"])
    tags.append("#Shorts")

    deduped: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(tag)
    return deduped[:8]


def _build_youtube_tags(ep: dict[str, Any], hashtags: list[str]) -> list[str]:
    candidates = [
        "stickman",
        "doodle man animation",
        "stick figure comedy",
        "funny stickman shorts",
        "daily life relatable shorts",
        "tag your friend comedy",
        "relatable cringe shorts",
        "friend teasing comedy",
        "stickman storytime",
        "youtube shorts comedy",
        "doodle animation",
    ]
    for h in hashtags:
        clean = h.lstrip("#")
        if clean:
            candidates.append(re.sub(r"([a-z])([A-Z])", r"\1 \2", clean).lower())

    final_tags: list[str] = []
    seen: set[str] = set()
    total_len = 0
    for tag in candidates:
        t = _clean_text(tag)
        if not t or t.lower() in seen:
            continue
        added = len(t) + (1 if final_tags else 0)
        if total_len + added > MAX_YT_TAGS_JOINED_LEN:
            break
        seen.add(t.lower())
        final_tags.append(t)
        total_len += added
    return final_tags


def build_v2_metadata(ep: dict[str, Any], story: dict[str, Any]) -> dict[str, Any]:
    """Build YouTube Shorts, Instagram Reels & Facebook Reels metadata for Stickman Doodle V2."""
    raw_title = _strip_names(story.get("title") or ep.get("title") or "Stickman Doodle Surprise!")
    hook = _strip_names(story.get("hook") or ep.get("hook_line") or raw_title)
    lesson = _strip_names(story.get("lesson") or ep.get("lesson") or "Curiosity and teamwork turn every mix-up into a win!")
    next_tease = _strip_names(story.get("next_tease") or ep.get("next_tease") or "")

    youtube_title = _format_yt_title(raw_title)
    hashtags = _build_hashtags(ep)
    hashtag_line = " ".join(hashtags)
    youtube_tags = _build_youtube_tags(ep, hashtags)

    comment_cta = _strip_names(
        story.get("comment_cta")
        or ep.get("comment_cta")
        or "Mention your friend who would react EXACTLY like this!"
    )
    parent_question = f"💬 {comment_cta} Drop a 😂 in the comments!"

    tease_line = f"\nNext up: {next_tease}" if next_tease else ""

    youtube_description = (
        f"{hook}\n\n"
        f"{parent_question}\n\n"
        f"Relatable stickman & doodle-man animated comedy short—zero confusing names, pure visual fun! "
        f"Takeaway: {lesson}{tease_line}\n\n"
        f"Playlist: {PLAYLIST_NAME} | 100% Kid-Safe & Mute-Friendly Pop Captions\n"
        f"{hashtag_line}"
    )

    instagram_caption = (
        f"{hook}\n\n"
        f"👇 {comment_cta} 😂\n\n"
        f"Hand-drawn doodle stickman comedy short — easy to enjoy with sound ON or OFF "
        f"thanks to crisp pop-up captions!\n"
        f"Takeaway: {lesson}\n\n"
        f"Save & share this Reel with your squad!\n\n"
        f"{hashtag_line}"
    )

    facebook_caption = (
        f"{hook}\n\n"
        f"👇 {comment_cta} 😂\n\n"
        f"Watch these doodle stickmen turn an everyday mix-up into a laugh-out-loud short! "
        f"Takeaway: {lesson}\n\n"
        f"{hashtag_line}"
    )

    return {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": instagram_caption,
        "facebook_caption": facebook_caption,
        "hashtags": hashtags,
    }


__all__ = ["build_v2_metadata"]
