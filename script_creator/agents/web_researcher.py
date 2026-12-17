import datetime as dt
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urlsplit
import requests

from core.trends import _fetch_google_news_rss, _fetch_google_trends_rss
from core.shared.web_search import ddg_text, is_unsafe_headline
from script_creator.config import TINY


def recent(value, now):
    try:
        try:
            stamp = dt.datetime.fromisoformat(value)
        except ValueError:
            stamp = parsedate_to_datetime(value)
        return bool(
            stamp.tzinfo
            and stamp <= now
            and (now.date() - stamp.astimezone(now.tzinfo).date()).days in (0, 1)
        )
    except (ValueError, TypeError, OverflowError):
        return False


def safe(text):
    from tinygenius.visual_fetcher import _is_kid_safe_media_text

    return bool(
        text.strip() and not is_unsafe_headline(text) and _is_kid_safe_media_text(text)
    )


def research(channel, now):
    queries = (
        [
            "India science inventions animals math",
            "ISRO NASA space discoveries",
            "Telugu festivals temples Indian history",
        ]
        if channel == TINY
        else [
            "India school college exams hostel",
            "Indian student memes friends family",
            "India technology everyday relatable comedy",
        ]
    )
    with requests.Session() as session:
        rows = []
        for q in queries:
            rows.extend(
                _fetch_google_news_rss(
                    session,
                    "https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q="
                    + quote_plus(q + " when:2d"),
                    source_tag="google_news",
                    geo="IN",
                    max_items=7,
                )
            )
        rows.extend(_fetch_google_trends_rss(session, "IN"))
    # Keep DDG publication timestamps. The general web helper discards dates.
    try:
        from ddgs import DDGS

        for q in queries:
            for row in DDGS(timeout=8).news(
                q, region="in-en", safesearch="on", timelimit="w", max_results=4
            ):
                rows.append(
                    dict(
                        title=row["title"],
                        url=row["url"],
                        published_at=row.get("date"),
                        source=row.get("source", "ddg"),
                        context_headline=row.get("body", ""),
                    )
                )
    except Exception:
        pass
    out, seen = [], set()
    for row in sorted(rows, key=lambda r: str(r.get("published_at")), reverse=True):
        title, url = row["title"][:155], row["url"]
        excerpt = (row.get("context_headline") or "")[:260]
        if (
            recent(row.get("published_at"), now)
            and title.casefold() not in seen
            and url.startswith("https://")
            and safe(title + " " + excerpt)
        ):
            seen.add(title.casefold())
            out.append(
                dict(
                    title=title,
                    url=url,
                    publisher=row["source"],
                    date=row["published_at"],
                    excerpt=excerpt,
                )
            )
    return out[:30]


def sources(topic):
    q = topic["query"][:120]
    if not safe(q):
        return []
    rows = ddg_text(q, max_results=7, safesearch="on", timelimit=None)
    if topic["category"] == "space":
        rows += ddg_text(
            q + " (site:nasa.gov OR site:isro.gov.in)",
            max_results=4,
            safesearch="on",
            timelimit=None,
        )
    out = []
    for row in rows:
        url = row["href"]
        body = row["body"][:480]
        host = (urlsplit(url).hostname or "").removeprefix("www.")
        if (
            url.startswith("https://")
            and host
            and len(body) > 30
            and safe(row["title"] + " " + body)
        ):
            out.append(dict(url=url, host=host, excerpt=body))
    return sorted(
        out,
        key=lambda r: (
            not r["host"].endswith((".gov", ".gov.in", ".edu", ".ac.in", ".nic.in"))
        ),
    )[:8]
