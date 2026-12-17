import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urlsplit
import requests

from core.trends import _fetch_google_news_rss, _fetch_google_trends_rss
from core.shared.web_search import ddg_text, is_unsafe_headline
from script_creator.config import TINY, knowledge


def publication_time(value, now):
    try:
        try:
            stamp = dt.datetime.fromisoformat(value)
        except ValueError:
            stamp = parsedate_to_datetime(value)
        if (
            stamp.tzinfo
            and stamp <= now
            and (now.date() - stamp.astimezone(now.tzinfo).date()).days in (0, 1)
        ):
            return stamp.timestamp()
    except (ValueError, TypeError, OverflowError):
        pass
    return 0


def recent(value, now):
    return bool(publication_time(value, now))


def safe(text):
    from tinygenius.visual_fetcher import _is_kid_safe_media_text

    return bool(
        text.strip() and not is_unsafe_headline(text) and _is_kid_safe_media_text(text)
    )


def extra_feed(query):
    """Independent public search endpoints. A failed feed cannot block the others."""
    rows = []
    with requests.Session() as session:
        rows.extend(
            _fetch_google_news_rss(
                session,
                "https://www.bing.com/news/search?format=rss&setlang=en-IN&q="
                + quote_plus(query),
                source_tag="bing_news",
                geo="IN",
                max_items=5,
            )
        )
        try:
            response = session.get(
                "https://hn.algolia.com/api/v1/search_by_date",
                params=dict(query=query, tags="story", hitsPerPage=5),
                timeout=6,
            )
            response.raise_for_status()
            for hit in response.json()["hits"]:
                if (
                    isinstance(hit, dict)
                    and isinstance(hit.get("title"), str)
                    and isinstance(hit.get("url"), str)
                ):
                    rows.append(
                        dict(
                            title=hit["title"],
                            url=hit["url"],
                            published_at=hit.get("created_at"),
                            source="hn_algolia",
                        )
                    )
        except (requests.RequestException, ValueError, TypeError, KeyError):
            pass
    return rows


def research(channel, now):
    queries = (
        [
            "India (science OR inventions OR wildlife OR mathematics)",
            "(ISRO OR NASA) space",
            "India (Telugu festival OR temple OR archaeology)",
        ]
        if channel == TINY
        else [
            "India (school OR college OR exams OR hostel)",
            "Indian students (campus OR friends OR family)",
            "India (student technology OR college comedy)",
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
        if channel == TINY:
            rows.extend(
                _fetch_google_news_rss(
                    session,
                    "https://www.nasa.gov/feed/",
                    source_tag="nasa",
                    geo="GLOBAL",
                    max_items=6,
                )
            )
    terms = (
        ["space", "India science", "inventions"]
        if channel == TINY
        else ["college", "student", "India education"]
    )
    with ThreadPoolExecutor(max_workers=3) as workers:
        for batch in workers.map(extra_feed, terms):
            rows.extend(batch)
    # Keep DDG publication timestamps. The general web helper discards dates.
    for q in queries:
        try:
            from ddgs import DDGS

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
            continue
    out, seen, urls = [], set(), set()
    for row in sorted(
        rows, key=lambda r: publication_time(r.get("published_at"), now), reverse=True
    ):
        if not isinstance(row.get("title"), str) or not isinstance(row.get("url"), str):
            continue
        title, url = row["title"][:155], row["url"]
        excerpt = str(row.get("context_headline") or "")[:260]
        if (
            recent(row.get("published_at"), now)
            and title.casefold() not in seen
            and url not in urls
            and url.startswith("https://")
            and safe(title + " " + excerpt)
        ):
            seen.add(title.casefold())
            urls.add(url)
            out.append(
                dict(
                    title=title,
                    url=url,
                    publisher=row.get("source") or "unknown",
                    date=row["published_at"],
                    excerpt=excerpt,
                )
            )
    return out[:30]


def encyclopedia(query):
    """Independent fallback for evergreen background, never proof of a current event."""
    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params=dict(
                action="query",
                format="json",
                formatversion=2,
                generator="search",
                gsrsearch=query,
                gsrnamespace=0,
                gsrlimit=3,
                prop="extracts|info",
                exintro=1,
                explaintext=1,
                exchars=480,
                exlimit=3,
            ),
            headers={
                "User-Agent": "ShortsResearch/1.0 (https://github.com/manitejagaddam/tiny-genius-shorts)"
            },
            timeout=8,
        )
        response.raise_for_status()
        out = []
        for page in response.json().get("query", {}).get("pages", []):
            excerpt = (page.get("extract") or "").strip()[:480]
            revision = page.get("lastrevid")
            if (
                type(revision) is int
                and len(excerpt) > 40
                and safe(page["title"] + " " + excerpt)
            ):
                out.append(
                    dict(
                        host="en.wikipedia.org",
                        url=f"https://en.wikipedia.org/w/index.php?oldid={revision}",
                        excerpt=excerpt,
                    )
                )
        return out
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        return []


def sources(topic):
    if topic.get("card"):
        card = knowledge("evergreen").get(topic["card"])
        if not card or topic.get("news") or topic["category"] not in card["categories"]:
            return []
        return [
            dict(
                url=card["url"],
                host=urlsplit(card["url"]).hostname,
                subject=card.get("subject", topic["card"]),
                excerpt=card[k],
            )
            for k in ("excerpt", "additional_excerpt")
            if k in card
        ]
    q = topic["query"][:120]
    if not safe(q):
        return []
    rows = ddg_text(q, max_results=7, safesearch="on", timelimit=None)
    # Preserve the original publisher's extract even if the second search is empty.
    news = topic.get("news")
    if (
        news
        and news.get("publisher")
        not in ("google_news", "google_trends_IN", "bing_news", "hn_algolia", "nasa")
        and news["excerpt"] != news["title"]
    ):
        rows.insert(
            0, dict(href=news["url"], title=news["title"], body=news["excerpt"])
        )
    if topic["category"] == "space":
        rows += ddg_text(
            q + " (site:nasa.gov OR site:isro.gov.in)",
            max_results=4,
            safesearch="on",
            timelimit=None,
        )
    out = []
    seen = set()
    for row in rows:
        url = row["href"]
        body = row["body"][:480]
        host = (urlsplit(url).hostname or "").removeprefix("www.")
        if (
            url.startswith("https://")
            and host
            and url not in seen
            and len(body) > 30
            and safe(row["title"] + " " + body)
        ):
            seen.add(url)
            out.append(dict(url=url, host=host, excerpt=body))
    if not out and not news:
        return encyclopedia(q)
    return sorted(
        out,
        key=lambda r: (
            not r["host"].endswith((".gov", ".gov.in", ".edu", ".ac.in", ".nic.in"))
        ),
    )[:8]
