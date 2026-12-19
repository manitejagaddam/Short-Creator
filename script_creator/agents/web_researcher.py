import datetime as dt
import logging
import re

from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)

from email.utils import parsedate_to_datetime

from urllib.parse import (
    parse_qsl,
    quote_plus,
    urlencode,
    urlsplit,
    urlunsplit,
)

import requests

from core.trends import (
    _fetch_google_news_rss,
    _fetch_google_trends_rss,
)

from core.shared.web_search import (
    ddg_text,
    is_unsafe_headline,
)

from script_creator.config import TINY, knowledge


logger = logging.getLogger(__name__)


# ============================================================
# CONFIGURATION
# ============================================================

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

REQUEST_TIMEOUT = 8
MAX_RESEARCH_WORKERS = 6

MAX_TREND_RESULTS = 30
MAX_FACT_SOURCES = 8

MAX_HEADLINE_LENGTH = 155
MAX_NEWS_EXCERPT_LENGTH = 260
MAX_FACT_EXCERPT_LENGTH = 480

MIN_FACT_EXCERPT_LENGTH = 30

USER_AGENT = (
    "ShortsResearch/2.0 "
    "(https://github.com/manitejagaddam/tiny-genius-shorts)"
)

TRACKING_PARAMETERS = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
}

AGGREGATOR_PUBLISHERS = {
    "google_news",
    "google_trends_in",
    "bing_news",
    "hn_algolia",
}

AGGREGATOR_HOSTS = {
    "news.google.com",
    "trends.google.com",
    "news.ycombinator.com",
    "hn.algolia.com",
    "bing.com",
    "www.bing.com",
}

TRUSTED_DOMAIN_ROOTS = {
    "nasa.gov",
    "isro.gov.in",
    "esa.int",
    "noaa.gov",
    "weather.gov",
    "usgs.gov",
    "si.edu",
    "unesco.org",
    "britannica.com",
    "mathworld.wolfram.com",
    "metmuseum.org",
    "invent.org",
    "nature.com",
    "science.org",
}


# ============================================================
# CHANNEL RESEARCH CONFIGURATION
# ============================================================

TINY_NEWS_QUERIES = [
    "India science discovery research",
    "India inventions engineering innovation",
    "India wildlife animal behavior",
    "ISRO NASA astronomy space discovery",
    "India archaeology historical discovery",
    "Telugu cultural traditions Indian festivals",
]

ZINKER_NEWS_QUERIES = [
    "India college students campus life",
    "Indian students exams education",
    "India hostel student life",
    "Indian college technology students",
    "Indian students social media trends",
    "India student friendships college experiences",
]

TINY_EXTRA_TERMS = [
    "space science",
    "India science",
    "inventions",
]

ZINKER_EXTRA_TERMS = [
    "college students",
    "student life",
    "India education",
]


CATEGORY_SOURCE_FILTERS = {
    "science": (
        "site:edu OR site:gov OR site:ac.in "
        "OR site:science.org OR site:nature.com"
    ),

    "math": (
        "site:edu OR site:mathworld.wolfram.com "
        "OR site:ac.in"
    ),

    "space": (
        "site:nasa.gov OR site:isro.gov.in "
        "OR site:esa.int"
    ),

    "animals": (
        "site:edu OR site:si.edu "
        "OR site:gov OR site:ac.in"
    ),

    "history": (
        "site:unesco.org OR site:asi.nic.in "
        "OR site:britishmuseum.org OR site:metmuseum.org"
    ),

    "devotional": (
        "site:metmuseum.org OR site:britannica.com "
        "OR site:edu OR site:ac.in"
    ),

    "inventions": (
        "site:invent.org OR site:si.edu "
        "OR site:edu OR site:gov"
    ),

    "exams": (
        "site:edu OR site:ac.in"
    ),

    "social": (
        "site:edu OR site:ac.in"
    ),

    "family": (
        "site:edu OR site:gov"
    ),

    "everyday": (
        "site:edu OR site:gov OR site:ac.in"
    ),
}


