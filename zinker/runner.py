"""CLI orchestrator and episode renderer for Zinker V2 AI Cinema Shorts.

Delegates pipeline orchestration, N-way channel locking, media verification,
independent YouTube/Instagram/Facebook uploads, Cloudinary caching, and
Supabase state sync to `core.runner.BasePipelineRunner` + `plugins.zinker.ZinkerPlugin`.

Usage:
    python -m zinker.runner --preflight
    python -m zinker.runner --dry-run --ep 23
    python -m zinker.runner --ep 1 --render-only
    python -m zinker.runner --ep 1 --custom-storyline "My friend tries a shortcut..." --render-only
    python -m zinker.runner --ep 1 --live
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.runner import BasePipelineRunner, verify_video_specs as _core_verify_video_specs  # noqa: E402
from core.telemetry import redact_secrets  # noqa: E402
from zinker.config import (  # noqa: E402
    EPISODES_FILE,
    HEIGHT,
    V2_LOGS_DIR,
    WIDTH,
    ensure_v2_dirs,
    get_ist_now,
    get_zinker_setting,
    load_zinker_env,
)
from zinker.plugin import ZinkerPlugin  # noqa: E402

_SECRET_ENV_KEYS = (
    "ZINKER_GROQ_API_KEY",
    "ZINKER_GEMINI_API_KEY",
    "ZINKER_CLOUDFLARE_API_TOKEN",
    "ZINKER_META_ACCESS_TOKEN",
    "ZINKER_CLOUDINARY_URL",
    "ZINKER_SUPABASE_SECRET_KEY",
    "ZINKER_SUPABASE_ADMIN_PASSWORD",
)


def _build_zinker_runner() -> tuple[ChannelConfig, ZinkerPlugin, BasePipelineRunner]:
    """Instantiate isolated `ChannelConfig`, `ZinkerPlugin`, and `BasePipelineRunner`."""
    load_zinker_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = next((c for c in registry if c.slug == "zinker"), None) or ChannelRegistry.load(
        "zinker", repo_root=REPO_ROOT
    )
    if all(c.slug != cfg.slug for c in registry):
        registry.append(cfg)
    plugin = ZinkerPlugin(cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    runner = BasePipelineRunner(cfg, plugin, lock=lock, registry=registry, repo_root=REPO_ROOT)
    return cfg, plugin, runner


def _redact(text: str) -> str:
    secrets = [
        val
        for key in _SECRET_ENV_KEYS
        if len(val := get_zinker_setting(key, "")) >= 6
    ]
    return redact_secrets(text, secrets)


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _redact(super().format(record))


def _get_logger(name: str = "zinker_v2_runner") -> logging.Logger:
    V2_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(f"zinker_v2.{name}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        log_path = V2_LOGS_DIR / f"zinker_v2_{get_ist_now().date().isoformat()}.log"
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(_RedactingFormatter("%(asctime)s | %(levelname)s | %(message)s"))
        logger.addHandler(fh)
    return logger


def _log_event(
    event_type: str,
    status: str,
    episode_id: int | None = None,
    slot: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    V2_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ev = {
        "timestamp": get_ist_now().isoformat(timespec="seconds"),
        "event_type": event_type,
        "episode_id": episode_id,
        "slot": slot,
        "status": status,
        "details": details or {},
    }
    line = _redact(json.dumps(ev, ensure_ascii=False))
    with open(V2_LOGS_DIR / "zinker_v2_events.jsonl", "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def verify_video_specs(video_path: Path) -> tuple[bool, str]:
    """Run ffprobe to verify 1080x1920 H.264+AAC and Shorts duration (10-90s)."""
    return _core_verify_video_specs(video_path, duration_range=(10.0, 90.0))


def render_v2_episode(
    ep: dict[str, Any],
    logger: logging.Logger | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Generate story, AI scene visuals, TTS+Whisper audio, and render 9:16 cinema MP4."""
    ensure_v2_dirs()
    cfg, plugin, _ = _build_zinker_runner()
    if logger is None:
        logger = _get_logger()

    ep_id = int(ep.get("episode_id") or ep.get("id") or 1)
    rendered, creative_ctx = plugin.generate_episode_media(ep, force=True)
    ok, spec_msg = _core_verify_video_specs(rendered, duration_range=cfg.video_duration_range)
    logger.info("V2 Rendered EP%02d -> %s (%s)", ep_id, rendered, spec_msg)
    if not ok:
        raise RuntimeError(f"V2 Rendered EP{ep_id:02d} failed ffprobe check: {spec_msg}")
    return rendered, dict(creative_ctx.get("story") or {})


