"""Bounded secondary sources for long-form evidence. Never fetch arbitrary result URLs."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

import requests

from core.shared.util import atomic_write_json

HEADERS = {"User-Agent": "TinyGeniusResearch/1.0 (educational source verification)"}
DIRECT = {
    "www.isro.gov.in",
    "www.esa.int",
    "science.nasa.gov",
    "www.britannica.com",
    "vedabase.io",
}
CACHE = Path(__file__).resolve().parents[2] / "tinygenius/data/research_cache.json"


def result_url(raw):
    text = html.unescape(str(raw or "").strip())
    if text.startswith("//"):
        text = "https:" + text
    try:
        parsed = urlsplit(text)
        if parsed.hostname in {
            "duckduckgo.com",
            "www.duckduckgo.com",
            "lite.duckduckgo.com",
        }:
            text = parse_qs(parsed.query).get("uddg", [""])[0]
            parsed = urlsplit(text)
        host = parsed.hostname or ""
        if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}", host):
            return ""
        if any(ord(c) < 32 for c in text):
            return ""
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.port not in (None, 443)
            or "\\" in text
            or re.search(r"\s", text)
            or parsed.hostname in {"news.google.com", "www.bing.com", "duckduckgo.com"}
        ):
            return ""
        return urlunsplit(("https", parsed.netloc, parsed.path, parsed.query, ""))
    except (ValueError, UnicodeError):
        return ""


def _get(url, params=None):
    with requests.get(
        url,
        headers=HEADERS,
        params=params,
        timeout=(3, 5),
        allow_redirects=False,
        stream=True,
    ) as response:
        if response.status_code != 200:
            return b""
        data = bytearray()
        for chunk in response.iter_content(32768):
            data.extend(chunk)
            if len(data) > 1_500_000:
                return b""
        return bytes(data)


def _plain(text):
    return " ".join(html.unescape(re.sub("<[^>]+>", " ", text or "")).split())


def _wiki(query):
    data = json.loads(
        _get(
            "https://en.wikipedia.org/w/api.php",
            dict(
                action="query",
                generator="search",
                gsrsearch=query,
                gsrlimit=3,
                format="json",
                prop="extracts|info|extlinks",
                ellimit=60,
                inprop="url",
                exintro=1,
                explaintext=1,
                exchars=700,
            ),
        )
    )
    return [
        dict(
            href=p.get("fullurl"),
            title=p.get("title"),
            body=p.get("extract"),
            refs=[
                result_url(ref.get("*"))
                for ref in p.get("extlinks", [])
                if isinstance(ref, dict)
            ],
        )
        for p in data.get("query", {}).get("pages", {}).values()
    ]


def _news(endpoint, query):
    raw = _get(
        endpoint,
        {"q": query, "format": "rss", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"},
    )
    if b"<!DOCTYPE" in raw.upper():
        return []
    rows = []
    for item in ET.fromstring(raw).findall("./channel/item")[:8]:
        url = result_url(item.findtext("link"))
        title = _plain(item.findtext("title"))
        body = _plain(item.findtext("description"))
        # A Google News redirect or a repeated headline is only a lead.
        if url and len(body) >= 65 and body.casefold() != title.casefold():
            rows.append(dict(href=url, title=title, body=body[:550]))
    return rows


def _direct(url, query):
    url = result_url(url)
    if not url or urlsplit(url).hostname not in DIRECT:
        return []
    text = _get(url).decode("utf8", errors="replace")
    terms = set(re.findall(r"[a-z]{4,}", query.lower())) - {
        "what",
        "does",
        "when",
        "with",
        "from",
        "that",
        "this",
    }
    paragraphs = [
        _plain(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", text, re.I | re.S)
    ]
    matches = [
        (len(terms.intersection(re.findall("[a-z]+", p.lower()))), p)
        for p in paragraphs
        if len(p) >= 80
    ]
    score, body = max(matches, default=(0, ""))
    return [dict(href=url, body=body[:550], title=query)] if score else []


def secondary_sources(query, links):
    if not query:
        return []
    jobs = [
        (_wiki, query),
        (_news, "https://news.google.com/rss/search", query),
        (_news, "https://www.bing.com/news/search", query),
    ]
    for link in dict.fromkeys(map(result_url, links)):
        if len(jobs) >= 6:
            break
        if link and urlsplit(link).hostname in DIRECT:
            jobs.append((_direct, link, query))
    rows = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(*args) for args in jobs]
        for future in futures:
            try:
                rows.extend(future.result())
            except (
                requests.RequestException,
                ValueError,
                ET.ParseError,
                AttributeError,
                TypeError,
            ):
                continue
        # Follow at most two trusted citations if the first pass lacks a second publisher.
        hosts = {urlsplit(result_url(row.get("href"))).hostname for row in rows} - {
            None
        }
        if len(hosts) < 2:
            refs = dict.fromkeys(
                url
                for row in rows
                for url in row.pop("refs", [])
                if url and urlsplit(url).hostname in DIRECT and url not in links
            )
            pending = [pool.submit(_direct, url, query) for url in list(refs)[:2]]
            for future in pending:
                try:
                    rows.extend(future.result())
                except (requests.RequestException, ValueError):
                    continue
    return rows


def cache_key(queries, category, reference):
    return hashlib.sha256(
        json.dumps([queries, category, reference], sort_keys=True).encode()
    ).hexdigest()


def cached(key, now, *, save=None):
    # Included in the private runtime snapshot. Only save source excerpts after
    # the existing claim/quote gate passes. Always revalidate cached excerpts.
    if os.getenv("LONG_RESEARCH_FALLBACK") != "1":
        return []
    try:
        entries = json.loads(CACHE.read_text(encoding="utf8")) if CACHE.exists() else {}
        entries = {k: v for k, v in entries.items() if 0 <= now - v["time"] < 86400}
        if save is None:
            rows = entries.get(key, {}).get("rows", [])
            return rows if isinstance(rows, list) else []
        entries[key] = dict(time=now, rows=save)
        atomic_write_json(
            CACHE, dict(sorted(entries.items(), key=lambda pair: pair[1]["time"])[-12:])
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return []
