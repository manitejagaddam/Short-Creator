"""Daily-context gathering for Zinker premises and scripts ($0, read-only, never raises).

Layers (each optional, degrade in order; the caller never crashes):

1. Gemini *grounded* web search (Google Search tool) - best-effort, free-tier friendly, one call per refresh.
   Uses `LLMClient.generate_grounded_text` when core provides it, otherwise a minimal REST call built from
   the injected `LLMClient.config` (key + model cascade). Never reads env/.env itself.
2. `core.trends.fetch_live_trends` (Google Trends / Google News RSS / Hacker News) - read-only use.
3. Static calendar/seasonal hints for India (always available, offline).
4. Brain-only: empty context -> prompts simply omit the block.

The result is cached for a few hours in `<data_dir>/daily_context.json` so premise generation and the
following script generation share one fetch.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from zinker.config import DATA_DIR, atomic_write_json, get_ist_now
from zinker.name_scrub import scrub_text

CACHE_NAME = "daily_context.json"
CACHE_TTL_HOURS = 24.0  # plus a same-IST-day check in _load_cache => one web search per day
MAX_SUMMARY_CHARS = 1500

_SEASON_HINTS: dict[int, str] = {
    1: "January: Republic Day, Makar Sankranti/Pongal, kite season, back-to-college after winter break, mid-sem prep.",
    2: "February: board-exam fear, Valentine's week awkwardness, farewell/fresher prep, cold mornings.",
    3: "March: board exams and finals, Holi chaos, summer heat starts, IPL fever building.",
    4: "April: results anxiety, summer holidays plans, IPL matches, mango season, ACs and power cuts.",
    5: "May: peak heat, summer break boredom, entrance-exam results, wedding season, IPL playoffs.",
    6: "June: monsoon arrives, new academic year, new class/hostel/roommates, college admissions.",
    7: "July: monsoon commute chaos, waterlogging, new-batch freshers, attendance shortage panic.",
    8: "August: Independence Day, Raksha Bandhan, rainy college days, internal assessments.",
    9: "September: Ganesh Chaturthi, mid-sem exams, festive-season sales, Teachers' Day.",
    10: "October: Navratri/Dussehra, Diwali shopping, festive sale cart panic, cricket world-cup mood.",
    11: "November: Diwali cleaning/holidays, pollution and sniffles, wedding season begins, pre-semester prep.",
    12: "December: semester exams and last-minute revision, winter mornings, New Year plans, year-end reels and recaps.",
}

_UNSAFE_RE = re.compile(
    r"\b(war|attack|killed|dead|death|murder|rape|terror|bomb|election|riot|protest|suicide|religion|caste|communal)\b",
    re.IGNORECASE,
)


def seasonal_hint(now: dt.datetime | None = None) -> str:
    now = now or get_ist_now()
    return f"{now.strftime('%A %d %b %Y')} (IST). {_SEASON_HINTS.get(now.month, '')}".strip()


def _clean_line(text: Any, limit: int = 170) -> str:
    out = re.sub(r"\s+", " ", str(text or "")).strip(" -*•\t")
    out = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", out)  # drop grounding citation markers
    return scrub_text(out)[:limit]


def _cache_path(cfg: Any | None) -> Path:
    data_dir = getattr(getattr(cfg, "paths", None), "data_dir", None)
    return Path(data_dir if data_dir else DATA_DIR) / CACHE_NAME


def _load_cache(path: Path, now: dt.datetime, ttl_hours: float) -> dict[str, Any] | None:
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        ts = dt.datetime.fromisoformat(str(data.get("fetched_at")))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=now.tzinfo)
        # One search per IST day: valid only on the same calendar day (and within ttl_hours as a safety net).
        same_day = ts.astimezone(now.tzinfo).date() == now.date() if now.tzinfo else ts.date() == now.date()
        if same_day and (now - ts).total_seconds() <= ttl_hours * 3600 and str(data.get("summary") or "").strip():
            return data
    except Exception:
        return None
    return None


def _grounded_via_rest(client: Any, prompt: str, timeout: int = 40) -> str:
    """Minimal Gemini `google_search` grounded call using the injected client's key + model cascade."""
    from core.shared import ai_quota

    cfg = getattr(client, "config", None)
    api_key = str(getattr(cfg, "gemini_api_key", "") or "").strip()
    if not api_key:
        return ""
    base = "https://generativelanguage.googleapis.com/v1beta/models"
    models = list(client.gemini_model_cascade()) if hasattr(client, "gemini_model_cascade") else []
    for model in models[:3]:
        try:
            resp = ai_quota.post(
                f"{base}/{model}:generateContent",
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {"temperature": 0.4, "maxOutputTokens": 900},
                },
                timeout=timeout,
            )
            if resp.ok:
                cands = resp.json().get("candidates") or []
                if cands:
                    parts = (cands[0].get("content") or {}).get("parts") or []
                    text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                    if text:
                        return text
            if resp.status_code in {400, 403, 404}:
                continue
        except Exception:
            continue
        time.sleep(0.5)
    return ""


