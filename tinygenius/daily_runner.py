"""Daily 3x/day Kids Educational Shorts & Reels Pipeline Orchestrator (Tiny Genius).

Delegates execution, state persistence, 9:16 video verification, Cloudinary cache
lifecycle, upload pacing, and multi-platform uploads to `core.runner.BasePipelineRunner`
+ `tinygenius.plugin.TinyGeniusPlugin`, while preserving all existing CLI flags
and exported helpers (`load_env`, `check_*_credentials`, `load_episodes_state`, etc.).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
REPO_ROOT = ROOT_DIR.parent
DATA_FILE = ROOT_DIR / "data" / "episodes_status.json"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelRegistry  # noqa: E402
from core.plugins import get_plugin  # noqa: E402
from core.runner import BasePipelineRunner, verify_video_specs as _core_verify_video_specs  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from core.uploaders import MetaChannelUploader, YouTubeChannelUploader  # noqa: E402
from tinygenius.pipeline_logger import (  # noqa: E402
    get_ist_now,
    get_logger,
    list_log_files,
    read_recent_events,
)
from tinygenius.tts_providers import is_free_tier_only, list_provider_status  # noqa: E402

_LOG = logging.getLogger("tinygenius.daily_runner")


def _parse_env_stdlib(env_path: Path) -> None:
    """Zero-dependency .env parser fallback when python-dotenv is absent."""
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and v_quote(val):
            val = val[1:-1]
        elif "#" in val:
            # Strip inline comments on unquoted values (matching python-dotenv)
            val = re.split(r"\s+#", val, maxsplit=1)[0].strip()
        if key:
            os.environ.setdefault(key, val)


def v_quote(val: str) -> bool:
    return val[0] == val[-1] and val[0] in {"'", '"'}


def load_env() -> None:
    env_path = ROOT_DIR / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path)
    except ImportError:
        _parse_env_stdlib(env_path)


def get_tg_runner(
    *,
    min_gap_minutes: int | None = None,
) -> BasePipelineRunner:
    """Build an isolated `BasePipelineRunner` bound to `core/channels/tiny_genius/channel.yaml`."""
    load_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    plugin = get_plugin(cfg.creative_plugin, cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    yt = YouTubeChannelUploader(cfg, lock, repo_root=REPO_ROOT)
    meta = MetaChannelUploader(cfg, lock, repo_root=REPO_ROOT)
    store = ChannelSupabaseStore(cfg)
    runner = BasePipelineRunner(
        cfg,
        plugin,
        yt=yt,
        meta=meta,
        store=store,
        lock=lock,
        registry=registry,
        repo_root=REPO_ROOT,
    )
    if min_gap_minutes is not None:
        runner._min_gap_override = max(0, int(min_gap_minutes))
    return runner


def load_episodes_state(path: Path = DATA_FILE) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"Episode tracker not found at {path}. Generate data/episodes_status.json first."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def save_episodes_state(state: dict[str, Any], path: Path = DATA_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(path)
    try:
        from tinygenius.uploaders.supabase_store import can_write, upsert_episodes, upsert_studio_config

        if can_write():
            upsert_studio_config(state)
            upsert_episodes(state.get("episodes", []))
    except Exception as exc:
        _LOG.warning("Supabase upsert after save_episodes_state failed (local state saved): %s", exc)


def _get_launch_start_date(state: dict[str, Any]) -> dt.date:
    raw = (
        os.getenv("LAUNCH_START_DATE", "")
        or state.get("launch_start_date", "")
        or "2026-12-07"
    ).strip()
    return dt.date.fromisoformat(raw)


def _episode_scheduled_date(ep: dict[str, Any], launch_start: dt.date) -> str:
    if ep.get("scheduled_date"):
        return str(ep["scheduled_date"])
    day_num = max(1, int(ep.get("day", 1)))
    return (launch_start + dt.timedelta(days=day_num - 1)).isoformat()


def _episode_week(ep: dict[str, Any]) -> int:
    if ep.get("week"):
        return int(ep["week"])
    return ((max(1, int(ep.get("day", 1))) - 1) // 7) + 1


def resolve_target_date(
    state: dict[str, Any],
    explicit_date: str | None,
    explicit_day: int | None,
) -> tuple[dt.date, int]:
    launch_start = _get_launch_start_date(state)
    if explicit_date:
        target_d = dt.date.fromisoformat(explicit_date)
        return target_d, (target_d - launch_start).days + 1
    if explicit_day is not None:
        target_d = launch_start + dt.timedelta(days=explicit_day - 1)
        return target_d, explicit_day
    today_ist = get_ist_now().date()
    return today_ist, (today_ist - launch_start).days + 1


def check_youtube_credentials() -> tuple[bool, str]:
    from tinygenius.uploaders.youtube_uploader import check_youtube_config

    rep = check_youtube_config()
    if rep["ready_to_upload"]:
        return True, f"YouTube OAuth ready ({rep['client_type']}, token valid)"
    return False, "; ".join(rep["errors"]) or "YouTube not configured"


def check_instagram_credentials(verify_live: bool = False) -> tuple[bool, str]:
    from tinygenius.uploaders.instagram_uploader import check_instagram_config

    rep = check_instagram_config(verify_live=verify_live)
    if rep["ready_to_upload"]:
        return True, f"Instagram Graph API ready (mode={rep['hosting_mode']})"
    return False, "; ".join(rep["errors"]) or "Instagram not configured"


def check_facebook_credentials() -> tuple[bool, str]:
    from tinygenius.uploaders.facebook_uploader import check_facebook_config

    rep = check_facebook_config(verify_live=True)
    if rep["ready_to_upload"]:
        return True, f"Facebook Page Reels ready ({rep.get('page_name') or rep.get('fb_page_id')})"
    return False, "; ".join(rep["errors"]) or "Facebook not configured"


def verify_video_specs(video_path: Path) -> tuple[bool, str]:
    """Verify 1080x1920 H.264+AAC and 24-90s Tiny Genius Shorts window via `core.runner`."""
    return _core_verify_video_specs(video_path, duration_range=(24.0, 90.0))


def _slot_publish_datetime_ist(
    sched_date: str,
    slot: str,
    ep: dict[str, Any] | None = None,
) -> dt.datetime:
    d = dt.date.fromisoformat(sched_date)
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    if ep and ep.get("publish_time_ist"):
        try:
            hh, mm = str(ep["publish_time_ist"]).split(":")
            return dt.datetime(d.year, d.month, d.day, int(hh), int(mm), 0, tzinfo=ist)
        except Exception:
            pass
    try:
        cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
        slot_1_hm = tuple(int(x) for x in str(cfg.slots["slot_1_0730"].time_ist).split(":"))
    except Exception:
        slot_1_hm = (9, 30)
    slot_map = {
        "morning": slot_1_hm,
        "afternoon": (16, 30),
        "slot_1_0730": slot_1_hm,
        "slot_2_1230": (12, 30),
        "slot_2_1030": (10, 30),
        "slot_3_1330": (13, 30),
        "slot_4_1630": (16, 30),
        "slot_5_1900": (19, 0),
        "slot_6_2100": (21, 0),
    }
    hour, minute = slot_map.get(slot, slot_1_hm)
    return dt.datetime(d.year, d.month, d.day, hour, minute, 0, tzinfo=ist)


def process_slot(
    ep: dict[str, Any],
    dry_run: bool,
    launch_start: dt.date,  # noqa: ARG001 - kept for backward compatibility
    schedule_mode: bool = False,
    ig_schedule_mode: str = "queue",
    force: bool = False,
) -> bool:
    """Process one episode slot via `BasePipelineRunner`. Returns True if state dict was modified."""
    runner = get_tg_runner()
    try:
        return runner.process_episode(
            ep,
            dry_run=dry_run,
            force=force,
            schedule_mode=schedule_mode,
            ig_schedule_mode=ig_schedule_mode,
        )
    finally:
        runner.close()


def print_week_status_table(state: dict[str, Any], target_date: dt.date, target_day: int) -> None:
    episodes = state.get("episodes", [])
    launch_start = _get_launch_start_date(state)
    counts = {"pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
    weeks: dict[int, dict[str, Any]] = {}

    for ep in episodes:
        st = ep.get("status", "pending")
        counts[st] = counts.get(st, 0) + 1
        wk = _episode_week(ep)
        sdate = _episode_scheduled_date(ep, launch_start)
        bucket = weeks.setdefault(
            wk,
            {
                "min_date": sdate,
                "max_date": sdate,
                "pending": 0,
                "generated": 0,
                "scheduled": 0,
                "uploaded": 0,
                "total": 0,
            },
        )
        bucket["min_date"] = min(bucket["min_date"], sdate)
        bucket["max_date"] = max(bucket["max_date"], sdate)
        bucket[st] = bucket.get(st, 0) + 1
        bucket["total"] += 1

    print(
        f"Catalog Summary: {len(episodes)} episodes | daily_quota={state.get('daily_quota', 4)} | "
        f"launch_start={launch_start.isoformat()} | {counts}"
    )
    print(
        f"Target Date: {target_date.isoformat()} (Day {target_day}, Asia/Kolkata) | "
        f"FREE_TIER_ONLY={is_free_tier_only()} | TTS Providers: {list_provider_status()}"
    )
    print("\nWeek-Wise Schedule Summary:")
    print(
        f"{'Week':<6} {'Date Range':<25} {'Total':>5} {'Pending':>8} "
        f"{'Generated':>10} {'Scheduled':>10} {'Uploaded':>9}"
    )
    print("-" * 79)
    for wk in sorted(weeks):
        b = weeks[wk]
        rng = f"{b['min_date']} -> {b['max_date']}"
        print(
            f"W{wk:<5} {rng:<25} {b['total']:>5} {b['pending']:>8} "
            f"{b['generated']:>10} {b['scheduled']:>10} {b['uploaded']:>9}"
        )


def print_logs_view(limit: int = 20) -> None:
    files = list_log_files()
    print("Log Files under tinygenius/logs/:")
    if not files:
        print("  (none yet)")
    else:
        for f in files:
            print(f"  - {f.relative_to(REPO_ROOT).as_posix()} ({f.stat().st_size} bytes)")

    events = read_recent_events(limit=limit)
    print(f"\nRecent Pipeline Events (last {len(events)}):")
    if not events:
        print("  (no JSONL events recorded yet)")
        return
    for ev in events:
        ep_tag = f"Ep {ev['episode_id']} [{ev.get('slot', '-')}]" if ev.get("episode_id") else "global"
        dur_tag = f" ({ev['duration_sec']}s)" if "duration_sec" in ev else ""
        details = f" -> {ev['details']}" if ev.get("details") else ""
        print(f"  {ev.get('timestamp')} | {ev.get('event_type')} | {ep_tag} | {ev.get('status')}{dur_tag}{details}")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run daily 3x/day Kids Educational Shorts & Reels pipeline.")
    parser.add_argument("--ep", type=int, default=None, help="Target a specific episode_id (e.g. 30)")
    parser.add_argument("--force", action="store_true", help="Force regenerate MP4 & overwrite Cloudinary video")
    parser.add_argument("--day", type=int, default=None, help="Target launch day (1-30)")
    parser.add_argument("--date", type=str, default=None, help="Target scheduled date (YYYY-MM-DD)")
    parser.add_argument("--week", type=int, default=None, help="Run all slots for week N (1-5)")
    parser.add_argument("--catch-up", action="store_true", help="Include incomplete episodes scheduled <= target date")
    parser.add_argument("--schedule-days", type=int, default=None, help="Batch-generate and pre-schedule N days ahead (travel mode)")
    parser.add_argument(
        "--ig-schedule-mode",
        choices=["queue", "publish_now", "skip"],
        default="queue",
        help="How to handle Instagram during --schedule-days (IG API has no future publishAt)",
    )
    parser.add_argument(
        "--slot",
        choices=[
            "all",
            "morning",
            "afternoon",
            "slot_1_0730",
            "slot_2_1230",
            "slot_2_1030",
            "slot_3_1330",
            "slot_6_2100",
            "slot_4_1630",
            "slot_5_1900",
        ],
        default="all",
        help="Slot filter",
    )
    parser.add_argument("--dry-run", action="store_true", help="Simulate pipeline without modifying files or uploading")
    parser.add_argument("--live", action="store_true", help="Execute live generation and uploads regardless of DRY_RUN env")
    parser.add_argument("--render-only", action="store_true", help="Render & verify MP4 locally without uploading")
    parser.add_argument("--status", action="store_true", help="Print week-wise catalog status summary and exit")
    parser.add_argument("--logs", action="store_true", help="Print recent pipeline JSONL events and log file paths")
    parser.add_argument(
        "--sync-playlists",
        action="store_true",
        help="Build series playlists catalog and sync YouTube playlists & episode ordering",
    )
    parser.add_argument(
        "--replenish-playlists",
        action="store_true",
        help="Independently check each of the 6 playlists and generate Vol N+1 via Groq gpt-oss-120b when low",
    )
    parser.add_argument(
        "--include-future-today",
        action="store_true",
        help="Include later-today IST slots during --catch-up even before their scheduled hour",
    )
    parser.add_argument(
        "--min-gap-minutes",
        type=int,
        default=None,
        help="Override upload-speed pacing gap in minutes",
    )
    from core.runner import add_long_arguments
    add_long_arguments(parser)
    return parser


def main(argv: list[str] | None = None) -> None:
    load_env()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.logs:
        print_logs_view()
        return

    if args.sync_playlists:
        from tinygenius.uploaders.youtube_playlist_manager import sync_all_playlists

        summary = sync_all_playlists()
        print(f"Synced YouTube Series playlists: {summary}")
        return

    if args.replenish_playlists:
        from tinygenius.uploaders.playlist_replenisher import check_and_replenish_playlists

        rep = check_and_replenish_playlists(
            min_pending=1,
            batch_size=10,
            sync_youtube=True,
            dry_run=args.dry_run,
        )
        print(json.dumps({"replenished": rep}, indent=2))
        return

    if args.dry_run:
        dry_run = True
    elif args.live or args.render_only:
        dry_run = False
    else:
        dry_run = os.getenv("DRY_RUN", "true").strip().lower() in {"1", "true", "yes"}

    if args.long_mode:
        runner = get_tg_runner(min_gap_minutes=args.min_gap_minutes)
        try:
            result = runner.plugin.run_long_step(runner, mode=args.long_mode, ep_id=args.ep,
                dry_run=dry_run,
                render_only=args.render_only, force=args.force, teaser=args.teaser)
            print(runner.redact(json.dumps(result, indent=2, ensure_ascii=False)))
        finally:
            runner.close()
        return

    if os.getenv("CI", "").strip().lower() in {"1", "true", "yes"}:
        try:
            from tinygenius.uploaders.supabase_store import can_write, pull_cloud_state

            if can_write():
                pulled = pull_cloud_state()
                print(f"[supabase] Synced latest cloud state before run: {pulled}")
        except Exception as exc:
            print(f"[supabase] Cloud pre-sync skipped: {exc}")

    runner = get_tg_runner(min_gap_minutes=args.min_gap_minutes)
    try:
        state = runner.load_episodes()
        target_date, target_day = resolve_target_date(state, args.date, args.day)

        runner_logger = get_logger("daily_runner")
        runner_logger.info(
            "Runner start date=%s day=%s week=%s catch_up=%s slot=%s dry_run=%s",
            target_date.isoformat(),
            target_day,
            args.week,
            args.catch_up,
            args.slot,
            dry_run,
        )

        print_week_status_table(state, target_date, target_day)
        if args.status:
            runner.log_event(
                "runner.status",
                status="ok",
                details={"target_date": target_date.isoformat(), "target_day": target_day},
            )
            return

        if args.catch_up:
            result = runner.run_catchup(
                target_date=args.date,
                slot=args.slot,
                dry_run=dry_run,
                render_only=args.render_only,
                force=args.force,
                include_future_today=args.include_future_today,
            )
        else:
            result = runner.run_slot(
                ep_id=args.ep,
                day=args.day,
                date=args.date,
                week=args.week,
                slot=args.slot,
                dry_run=dry_run,
                render_only=args.render_only,
                force=args.force,
                schedule_days=args.schedule_days,
                ig_schedule_mode=args.ig_schedule_mode,
            )

        if result.get("matched", 0) == 0:
            print(
                f"\nNo matching episodes found (date={target_date.isoformat()}, "
                f"day={target_day}, week={args.week}, slot={args.slot})."
            )
            return

        if result.get("modified") and not dry_run:
            # Queue replenishment (1 tech + 1 god + 1 free per day, daily_quota=3) is handled by the plugin's
            # `replenish_queue` hook inside the core script-batch step, not after every run.
            print(f"\nUpdated {DATA_FILE}")
        elif dry_run:
            print("\n[dry-run] Complete. No files or API states were modified.")
    finally:
        runner.close()


if __name__ == "__main__":
    main()