# ============================================================
# TEXT NORMALIZATION
# ============================================================

def clean_text(value, limit=None):
    """
    Normalize whitespace without changing the factual
    meaning of the supplied text.
    """

    if not isinstance(value, str):
        return ""

    value = re.sub(r"\s+", " ", value).strip()

    if limit is not None:
        value = value[:limit].strip()

    return value


def normalize_title(title):
    """
    Produce a comparison key for headline deduplication.
    """

    title = clean_text(title).casefold()

    title = re.sub(r"[^\w\s]", " ", title)

    return re.sub(r"\s+", " ", title).strip()


# ============================================================
# PUBLICATION TIME VALIDATION
# ============================================================

def normalize_now(now):
    """
    Require a usable current datetime.

    Naive datetimes are interpreted as Indian Standard Time.
    Timezone-aware values retain their original timezone.
    """

    if not isinstance(now, dt.datetime):
        raise TypeError("now must be a datetime object.")

    if now.tzinfo is None or now.utcoffset() is None:
        return now.replace(tzinfo=IST)

    return now


def parse_publication_date(value):
    """
    Parse ISO 8601 and standard RSS publication timestamps.

    Reject timestamps without timezone information because
    their actual publication time cannot be established.
    """

    if isinstance(value, dt.datetime):
        stamp = value

    elif isinstance(value, str):

        value = value.strip()

        if not value:
            return None

        try:
            stamp = dt.datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

        except (ValueError, TypeError):

            try:
                stamp = parsedate_to_datetime(value)

            except (
                ValueError,
                TypeError,
                OverflowError,
                IndexError,
            ):
                return None

    else:
        return None

    if stamp is None:
        return None

    if stamp.tzinfo is None or stamp.utcoffset() is None:
        return None

    return stamp


def publication_time(value, now):
    """
    Return a sortable Unix timestamp only for publications
    dated today or yesterday in the supplied timezone.

    Future publications and ambiguous timestamps are rejected.
    """

    now = normalize_now(now)

    try:
        stamp = parse_publication_date(value)

        if stamp is None:
            return 0

        local_stamp = stamp.astimezone(now.tzinfo)

        if local_stamp > now:
            return 0

        age_in_calendar_days = (
            now.date() - local_stamp.date()
        ).days

        if age_in_calendar_days not in (0, 1):
            return 0

        return stamp.timestamp()

    except (
        ValueError,
        TypeError,
        OverflowError,
        OSError,
    ):
        return 0


def recent(value, now):
    return bool(publication_time(value, now))


# ============================================================
# CONTENT SAFETY
# ============================================================

def safe(text):
    """
    Require content to pass both general headline safety
    and the TinyGenius child-friendly media filter.

    Fail closed if the safety checker cannot evaluate content.
    """

    text = clean_text(text)

    if not text:
        return False

    try:
        from tinygenius.visual_fetcher import (
            _is_kid_safe_media_text,
        )

        return bool(
            not is_unsafe_headline(text)
            and _is_kid_safe_media_text(text)
        )

    except Exception as exc:

        logger.debug(
            "Content safety evaluation failed: %s",
            type(exc).__name__,
        )

        return False


# ============================================================
# URL VALIDATION AND DEDUPLICATION
# ============================================================

def valid_https_url(url):
    """
    Validate public HTTPS source references.
    """

    if not isinstance(url, str):
        return False

    url = url.strip()

    if not url or any(char.isspace() for char in url):
        return False

    try:
        parts = urlsplit(url)

        return bool(
            parts.scheme == "https"
            and parts.hostname
            and parts.username is None
            and parts.password is None
        )

    except (ValueError, TypeError):
        return False


def get_host(url):
    """
    Return a normalized source hostname.
    """

    if not valid_https_url(url):
        return ""

    try:
        return (
            urlsplit(url).hostname or ""
        ).lower().removeprefix("www.")

    except (ValueError, TypeError):
        return ""


