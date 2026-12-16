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
MAX_YT_TITLE_LEN = 66  # visible length including ` #shorts`
MAX_YT_TAGS_JOINED_LEN = 460
MAX_REELS_CAPTION_LEN = 2200
MAX_YT_DESC_HASHTAGS = 14  # YouTube ignores all hashtags if >15; first 3 show above title
MAX_IG_HASHTAGS = 18
MAX_FB_HASHTAGS = 10

_REPO_ROOT = Path(__file__).resolve().parent.parent
_ZINKER_PLAYLISTS_FILE = _REPO_ROOT / "zinker" / "data" / "playlists.json"

_SLOT_TRACK = {"morning_0900": "daily_short", "afternoon_1430": "cringe_tease", "evening_2000": "comedy_long"}

_TRACK_HASHTAGS: dict[str, list[str]] = {
    "daily_short": ["#RelatableComedy", "#CollegeLife", "#DailyLife", "#SchoolLife"],
    "cringe_tease": ["#FriendRoast", "#DesiHumor", "#RelatableFriends", "#TagYourFriend"],
    "comedy_long": ["#FunnyShorts", "#SchoolLife", "#ComedySkit", "#CollegeLife"],
}
_TRACK_KEYWORDS: dict[str, str] = {
    "daily_short": "relatable Indian school and college life",
    "cringe_tease": "friends roasting each other (cringe, desi humor, group chat energy)",
    "comedy_long": "chaotic Indian school and college life",
}

_YT_DISCOVERY_HASHTAGS = [
    "#Relatable",
    "#IndianComedy",
    "#AnimatedShorts",
    "#DoodleAnimation",
    "#YouTubeShorts",
    "#ComedyShorts",
    "#StickFigure",
    "#FunnyVideo",
    "#DesiHumor",
    "#ViralShorts",
]
_IG_DISCOVERY_HASHTAGS = [
    "#AnimatedShorts",
    "#DoodleAnimation",
    "#ReelsIndia",
    "#TrendingReels",
    "#RelatableReels",
    "#IndianComedy",
    "#DesiHumor",
    "#CollegeLife",
    "#SchoolComedy",
    "#TagYourFriend",
    "#SaveThisReel",
    "#ReelsInstagram",
    "#FunnyReels",
    "#ComedyShorts",
    "#Shorts",
]
_FB_DISCOVERY_HASHTAGS = [
    "#ComedyReels",
    "#RelatableComedy",
    "#IndianComedy",
    "#DesiHumor",
    "#FunnyReels",
    "#CollegeLife",
    "#SchoolLife",
    "#DoodleAnimation",
    "#TagYourFriend",
]

_TOPIC_STOPWORDS = {
    "about", "after", "always", "another", "around", "before", "behind", "between",
    "buddy", "class", "comedy", "could", "couldn", "didn", "doesn", "don", "every",
    "everyone", "first", "friend", "friends", "from", "funny", "giant", "group",
    "hadn", "hasn", "have", "haven", "into", "isn", "just", "like", "minute",
    "never", "only", "over", "people", "really", "right", "runs", "short", "shorts",
    "shouldn", "someone", "something", "still", "story", "that", "their", "them",
    "then", "there", "these", "they", "this", "three", "turns", "wasn", "watch",
    "weren", "what", "when", "where", "which", "while", "with", "would", "wouldn",
    "your", "zinker", "stickman", "doodle", "indian",
}

_DEFAULT_TITLE = "You Have Done This Too, Admit It"
_SILENT_DM_TRIGGER = "Don't tag them—just send this silently 👀"
_LEAD_HASHTAGS = ("#IndianComedy", "#RelatableComedy", "#StickmanComedy")

