"""Daily topic-mix queue planner for Tiny Genius (3 episodes/day).

Every IST day must end up with exactly:
  * 1 mandatory TECH episode   (kid-friendly technology / how things work / AI / gadgets / coding)
  * 1 mandatory GOD episode    (respectful, factual, story-based info on gods, festivals, mythology)
  * 1 FREE episode             (topics chosen by the LLM from daily context + Content Brain)

The planner is offline-safe and idempotent:
  1. classify existing pending episodes (`topic_category` = tech | god | free),
  2. re-use catalog episodes where they satisfy a day's composition and re-date overflow,
  3. ask the LLM (best-effort, with daily context) ONLY for what is still missing,
  4. never inject generic placeholder episodes: if the LLM is unavailable the gap is skipped.

All state is mutated in place on ``state["episodes"]`` (the runner persists it).
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Callable

from tinygenius.content_brain import (
    ALL_SERIES_KEYS,
    load_brain,
)
from tinygenius.pipeline_logger import get_ist_now, get_logger, log_event

CAT_LIBRARY = "library"
CAT_TECH = "tech"
CAT_GOD = "god"
CAT_FREE = "free"
CATEGORIES = (CAT_LIBRARY, CAT_TECH, CAT_GOD, CAT_FREE)
DEFAULT_DAILY_MIX = {CAT_LIBRARY: 1, CAT_TECH: 1, CAT_GOD: 1, CAT_FREE: 1}

GOD_SERIES_KEY = "devotional_stories"  # Series 1, Mascot OFF
TECH_SERIES_KEY = "science_mysteries"  # Series 4, Mascot ON
LIBRARY_PREFERRED_SLOT = "slot_1_0730"
TECH_PREFERRED_SLOT = "slot_2_1230"
GOD_PREFERRED_SLOT = "slot_4_1630"

LLM_SOURCE_TAG = "llm_queue"
VALID_STATUSES = ("pending", "generated", "scheduled", "uploaded")

_GOD_STRONG_RE = re.compile(
    r"\b(durga|kanaka durga|devi maa|maa devi|ganesh\w*|vinayaka\w*|ganpati|krishna|bala krishna|hanuman|anjaneya|"
    r"shiva|mahadev|srisailam|vishnu|rama|ram navami|sri rama navami|bhadrachalam|sita|lakshmi|saraswati|basara|"
    r"parvati|kali|kartikeya|subrahmanya|murugan|venkateswara|balaji|tirupati|tirumala|narasimha|simhachalam|yadadri|"
    r"annavaram|satyanarayana|prahlad\w*|vamana|garuda|nandi|brahma|radha|yashoda|ekadashi|shivratri|maha shivaratri|"
    r"ugadi|makar sankranti|sankranti|bhogi|kanuma|pongal|bathukamma|bonalu|sammakka|sarakka|medaram|"
    r"diwali|deepavali|navratri|dussehra|dasara|holi|janmashtami|vinayaka chavithi|chavithi|"
    r"ramayana|mahabharata|bhagavatam|bhagavad|potana|markandeya|deity|deities|goddess|gods|temple|gopuram)\b",
    re.IGNORECASE,
)
_TECH_STRONG_RE = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|chatbot|robot\w*|computer\w*|coding|coder|code|program(?:ming|mer)\w*|"
    r"algorithm\w*|internet|wi-?fi|bluetooth|smartphone\w*|phone\w*|apps?|gadget\w*|battery|batteries|"
    r"microchip\w*|processor\w*|laptop\w*|tablet\w*|drone\w*|3d[- ]print\w*|gps|camera\w*|sensor\w*|"
    r"self[- ]driving|electric car\w*|technology|tech|cyber\w*|password\w*|cloud computing|qr code\w*|usb|pixel\w*|"
    r"touch ?screen\w*|virtual reality|augmented reality|hologram\w*|semiconductor\w*|printer\w*|"
    r"microphone\w*|headphone\w*|earbuds?|smartwatch\w*|machine learning|binary|bits?|bytes?|"
    r"sriharikota|satish dhawan|isro|chandrayaan|gaganyaan|aditya[- ]?l1|rocket\w*|satellite\w*)\b",
    re.IGNORECASE,
)

# Rotating Telugu-first devotional / festival / tradition menu. Used as a variety hint for the LLM.
GOD_TOPIC_MENU: tuple[str, ...] = (
    "Tirupati Venkateswara (Balaji)",
    "Narasimha and Prahlad",
    "Sri Rama Navami (Bhadrachalam)",
    "Vinayaka Chavithi (Ganesha)",
    "Ugadi (Telugu New Year)",
    "Makar Sankranti (Bhogi & Kanuma)",
    "Bathukamma (Telangana Flower Festival)",
    "Bonalu Festival",
    "Maha Shivaratri (Srisailam)",
    "Vijayawada Kanaka Durga",
    "Simhachalam Varaha Narasimha",
    "Yadadri Lakshmi Narasimha",
    "Annavaram Satyanarayana Swamy",
    "Hanuman (Anjaneya)",
    "Bala Krishna",
    "Basara Gnana Saraswati",
    "Sammakka Sarakka (Medaram)",
    "Subrahmanya Swamy (Kartikeya)",
    "Vamana Avataram",
    "Garuda and Vinata",
    "Ramayana Tales (Sabari & Jatayu)",
    "Mahabharata Tales (Abhimanyu & Ekalavya)",
    "Bammera Potana (Bhagavatam)",
    "Bhakta Markandeya",
    "Deepavali (Diwali)",
    "Dasara (Vijayadashami)",
)

_TITLE_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "they", "were", "was", "are",
    "have", "has", "just", "like", "what", "how", "why", "did", "does", "can", "will", "his", "her", "its",
    "who", "when", "where", "which", "about", "then", "than", "over", "out", "all", "one", "every", "ever",
    "kid", "kids", "safe", "edition", "tiny", "genius",
    # Tenglish functional stopwords & channel boilerplate
    "oka", "ani", "kani", "kaani", "mari", "nundi", "nunchi", "tho", "ela", "enduku", "enti", "emiti",
    "mana", "ante", "kooda", "kuda", "evaru", "eppudu", "ekkada", "idi", "adi", "ila", "ala", "lo", "ki", "ku",
    "telugu", "pillalu", "pillalaki", "pillala", "kosam", "gurinchi",
}


# --------------------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------------------
def normalize_tokens(text: str) -> set[str]:
    """Lowercase, strip punctuation/stopwords and naive English plurals into a comparable token set (Telugu Unicode + Tenglish safe)."""
    out: set[str] = set()
    for tok in re.findall(r"[\u0c00-\u0c7fa-z0-9]+", str(text or "").lower()):
        is_ascii = tok.isascii()
        if (is_ascii and len(tok) <= 2) or (not is_ascii and len(tok) <= 1) or tok in _TITLE_STOP:
            continue
        if is_ascii:
            if len(tok) > 4 and tok.endswith("ies"):
                tok = tok[:-3] + "y"
            elif len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
                tok = tok[:-1]
        out.add(tok)
    return out


def titles_overlap(a: str, b: str, *, jaccard_min: float = 0.6, overlap_min: float = 0.8) -> bool:
    """True when two titles are near-duplicates by normalized-token overlap."""
    ta, tb = normalize_tokens(a), normalize_tokens(b)
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    if inter == 0:
        return False
    jac = inter / len(ta | tb)
    if jac >= jaccard_min:
        return True
    small = min(len(ta), len(tb))
    return small >= 3 and (inter / small) >= overlap_min


class TitleIndex:
    """Dedupe index over ALL known episode titles (not just the most recent N)."""

    def __init__(self, titles: list[str] | None = None) -> None:
        self._titles: list[str] = []
        self._tokens: list[set[str]] = []
        for t in titles or []:
            self.add(t)

    def add(self, title: str) -> None:
        toks = normalize_tokens(title)
        if toks:
            self._titles.append(str(title))
            self._tokens.append(toks)

    def is_duplicate(self, title: str) -> bool:
        toks = normalize_tokens(title)
        if not toks:
            return True
        for other in self._tokens:
            inter = len(toks & other)
            if not inter:
                continue
            if inter / len(toks | other) >= 0.6:
                return True
            small = min(len(toks), len(other))
            if small >= 3 and inter / small >= 0.8:
                return True
        return False

    def __len__(self) -> int:
        return len(self._titles)


def classify_topic(ep: dict[str, Any]) -> str:
    """Return `library` | `tech` | `god` | `free` for an episode (explicit `topic_category` wins)."""
    explicit = str(ep.get("topic_category") or "").strip().lower()
    if explicit in CATEGORIES:
        return explicit
    chapter = ((ep.get("topic_reference") or {}).get("chapter") or {}) if isinstance(ep.get("topic_reference"), dict) else {}
    if isinstance(chapter, dict) and chapter.get("library"):
        return CAT_LIBRARY
    skey = str(ep.get("series_key") or "").strip()
    title_blob = f"{ep.get('title', '')} {ep.get('hook', '')}"
    if skey == GOD_SERIES_KEY or "devotional" in skey:
        return CAT_GOD
    if _GOD_STRONG_RE.search(str(ep.get("title") or "")):
        return CAT_GOD
    if _TECH_STRONG_RE.search(str(ep.get("title") or "")) or (
        skey in ("science_mysteries", "animals_inventions", "magical_math")
        and len(_TECH_STRONG_RE.findall(title_blob)) >= 2
    ):
        return CAT_TECH
    return CAT_FREE


_TELUGU_UNSAFE_RE = re.compile(
    r"\b(hatya|maranam|champadam|raktham|yuddham|baambu|tupaaki|nasha|madhyam|"
    r"beedi|cigarette|balatkaram|violence|murder|kill|killed|death|dead|terror|"
    r"weapon|gun|blood|sex|drug|drugs|suicide|abuse|bomb|porn|nude|alcohol)\b",
    re.IGNORECASE,
)


def _kid_safe_text(text: str) -> bool:
    blob = str(text or "")
    if _TELUGU_UNSAFE_RE.search(blob):
        return False
    try:
        from core.trends import _UNSAFE_OR_NOISE_RE  # type: ignore

        return not _UNSAFE_OR_NOISE_RE.search(blob)
    except Exception:
        return True


# --------------------------------------------------------------------------------------
# Daily context (trends + optional grounded web search + brain)
# --------------------------------------------------------------------------------------
_CONTEXT_CACHE: dict[str, dict[str, Any]] = {}


def _kid_safe_trends(limit: int = 8) -> list[dict[str, Any]]:
    """Read-only use of core.trends (Google Trends, news RSS, Hacker News) with its kid-safe filters."""
    try:
        from core import trends as core_trends

        raw = core_trends.fetch_live_trends(limit=25, timeout=6)
        tg_re = getattr(core_trends, "_TG_KID_SAFE_RE", None)
    except Exception:
        return []
    safe: list[dict[str, Any]] = []
    for item in raw or []:
        blob = f"{item.get('title', '')} {item.get('context_headline', '')}"
        if str(item.get("source") or "") == "offline_fallback":
            continue
        if tg_re is not None and not tg_re.search(blob):
            continue
        if not _kid_safe_text(blob):
            continue
        safe.append(
            {
                "title": str(item.get("title") or "").strip()[:140],
                "context": str(item.get("context_headline") or "").strip()[:200],
                "source": str(item.get("source") or "trend"),
            }
        )
        if len(safe) >= limit:
            break
    return safe


# Short, concrete Telugu/AP-Telangana/ISRO queries work best with DuckDuckGo News.
_DDG_KID_QUERIES = (
    "ISRO Sriharikota rocket kids",
    "Andhra Pradesh Telangana science school",
    "space astronomy discovery students India",
)
_DDG_FESTIVAL_QUERY = "Telugu festival Ugadi Sankranti Bathukamma Tirupati"
# Only keep headlines a Telugu child-education channel can actually use (tech/science/space/nature/Telugu festivals).
_DDG_TOPICAL_RE = re.compile(
    r"\b(robot\w*|ai|artificial intelligence|science|scientist\w*|space|astronom\w*|isro|sriharikota|satish dhawan|"
    r"chandrayaan|gaganyaan|nasa|planet\w*|moon|mars|invent\w*|technolog\w*|gadget\w*|coding|computer\w*|discover\w*|"
    r"experiment\w*|animal\w*|nature|ocean|dinosaur\w*|festival\w*|ugadi|sankranti|bathukamma|bonalu|tirupati|"
    r"venkateswara|narasimha|bhadrachalam|srisailam|diwali|deepavali|navratri|dussehra|dasara|ganesh\w*|vinayaka\w*|"
    r"puja|temple|deity|lord|shiva|krishna|rama|hanuman|durga|lakshmi|saraswati|telugu|andhra|telangana|"
    r"children|kids|students?|school\w*)\b",
    re.IGNORECASE,
)


def _ddg_web_search(today: dt.date, *, search_fn: Any = None) -> list[str]:
    """DuckDuckGo fallback (keyless, $0, safesearch on): kid-safe tech/ISRO/science buzz + upcoming Telugu festivals.

    Past-day results first (widening to a week when empty); festivals use a week window. Never raises.
    """
    try:
        if search_fn is None:
            from core.shared.web_search import ddg_multi

            search_fn = ddg_multi
        from core.shared.web_search import is_generic_title, is_unsafe_headline
        rows = list(search_fn(_DDG_KID_QUERIES, per_query=5, region="in-en", timelimit="d", safesearch="on", kind="news") or [])
        rows += list(
            search_fn((_DDG_FESTIVAL_QUERY,), per_query=4, region="in-en", timelimit="w", safesearch="on", kind="news") or []
        )
    except Exception:
        return []
    social = ("instagram.com", "facebook.com", "tiktok.com", "x.com", "twitter.com", "youtube.com", "youtu.be", "reddit.com")
    lines: list[str] = []
    seen: set[str] = set()
    for r in rows:
        if any(h in str(r.get("href") or "").lower() for h in social) or is_generic_title(str(r.get("title") or "")):
            continue
        title = re.split(r"\s+[|–—-]\s+", str(r.get("title") or ""))[0]
        line = re.sub(r"\s+", " ", title).strip()[:160]
        if len(line.split()) < 4 or not _kid_safe_text(line) or is_unsafe_headline(line) or not _DDG_TOPICAL_RE.search(line):
            continue
        key = re.sub(r"[^\u0c00-\u0c7fa-z0-9]+", " ", line.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
        if len(lines) >= 8:
            break
    return lines


def _grounded_web_search(llm_cfg: Any, today: dt.date, *, timeout: int = 25) -> list[str]:
    """Best-effort Gemini Google-Search-grounded lookup (free tier) for Telugu-first kid topics. Never raises."""
    api_key = str(getattr(llm_cfg, "gemini_api_key", "") or "").strip()
    if not api_key:
        return []
    try:
        from core.shared import ai_quota

        from core.shared.llm_router import LLMClient

        models = LLMClient(llm_cfg).gemini_model_cascade()[:2]
    except Exception:
        return []
    prompt = (
        f"Today is {today.isoformat()}. List up to 8 short items that are interesting and 100% kid-safe for a "
        "Telugu children's education channel (ages 4-11 in Andhra Pradesh and Telangana): "
        "(a) currently buzzing ISRO/Sriharikota space, technology, science, animal, school-kid or everyday invention news, and "
        "(b) Telugu festivals, temple observances (Tirupati, Bhadrachalam, Srisailam, Ugadi, Sankranti, Bathukamma, Bonalu) "
        "or AP/Telangana cultural days happening within the next 7 days. One item per line, no numbering, max 18 words each. "
        "No politics, crime, war, disasters, money or celebrity gossip."
    )
    for model in models:
        try:
            resp = ai_quota.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json={"contents": [{"parts": [{"text": prompt}]}], "tools": [{"google_search": {}}]},
                timeout=timeout,
            )
            if not resp.ok:
                continue
            cands = resp.json().get("candidates") or []
            parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
            text = "\n".join(str(p.get("text") or "") for p in parts).strip()
            lines = [re.sub(r"^[\-\*•\d\.\)\s]+", "", ln).strip() for ln in text.splitlines()]
            try:
                from core.shared.web_search import is_unsafe_headline
            except Exception:
                is_unsafe_headline = lambda _s: False  # noqa: E731
            lines = [
                ln[:200]
                for ln in lines
                if 12 <= len(ln) <= 260
                and _kid_safe_text(ln)
                and not is_unsafe_headline(ln)
                and _DDG_TOPICAL_RE.search(ln)
            ]
            if lines:
                return lines[:8]
        except Exception:
            continue
    return []


def _context_cache_file(cfg: Any) -> Path | None:
    try:
        return Path(str(cfg.paths.content_brain_file)).parent / "daily_context.json"
    except Exception:
        return None


def _read_context_cache(path: Path | None, today: dt.date, *, use_web: bool, use_trends: bool) -> dict[str, Any] | None:
    try:
        if path is None or not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("date") != today.isoformat() or bool(data.get("use_web")) != use_web or bool(data.get("use_trends")) != use_trends:
            return None
        if not (data.get("web") or data.get("trends")):
            return None
        return {"trends": list(data.get("trends") or []), "web": list(data.get("web") or []), "sources": list(data.get("sources") or [])}
    except Exception:
        return None


def _write_context_cache(path: Path | None, today: dt.date, ctx: dict[str, Any], *, use_web: bool, use_trends: bool) -> None:
    try:
        if path is None:
            return
        payload = {
            "date": today.isoformat(), "use_web": use_web, "use_trends": use_trends,
            "trends": ctx.get("trends") or [], "web": ctx.get("web") or [], "sources": ctx.get("sources") or [],
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def gather_daily_context(
    cfg: Any,
    *,
    brain: dict[str, Any] | None = None,
    today: dt.date | None = None,
    use_web: bool = True,
    use_trends: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Collect kid-safe context for today (cached per process/day). Always returns a dict, never raises."""
    today = today or get_ist_now().date()
    key = f"{getattr(cfg, 'slug', 'tg')}:{today.isoformat()}:{int(use_web)}:{int(use_trends)}"
    if not force and key in _CONTEXT_CACHE:
        return _CONTEXT_CACHE[key]

    ctx: dict[str, Any] = {"date": today.isoformat(), "trends": [], "web": [], "brain": [], "sources": []}
    cache_file = _context_cache_file(cfg)
    disk = None if force else _read_context_cache(cache_file, today, use_web=use_web, use_trends=use_trends)
    if disk:  # one web search per IST day, shared by every CI run via the committed cache file
        ctx["trends"], ctx["web"] = disk["trends"], disk["web"]
        ctx["sources"] = list(disk.get("sources") or [])
    else:
        if use_trends:
            try:
                ctx["trends"] = _kid_safe_trends()
                if ctx["trends"]:
                    ctx["sources"].append("trends")
            except Exception:
                ctx["trends"] = []
        if use_web:
            try:
                llm_cfg = cfg.get_llm_config()
                ctx["web"] = _grounded_web_search(llm_cfg, today)
                if ctx["web"]:
                    ctx["sources"].append("gemini_grounded_search")
            except Exception:
                ctx["web"] = []
            if not ctx["web"]:
                ctx["web"] = _ddg_web_search(today)  # fallback when Gemini grounding is unavailable
                if ctx["web"]:
                    ctx["sources"].append("duckduckgo_search")
        if ctx["web"] or ctx["trends"]:
            _write_context_cache(cache_file, today, ctx, use_web=use_web, use_trends=use_trends)
    try:
        b = brain if brain is not None else load_brain(cfg.paths.content_brain_file)
        pats = [str(p).strip() for p in (b.get("winning_patterns") or []) if str(p).strip()]
        ctx["brain"] = pats[:4]
        tuning = b.get("analytics_tuning") or {}
        ctx["top_series"] = list(tuning.get("top_series") or [])[:3]
        ctx["top_hooks"] = list(tuning.get("top_hooks") or [])[:3]
        ctx["sources"].append("brain")
    except Exception:
        pass
    _CONTEXT_CACHE[key] = ctx
    return ctx


