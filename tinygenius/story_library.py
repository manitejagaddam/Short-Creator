"""Publication-driven morning serial. Source chapter and broadcast number are distinct."""

import copy
import html
import json
import re
from functools import lru_cache
from pathlib import Path

import requests

from tinygenius.devotional_series import KRISHNA, chapter

BASE = 10000

# First verse of each selected story in split Canto 10 chapters. The
# next boundary excludes the next story, even with grouped verse links.
STARTS = {
    1: (17, 27, 56), 2: (1, 16), 3: (1, 46), 5: (1, 19), 7: (1, 18),
    8: (1, 23, 32), 11: (10, 21, 41, 46), 13: (1, 18), 17: (1, 20),
    23: (1, 14), 34: (1, 20), 36: (1, 16), 37: (1, 26), 39: (1, 38),
    42: (1, 14), 44: (1, 31), 45: (1, 37), 47: (1, 56), 50: (1, 41),
    51: (1, 14), 55: (1, 26), 56: (1, 26), 58: (13, 32), 62: (1, 21),
    72: (1, 40), 78: (1, 17), 80: (1, 16), 85: (1, 27), 86: (1, 13),
    89: (1, 21),
}


def verse_span(item):
    if item["arc"] != "sb10":
        return None
    starts = STARTS.get(item["source_chapter"], (1,))
    if len(starts) != item["segments"]:
        raise ValueError("Missing Krishna verse boundaries")
    part = item["segment"]
    return starts[part - 1], starts[part] - 1 if part < len(starts) else None



@lru_cache(maxsize=1)
def catalog():
    books = json.loads(
        (Path(__file__).parent / "data/story_library.json").read_text(encoding="utf8")
    )
    topics = []
    for book in books:
        length = sum(map(len, book["chapters"]))
        pos = 0
        for number, beats in enumerate(book["chapters"], book["first"]):
            for part, brief in enumerate(beats, 1):
                pos += 1
                legacy = int(brief[1:]) if brief.startswith("@") else None
                title = f"{book['name']} {number}.{part}"
                if legacy:
                    source, title, brief = KRISHNA[legacy - 1]
                    if source != number or book["key"] != "sb10":
                        raise ValueError("Invalid source mapping")
                look = book["appearance"]
                if book["key"] == "sb10":
                    age = (
                        "unborn, only symbolic light"
                        if number < 3
                        else "newborn in golden swaddling"
                        if number <= 6
                        else "toddler"
                        if number <= 10
                        else "young cowherd with flute and peacock feather"
                        if number <= 39
                        else "youthful prince"
                        if number <= 49
                        else "adult king in a golden crown"
                    )
                    look += ", " + age
                item = dict(
                    index=BASE + len(topics) + 1,
                    arc=book["key"],
                    library=True,
                    deity=book["name"],
                    appearance=look,
                    position=pos,
                    length=length,
                    canto=book["canto"],
                    source_chapter=number,
                    segment=part,
                    segments=len(beats),
                    legacy=legacy,
                    previous=topics[-1]["angle"] if pos > 1 else "",
                )
                if item["arc"] == "sb10":
                    item["verse_start"], item["verse_end"] = verse_span(item)
                topics.append(
                    dict(
                        title=title,
                        category="devotional",
                        score=100,
                        published=None,
                        url=f"https://vedabase.io/en/library/sb/{book['canto']}/{number}/",
                        angle=brief,
                        chapter=item,
                    )
                )
    return topics


def morning(ep):
    return bool(chapter(ep).get("library"))


def upcoming(episodes):
    published = {
        chapter(e)["index"] for e in episodes if morning(e) and e.get("youtube_url")
    }
    for topic in catalog():
        if topic["chapter"]["index"] not in published:
            yield topic


def daily(episodes, day):
    from tinygenius.devotional_series import already_today

    rows = [e for e in episodes if morning(e)]
    if already_today(rows, day):
        return None
    topic = next(upcoming(rows), None)
    if topic and not any(
        chapter(e)["index"] == topic["chapter"]["index"] for e in rows
    ):
        return topic
    return None


def saved_script(bank, topic):
    item = topic["chapter"]
    script = bank.get(str(item["index"]))
    if item.get("arc") == "sb10" and script:
        # The original fourteen Shorts predate verse mapping. Never relabel
        # their scripts or another part as the current library entry.
        prior = chapter(script)
        if any(prior.get(k) != item.get(k) for k in (
            "index", "arc", "source_chapter", "segment", "verse_start", "verse_end"
        )):
            return None
    if script:
        return dict(copy.deepcopy(script), topic_reference=topic)


@lru_cache(maxsize=4)
def reference(canto, number):
    # Never persist translations or permit a queue record to choose an arbitrary host.
    path = f"/en/library/sb/{int(canto)}/{int(number)}/"
    try:
        response = requests.get(
            "https://vedabase.io" + path, timeout=8, allow_redirects=False
        )
        response.raise_for_status()
    except requests.RequestException:
        print(f"::warning::Using curated outline for {canto}.{number}")
        return []
    verses = re.findall(
        r'<a[^>]*href="'
        + re.escape(path)
        + r'([\d-]+)/"[^>]*>.*?</a>\s*<span[^>]*>(.*?)</span>',
        response.text,
        re.S,
    )
    return [(label, html.unescape(re.sub("<[^>]+>", "", v)).strip()) for label, v in verses]


def context(item):
    verses = reference(item["canto"], item["source_chapter"])
    span = verse_span(item)
    if span:
        start, end = span
        verses = [(label, text) for label, text in verses
                  if int(label.split("-")[0]) >= start
                  and (end is None or int(label.split("-")[-1]) <= end)]
    elif item["segments"] > 1:
        part, count = item["segment"], item["segments"]
        verses = verses[len(verses)*(part-1)//count:len(verses)*part//count]
    # Keep the opening and resolution together, even for a long chapter.
    if len(verses) > 14:
        verses = [verses[round(i*(len(verses)-1)/13)] for i in range(14)]
    if not verses:
        print("::warning::No verses parsed for this story. Using its curated outline only.")
    return "\n".join(f"{label}. {text[:300]}" for label, text in verses)


def playlist(item, compiled=False):
    name = {"Rama": "Ramayana", "Durga": "Maa Durga"}.get(item["deity"], item["deity"])
    return name + " — " + ("Weekly Compilations" if compiled else "Daily Stories")
