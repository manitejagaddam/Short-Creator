"""Reviewed evergreen scripts carried across daily journals, never scheduled directly."""

from copy import deepcopy
import json

from core.scripts_store import has_prepared_script
from script_creator.config import TINY, VERSION, CATEGORIES
from script_creator.state import digest, fingerprint
from tinygenius.queue_planner import TitleIndex

CAPACITY = 6


def script_field(channel):
    return "script_override" if channel == TINY else "story_override"


def provider_failure(reason):
    return any(word in str(reason).lower() for word in (
        "unavailable", "budget", "timeout", "rate limit", "model call ceiling"
    ))


def saved_score(ep, channel):
    """Only trust an unchanged pre-Creator backup with complete scene assets."""
    from script_creator.config import knowledge
    from script_creator.agents.web_researcher import safe
    from script_creator.validators.visual import camera_language

    expected = knowledge("legacy_auto").get(channel, {}).get(str(ep["episode_id"]))
    if not expected or ep.get("creator") or fingerprint(ep) != expected:
        return 0
    script = ep.get(script_field(channel))
    rows = script.get("scenes") if isinstance(script, dict) else script
    prompt = "visual_prompt" if channel == TINY else "image_prompt"
    if not isinstance(rows, list) or len(rows) < (7 if channel == TINY else 6):
        return 0
    if channel == TINY and ep.get("series_key") == "devotional_stories":
        # Require a full reviewed storyboard with verified deity identities.
        return 0
    for row in rows:
        if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) and safe(camera_language(row[k])) for k in ("narration", prompt)
        ):
            return 0
    score = ep.get("critic_score")
    return score if isinstance(score, (float, int)) and 70 <= score <= 100 else 0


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


def available(journal, channel, episodes, longs, limit=CAPACITY):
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
    return valid[:limit]


def reconcile(cfg, journal, episodes, longs, limit=CAPACITY):
    """Append unused offline stories behind the current FIFO, never evict live work."""
    library = cfg.paths.data_dir / "reserve_library.json"
    current = journal.setdefault("fifo", [])
    candidates = list(current) + journal.get("alternates", [])
    if library.is_file():
        candidates.extend(json.loads(library.read_text(encoding="utf8")))
    current[:] = available({"fifo": candidates}, cfg.slug, episodes, longs, limit)
    return current