def grounded_search_lines(client: Any, now: dt.datetime, *, limit: int = 8) -> list[str]:
    """Best-effort Gemini grounded search for what Indian teens/college students are talking about today."""
    if client is None:
        return []
    prompt = (
        f"Today is {now.strftime('%A %d %B %Y')} in India. Using web search, list up to {limit} things that Indian teens "
        "and college students are joking about or relating to RIGHT NOW (last 48 hours): viral reel/meme formats, exam or "
        "result-season moments, relatable phone/app/UPI/campus situations, cricket or movie talk, festival/weather moments. "
        "STRICT: nothing about war, crime, politics, tragedy, religion, caste or named private individuals. "
        "One line each, max 20 words, plain English, no numbering fluff, no links."
    )
    text = ""
    try:
        fn = getattr(client, "generate_grounded_text", None)
        if callable(fn):
            res = fn(prompt, timeout=40)
            text = res[0] if isinstance(res, tuple) else str(res or "")
        else:
            text = _grounded_via_rest(client, prompt)
    except Exception:
        text = ""
    lines: list[str] = []
    for raw in str(text or "").splitlines():
        line = _clean_line(raw)
        if len(line.split()) < 4 or _UNSAFE_RE.search(line):
            continue
        lines.append(line)
        if len(lines) >= limit:
            break
    return lines


# Short, concrete queries work best with DuckDuckGo News (long/niche ones return nothing).
_DDG_QUERIES = (
    "college students India viral",
    "meme trend India",
    "exam season students India",
)
# Creator/profile pages leak private individuals' names and handles into titles; skip them.
_RELEVANT_RE = re.compile(
    r"\b(meme\w*|viral|college|student\w*|exam\w*|hostel|campus|reel\w*|trend\w*|school\w*|teen\w*|youth|gen z|"
    r"cricket|ipl|movie\w*|web series|placement\w*|semester|results?|assignment\w*|attendance|freshers?|upi|"
    r"maggi|canteen|mess|roommate\w*|monsoon|festival\w*|diwali|new year)\b",
    re.IGNORECASE,
)
_SOCIAL_HOSTS = (
    "instagram.com", "facebook.com", "tiktok.com", "x.com", "twitter.com", "youtube.com", "youtu.be",
    "threads.net", "linkedin.com", "snapchat.com", "pinterest.com", "quora.com",
)


