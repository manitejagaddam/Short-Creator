import heapq

from script_creator.config import CATEGORIES, TOPIC, TOPIC_TARGET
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


def select(
    ask,
    channel,
    candidates,
    titles,
    recent,
    metrics,
    used,
    limit,
    *,
    cards=None,
    required=(),
    allow_best=False,
    evergreen=False,
):
    recovery = cards is not None
    task = (
        "Fill the missing slots from the reference cards. Give priority to every required category, "
        "then choose diverse unused categories for empty slots. For each proposal set source=null and "
        "card to the exact card ID. Use only facts present in the excerpt. No invented urgency. "
        "Create a distinct visual question or fictional comedy setup and payoff, not a recycled title. "
        "Give alternatives where possible. "
        if recovery
        else "Cover every available category and provide enough distinct topics for all requested slots. Prefer strong current stories. Give a distinct evergreen "
        "backup per category even when no recent story fits. "
    )
    if evergreen:
        task = "Only timeless evergreen ideas for a future day. No news, dates or time-relative hooks. Set source=null. Offer several unused categories. "
    result = ask(
        "topic critic",
        task
        + "Review for culturally relevant Shorts. For Tiny Genius suggest safe mysteries "
        "for Telugu families ages 4-11. For Zinker use anonymous fictional Indian college comedy, no tragedies "
        "or public figures. Never repeat a premise or hook. Exclude used categories. "
        "Return up to eight candidates {topics:[{category,title,angle,query,source,card,scores}]}. "
        "source is the zero-based news index or null for evergreen. query is a short English search "
        "for the factual background only, never search for a fictional prank or punchline. "
        "scores contains an honest 0-100 assessment for every rubric key. Do not guess missing analytics.",
        dict(
            channel=channel,
            categories=list(CATEGORIES[channel]),
            slots_needed=limit,
            required=list(required),
            cards=cards or {},
            used=used,
            news=[
                [i, r["title"], r["excerpt"], r["date"]]
                for i, r in enumerate(candidates)
            ],
            recent=recent,
            metrics=metrics,
            rubric=list(TOPIC),
        ),
        3000,
    )
    index = TitleIndex(titles)
    ranked = []
    for order, row in enumerate(result["topics"]):
        if not isinstance(row, dict) or row.get("category") not in CATEGORIES[channel]:
            continue
        if not all(
            isinstance(row.get(k), str) and safe(row[k])
            for k in ("title", "query", "angle")
        ):
            continue
        row["title"] = row["title"][:95].strip()
        if index.is_duplicate(row["title"]):
            continue
        src = row.get("source")
        if evergreen and src is not None:
            continue
        if recovery:
            card = (
                cards.get(row.get("card")) if isinstance(row.get("card"), str) else None
            )
            if not card or src is not None or row["category"] not in card["categories"]:
                continue
        else:
            row.pop("card", None)
        if src is not None and (type(src) is not int or not 0 <= src < len(candidates)):
            continue
        omit = [] if metrics.get(row["category"]) else ["performance"]
        if src is None:
            omit.append("freshness")
        if not isinstance(row.get("scores"), dict):
            continue
        score = weighted(row["scores"], TOPIC, omit)
        if score >= TOPIC_TARGET or (allow_best and score > 0):
            item = dict(
                row, score=score, news=candidates[src] if src is not None else None
            )
            heapq.heappush(ranked, (-score, src is None, order, item))
    groups = {}
    used_urls = set()
    while ranked:
        row = heapq.heappop(ranked)[-1]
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
    return sorted(
        groups.values(), key=lambda group: group[0]["category"] not in required
    )[:limit]