def process_v2_episode(
    ep: dict[str, Any],
    dry_run: bool = False,
    render_only: bool = False,
    force: bool = False,
) -> bool:
    """Process one Zinker V2 episode via `BasePipelineRunner`. Returns True if modified."""
    _, _, runner = _build_zinker_runner()
    try:
        return runner.process_episode(
            ep,
            dry_run=dry_run,
            render_only=render_only,
            force=force,
        )
    finally:
        runner.close()


def run_preflight() -> int:
    """Validate Zinker V2 catalogs, N-way isolation, AI keys, tools, and locks."""
    ensure_v2_dirs()
    _, _, runner = _build_zinker_runner()
    try:
        rep = runner.run_preflight()
        print(
            f"\nZinker V2 Preflight Summary: "
            f"{rep['passes']} PASS, {rep['warns']} WARN, {rep['fails']} FAIL"
        )
        return 1 if rep["fails"] else 0
    finally:
        runner.close()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Zinker V2 AI Cinema Shorts & Reels CLI runner.")
    parser.add_argument("--preflight", action="store_true", help="Run Zinker V2 data, isolation, AI key, and tool checks")
    parser.add_argument("--auth-check", action="store_true", help="Verify ZINKER_* env & YouTube channel lock")
    parser.add_argument("--dry-run", action="store_true", help="Preview story beats, critic score, and metadata without rendering")
    parser.add_argument("--render-only", action="store_true", help="Render & verify MP4 locally without uploading")
    parser.add_argument("--live", action="store_true", help="Execute live rendering and channel-locked uploads")
    parser.add_argument("--ep", type=int, default=None, help="Target a specific episode_id (e.g., 1)")
    parser.add_argument("--day", type=int, default=None, help="Target schedule day number")
    parser.add_argument("--date", type=str, default=None, help="Target scheduled date (YYYY-MM-DD)")
    parser.add_argument("--week", type=int, default=None, help="Target week number")
    parser.add_argument(
        "--slot",
        choices=["all", "morning_0900", "afternoon_1430", "evening_2000"],
        default="all",
        help="Target slot filter",
    )
    parser.add_argument("--catch-up", action="store_true", help="Process incomplete episodes scheduled <= target date")
    parser.add_argument("--include-future-today", action="store_true", help="Include later-today slots in --catch-up")
    parser.add_argument("--schedule-days", type=int, default=None, help="Batch pre-schedule N days ahead")
    parser.add_argument("--ig-schedule-mode", choices=["queue", "publish_now", "skip"], default="queue")
    parser.add_argument("--min-gap-minutes", type=int, default=None, help="Override upload-speed pacing gap in minutes")
    parser.add_argument("--sync-insights", action="store_true", help="Collect live YT/IG/FB analytics & comments to adapt Content Brain")
    parser.add_argument("--collect-analytics", action="store_true", help="Run BaseAnalyticsCollector telemetry collection")
    parser.add_argument("--sunday-analytics", action="store_true", help="Run weekly Sunday analytics report (insights + engagement + slot recs)")
    parser.add_argument("--prepare-script-batch", action="store_true", help="Pre-script up to --batch-size upcoming pending episodes")
    parser.add_argument("--batch-size", type=int, default=None, help="Max upcoming pending episodes to pre-script (default from channel.yaml)")
    parser.add_argument("--sync-scripts", action="store_true", help="Sync/rebuild Zinker scripts.json from episode state")
    parser.add_argument("--trend-daily", action="store_true", help="Inject live daily trend concept into 1 upcoming pending episode")
    parser.add_argument("--sync-engagement", action="store_true", help="Collect comments, tags, IG DM counts, and FB page insights")
    parser.add_argument("--reply-comments", action="store_true", help="Safely auto-reply to up to 3 unanswered YouTube comments")
    parser.add_argument("--refresh-low-views", action="store_true", help="Preview/refresh low-view YouTube Shorts titles (<=25 views, >=48h)")
    parser.add_argument("--sync-playlists", action="store_true", help="Sync Zinker YouTube playlists")
    parser.add_argument("--status", action="store_true", help="Print Zinker episode catalog summary")
    parser.add_argument("--logs", action="store_true", help="Print recent Zinker log files and JSONL pipeline events")
    parser.add_argument("--force", action="store_true", help="Force re-render even if output MP4 already exists")
    parser.add_argument("--custom-storyline", type=str, default="", help="Override storyline/prompt for the selected episode")
    parser.add_argument("--setting-hint", type=str, default="", help="Optional setting hint for AI scene generation")
    parser.add_argument("--long-step", action="store_true", help="Advance or run one N-day Zinker long-episode step (prep batch -> render -> publish)")
    parser.add_argument("--long-prep", action="store_true", help="Run 1 UTC-day prep batch for Zinker long episode (topic/script + staged 16:9 art)")
    parser.add_argument("--long-publish", action="store_true", help="Render + upload ready Zinker long episode (YT 16:9 + IG Reels <175s 9:16 + FB)")
    parser.add_argument("--long-status", action="store_true", help="Print Zinker long-episode queue and Cloudflare/YouTube quota summary")
    return parser


