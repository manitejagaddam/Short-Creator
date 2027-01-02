"""Upload metadata builder for Tiny Genius Kids Shorts & Instagram Reels.

Builds and normalizes kid-safe, high-CTR metadata for YouTube Shorts and
Instagram Reels (`Tiny Genius`, `@tiny_genius_001`). Prefers pre-populated
fields in `data/episodes_status.json` and generates rich topic-aware defaults
when any field is missing.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from core.publishing.hashtags import tagged_title
from core.shared.util import read_optional_json_object as _safe_load_json

BRAND_NAME = "Tiny Genius"
INSTAGRAM_HANDLE = "@tiny_genius_001"
MAX_YT_TITLE_LEN = 75  # visible chars including ` #shorts`
MAX_YT_TAGS_JOINED_LEN = 460
MAX_REELS_CAPTION_LEN = 2200
MAX_YT_DESC_HASHTAGS = 8

_TELUGU_CHAR_RE = re.compile(r"[\u0C00-\u0C7F]")
_WORD_TOKEN_RE = re.compile(r"[a-z][a-z0-9'-]{2,}|[\u0C00-\u0C7F]{2,}")
_BODY_TOKEN_RE = re.compile(r"[a-z][a-z0-9'-]{3,}|[\u0C00-\u0C7F]{3,}")
_OVERLAP_WORD_RE = re.compile(r"[a-z]{4,}|[\u0C00-\u0C7F]{3,}")

_ROOT_DIR = Path(__file__).resolve().parent
_PLAYLISTS_FILE = _ROOT_DIR / "data" / "playlists.json"
_EPISODES_FILE = _ROOT_DIR / "data" / "episodes_status.json"

_SERIES_PROFILES: dict[str, dict[str, Any]] = {
    "devotional_stories": {
        "emoji": "🪔",
        "short_name": "Telugu Devi Maa & Bhakti Kathalu",
        "base_tags": [
            "telugu kids stories",
            "telugu moral stories",
            "telugu devotional stories",
            "devi maa stories telugu",
            "indian god stories telugu",
            "tenglish facts for kids",
            "telugu bedtime stories",
        ],
        "base_hashtags": [
            "#TeluguStories",
            "#TeluguKids",
            "#DeviMaa",
            "#TeluguMoralStories",
            "#TeluguShorts",
        ],
        "question_prompt": "Ee pavitra Telugu katha lo mee pillalaki baga nachina brave or kind moment enti?",
        "quiz_template": (
            "🪔 Family Story Quiz on \"{subject}\"! Ee katha lo mee pillalaki edi baga nachindi: "
            "A) Quiet dhairyam (courage), leda B) Manchi budhi (kind wisdom)? Comment A or B! 👇"
        ),
    },
    "indian_history_wonders": {
        "emoji": "🏛️",
        "short_name": "Telugu & Bharata Charitra, Legends & Wonders",
        "base_tags": [
            "telugu kids stories",
            "telugu moral stories",
            "indian history telugu",
            "ancient india telugu",
            "world wonders telugu",
            "tenglish facts for kids",
            "telugu history shorts",
        ],
        "base_hashtags": [
            "#TeluguStories",
            "#TeluguFacts",
            "#IndianHistory",
            "#TeluguKids",
            "#TeluguShorts",
        ],
        "question_prompt": "Ee charitra katha chusaka, mee family ee prachina adbhutanni chudalani anukuntundi?",
        "quiz_template": (
            "🏛️ Time-Travel Quiz on \"{subject}\"! Okka roju olden days ki velthe meeru em chestaru: "
            "A) Master builders pani chustara, leda B) Pedda panditula secret adugutara? Vote A or B! 👇"
        ),
    },
    "animals_inventions": {
        "emoji": "🦁",
        "short_name": "Telugu Animals & Cool Inventions",
        "base_tags": [
            "telugu animal facts",
            "telugu science shorts",
            "tenglish facts for kids",
            "animals for kids telugu",
            "inventions for kids telugu",
            "telugu kids stories",
        ],
        "base_hashtags": [
            "#TeluguFacts",
            "#TeluguKids",
            "#AnimalsForKids",
            "#CoolInventions",
            "#Tenglish",
        ],
        "question_prompt": "Ee katha lo ye animal superpower leda cool invention mee pillalu munduga try cheyalani anukuntaru?",
        "quiz_template": (
            "🦁 Wild & Genius Quiz on \"{subject}\"! Meeku edi ekkuva surprise chesindi: "
            "A) Nature ichina animal superpower, leda B) Manushulu chesina cool invention? Vote A or B! 👇"
        ),
    },
    "science_mysteries": {
        "emoji": "🔬",
        "short_name": "Telugu Science & Everyday Mysteries",
        "base_tags": [
            "telugu science shorts",
            "tenglish facts for kids",
            "science for kids telugu",
            "everyday science telugu",
            "why questions telugu",
            "telugu kids facts",
        ],
        "base_hashtags": [
            "#TeluguFacts",
            "#TeluguShorts",
            "#ScienceForKids",
            "#Tenglish",
            "#TeluguKids",
        ],
        "question_prompt": "Mee pillalu ee madhya intlo adigina 'enduku ilaa jarugutundi?' science question enti?",
        "quiz_template": (
            "🔬 Mini Scientist Challenge on \"{subject}\"! Reveal mundu meeku idi enduko telusa? "
            "Comment A) Telusu, guess chesa! or B) Shock ayya! 👇"
        ),
    },
    "space_cosmos": {
        "emoji": "🚀",
        "short_name": "Telugu Space & Cosmic Adventures",
        "base_tags": [
            "telugu space facts",
            "telugu science shorts",
            "tenglish facts for kids",
            "planets for kids telugu",
            "solar system telugu",
            "isro space telugu",
        ],
        "base_hashtags": [
            "#TeluguFacts",
            "#SpaceForKids",
            "#TeluguShorts",
            "#Tenglish",
            "#TeluguKids",
        ],
        "question_prompt": "Mee family ee roju raatri ye planet leda moon meedaki rocket lo vellali anukuntundi?",
        "quiz_template": (
            "🚀 Space Explorer Quiz on \"{subject}\"! Meeku em ishtam: "
            "A) Zero gravity lo egatam, leda B) Kotha moon meeda rover nadapatam? Vote A or B! 👇"
        ),
    },
    "magical_math": {
        "emoji": "🧮",
        "short_name": "Telugu Magical Math & Brain Tricks",
        "base_tags": [
            "telugu math tricks",
            "telugu science shorts",
            "tenglish facts for kids",
            "mental math telugu",
            "brain teasers telugu",
            "telugu kids learning",
        ],
        "base_hashtags": [
            "#TeluguFacts",
            "#MathTricks",
            "#Tenglish",
            "#TeluguKids",
            "#TeluguShorts",
        ],
        "question_prompt": "Mee pillalu leda students ee number trick ni peddavallakanna mundu kanipettara?",
        "quiz_template": (
            "🧮 Brain Trick Challenge on \"{subject}\"! First watch lo ne math shortcut kanipettara? "
            "Comment A) Solve chesa! or B) Malli chustunna! 👇"
        ),
    },
}

_COMMON_YT_TAGS = [
    "shorts",
    "kids",
    "reel",
    "tiny genius",
    "tiny genius telugu",
    "telugu kids stories",
    "telugu moral stories",
    "telugu science shorts",
    "tenglish facts for kids",
    "telugu shorts",
    "telugu kids",
    "tenglish",
    "telugu facts",
    "telugu bedtime stories",
    "kids learning telugu",
]

_YT_DISCOVERY_HASHTAGS = [
    "#TinyGeniusTelugu",
    "#TeluguKids",
    "#TeluguStories",
    "#TeluguFacts",
    "#Tenglish",
    "#TeluguShorts",
    "#YouTubeShorts",
]

_COMMON_IG_HASHTAGS = [
    "#TinyGeniusTelugu",
    "#TinyGenius",
    "#TeluguKids",
    "#TeluguStories",
    "#TeluguFacts",
    "#Tenglish",
    "#TeluguShorts",
    "#TeluguReels",
    "#TeluguParents",
    "#KidsLearningTelugu",
    "#MoralStoriesTelugu",
    "#ScienceInTelugu",
    "#HyderabadKids",
    "#AndhraKids",
    "#TelanganaKids",
    "#SmartScreenTime",
]

_MAX_IG_HASHTAGS = 5  # Instagram enforces max 5 hashtags per Reel/post
_MIN_IG_HASHTAGS = 5
_MAX_FB_HASHTAGS = 6

# Per-series emoji pool (rotated by episode id; an empty entry means "no emoji" so the feed is not a wall of the same icon)
_SERIES_EMOJI_POOL: dict[str, list[str]] = {
    "devotional_stories": ["🪔", "🌸", "", "✨"],
    "indian_history_wonders": ["🏛️", "🗺️", "", "👑"],
    "animals_inventions": ["🐙", "💡", "", "🦉"],
    "science_mysteries": ["🔬", "⚡", "", "🌈"],
    "space_cosmos": ["🚀", "🪐", "", "🌙"],
    "magical_math": ["🧮", "🎲", "", "🔢"],
}

# Topic-neutral A/B answer pairs per series, used only when the script generator produced no `quiz_question`.
_QUIZ_OPTIONS: dict[str, list[tuple[str, str]]] = {
    "devotional_stories": [("silent dhairyam", "manchi budhi"), ("brave heart", "dayagunam"), ("sharing", "helping")],
    "indian_history_wonders": [("clever builders", "brave leaders"), ("big idea", "hidden secret")],
    "animals_inventions": [("animal superpower", "human invention"), ("nature design", "science copy")],
    "science_mysteries": [("surprising reason", "simple science"), ("magic la undi", "pure science")],
    "space_cosmos": [("biggest space fact", "strangest moon fact"), ("chala dooram", "mana degarlo")],
    "magical_math": [("trick kanipetta", "malli chustunna"), ("math shortcut", "number pattern")],
}
_QUIZ_PHRASINGS = (
    "{emoji} Quick quiz on \"{subject}\": meeku edi baga nachindi? A) {a} or B) {b}? Comment A or B!",
    "{emoji} Family vote about \"{subject}\": A) {a} or B) {b}? Comments lo cheppandi!",
    "{emoji} Mee turn! \"{subject}\" chusaka meeru team A) {a} or team B) {b}? Comment cheyandi!",
)

_PART_LINE_RE = re.compile(
    r"^\s*(?:(?:⏭\uFE0F?\s*)?Next up\s*\(Part\s+\d+\s+of\s+\d+\).*|"
    r"(?:📺\s*)?(?:\[\s*|\(\s*)?Part\s+\d+\s+of\s+\d+(?:\s*\]|\s*\))?\s*$|"
    r"Series finale!\s*Binge from Part 1.*|"
    r"(?:📌\s*|💡\s*)?Saveable\s+30-Sec\s+Fact\s*[:\-—|•]*\s*$|"
    r"Telugu\s*&\s*Tenglish\s+facts\s+for\s+kids\s*\(ages\s*4-10\)\s*[.!]?\s*$)",
    re.IGNORECASE,
)
_PART_INLINE_RE = re.compile(
    r"(?:(?:⏭\uFE0F?\s*)?Next up\s*\(Part\s+\d+\s+of\s+\d+\)[^\n|•]*|"
    r"\[\s*Part\s+\d+\s+of\s+\d+\s*\]|\(\s*Part\s+\d+\s+of\s+\d+\s*\)|"
    r"📺\s*Part\s+\d+\s+of\s+\d+|\bPart\s+\d+\s+of\s+\d+\b|"
    r"Saveable\s+30-Sec\s+Fact\s*[:\-—|•]*\s*|"
    r"Parent/Teacher\s+Prompt\s*[:\-—]*\s*|"
    r"(?:\s*[|•\-—]\s*)?Telugu\s*&\s*Tenglish\s+facts\s+for\s+kids\s*\(ages\s*4-10\)\s*[.!]?)",
    re.IGNORECASE,
)


def _strip_part_bloat(text: str) -> str:
    """Remove `[Part X of Y]`, `(Part X of Y)`, `Next up`, and legacy English boilerplate."""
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
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out


def _parse_media_attributions(ep: dict[str, Any]) -> tuple[str, list[str]]:
    """Build `(visual_credits_line, source_hashtags)` from `ep.get('media_attributions')`."""
    raw_attrs = ep.get("media_attributions")
    if not isinstance(raw_attrs, list) or not raw_attrs:
        return "", []

    credit_parts: list[str] = []
    seen_credits: set[str] = set()
    source_tags: list[str] = []
    seen_tags: set[str] = set()

    def _add_tag(tag: str) -> None:
        key = tag.lower()
        if key not in seen_tags:
            seen_tags.add(key)
            source_tags.append(tag)

    for item in raw_attrs:
        if not isinstance(item, dict):
            continue
        source = re.sub(r"\s+", " ", str(item.get("source") or "").strip())
        credit = re.sub(r"\s+", " ", str(item.get("credit") or "").strip())
        lic = re.sub(r"\s+", " ", str(item.get("license") or "").strip())
        if not source and not credit:
            continue
        low = source.lower()
        if "nasa" in low:
            _add_tag("#NASA")
            if credit and credit.lower() not in {"nasa", "nasa image & video library"}:
                label = f"NASA / {credit} ({lic or 'Public Domain'})"
            else:
                label = f"NASA ({lic or 'Public Domain'})"
        elif "wikimedia" in low:
            _add_tag("#WikimediaCommons")
            if credit and credit.lower() not in {"wikimedia", "wikimedia commons", "wikimedia commons contributor"}:
                label = f"Wikimedia Commons / {credit} ({lic or 'CC'})"
            else:
                label = f"Wikimedia Commons ({lic or 'CC'})"
        elif "pexels" in low:
            _add_tag("#Pexels")
            if credit and credit.lower() != "pexels":
                label = f"Pexels / {credit} ({lic or 'Pexels License'})"
            else:
                label = f"Pexels ({lic or 'Pexels License'})"
        elif "pixabay" in low:
            _add_tag("#Pixabay")
            if credit and credit.lower() != "pixabay":
                label = f"Pixabay / {credit} ({lic or 'Pixabay License'})"
            else:
                label = f"Pixabay ({lic or 'Pixabay License'})"
        else:
            label = f"{source}{(' / ' + credit) if credit and credit.lower() != low else ''}"
            if lic:
                label = f"{label} ({lic})"

        ckey = label.lower()
        if ckey not in seen_credits:
            seen_credits.add(ckey)
            credit_parts.append(label)

    credits_line = f"Visual Credits: {' | '.join(credit_parts)}" if credit_parts else ""
    return credits_line, source_tags

_STOPWORDS = {
    "about", "after", "ancient", "around", "because", "before", "build", "built",
    "could", "didn", "doesn", "during", "every", "first", "from", "giant",
    "have", "inside", "into", "just", "know", "like", "little", "made", "make",
    "more", "never", "only", "over", "people", "really", "single", "still",
    "story", "than", "that", "their", "them", "there", "these", "they", "this",
    "through", "today", "used", "wait", "what", "when", "where", "which",
    "while", "with", "without", "world", "would", "year", "years", "your",
    "also", "been", "were", "will", "here", "does", "kids", "kid", "much", "many", "most",
    "even", "ever", "some", "something", "thing", "things", "look", "comment",
    "scientists", "nobody", "everyone", "picture", "twist", "other", "then",
    "next", "each", "same", "very", "back", "come", "comes", "came", "being", "going", "gets",
    "baby", "last", "magic", "happens", "happen", "thought", "tiny", "super", "amazing",
    "makes", "nearly", "literally", "studied", "using", "actually", "outside",
    # Tenglish & Telugu function words / fillers
    "ante", "avunu", "chala", "cheppandi", "cheppu", "chudu", "chusara", "endi", "enduku",
    "enti", "epudu", "gurinchi", "ikkada", "akkada", "ippudu", "kadha", "katha", "kathalu",
    "kosam", "leda", "ledu", "manam", "mariyu", "meeru", "nunchi", "okka", "pillalu",
    "roju", "undi", "unna", "untundi", "వల్ల", "ఒక", "ఇది", "అది", "ఎలా", "ఎందుకు",
    "ఏమిటి", "మరియు", "లేదా", "కోసం", "గురించి", "నుండి", "చాలా", "మీరు", "మనం",
    "ఉంది", "లేదు", "కాదు", "అని", "అలా", "ఇలా", "కథ", "పిల్లలు", "రోజు", "చూడండి",
}


def _series_profile(series: str, series_key: str = "") -> dict[str, Any]:
    skey = (series_key or "").strip().lower()
    if skey in _SERIES_PROFILES:
        return _SERIES_PROFILES[skey]

    low = (series or "").strip().lower()
    if any(tok in low for tok in ("devotional", "devi", "durga", "god", "sacred")):
        return _SERIES_PROFILES["devotional_stories"]
    if any(tok in low for tok in ("history", "wonder", "civilization", "legend")):
        return _SERIES_PROFILES["indian_history_wonders"]
    if any(tok in low for tok in ("animal", "wild", "invention", "maker")):
        return _SERIES_PROFILES["animals_inventions"]
    if any(tok in low for tok in ("space", "cosmos", "planet", "moon")):
        return _SERIES_PROFILES["space_cosmos"]
    if any(tok in low for tok in ("math", "brain trick", "number")):
        return _SERIES_PROFILES["magical_math"]
    if any(tok in low for tok in ("science", "body", "myster")):
        return _SERIES_PROFILES["science_mysteries"]

    prefix_fallback = {
        "Series 1": "devotional_stories",
        "Series 2": "indian_history_wonders",
        "Series 3": "animals_inventions",
        "Series 4": "science_mysteries",
        "Series 5": "space_cosmos",
        "Series 6": "magical_math",
    }
    for prefix, key in prefix_fallback.items():
        if series.startswith(prefix):
            return _SERIES_PROFILES[key]
    return _SERIES_PROFILES["indian_history_wonders"]


def _clean_title_core(title: str) -> str:
    core = _strip_part_bloat(re.sub(r"\s*#shorts\b", "", title.strip(), flags=re.IGNORECASE))
    return re.sub(r"\s+", " ", core).strip()


def resolve_series_continuity(ep: dict[str, Any]) -> dict[str, Any]:
    """Resolve `Part X of Y`, playlist link, and next-episode tease from episode + local catalog."""
    prof = _series_profile(str(ep.get("series", "")), str(ep.get("series_key", "")))
    playlists_doc = _safe_load_json(_PLAYLISTS_FILE)
    playlists = playlists_doc.get("playlists") if isinstance(playlists_doc.get("playlists"), list) else []

    ep_id = ep.get("episode_id")
    ep_pl_key = str(ep.get("playlist_key") or "").strip()
    ep_series_key = str(ep.get("series_key") or "").strip()
    ep_series = str(ep.get("series") or "").strip()
    ep_pl_name = str(ep.get("playlist_name") or "").strip()

    if ep.get("dedicated_playlist"):
        # The legacy series key still controls visual style, never playlist membership.
        playlists = []
        ep_pl_name = ep["dedicated_playlist"]
    matched_pl: dict[str, Any] | None = None
    for pl in playlists:
        if not isinstance(pl, dict):
            continue
        if ep_pl_key and pl.get("key") == ep_pl_key:
            matched_pl = pl
            break
        if ep_series_key and pl.get("series_key") == ep_series_key:
            matched_pl = pl
            break
        if ep_pl_name and pl.get("playlist_name") == ep_pl_name:
            matched_pl = pl
            break
        if ep_series and pl.get("series") == ep_series:
            matched_pl = pl
            break

    episode_ids: list[int] = []
    if matched_pl and isinstance(matched_pl.get("episode_ids"), list):
        episode_ids = [int(x) for x in matched_pl["episode_ids"] if str(x).isdigit()]

    part_num = 0
    for key in ("playlist_order", "part_number", "series_part"):
        val = ep.get(key)
        if val is not None and str(val).strip().isdigit() and int(val) > 0:
            part_num = int(val)
            break
    if part_num <= 0 and ep_id is not None and str(ep_id).isdigit() and int(ep_id) in episode_ids:
        part_num = episode_ids.index(int(ep_id)) + 1

    total_parts = 0
    for key in ("series_total", "playlist_total", "episode_count"):
        val = ep.get(key)
        if val is not None and str(val).strip().isdigit() and int(val) > 0:
            total_parts = int(val)
            break
    if total_parts <= 0 and matched_pl:
        total_parts = len(episode_ids) or int(matched_pl.get("episode_count") or 0)

    playlist_name = (
        ep_pl_name
        or str((matched_pl or {}).get("playlist_name") or "").strip()
        or f"{BRAND_NAME}: {prof['short_name']}"
    )
    playlist_id = str(ep.get("youtube_playlist_id") or (matched_pl or {}).get("youtube_playlist_id") or "").strip()
    playlist_url = (
        str(ep.get("youtube_playlist_url") or (matched_pl or {}).get("youtube_playlist_url") or "").strip()
        or (f"https://www.youtube.com/playlist?list={playlist_id}" if playlist_id else "")
    )

    continuity_badge = ""
    if part_num >= 1 and total_parts >= part_num:
        continuity_badge = f"Part {part_num} of {total_parts}"

    next_tease = str(ep.get("next_tease") or "").strip()
    if not next_tease and episode_ids and 1 <= part_num < len(episode_ids):
        next_ep_id = episode_ids[part_num]
        episodes_doc = _safe_load_json(_EPISODES_FILE)
        for item in episodes_doc.get("episodes", []):
            if isinstance(item, dict) and item.get("episode_id") == next_ep_id:
                next_title = _clean_title_core(str(item.get("title") or "").strip())
                if next_title:
                    next_tease = f"Next up (Part {part_num + 1} of {total_parts}): {next_title}"
                break
    if not next_tease and part_num >= 1 and total_parts > 1 and part_num == total_parts:
        next_tease = f"Series finale! Binge from Part 1 in {playlist_name}."

    return {
        "part_num": part_num,
        "total_parts": total_parts,
        "continuity_badge": continuity_badge,
        "playlist_name": playlist_name,
        "playlist_id": playlist_id,
        "playlist_url": playlist_url,
        "next_tease": next_tease,
    }


_DANGLING_WORDS = {
    "a", "an", "the", "of", "to", "was", "is", "who", "and", "in", "on", "with", "for", "at", "by", "or",
    "ee", "aa", "oka", "lo", "ki", "ku", "ఒక", "ఈ", "ఆ",
}


def _subject_from_title(raw_title: str) -> str:
    core = _clean_title_core(raw_title)
    # Strip leading emoji/punctuation cleanly while preserving Latin & Telugu Unicode characters
    core = re.sub(r"^[^\w\u0C00-\u0C7F\"'(]+", "", core).strip()
    segment = re.split(r"\s*[:?!(\u2014\u2013]\s*", core, maxsplit=1)[0].strip()
    if len(segment) >= 12:
        core = segment
    core = core.rstrip(" .!?")
    if len(core) > 48:
        words = core[:48].rsplit(" ", 1)[0].split()
        while words and words[-1].lower() in _DANGLING_WORDS:
            words.pop()
        core = " ".join(words) + "…" if words else core[:47] + "…"
    return core or "ee roju Tiny Genius Telugu katha"


def _template_quiz(ep: dict[str, Any], series_key: str, prof: dict[str, Any], subject: str) -> str:
    """Fallback A/B prompt (only when the script generator supplied no `quiz_question`).

    Phrasing and option pair are picked from the episode id + subject hash so consecutive comments never read identically.
    """
    skey = series_key if series_key in _QUIZ_OPTIONS else next(
        (k for k, v in _SERIES_PROFILES.items() if v is prof), "indian_history_wonders"
    )
    options = _QUIZ_OPTIONS.get(skey) or [("pedda twist", "chinna detail")]
    try:
        base = int(ep.get("episode_id") or 0)
    except (TypeError, ValueError):
        base = 0
    h = base + sum(ord(c) for c in subject)
    a, b = options[h % len(options)]
    phrasing = _QUIZ_PHRASINGS[(h // 2) % len(_QUIZ_PHRASINGS)]
    return phrasing.format(emoji=prof["emoji"], subject=subject, a=a, b=b)


def build_youtube_comment_quiz(
    ep: dict[str, Any] | None = None,
    *,
    title: str = "",
    description: str = "",
    tags: list[str] | None = None,
) -> str:
    """Generate a single clean, kid-friendly A-or-B family quiz question for YouTube comments."""
    ep_data = dict(ep or {})
    resolved_title = str(ep_data.get("title") or ep_data.get("youtube_title") or title or "").strip()
    resolved_desc = str(ep_data.get("youtube_description") or description or "").strip()
    series_hint = str(ep_data.get("series") or "")
    series_key = str(ep_data.get("series_key") or "")

    if not series_hint and not series_key:
        joined = f"{resolved_title} {resolved_desc} {' '.join(tags or [])}".lower()
        if any(k in joined for k in ("durga", "ganesha", "krishna", "hanuman", "devi", "sacred", "rama", "sita", "bhakti", "నరసింహ", "దేవి", "కృష్ణ", "హనుమాన్", "గణేశ")):
            series_key = "devotional_stories"
        elif any(k in joined for k in ("space", "moon", "planet", "rocket", "chandrayaan", "solar", "surya", "చంద్ర", "అంతరిక్ష")):
            series_key = "space_cosmos"
        elif any(k in joined for k in ("math", "gauss", "number", "geometry", "zero", "ganitam", "గణితం")):
            series_key = "magical_math"
        elif any(k in joined for k in ("animal", "octopus", "bee", "penguin", "velcro", "invention", "జంతు")):
            series_key = "animals_inventions"
        elif any(k in joined for k in ("science", "body", "tummy", "sky", "freeze", "neeru", "వెలుతురు", "నీరు")):
            series_key = "science_mysteries"
        else:
            series_key = "indian_history_wonders"

    prof = _series_profile(series_hint, series_key)

    explicit_cta = str(
        ep_data.get("youtube_comment_cta") or ep_data.get("quiz_question") or ep_data.get("comment_cta") or ""
    ).strip()
    if explicit_cta:
        cleaned_lines: list[str] = []
        for raw_ln in _strip_part_bloat(explicit_cta).splitlines():
            ln = re.sub(r"(?:[▶▸►]\uFE0F?\s*)?full\s+series\s+playlist\s*:\s*\S*|https?://\S+", "", raw_ln, flags=re.I)
            ln = re.sub(r"\s+", " ", ln).strip(" \t|•-")
            if ln:
                cleaned_lines.append(ln)
        quiz_line = cleaned_lines[0] if cleaned_lines else ""
        if quiz_line:
            return quiz_line

    subject = _subject_from_title(resolved_title)
    return _template_quiz(ep_data, series_key or str(ep_data.get("series_key") or ""), prof, subject)


def _visible_len(text: str) -> int:
    """Approximate on-screen length: emoji variation selectors / ZWJ do not take a visible cell."""
    return len(re.sub("[\ufe0f\u200d]", "", text))


def _pick_series_emoji(prof: dict[str, Any], series_key: str, episode_id: Any) -> str:
    pool = _SERIES_EMOJI_POOL.get(series_key) or [prof["emoji"]]
    try:
        idx = int(episode_id)
    except (TypeError, ValueError):
        idx = 0
    return pool[idx % len(pool)]


def _fit_title(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if _visible_len(text) <= limit:
        return text
    cut = text[: max(1, limit - 1)]
    trimmed = cut.rsplit(" ", 1)[0].rstrip(" ,;:-(") if " " in cut else cut
    return (trimmed or cut).rstrip() + "…"


def _is_emoji_char(ch: str) -> bool:
    """Return True only for actual emoji/pictograph codepoints (never Telugu/Indic scripts)."""
    cp = ord(ch)
    return (
        0x1F300 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2300 <= cp <= 0x23FF
        or 0x2B00 <= cp <= 0x2BFF
        or 0x1F1E6 <= cp <= 0x1F1FF
        or cp in (0x203C, 0x2049, 0x2122, 0x2139, 0x3030, 0x303D, 0x3297, 0x3299)
    )


def format_youtube_title(
    raw_title: str,
    emoji: str = "",
    *,
    hook: str = "",
) -> str:
    """Return a Shorts title <= 75 visible chars ending with ` #shorts`."""
    suffix = " #shorts"
    max_core = MAX_YT_TITLE_LEN - len(suffix)
    core = _clean_title_core(raw_title)
    has_leading_emoji = bool(core) and _is_emoji_char(core[0])
    lead = emoji if (emoji and not has_leading_emoji and not core.startswith(emoji)) else ""
    prefix = f"{lead} " if lead else ""
    budget = max_core - _visible_len(prefix)

    candidate = core
    hook_q = re.sub(r"\s+", " ", str(hook or "").replace("*", "")).strip()
    if hook_q.endswith("?") and "?" not in core and hook_q.lower() != core.lower():
        core_words = {w for w in _OVERLAP_WORD_RE.findall(core.lower()) if w not in _STOPWORDS}
        hook_low = hook_q.lower()
        hook_has_kw = any(w in hook_low for w in core_words) if core_words else False
        if hook_has_kw and _visible_len(hook_q) <= budget:
            candidate = hook_q
        elif _visible_len(core) + 2 + _visible_len(hook_q) <= budget:
            candidate = f"{core}: {hook_q}"
    if _visible_len(candidate) > budget:
        if lead and _visible_len(core) <= max_core:
            # Drop the emoji before truncating words.
            fitted = _fit_title(candidate if _visible_len(candidate) <= max_core else core, max_core)
            return f"{fitted}{suffix}".strip()
        candidate = _fit_title(candidate, budget)
    return f"{prefix}{candidate}{suffix}".strip()


def _script_text(ep: dict[str, Any]) -> str:
    """Spoken narration + Tenglish subtitle text of the episode, or Whisper/WordBoundary transcript."""
    scenes = ep.get("script_override")
    if isinstance(scenes, list) and scenes:
        parts: list[str] = []
        for sc in scenes:
            if not isinstance(sc, dict):
                continue
            for field in ("narration", "subtitle_tenglish"):
                val = str(sc.get(field, "")).strip()
                if val:
                    parts.append(val)
        txt = " ".join(parts).strip()
        if txt:
            return txt
    ep_id = ep.get("episode_id")
    if ep_id is not None:
        words_file = _ROOT_DIR / "episodes" / f"ep_{ep_id}" / "audio" / "whisper_words.json"
        doc = _safe_load_json(words_file)
        words = doc.get("words") if isinstance(doc.get("words"), list) else []
        txt = " ".join(str(w.get("word", "")) for w in words if isinstance(w, dict)).strip()
        if txt:
            return txt
    return ""


def _extract_topic_keywords(ep: dict[str, Any], max_kw: int = 6) -> list[str]:
    """Topic keywords: LLM-provided `script_keywords`, then title words, then frequent script/takeaway words."""
    ordered: list[str] = []
    for kw in ep.get("script_keywords") or []:
        for tok in _WORD_TOKEN_RE.findall(str(kw).lower()):
            ordered.append(tok)
    title_words = _WORD_TOKEN_RE.findall(str(ep.get("title", "")).lower())
    ordered.extend(title_words)
    body = f"{ep.get('takeaway', '')} {_script_text(ep)}".lower()
    freq: dict[str, int] = {}
    for w in _BODY_TOKEN_RE.findall(body):
        w_norm = w.strip("'-")
        freq[w_norm] = freq.get(w_norm, 0) + 1
    ordered.extend(sorted(freq, key=lambda w: (-freq[w], body.find(w))))

    seen: set[str] = set()
    keywords: list[str] = []
    for w in ordered:
        w_clean = w.strip("'-")
        min_len = 3 if _TELUGU_CHAR_RE.search(w_clean) else 4
        if len(w_clean) < min_len or w_clean in _STOPWORDS or w_clean in seen:
            continue
        seen.add(w_clean)
        keywords.append(w_clean)
        if len(keywords) >= max_kw:
            break
    return keywords


def normalize_youtube_tags(raw_tags: list[str], fallback_tags: list[str] | None = None) -> list[str]:
    """Deduplicate tags and pack up to joined char length <= 460."""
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
        if len(deduped) >= 28:
            break
    return deduped


def _build_continuity_lines(continuity: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    playlist_url = continuity.get("playlist_url", "")
    if playlist_url:
        lines.append(f"▶️ Full Series Playlist: {playlist_url}")
    return lines


def _enrich_yt_description(
    desc: str,
    continuity: dict[str, Any],
    *,
    visual_credits: str = "",
) -> str:
    text = _strip_part_bloat(desc)
    if not text:
        return text
    add_lines: list[str] = []
    playlist_url = continuity.get("playlist_url", "")

    low = text.lower()
    if "save cheskondi" not in low:
        add_lines.append("💾 SAVE cheskondi! ❤️ Nachithe LIKE & Comment cheyandi!")
    if playlist_url and playlist_url not in text:
        add_lines.append(f"▶️ Full Series Playlist: {playlist_url}")
    if visual_credits and "visual credits:" not in low:
        add_lines.append(visual_credits)

    if not add_lines:
        return text

    # Insert additions before trailing hashtag line if present.
    lines = text.splitlines()
    if lines and lines[-1].strip().startswith("#"):
        body = "\n".join(lines[:-1]).rstrip()
        tail = lines[-1].strip()
        return f"{body}\n" + "\n".join(add_lines) + f"\n{tail}"
    return f"{text}\n" + "\n".join(add_lines)


def _keyword_hook_line(ep: dict[str, Any], keywords: list[str]) -> str:
    """Line 1: the spoken hook, prefixed with the topic keyword when the hook itself never names the topic."""
    hook = re.sub(r"\s+", " ", str(ep.get("hook", "")).replace("*", "")).strip()
    title_core = _clean_title_core(str(ep.get("title", "")))
    title_core = re.sub(r"^[^\w\u0C00-\u0C7F\"'(]+", "", title_core).strip()
    if not hook:
        return title_core
    hook_low = hook.lower()
    title_words = [w for w in _OVERLAP_WORD_RE.findall(title_core.lower()) if w not in _STOPWORDS]
    names_topic = any(w in hook_low for w in title_words) or any(k in hook_low for k in keywords[:3])
    if names_topic or not title_core:
        return hook
    return f"{title_core}: {hook}"


def _keyword_summary_lines(ep: dict[str, Any], keywords: list[str]) -> list[str]:
    """Two keyword-rich summary lines built from the takeaway and the real script/transcript words."""
    takeaway = re.sub(r"\s+", " ", str(ep.get("takeaway", "")).replace("*", "")).strip()
    if not takeaway:
        scenes = ep.get("script_override")
        if isinstance(scenes, list) and len(scenes) >= 5 and isinstance(scenes[4], dict):
            takeaway = str(scenes[4].get("subtitle_tenglish") or scenes[4].get("narration") or "").strip()
    line1 = f"Ee Short lo: {takeaway}" if takeaway else f"Ee Short lo: {_clean_title_core(str(ep.get('title', '')))}"
    kw = ", ".join(keywords[:5])
    line2 = (
        f"Telusukondi: {kw} | Pillala kosam roju kotha Telugu & Tenglish facts!"
        if kw
        else "Pillala kosam roju kotha Telugu & Tenglish kathalu & science magic!"
    )
    return [line1, line2]


def _dedupe_hashtags(candidates: list[str], limit: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in candidates:
        clean = re.sub(r"[^A-Za-z0-9_\u0C00-\u0C7F]", "", str(raw or "").strip().lstrip("#"))
        if not clean:
            continue
        norm = f"#{clean}"
        key = norm.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(norm)
        if len(out) >= limit:
            break
    return out


def _format_topic_hashtag(kw: str) -> str:
    if _TELUGU_CHAR_RE.search(kw):
        return f"#{kw}"
    return f"#{kw.capitalize()}"


_TECH_TOPIC_RE = re.compile(
    r"\b(ai|artificial intelligence|robot\w*|coding|internet|computer\w*|gadget\w*|technolog\w*|tech|"
    r"software|cyber\w*|wifi|bluetooth|usb|qr code\w*|electric car\w*|self[- ]driving|3d print\w*|"
    r"microchip\w*|digital|smartphone\w*|invention\w*|invented|machine\w*|velcro|braille|battery|camera|"
    r"robo\w*)\b|రోబో|కంప్యూటర్|టెక్నాలజీ",
    re.I,
)
_GOD_TOPIC_RE = re.compile(
    r"\b(god\w*|goddess|shiva|ganesha|krishna|hanuman|durga|lakshmi|saraswati|ramayana|mahabharata|"
    r"devi|diwali|navratri|mythology|sacred|temple|bhagavad|ramudu|sita|narasimha|venkateswara|"
    r"tirupati|ayyappa|parvati|bhakti)\b|శివ|కృష్ణ|గణేశ|హనుమాన్|దుర్గ|దేవి|రామ|నరసింహ|భక్తి",
    re.I,
)


def _topic_hashtag(ep: dict[str, Any], prof: dict[str, Any]) -> str:
    """Resolve the single lowercase topic hashtag (`#space`, `#god`, `#tech`, `#science`, `#animals`, `#history`, `#math`)."""
    explicit_cat = str(ep.get("topic_category") or "").strip().lower()
    if explicit_cat == "god":
        return "#god"
    if explicit_cat == "tech":
        return "#tech"

    skey = str(ep.get("series_key") or "").strip().lower()
    if not skey:
        skey = next((k for k, v in _SERIES_PROFILES.items() if v is prof), "")
    if skey == "devotional_stories":
        return "#god"
    if skey == "space_cosmos":
        return "#space"
    if skey == "indian_history_wonders":
        return "#history"
    if skey == "magical_math":
        return "#math"

    blob = " ".join(
        [
            str(ep.get("title") or ""),
            str(ep.get("takeaway") or ""),
            " ".join(str(k) for k in (ep.get("script_keywords") or [])),
        ]
    )
    if _GOD_TOPIC_RE.search(blob):
        return "#god"
    if _TECH_TOPIC_RE.search(blob):
        return "#tech"
    if skey == "animals_inventions":
        return "#animals"
    if skey == "science_mysteries":
        return "#science"
    return "#learning"


def _common_tg_hashtags(ep: dict[str, Any], prof: dict[str, Any]) -> list[str]:
    """Common 4-tag prefix leading with `#TeluguShorts #TeluguKids #Tenglish` and the topic tag."""
    return ["#TeluguShorts", "#TeluguKids", "#Tenglish", _topic_hashtag(ep, prof)]


_LONG_SERIES_HASHTAGS: dict[str, tuple[str, str]] = {
    "devotional_stories": ("#TeluguDevotional", "#BhaktiStories"),
    "indian_history_wonders": ("#IndianHistory", "#TeluguStories"),
    "space_cosmos": ("#TeluguSpace", "#SpaceForKids"),
    "animals_inventions": ("#TeluguFacts", "#InventionsForKids"),
    "magical_math": ("#TeluguMath", "#MathTricks"),
    "science_mysteries": ("#TeluguScience", "#ScienceForKids"),
}


_HASHTAG_TOKEN_PATTERN = r"#[A-Za-z0-9_\u0C00-\u0C7F]*[A-Za-z\u0C00-\u0C7F][A-Za-z0-9_\u0C00-\u0C7F]*"
_HASHTAG_ONLY_LINE_RE = re.compile(rf"^\s*{_HASHTAG_TOKEN_PATTERN}(?:\s+{_HASHTAG_TOKEN_PATTERN})*\s*$")
_TRAILING_HASHTAGS_RE = re.compile(rf"\s+{_HASHTAG_TOKEN_PATTERN}(?:\s+{_HASHTAG_TOKEN_PATTERN})*\s*$")


def _strip_existing_desc_hashtags(text: str) -> str:
    """Remove standalone hashtag-only lines and trailing inline hashtag runs without touching URL fragments."""
    if not text or "#" not in text:
        return text
    kept: list[str] = []
    for raw_line in text.splitlines():
        if _HASHTAG_ONLY_LINE_RE.match(raw_line):
            continue
        cleaned = _TRAILING_HASHTAGS_RE.sub("", raw_line).rstrip()
        if cleaned or (kept and kept[-1] != ""):
            kept.append(cleaned)
    out = "\n".join(kept).strip()
    return re.sub(r"\n{3,}", "\n\n", out)


def _clip_preserving_tail(
    body: str,
    tail: str,
    max_chars: int,
    max_bytes: int | None = None,
    *,
    sep: str = "\n\n",
) -> str:
    """Clip `body` so `tail` (hashtags) always fits within `max_chars` (and optional UTF-8 `max_bytes`)."""
    clean_body = str(body or "").rstrip()
    clean_tail = str(tail or "").strip()
    if not clean_tail:
        out = clean_body
        if len(out) > max_chars:
            out = out[:max_chars].rstrip()
        if max_bytes is not None:
            raw = out.encode("utf-8")
            if len(raw) > max_bytes:
                out = raw[:max_bytes].decode("utf-8", errors="ignore").rstrip()
        return out

    joiner = sep if clean_body else ""
    char_budget = max(0, max_chars - len(joiner) - len(clean_tail))
    if len(clean_body) > char_budget:
        cut = clean_body[:char_budget]
        boundary = max(cut.rfind("\n"), cut.rfind(" "))
        if boundary >= len(cut) // 2:
            cut = cut[:boundary]
        clean_body = cut.rstrip()

    if max_bytes is not None:
        joiner = sep if clean_body else ""
        tail_bytes = len((joiner + clean_tail).encode("utf-8"))
        byte_budget = max(0, max_bytes - tail_bytes)
        raw_body = clean_body.encode("utf-8")
        if len(raw_body) > byte_budget:
            cut = raw_body[:byte_budget].decode("utf-8", errors="ignore")
            boundary = max(cut.rfind("\n"), cut.rfind(" "))
            if boundary >= len(cut) // 2:
                cut = cut[:boundary]
            clean_body = cut.rstrip()

    if not clean_body:
        out = clean_tail[:max_chars]
        if max_bytes is not None:
            out = out.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
        return out
    return f"{clean_body}{sep}{clean_tail}"


def _discovery_tags(ep, prof):
    chapter = (ep.get("topic_reference") or {}).get("chapter") or {}
    deity = str(chapter.get("deity") or "").lower()
    if "krishna" in deity:
        return ["#KrishnaLeela", "#SriKrishna", "#BhagavataPurana"]
    if "rama" in deity:
        return ["#Ramayana", "#SriRama", "#TeluguDevotional"]
    topic = _topic_hashtag(ep, prof)
    pair = {
        "#tech": ("#TeluguTech", "#Inventions"),
        "#animals": ("#Wildlife", "#AnimalFacts"),
    }.get(topic) or _LONG_SERIES_HASHTAGS.get(ep.get("series_key"), ("#TeluguFacts", "#TeluguEducation"))
    return [*pair, "#TinyGeniusTelugu"]


def _description_hashtags(
    ep: dict[str, Any],
    prof: dict[str, Any],
    keywords: list[str],
    *,
    existing_tags: list[str] | None = None,
    attribution_tags: list[str] | None = None,
) -> str:
    """Build a deduplicated YouTube tail with series-specific discovery terms."""
    del keywords, existing_tags
    candidates = [
        *_common_tg_hashtags(ep, prof),
        "#shorts",
        *_discovery_tags(ep, prof),
        *(attribution_tags or []),
        *prof["base_hashtags"],
        *_YT_DISCOVERY_HASHTAGS,
    ]
    return " ".join(_dedupe_hashtags(candidates, MAX_YT_DESC_HASHTAGS + len(attribution_tags or [])))


def _format_default_yt_description(
    ep: dict[str, Any],
    prof: dict[str, Any],
    continuity: dict[str, Any] | None = None,
) -> str:
    """Hook line + Telugu/Tenglish summary + Save/Like CTA + optional Visual Credits + hashtags."""
    keywords = _extract_topic_keywords(ep, max_kw=6)
    cont = continuity if continuity is not None else resolve_series_continuity(ep)
    cont_lines = _build_continuity_lines(cont)
    visual_credits, attr_tags = _parse_media_attributions(ep)

    parts = [_keyword_hook_line(ep, keywords)]
    parts.extend(_keyword_summary_lines(ep, keywords))
    if cont_lines:
        parts.append("")
        parts.extend(cont_lines)
    parts.append("")
    parts.append(
        f"{prof['emoji']} {BRAND_NAME} Telugu | {prof['short_name']}: "
        "prati roju Telugu & Tenglish lo kotha kathalu, science & facts!"
    )
    parts.append("💾 SAVE cheskondi! ❤️ Nachithe LIKE & Comment cheyandi!")
    if visual_credits:
        parts.append(visual_credits)
    tail_tags = _description_hashtags(ep, prof, keywords, attribution_tags=attr_tags)
    return _clip_preserving_tail(_strip_part_bloat("\n".join(parts)), tail_tags, 5000, 4950, sep="\n")


def format_saveable_reels_caption(
    caption: str,
    *,
    continuity_badge: str = "",
    next_tease: str = "",
    quiz_prompt: str = "",
    handle: str = INSTAGRAM_HANDLE,
    hashtags: str = "",
    visual_credits: str = "",
) -> str:
    """Normalize a Reels caption (IG/FB) with Telugu/Tenglish Save/Like/Share CTAs and optional Visual Credits."""
    del continuity_badge, next_tease  # intentionally stripped to avoid [Part X of Y] bloat
    text = _strip_part_bloat(caption)
    if not text:
        return text

    lines = text.splitlines()
    tail_tags = ""
    if lines and lines[-1].strip().startswith("#"):
        tail_tags = lines.pop().strip()
    if hashtags:
        tail_tags = hashtags

    body = "\n".join(lines).strip()
    additions: list[str] = []
    clean_quiz = _strip_part_bloat(quiz_prompt)

    low = body.lower()
    if clean_quiz and not any(tok in low for tok in ("ask your child", "quick quiz", "mee pillalni", "comment cheyandi", "comments lo")):
        additions.append(f"💬 Mee pillalni adagandi: {clean_quiz}")
    if "save cheskondi" not in low:
        additions.append(
            f"💾 SAVE cheskondi! Bedtime or school kosam ee Telugu/Tenglish Reel family tho share cheyandi! Follow {handle}"
        )
    if "nachithe like" not in low:
        additions.append("❤️ Nachithe LIKE & Comment cheyandi!")
    if visual_credits and "visual credits:" not in low:
        additions.append(visual_credits)

    if additions:
        body = f"{body}\n\n" + "\n".join(additions)
    return _clip_preserving_tail(
        _strip_part_bloat(body),
        _strip_part_bloat(tail_tags) if tail_tags else "",
        MAX_REELS_CAPTION_LEN,
        sep="\n\n",
    )


def _build_fb_hashtags(
    prof: dict[str, Any],
    keywords: list[str] | None = None,
    max_tags: int = _MAX_FB_HASHTAGS,
    *,
    ep: dict[str, Any] | None = None,
    attribution_tags: list[str] | None = None,
) -> list[str]:
    """Return up to 6 clean Facebook Reels hashtags (no `#shorts`)."""
    del keywords
    broad_defaults = [
        "#TinyGeniusTelugu",
        "#TeluguStories",
        "#TeluguFacts",
        "#TeluguParents",
        "#LearningIsFun",
    ]
    series_tags = [
        t for t in prof.get("base_hashtags", [])
        if "instagram" not in t.lower() and "ig" not in t.lower() and t.lower() not in {"#shorts", "#telugushorts"}
    ]
    topic_tag = _topic_hashtag(ep or {}, prof)
    candidates = [
        "#TeluguReels",
        "#TeluguKids",
        "#Tenglish",
        topic_tag,
        "#TinyGeniusTelugu",
        *(attribution_tags or []),
        *series_tags,
        *broad_defaults,
    ]
    return _dedupe_hashtags(candidates, max(5, min(_MAX_FB_HASHTAGS, max_tags)))


def format_facebook_reel_caption(
    raw_caption: str = "",
    *,
    ep: dict[str, Any] | None = None,
    prof: dict[str, Any] | None = None,
    continuity: dict[str, Any] | None = None,
) -> str:
    """Build a dedicated Facebook Reels caption (Telugu/Tenglish hook + Save/Like CTA + Visual Credits + hashtags)."""
    del continuity  # intentionally avoid [Part X of Y] bloat
    src = ep or {}
    profile = prof or _series_profile(str(src.get("series", "")), str(src.get("series_key", "")))
    keywords = _extract_topic_keywords(src, max_kw=4) if src else []
    visual_credits, attr_tags = _parse_media_attributions(src)
    fb_tags = " ".join(
        _build_fb_hashtags(
            profile,
            keywords=keywords,
            max_tags=_MAX_FB_HASHTAGS,
            ep=src,
            attribution_tags=attr_tags,
        )
    )

    cleaned_raw = _strip_part_bloat(raw_caption)
    if cleaned_raw:
        lines = [ln.rstrip() for ln in cleaned_raw.splitlines() if ln.strip()]
        if lines and lines[-1].strip().startswith("#"):
            lines.pop()
        lines = [ln for ln in lines if INSTAGRAM_HANDLE.lower() not in ln.lower()]
        body = "\n".join(lines).strip()
        low = body.lower()
        if profile["question_prompt"] and "?" not in body:
            body = f"{body}\n\n💬 {profile['question_prompt']}"
        if "save cheskondi" not in low:
            body = f"{body}\n\n💾 SAVE cheskondi!"
        if "nachithe like" not in low:
            body = f"{body}\n❤️ Nachithe LIKE & Comment cheyandi!"
        if visual_credits and "visual credits:" not in low:
            body = f"{body}\n{visual_credits}"
        return _clip_preserving_tail(_strip_part_bloat(body), fb_tags, MAX_REELS_CAPTION_LEN, sep="\n\n")

    hook = _strip_part_bloat(str(src.get("hook", "")).strip().replace("*", "")) or _clean_title_core(str(src.get("title", "")))
    takeaway = _strip_part_bloat(str(src.get("takeaway", "")).strip().replace("*", ""))
    line1 = f"{profile['emoji']} {hook}".strip()
    summary_line = (
        f"💡 {takeaway[0].upper()}{takeaway[1:]}"
        if takeaway
        else f"💡 {BRAND_NAME} Telugu nunchi 30-second Telugu & Tenglish katha!"
    )
    cta_line = f"💬 {profile['question_prompt']} Comments lo cheppandi!"
    parts = [
        line1,
        "",
        summary_line,
        "",
        cta_line,
        "💾 SAVE cheskondi! ❤️ Nachithe LIKE & Comment cheyandi!",
    ]
    if visual_credits:
        parts.append(visual_credits)
    return _clip_preserving_tail(_strip_part_bloat("\n".join(parts)), fb_tags, MAX_REELS_CAPTION_LEN, sep="\n\n")


def _targeted_ig_hashtags(
    ep: dict[str, Any],
    prof: dict[str, Any],
    *,
    attribution_tags: list[str] | None = None,
) -> str:
    """Exactly 5 targeted Instagram Reels hashtags (strictly inside IG's 5-tag cap; zero `#shorts`)."""
    candidates = [
        "#TinyGeniusTelugu",
        "#TeluguReels",
        "#TeluguKids",
        _topic_hashtag(ep, prof),
        "#Tenglish",
        *(attribution_tags or []),
        *prof["base_hashtags"],
        *_COMMON_IG_HASHTAGS,
    ]
    out = _dedupe_hashtags(
        [t for t in candidates if t.lower() not in {"#shorts", "#telugushorts"}],
        _MAX_IG_HASHTAGS,
    )
    return " ".join(out)


def _format_default_ig_caption(
    ep: dict[str, Any],
    prof: dict[str, Any],
    continuity: dict[str, Any] | None = None,
) -> str:
    del continuity  # intentionally avoid [Part X of Y] bloat
    hook = _strip_part_bloat(str(ep.get("hook", "")).strip().replace("*", ""))
    takeaway = _strip_part_bloat(str(ep.get("takeaway", "")).strip().replace("*", ""))
    title_core = _clean_title_core(str(ep.get("title", "")))
    visual_credits, attr_tags = _parse_media_attributions(ep)

    summary = (
        takeaway[0].lower() + takeaway[1:]
        if takeaway
        else "pillalu oka kotha Telugu & Tenglish vishesham nerchukuntaru."
    )

    lines = [
        f"{prof['emoji']} {hook}".strip(),
        "",
        f"💡 {title_core}: Ee {BRAND_NAME} Telugu katha lo, {summary}",
        "",
        f"💬 Mee pillalni adagandi: {prof['question_prompt']}",
        f"💾 SAVE cheskondi! Family & friends tho share cheyandi! Follow {INSTAGRAM_HANDLE}",
        "❤️ Nachithe LIKE & Comment cheyandi!",
    ]
    if visual_credits:
        lines.append(visual_credits)
    ig_tags = _targeted_ig_hashtags(ep, prof, attribution_tags=attr_tags)
    return _clip_preserving_tail(_strip_part_bloat("\n".join(lines)), ig_tags, MAX_REELS_CAPTION_LEN, sep="\n\n")


def build_upload_metadata(ep: dict[str, Any]) -> dict[str, Any]:
    """Return YouTube Shorts, Reels & Quiz Comment metadata for an episode dict.

    Uses pre-populated fields (`youtube_title`, `youtube_description`,
    `youtube_tags`, `instagram_caption`) when present, enriches them with
    Telugu/Tenglish saveable formatting and Visual Credits, and generates a
    single-line topic-aware quiz comment CTA.
    """
    prof = _series_profile(str(ep.get("series", "")), str(ep.get("series_key", "")))
    continuity = resolve_series_continuity(ep)

    skey_resolved = str(ep.get("series_key") or next((k for k, v in _SERIES_PROFILES.items() if v is prof), ""))
    hook_for_title = str(ep.get("hook") or "")
    raw_yt_title = str(ep.get("youtube_title") or "").strip()
    if raw_yt_title:
        youtube_title = format_youtube_title(raw_yt_title, hook=hook_for_title)
    else:
        youtube_title = format_youtube_title(
            str(ep.get("title") or "Tiny Genius Wonder Fact"),
            emoji=_pick_series_emoji(prof, skey_resolved, ep.get("episode_id")),
            hook=hook_for_title,
        )

    keywords = _extract_topic_keywords(ep, max_kw=6)
    visual_credits, attr_tags = _parse_media_attributions(ep)
    youtube_title = tagged_title(youtube_title, _discovery_tags(ep, prof)[0], short=True)
    yt_tail_tags = _description_hashtags(ep, prof, keywords, attribution_tags=attr_tags)
    raw_yt_desc = str(ep.get("youtube_description") or "").strip()
    yt_body = _strip_existing_desc_hashtags(raw_yt_desc) if raw_yt_desc else ""
    if not yt_body:
        default_desc = _format_default_yt_description(ep, prof, continuity=continuity)
        yt_body = _strip_existing_desc_hashtags(default_desc)
    else:
        yt_body = _enrich_yt_description(
            yt_body,
            continuity,
            visual_credits=visual_credits,
        )

    raw_tags = ep.get("youtube_tags")
    topic_word = _topic_hashtag(ep, prof).lstrip("#")
    kw_tags = [topic_word, f"{topic_word} for kids"] + [f"{w} for kids" for w in keywords[:3]] + keywords[:2]
    if isinstance(raw_tags, list) and raw_tags:
        youtube_tags = normalize_youtube_tags(
            [str(t) for t in raw_tags] + kw_tags + prof["base_tags"],
            fallback_tags=_COMMON_YT_TAGS,
        )
    else:
        youtube_tags = normalize_youtube_tags(
            kw_tags + prof["base_tags"],
            fallback_tags=_COMMON_YT_TAGS,
        )

    instagram_caption = str(ep.get("instagram_caption") or "").strip()
    if not instagram_caption:
        instagram_caption = _format_default_ig_caption(ep, prof, continuity=continuity)
    else:
        instagram_caption = format_saveable_reels_caption(
            instagram_caption,
            quiz_prompt=prof["question_prompt"],
            hashtags=_targeted_ig_hashtags(ep, prof, attribution_tags=attr_tags),
            visual_credits=visual_credits,
        )

    raw_fb = str(ep.get("facebook_caption") or "").strip()
    facebook_caption = format_facebook_reel_caption(
        raw_fb,
        ep=ep,
        prof=prof,
        continuity=continuity,
    )

    reference = ep.get("topic_reference") or {}
    chapter = reference.get("chapter") or {}
    if chapter.get("library") and reference["url"] not in yt_body:
        part = f" · Part {chapter['segment']}/{chapter['segments']}" if chapter.get("segments", 1) > 1 else ""
        credit = f"Bhagavata Purana · {chapter['canto']}.{chapter['source_chapter']}{part} · {reference['url']}"
        yt_body = f"{credit}\n\n{yt_body}"
    youtube_description = _clip_preserving_tail(_strip_part_bloat(yt_body), yt_tail_tags, 5000, 4950, sep="\n")
    youtube_comment_cta = build_youtube_comment_quiz(ep)

    return {
        "youtube_title": youtube_title,
        "youtube_description": youtube_description,
        "youtube_tags": youtube_tags,
        "instagram_caption": _strip_part_bloat(instagram_caption),
        "facebook_caption": _strip_part_bloat(facebook_caption),
        "youtube_comment_cta": youtube_comment_cta,
        "series_badge": "",
        "next_tease": "",
        "playlist_url": continuity.get("playlist_url", ""),
    }


def build_long_upload_metadata(ep: dict, story: dict | None = None, *, scenes_timing=None) -> dict:
    """Use real act boundaries, including the mid-episode quiz pause."""
    story = story or ep["story_override"]
    timing = scenes_timing or ep["scenes_timing"]
    chapters = []
    last = -1
    for sc, tm in zip(story["scenes"], timing, strict=True):
        if sc["act"] == last:
            continue
        last = sc["act"]
        seconds = int(tm["start"]) if chapters else 0
        chapters.append(f"{seconds//60:02d}:{seconds%60:02d} {story['chapters'][last-1]}")
    credits, sources = _parse_media_attributions(ep)
    series_key = str(ep.get("series_key") or "").strip().lower()
    series_pair = _LONG_SERIES_HASHTAGS.get(series_key, ("#TeluguEducation", "#TeluguScience"))
    base_tags = _dedupe_hashtags(
        [*series_pair, "#TinyGeniusTelugu", "#TeluguEducation", "#TeluguKids", "#Tenglish", "#TeluguLearning", "#TeluguVideos", "#LearnInTelugu"],
        MAX_YT_DESC_HASHTAGS,
    )
    tags = _dedupe_hashtags([*base_tags, *sources], MAX_YT_DESC_HASHTAGS + len(sources))
    refs = list(dict.fromkeys(f["url"] for f in story.get("facts", [])))
    blocks = [ep.get("hook"), "\n".join(chapters), credits]
    if refs:
        blocks.append("Sources\n" + "\n".join(refs))
    def clean(value):
        return re.sub(r"(?i)#shorts\b", "", value).strip()
    body = clean("\n\n".join(filter(None, blocks)))
    tail = clean(" ".join(tags))
    return dict(youtube_title=tagged_title(clean(ep["title"]), series_pair[0]),
                youtube_description=_clip_preserving_tail(body, tail, 5000, 4950, sep="\n\n"),
                youtube_tags=[t.lstrip("#") for t in tags])