def canonical_url(url):
    """
    Produce a canonical comparison key.

    Original source URLs remain unchanged in returned records.
    Only duplicate detection uses this normalized version.
    """

    if not valid_https_url(url):
        return ""

    try:
        parts = urlsplit(url)

        host = (parts.hostname or "").lower()

        if host.startswith("www."):
            host = host[4:]

        if parts.port and parts.port != 443:
            host = f"{host}:{parts.port}"

        query_pairs = parse_qsl(
            parts.query,
            keep_blank_values=True,
        )

        filtered_query = [
            (key, value)
            for key, value in query_pairs
            if (
                not key.lower().startswith("utm_")
                and key.lower() not in TRACKING_PARAMETERS
            )
        ]

        return urlunsplit(
            (
                "https",
                host,
                parts.path.rstrip("/") or "/",
                urlencode(sorted(filtered_query)),
                "",
            )
        )

    except (ValueError, TypeError):
        return ""


def matches_domain(host, domain):
    """
    Match an exact domain or a genuine subdomain.
    """

    return (
        host == domain
        or host.endswith("." + domain)
    )


# ============================================================
# SOURCE QUALITY
# ============================================================

def source_priority(host):
    """
    Rank source domains by likely institutional relevance.

    This is a heuristic, not a factual credibility guarantee.
    """

    host = clean_text(host).lower()

    if not host:
        return 0

    if any(
        matches_domain(host, domain)
        for domain in TRUSTED_DOMAIN_ROOTS
    ):
        return 5

    if host.endswith(
        (
            ".gov",
            ".gov.in",
            ".nic.in",
        )
    ):
        return 4

    if host.endswith(
        (
            ".edu",
            ".ac.in",
            ".ac.uk",
            ".edu.au",
        )
    ):
        return 4

    if host.endswith(".org"):
        return 2

    if matches_domain(host, "wikipedia.org"):
        return 1

    return 1


def is_aggregator(host):
    """
    Identify trend discovery services that should not
    automatically be treated as original factual sources.
    """

    return any(
        matches_domain(host, domain)
        for domain in AGGREGATOR_HOSTS
    )


# ============================================================
# HTTP SESSION CONFIGURATION
# ============================================================

def create_session():
    """
    Create an independently configured HTTP session.
    """

    session = requests.Session()

    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-IN,en;q=0.9",
        }
    )

    return session


def safe_feed_call(fetcher, *args, **kwargs):
    """
    Isolate failures between independent research providers.
    """

    try:
        result = fetcher(*args, **kwargs)

        if result is None:
            return []

        if isinstance(result, (str, bytes, dict)):
            return []

        return [
            row
            for row in result
            if isinstance(row, dict)
        ]

    except Exception as exc:

        logger.debug(
            "Research provider %s failed: %s",
            getattr(fetcher, "__name__", "unknown"),
            type(exc).__name__,
        )

        return []


# ============================================================
# GOOGLE NEWS
# ============================================================

def google_news(query):
    """
    Discover recent news relevant to the channel.
    """

    with create_session() as session:

        return safe_feed_call(
            _fetch_google_news_rss,
            session,
            (
                "https://news.google.com/rss/search"
                "?hl=en-IN&gl=IN&ceid=IN:en&q="
                + quote_plus(query + " when:2d")
            ),
            source_tag="google_news",
            geo="IN",
            max_items=7,
        )


# ============================================================
# GOOGLE TRENDS
# ============================================================

def google_trends():
    """
    Discover Indian trending topics.
    """

    with create_session() as session:

        return safe_feed_call(
            _fetch_google_trends_rss,
            session,
            "IN",
        )


# ============================================================
# NASA NEWS
# ============================================================