def ddg_search_lines(now: dt.datetime, *, limit: int = 8, search_fn: Callable[..., list[dict[str, str]]] | None = None) -> list[str]:
    """DuckDuckGo fallback (keyless, $0): what Indian teens/college students are posting about, past day first.

    One fetch per IST day thanks to the daily cache in `get_daily_context`. Never raises; [] when blocked.
    """
    try:
        if search_fn is None:
            from core.shared.web_search import ddg_multi

            search_fn = ddg_multi
        from core.shared.web_search import is_generic_title, is_unsafe_headline
        rows = search_fn(_DDG_QUERIES, per_query=5, region="in-en", timelimit="d", safesearch="on", kind="news")
    except Exception:
        return []
    lines: list[str] = []
    seen: set[str] = set()
    for r in rows or []:
        href = str(r.get("href") or "").lower()
        if any(h in href for h in _SOCIAL_HOSTS) or is_generic_title(str(r.get("title") or "")):
            continue
        title = re.split(r"\s+[|–—-]\s+", str(r.get("title") or ""))[0]  # drop "| Site Name" suffix
        line = _clean_line(title, 140)
        if len(line.split()) < 4 or _UNSAFE_RE.search(line) or is_unsafe_headline(line) or not _RELEVANT_RE.search(line):
            continue
        key = re.sub(r"[^a-z0-9]+", " ", line.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
        if len(lines) >= limit:
            break
    return lines


def trend_lines(
    now: dt.datetime,
    *,
    limit: int = 8,
    fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> list[dict[str, str]]:
    """Safe, relatable headlines from `core.trends` (Google Trends/News RSS + HN). Empty list on any failure."""
    try:
        if fetcher is None:
            from core.trends import fetch_live_trends

            fetcher = fetch_live_trends
        items = fetcher(geos=("IN", "US"), limit=max(limit, 12))
    except Exception:
        return []
    out: list[dict[str, str]] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        src = str(it.get("source") or "")
        if src.startswith("offline"):
            continue
        title = _clean_line(it.get("title"), 140)
        if not title or _UNSAFE_RE.search(title):
            continue
        out.append({"title": title, "source": src or "trend", "context": _clean_line(it.get("context_headline"), 160)})
        if len(out) >= limit:
            break
    return out


def get_daily_context(
    cfg: Any | None = None,
    *,
    client: Any | None = None,
    now: dt.datetime | None = None,
    allow_network: bool = True,
    use_cache: bool = True,
    ttl_hours: float = CACHE_TTL_HOURS,
    trend_fetcher: Callable[..., list[dict[str, Any]]] | None = None,
    grounded_fn: Callable[[Any, dt.datetime], list[str]] | None = None,
) -> dict[str, Any]:
    """Return `{summary, grounded, trends, season, sources, fetched_at}`; `summary` may be '' (brain-only)."""
    now = now or get_ist_now()
    path = _cache_path(cfg)
    if use_cache:
        cached = _load_cache(path, now, ttl_hours)
        if cached:
            return cached

    season = seasonal_hint(now)
    grounded: list[str] = []
    trends: list[dict[str, str]] = []
    sources: list[str] = ["calendar"]
    if allow_network:
        try:
            grounded = (grounded_fn or grounded_search_lines)(client, now) if (client is not None or grounded_fn) else []
        except Exception:
            grounded = []
        if grounded:
            sources.append("gemini_grounded_search")
        else:
            try:
                grounded = ddg_search_lines(now)  # fallback when Gemini grounding is unavailable/blocked
            except Exception:
                grounded = []
            if grounded:
                sources.append("duckduckgo_search")
        try:
            trends = trend_lines(now, fetcher=trend_fetcher)
        except Exception:
            trends = []
        if trends:
            sources.append("core.trends")

    parts = [f"Today: {season}"]
    if grounded:
        parts.append("Talking about right now (web-grounded):\n" + "\n".join(f"- {g}" for g in grounded))
    if trends:
        parts.append(
            "Trending headlines (use only as a loose relatable hook, never invent facts):\n"
            + "\n".join(f"- {t['title']}" for t in trends[:6])
        )
    summary = "\n".join(parts)[:MAX_SUMMARY_CHARS]
    result = {
        "fetched_at": now.isoformat(timespec="seconds"),
        "summary": summary,
        "season": season,
        "grounded": grounded,
        "trends": trends,
        "sources": sources,
    }
    if use_cache and (grounded or trends):
        try:
            atomic_write_json(path, result)
        except Exception:
            pass
    return result


def context_block(ctx: dict[str, Any] | None, *, topic: str = "") -> str:
    """Prompt-ready DAILY CONTEXT block ('' when nothing useful)."""
    summary = str((ctx or {}).get("summary") or "").strip()
    topic = scrub_text(topic).strip()
    if not summary and not topic:
        return ""
    lines = ["DAILY CONTEXT (optional spice: weave in ONE relatable touch only if it makes the joke funnier; never force it, never state facts you are unsure of):"]
    if topic:
        lines.append(f"- This episode's chosen topical hook: {topic}")
    if summary:
        lines.append(summary)
    return "\n".join(lines) + "\n"


__all__ = [
    "context_block",
    "get_daily_context",
    "grounded_search_lines",
    "seasonal_hint",
    "trend_lines",
]
