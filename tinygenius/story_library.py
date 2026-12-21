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
    if not script and item.get("legacy"):
        script = bank.get(str(item["legacy"]))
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
        + r'[\d-]+/"[^>]*>.*?</a>\s*<span[^>]*>(.*?)</span>',
        response.text,
        re.S,
    )
    return [html.unescape(re.sub("<[^>]+>", "", v)).strip() for v in verses]


def context(item):
    verses = reference(item["canto"], item["source_chapter"])
    # Sample across this portion of the chapter to bound the writer's input.
    mid = int((item["segment"] - 0.5) * len(verses) / item["segments"])
    start = max(0, min(len(verses) - 8, mid - 4))
    return " ".join(verses[start : start + 8])[:1900]


def playlist(item, compiled=False):
    name = {"Rama": "Ramayana", "Durga": "Maa Durga"}.get(item["deity"], item["deity"])
    return name + " — " + ("Weekly Compilations" if compiled else "Daily Stories")
