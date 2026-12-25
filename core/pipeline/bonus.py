"""One optional non-serial Short per channel, after regular publishing."""

import datetime as dt
from pathlib import Path

from core import topics
from core.ci.long_priority import in_bonus_window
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
    try:
        return quota.image_capacity(cfg, local, work="short", minimum_cost=240) >= scenes
    except Exception as exc:
        print("::warning::Bonus quota unavailable", type(exc).__name__)
        return False


def prepare(runner, rows, now, *, state=None):
    cfg = runner.cfg
    day = now.date()
    number = (day - topics.resolve_launch_start_date(cfg, state)).days + 1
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
        continue
    return None


def _has_local_video(runner, ep):
    candidates = []
    raw_path = ep.get("video_path")
    if raw_path:
        path = Path(str(raw_path))
        candidates.append(path)
        repo_root = getattr(runner, "repo_root", None)
        if not path.is_absolute() and isinstance(repo_root, (str, Path)):
            candidates.append(Path(repo_root) / path)
    plugin = getattr(runner, "plugin", None)
    resolver = getattr(plugin, "resolve_media_path", None)
    if callable(resolver):
        resolved = resolver(ep)
        if isinstance(resolved, (str, Path)):
            candidates.append(Path(resolved))
    default_fn = getattr(runner, "_default_local_video_target", None)
    if callable(default_fn):
        default_path = default_fn(ep)
        if isinstance(default_path, (str, Path)):
            candidates.append(Path(default_path))
    return any(path.is_file() for path in candidates)


def publish(runner, state, now):
    rows = state["episodes"]
    today = now.date().isoformat()
    existing = [e for e in rows if e.get("slot") == SLOT and e.get("scheduled_date") == today]
    resuming = None
    if existing:
        complete = any(
            e.get("youtube_url") and (e.get("ig_media_id") or e.get("instagram_url"))
            for e in existing
        )
        if complete or all(e.get("quarantined") for e in existing):
            return "Bonus already allocated"
        resuming = next((e for e in existing if not e.get("quarantined")), None)
        if resuming is None:
            return "Bonus already allocated"
    eid = (
        int(resuming["episode_id"])
        if resuming is not None
        else max((int(e["episode_id"]) for e in rows), default=0) + 1
    )
    runner._seed_last_upload_from_episodes(rows, eid, state=state)
    if runner._last_upload_at and now - runner._last_upload_at < dt.timedelta(minutes=15):
        return "Recent upload"
    if resuming is not None:
        ep = resuming
        scenes = ep.get("script_override") or (ep.get("story_override") or {}).get("scenes")
        status = str(ep.get("status") or "pending").strip().lower()
        has_remote_video = bool(str(ep.get("storage_video_url") or "").strip())
        needs_render = status == "pending" or (
            not has_remote_video and not _has_local_video(runner, ep)
        )
        needs_yt = not ep.get("youtube_url")
        if needs_render:
            if not scenes or not budget(runner, len(scenes)):
                return "No spare quota" if scenes else "Insufficient remaining time or neurons"
        elif needs_yt and (
            not runner.quota.can_upload()
            or not runner.quota.can_spend(runner._yt_upload_need_units())
        ):
            return "No spare quota"
        stamp = runner.now()
        if stamp.date() != now.date() or not in_bonus_window(stamp):
            return "Insufficient remaining time or neurons"
    else:
        if not budget(runner, 8):
            return "No spare quota"
        ep = prepare(runner, rows, now, state=state)
        if not ep:
            return "No unique bonus topic"
        scenes = ep.get("script_override") or (ep.get("story_override") or {}).get("scenes")
        stamp = runner.now()
        if (stamp.date() != now.date() or not in_bonus_window(stamp)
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
