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
import threading
import time
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, unquote, urlparse

_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

SEARCH_STATUSES: frozenset[str] = frozenset({
    "ok_rows",
    "ok_empty",
    "http_challenge",
    "http_error",
    "timeout",
    "exception",
})
SEARCH_STATUS_PRIORITY: dict[str, int] = {
    "http_challenge": 5,
    "timeout": 4,
    "http_error": 3,
    "exception": 2,
    "ok_rows": 1,
    "ok_empty": 0,
    "unknown": -1,
}
_CHALLENGE_HTML_RE = re.compile(r"anomaly-modal|challenge-form|cc-captcha|verify you are human", re.IGNORECASE)
_CHALLENGE_EXC_RE = re.compile(r"\b202\b|ratelimit|rate[\s_-]?limit|challenge|captcha|anomaly", re.IGNORECASE)
_META_LOCAL = threading.local()


def _make_search_meta(backend: str, status: str, raw: int, elapsed_ms: int) -> dict[str, Any]:
    safe_backend = backend if backend in {"library", "library_news", "html", "none"} else "none"
    safe_status = status if status in SEARCH_STATUSES else "exception"
    return {
        "backend": safe_backend,
        "status": safe_status,
        "raw": max(0, int(raw)),
        "elapsed_ms": max(0, int(elapsed_ms)),
    }


def _set_last_search_meta(meta: dict[str, Any] | None) -> None:
    _META_LOCAL.last = dict(meta) if isinstance(meta, dict) else None


def get_last_search_meta() -> dict[str, Any] | None:
    """Return a copy of the latest sanitized search metadata on this thread, or None."""
    meta = getattr(_META_LOCAL, "last", None)
    return dict(meta) if isinstance(meta, dict) else None


def reset_last_search_meta() -> None:
    """Clear thread-local search metadata before a call (useful with mocked callers)."""
    _META_LOCAL.last = None


def _is_timeout_exc(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return True
    try:
        import requests

        if isinstance(exc, requests.Timeout):
            return True
    except Exception:
        pass
    return "timed out" in str(exc).lower()


def _classify_search_exc(exc: BaseException) -> str:
    if _is_timeout_exc(exc):
        return "timeout"
    if _CHALLENGE_EXC_RE.search(f"{type(exc).__name__} {exc}"):
        return "http_challenge"
    return "exception"


def _safe_accept(accept_fn: Callable[[dict[str, str]], bool] | None, row: dict[str, str]) -> bool:
    if accept_fn is None:
        return True
    try:
        return bool(accept_fn(row))
    except Exception:
        return False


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
    backend = "library_news" if kind == "news" else "library"
    started = time.monotonic()
    DDGS = None
    try:
        from ddgs import DDGS  # type: ignore[no-redef]
    except Exception:
        try:
            from duckduckgo_search import DDGS  # type: ignore[no-redef]
        except Exception:
            elapsed = int((time.monotonic() - started) * 1000)
            _set_last_search_meta(_make_search_meta(backend, "exception", 0, elapsed))
            return []
    try:
        with DDGS(timeout=12) as ddgs:  # type: ignore[misc]
            fn = ddgs.news if kind == "news" and hasattr(ddgs, "news") else ddgs.text
            raw = fn(query, region=region, safesearch=safesearch, timelimit=timelimit, max_results=max_results)
            rows = list(raw or [])
    except Exception as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        status = _classify_search_exc(exc)
        _set_last_search_meta(_make_search_meta(backend, status, 0, elapsed))
        return []
    out = [n for n in (_norm(r) for r in rows if isinstance(r, dict)) if n]
    elapsed = int((time.monotonic() - started) * 1000)
    status = "ok_rows" if out else "ok_empty"
    _set_last_search_meta(_make_search_meta(backend, status, len(rows), elapsed))
    return out[:max_results]


_RESULT_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>',
    re.S,
)