_PART_LINE_RE = re.compile(
    r"^\s*(?:(?:⏭\uFE0F?\s*)?Next up\s*\(Part\s+\d+(?:\s+of\s+\d+)?\).*|"
    r"(?:📺\s*)?(?:\[\s*|\(\s*)?Part\s+\d+(?:\s+of\s+\d+)?(?:\s*\]|\s*\))?\s*[:\-—]*\s*$|"
    r"Series finale!\s*Binge from Part 1.*|"
    r"(?:📌\s*|💡\s*)?Saveable\s+30-Sec\s+Fact\s*[:\-—|•]*\s*$)",
    re.IGNORECASE,
)
_PART_INLINE_RE = re.compile(
    r"(?:(?:⏭\uFE0F?\s*)?Next up\s*\(Part\s+\d+(?:\s+of\s+\d+)?\)[^\n|•]*|"
    r"\[\s*Part\s+\d+(?:\s+of\s+\d+)?\s*\]|\(\s*Part\s+\d+(?:\s+of\s+\d+)?\s*\)|"
    r"📺\s*Part\s+\d+(?:\s+of\s+\d+)?|\bPart\s+\d+(?:\s+of\s+\d+)?\b|"
    r"Saveable\s+30-Sec\s+Fact\s*[:\-—|•]*\s*|"
    r"Parent/Teacher\s+Prompt\s*[:\-—]*\s*)",
    re.IGNORECASE,
)


def _strip_part_bloat(text: Any) -> str:
    """Remove `Part N`, `[Part X of Y]`, `Next up`, and legacy boilerplate."""
    if not text:
        return ""
    kept: list[str] = []
    for raw_line in str(text).splitlines():
        if _PART_LINE_RE.match(raw_line):
            continue
        cleaned = _PART_INLINE_RE.sub("", raw_line).strip()
        cleaned = re.sub(r"^\s*[|•\-—:]+\s*", "", cleaned)
        cleaned = re.sub(r"\s*[|•]+\s*$", "", cleaned).strip()
        cleaned = re.sub(r" {2,}", " ", cleaned)
        if cleaned or (kept and kept[-1] != ""):
            kept.append(cleaned)
    out = "\n".join(kept).strip()
    return re.sub(r"\n{3,}", "\n\n", out)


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


def _format_yt_title(raw_title: str, *, include_shorts_tag: bool = True) -> str:
    """Nameless curiosity title <= MAX_YT_TITLE_LEN chars, ending with ` #shorts` for Shorts."""
    base = _strip_names(_strip_part_bloat(raw_title))
    base = re.sub(r"\s*#\w+", "", base).strip(" -|:")
    base = re.sub(r"\s*[\(\[]?\bpart\s+\d+(\s+of\s+\d+)?[\)\]]?", "", base, flags=re.IGNORECASE).strip(" -|:")
    if not base:
        base = _DEFAULT_TITLE
    suffix = " #shorts" if include_shorts_tag else ""
    max_base = MAX_YT_TITLE_LEN - len(suffix)
    if len(base) > max_base:
        clipped = base[:max_base].rsplit(" ", 1)[0].rstrip(" ,;:-")
        if len(clipped) < 18:
            clipped = base[:max_base].rstrip()
        if base.endswith("?!") and len(clipped) + 2 <= max_base:
            clipped = f"{clipped}?!"
        elif base.endswith("?") and len(clipped) + 1 <= max_base:
            clipped = f"{clipped}?"
        base = clipped
    return f"{base}{suffix}"


def _extract_topic_keywords(
    ep: dict[str, Any],
    story: dict[str, Any] | None = None,
    max_kw: int = 6,
) -> list[str]:
    """Extract clean, nameless topic keywords from episode/story fields."""
    story_data = story or {}
    parts: list[str] = [
        str(ep.get("title") or ""),
        str(story_data.get("title") or ""),
        str(ep.get("trend_topic") or ""),
        str(ep.get("genre") or ""),
        str(ep.get("setting_hint") or ""),
        str(ep.get("hook") or ep.get("hook_line") or story_data.get("hook") or ""),
        str(ep.get("problem") or ""),
        str(ep.get("twist") or story_data.get("twist") or ""),
    ]
    for p in ep.get("props_used") or []:
        parts.append(str(p).replace("_", " "))
    blob = _strip_names(" ".join(parts)).lower()
    out: list[str] = []
    seen: set[str] = set()
    for raw_word in re.findall(r"[a-z][a-z0-9'-]{3,}", blob):
        clean_word = raw_word.split("'")[0].strip("-")
        if len(clean_word) < 4 or clean_word in _TOPIC_STOPWORDS or clean_word in seen:
            continue
        seen.add(clean_word)
        out.append(clean_word)
        if len(out) >= max_kw:
            break
    return out