def render_context_block(ctx: dict[str, Any] | None, *, max_chars: int = 600) -> str:
    """Compact 'today's context' text injected into idea + script prompts (empty when nothing is available)."""
    if not ctx:
        return ""
    lines: list[str] = []
    for item in (ctx.get("web") or [])[:5]:
        lines.append(f"- {item}")
    for item in (ctx.get("trends") or [])[:5]:
        lines.append(f"- {item.get('title')}" + (f" ({item.get('context')})" if item.get("context") and item.get("context") != item.get("title") else ""))
    if not lines:
        return ""
    block = f"TODAY'S CONTEXT ({ctx.get('date')}; kid-safe buzz, use ONLY if it fits the topic; never invent facts):\n" + "\n".join(lines)
    return block[:max_chars]


# --------------------------------------------------------------------------------------
# Catalog helpers
# --------------------------------------------------------------------------------------
def _parse_date(raw: Any) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(raw)[:10])
    except Exception:
        return None


def _status(ep: dict[str, Any]) -> str:
    st = str(ep.get("status") or "pending").strip().lower()
    return st if st in VALID_STATUSES else "pending"


def _has_script(ep: dict[str, Any]) -> bool:
    return isinstance(ep.get("script_override"), list) and len(ep["script_override"]) >= 7


