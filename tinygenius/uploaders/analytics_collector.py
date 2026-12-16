"""Tiny Genius closed-loop analytics collector (YouTube + Meta IG/FB -> Supabase + Content Brain).

Delegates platform data fetching, episode matching, and Supabase persistence to
`core.telemetry.BaseAnalyticsCollector` + `tinygenius.plugin.TinyGeniusPlugin`,
while preserving Tiny Genius Content Brain auto-tuning (Mascot OFF Series 1-3,
ON Series 4-6) and all existing exported functions & CLI flags.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.shared.youtube_core import YT_API_BASE  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from core.telemetry import (  # noqa: E402
    GRAPH_API_BASE,
    YT_ANALYTICS_URL,
    BaseAnalyticsCollector,
    _clamp_avg_view_pct,
    _extract_yt_id as extract_youtube_video_id,
    _load_json_safe,
    _normalize_title_key,
    _save_json_atomic,
)
from tinygenius.content_brain import (  # noqa: E402
    BRAIN_PATH,
    EPISODES_PATH,
    classify_hook_framework,
    load_brain,
    resolve_series_key,
    tune_brain_from_analytics,
)
from tinygenius.daily_runner import load_env  # noqa: E402
from tinygenius.pipeline_logger import get_ist_now, log_event  # noqa: E402
from tinygenius.plugin import TinyGeniusPlugin  # noqa: E402

INSIGHTS_HISTORY_PATH = ROOT_DIR / "data" / "insights_history.json"
VALID_PLATFORMS = ("youtube", "instagram", "facebook")


def _get_collector(
    *,
    episodes_path: Path = EPISODES_PATH,
    insights_path: Path = INSIGHTS_HISTORY_PATH,
    brain_path: Path = BRAIN_PATH,
) -> tuple[ChannelConfig, TinyGeniusPlugin, ChannelSupabaseStore, BaseAnalyticsCollector]:
    load_env()
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    if (
        episodes_path != cfg.paths.episodes_file
        or insights_path != cfg.paths.insights_history_file
        or brain_path != cfg.paths.content_brain_file
    ):
        custom_paths = replace(
            cfg.paths,
            episodes_file=Path(episodes_path),
            insights_history_file=Path(insights_path),
            content_brain_file=Path(brain_path),
        )
        cfg = replace(cfg, paths=custom_paths)
    plugin = TinyGeniusPlugin(cfg)
    store = ChannelSupabaseStore(cfg)
    collector = BaseAnalyticsCollector(cfg, plugin, store)
    return cfg, plugin, store, collector


def collect_youtube_stats(
    max_videos: int = 30,
    max_comment_videos: int = 12,
    include_yt_analytics: bool = True,
) -> dict[str, Any]:
    """Pull Tiny Genius YouTube Shorts stats & comments within free 10k/day quota."""
    _, _, _, collector = _get_collector()
    return collector.collect_youtube_stats(
        max_videos=max_videos,
        max_comment_videos=max_comment_videos,
        include_yt_analytics=include_yt_analytics,
    )


def collect_meta_stats(
    max_media: int = 20,
    max_comment_media: int = 10,
) -> dict[str, Any]:
    """Pull Tiny Genius Instagram Reels & Facebook Page Reels insights within free Graph API quotas."""
    _, _, _, collector = _get_collector()
    return collector.collect_meta_stats(
        max_media=max_media,
        max_comment_media=max_comment_media,
    )


def match_episodes_and_build_rows(
    episodes: list[dict[str, Any]],
    yt_data: dict[str, Any],
    meta_data: dict[str, Any],
    fetched_at: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Match remote YT/IG/FB items to local `episodes` and build deduplicated `episode_analytics` rows."""
    cfg, _, _, collector = _get_collector()
    res = collector.match_and_aggregate(episodes, yt_data, meta_data, fetched_at=fetched_at)
    brain = load_brain(cfg.paths.content_brain_file)
    track_perf = res.get("track_performance") or {}
    series_stats: dict[str, dict[str, Any]] = {}
    for sk in (brain.get("series_directives") or {}).keys():
        b = track_perf.get(sk) or {}
        series_stats[sk] = {
            "videos": int(b.get("videos") or 0),
            "reach_views": int(b.get("views") or 0),
            "likes": int(b.get("likes") or 0),
            "comments": int(b.get("comments") or 0),
            "shares": int(b.get("shares") or 0),
            "saved": int(b.get("saved") or 0),
            "score": float(b.get("score") or 0.0),
            "avg_score": float(b.get("avg_score") or 0.0),
        }
    return res["rows"], series_stats


