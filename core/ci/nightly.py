"""Scheduled bonus entry point. Never consume a backup or start the legacy generator."""

import argparse
import json
import os

from core.ci.long_priority import in_bonus_window, ready
from core.ci.publication_status import resolve_target_date, slot_already_delivered
from core.config import ChannelRegistry, REPO_ROOT
from core.pipeline.bonus import publish
from core.shared.quota_store import ROOT
from core.shared.publication_slots import REGULAR_SLOTS as REGULAR_SLOTS


TRACKERS = tuple(
    cfg.paths.episodes_file.relative_to(REPO_ROOT).as_posix()
    for cfg in ChannelRegistry.load_all()
)


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def delivered(day, root=ROOT):
    for cfg in ChannelRegistry.load_all():
        channel = cfg.slug
        slots = tuple(cfg.slots)
        name = cfg.paths.episodes_file.relative_to(REPO_ROOT).as_posix()
        if os.getenv("AI_QUOTA_STORE") == "supabase" and channel != os.getenv("AI_CHANNEL"):
            from core.ci.cloud_state import connection
            record = connection("tiny_genius", True).read("ready-v1-" + channel, optional=True) or {}
            published = record.get("published_slots", {}).get(str(day))
            if not set(slots).issubset(published or []):
                return False
        else:
            rows = read(root / name)["episodes"]
            if not all(
                slot_already_delivered(rows, day, slot)
                for slot in slots
            ):
                return False
    return True


def nightly(runner, target_date=None):
    now = runner.now()
    logical_date = resolve_target_date(target_date, now=now)
    if not in_bonus_window(now) or logical_date != now.date():
        return "Outside 23:00 IST window"
    if not delivered(logical_date):
        return "Waiting for regular uploads"
    if not ready(runner.cfg.slug, logical_date):
        return "Waiting for today's long video checkpoint"
    return publish(runner, runner.load_episodes(), now)


def main():
    from core.runner import BasePipelineRunner, _resolve_plugin_class

    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", required=True)
    parser.add_argument("--date", default=None, help="Optional logical IST date (YYYY-MM-DD)")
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
        print(nightly(runner, target_date=args.date))
    finally:
        runner.close()


if __name__ == "__main__":
    main()