def nasa_news():
    """
    Retrieve space and science discovery headlines.
    """

    with create_session() as session:

        return safe_feed_call(
            _fetch_google_news_rss,
            session,
            "https://www.nasa.gov/feed/",
            source_tag="nasa",
            geo="GLOBAL",
            max_items=6,
        )


# ============================================================
# INDEPENDENT EXTRA FEEDS
# ============================================================

def extra_feed(query):
    """
    Search independent public endpoints.

    A failure in one provider never blocks another provider.
    """

    rows = []

    with create_session() as session:

        # ----------------------------------------------------
        # Bing News
        # ----------------------------------------------------

        rows.extend(
            safe_feed_call(
                _fetch_google_news_rss,
                session,
                (
                    "https://www.bing.com/news/search"
                    "?format=rss&setlang=en-IN&q="
                    + quote_plus(query)
                ),
                source_tag="bing_news",
                geo="IN",
                max_items=5,
            )
        )

        # ----------------------------------------------------
        # Hacker News Algolia
        # ----------------------------------------------------

        try:
            response = session.get(
                "https://hn.algolia.com/api/v1/search_by_date",
                params={
                    "query": query,
                    "tags": "story",
                    "hitsPerPage": 5,
                },
                timeout=6,
            )

            response.raise_for_status()

            payload = response.json()

            if not isinstance(payload, dict):
                return rows

            for hit in payload.get("hits", []):

                if not isinstance(hit, dict):
                    continue

                title = hit.get("title")
                url = hit.get("url")

                if (
                    not isinstance(title, str)
                    or not valid_https_url(url)
                ):
                    continue

                rows.append(
                    {
                        "title": title,
                        "url": url,
                        "published_at": hit.get("created_at"),
                        "source": "hn_algolia",
                        "context_headline": "",
                    }
                )

        except (
            requests.RequestException,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:

            logger.debug(
                "Hacker News research failed: %s",
                type(exc).__name__,
            )

    return rows


# ============================================================
# DUCKDUCKGO NEWS
# ============================================================

def duckduckgo_news(query):
    """
    Discover news while preserving available publication dates.
    """

    rows = []

    try:
        from ddgs import DDGS

        results = DDGS(timeout=8).news(
            query,
            region="in-en",
            safesearch="on",
            timelimit="w",
            max_results=4,
        )

        for row in results or []:

            if not isinstance(row, dict):
                continue

            title = row.get("title")

            url = row.get("url") or row.get("href")

            if (
                not isinstance(title, str)
                or not valid_https_url(url)
            ):
                continue

            rows.append(
                {
                    "title": title,
                    "url": url,
                    "published_at": row.get("date"),
                    "source": row.get("source") or "ddg",
                    "context_headline": row.get("body") or "",
                }
            )

    except Exception as exc:

        logger.debug(
            "DuckDuckGo News research failed: %s",
            type(exc).__name__,
        )

    return rows


# ============================================================
# TREND RESEARCH
# ============================================================

def research(channel, now):
    """
    Discover fresh, safe, channel-relevant topics.

    Returned records are trend candidates, not independently
    verified factual evidence.
    """

    now = normalize_now(now)

    is_tiny = channel == TINY

    queries = (
        TINY_NEWS_QUERIES
        if is_tiny
        else ZINKER_NEWS_QUERIES
    )

    extra_terms = (
        TINY_EXTRA_TERMS
        if is_tiny
        else ZINKER_EXTRA_TERMS
    )

    rows = []

    tasks = []

    with ThreadPoolExecutor(
        max_workers=MAX_RESEARCH_WORKERS
    ) as workers:

        # Google News discovery.
        for query in queries:

            tasks.append(
                workers.submit(
                    google_news,
                    query,
                )
            )

        # Indian trend discovery.
        tasks.append(
            workers.submit(google_trends)
        )

        # Official NASA headlines for TinyGenius.
        if is_tiny:

            tasks.append(
                workers.submit(nasa_news)
            )

        # Independent Bing and Hacker News endpoints.
        for query in extra_terms:

            tasks.append(
                workers.submit(
                    extra_feed,
                    query,
                )
            )

        # Independent date-preserving DDG news results (keep low concurrency to avoid 429s).
        for query in queries:
            try:
                result = duckduckgo_news(query)
                if isinstance(result, list):
                    rows.extend(result)
            except Exception as exc:
                logger.debug(
                    "DuckDuckGo News research failed: %s",
                    type(exc).__name__,
                )

        # Collect completed tasks independently.
        for task in as_completed(tasks):

            try:
                result = task.result()

                if isinstance(result, list):
                    rows.extend(result)

            except Exception as exc:

                logger.debug(
                    "Research task failed: %s",
                    type(exc).__name__,
                )

    # --------------------------------------------------------
    # Validate and prepare candidates
    # --------------------------------------------------------

    candidates = []

    for row in rows:

        if not isinstance(row, dict):
            continue

        raw_title = clean_text(row.get("title"))

        raw_excerpt = clean_text(
            row.get("context_headline")
        )

        url = row.get("url")

        published_at = row.get("published_at")

        stamp = publication_time(
            published_at,
            now,
        )

        if not stamp:
            continue

        if not raw_title:
            continue

        if not valid_https_url(url):
            continue

        # Evaluate complete available text before truncation.
        if not safe(raw_title + " " + raw_excerpt):
            continue

        host = get_host(url)

        url_key = canonical_url(url)

        title_key = normalize_title(raw_title)

        if not url_key or not title_key:
            continue

        if isinstance(published_at, dt.datetime):
            published_at = published_at.isoformat()

        candidates.append(
            {
                "title": clean_text(
                    raw_title,
                    MAX_HEADLINE_LENGTH,
                ),

                "url": url,

                "publisher": (
                    clean_text(row.get("source"))
                    or "unknown"
                ),

                "date": published_at,

                "excerpt": clean_text(
                    raw_excerpt,
                    MAX_NEWS_EXCERPT_LENGTH,
                ),

                "_stamp": stamp,

                "_priority": source_priority(host),

                "_title_key": title_key,

                "_url_key": url_key,
            }
        )

    # Newest results first, with source quality breaking ties.
    candidates.sort(
        key=lambda row: (
            row["_stamp"],
            row["_priority"],
        ),
        reverse=True,
    )

    # --------------------------------------------------------
    # Deduplicate headlines and tracking URL variations
    # --------------------------------------------------------

    output = []

    seen_titles = set()
    seen_urls = set()

    for row in candidates:

        title_key = row["_title_key"]

        url_key = row["_url_key"]

        if title_key in seen_titles:
            continue

        if url_key in seen_urls:
            continue

        seen_titles.add(title_key)

        seen_urls.add(url_key)

        output.append(
            {
                "title": row["title"],
                "url": row["url"],
                "publisher": row["publisher"],
                "date": row["date"],
                "excerpt": row["excerpt"],
            }
        )

        if len(output) >= MAX_TREND_RESULTS:
            break

    return output


# ============================================================
# GENERAL WEB RESEARCH
# ============================================================

def search_web(query, max_results=7):
    """
    Safely retrieve general web search snippets.

    Search snippets are provisional evidence and should not
    be interpreted as complete source documents.
    """

    query = clean_text(query)

    if not query:
        return []

    return safe_feed_call(
        ddg_text,
        query,
        max_results=max_results,
        safesearch="on",
        timelimit=None,
    )


# ============================================================
# CATEGORY-SPECIFIC AUTHORITATIVE RESEARCH
# ============================================================

def category_search(query, category):
    """
    Search institutional sources relevant to a particular topic.
    """

    source_filter = CATEGORY_SOURCE_FILTERS.get(category)

    if not source_filter:
        return []

    return search_web(
        f"{query} ({source_filter})",
        max_results=5,
    )


# ============================================================
# ENCYCLOPEDIA FALLBACK
# ============================================================

def encyclopedia(query):
    """
    Retrieve revision-specific Wikipedia background material.

    This is an evergreen research fallback and must never
    be used as proof that a current event occurred.
    """

    query = clean_text(query, 120)

    if not query or not safe(query):
        return []

    try:
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "formatversion": 2,
                "generator": "search",
                "gsrsearch": query,
                "gsrnamespace": 0,
                "gsrlimit": 3,
                "prop": "extracts|info",
                "exintro": 1,
                "explaintext": 1,
                "exchars": MAX_FACT_EXCERPT_LENGTH,
                "exlimit": 3,
            },
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()

        if not isinstance(payload, dict):
            return []

        pages = payload.get(
            "query",
            {},
        ).get("pages", [])

        output = []

        seen_revisions = set()

        for page in pages:

            if not isinstance(page, dict):
                continue

            title = clean_text(page.get("title"))

            raw_excerpt = clean_text(page.get("extract"))

            revision = page.get("lastrevid")

            if type(revision) is not int:
                continue

            if revision in seen_revisions:
                continue

            if len(raw_excerpt) <= 40:
                continue

            if not safe(title + " " + raw_excerpt):
                continue

            seen_revisions.add(revision)

            output.append(
                {
                    "host": "en.wikipedia.org",

                    "url": (
                        "https://en.wikipedia.org/w/index.php"
                        f"?oldid={revision}"
                    ),

                    "excerpt": clean_text(
                        raw_excerpt,
                        MAX_FACT_EXCERPT_LENGTH,
                    ),
                }
            )

        return output

    except (
        requests.RequestException,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ) as exc:

        logger.debug(
            "Encyclopedia research failed: %s",
            type(exc).__name__,
        )

        return []


