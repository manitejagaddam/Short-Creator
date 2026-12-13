"""Metadata builder for Zinker Shorts / Reels.

Public copy is aimed at Indian teens and college students (relatable school/college/friend comedy),
is honest about what the video is, and NEVER contains a character proper name. Every public string
passes through `zinker.name_scrub` and the final result is gated by `assert_nameless`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from zinker.config import DEFAULT_PLAYLIST_NAME, LEGACY_PLAYLIST_NAMES, TRACK_PLAYLISTS
from zinker.name_scrub import (
    assert_nameless,
    scrub_multiline,
    scrub_text,
)

CHANNEL_NAME = "Zinker"
PLAYLIST_NAME = DEFAULT_PLAYLIST_NAME
MAX_YT_TITLE_LEN = 66  # YouTube truncates around 70 on mobile; no ` #shorts` suffix any more
MAX_YT_TAGS_JOINED_LEN = 460
MAX_REELS_CAPTION_LEN = 2200

_REPO_ROOT = Path(__file__).resolve().parent.parent
_ZINKER_PLAYLISTS_FILE = _REPO_ROOT / "zinker" / "data" / "playlists.json"

_SLOT_TRACK = {"morning_0900": "daily_short", "afternoon_1430": "cringe_tease", "evening_2000": "comedy_long"}

_TRACK_HASHTAGS: dict[str, list[str]] = {
    "daily_short": ["#RelatableComedy", "#CollegeLife"],
    "cringe_tease": ["#FriendRoast", "#DesiHumor"],
    "comedy_long": ["#FunnyShorts", "#SchoolLife"],
}
_TRACK_KEYWORDS: dict[str, str] = {
    "daily_short": "relatable Indian school and college life",
    "cringe_tease": "friends roasting each other (cringe, desi humor, group chat energy)",
    "comedy_long": "chaotic Indian school and college life",
}

_DEFAULT_TITLE = "You Have Done This Too, Admit It"


def _clean_text(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _strip_names(text: Any) -> str:
    """Single-line name scrub (kept as an importable name for plugin/uploaders)."""
    return _clean_text(scrub_text(str(text or "")))


def _strip_names_multiline(text: Any) -> str:
    return scrub_multiline(str(text or "")).strip()


def _safe_load_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _track_of(ep: dict[str, Any]) -> str:
    mode = str(ep.get("runtime_mode") or "").strip().lower()
    if mode in _TRACK_HASHTAGS:
        return mode
    return _SLOT_TRACK.get(str(ep.get("slot") or "").strip().lower(), "daily_short")


def _format_yt_title(raw_title: str) -> str:
    """Nameless curiosity title <= MAX_YT_TITLE_LEN chars. No hashtags (the #Shorts tag lives in the description)."""
    base = _strip_names(raw_title)
    base = re.sub(r"\s*#\w+", "", base).strip(" -|:")
    base = re.sub(r"\s*\(?\bpart\s+\d+(\s+of\s+\d+)?\)?", "", base, flags=re.IGNORECASE).strip(" -|:")
    if not base:
        base = _DEFAULT_TITLE
    if len(base) > MAX_YT_TITLE_LEN:
        clipped = base[:MAX_YT_TITLE_LEN].rsplit(" ", 1)[0].rstrip(" ,;:-")
        if len(clipped) < 18:
            clipped = base[:MAX_YT_TITLE_LEN].rstrip()
        if base.endswith("?!") and len(clipped) + 2 <= MAX_YT_TITLE_LEN:
            clipped = f"{clipped}?!"
        elif base.endswith("?") and len(clipped) + 1 <= MAX_YT_TITLE_LEN:
            clipped = f"{clipped}?"
        base = clipped
    return base


def _build_hashtags(ep: dict[str, Any]) -> list[str]:
    """3-5 targeted hashtags (YouTube ignores all hashtags when there are more than 15 and the first 3 show above the title)."""
    track = _track_of(ep)
    tags = ["#Shorts", "#Zinker", "#StickmanComedy", *_TRACK_HASHTAGS.get(track, [])]
    out: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            out.append(tag)
    return out[:5]


def _build_youtube_tags(ep: dict[str, Any], hashtags: list[str]) -> list[str]:
    track = _track_of(ep)
    candidates = [
        "stickman comedy",
        "stick figure animation",
        "indian college comedy",
        "relatable shorts",
        "school life comedy",
        "funny shorts india",
        "desi humor",
        "friend group comedy",
        "doodle animation",
        "zinker",
    ]
    if track == "cringe_tease":
        candidates.insert(2, "friend roast")
    if track == "comedy_long":
        candidates.insert(2, "funny skit")
    for h in hashtags:
        clean = _strip_names(h.lstrip("#"))
        if clean and clean.lower() != "shorts":
            candidates.append(re.sub(r"([a-z])([A-Z])", r"\1 \2", clean).lower())
    candidates.append("shorts")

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


def _estimate_duration_sec(story: dict[str, Any] | None, ep: dict[str, Any], duration_sec: float | None) -> int:
    """Real duration when known (audio_info total), else the story's scene-timing sum; 0 when unknown."""
    for cand in (duration_sec, (story or {}).get("total_duration"), ep.get("duration_sec")):
        try:
            val = float(cand)
        except (TypeError, ValueError):
            continue
        if val > 0:
            return int(round(val))
    scenes = (story or {}).get("scenes") or []
    total = 0.0
    for sc in scenes:
        if isinstance(sc, dict):
            try:
                total += float(sc.get("duration_hint") or 0.0) + float(sc.get("pause_after_sec") or 0.0)
            except (TypeError, ValueError):
                continue
    return int(round(total)) if total > 0 else 0


def _duration_phrase(seconds: int) -> str:
    if seconds <= 0:
        return "short"
    rounded = int(round(seconds / 5.0) * 5)
    return f"{max(rounded, 15)}-second"


def resolve_zinker_continuity(
    ep: dict[str, Any],
    story: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve the (per-track) playlist for an episode.

    Episodes are standalone skits published out of order, so there is NO `Part X of Y` badge and no
    next-episode tease any more; `continuity_badge` / `next_tease` are kept in the result as empty strings
    for older importers.
    """
    pl_doc = _safe_load_json(_ZINKER_PLAYLISTS_FILE)
    playlists = pl_doc.get("playlists") if isinstance(pl_doc.get("playlists"), list) else []
    ep_pl_key = str(ep.get("playlist_key") or ep.get("playlist_slug") or "").strip()
    ep_pl_name = _strip_names(ep.get("playlist_name") or "")

    matched_pl: dict[str, Any] | None = None
    for pl in playlists:
        if not isinstance(pl, dict):
            continue
        if ep_pl_key and ep_pl_key in {str(pl.get("key") or ""), str(pl.get("slug") or "")}:
            matched_pl = pl
            break
        if ep_pl_name and _strip_names(pl.get("playlist_name")) == ep_pl_name:
            matched_pl = pl
            break

    playlist_name = ep_pl_name or _strip_names((matched_pl or {}).get("playlist_name"))
    if not playlist_name:
        track_pl = TRACK_PLAYLISTS.get(_track_of(ep))
        playlist_name = track_pl[1] if track_pl else DEFAULT_PLAYLIST_NAME
    # Legacy names are lookup-only aliases; they still resolve for episodes that carry them.
    playlist_id = str(ep.get("youtube_playlist_id") or (matched_pl or {}).get("youtube_playlist_id") or "").strip()
    playlist_url = (
        str(ep.get("youtube_playlist_url") or (matched_pl or {}).get("youtube_playlist_url") or "").strip()
        or (f"https://www.youtube.com/playlist?list={playlist_id}" if playlist_id else "")
    )
    return {
        "part_num": 0,
        "total_parts": 0,
        "continuity_badge": "",
        "playlist_name": playlist_name,
        "playlist_id": playlist_id,
        "playlist_url": playlist_url,
        "next_tease": "",
        "legacy_playlist": playlist_name in LEGACY_PLAYLIST_NAMES,
    }


def build_zinker_comment_cta(
    ep: dict[str, Any] | None = None,
    story: dict[str, Any] | None = None,
    *,
    title: str = "",
    description: str = "",
    tags: list[str] | None = None,
) -> str:
    """Pinned-comment prompt: one concrete question (poll or tag), nameless."""
    ep_data = dict(ep or {})
    story_data = dict(story or {})
    track = _track_of(ep_data) if ep_data else "daily_short"

    explicit = _strip_names(
        story_data.get("comment_cta") or ep_data.get("youtube_comment_cta") or ep_data.get("comment_cta") or ""
    )
    if explicit:
        return explicit
    if track == "cringe_tease":
        return "Which one are you in your group: the roaster or the one getting roasted? Reply A or B."
    if track == "comedy_long":
        return "Rate the chaos out of 10. Did you see the ending coming?"
    return "Be honest: have you done this too? Tell us your version."


def format_zinker_saveable_caption(
    caption: str,
    *,
    continuity_badge: str = "",
    next_tease: str = "",
    lesson: str = "",
) -> str:
    """Nameless IG/FB caption with a save cue appended once (badge / tease are ignored: no fake serialization)."""
    text = _strip_names_multiline(caption)
    if not text:
        return text
    lines = text.splitlines()
    tail_tags = ""
    if lines and lines[-1].strip().startswith("#"):
        tail_tags = lines.pop().strip()
    body = "\n".join(lines).strip()
    if "save" not in body.lower():
        body = f"{body}\n\nSave this for your group chat."
    out = f"{body}\n\n{tail_tags}" if tail_tags else body
    return _strip_names_multiline(out)[:MAX_REELS_CAPTION_LEN]


def _hook_sentence(hook: str, title: str) -> str:
    h = _strip_names(hook) or _strip_names(title)
    h = re.sub(r"\s*#\w+", "", h).strip()
    if len(h) > 150:
        h = h[:150].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
    if h and h[-1] not in ".?!\"'":
        h += "."
    return h


def build_v2_metadata(
    ep: dict[str, Any],
    story: dict[str, Any],
    *,
    duration_sec: float | None = None,
) -> dict[str, Any]:
    """Build nameless YouTube Shorts, Reels and comment metadata. Final gate: `assert_nameless`."""
    story = story or {}
    track = _track_of(ep)
    raw_title = _strip_names(story.get("title") or ep.get("title") or _DEFAULT_TITLE)
    hook = _hook_sentence(story.get("hook") or ep.get("hook") or ep.get("hook_line") or "", raw_title)
    lesson = _strip_names(story.get("lesson") or ep.get("lesson") or "")
    if len(lesson) > 140:
        lesson = ""

    continuity = resolve_zinker_continuity(ep, story)
    playlist_name = continuity["playlist_name"]
    playlist_url = continuity["playlist_url"]

    youtube_title = _format_yt_title(raw_title)
    hashtags = _build_hashtags(ep)
    hashtag_line = " ".join(hashtags)
    youtube_tags = _build_youtube_tags(ep, hashtags)

    comment_cta = _strip_names(
        story.get("comment_cta") or ep.get("comment_cta") or build_zinker_comment_cta(ep, story)
    )
    secs = _estimate_duration_sec(story, ep, duration_sec)
    dur = _duration_phrase(secs)
    kind = _TRACK_KEYWORDS.get(track, _TRACK_KEYWORDS["daily_short"])

    desc_parts = [
        f"{hook} A {dur} stickman comedy about {kind}.",
        f"{comment_cta}",
    ]
    if lesson:
        desc_parts.append(f"Real talk: {lesson}")
    playlist_line = f"More like this: {playlist_name}" + (f" - {playlist_url}" if playlist_url else "")
    desc_parts.append(playlist_line)
    desc_parts.append(hashtag_line)
    youtube_description = _strip_names_multiline("\n\n".join(p for p in desc_parts if p))

    dur_cap = f"{secs}-sec" if secs > 0 else "short"
    instagram_caption = _strip_names_multiline(
        f"{hook}\n\n"
        f"{comment_cta}\n\n"
        f"Save this {dur_cap} doodle story and send it to the friend who needs to see it.\n\n"
        f"{hashtag_line}"
    )[:MAX_REELS_CAPTION_LEN]

    fb_hashtags = [t for t in hashtags if t.lower() != "#shorts"][:4]
    facebook_caption = _strip_names_multiline(
        f"{hook}\n\n"
        f"{comment_cta}\n\n"
        f"{' '.join(fb_hashtags)}"
    )[:MAX_REELS_CAPTION_LEN]

    meta = {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": instagram_caption,
        "facebook_caption": facebook_caption,
        "youtube_comment_cta": comment_cta,
        "series_badge": "",
        "next_tease": "",
        "playlist_url": playlist_url,
        "playlist_name": playlist_name,
        "hashtags": hashtags,
    }
    assert_nameless(meta)
    return meta


def _format_timestamp(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    return f"{sec // 60}:{sec % 60:02d}"


def build_long_episode_metadata(
    ep: dict[str, Any],
    story: dict[str, Any],
    *,
    scenes_timing: list[dict[str, Any]] | None = None,
    duration_sec: float | None = None,
    playlist_name: str = "Zinker Comedy Specials",
) -> dict[str, Any]:
    """Build nameless YouTube Video (non-Short, with Timestamp Chapters), IG Reels, and FB metadata."""
    story = story or {}
    raw_title = _strip_names(story.get("title") or ep.get("title") or _DEFAULT_TITLE)
    youtube_title = _format_yt_title(raw_title)
    hook = _hook_sentence(story.get("hook") or ep.get("hook") or "", raw_title)
    comment_cta = _strip_names(
        story.get("comment_cta") or ep.get("comment_cta") or "Which act hit closest to your group? Tell us below!"
    )

    # Build YouTube Timestamp Chapters (never #Shorts!)
    scenes = [s for s in (story.get("scenes") or []) if isinstance(s, dict)]
    chapter_lines: list[str] = []
    if scenes_timing and len(scenes_timing) == len(scenes):
        last_act = ""
        for sc, tm in zip(scenes, scenes_timing):
            act = _strip_names(sc.get("act") or "")
            chap = _strip_names(sc.get("chapter_title") or sc.get("name") or "")
            label = f"{act} - {chap}" if (act and act != last_act and chap) else (chap or act)
            if not chapter_lines or (act and act != last_act):
                ts = _format_timestamp(0.0 if not chapter_lines else float(tm.get("start") or 0.0))
                if label:
                    chapter_lines.append(f"{ts} {label[:55]}")
                last_act = act

    secs = _estimate_duration_sec(story, ep, duration_sec)
    yt_hashtags = ["#Zinker", "#StickmanComedy", "#IndianComedy", "#CollegeLife", "#AnimatedStory"]
    ig_hashtags = ["#Zinker", "#StickmanComedy", "#IndianComedy", "#CollegeLife", "#ReelsIndia"]

    desc_parts = [
        f"{hook} Full {max(1, secs // 60)}-minute stickman comedy special about Indian school, college and friend-group chaos.",
        comment_cta,
    ]
    if chapter_lines:
        desc_parts.append("Chapters:\n" + "\n".join(chapter_lines))
    desc_parts.append(f"Playlist: {playlist_name}")
    desc_parts.append(" ".join(yt_hashtags))
    youtube_description = _strip_names_multiline("\n\n".join(p for p in desc_parts if p))

    youtube_tags = [
        "stickman comedy",
        "stick figure animation",
        "indian college comedy",
        "school life comedy",
        "desi humor",
        "animated comedy story",
        "doodle animation",
        "zinker comedy special",
    ]
    youtube_tags = [_strip_names(t) for t in youtube_tags if _strip_names(t)]

    instagram_caption = _strip_names_multiline(
        f"{hook}\n\n"
        f"{comment_cta}\n\n"
        "Save this full stickman special & send it to your group chat!\n\n"
        + " ".join(ig_hashtags)
    )[:MAX_REELS_CAPTION_LEN]

    facebook_caption = _strip_names_multiline(
        f"{hook}\n\n"
        f"{comment_cta}\n\n"
        + " ".join(yt_hashtags[:4])
    )[:MAX_REELS_CAPTION_LEN]

    meta = {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": instagram_caption,
        "facebook_caption": facebook_caption,
        "youtube_comment_cta": comment_cta,
        "playlist_name": _strip_names(playlist_name),
        "hashtags": yt_hashtags,
    }
    assert_nameless(meta)
    return meta


__all__ = [
    "build_long_episode_metadata",
    "build_v2_metadata",
    "build_zinker_comment_cta",
    "format_zinker_saveable_caption",
    "resolve_zinker_continuity",
]
