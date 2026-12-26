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
        from tinygenius.story_library import saved_script

        if not item.get("library") or saved_script(bank, ep["topic_reference"]):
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
    from itertools import islice

    from core.story_review import StoryRevision
    from core.topics import write_story
    from tinygenius.devotional_series import KRISHNA
    from tinygenius.story_library import saved_script, upcoming

    bank = load(cfg)
    for ep in episodes:
        if chapter(ep) and ep.get("script_override"):
            remember(cfg, bank, ep)
    # Alternate missing chapters so neither series monopolises spare quota.
    regular = next_index(episodes, len(KRISHNA) + 1)
    library = list(islice(upcoming(episodes), 14))
    for offset in range(14):
        i = regular + offset
        candidates = []
        if offset < len(library):
            candidates.append(library[offset])
        if str(i) not in bank:
            candidates.append(topic_at(i, list(bank.values()) + episodes, day))
        for topic in candidates:
            if not saved_script(bank, topic):
                try:
                    ep = write_story(cfg, {}, topic, client)
                except StoryRevision:
                    print(
                        "::warning::Paused script preparation (story_revision). Saved chapters will be reused."
                    )
                    return
                except ValueError as exc:
                    if str(exc) != "Writer returned no JSON":
                        raise
                    print(
                        "::warning::Paused script preparation. Saved chapters will be reused."
                    )
                    return
                remember(cfg, bank, ep)


def main():
    import datetime as dt
    import os
    from zoneinfo import ZoneInfo

    from core.ci.publication_status import resolve_target_date
    from core.runner import ChannelRegistry
    from core.shared.llm_router import LLMClient

    cfg = ChannelRegistry.load("tiny_genius")
    episodes = json.loads(cfg.paths.episodes_file.read_text(encoding="utf8"))[
        "episodes"
    ]
    raw_target = (os.environ.get("TARGET_DATE") or os.environ.get("INPUT_DATE") or "").strip()
    logical_date = (
        resolve_target_date(raw_target)
        if raw_target
        else dt.datetime.now(ZoneInfo("Asia/Kolkata")).date()
    )
    prepare_ahead(
        cfg,
        episodes,
        logical_date,
        LLMClient(cfg.get_llm_config()),
    )


if __name__ == "__main__":
    main()
