"""Keyless, $0 DuckDuckGo web search used as the fallback for daily-context gathering.

Never raises: every failure (missing package, rate limit, network error, parse error) returns ``[]`` so
callers can degrade to trends/brain-only context.

Backends tried in order:
1. ``ddgs`` (maintained package)            -> ``pip install ddgs``
2. ``duckduckgo_search`` (legacy name)
3. plain HTML endpoint via ``requests`` (no extra dependency, best effort)

``timelimit`` follows DuckDuckGo's filter: ``d`` = past day, ``w`` = past week, ``m`` = past month.
"""

from __future__ import annotations

import html
import re
import time
from typing import Any, Iterable
from urllib.parse import parse_qs, unquote, urlparse

_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def _norm(item: dict[str, Any]) -> dict[str, str] | None:
    title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
    body = re.sub(r"\s+", " ", str(item.get("body") or item.get("snippet") or "")).strip()
    href = str(item.get("href") or item.get("url") or "").strip()
    if not title:
        return None
    return {"title": title, "body": body, "href": href}


def _via_library(
    query: str, *, region: str, timelimit: str | None, max_results: int, safesearch: str, kind: str = "text"
) -> list[dict[str, str]]:
    DDGS = None
    try:
        from ddgs import DDGS  # type: ignore[no-redef]
    except Exception:
        try:
            from duckduckgo_search import DDGS  # type: ignore[no-redef]
        except Exception:
            return []
    try:
        with DDGS(timeout=12) as ddgs:  # type: ignore[misc]
            fn = ddgs.news if kind == "news" and hasattr(ddgs, "news") else ddgs.text
            raw = fn(query, region=region, safesearch=safesearch, timelimit=timelimit, max_results=max_results)
            rows = list(raw or [])
    except Exception:
        return []
    out = [n for n in (_norm(r) for r in rows if isinstance(r, dict)) if n]
    return out[:max_results]


_RESULT_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>',
    re.S,
)


