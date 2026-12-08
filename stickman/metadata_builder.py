"""Metadata builder for Zinker Stickman Storytime (YouTube Shorts & Instagram Reels).

Generates curiosity-driven, kid-safe, mute-friendly, and parent-trusted
metadata completely isolated from Tiny Genius branding.
"""

from __future__ import annotations

import re
from typing import Any

CHANNEL_NAME = "Zinker"
PLAYLIST_NAME = "Zink's Stickman Storytime"
MAX_YT_TITLE_LEN = 59  # Strictly < 60 chars
MAX_YT_TAGS_JOINED_LEN = 460


def _clean_text(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _format_yt_title(raw_title: str) -> str:
    """Return a curiosity-driven title strictly < 60 chars ending in `#shorts`."""
    base = _clean_text(raw_title)
    base = re.sub(r"\s*#shorts\b", "", base, flags=re.IGNORECASE).strip(" -|:")
    if not base:
        base = "Zink's Stickman Story Surprise!"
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
    tags = [
        "#StickmanStories",
        "#Zinker",
        "#KidsAnimation",
        "#StorytimeForKids",
    ]
    if "science" in genre or "what if" in genre or "puzzle" in genre:
        tags.extend(["#KidsScience", "#CuriousKids"])
    elif "math" in genre or "kindness" in genre:
        tags.extend(["#KindnessForKids", "#LearningIsFun"])
    elif "fable" in genre or "moral" in genre:
        tags.extend(["#BedtimeStories", "#MoralStories"])
    else:
        tags.extend(["#FamilyFriendly", "#CuriousKids"])
    tags.append("#Shorts")

    # Keep 5..8 unique hashtags
    deduped: list[str] = []
    seen: set[str] = set()
    for t in tags:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            deduped.append(t)
    return deduped[:8]


def _build_youtube_tags(ep: dict[str, Any], hashtags: list[str]) -> list[str]:
    candidates = [
        "stickman stories",
        "zinker",
        "zink stickman storytime",
        "kids animation",
        "storytime for kids",
        "kid safe shorts",
        "funny stickman kids",
        "youtube shorts kids",
        "educational story for kids",
    ]
    for ch in ep.get("characters") or ["Zink"]:
        candidates.append(f"{str(ch).lower()} stickman")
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


def _build_thumbnail_idea(ep: dict[str, Any], story: dict[str, Any]) -> str:
    ep_id = int(ep.get("episode_id") or ep.get("id") or 1)
    if ep_id == 1:
        return (
            "1080x1920 pure #FFFFFF paper-white background (1:1 center-safe). "
            "Big bold black-ink umbrella flipped upside-down as a sunny-yellow (#F2C94C) boat "
            "floating on crisp ink splash ripples, with Zink (tangerine #FF6B35 scarf, huge Wonder eyes), "
            "Pebble, and Boing peeking happily over the rim. Top bold headline: '1 UMBRELLA = BOAT?!'."
        )
    title_words = _clean_text(story.get("title") or ep.get("title") or "ZINK WONDER FLIP").upper().split()
    short_hook = " ".join(title_words[:3])
    chars = ", ".join(str(c) for c in (ep.get("characters") or ["Zink", "Pebble"])[:3])
    return (
        f"1080x1920 pure #FFFFFF paper-white background (1:1 center-safe). "
        f"Expressive bold black-ink stick figures ({chars}) in mid-action with max 2 colored props, "
        f"huge Whoa/Wonder eyes, and crisp 3-word black headline above: '{short_hook}?!'."
    )


def build_zinker_metadata(ep: dict[str, Any], story: dict[str, Any]) -> dict[str, Any]:
    """Build YouTube Shorts & Instagram Reels metadata for a Zinker Stickman episode."""
    raw_title = _clean_text(story.get("title") or ep.get("title") or "Zink's Stickman Adventure!")
    hook = _clean_text(story.get("hook") or ep.get("hook_line") or raw_title)
    lesson = _clean_text(story.get("lesson") or ep.get("lesson") or "Curiosity and teamwork solve big puzzles!")
    next_tease = _clean_text(story.get("next_tease") or ep.get("next_tease") or "")

    youtube_title = _format_yt_title(raw_title)
    hashtags = _build_hashtags(ep)
    hashtag_line = " ".join(hashtags)
    youtube_tags = _build_youtube_tags(ep, hashtags)

    chars = ", ".join(str(c) for c in (ep.get("characters") or ["Zink", "Pebble", "Boing"]))
    parent_question = (
        f"Ask your child: What clever idea would they try alongside {chars}?"
    )
    if int(ep.get("episode_id") or ep.get("id") or 1) == 1:
        parent_question = "Ask your kid: What else at home do you think floats when flipped like a bowl?"

    tease_line = f"\nNext up: {next_tease}" if next_tease else ""

    youtube_description = (
        f"{hook}\n\n"
        f"Watch {chars} turn a silly mix-up into a clever Wonder-Flip! "
        f"Takeaway: {lesson}{tease_line}\n\n"
        f"{parent_question}\n\n"
        f"Playlist: {PLAYLIST_NAME} ({CHANNEL_NAME}) | 100% Kid-Safe & Mute-Friendly Captions\n"
        f"{hashtag_line}"
    )

    instagram_caption = (
        f"{hook}\n\n"
        f"Clean paper-white stickman storytime for ages 4-10 — easy to enjoy with sound ON or OFF "
        f"thanks to big pop-up captions!\n"
        f"Story takeaway: {lesson}\n"
        f"{parent_question}\n\n"
        f"Save this Reel for cozy family storytime!\n\n"
        f"{hashtag_line}"
    )

    thumbnail_idea = _build_thumbnail_idea(ep, story)

    return {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": instagram_caption,
        "hashtags": hashtags,
        "thumbnail_idea": thumbnail_idea,
    }
