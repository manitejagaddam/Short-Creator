"""Upload metadata builder for Tiny Genius Kids Shorts & Instagram Reels.

Builds and normalizes kid-safe, high-CTR metadata for YouTube Shorts and
Instagram Reels (`Tiny Genius`, `@tiny_genius_001`). Prefers pre-populated
fields in `data/episodes_status.json` and generates rich topic-aware defaults
when any field is missing.
"""

from __future__ import annotations

import re
from typing import Any

BRAND_NAME = "Tiny Genius"
INSTAGRAM_HANDLE = "@tiny_genius_001"
MAX_YT_TITLE_LEN = 75
MAX_YT_TAGS_JOINED_LEN = 460

_SERIES_PROFILES: dict[str, dict[str, Any]] = {
    "Series 1": {
        "emoji": "🏛️",
        "short_name": "Indian History, Culture & Legends",
        "base_tags": [
            "indian history for kids",
            "ancient india",
            "indian culture",
            "stories for kids",
            "indian legends",
            "history shorts",
        ],
        "base_hashtags": [
            "#IndianHistory",
            "#AncientIndia",
            "#IndianCulture",
            "#HistoryForKids",
            "#HeritageStories",
        ],
        "question_prompt": "What part of ancient India's story surprised your little explorer most?",
    },
    "Series 2": {
        "emoji": "🚀",
        "short_name": "Space & Cosmic Adventures",
        "base_tags": [
            "space for kids",
            "planets for kids",
            "solar system",
            "astronomy for kids",
            "cosmos facts",
            "science shorts",
        ],
        "base_hashtags": [
            "#SpaceForKids",
            "#SolarSystem",
            "#AstronomyForKids",
            "#CosmicWonder",
            "#PlanetsForKids",
        ],
        "question_prompt": "If your family could visit one place in space tonight, where would you blast off to?",
    },
    "Series 3": {
        "emoji": "🦁",
        "short_name": "Amazing Animals & Wild Nature",
        "base_tags": [
            "animals for kids",
            "animal facts",
            "wildlife for kids",
            "nature facts",
            "amazing animals",
            "science shorts",
        ],
        "base_hashtags": [
            "#AnimalsForKids",
            "#AnimalFacts",
            "#WildNature",
            "#NatureLovers",
            "#WildlifeWonder",
        ],
        "question_prompt": "Which animal superpower from today's story would your child love to try for a day?",
    },
    "Series 4": {
        "emoji": "💡",
        "short_name": "Cool Inventions & Genius Makers",
        "base_tags": [
            "inventions for kids",
            "how things work",
            "genius inventors",
            "stem for kids",
            "cool science",
            "engineering for kids",
        ],
        "base_hashtags": [
            "#InventionsForKids",
            "#HowThingsWork",
            "#STEMForKids",
            "#YoungInventors",
            "#EngineeringKids",
        ],
        "question_prompt": "If your kid could invent one helpful gadget for home tomorrow, what would it do?",
    },
    "Series 5": {
        "emoji": "🔬",
        "short_name": "Human Body & Everyday Science",
        "base_tags": [
            "human body for kids",
            "everyday science",
            "why questions kids",
            "science for kids",
            "fun science facts",
            "curious kids",
        ],
        "base_hashtags": [
            "#ScienceForKids",
            "#HumanBody",
            "#EverydayScience",
            "#WhyQuestions",
            "#STEMLearning",
        ],
        "question_prompt": "What everyday 'why?' question has your child asked you lately?",
    },
    "Series 6": {
        "emoji": "🌍",
        "short_name": "World Wonders & Ancient Civilizations",
        "base_tags": [
            "world wonders",
            "ancient civilizations",
            "world history for kids",
            "famous landmarks",
            "geography for kids",
            "history shorts",
        ],
        "base_hashtags": [
            "#WorldWonders",
            "#AncientCivilizations",
            "#GeographyForKids",
            "#HistoryForKids",
            "#WorldLandmarks",
        ],
        "question_prompt": "Which ancient wonder from around the world would your kid love to explore in person?",
    },
}