def _via_html(query: str, *, region: str, timelimit: str | None, max_results: int, safesearch: str) -> list[dict[str, str]]:
    started = time.monotonic()
    try:
        import requests

        params = {"q": query, "kl": region}
        if timelimit in {"d", "w", "m", "y"}:
            params["df"] = timelimit
        params["kp"] = "1" if safesearch == "on" else "-1"
        resp = requests.post("https://html.duckduckgo.com/html/", data=params, headers={"User-Agent": _UA}, timeout=12)
        status_code = getattr(resp, "status_code", None)
        if status_code == 202:
            elapsed = int((time.monotonic() - started) * 1000)
            _set_last_search_meta(_make_search_meta("html", "http_challenge", 0, elapsed))
            return []
        if not resp.ok:
            elapsed = int((time.monotonic() - started) * 1000)
            _set_last_search_meta(_make_search_meta("html", "http_error", 0, elapsed))
            return []
        body_text = resp.text or ""
        out: list[dict[str, str]] = []
        matches = list(_RESULT_RE.finditer(body_text))
        for i, m in enumerate(matches):
            href = html.unescape(m.group("href"))
            if "uddg=" in href:
                href = unquote((parse_qs(urlparse(href).query).get("uddg") or [href])[0])
            strip = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()  # noqa: E731
            # Bound the snippet by its own result. An optional group following
            # a lazy wildcard otherwise succeeds immediately with no body.
            end = matches[i+1].start() if i+1 < len(matches) else len(body_text)
            snippet = re.search(r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>', body_text[m.end():end], re.S)
            n = _norm({"title": strip(m.group("title")), "body": strip(snippet[1] if snippet else ""), "href": href})
            if n:
                out.append(n)
            if len(out) >= max_results:
                break
        elapsed = int((time.monotonic() - started) * 1000)
        if out:
            status = "ok_rows"
        elif _CHALLENGE_HTML_RE.search(body_text):
            status = "http_challenge"
        else:
            status = "ok_empty"
        _set_last_search_meta(_make_search_meta("html", status, len(matches), elapsed))
        return out
    except Exception as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        status = "timeout" if _is_timeout_exc(exc) else "exception"
        _set_last_search_meta(_make_search_meta("html", status, 0, elapsed))
        return []


def _pick_meta(prev: dict[str, Any] | None, current: dict[str, Any]) -> dict[str, Any]:
    if prev is None:
        return current
    prev_p = SEARCH_STATUS_PRIORITY.get(str(prev.get("status") or ""), -1)
    curr_p = SEARCH_STATUS_PRIORITY.get(str(current.get("status") or ""), -1)
    if prev_p > curr_p:
        return prev
    return current


def ddg_text_with_meta(
    query: str,
    *,
    max_results: int = 6,
    region: str = "in-en",
    timelimit: str | None = "d",
    safesearch: str = "on",
    kind: str = "text",
    accept_fn: Callable[[dict[str, str]], bool] | None = None,
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Return ``(rows, meta)`` with sanitized ``{backend, status, raw, elapsed_ms}``. Never raises.

    When provided, ``accept_fn`` MUST be pure (no side effects or counters) because backends
    may fall through and invoke it across multiple attempts. ``ok_rows`` is preserved over
    ``ok_empty`` when a backend returned raw rows that were all rejected by ``accept_fn``.
    """
    q = str(query or "").strip()
    if not q:
        meta = _make_search_meta("none", "ok_empty", 0, 0)
        _set_last_search_meta(meta)
        return [], meta

    last_meta: dict[str, Any] | None = None

    def _run(backend_name: str, fn: Callable[..., list[dict[str, str]]], **kwargs: Any) -> list[dict[str, str]]:
        nonlocal last_meta
        _set_last_search_meta(None)
        started = time.monotonic()
        try:
            rows = list(fn(q, **kwargs) or [])
        except Exception as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            st = "timeout" if _is_timeout_exc(exc) else "exception"
            meta = _make_search_meta(backend_name, st, 0, elapsed)
            last_meta = _pick_meta(last_meta, meta)
            _set_last_search_meta(last_meta)
            return []
        elapsed = int((time.monotonic() - started) * 1000)
        meta = get_last_search_meta()
        if meta is None:
            meta = _make_search_meta(backend_name, "ok_rows" if rows else "ok_empty", len(rows), elapsed)
        last_meta = _pick_meta(last_meta, meta)
        _set_last_search_meta(last_meta)
        return rows

    if kind == "news":
        rows = _run(
            "library_news",
            _via_library,
            region=region,
            timelimit=timelimit,
            max_results=max_results,
            safesearch=safesearch,
            kind="news",
        )
        usable = [r for r in rows if _safe_accept(accept_fn, r)]
        if usable:
            return usable, dict(last_meta or _make_search_meta("library_news", "ok_rows", len(rows), 0))

    for backend_name, backend in (("library", _via_library), ("html", _via_html)):
        rows = _run(
            backend_name,
            backend,
            region=region,
            timelimit=timelimit,
            max_results=max_results,
            safesearch=safesearch,
        )
        usable = [r for r in rows if _safe_accept(accept_fn, r)]
        if usable:
            return usable, dict(last_meta or _make_search_meta(backend_name, "ok_rows", len(rows), 0))

    final_meta = dict(last_meta or _make_search_meta("none", "ok_empty", 0, 0))
    _set_last_search_meta(final_meta)
    return [], final_meta


def ddg_text(
    query: str,
    *,
    max_results: int = 6,
    region: str = "in-en",
    timelimit: str | None = "d",
    safesearch: str = "on",
    kind: str = "text",
    accept_fn: Callable[[dict[str, str]], bool] | None = None,
) -> list[dict[str, str]]:
    """Return up to ``max_results`` ``{title, body, href}`` dicts for ``query``. Never raises.

    ``kind="news"`` uses DuckDuckGo News (real dated articles, far better for "what is happening today")
    and falls back to plain text search when news is empty/unavailable.
    ``accept_fn``, when provided, MUST be pure (no side effects or counters) and ensures a
    backend with 0 usable rows falls through to HTML.
    """
    rows, _ = ddg_text_with_meta(
        query,
        max_results=max_results,
        region=region,
        timelimit=timelimit,
        safesearch=safesearch,
        kind=kind,
        accept_fn=accept_fn,
    )
    return rows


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
    (re.compile(r"\b(?:ramayana|kurukshetra|mahabharata)\s+war\b", re.IGNORECASE), "epic conflict"),
    (re.compile(r"\bhas\s+held\b", re.IGNORECASE), "has kept"),
    (re.compile(r"\bheld\s+religious\b", re.IGNORECASE), "kept spiritual"),
    (re.compile(r"\bheld\s+(?:sacred|revered|to\s+be\s+sacred)\b", re.IGNORECASE), "considered sacred"),
    (re.compile(r"\b(?:festival|ceremony|fair|mela|utsav|ritual|yajna|procession|celebration)\s+(?:is|are|was|were)\s+held\b", re.IGNORECASE), "ceremony is observed"),
    (re.compile(r"\b(?:royal|palace|celestial|imperial|king['\u2019]s|ruler['\u2019]s)\s+court\b", re.IGNORECASE), "royal hall"),
    (re.compile(r"\brow\s+of\s+(?:lamps|pillars|columns|trees|arches|bells|beads|stones|stars|numbers|seats|desks|chairs)\b", re.IGNORECASE), "line of items"),
    (re.compile(r"\b(?:god|goddess|lord|deity)\s+of\s+(?:fire|death)\b", re.IGNORECASE), "deity of nature"),
    (re.compile(r"\breligious\s+significance\b", re.IGNORECASE), "spiritual significance"),
    (re.compile(r"\bworld\s+religions?\b", re.IGNORECASE), "world traditions"),
    (re.compile(r"\bcycle\s+of\s+birth\s+and\s+death\b", re.IGNORECASE), "cycle of rebirth"),
    (re.compile(r"\b(?:sacred|holy|eternal|ceremonial|yajna|altar|homa)\s+fire\b", re.IGNORECASE), "ceremonial flame"),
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
    "SEARCH_STATUSES",
    "SEARCH_STATUS_PRIORITY",
    "is_unsafe_visual_prompt",
    "is_unsafe_educational_text",
    "ddg_text",
    "ddg_text_with_meta",
    "ddg_multi",
    "get_last_search_meta",
    "reset_last_search_meta",
    "is_generic_title",
    "is_unsafe_headline",
]
