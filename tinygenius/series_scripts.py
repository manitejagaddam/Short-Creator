"""Durable devotional scripts, separate from dated slots and publication receipts."""

import copy
import json

from core.shared.ai_quota import workload
from core.shared.util import atomic_write_json
from tinygenius.devotional_series import chapter, next_index, topic_at


def path_for(cfg):
    return cfg.paths.data_dir / "series_scripts.json"


def load(cfg):
    path = path_for(cfg)
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else {}


# Only transfer creative fields. Never copy slot IDs, schedules or upload state.
FIELDS = (
    "title",
    "hook",
    "takeaway",
    "guess_prompt",
    "quiz_question",
    "cheat_sheet",
    "visual_idea",
    "critic_score",
    "llm_source",
    "script_override",
    "topic_reference",
)


def remember(cfg, bank, ep):
    item = chapter(ep)
    k = str(item["index"])
    if k in bank:
        return
    if not ep.get("script_override"):
        raise ValueError("Cannot save an empty chapter")
    bank[k] = {name: copy.deepcopy(ep[name]) for name in FIELDS if name in ep}
    atomic_write_json(path_for(cfg), bank, indent=2, ensure_ascii=False)


def attach(cfg, original, script):
    from core.topics import prepare_episode

    playlists = json.loads(cfg.paths.playlists_file.read_text(encoding="utf8"))[
        "playlists"
    ]
    ep = prepare_episode(cfg, original, script["topic_reference"], playlists)
    ep.update({k: copy.deepcopy(script[k]) for k in FIELDS if k in script})
    return ep


@workload("series")
def prepare_ahead(cfg, episodes, day, client):
    """Fill this arc and the next using spare quota. Resume after the last saved chapter."""
    from core.topics import write_story

    bank = load(cfg)
    for ep in episodes:
        if chapter(ep) and ep.get("script_override"):
            remember(cfg, bank, ep)
    index = next_index(episodes)
    history = list(bank.values()) + [ep for ep in episodes if not chapter(ep)]
    for _ in range(2):
        current = bank.get(str(index))
        topic = current["topic_reference"] if current else topic_at(index, history, day)
        arc = topic["chapter"]
        end = index + arc["length"] - arc["position"]
        for n in range(index, end + 1):
            if str(n) in bank:
                continue
            if n != index:
                topic = topic_at(n, history, day)
            try:
                ep = write_story(cfg, {}, topic, client)
            except ValueError as exc:
                if str(exc) != "Writer returned no JSON":
                    raise
                print(
                    f"::warning::Series preparation paused at chapter {n}. Saved chapters will be reused."
                )
                return bank
            remember(cfg, bank, ep)
            history.append(ep)
            print("Saved", arc["deity"], chapter(ep)["position"], "of", arc["length"])
        index = end + 1
    return bank


def main():
    from core.runner import ChannelRegistry
    from core.shared.llm_router import LLMClient
    import datetime as dt
    from zoneinfo import ZoneInfo

    cfg = ChannelRegistry.load("tiny_genius")
    episodes = json.loads(cfg.paths.episodes_file.read_text(encoding="utf8"))[
        "episodes"
    ]
    prepare_ahead(
        cfg,
        episodes,
        dt.datetime.now(ZoneInfo("Asia/Kolkata")).date(),
        LLMClient(cfg.get_llm_config()),
    )


if __name__ == "__main__":
    main()
