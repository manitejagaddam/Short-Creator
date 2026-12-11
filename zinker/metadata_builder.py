"""Metadata builder for Zinker V2 AI Cinema Shorts (YouTube Shorts & Instagram/FB Reels).

Produces curiosity-driven, kid-safe, mute-friendly metadata completely
isolated from Tiny Genius branding.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

CHANNEL_NAME = "Zinker"
PLAYLIST_NAME = "Zinker AI Storytime"
MAX_YT_TITLE_LEN = 59  # Strictly < 60 chars
MAX_YT_TAGS_JOINED_LEN = 460
MAX_REELS_CAPTION_LEN = 2200

_REPO_ROOT = Path(__file__).resolve().parent.parent
_ZINKER_PLAYLISTS_FILE = _REPO_ROOT / "zinker" / "data" / "playlists.json"
_ZINKER_EPISODES_FILE = _REPO_ROOT / "zinker" / "data" / "stickman_episodes.json"


def _clean_text(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _strip_names(text: Any) -> str:
    cleaned = str(text or "")
    replacements = (
        (r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)(?:'s|’s)\b", "their"),
        (r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)\b", "this doodle buddy"),
        (r"\b(?:MainDoodle|CalmFriend|HyperFriend|ChillFriend|InventorFriend)(?:'s|’s)\b", "this friend's"),
        (r"\b(?:MainDoodle|CalmFriend|HyperFriend|ChillFriend|InventorFriend)\b", "this friend"),
    )
    for pat, repl in replacements:
        cleaned = re.sub(pat, repl, cleaned, flags=re.IGNORECASE)
    return _clean_text(cleaned)


def _strip_names_multiline(text: Any) -> str:
    lines = str(text or "").splitlines()
    return "\n".join(_strip_names(line) for line in lines).strip()


def _safe_load_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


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
    tags.append("#SaveThisReel")
    tags.append("#Shorts")

    deduped: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(tag)
    return deduped[:9]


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
        clean = _strip_names(h.lstrip("#"))
        if clean:
            candidates.append(re.sub(r"([a-z])([A-Z])", r"\1 \2", clean).lower())

    final_tags: list[str] = []
    seen: set[str] = set()
    total_len = 0
    for tag in candidates:
        t = _strip_names(tag)
        if not t or t.lower() in seen:
            continue
        added = len(t) + (1 if final_tags else 0)
        if total_len + added > MAX_YT_TAGS_JOINED_LEN:
            break
        seen.add(t.lower())
        final_tags.append(t)
        total_len += added
    return final_tags


def resolve_zinker_continuity(
    ep: dict[str, Any],
    story: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve `Part X of Y`, playlist URL, and nameless next-episode tease for Zinker."""
    pl_doc = _safe_load_json(_ZINKER_PLAYLISTS_FILE)
    playlists = pl_doc.get("playlists") if isinstance(pl_doc.get("playlists"), list) else []

    ep_pl_key = str(ep.get("playlist_key") or ep.get("playlist_slug") or "").strip()
    ep_pl_name = _strip_names(ep.get("playlist_name") or "")
    matched_pl: dict[str, Any] | None = None
    for pl in playlists:
        if not isinstance(pl, dict):
            continue
        if ep_pl_key and pl.get("key") == ep_pl_key:
            matched_pl = pl
            break
        if ep_pl_name and _strip_names(pl.get("playlist_name")) == ep_pl_name:
            matched_pl = pl
            break
    if matched_pl is None and playlists and isinstance(playlists[0], dict):
        matched_pl = playlists[0]

    episode_ids: list[int] = []
    if matched_pl and isinstance(matched_pl.get("episode_ids"), list):
        episode_ids = [int(x) for x in matched_pl["episode_ids"] if str(x).isdigit()]

    part_num = 0
    for key in ("playlist_order", "part_number", "series_part", "rank"):
        val = ep.get(key)
        if val is not None and str(val).strip().isdigit() and int(val) > 0:
            part_num = int(val)
            break
    if part_num <= 0:
        code = str(ep.get("episode_code") or "").strip()
        m = re.match(r"^EP0*(\d+)$", code, flags=re.IGNORECASE)
        if m:
            part_num = int(m.group(1))
    ep_id = ep.get("episode_id")
    if part_num <= 0 and ep_id is not None and str(ep_id).isdigit() and int(ep_id) in episode_ids:
        part_num = episode_ids.index(int(ep_id)) + 1

    total_parts = 0
    explicit_total = False
    for key in ("series_total", "playlist_total", "episode_count"):
        val = ep.get(key)
        if val is not None and str(val).strip().isdigit() and int(val) > 0:
            total_parts = int(val)
            explicit_total = True
            break

    ep_doc = _safe_load_json(_ZINKER_EPISODES_FILE)
    all_eps = ep_doc.get("episodes") if isinstance(ep_doc.get("episodes"), list) else []
    matching_eps = [
        item for item in all_eps
        if isinstance(item, dict)
        and (
            not ep_pl_key
            or item.get("playlist_key") == ep_pl_key
            or item.get("playlist_slug") == ep_pl_key
        )
    ]

    if not explicit_total:
        pl_total = (len(episode_ids) or int(matched_pl.get("episode_count") or 0)) if matched_pl else 0
        total_parts = max(pl_total, len(matching_eps))
        if part_num > total_parts and total_parts > 0:
            total_parts = part_num

    playlist_name = _strip_names(
        ep.get("playlist_name")
        or (matched_pl or {}).get("playlist_name")
        or PLAYLIST_NAME
    ) or PLAYLIST_NAME
    playlist_id = str(
        ep.get("youtube_playlist_id") or (matched_pl or {}).get("youtube_playlist_id") or ""
    ).strip()
    playlist_url = (
        str(ep.get("youtube_playlist_url") or (matched_pl or {}).get("youtube_playlist_url") or "").strip()
        or (f"https://www.youtube.com/playlist?list={playlist_id}" if playlist_id else "")
    )

    continuity_badge = ""
    if part_num >= 1 and total_parts >= part_num:
        continuity_badge = f"Part {part_num} of {total_parts}"

    next_tease = _strip_names((story or {}).get("next_tease") or ep.get("next_tease") or "")
    if not next_tease and 1 <= part_num < total_parts:
        next_ep_id = episode_ids[part_num] if part_num < len(episode_ids) else None
        next_item = None
        if next_ep_id is not None:
            next_item = next((i for i in all_eps if isinstance(i, dict) and i.get("episode_id") == next_ep_id), None)
        if next_item is None and part_num < len(matching_eps):
            next_item = matching_eps[part_num]
        if next_item:
            next_title = _strip_names(next_item.get("title") or "")
            next_title = re.sub(r"\s*#shorts\b", "", next_title, flags=re.IGNORECASE).strip()
            if next_title:
                next_tease = f"Next up (Part {part_num + 1} of {total_parts}): {next_title}"
    if not next_tease and part_num >= 1 and total_parts > 1 and part_num == total_parts:
        next_tease = f"Season highlight! Rewatch from Part 1 in {playlist_name}."

    return {
        "part_num": part_num,
        "total_parts": total_parts,
        "continuity_badge": continuity_badge,
        "playlist_name": playlist_name,
        "playlist_id": playlist_id,
        "playlist_url": playlist_url,
        "next_tease": next_tease,
    }