_COMMON_YT_TAGS = [
    "tiny genius",
    "kids learning",
    "educational shorts",
    "fun facts for kids",
    "kids education",
    "bedtime facts",
    "learning for kids",
    "youtube shorts kids",
]

_COMMON_IG_HASHTAGS = [
    "#TinyGenius",
    "#KidsLearning",
    "#FunFactsForKids",
    "#CuriousMinds",
    "#EarlyLearning",
    "#HomeschoolIdeas",
    "#ParentingTips",
    "#SmartScreenTime",
    "#LearningIsFun",
    "#KidsEducation",
    "#StorytimeReels",
    "#LittleExplorers",
    "#ParentsOfInstagram",
]

_STOPWORDS = {
    "about", "after", "ancient", "around", "because", "before", "build", "built",
    "could", "didn", "doesn", "during", "every", "first", "from", "giant",
    "have", "inside", "into", "just", "know", "like", "little", "made", "make",
    "more", "never", "only", "over", "people", "really", "single", "still",
    "story", "than", "that", "their", "them", "there", "these", "they", "this",
    "through", "today", "used", "wait", "what", "when", "where", "which",
    "while", "with", "without", "world", "would", "year", "years", "your",
}


def _series_profile(series: str) -> dict[str, Any]:
    for prefix, prof in _SERIES_PROFILES.items():
        if series.startswith(prefix):
            return prof
    return _SERIES_PROFILES["Series 1"]


def _clean_title_core(title: str) -> str:
    core = re.sub(r"\s*#shorts\b", "", title.strip(), flags=re.IGNORECASE).strip()
    return core


def format_youtube_title(raw_title: str, emoji: str = "") -> str:
    """Return a punchy YouTube Shorts title <= 75 chars ending with `#shorts`."""
    suffix = " #shorts"
    core = _clean_title_core(raw_title)
    has_leading_emoji = bool(core) and ord(core[0]) > 127
    if emoji and not has_leading_emoji and not core.startswith(emoji):
        candidate = f"{emoji} {core}"
    else:
        candidate = core

    max_core = MAX_YT_TITLE_LEN - len(suffix)
    if len(candidate) > max_core:
        # Try without emoji first if that avoids truncation, else trim on word boundary.
        if len(core) <= max_core:
            candidate = core
        else:
            trimmed = candidate[: max_core - 1].rsplit(" ", 1)[0].rstrip(" ,;:-(")
            candidate = (trimmed if trimmed else candidate[: max_core - 1]) + "…"
    return f"{candidate}{suffix}"


def _extract_topic_keywords(ep: dict[str, Any], max_kw: int = 6) -> list[str]:
    text = f"{ep.get('title', '')} {ep.get('takeaway', '')}".lower()
    words = re.findall(r"[a-z][a-z0-9'-]{2,}", text)
    seen: set[str] = set()
    keywords: list[str] = []
    for w in words:
        w_clean = w.strip("'-")
        if len(w_clean) < 4 or w_clean in _STOPWORDS or w_clean in seen:
            continue
        seen.add(w_clean)
        keywords.append(w_clean)
        if len(keywords) >= max_kw:
            break
    return keywords


def normalize_youtube_tags(raw_tags: list[str], fallback_tags: list[str] | None = None) -> list[str]:
    """Deduplicate tags (12-16 target) while keeping joined char length <= 460."""
    combined = list(raw_tags) + (list(fallback_tags) if fallback_tags else [])
    deduped: list[str] = []
    seen: set[str] = set()
    total_len = 0

    for tag in combined:
        clean = re.sub(r"\s+", " ", str(tag).strip().lstrip("#"))
        if not clean:
            continue
        key = clean.lower()
        if key in seen:
            continue
        added_len = len(clean) + (1 if deduped else 0)
        if total_len + added_len > MAX_YT_TAGS_JOINED_LEN:
            continue
        seen.add(key)
        deduped.append(clean)
        total_len += added_len
        if len(deduped) >= 16:
            break
    return deduped