def _via_html(query: str, *, region: str, timelimit: str | None, max_results: int, safesearch: str) -> list[dict[str, str]]:
    try:
        import requests

        params = {"q": query, "kl": region}
        if timelimit in {"d", "w", "m", "y"}:
            params["df"] = timelimit
        params["kp"] = "1" if safesearch == "on" else "-1"
        resp = requests.post("https://html.duckduckgo.com/html/", data=params, headers={"User-Agent": _UA}, timeout=12)
        if not resp.ok:
            return []
        out: list[dict[str, str]] = []
        matches = list(_RESULT_RE.finditer(resp.text))
        for i, m in enumerate(matches):
            href = html.unescape(m.group("href"))
            if "uddg=" in href:
                href = unquote((parse_qs(urlparse(href).query).get("uddg") or [href])[0])
            strip = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()  # noqa: E731
            # Bound the snippet by its own result. An optional group following
            # a lazy wildcard otherwise succeeds immediately with no body.
            end = matches[i+1].start() if i+1 < len(matches) else len(resp.text)
            snippet = re.search(r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>', resp.text[m.end():end], re.S)
            n = _norm({"title": strip(m.group("title")), "body": strip(snippet[1] if snippet else ""), "href": href})
            if n:
                out.append(n)
            if len(out) >= max_results:
                break
        return out
    except Exception:
        return []


def ddg_text(
    query: str,
    *,
    max_results: int = 6,
    region: str = "in-en",
    timelimit: str | None = "d",
    safesearch: str = "on",
    kind: str = "text",
) -> list[dict[str, str]]:
    """Return up to ``max_results`` ``{title, body, href}`` dicts for ``query``. Never raises.

    ``kind="news"`` uses DuckDuckGo News (real dated articles, far better for "what is happening today")
    and falls back to plain text search when news is empty/unavailable.
    """
    q = str(query or "").strip()
    if not q:
        return []
    if kind == "news":
        rows = _via_library(q, region=region, timelimit=timelimit, max_results=max_results, safesearch=safesearch, kind="news")
        if rows:
            return rows
    for backend in (_via_library, _via_html):
        rows = backend(q, region=region, timelimit=timelimit, max_results=max_results, safesearch=safesearch)
        if rows:
            return rows
    return []


def ddg_multi(
    queries: Iterable[str],
    *,
    per_query: int = 5,
    region: str = "in-en",
    timelimit: str | None = "d",
    safesearch: str = "on",
    widen_if_empty: bool = True,
    pause: float = 0.8,
    kind: str = "text",
) -> list[dict[str, str]]:
    """Run several queries (one-day window first, widening to a week only if a query is empty).

    De-duplicates by normalised title. Never raises. Roughly ``len(queries)`` network calls in total.
    """
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for i, q in enumerate(queries):
        if i:
            time.sleep(pause)  # be polite; DuckDuckGo rate-limits bursts
        rows = ddg_text(q, max_results=per_query, region=region, timelimit=timelimit, safesearch=safesearch, kind=kind)
        if not rows and widen_if_empty and timelimit == "d":
            rows = ddg_text(q, max_results=per_query, region=region, timelimit="w", safesearch=safesearch, kind=kind)
        for r in rows:
            key = re.sub(r"[^a-z0-9]+", " ", r["title"].lower()).strip()
            if key and key not in seen:
                seen.add(key)
                out.append(r)
    return out


_GENERIC_RE = re.compile(
    r"(latest .{0,30}news|news and updates|trending (videos|stories|on youtube)|top videos|search to get|"
    r"good news this week|breaking news|live updates|headlines|^news\b|home page|sign in|login|"
    r"trending news today|trends in \w+ today|trending now|stock exchange|^education news$|^science.tech$|"
    r"horoscope|astrology|government jobs|admit card|sarkari|lottery|jackpot|stock market|share price)",
    re.IGNORECASE,
)


def is_generic_title(title: str) -> bool:
    """True for site-section/landing-page titles that carry no topical signal."""
    t = str(title or "")
    return bool(_GENERIC_RE.search(t)) or t.count(",") >= 2


_UNSAFE_HEADLINE_RE = re.compile(
    r"\b(assault\w*|ragging|rag(ged)?|harass\w*|molest\w*|abus\w+|rape\w*|murder\w*|kill\w*|dead|death|dies|died|"
    r"injur\w*|stab\w*|shot|shoot\w*|crash\w*|accident|blast|bomb\w*|terror\w*|war|attack\w*|riot\w*|protest\w*|"
    r"arrest\w*|held|police|jail|bail|court|crime\w*|scam|fraud|suicide|drug\w*|alcohol|liquor|sex\w*|nude|porn\w*|"
    r"election\w*|politic\w*|minister|congress|bjp|religion|communal|caste|controvers\w*|backlash|slam(s|med)?|"
    r"row|trolled|accused|allegation\w*|boycott\w*|anti-\w+|breaks silence|lawsuit|sued|flood\w*|disaster|fire)\b",
    re.IGNORECASE,
)


def is_unsafe_headline(text: str) -> bool:
    """Conservative blocklist for news headlines used as optional creative spice (kids/teen-safe channels)."""
    return bool(_UNSAFE_HEADLINE_RE.search(str(text or "")))


_EDUCATIONAL_SAFE_PHRASES = (
    (re.compile(r"\b(?:kurukshetra|mahabharata)\s+war\b", re.IGNORECASE), "epic conflict"),
    (re.compile(r"\bhas\s+held\b", re.IGNORECASE), "has kept"),
    (re.compile(r"\bheld\s+religious\b", re.IGNORECASE), "kept spiritual"),
    (re.compile(r"\breligious\s+significance\b", re.IGNORECASE), "spiritual significance"),
    (re.compile(r"\bworld\s+religions?\b", re.IGNORECASE), "world traditions"),
    (re.compile(r"\bcycle\s+of\s+birth\s+and\s+death\b", re.IGNORECASE), "cycle of rebirth"),
    (re.compile(r"\b(?:sacred|yajna|altar)\s+fire\b", re.IGNORECASE), "ceremonial flame"),
)
_DEVOTIONAL_RELIGION_BLOCK_RE = re.compile(
    r"\b(?:communal|riot\w*|protest\w*|clash\w*|row|politic\w*|terror\w*|attack\w*|kill\w*|murder\w*|violence)\b",
    re.IGNORECASE,
)


def is_unsafe_educational_text(text: str, *, devotional: bool = False) -> bool:
    """Check encyclopedic/educational copy without rejecting benign devotional phrases."""
    normalized = str(text or "")
    for pattern, replacement in _EDUCATIONAL_SAFE_PHRASES:
        normalized = pattern.sub(replacement, normalized)
    if devotional and not _DEVOTIONAL_RELIGION_BLOCK_RE.search(normalized):
        normalized = re.sub(r"\breligion\b", "tradition", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"\breligious\b", "spiritual", normalized, flags=re.IGNORECASE)
    return is_unsafe_headline(normalized)


def is_unsafe_visual_prompt(text: str) -> bool:
    """Check scene descriptions without treating camera directions as news incidents."""
    normalized = re.sub(
        r"\b(?:wide|medium|close[ -]?up|long|establishing|tracking|overhead|portrait|"
        r"low[ -]angle|high[ -]angle|over[ -]the[ -]shoulder|camera|aerial|reaction|"
        r"full[ -]body|two|macro|cinematic|angle|detail|pov)[ -]shot\b",
        "camera view", str(text or ""), flags=re.I,
    )
    normalized = re.sub(r"\brow of (desks|chairs|students|books|seats)\b", r"line of \1", normalized, flags=re.I)
    normalized = re.sub(r"\bheld (in|by)\b", r"carried \1", normalized, flags=re.I)
    # Resolve photographic and classroom vocabulary without masking an incident.
    normalized = re.sub(r"\b(?:insert|opening|final|reverse|profile|group|hero|master|interior|exterior|panoramic|macro|medium close|medium wide|mid|long distance|top down|bird.s eye|dutch angle|point of view|waist up|eye level|overhead|full|tight|cutaway|tracking|split screen)[ -]shot\b", "camera view", normalized, flags=re.I)
    normalized = re.sub(r"\b(?:front|back|second|first|last) row\b", "seating area", normalized, flags=re.I)
    normalized = re.sub(r"\b(?:royal|palace|basketball|tennis) court\b", "courtyard", normalized, flags=re.I)
    return is_unsafe_headline(normalized) or bool(re.search(
        r"\b(guns?|firearms?|weapons?|bullets?|gunshots?|hostages?|violence|gore)\b", normalized, re.I))


__all__ = [
    "is_unsafe_visual_prompt",
    "is_unsafe_educational_text",
    "ddg_text",
    "ddg_multi",
    "is_generic_title",
    "is_unsafe_headline",
]
