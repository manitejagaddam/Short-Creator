from script_creator.config import CATEGORIES, TOPIC
from script_creator.agents.web_researcher import safe
from tinygenius.queue_planner import TitleIndex


def weighted(values, weights, omit=()):
    active = {k: w for k, w in weights.items() if k not in omit}
    if any(
        type(values.get(k)) not in (float, int) or not 0 <= values[k] <= 100
        for k in active
    ):
        return 0
    return round(
        sum(values[k] * w for k, w in active.items()) / sum(active.values()), 2
    )


def select(ask, channel, candidates, titles, recent, metrics, used, limit):
    result = ask(
        "topic critic",
        "Review all recent reports for culturally relevant Shorts. For Tiny Genius suggest safe mysteries "
        "for Telugu families ages 4-11. For Zinker use anonymous fictional Indian college comedy, no tragedies "
        "or public figures. Never repeat a premise or hook. Select up to 3 diverse categories excluding used "
        "categories. For each give a first choice, optional alternate timely angle and a distinct evergreen "
        "backup in the same category. No fabricated urgency. Return {topics:[{category,title,angle,query,"
        "source,scores}]}. source is the zero-based news index or null for evergreen. query is an English "
        "fact-check query. scores contains 0-100 per rubric key. Do not guess missing analytics.",
        dict(
            channel=channel,
            categories=list(CATEGORIES[channel]),
            used=used,
            news=[
                [i, r["title"], r["excerpt"], r["date"]]
                for i, r in enumerate(candidates)
            ],
            recent=recent,
            metrics=metrics,
            rubric=TOPIC,
        ),
        3000,
    )
    index = TitleIndex(titles)
    ranked = []
    for row in result["topics"]:
        if not isinstance(row, dict) or row.get("category") not in CATEGORIES[channel]:
            continue
        if not all(
            isinstance(row.get(k), str) and safe(row[k])
            for k in ("title", "query", "angle")
        ):
            continue
        if index.is_duplicate(row["title"]):
            continue
        src = row.get("source")
        if src is not None and (type(src) != int or not 0 <= src < len(candidates)):
            continue
        omit = [] if metrics.get(row["category"]) else ["performance"]
        if src is None:
            omit.append("freshness")
        score = weighted(row.get("scores", {}), TOPIC, omit)
        if score >= 80:
            ranked.append(
                dict(
                    row, score=score, news=candidates[src] if src is not None else None
                )
            )
    groups = {}
    used_urls = set()
    for row in sorted(ranked, key=lambda r: (r["news"] is None, -r["score"])):
        cat = row["category"]
        if cat in used or index.is_duplicate(row["title"]):
            continue
        if row["news"] and row["news"]["url"] in used_urls:
            continue
        group = groups.setdefault(cat, [])
        if sum(bool(x["news"]) == bool(row["news"]) for x in group) < (
            2 if row["news"] else 1
        ):
            if row["news"]:
                used_urls.add(row["news"]["url"])
            group.append(row)
            index.add(row["title"])
    return list(groups.values())[:limit]