def _format_default_yt_description(ep: dict[str, Any], prof: dict[str, Any]) -> str:
    hook = str(ep.get("hook", "")).strip().replace("*", "")
    takeaway = str(ep.get("takeaway", "")).strip().replace("*", "")
    series_name = prof["short_name"]
    hashtags = " ".join(["#shorts", "#TinyGenius", "#KidsEducation"] + prof["base_hashtags"][:3])
    return (
        f"{prof['emoji']} {BRAND_NAME} | {series_name}\n"
        f"{hook}\n"
        f"• Kid-Friendly Takeaway: {takeaway}\n"
        f"• Built for curious minds ages 4–10! Follow {BRAND_NAME} for 2 daily mini-adventures.\n"
        f"{hashtags}"
    )


def _format_default_ig_caption(ep: dict[str, Any], prof: dict[str, Any]) -> str:
    hook = str(ep.get("hook", "")).strip().replace("*", "")
    takeaway = str(ep.get("takeaway", "")).strip().replace("*", "")
    title_core = _clean_title_core(str(ep.get("title", "")))
    kw_tags = [f"#{w.capitalize()}" for w in _extract_topic_keywords(ep, max_kw=3)]

    all_hashtags: list[str] = []
    seen_h: set[str] = set()
    for tag in prof["base_hashtags"] + kw_tags + _COMMON_IG_HASHTAGS:
        norm = tag if tag.startswith("#") else f"#{tag}"
        if norm.lower() not in seen_h:
            seen_h.add(norm.lower())
            all_hashtags.append(norm)
        if len(all_hashtags) >= 16:
            break

    return (
        f"{prof['emoji']} {hook}\n\n"
        f"In today's {BRAND_NAME} story ({title_core}), {takeaway[0].lower() + takeaway[1:] if takeaway else 'kids discover something amazing.'} "
        f"Bite-sized wonder made for curious kids ages 4–10!\n\n"
        f"💬 Ask your child: {prof['question_prompt']}\n"
        f"🔖 Save this Reel for bedtime curiosity & follow {INSTAGRAM_HANDLE} for 2 new adventures every day!\n\n"
        + " ".join(all_hashtags)
    )


def build_upload_metadata(ep: dict[str, Any]) -> dict[str, Any]:
    """Return YouTube Shorts & Instagram Reels upload metadata for an episode dict.

    Uses pre-populated fields (`youtube_title`, `youtube_description`,
    `youtube_tags`, `instagram_caption`) when present and generates rich
    topic-aware defaults if any field is missing.
    """
    prof = _series_profile(str(ep.get("series", "")))

    raw_yt_title = str(ep.get("youtube_title") or "").strip()
    if raw_yt_title:
        youtube_title = format_youtube_title(raw_yt_title)
    else:
        youtube_title = format_youtube_title(str(ep.get("title") or "Tiny Genius Wonder Fact"), emoji=prof["emoji"])

    youtube_description = str(ep.get("youtube_description") or "").strip()
    if not youtube_description:
        youtube_description = _format_default_yt_description(ep, prof)

    raw_tags = ep.get("youtube_tags")
    if isinstance(raw_tags, list) and raw_tags:
        youtube_tags = normalize_youtube_tags([str(t) for t in raw_tags], fallback_tags=_COMMON_YT_TAGS)
    else:
        kw = _extract_topic_keywords(ep, max_kw=5)
        topic_tags = [f"{w} for kids" for w in kw[:3]] + kw[:2]
        youtube_tags = normalize_youtube_tags(
            topic_tags + prof["base_tags"],
            fallback_tags=_COMMON_YT_TAGS,
        )

    instagram_caption = str(ep.get("instagram_caption") or "").strip()
    if not instagram_caption:
        instagram_caption = _format_default_ig_caption(ep, prof)

    return {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": instagram_caption,
    }
