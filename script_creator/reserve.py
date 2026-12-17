"""Reviewed evergreen scripts carried across daily journals, never scheduled directly."""

from copy import deepcopy

from core.scripts_store import has_prepared_script
from script_creator.config import TINY, VERSION, CATEGORIES
from script_creator.state import digest, fingerprint
from tinygenius.queue_planner import TitleIndex

CAPACITY = 6
DAILY = 4


def script_field(channel):
    return "script_override" if channel == TINY else "story_override"


def remember(journal, channel, ep):
    key = script_field(channel)
    journal.setdefault("copies", {})[str(ep["episode_id"])] = deepcopy(ep[key])
    ep["creator"]["without_script"] = fingerprint({**ep, key: None})


def restore(journal, channel, ep):
    """Only replace an absent script if the complete restored fingerprint matches."""
    if has_prepared_script(ep, channel):
        return False
    key = script_field(channel)
    script = journal.get("copies", {}).get(str(ep["episode_id"]))
    if not script or ep.get(key):
        return False
    candidate = {**ep, key: script}
    if fingerprint(candidate) != ep.get("creator", {}).get("hash"):
        return False
    ep[key] = deepcopy(script)
    ep.pop("creator_pending", None)
    return True


def pack(channel, topic, story, meta):
    data = dict(channel=channel, topic=topic, story=story, meta=meta)
    return dict(data=data, id=digest(data))


def available(journal, channel, episodes, longs):
    """Reconcile a crash between saving an episode and removing its backup."""
    index = TitleIndex([ep.get("title", "") for ep in episodes + longs])
    claimed = {ep.get("creator", {}).get("reserve_id") for ep in episodes}
    valid = []
    for item in journal.get("fifo", []):
        if not isinstance(item, dict) or item.get("id") in claimed:
            continue
        data = item.get("data")
        if not isinstance(data, dict) or digest(data) != item.get("id"):
            continue
        meta = data["meta"]
        title = data["topic"]["title"]
        if (
            data["channel"] != channel
            or meta["version"] != VERSION
            or meta["source"] is not None
            or not 0 < meta["score"] <= 100
            or (meta["score"] < 90 and not meta.get("selected"))
            or not meta["facts"]
            or meta["category"] not in CATEGORIES[channel]
            or index.is_duplicate(title)
        ):
            continue
        index.add(title)
        valid.append(item)
    return valid[-CAPACITY:]