def main(argv: list[str] | None = None) -> None:
    load_zinker_env()
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.preflight:
        sys.exit(run_preflight())

    cfg, plugin, runner = _build_zinker_runner()
    try:
        if args.min_gap_minutes is not None:
            runner._min_gap_override = max(0, int(args.min_gap_minutes))

        if args.auth_check:
            report = runner.lock.run_auth_check(verify_live=True)
            print(runner.redact(json.dumps(report, indent=2, ensure_ascii=False)))
            sys.exit(2 if report.get("collision_detected") else 0)

        if args.logs:
            logs_dir = cfg.paths.logs_dir
            print(f"Log Files under {logs_dir.relative_to(REPO_ROOT).as_posix()}:")
            log_files = sorted(logs_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) if logs_dir.is_dir() else []
            if not log_files:
                print("  (none yet)")
            else:
                for lf in log_files[:15]:
                    print(f"  - {lf.relative_to(REPO_ROOT).as_posix()} ({lf.stat().st_size} bytes)")
            events: list[dict[str, Any]] = []
            for ev_name in (f"{cfg.slug}_events.jsonl", "zinker_v2_events.jsonl", "zinker_events.jsonl"):
                ev_path = logs_dir / ev_name
                if ev_path.is_file():
                    for raw in ev_path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]:
                        try:
                            obj = json.loads(raw)
                            if isinstance(obj, dict):
                                events.append(obj)
                        except Exception:
                            continue
            events.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)
            recent = events[:20]
            print(f"\nRecent Pipeline Events (last {len(recent)}):")
            if not recent:
                print("  (no JSONL events recorded yet)")
            else:
                for ev in recent:
                    ep_tag = f"Ep {ev['episode_id']} [{ev.get('slot', '-')}]" if ev.get("episode_id") else "global"
                    print(runner.redact(f"  {ev.get('timestamp', '')} | {ev.get('event_type', '')} | {ep_tag} | {ev.get('status', '')}"))
            return

        if args.sync_playlists:
            state = runner.load_episodes()
            res = runner.yt.sync_playlists(state.get("episodes") or [], logger=runner._get_logger())
            runner._persist_synced_playlists(res.get("playlists") or [])
            runner.save_episodes(state)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return

        if args.sync_insights:
            res = plugin.sync_insights(verify_live=not args.dry_run)
            print(
                json.dumps(
                    {
                        "updated_at": res.get("updated_at"),
                        "youtube_videos": (res.get("youtube") or {}).get("videos_count", 0),
                        "ig_media": (res.get("instagram") or {}).get("media_count", 0),
                        "fb_videos": (res.get("facebook") or {}).get("videos_count", 0),
                        "comments_collected": len(res.get("recent_comments") or []),
                        "top_performing_track": res.get("top_performing_track"),
                        "dynamic_guidance": res.get("dynamic_guidance"),
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return

        if args.collect_analytics:
            from core.telemetry import BaseAnalyticsCollector

            collector = BaseAnalyticsCollector(cfg, plugin, store=runner.store)
            res = collector.collect(dry_run=bool(args.dry_run))
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.sunday_analytics:
            res = runner.run_sunday_analytics(dry_run=bool(args.dry_run))
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.prepare_script_batch:
            default_batch = int(cfg.extra.get("script_batch_size", 2) or 2)
            batch_sz = args.batch_size if args.batch_size is not None else default_batch
            res = runner.prepare_script_batch(batch_size=batch_sz, dry_run=bool(args.dry_run))
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.sync_scripts:
            from core.scripts_store import sync_scripts_file

            state = runner.load_episodes()
            out_path = sync_scripts_file(cfg, state)
            print(
                json.dumps(
                    {
                        "channel": cfg.slug,
                        "mode": "sync_scripts",
                        "scripts_file": str(out_path),
                        "total": len(state.get("episodes") or []),
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return

        if args.trend_daily:
            res = runner.run_trend_daily(dry_run=bool(args.dry_run))
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.sync_engagement:
            from core.engagement import ChannelEngagementManager

            eng = ChannelEngagementManager(
                cfg,
                plugin,
                lock=runner.lock,
                yt=runner.yt,
                meta=runner.meta,
                repo_root=REPO_ROOT,
            )
            res = eng.sync_engagement(dry_run=bool(args.dry_run))
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.reply_comments:
            from core.engagement import ChannelEngagementManager

            eng = ChannelEngagementManager(
                cfg,
                plugin,
                lock=runner.lock,
                yt=runner.yt,
                meta=runner.meta,
                repo_root=REPO_ROOT,
            )
            res = eng.reply_to_new_comments(dry_run=not args.live)
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.refresh_low_views:
            from core.engagement import ChannelEngagementManager

            state = runner.load_episodes()
            eng = ChannelEngagementManager(
                cfg,
                plugin,
                lock=runner.lock,
                yt=runner.yt,
                meta=runner.meta,
                repo_root=REPO_ROOT,
            )
            res = eng.refresh_low_view_titles(
                state.get("episodes") or [],
                dry_run=not args.live,
            )
            if res.get("updated_count", 0) > 0:
                runner.save_episodes(state)
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.status:
            runner.print_status()
            return

        if args.long_status:
            from zinker.long_runner import print_long_status

            print_long_status(runner)
            return

        if args.long_step:
            from zinker.long_runner import run_long_step

            if args.dry_run:
                step_dry = True
            elif args.live or args.render_only:
                step_dry = False
            else:
                step_dry = cfg.setting("DRY_RUN", "true").lower() in {"1", "true", "yes"}
            res = run_long_step(
                runner,
                ep_id=args.ep,
                dry_run=step_dry,
                render_only=bool(args.render_only),
                force=bool(args.force),
            )
            if not args.dry_run:
                from core.ci.dispatch import long_result
                long_result(res)
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.long_prep:
            from zinker.long_runner import run_long_prep

            res = run_long_prep(
                runner,
                ep_id=args.ep,
                dry_run=bool(args.dry_run),
                allow_network=not bool(args.dry_run),
                force=bool(args.force),
            )
            if not args.dry_run:
                from core.ci.dispatch import long_result
                long_result(res)
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.long_publish:
            from zinker.long_runner import run_long_publish

            res = run_long_publish(
                runner,
                ep_id=args.ep,
                dry_run=bool(args.dry_run),
                render_only=bool(args.render_only),
                force=bool(args.force),
            )
            if not args.dry_run:
                from core.ci.dispatch import long_result
                long_result(res)
            print(runner.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return

        if args.dry_run:
            dry_run = True
        elif args.live or args.render_only:
            dry_run = False
        else:
            dry_run = cfg.setting("DRY_RUN", "true").lower() in {"1", "true", "yes"}

        has_custom = bool(args.custom_storyline.strip() or args.setting_hint.strip())
        if has_custom:
            state = runner.load_episodes()
            episodes = state.get("episodes") or []
            selected = [
                ep
                for ep in episodes
                if (args.ep is None or int(ep.get("episode_id", 0)) == args.ep)
                and (args.slot == "all" or ep.get("slot") == args.slot)
            ][:1]
            if not selected and episodes:
                selected = [episodes[0]]
            # Auto-sync live analytics & comments only when episodes are selected
            if not dry_run and not args.render_only and selected:
                try:
                    plugin.sync_insights(verify_live=True)
                except Exception as ins_exc:
                    runner._get_logger().warning("Non-fatal Zinker insights sync skipped: %s", ins_exc)
            custom_modified = False
            try:
                for ep in selected:
                    ep_before = copy.deepcopy(ep)
                    target_ep = copy.deepcopy(ep) if (dry_run or args.render_only) else ep
                    if args.custom_storyline.strip():
                        target_ep["custom_storyline"] = args.custom_storyline.strip()
                    if args.setting_hint.strip():
                        target_ep["setting_hint"] = args.setting_hint.strip()
                    changed = runner.process_episode(
                        target_ep,
                        dry_run=dry_run,
                        render_only=args.render_only,
                        force=True,
                    )
                    if changed or (not dry_run and not args.render_only and target_ep != ep_before):
                        custom_modified = True
            finally:
                if not dry_run and not args.render_only and (custom_modified or any(
                    ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url")
                    for ep in selected
                )):
                    runner.save_episodes(state)
            if dry_run:
                print("\n[dry-run] Complete. No files or remote APIs were modified.")
            elif custom_modified and not args.render_only:
                print(f"\nUpdated {EPISODES_FILE.relative_to(REPO_ROOT).as_posix()}")
            return

        if args.catch_up:
            summary = runner.run_catchup(
                target_date=args.date,
                slot=args.slot,
                dry_run=dry_run,
                render_only=args.render_only,
                force=args.force,
                include_future_today=bool(args.include_future_today),
            )
        else:
            summary = runner.run_slot(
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

        if not dry_run and not args.render_only and summary.get("matched", 0) > 0:
            try:
                plugin.sync_insights(verify_live=True)
            except Exception as ins_exc:
                runner._get_logger().warning("Non-fatal Zinker insights sync skipped: %s", ins_exc)

        if dry_run and summary.get("matched", 0) == 0 and args.ep is None and args.day is None:
            state = runner.load_episodes(allow_missing=True)
            eps = state.get("episodes") or []
            if eps:
                print("[dry-run] No episodes matched target date/slot; previewing EP01.")
                runner.process_episode(eps[0], dry_run=True, render_only=args.render_only, force=False)

        if dry_run:
            print("\n[dry-run] Complete. No files or remote APIs were modified.")
        elif summary.get("modified"):
            print(f"\nUpdated {EPISODES_FILE.relative_to(REPO_ROOT).as_posix()}")
    finally:
        runner.close()


__all__ = [
    "HEIGHT",
    "WIDTH",
    "_get_logger",
    "_log_event",
    "_redact",
    "build_arg_parser",
    "main",
    "process_v2_episode",
    "render_v2_episode",
    "run_preflight",
    "verify_video_specs",
]

if __name__ == "__main__":
    main()