# ============================================================
# EVERGREEN KNOWLEDGE CARDS
# ============================================================

def evergreen_sources(topic):
    """
    Load curated evergreen evidence.

    Source excerpts and creative storytelling guidance
    remain separate fields.
    """

    card_key = topic.get("card")

    if not card_key:
        return []

    cards = knowledge("evergreen")

    card = cards.get(card_key)

    if not isinstance(card, dict):
        return []

    # Evergreen references must not be used to prove current news.
    if topic.get("news"):
        return []

    if topic.get("category") not in card.get("categories", []):
        return []

    url = card.get("url")

    if not valid_https_url(url):
        return []

    subject = clean_text(
        card.get("subject") or card_key
    )

    host = urlsplit(url).hostname

    output = []

    for key in (
        "excerpt",
        "additional_excerpt",
    ):

        excerpt = clean_text(card.get(key))

        if not excerpt:
            continue

        if not safe(subject + " " + excerpt):
            continue

        output.append(
            {
                "url": url,
                "host": host,
                "subject": subject,
                "excerpt": excerpt,
            }
        )

    return output


# ============================================================
# NEWS PUBLISHER EVIDENCE
# ============================================================

def original_news_source(news):
    """
    Preserve an available publisher excerpt.

    Aggregator headlines are not treated as original
    source evidence.
    """

    if not isinstance(news, dict):
        return None

    url = news.get("url")

    title = clean_text(news.get("title"))

    excerpt = clean_text(news.get("excerpt"))

    publisher = clean_text(
        news.get("publisher")
    ).casefold()

    if publisher in AGGREGATOR_PUBLISHERS:
        return None

    if not valid_https_url(url):
        return None

    host = get_host(url)

    if is_aggregator(host):
        return None

    if len(excerpt) <= MIN_FACT_EXCERPT_LENGTH:
        return None

    if normalize_title(excerpt) == normalize_title(title):
        return None

    if not safe(title + " " + excerpt):
        return None

    return {
        "href": url,
        "title": title,
        "body": excerpt,
    }