def build_zinker_comment_cta(
    ep: dict[str, Any] | None = None,
    story: dict[str, Any] | None = None,
    *,
    title: str = "",
    description: str = "",
    tags: list[str] | None = None,
) -> str:
    """Build an engaging nameless quiz/poll + friend-tag comment CTA for Zinker YouTube Shorts."""
    ep_data = dict(ep or {})
    story_data = dict(story or {})

    raw_title = _strip_names(story_data.get("title") or ep_data.get("title") or title or "")
    raw_title = re.sub(r"\s*#shorts\b", "", raw_title, flags=re.IGNORECASE).strip()
    if len(raw_title) > 48:
        raw_title = (raw_title[:47].rsplit(" ", 1)[0].rstrip(" ,;:-") or raw_title[:47]) + "…"
    subject = raw_title or "this doodle moment"

    explicit_cta = _strip_names(
        story_data.get("comment_cta")
        or ep_data.get("youtube_comment_cta")
        or ep_data.get("comment_cta")
        or ""
    )

    genre = _clean_text(ep_data.get("genre") or " ".join(tags or []) + " " + description).lower()
    if any(tok in genre for tok in ("cringe", "teas", "roast")):
        poll_line = (
            f"😂 Quick Poll on \"{subject}\"! Which one is YOU in your group: "
            "A) The calm roaster, or B) The friend getting roasted? Vote A or B!"
        )
    elif any(tok in genre for tok in ("science", "puzzle", "what if")):
        poll_line = (
            f"🧠 Quick Quiz on \"{subject}\"! Did you predict the twist before the last 3 seconds? "
            "Comment A) Called it! or B) Totally fooled!"
        )
    else:
        poll_line = (
            f"😂 Quick Poll on \"{subject}\"! Are you A) the panicked one, or "
            "B) the chill friend watching it happen? Vote A or B!"
        )

    if explicit_cta:
        main_line = f"👇 {explicit_cta} | {poll_line}"
    else:
        main_line = f"{poll_line} 👇 Tag the friend who does this every single time!"

    cont = resolve_zinker_continuity(ep_data, story_data) if ep_data else {}
    badge = cont.get("continuity_badge", "")
    next_tease = cont.get("next_tease", "")
    playlist_url = cont.get("playlist_url", "")

    if not badge and description:
        m = re.search(r"\b(Part\s+\d+\s+of\s+\d+)\b", description, flags=re.IGNORECASE)
        if m:
            badge = m.group(1)

    extra: list[str] = []
    if badge and next_tease:
        extra.append(f"📺 {badge} • {next_tease}")
    elif badge:
        extra.append(f"📺 {badge} in {cont.get('playlist_name', PLAYLIST_NAME)}")
    elif next_tease:
        extra.append(f"⏭️ {next_tease}")
    if playlist_url:
        extra.append(f"Binge playlist: {playlist_url}")

    result = f"{main_line}\n" + " | ".join(extra) if extra else main_line
    return _strip_names_multiline(result)


