"""Scheduled bonus entry point. Never consume a backup or start the legacy generator."""

import argparse
import json
import os

from core.ci.publication_status import fully_delivered
from core.pipeline.bonus import SLOT, publish
from core.shared.quota_store import ROOT


TRACKERS = (
    "tinygenius/data/episodes_status.json",
    "zinker/data/stickman_episodes.json",
)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def delivered(day, root=ROOT):
    for name in TRACKERS:
        channel = "tiny_genius" if name.startswith("tinygenius/") else "zinker"
        if os.getenv("AI_QUOTA_STORE") == "supabase" and channel != os.getenv("AI_CHANNEL"):
            from core.ci.cloud_state import connection
            record = connection("tiny_genius", True).read("ready-v1-" + channel)
            published = record.get("published_slots", {}).get(str(day))
            count = len(set(published or []) - {SLOT})
            if count < (4 if channel == "tiny_genius" else 3):
                return False
            continue
        rows = read(root / name)["episodes"]
        if len({e.get("slot") for e in rows if e.get("slot") and e["slot"] != SLOT and fully_delivered(e, day)}) < (4 if name.startswith("tinygenius/") else 3):
            return False
    return True


def nightly(runner):
    now = runner.now()
    if now.hour != 23 or now.minute >= 40:
        return "Outside 23:00 IST window"
    if not delivered(now.date()):
        return "Waiting for regular uploads"
    return publish(runner, runner.load_episodes(), now)


def main():
    from core.runner import BasePipelineRunner, ChannelRegistry, _resolve_plugin_class

    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not args.live or args.dry_run:
        return
    cfg = ChannelRegistry.load(args.channel)
    runner = BasePipelineRunner(
        cfg,
        _resolve_plugin_class(cfg.creative_plugin)(cfg),
        registry=ChannelRegistry.load_all(),
    )
    try:
        print(nightly(runner))
    finally:
        runner.close()


if __name__ == "__main__":
    main()