def _dedupe_hashtags(candidates: list[str], limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        clean = _strip_names(str(raw or "").strip())
        clean = re.sub(r"[^A-Za-z0-9_]", "", clean.lstrip("#"))
        if not clean:
            continue
        tag = f"#{clean}"
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(tag)
        if len(out) >= limit:
            break
    return out


def _build_hashtags(
    ep: dict[str, Any],
    story: dict[str, Any] | None = None,
    *,
    platform: str = "youtube",
) -> list[str]:
    """Build targeted + high-reach hashtags starting with `#IndianComedy #RelatableComedy #StickmanComedy`."""
    track = _track_of(ep)
    topic_tags = [f"#{kw.capitalize()}" for kw in _extract_topic_keywords(ep, story, max_kw=5)]
    track_tags = _TRACK_HASHTAGS.get(track, [])
    lead_tags = ["#IndianComedy", "#RelatableComedy", "#StickmanComedy"]
    common_tags = [*lead_tags, "#shorts", "#comedy", "#reel", "#stickman"]

    if platform == "instagram":
        candidates = [*common_tags, "#Zinker", *track_tags, *topic_tags, *_IG_DISCOVERY_HASHTAGS]
        return _dedupe_hashtags(candidates, MAX_IG_HASHTAGS)
    if platform == "facebook":
        fb_common = [t for t in common_tags if t.lower() != "#shorts"]
        fb_track = [t for t in track_tags if t.lower() != "#shorts"]
        candidates = [*fb_common, "#Zinker", *fb_track, *topic_tags, *_FB_DISCOVERY_HASHTAGS]
        return _dedupe_hashtags(candidates, MAX_FB_HASHTAGS)
    # YouTube description: lead 3 niche tags first (shown above title), capped at 14 (< 15 YouTube ignore threshold)
    candidates = [*common_tags, "#Zinker", *track_tags, *topic_tags[:4], *_YT_DISCOVERY_HASHTAGS]
    return _dedupe_hashtags(candidates, MAX_YT_DESC_HASHTAGS)


def _build_youtube_tags(
    ep: dict[str, Any],
    hashtags: list[str],
    story: dict[str, Any] | None = None,
) -> list[str]:
    track = _track_of(ep)
    keywords = _extract_topic_keywords(ep, story, max_kw=6)
    ep_tags = [str(t).strip() for t in (ep.get("youtube_tags") or []) if str(t).strip()]
    candidates: list[str] = [
        *ep_tags,
        "stickman",
        "comedy",
        "reel",
        "shorts",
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
    for kw in keywords[:4]:
        candidates.append(f"{kw} comedy")
        candidates.append(f"{kw} shorts")
    for h in hashtags:
        clean = _strip_names(h.lstrip("#"))
        if clean and clean.lower() != "shorts":
            candidates.append(re.sub(r"([a-z])([A-Z])", r"\1 \2", clean).lower())
    candidates.extend([
        "stickman animation shorts",
        "relatable indian shorts",
        "comedy shorts india",
        "youtube shorts india",
        "tag your friend comedy",
        "hostel college comedy",
        "animated comedy shorts",
        "funny stickman video",
        "shorts",
    ])

    final_tags: list[str] = []
    seen: set[str] = set()
    total_len = 0
    for tag in candidates:
        t = _strip_names(_strip_part_bloat(tag))
        if not t or t.lower() in seen:
            continue
        added = len(t) + (1 if final_tags else 0)
        if total_len + added > MAX_YT_TAGS_JOINED_LEN:
            continue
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
    """Pinned-comment prompt: one clean single-line question or silent DM-share prompt, nameless."""
    del title, description, tags
    ep_data = dict(ep or {})
    story_data = dict(story or {})
    track = _track_of(ep_data) if ep_data else "daily_short"

    raw_explicit = story_data.get("comment_cta") or ep_data.get("youtube_comment_cta") or ep_data.get("comment_cta") or ""
    explicit = ""
    if raw_explicit:
        for raw_ln in _strip_part_bloat(raw_explicit).splitlines():
            ln = re.sub(r"(?:[▶▸►]\uFE0F?\s*)?(?:full\s+series\s+)?playlist\s*:\s*\S*|https?://\S+", "", raw_ln, flags=re.I)
            ln = _strip_names(ln).strip(" \t|•-")
            if ln:
                explicit = ln
                break

    if explicit:
        out = explicit
    elif track == "cringe_tease":
        out = f"{_SILENT_DM_TRIGGER} Who's the roaster in your group?"
    elif track == "comedy_long":
        out = f"{_SILENT_DM_TRIGGER} Rate the chaos out of 10."
    else:
        out = _SILENT_DM_TRIGGER
    assert_nameless({"comment_cta": out})
    return out


def format_zinker_saveable_caption(
    caption: str,
    *,
    continuity_badge: str = "",
    next_tease: str = "",
    lesson: str = "",
) -> str:
    """Nameless IG/FB caption with silent DM-share cue, lead hashtags, and zero Part N."""
    del continuity_badge, next_tease, lesson
    text = _strip_names_multiline(_strip_part_bloat(caption))
    if not text:
        return text
    lines = text.splitlines()
    raw_tail_tokens: list[str] = []
    if lines and lines[-1].strip().startswith("#"):
        raw_tail_tokens = [tok for tok in lines.pop().split() if tok.startswith("#")]
    body = _strip_part_bloat("\n".join(lines)).strip()
    if not body:
        return ""
    if "send this silently" not in body.lower():
        body = f"{body}\n\n{_SILENT_DM_TRIGGER}"
    tail_tags = " ".join(_dedupe_hashtags([*_LEAD_HASHTAGS, *raw_tail_tokens], MAX_IG_HASHTAGS))
    out = _strip_names_multiline(f"{body}\n\n{tail_tags}")[:MAX_REELS_CAPTION_LEN]
    assert_nameless({"caption": out})
    return out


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
    raw_title = _strip_names(_strip_part_bloat(ep.get("youtube_title") or story.get("title") or ep.get("title") or _DEFAULT_TITLE))
    hook = _hook_sentence(_strip_part_bloat(story.get("hook") or ep.get("hook") or ep.get("hook_line") or ""), raw_title)
    lesson = _strip_names(_strip_part_bloat(story.get("lesson") or ep.get("lesson") or ""))
    if len(lesson) > 140:
        lesson = ""

    continuity = resolve_zinker_continuity(ep, story)
    playlist_name = _strip_part_bloat(continuity["playlist_name"]) or PLAYLIST_NAME
    playlist_url = continuity["playlist_url"]

    youtube_title = _format_yt_title(raw_title, include_shorts_tag=True)
    yt_hashtags = _build_hashtags(ep, story, platform="youtube")
    ig_hashtags = _build_hashtags(ep, story, platform="instagram")
    fb_hashtags = _build_hashtags(ep, story, platform="facebook")
    youtube_tags = _build_youtube_tags(ep, yt_hashtags, story)

    comment_cta = build_zinker_comment_cta(ep, story)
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
    desc_parts.append(" ".join(yt_hashtags))
    youtube_description = _strip_names_multiline(_strip_part_bloat("\n\n".join(p for p in desc_parts if p)))

    ig_cta_line = comment_cta if "send this silently" in comment_cta.lower() else f"{comment_cta}\n\n{_SILENT_DM_TRIGGER}"
    instagram_caption = _strip_names_multiline(
        _strip_part_bloat(
            f"{hook}\n\n"
            f"{ig_cta_line}\n\n"
            f"{' '.join(ig_hashtags)}"
        )
    )[:MAX_REELS_CAPTION_LEN]

    fb_cta_line = comment_cta if "send this silently" in comment_cta.lower() else f"{comment_cta}\n\n{_SILENT_DM_TRIGGER}"
    facebook_caption = _strip_names_multiline(
        _strip_part_bloat(
            f"{hook}\n\n"
            f"{fb_cta_line}\n\n"
            f"{' '.join(fb_hashtags)}"
        )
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
        "hashtags": yt_hashtags,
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
    raw_title = _strip_names(_strip_part_bloat(story.get("title") or ep.get("title") or _DEFAULT_TITLE))
    youtube_title = _format_yt_title(raw_title, include_shorts_tag=False)
    hook = _hook_sentence(_strip_part_bloat(story.get("hook") or ep.get("hook") or ""), raw_title)
    comment_cta = build_zinker_comment_cta(
        ep,
        {**story, "comment_cta": story.get("comment_cta") or ep.get("comment_cta") or "Which act hit closest to your group? Tell us below!"},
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
    topic_tags = [f"#{kw.capitalize()}" for kw in _extract_topic_keywords(ep, story, max_kw=5)]
    yt_hashtags = _dedupe_hashtags(
        [
            *_LEAD_HASHTAGS,
            "#comedy",
            "#reel",
            "#stickman",
            "#Zinker",
            "#CollegeLife",
            "#AnimatedStory",
            "#DesiHumor",
            "#SchoolLife",
            "#DoodleAnimation",
            "#StickFigure",
            *topic_tags[:4],
        ],
        MAX_YT_DESC_HASHTAGS,
    )
    ig_hashtags = _dedupe_hashtags(
        [
            *_LEAD_HASHTAGS,
            "#comedy",
            "#reel",
            "#stickman",
            "#Zinker",
            "#CollegeLife",
            "#ReelsIndia",
            "#AnimatedStory",
            "#DesiHumor",
            "#SchoolComedy",
            "#DoodleAnimation",
            "#TrendingReels",
            "#RelatableReels",
            "#SaveThisReel",
            *topic_tags,
        ],
        MAX_IG_HASHTAGS,
    )
    fb_hashtags = _dedupe_hashtags(
        [
            *_LEAD_HASHTAGS,
            "#comedy",
            "#reel",
            "#stickman",
            "#Zinker",
            "#CollegeLife",
            "#DesiHumor",
            "#AnimatedStory",
            "#SchoolLife",
            *topic_tags[:3],
        ],
        MAX_FB_HASHTAGS,
    )

    clean_playlist = _strip_names(_strip_part_bloat(playlist_name))
    desc_parts = [
        f"{hook} Full {max(1, secs // 60)}-minute stickman comedy special about Indian school, college and friend-group chaos.",
        comment_cta,
    ]
    if chapter_lines:
        desc_parts.append("Chapters:\n" + "\n".join(chapter_lines))
    desc_parts.append(f"Playlist: {clean_playlist}")
    desc_parts.append(" ".join(yt_hashtags))
    youtube_description = _strip_names_multiline(_strip_part_bloat("\n\n".join(p for p in desc_parts if p)))

    youtube_tags = _build_youtube_tags(
        {
            **ep,
            "youtube_tags": [
                "stickman comedy",
                "stick figure animation",
                "indian college comedy",
                "school life comedy",
                "desi humor",
                "animated comedy story",
                "doodle animation",
                "zinker comedy special",
                "indian animated story",
                "stickman storytime",
            ],
        },
        [t for t in yt_hashtags if t.lower() != "#shorts"],
        story,
    )
    youtube_tags = [t for t in youtube_tags if t.lower() != "shorts"]

    long_cta = comment_cta if "send this silently" in comment_cta.lower() else f"{comment_cta}\n\n{_SILENT_DM_TRIGGER}"
    instagram_caption = _strip_names_multiline(
        _strip_part_bloat(
            f"{hook}\n\n"
            f"{long_cta}\n\n"
            + " ".join(ig_hashtags)
        )
    )[:MAX_REELS_CAPTION_LEN]

    facebook_caption = _strip_names_multiline(
        _strip_part_bloat(
            f"{hook}\n\n"
            f"{long_cta}\n\n"
            + " ".join(fb_hashtags)
        )
    )[:MAX_REELS_CAPTION_LEN]

    meta = {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": instagram_caption,
        "facebook_caption": facebook_caption,
        "youtube_comment_cta": comment_cta,
        "playlist_name": clean_playlist,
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