def format_zinker_saveable_caption(
    caption: str,
    *,
    continuity_badge: str = "",
    next_tease: str = "",
    lesson: str = "",
) -> str:
    """Ensure a Zinker IG/FB Reels caption is nameless, saveable, and has continuity cues."""
    text = _strip_names_multiline(caption)
    if not text:
        return text

    lines = text.splitlines()
    if continuity_badge and continuity_badge.lower() not in text.lower() and lines:
        lines[0] = f"{lines[0].rstrip()} ({continuity_badge})"

    tail_tags = ""
    if lines and lines[-1].strip().startswith("#"):
        tail_tags = lines.pop().strip()

    body = "\n".join(lines).strip()
    low = body.lower()
    additions: list[str] = []

    if lesson and "takeaway" not in low:
        additions.append(f"📌 Saveable Takeaway: {_strip_names(lesson)}")
    if next_tease and "next up" not in low and "season highlight" not in low:
        additions.append(f"⏭️ {_strip_names(next_tease)}")
    if "save" not in low and "🔖" not in body:
        additions.append("🔖 Save & share this Reel with your friend group, classmates, or family!")

    if additions:
        body = f"{body}\n\n" + "\n".join(additions)
    out = f"{body}\n\n{tail_tags}" if tail_tags else body
    return _strip_names_multiline(out)[:MAX_REELS_CAPTION_LEN]


def build_v2_metadata(ep: dict[str, Any], story: dict[str, Any]) -> dict[str, Any]:
    """Build nameless YouTube Shorts, Reels & Comment Quiz metadata for Zinker V2."""
    raw_title = _strip_names(story.get("title") or ep.get("title") or "Stickman Doodle Surprise!")
    hook = _strip_names(story.get("hook") or ep.get("hook_line") or raw_title)
    lesson = _strip_names(
        story.get("lesson")
        or ep.get("lesson")
        or "Curiosity and teamwork turn every mix-up into a win!"
    )

    continuity = resolve_zinker_continuity(ep, story)
    badge = continuity["continuity_badge"]
    next_tease = continuity["next_tease"]
    playlist_name = continuity["playlist_name"]
    playlist_url = continuity["playlist_url"]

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

    cont_parts: list[str] = []
    if badge:
        cont_parts.append(f"📺 {badge} • {playlist_name}")
    else:
        cont_parts.append(f"📺 Playlist: {playlist_name}")
    if next_tease:
        cont_parts.append(f"⏭️ {next_tease}")
    if playlist_url:
        cont_parts.append(f"▶️ Watch full series: {playlist_url}")
    cont_block = "\n".join(cont_parts)

    youtube_description = _strip_names_multiline(
        f"{hook}\n\n"
        f"{parent_question}\n\n"
        f"Relatable stickman & doodle-man animated comedy short—zero confusing names, pure visual fun! "
        f"Takeaway: {lesson}\n\n"
        f"{cont_block} | 100% Kid-Safe & Mute-Friendly Pop Captions\n"
        f"{hashtag_line}"
    )

    badge_prefix = f"[{badge}] " if badge else ""
    tease_block = f"\n⏭️ {next_tease}" if next_tease else ""

    instagram_caption = _strip_names_multiline(
        f"✏️ {badge_prefix}{hook}\n\n"
        f"👇 {comment_cta} 😂\n\n"
        f"📌 Saveable Takeaway (Share with your squad, class, or family): {lesson}"
        f"{tease_block}\n\n"
        f"🔖 Save this 20-sec doodle story for an instant laugh & tag a friend who needs to see it!\n\n"
        f"{hashtag_line}"
    )[:MAX_REELS_CAPTION_LEN]

    fb_hashtags = [
        t
        for t in hashtags
        if t.lower() not in {"#reelsinstagram", "#instareels", "#igreels", "#explorepage"}
    ][:4]
    if len(fb_hashtags) < 3:
        for fallback_tag in ("#ComedyShorts", "#Relatable", "#FunnyReels"):
            if fallback_tag not in fb_hashtags:
                fb_hashtags.append(fallback_tag)
            if len(fb_hashtags) >= 3:
                break
    fb_hashtag_line = " ".join(fb_hashtags[:4])

    facebook_caption = _strip_names_multiline(
        f"✏️ {badge_prefix}{hook}\n\n"
        f"💬 {comment_cta} Drop a 😂 below!\n\n"
        f"💡 {lesson}"
        f"{tease_block}\n\n"
        f"{fb_hashtag_line}"
    )[:MAX_REELS_CAPTION_LEN]

    youtube_comment_cta = build_zinker_comment_cta(ep, story)

    return {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": instagram_caption,
        "facebook_caption": facebook_caption,
        "youtube_comment_cta": youtube_comment_cta,
        "series_badge": badge,
        "next_tease": next_tease,
        "playlist_url": playlist_url,
        "hashtags": hashtags,
    }


__all__ = [
    "build_v2_metadata",
    "build_zinker_comment_cta",
    "format_zinker_saveable_caption",
    "resolve_zinker_continuity",
]