def _slot_table(cfg: Any) -> list[tuple[str, str, float]]:
    """Return `[(slot_id, 'HH:MM', prior_weight)]` in channel order."""
    out: list[tuple[str, str, float]] = []
    try:
        for sid, sc in cfg.slots.items():
            out.append((str(sid), str(sc.time_ist), float(getattr(sc, "prior_weight", 0.5) or 0.5)))
    except Exception:
        out = []
    if not out:
        out = [
            ("slot_1_0730", "09:30", 0.85),
            ("slot_2_1230", "12:30", 0.85),
            ("slot_4_1630", "16:30", 0.88),
            ("slot_5_1900", "19:00", 0.96),
        ]
    return out


def _series_tracks() -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    from tinygenius.uploaders.playlist_replenisher import SERIES_TRACKS, TRACK_BY_KEY

    return SERIES_TRACKS, TRACK_BY_KEY


def _latest_playlist_for(episodes: list[dict[str, Any]], skey: str, track: dict[str, Any]) -> tuple[str, int]:
    best_vol, best_name = 1, track["playlist_name"]
    for e in episodes:
        if e.get("series_key") != skey:
            continue
        vol = int(e.get("playlist_volume") or 1)
        if vol >= best_vol and e.get("playlist_name"):
            best_vol, best_name = vol, str(e["playlist_name"])
    return best_name, best_vol