def upsert_episode_analytics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Upsert deduplicated `episode_analytics` rows into Tiny Genius Supabase."""
    _, _, store, _ = _get_collector()
    return store.upsert_analytics(rows)


def collect_and_sync_analytics(
    *,
    dry_run: bool = False,
    sync_supabase: bool = True,
    tune_brain: bool = True,
    max_videos: int = 30,
    episodes_path: Path = EPISODES_PATH,
    insights_path: Path = INSIGHTS_HISTORY_PATH,
    brain_path: Path = BRAIN_PATH,
) -> dict[str, Any]:
    """Run Tiny Genius closed-loop analytics collection, Supabase upsert, and Content Brain tuning."""
    _, _, store, collector = _get_collector(
        episodes_path=episodes_path,
        insights_path=insights_path,
        brain_path=brain_path,
    )
    now_iso = get_ist_now().isoformat(timespec="seconds")

    yt_data = collector.collect_youtube_stats(max_videos=max_videos)
    meta_data = collector.collect_meta_stats(max_media=min(25, max_videos))

    ep_state = _load_json_safe(episodes_path, {"episodes": []})
    episodes: list[dict[str, Any]] = ep_state.get("episodes") or []

    analytics_rows, series_stats = match_episodes_and_build_rows(
        episodes, yt_data, meta_data, fetched_at=now_iso
    )

    brain = load_brain(brain_path)
    ranked_series = sorted(
        series_stats.items(),
        key=lambda kv: (kv[1]["avg_score"], kv[1]["reach_views"], kv[1]["likes"]),
        reverse=True,
    )
    top_series = (
        ranked_series[0][0]
        if ranked_series and (ranked_series[0][1]["score"] > 0 or ranked_series[0][1]["videos"] > 0)
        else "space_cosmos"
    )

    all_comments = (yt_data.get("comments") or []) + (meta_data.get("comments") or [])
    all_comments.sort(key=lambda c: int(c.get("likes") or 0), reverse=True)

    prev_ins = _load_json_safe(insights_path, {})
    comment_themes = prev_ins.get("comment_themes") or [
        "Kids love bright visuals that show the story's wonder in the first 2 seconds.",
        "Parents appreciate clear, age-appropriate explanations that spark curiosity.",
        "Viewers engage most with quick trivia questions and loopable endings.",
    ]

    ep_by_id = {int(e["episode_id"]): e for e in episodes if e.get("episode_id") is not None}
    enriched_rows = []
    for row in analytics_rows:
        ep = ep_by_id.get(row["episode_id"], {})
        enriched_rows.append(
            {
                **row,
                "series_key": resolve_series_key(ep, brain),
                "hook_framework": classify_hook_framework(ep, brain),
            }
        )

    tuned = tune_brain_from_analytics(
        enriched_rows,
        episodes=episodes,
        brain=brain,
        save=False,
        path=brain_path,
    )
    top_hook = tuned["hook_ranking"][0]["key"] if tuned["hook_ranking"] else "curiosity_gap"
    dynamic_guidance = (
        f"Lead with '{top_hook}' curiosity hooks on '{top_series}' and sister tracks; "
        "keep Series 1-3 strictly Mascot OFF storybook art and Series 4-6 Mascot ON explainers."
    )
    recommended_pattern = (
        tuned["promoted_patterns"][0]
        if tuned["promoted_patterns"]
        else str((brain.get("winning_patterns") or [""])[0])
    )

    insights_summary = {
        "last_synced_at": now_iso,
        "total_remote_videos": (
            len(yt_data.get("videos") or [])
            + len(meta_data.get("ig_media") or [])
            + len(meta_data.get("fb_videos") or [])
        ),
        "total_comments_collected": len(all_comments),
        "top_performing_series": top_series,
        "top_performing_hook": top_hook,
        "series_performance": series_stats,
        "hook_ranking": tuned["hook_ranking"],
        "comment_themes": comment_themes[:5],
        "dynamic_guidance": dynamic_guidance,
        "suggested_future_hooks": prev_ins.get("suggested_future_hooks") or [],
    }

    supa_res: dict[str, Any] = {"ok": False, "skipped": True, "reason": "dry_run", "upserted": 0}
    if not dry_run and sync_supabase:
        supa_res = store.upsert_analytics(analytics_rows)

    brain_saved = False
    if not dry_run and tune_brain:
        tuned = tune_brain_from_analytics(
            enriched_rows,
            episodes=episodes,
            brain=brain,
            insights_summary=insights_summary,
            save=True,
            path=brain_path,
        )
        brain_saved = True

    insights_payload = {
        "updated_at": now_iso,
        "youtube": {
            "ok": yt_data["ok"],
            "channel": yt_data.get("channel", {}),
            "videos_count": len(yt_data.get("videos") or []),
            "videos": yt_data.get("videos") or [],
            "errors": yt_data.get("errors") or [],
            "notes": yt_data.get("notes") or [],
        },
        "instagram": {
            "ok": meta_data["ig_ok"],
            "media_count": len(meta_data.get("ig_media") or []),
            "media": meta_data.get("ig_media") or [],
        },
        "facebook": {
            "ok": meta_data["fb_ok"],
            "videos_count": len(meta_data.get("fb_videos") or []),
            "videos": meta_data.get("fb_videos") or [],
        },
        "recent_comments": all_comments[:40],
        "series_performance": series_stats,
        "hook_ranking": tuned["hook_ranking"],
        "series_ranking": tuned["series_ranking"],
        "top_performing_series": top_series,
        "top_performing_hook": top_hook,
        "comment_themes": comment_themes,
        "dynamic_guidance": dynamic_guidance,
        "suggested_future_hooks": prev_ins.get("suggested_future_hooks") or [],
        "recommended_winning_pattern": recommended_pattern,
        "meta_errors": meta_data.get("errors") or [],
        "supabase_sync": supa_res,
        "brain_tuned": brain_saved,
    }

    if not dry_run:
        # Preserve the `brain_tuning` sidecar written by `tune_brain_from_analytics(..., save=True)`
        existing_tuning = (
            (_load_json_safe(insights_path) or {}).get("brain_tuning")
            if insights_path.is_file()
            else prev_ins.get("brain_tuning")
        )
        tuned_brain = tuned.get("brain") or {}
        if brain_saved and isinstance(tuned_brain.get("analytics_tuning"), dict):
            insights_payload["brain_tuning"] = {
                "analytics_tuning": tuned_brain["analytics_tuning"],
                "insights_summary": tuned_brain.get("insights_summary") or {},
            }
        elif isinstance(existing_tuning, dict):
            insights_payload["brain_tuning"] = existing_tuning

        _save_json_atomic(insights_path, insights_payload)
        log_event(
            "analytics.collect",
            status="ok" if yt_data["ok"] or meta_data["ok"] else "partial",
            details={
                "rows": len(analytics_rows),
                "supabase_upserted": supa_res.get("upserted", 0),
                "top_series": top_series,
                "top_hook": top_hook,
            },
        )
        if store.can_write():
            store.record_run(
                "analytics.collect",
                status="ok" if yt_data["ok"] or meta_data["ok"] else "partial",
                details={
                    "rows": len(analytics_rows),
                    "supabase_upserted": supa_res.get("upserted", 0),
                    "top_series": top_series,
                    "top_hook": top_hook,
                },
            )

    return {
        "updated_at": now_iso,
        "dry_run": dry_run,
        "matched_rows": len(analytics_rows),
        "youtube_videos": len(yt_data.get("videos") or []),
        "ig_media": len(meta_data.get("ig_media") or []),
        "fb_videos": len(meta_data.get("fb_videos") or []),
        "top_performing_series": top_series,
        "top_performing_hook": top_hook,
        "promoted_patterns": tuned["promoted_patterns"],
        "supabase_sync": supa_res,
        "brain_tuned": brain_saved,
        "errors": (yt_data.get("errors") or []) + (meta_data.get("errors") or []),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius YouTube & Meta Analytics Collector")
    parser.add_argument("--collect", action="store_true", help="Collect YT/IG/FB stats, upsert Supabase, tune Content Brain")
    parser.add_argument("--dry-run", action="store_true", help="Run collection and ranking without writing files or Supabase")
    parser.add_argument("--skip-supabase", action="store_true", help="Skip Supabase episode_analytics upsert")
    parser.add_argument("--skip-brain", action="store_true", help="Skip updating tinygenius/data/content_brain.json")
    parser.add_argument("--max-videos", type=int, default=30, help="Max remote videos to fetch per platform (default: 30)")
    args = parser.parse_args()

    if not args.collect and not args.dry_run:
        args.collect = True

    res = collect_and_sync_analytics(
        dry_run=args.dry_run,
        sync_supabase=not args.skip_supabase,
        tune_brain=not args.skip_brain,
        max_videos=args.max_videos,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))


__all__ = [
    "GRAPH_API_BASE",
    "INSIGHTS_HISTORY_PATH",
    "VALID_PLATFORMS",
    "YT_ANALYTICS_URL",
    "YT_API_BASE",
    "_clamp_avg_view_pct",
    "_normalize_title_key",
    "collect_and_sync_analytics",
    "collect_meta_stats",
    "collect_youtube_stats",
    "extract_youtube_video_id",
    "main",
    "match_episodes_and_build_rows",
    "upsert_episode_analytics",
]

if __name__ == "__main__":
    main()
