"""One optional non-serial Short per channel, after regular publishing."""

import datetime as dt
import hashlib
import time

from core import topics
from core.shared import ai_quota as quota
from core.shared.cloudflare_ledger import CloudflareNeuronLedger

SLOT = "bonus_2300"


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


def prepare(runner, rows, now):
    cfg = runner.cfg
    day = now.date()
    number = (day - dt.date.fromisoformat(cfg.launch_start_date)).days + 1
    eid = max((int(row["episode_id"]) for row in rows), default=0) + 1
    original = dict(episode_id=eid, scheduled_date=day.isoformat(), slot=SLOT,
                    publish_time_ist="23:00", day=number, week=(number - 1) // 7 + 1,
                    status="pending")
    if cfg.slug == topics.TINY:
        original["sequence_no"] = eid
        categories = ("math", "space", "inventions")
    else:
        original.update(episode_code=f"ZK-{eid:03}", rank=eid, engine="zinker_v2")
        categories = ("everyday", "school", "friends")
    used = {topics.key(row.get("title", "")) for row in rows}
    used.update(topics.key((row.get("topic_reference") or {}).get("title", "")) for row in rows)
    for offset in range(len(categories)):
        category = categories[(day.toordinal() + offset) % len(categories)]
        candidates = topics.fetch(category, used, day)
        if not candidates:
            continue
        topic = max(candidates, key=lambda item: item["score"])
        ep = topics.write_story(cfg, original, topic, topics.LLMClient(cfg.get_llm_config()))
        if topics.key(ep["title"]) not in used:
            return ep
        break
    return None


def publish(runner, state, now):
    rows = state["episodes"]
    today = now.date().isoformat()
    if any(e.get("slot") == SLOT and e.get("scheduled_date") == today for e in rows):
        return "Bonus already allocated"
    eid = max((int(e["episode_id"]) for e in rows), default=0) + 1
    runner._seed_last_upload_from_episodes(rows, eid, state=state)
    if runner._last_upload_at and now - runner._last_upload_at < dt.timedelta(minutes=15):
        return "Recent upload"
    if not budget(runner, 8):
        return "No spare quota"
    ep = prepare(runner, rows, now)
    if not ep:
        return "No unique bonus topic"
    scenes = ep.get("script_override") or (ep.get("story_override") or {}).get("scenes")
    stamp = runner.now()
    if (stamp.date() != now.date() or stamp.hour != 23 or stamp.minute >= 40
            or not scenes or not budget(runner, len(scenes))):
        return "Insufficient remaining time or neurons"
    rows.append(ep)
    runner.save_episodes(state)
    runner._min_gap_override = 15
    runner._process_episodes_safely(
        state, [ep], dry_run=False, render_only=False, force=False, schedule_mode=False
    )
    if not ep.get("youtube_url") or not (ep.get("ig_media_id") or ep.get("instagram_url")):
        raise RuntimeError("Incomplete bonus delivery. Saved for recovery.")
    return f"Bonus {eid} uploaded"