def _set_schedule(
    ep: dict[str, Any],
    date: dt.date,
    slot: str,
    time_ist: str,
    launch_start: dt.date,
) -> None:
    day = (date - launch_start).days + 1
    week = ((day - 1) // 7) + 1
    w_start = (launch_start + dt.timedelta(days=(week - 1) * 7)).isoformat()
    w_end = (launch_start + dt.timedelta(days=week * 7 - 1)).isoformat()
    ep["scheduled_date"] = date.isoformat()
    ep["day"] = day
    ep["week"] = week
    ep["week_label"] = f"Week {week} ({w_start} to {w_end})"
    ep["slot"] = slot
    ep["publish_time_ist"] = time_ist


def _recompute_playlist_orders(episodes: list[dict[str, Any]]) -> None:
    by_pl: dict[str, list[dict[str, Any]]] = {}
    for e in episodes:
        by_pl.setdefault(str(e.get("playlist_name") or e.get("series")), []).append(e)
    for plist in by_pl.values():
        plist.sort(key=lambda e: (str(e.get("scheduled_date") or ""), str(e.get("publish_time_ist") or ""), int(e.get("episode_id") or 0)))
        for idx, e in enumerate(plist, start=1):
            if e.get("playlist_order") != idx:
                e["playlist_order"] = idx


# --------------------------------------------------------------------------------------
# LLM idea generation
# --------------------------------------------------------------------------------------
IdeaGenerator = Callable[[str, str], "tuple[Any, str]"]


def _default_idea_generator(cfg: Any) -> IdeaGenerator:
    from core.shared.llm_router import LLMClient

    client = LLMClient(cfg.get_llm_config())

    def _gen(prompt: str, system_prompt: str) -> tuple[Any, str]:
        for _attempt in range(2):
            parsed, src = client.generate_json(
                prompt,
                system_prompt=system_prompt,
                timeout=60,
                max_tokens=2600,
                temperature=0.85,
                expect_type=dict,
            )
            if isinstance(parsed, dict):
                return parsed, src
        return None, "none"

    return _gen


def _god_focus_hints(existing_titles: list[str], count: int, web_lines: list[str]) -> list[str]:
    """Pick the least-covered deity/festival subjects (plus any festival hinted by web context)."""
    counts: Counter[str] = Counter()
    low_titles = " ".join(t.lower() for t in existing_titles)
    for subject in GOD_TOPIC_MENU:
        key = re.sub(r"\(.*?\)", "", subject).split(" and ")[0].strip().lower()
        counts[subject] = low_titles.count(key) if key else 0
    hints: list[str] = []
    for line in web_lines:
        low = line.lower()
        if any(
            w in low
            for w in (
                "festival", "jayanti", "puja", "purnima", "diwali", "deepavali", "navratri", "dasara",
                "ugadi", "sankranti", "bathukamma", "bonalu", "tirupati", "chavithi", "navami", "shivaratri",
            )
        ):
            hints.append(f"upcoming Telugu observance mentioned today: {line[:100]}")
            break
    ranked = sorted(GOD_TOPIC_MENU, key=lambda s: (counts[s], GOD_TOPIC_MENU.index(s)))
    hints.extend(ranked[: max(0, count - len(hints)) + 2])
    return hints[: count + 2]


def _build_idea_prompt(
    *,
    date: dt.date,
    needs: dict[str, int],
    ctx_block: str,
    brain: dict[str, Any],
    avoid_titles: list[str],
    god_hints: list[str],
    day_series: list[str],
) -> tuple[str, str]:
    allowed = ", ".join(ALL_SERIES_KEYS)
    pats = "; ".join(str(p) for p in (brain.get("winning_patterns") or [])[:3])
    banned = ", ".join(str(c) for c in (brain.get("banned_cliches") or []))
    want = []
    if needs.get(CAT_TECH):
        want.append(f"{needs[CAT_TECH]} TECH")
    if needs.get(CAT_GOD):
        want.append(f"{needs[CAT_GOD]} GOD")
    if needs.get(CAT_FREE):
        want.append(f"{needs[CAT_FREE]} FREE")
    system_prompt = (
        "You are the content planner for Tiny Genius Telugu, a 100% Telugu-first kid-safe educational YouTube Shorts "
        "channel for Telugu children ages 4-11 and their families in Andhra Pradesh & Telangana. "
        "You output ONLY valid JSON. All `title`, `hook`, and `takeaway` fields MUST be written in natural conversational "
        "Tenglish (Romanized Telugu mixed with simple everyday words kids speak at home). Everything must be accurate, warm, and G-rated."
    )
    prompt = (
        f"Plan Telugu-first Shorts for {date.isoformat()}. Create EXACTLY these episodes: {', '.join(want)}.\n\n"
        "TELUGU DAILY-LIFE & CULTURAL SCOPE (MANDATORY FOR ALL EPISODES)\n"
        "- Ground episodes in warm Telugu storytelling relatable to kids in AP & Telangana: "
        "switch naturally between the topic's true world (Sriharikota/ISRO space orbit, historic Telugu/Indian kingdoms, lush forests, labs) "
        "and everyday family/school comparisons (Amma's kitchen, school bus, gully cricket) ONLY where an analogy genuinely clarifies the science or math—NEVER repeat the same prop/setting back-to-back.\n"
        "- Include strong Space / ISRO / NASA / Moon / Mars / Sun cosmic curiosity regularly inside 'space_cosmos' or Space-angled 'tech' episodes, without forcing 'rocket' words into unrelated Wi-Fi/battery topics.\n"
        "- Write `title`, `hook`, and `takeaway` in natural spoken Tenglish (vary hooks beyond 'ela?' or 'meeku telusa?'). "
        "Keep `visual_idea` in English describing a vivid 2D scene with zero text in art.\n\n"
        "CATEGORY RULES\n"
        "- TECH: kid-friendly technology, Sriharikota/ISRO/NASA rockets, satellites, AI, solar, batteries, coding, or everyday gadgets "
        "explained clearly via crisp relatable analogies. "
        f"series_key MUST be '{TECH_SERIES_KEY}'.\n"
        "- GOD: respectful, FACTUAL, story-based information about Telugu-cherished deities, temples, and festivals "
        "(Sri Rama Navami, Vinayaka Chavithi, Ugadi, Sankranti, Bathukamma, Bonalu, Sammakka Sarakka, Maha Shivaratri, Vijayawada Kanaka Durga, Srisailam, Bhadrachalam, Basara Saraswati, Narasimha/Prahlad, Tirupati Venkateswara). "
        "Pick a DIFFERENT deity/festival from the most recent pending days! Attribute beliefs ('Ramayanam lo...', 'Bhaktulu Ugadi roju...'). Never mock, never preach, no scary imagery. "
        f"series_key MUST be '{GOD_SERIES_KEY}'. Subject ideas (least covered so far): {', '.join(god_hints) or 'Sammakka Sarakka (Medaram)'}.\n"
        "- FREE: fresh, non-repetitive Telugu curiosity — Space & Cosmic Wonders (space_cosmos: Chandrayaan, Aditya-L1, planets, stars, eclipses), "
        "Telugu heroes/wonders (indian_history_wonders: Charminar, Lepakshi, Potana, Satish Dhawan, Visvesvaraya, Tenali—avoid repeating recent heroes!), "
        "amazing Indian animals/inventions (animals_inventions), or magical math tricks (magical_math). "
        f"Pick a series_key from: {allowed}. NEVER tech-gadget or god topics. "
        f"Already used series today (prefer others): {', '.join(day_series) or 'none'}. "
        "Prefer topics connected to today's context when one fits naturally.\n\n"
        f"{ctx_block}\n\n"
        f"Winning patterns to follow: {pats}\n"
        f"Banned hook cliches: {banned}\n"
        "Titles already used (do NOT repeat or paraphrase): " + " | ".join(avoid_titles[:60]) + "\n\n"
        "Each episode needs: category (tech|god|free), series_key, title (<=60 chars, curiosity-driven Tenglish, no hashtags, no emoji), "
        "hook (8-14 words in natural Tenglish ending with '?', concrete and visual), "
        "takeaway (1-2 plain Tenglish sentences with ONLY verifiable facts), "
        "visual_idea (concrete English 2D scene description in Telugu/Indian setting, no text), "
        "youtube_tags (5 lowercase Tenglish/Telugu search phrases like 'telugu kids stories', 'telugu science shorts'), "
        "context_note (<=160 chars: why this topic is timely today, or empty string).\n"
        'Return ONLY: {"episodes": [{"category": "...", "series_key": "...", "title": "...", "hook": "...", '
        '"takeaway": "...", "visual_idea": "...", "youtube_tags": ["..."], "context_note": "..."}]}'
    )
    return prompt, system_prompt


_NON_TELUGU_MYTH_RE = re.compile(
    r"\b(zeus|athena|thor|odin|loki|greek myth\w*|norse myth\w*|egyptian myth\w*|ra and isis|christmas|hanukkah|eid)\b",
    re.IGNORECASE,
)


def _validate_idea(
    item: Any,
    *,
    want_cat: str,
    index: TitleIndex,
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip().strip('"')
    hook = re.sub(r"\s+", " ", str(item.get("hook") or "")).strip()
    takeaway = re.sub(r"\s+", " ", str(item.get("takeaway") or "")).strip()
    visual = re.sub(r"\s+", " ", str(item.get("visual_idea") or "")).strip()
    if not (title and hook and takeaway):
        return None
    title = re.sub(r"\s*#\w+", "", title).strip()
    if len(title) > 70:
        title = title[:69].rsplit(" ", 1)[0].rstrip(" ,;:-(") + "!"
    if not _kid_safe_text(f"{title} {hook} {takeaway} {visual}"):
        return None
    if index.is_duplicate(title):
        return None
    if "?" not in hook:
        hook = hook.rstrip(".! ") + "?"
    cat = str(item.get("category") or want_cat).strip().lower()
    if cat != want_cat:
        return None
    skey = str(item.get("series_key") or "").strip()
    if want_cat == CAT_GOD:
        if _NON_TELUGU_MYTH_RE.search(f"{title} {hook}"):
            return None
        skey = GOD_SERIES_KEY
    elif want_cat == CAT_TECH:
        skey = TECH_SERIES_KEY
    elif skey not in ALL_SERIES_KEYS:
        skey = "science_mysteries"
    if want_cat == CAT_FREE:
        if _GOD_STRONG_RE.search(title) or _NON_TELUGU_MYTH_RE.search(title):
            return None
        if len(_TECH_STRONG_RE.findall(title)) >= 1 and re.search(
            r"\b(ai|robot\w*|computer\w*|coding|internet|wi-?fi|smartphone\w*|gadget\w*|chatbot)\b", title, re.I
        ):
            return None
    tags = [str(t).strip().lower() for t in (item.get("youtube_tags") or []) if str(t).strip()][:8]
    return {
        "title": title,
        "hook": hook,
        "takeaway": takeaway,
        "visual_idea": visual or f"Vivid Telugu storybook 2D illustration of {title}",
        "youtube_tags": tags or ["telugu kids", "tiny genius telugu", "telugu stories", "tenglish shorts"],
        "series_key": skey,
        "context_note": str(item.get("context_note") or "").strip()[:200],
    }


# --------------------------------------------------------------------------------------
# The planner
# --------------------------------------------------------------------------------------
def _priority_key(ep: dict[str, Any]) -> tuple[int, int, str, int]:
    """Lower sorts first: locked/scripted episodes are kept preferentially."""
    return (
        0 if _status(ep) != "pending" else 1,
        0 if _has_script(ep) else 1,
        str(ep.get("scheduled_date") or "9999"),
        int(ep.get("episode_id") or 0),
    )


def _assign_slot(
    ep: dict[str, Any],
    cat: str,
    taken: set[str],
    slots: list[tuple[str, str, float]],
    tracks_by_key: dict[str, dict[str, Any]],
    *,
    keep_current: bool,
) -> tuple[str, str]:
    slot_ids = [s[0] for s in slots]
    times = {s[0]: s[1] for s in slots}
    cur = str(ep.get("slot") or "")
    if keep_current and cur in slot_ids and cur not in taken:
        return cur, times[cur]
    prefs: list[str] = []
    if cat == CAT_LIBRARY:
        prefs.append(LIBRARY_PREFERRED_SLOT)
    elif cat == CAT_GOD:
        prefs.append(GOD_PREFERRED_SLOT)
    elif cat == CAT_TECH:
        prefs.append(TECH_PREFERRED_SLOT)
    tr = tracks_by_key.get(str(ep.get("series_key") or ""))
    if tr:
        prefs.append(tr["slot"])
    prefs.extend(s[0] for s in sorted(slots, key=lambda s: -s[2]))
    for sid in prefs:
        if sid in slot_ids and sid not in taken:
            return sid, times[sid]
    raise RuntimeError(f"All daily slots {slot_ids} are already occupied; refusing to double-book.")


def replenish_daily_queue(
    state: dict[str, Any],
    cfg: Any,
    *,
    dry_run: bool = False,
    idea_generator: IdeaGenerator | None = None,
    context: dict[str, Any] | None = None,
    today: dt.date | None = None,
    horizon_days: int | None = None,
    fresh_free_per_day: int | None = None,
    daily_mix: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Make every date in the horizon contain the daily mix; mutates ``state['episodes']`` in place."""
    logger = get_logger("queue_planner")
    extra = getattr(cfg, "extra", {}) or {}
    mix = dict(DEFAULT_DAILY_MIX)
    mix.update({k: int(v) for k, v in (daily_mix or extra.get("queue_daily_mix") or {}).items() if k in CATEGORIES})
    horizon = int(horizon_days if horizon_days is not None else extra.get("queue_horizon_days", 6) or 6)
    fresh = int(fresh_free_per_day if fresh_free_per_day is not None else extra.get("queue_fresh_free_per_day", 1) or 0)
    fresh = max(0, min(fresh, mix[CAT_FREE]))
    today = today or get_ist_now().date()

    tracks, tracks_by_key = _series_tracks()
    slots = _slot_table(cfg)
    launch_start = _parse_date(state.get("launch_start_date") or getattr(cfg, "launch_start_date", None)) or dt.date(2026, 12, 7)

    real_eps: list[dict[str, Any]] = state.setdefault("episodes", [])
    episodes = copy.deepcopy(real_eps) if dry_run else real_eps

    # 1. Stamp explicit topic_category on pending episodes lacking one.
    stamped = 0
    for ep in episodes:
        if _status(ep) == "pending" and str(ep.get("topic_category") or "") not in CATEGORIES:
            ep["topic_category"] = classify_topic(ep)
            stamped += 1

    index = TitleIndex([str(e.get("title") or "") for e in episodes])
    first_day = today + dt.timedelta(days=1)
    horizon_dates = [first_day + dt.timedelta(days=i) for i in range(horizon)]
    horizon_end = horizon_dates[-1]

    def _cat(ep: dict[str, Any]) -> str:
        return classify_topic(ep)

    def _movable(ep: dict[str, Any]) -> bool:
        d = _parse_date(ep.get("scheduled_date"))
        return _status(ep) == "pending" and d is not None and d >= first_day

    # 2. Per-date keep/overflow within the horizon.
    pools: dict[str, list[dict[str, Any]]] = {c: [] for c in CATEGORIES}
    keep: dict[dt.date, dict[str, list[dict[str, Any]]]] = {}
    for d in horizon_dates:
        on_day = [e for e in episodes if _parse_date(e.get("scheduled_date")) == d]
        on_day.sort(key=_priority_key)
        kept: dict[str, list[dict[str, Any]]] = {c: [] for c in CATEGORIES}
        # Locked (non-pending) episodes always count, even beyond quota.
        for e in on_day:
            if not _movable(e):
                kept[_cat(e)].append(e)
        llm_free_present = sum(1 for e in kept[CAT_FREE] if e.get("topic_source") == LLM_SOURCE_TAG)
        for e in on_day:
            if not _movable(e):
                continue
            c = _cat(e)
            limit = mix[c]
            if c == CAT_FREE:
                kept_llm = sum(1 for k in kept[CAT_FREE] if k.get("topic_source") == LLM_SOURCE_TAG)
                if e.get("topic_source") == LLM_SOURCE_TAG:
                    cap_here = limit
                else:
                    cap_here = limit - max(0, fresh - max(llm_free_present, kept_llm))
                    # never displace a scripted (already prepared) catalog episode
                    if _has_script(e):
                        cap_here = limit
                if len(kept[c]) < min(limit, cap_here):
                    kept[c].append(e)
                else:
                    pools[c].append(e)
            else:
                if len(kept[c]) < limit:
                    kept[c].append(e)
                else:
                    pools[c].append(e)
        keep[d] = kept

    # Episodes beyond the horizon (movable) become pool candidates, earliest first.
    for e in sorted((x for x in episodes if _movable(x) and _parse_date(x.get("scheduled_date")) > horizon_end), key=_priority_key):
        pools[_cat(e)].append(e)

    def _pick_from_pool(cat: str, day_series: list[str]) -> dict[str, Any] | None:
        pool = pools[cat]
        if not pool:
            return None
        if cat == CAT_FREE:
            pool.sort(key=lambda e: (str(e.get("series_key")) in day_series, _priority_key(e)))
        else:
            pool.sort(key=_priority_key)
        return pool.pop(0)

    # 3. Fill deficits from the pool (catalog reuse), leaving `fresh` free slot(s) for LLM when possible.
    moves: list[dict[str, Any]] = []
    needs_by_date: dict[dt.date, dict[str, int]] = {}
    for d in horizon_dates:
        kept = keep[d]
        day_series = [str(e.get("series_key")) for cat_l in kept.values() for e in cat_l]
        for c in (CAT_LIBRARY, CAT_GOD, CAT_TECH):
            while len(kept[c]) < mix[c]:
                cand = _pick_from_pool(c, day_series)
                if cand is None:
                    break
                kept[c].append(cand)
                day_series.append(str(cand.get("series_key")))
        llm_free = sum(1 for e in kept[CAT_FREE] if e.get("topic_source") == LLM_SOURCE_TAG)
        catalog_free_cap = mix[CAT_FREE] - max(0, fresh - llm_free)
        while len(kept[CAT_FREE]) < catalog_free_cap:
            cand = _pick_from_pool(CAT_FREE, day_series)
            if cand is None:
                break
            kept[CAT_FREE].append(cand)
            day_series.append(str(cand.get("series_key")))
        needs_by_date[d] = {c: max(0, mix[c] - len(kept[c])) for c in CATEGORIES}

    # 4. LLM generation for what is still missing (never in dry-run; failures are skipped, not faked).
    # Serial `library` chapters are supplied by core.topics / story_library, never improvised by the planner LLM.
    ctx = context
    brain = load_brain(cfg.paths.content_brain_file) if hasattr(cfg, "paths") else load_brain()
    generated: list[dict[str, Any]] = []
    llm_errors: list[str] = []
    max_id = max((int(e.get("episode_id") or 0) for e in episodes), default=0)
    max_seq = max((int(e.get("sequence_no") or 0) for e in episodes), default=0)
    total_needed = sum(v for need in needs_by_date.values() for c, v in need.items() if c != CAT_LIBRARY)

    if total_needed and not dry_run:
        if ctx is None:
            ctx = gather_daily_context(cfg, brain=brain, today=today)
        ctx_block = render_context_block(ctx)
        gen = idea_generator
        if gen is None:
            try:
                gen = _default_idea_generator(cfg)
            except Exception as exc:  # no LLM config -> skip generation entirely
                llm_errors.append(f"llm_unavailable: {exc}")
                gen = None
        all_titles = [str(e.get("title") or "") for e in episodes]
        recent_first = list(reversed(all_titles))
        for d in horizon_dates:
            need = needs_by_date[d]
            llm_need = {c: v for c, v in need.items() if c != CAT_LIBRARY and v > 0}
            if not llm_need or gen is None:
                continue
            kept = keep[d]
            day_series = [str(e.get("series_key")) for cat_l in kept.values() for e in cat_l]
            hints = _god_focus_hints(all_titles, llm_need.get(CAT_GOD, 0), (ctx or {}).get("web") or []) if llm_need.get(CAT_GOD) else []
            prompt, system_prompt = _build_idea_prompt(
                date=d,
                needs=llm_need,
                ctx_block=ctx_block,
                brain=brain,
                avoid_titles=recent_first,
                god_hints=hints,
                day_series=day_series,
            )
            try:
                parsed, src = gen(prompt, system_prompt)
            except Exception as exc:
                llm_errors.append(f"{d}: {exc}")
                continue
            items = (parsed or {}).get("episodes") if isinstance(parsed, dict) else None
            if not isinstance(items, list):
                llm_errors.append(f"{d}: no_episodes_in_response")
                continue
            remaining = dict(need)
            for item in items:
                want = str((item or {}).get("category") or "").strip().lower() if isinstance(item, dict) else ""
                if want == CAT_LIBRARY or want not in CATEGORIES or remaining.get(want, 0) <= 0:
                    continue
                valid = _validate_idea(item, want_cat=want, index=index)
                if valid is None:
                    continue
                skey = valid["series_key"]
                track = tracks_by_key.get(skey) or tracks_by_key[TECH_SERIES_KEY]
                pname, pvol = _latest_playlist_for(episodes, skey, track)
                max_id += 1
                max_seq += 1
                rec = {
                    "episode_id": max_id,
                    "sequence_no": max_seq,
                    "playlist_key": f"{skey}_v{pvol}",
                    "day": 1,
                    "week": 1,
                    "week_label": "",
                    "scheduled_date": d.isoformat(),
                    "slot": track["slot"],
                    "publish_time_ist": track["publish_time_ist"],
                    "series": track["series"],
                    "series_key": skey,
                    "playlist_name": pname,
                    "playlist_volume": pvol,
                    "playlist_order": 0,
                    "visual_mode": track["visual_mode"],
                    "use_mascot": bool(track["use_mascot"]),
                    "tts_lang": "te-IN",
                    "title": valid["title"],
                    "hook": valid["hook"],
                    "takeaway": valid["takeaway"],
                    "visual_idea": valid["visual_idea"],
                    "youtube_title": valid["title"][:70],
                    "youtube_tags": valid["youtube_tags"],
                    "status": "pending",
                    "video_path": None,
                    "youtube_url": None,
                    "instagram_url": None,
                    "facebook_url": None,
                    "updated_at": None,
                    "topic_category": want,
                    "topic_source": LLM_SOURCE_TAG,
                    "queue_llm_source": src,
                    "created_at": get_ist_now().isoformat(timespec="seconds"),
                }
                if valid.get("context_note"):
                    rec["daily_context"] = valid["context_note"]
                remaining[want] -= 1
                index.add(valid["title"])
                kept[want].append(rec)
                generated.append(rec)
                day_series.append(skey)
            needs_by_date[d] = {c: max(0, v) for c, v in remaining.items()}

        # LLM could not fill some free slots: back-fill from the pool beyond the fresh cap (no placeholders).
        for d in horizon_dates:
            kept = keep[d]
            day_series = [str(e.get("series_key")) for cat_l in kept.values() for e in cat_l]
            while len(kept[CAT_FREE]) < mix[CAT_FREE]:
                cand = _pick_from_pool(CAT_FREE, day_series)
                if cand is None:
                    break
                kept[CAT_FREE].append(cand)
                day_series.append(str(cand.get("series_key")))
            needs_by_date[d] = {c: max(0, mix[c] - len(kept[c])) for c in CATEGORIES}

    # 5. Materialise schedule: dates/slots for everything planned inside the horizon.
    gen_ids = {id(g) for g in generated}
    slot_time = {sid: tm for sid, tm, _w in slots}
    valid_slots = set(slot_time)
    for d in horizon_dates:
        kept = keep[d]
        order = [(c, e) for c in (CAT_LIBRARY, CAT_TECH, CAT_GOD, CAT_FREE) for e in kept[c]]
        locked = [e for _c, e in order if _status(e) != "pending"]
        taken: set[str] = {str(e.get("slot")) for e in locked}
        placed: set[int] = set()
        # (a) episodes already on this date keep their slot when it is valid and unique.
        for c, e in order:
            if id(e) in gen_ids or _status(e) != "pending":
                continue
            cur = str(e.get("slot") or "")
            if _parse_date(e.get("scheduled_date")) == d and cur in valid_slots and cur not in taken:
                taken.add(cur)
                placed.add(id(e))
                if e.get("publish_time_ist") != slot_time[cur]:
                    e["publish_time_ist"] = slot_time[cur]
                e["topic_category"] = c
        # (b) everything else (moved-in catalog episodes + new LLM episodes) gets a fresh slot.
        for c, e in order:
            if id(e) in placed or _status(e) != "pending":
                continue
            if len(taken) >= len(slots):
                pools[c].append(e)
                continue
            slot, tm = _assign_slot(e, c, taken, slots, tracks_by_key, keep_current=False)
            taken.add(slot)
            before = (e.get("scheduled_date"), e.get("slot"))
            _set_schedule(e, d, slot, tm, launch_start)
            e["topic_category"] = c
            if id(e) not in gen_ids and before != (e.get("scheduled_date"), e.get("slot")):
                moves.append({"episode_id": e.get("episode_id"), "from": before[0], "to": d.isoformat(), "slot": slot})

    # 6. Repack remaining pool episodes after the horizon (max density per category quota, leaving fresh LLM room).
    leftovers = [e for cat in CATEGORIES for e in pools[cat]]
    if leftovers:
        tail_date = horizon_end + dt.timedelta(days=1)
        by_cat: dict[str, list[dict[str, Any]]] = {c: sorted([e for e in pools[c]], key=_priority_key) for c in CATEGORIES}
        tail_free_cap = max(1, mix[CAT_FREE] - fresh)
        guard = 0
        while any(by_cat.values()) and guard < 400:
            guard += 1
            day_eps: list[tuple[str, dict[str, Any]]] = []
            for c, cap in ((CAT_LIBRARY, mix[CAT_LIBRARY]), (CAT_TECH, mix[CAT_TECH]), (CAT_GOD, mix[CAT_GOD]), (CAT_FREE, tail_free_cap)):
                existing_locked = sum(
                    1
                    for e in episodes
                    if _parse_date(e.get("scheduled_date")) == tail_date and not _movable(e) and _cat(e) == c
                )
                for _ in range(max(0, cap - existing_locked)):
                    if by_cat[c]:
                        day_eps.append((c, by_cat[c].pop(0)))
            taken = {
                str(e.get("slot"))
                for e in episodes
                if _parse_date(e.get("scheduled_date")) == tail_date and not _movable(e)
            }
            for idx_ep, (c, e) in enumerate(day_eps):
                if len(taken) >= len(slots):
                    for rem_c, rem_e in day_eps[idx_ep:]:
                        by_cat[rem_c].insert(0, rem_e)
                    break
                slot, tm = _assign_slot(e, c, taken, slots, tracks_by_key, keep_current=True)
                taken.add(slot)
                before = (e.get("scheduled_date"), e.get("slot"))
                _set_schedule(e, tail_date, slot, tm, launch_start)
                e["topic_category"] = c
                if before != (e.get("scheduled_date"), e.get("slot")):
                    moves.append({"episode_id": e.get("episode_id"), "from": before[0], "to": tail_date.isoformat(), "slot": slot})
            tail_date += dt.timedelta(days=1)

    if generated and not dry_run:
        episodes.extend(generated)
    if not dry_run and (generated or moves or stamped):
        _recompute_playlist_orders(episodes)

    summary_days = {}
    for d in horizon_dates:
        kept = keep[d]
        summary_days[d.isoformat()] = {c: len(kept[c]) for c in CATEGORIES}
    result = {
        "ok": True,
        "dry_run": dry_run,
        "added": len(generated),
        "reason": (
            "queue_complete" if not total_needed else ("generated" if generated else ("llm_unavailable" if llm_errors else "nothing_generated"))
        ),
        "episode_ids": [g["episode_id"] for g in generated],
        "topics": [g["title"] for g in generated],
        "modified": bool(generated or moves or stamped),
        "rescheduled": len(moves),
        "classified": stamped,
        "horizon": [horizon_dates[0].isoformat(), horizon_end.isoformat()],
        "still_missing": {d.isoformat(): v for d, v in needs_by_date.items() if any(v.values())},
        "composition": summary_days,
        "llm_errors": llm_errors[:5],
        "context_sources": (ctx or {}).get("sources", []) if ctx else [],
    }
    if not dry_run:
        log_event("queue.replenish", status="ok" if not llm_errors else "partial", details={k: result[k] for k in ("added", "rescheduled", "classified", "still_missing", "llm_errors")})
        logger.info("Queue replenished: +%s new, %s rescheduled, missing=%s", len(generated), len(moves), result["still_missing"])
    return result


__all__ = [
    "CATEGORIES",
    "CAT_FREE",
    "CAT_GOD",
    "CAT_LIBRARY",
    "CAT_TECH",
    "DEFAULT_DAILY_MIX",
    "GOD_PREFERRED_SLOT",
    "GOD_SERIES_KEY",
    "LIBRARY_PREFERRED_SLOT",
    "TECH_PREFERRED_SLOT",
    "TECH_SERIES_KEY",
    "TitleIndex",
    "classify_topic",
    "gather_daily_context",
    "normalize_tokens",
    "render_context_block",
    "replenish_daily_queue",
    "titles_overlap",
]
