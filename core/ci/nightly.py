"""Refill first. Spend only surplus capacity on one ranked bonus per channel."""

import argparse
import datetime as dt
import hashlib
import json
import os
import time

from core.ci.publication_status import receipts_today
from core.shared import ai_quota as quota
from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.quota_store import ROOT
from script_creator import reserve, runner as creator

SLOT = "bonus_2300"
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
            if record.get("counts", {}).get(str(day), 0) < (4 if channel == "tiny_genius" else 3):
                return False
            continue
        rows = read(root / name)["episodes"]
        if receipts_today([e for e in rows if e.get("slot") != SLOT], day) < (4 if name.startswith("tinygenius/") else 3):
            return False
    return True


def budget(runner, scenes):
    cfg = runner.cfg
    account = cfg.setting("CLOUDFLARE_ACCOUNT_ID")
    if not account or not cfg.setting("CLOUDFLARE_API_TOKEN"):
        return False
    if not runner.quota.can_upload() or not runner.quota.can_spend(
        runner._yt_upload_need_units()
    ):
        return False
    local = CloudflareNeuronLedger(
        cfg.paths.data_dir / "cloudflare_ledger.json",
        cfg.quotas.cloudflare_neurons_day,
        neurons_per_image=cfg.quotas.cloudflare_neurons_per_image,
    )
    if local.remaining_images() < scenes:
        return False
    row = dict(
        provider="cloudflare",
        channel=cfg.slug,
        work="short",
        pool="cloudflare:" + hashlib.sha256(account.encode()).hexdigest()[:20],
        units=scenes * max(240, cfg.quotas.cloudflare_neurons_per_image),
        calls=scenes,
    )

    def check(state):
        # admit appends on success. This is only a forecast, each real request reserves separately.
        result, _ = quota.admit(
            dict(state), row, quota.limits("cloudflare", ""), time.time()
        )
        return result[0] == "ok", False

    try:
        return quota.transaction(check)
    except Exception as exc:
        print("::warning::Bonus quota unavailable", type(exc).__name__)
        return False


def nightly(runner):
    now = runner.now()
    if now.hour != 23:
        return "Outside 23:00 IST window"
    day = now.date()
    today = day.isoformat()
    cfg = runner.cfg
    state = runner.load_episodes()
    rows = state["episodes"]
    creator.run(runner, live=True, stock_only=True, state=state)
    path = cfg.paths.data_dir / "creator_daily.json"
    if not path.exists() or len(read(path)["fifo"]) < reserve.CAPACITY:
        raise RuntimeError("Backup refill incomplete, bonus disabled")
    if any(e.get("slot") == SLOT and e.get("scheduled_date") == today for e in rows):
        return "Bonus already allocated"
    if not delivered(day) or now.minute >= 40:
        return "Waiting for regular uploads or too late for a bonus"
    eid = max(int(e["episode_id"]) for e in rows) + 1
    runner._seed_last_upload_from_episodes(rows, eid, state=state)
    if runner._last_upload_at and now - runner._last_upload_at < dt.timedelta(
        minutes=15
    ):
        return "Recent upload"
    if not budget(runner, 7 if cfg.slug == creator.TINY else 6):
        return "No spare quota"
    creator.run(
        runner,
        live=True,
        stock_only=True,
        state=state,
        stock_target=reserve.CAPACITY + 1,
    )
    journal = read(path)
    fifo = journal["fifo"]
    if len(fifo) <= reserve.CAPACITY:
        return "No surplus reviewed script"
    # Ties go to the oldest story. Preserve relative FIFO order for regular slots.
    try:
        candidates = sorted(fifo, key=lambda r: -r["data"]["meta"]["score"])
        item = next(
            (
                r
                for r in candidates
                if budget(runner, len(r["data"]["story"]["scenes"]))
            ),
            None,
        )
        if (
            not item
            or runner.now().strftime("%Y-%m-%d %H") != today + " 23"
            or runner.now().minute >= 40
        ):
            return "Insufficient remaining time or neurons"
        n = (day - dt.date.fromisoformat(cfg.launch_start_date)).days + 1
        original = dict(
            episode_id=eid,
            scheduled_date=today,
            slot=SLOT,
            publish_time_ist="23:00",
            day=n,
            week=(n - 1) // 7 + 1,
            status="pending",
            topic_source="script_creator",
        )
        if cfg.slug == creator.TINY:
            original.update(sequence_no=eid)
        else:
            original.update(episode_code=f"ZK-{eid:03}", rank=eid, engine="zinker_v2")
        ep = creator.from_reserve(
            runner,
            original,
            item,
            read(cfg.paths.playlists_file)["playlists"],
            today,
            lambda _: 0,
        )
        reserve.remember(journal, cfg.slug, ep)
        rows.append(ep)
        runner.save_episodes(state)
        fifo.remove(item)
    finally:
        # Retain an unused generated alternate for the next refill.
        journal["alternates"] = fifo[reserve.CAPACITY :]
        del fifo[reserve.CAPACITY :]
        creator.atomic_write_json(path, journal)
    runner._min_gap_override = 15
    runner._process_episodes_safely(
        state, [ep], dry_run=False, render_only=False, force=False, schedule_mode=False
    )
    if not ep.get("youtube_url"):
        raise RuntimeError("Bonus has no YouTube receipt. Saved for manual recovery.")
    return f"Bonus {eid} uploaded, critic score {ep['critic_score']}"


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