# ============================================================
# SOURCE NORMALIZATION
# ============================================================

def normalize_source(row):
    """
    Convert a general search result into a consistent
    factual source record.
    """

    if not isinstance(row, dict):
        return None

    url = row.get("href") or row.get("url")

    title = clean_text(row.get("title"))

    raw_body = clean_text(
        row.get("body") or row.get("excerpt")
    )

    if not valid_https_url(url):
        return None

    host = get_host(url)

    if not host or is_aggregator(host):
        return None

    if len(raw_body) <= MIN_FACT_EXCERPT_LENGTH:
        return None

    # A headline alone is not a sufficient factual excerpt.
    if (
        title
        and normalize_title(title) == normalize_title(raw_body)
    ):
        return None

    if not safe(title + " " + raw_body):
        return None

    return {
        "url": url,

        "host": host,

        "excerpt": clean_text(
            raw_body,
            MAX_FACT_EXCERPT_LENGTH,
        ),
    }


# ============================================================
# SOURCE DEDUPLICATION AND RANKING
# ============================================================

def rank_sources(rows):
    """
    Remove duplicate source URLs and prioritize
    institutional sources and publisher diversity.
    """

    ranked = []

    by_url = {}

    for row in rows:

        source = normalize_source(row)

        if source is None:
            continue

        key = canonical_url(source["url"])

        if not key:
            continue

        existing = by_url.get(key)

        # Prefer the more informative excerpt for duplicate URLs.
        if (
            existing is None
            or len(source["excerpt"]) > len(existing["excerpt"])
        ):
            by_url[key] = source

    ranked = list(by_url.values())

    ranked.sort(
        key=lambda item: (
            source_priority(item["host"]),
            len(item["excerpt"]),
        ),
        reverse=True,
    )

    # First pass: prefer independent hostnames.
    output = []
    deferred = []
    seen_hosts = set()

    for source in ranked:

        host = source["host"]

        if host in seen_hosts:

            deferred.append(source)

        else:

            seen_hosts.add(host)

            output.append(source)

        if len(output) >= MAX_FACT_SOURCES:
            return output[:MAX_FACT_SOURCES]

    # Second pass: fill remaining capacity with other useful
    # pages from already represented sources.
    output.extend(deferred)

    return output[:MAX_FACT_SOURCES]


