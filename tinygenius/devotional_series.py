"""Publication-driven devotional arcs. Only confirmed Shorts advance the plot."""

from tinygenius.krishna.childhood import KRISHNA
from tinygenius.devotional.weekly import WEEKLY, WEEKLY_STORIES


def chapter(ep):
    return (ep.get("topic_reference") or {}).get("chapter") or {}


def already_today(episodes, day):
    return any(
        chapter(e)
        and e.get("youtube_url")
        and str(
            e.get("youtube_uploaded_at")
            or e.get("last_uploaded_at")
            or e.get("scheduled_date")
        )[:10]
        == day.isoformat()
        for e in episodes
    )


def next_topic(episodes, day, bank=None, *, start=1):
    episodes = [ep for ep in episodes if not chapter(ep).get("library")]
    if already_today(episodes, day):
        return None
    index = next_index(episodes, start)
    if any(chapter(e).get("index") == index for e in episodes):
        return None
    if bank and str(index) in bank:
        return bank[str(index)]["topic_reference"]
    return topic_at(index, episodes, day)


def next_index(episodes, start=1):
    published = {
        chapter(e)["index"] for e in episodes if chapter(e) and e.get("youtube_url")
    }
    index = start
    while index in published:
        index += 1
    return index


def topic_at(index, episodes, day):
    from core.topics import fetch, key

    if index < 1:
        raise ValueError("Chapter indexes start at one")
    if index <= len(KRISHNA):
        number, title, angle = KRISHNA[index - 1]
        age = (
            "newborn wrapped in golden cloth"
            if index <= 3
            else (
                "crawling toddler in yellow silk"
                if index <= 11
                else "young cowherd in yellow dhoti with flute"
            )
        )
        deity = "Krishna"
        look = f"divine {age}, deep blue skin, dark curls, soft golden halo"
        if index > 6:
            look += ", single peacock feather"
        topic = dict(
            title=title,
            angle=angle,
            category="devotional",
            score=100,
            published=None,
            url=f"https://vedabase.io/en/library/sb/10/{number}/",
        )
        arc, position, length = "krishna-leela", index, len(KRISHNA)
    else:
        offset = index - len(KRISHNA) - 1
        for week, (deity, (_, stories)) in enumerate(WEEKLY_STORIES.items()):
            length = len(stories)
            if length not in (7, 14, 21):
                raise ValueError("An arc must contain one, two or three complete weeks")
            if offset < length:
                break
            offset -= length
        else:
            cycle, offset = divmod(offset, 7)
            week, length = cycle + len(WEEKLY_STORIES), 7
        deity, look = WEEKLY[week % len(WEEKLY)]
        arc, position = f"{deity.lower()}-{week + 1}", offset + 1
        if deity == "Rama" and length == 21:
            look = "divine blue-skinned prince with a bow, " + (
                "royal silk attire"
                if position <= 5 or position == 21
                else "simple forest robes"
            )
        if week < len(WEEKLY_STORIES):
            url, arc_stories = WEEKLY_STORIES[deity]
            title, angle = arc_stories[offset]
            topic = dict(
                title=title,
                angle=angle,
                category="devotional",
                score=100,
                published=None,
                url=url,
            )
        else:
            used = {
                key((e.get("topic_reference") or {}).get("title")) for e in episodes
            }
            choices = fetch("devotional", used, day, subject=deity)
            if not choices:
                raise ValueError("No usable source")
            topic = choices[0]
    prior = next((e for e in episodes if chapter(e).get("index") == index - 1), None)
    topic["chapter"] = dict(
        index=index,
        arc=arc,
        position=position,
        length=length,
        deity=deity,
        appearance=look,
        previous=(
            prior["topic_reference"]["angle"][:280] if prior and position > 1 else ""
        ),
    )
    return topic


def art_direction(topic):
    item = topic.get("chapter")
    if not item:
        return ""
    if item.get("arc") == "sb10" and item["source_chapter"] < 3:
        return ("Ancient India, before the divine birth. "
                "Depict only the named participants in ancient attire. ")
    return (
        f"When visible, {item['deity']} is depicted as {item['appearance']}. "
        "Respectful Indian devotional painting, one continuous character design. "
    )