# ============================================================
# MAIN FACT RESEARCH FUNCTION
# ============================================================

def sources(topic):
    """
    Build the factual context for a selected episode.

    Research strategy:

    1. Use curated evidence for evergreen cards.
    2. Preserve useful original publisher excerpts.
    3. Search the general web.
    4. Search category-specific institutional sources.
    5. Validate and deduplicate results.
    6. Use encyclopedia background only for non-news topics.
    """

    if not isinstance(topic, dict):
        return []

    # --------------------------------------------------------
    # Curated evergreen content
    # --------------------------------------------------------

    if topic.get("card"):
        return evergreen_sources(topic)

    # --------------------------------------------------------
    # Dynamic topic research
    # --------------------------------------------------------

    query = clean_text(
        topic.get("query"),
        120,
    )

    category = topic.get("category")

    if not query:
        return []

    if not safe(query):
        return []

    rows = []

    news = topic.get("news")

    publisher_source = original_news_source(news)

    if publisher_source:
        rows.append(publisher_source)

    # Search general and institutional sources independently.
    with ThreadPoolExecutor(max_workers=2) as workers:

        tasks = [
            workers.submit(
                search_web,
                query,
                7,
            ),

            workers.submit(
                category_search,
                query,
                category,
            ),
        ]

        for task in as_completed(tasks):

            try:
                result = task.result()

                if isinstance(result, list):
                    rows.extend(result)

            except Exception as exc:

                logger.debug(
                    "Fact research task failed: %s",
                    type(exc).__name__,
                )

    output = rank_sources(rows)

    if output:
        return output

    # Wikipedia is only suitable as general background.
    # Never substitute it as evidence of a fresh news event.
    if not news:

        return encyclopedia(query)

    return []