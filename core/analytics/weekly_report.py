from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Any

from core.analytics.collector import (
    BaseAnalyticsCollector,
)
from core.analytics.common import (
    _cfg_secret_values,
    _load_json_safe,
    _redact_obj,
    _save_json_atomic,
    _youtube_reauth_command,
    redact_secrets,
)
from core.analytics.slot_optimizer import (
    SlotOptimizer,
)
from core.auth import ChannelLockValidator
from core.config import ChannelConfig
from core.plugins.base import CreativePlugin
from core.shared.util import channel_now as _channel_now
from core.shared.util import parse_iso_dt as _parse_iso_dt
from core.shared.youtube_core import (
    token_has_analytics_scope,
)
from core.storage import BaseSupabaseStore, ChannelSupabaseStore


def emit_github_step_summary(
    markdown_text: str,
    *,
    summary_path: str | Path | None = None,
    extra_secrets: list[str] | None = None,
) -> bool:
    """Append redacted markdown to `$GITHUB_STEP_SUMMARY` when running in GitHub Actions CI."""
    # GITHUB_STEP_SUMMARY is a CI runner output file path (not a channel credential/config).
    raw_target = str(summary_path if summary_path is not None else os.environ.get("GITHUB_STEP_SUMMARY", "")).strip()
    if not raw_target:
        return False
    target = Path(raw_target)
    cleaned = redact_secrets(str(markdown_text or ""), extra_secrets).strip()
    if not cleaned:
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(cleaned + "\n\n")
        return True
    except Exception:
        return False


def _save_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class SundayAnalyticsReporter:
    """Build redacted weekly YT/IG/FB performance reports & action priorities for one channel."""

    def __init__(
        self,
        cfg: ChannelConfig,
        plugin: CreativePlugin,
        store: BaseSupabaseStore | None = None,
        *,
        lock: ChannelLockValidator | None = None,
        repo_root: Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.plugin = plugin
        self.store = store if store is not None else ChannelSupabaseStore(cfg)
        self.lock = lock
        self.repo_root = repo_root

    @property
    def report_json_path(self) -> Path:
        return self.cfg.paths.data_dir / "weekly_report.json"

    @property
    def report_md_path(self) -> Path:
        return self.cfg.paths.data_dir / "weekly_report.md"

    @staticmethod
    def _rank_items(items: list[dict[str, Any]], *, limit: int = 3) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        normalized: list[dict[str, Any]] = []
        for item in items or []:
            if not isinstance(item, dict) or not item.get("key"):
                continue
            normalized.append(
                {
                    "key": str(item["key"]),
                    "videos": int(item.get("videos") or 0),
                    "views": int(item.get("views") if item.get("views") is not None else (item.get("reach_views") or 0)),
                    "likes": int(item.get("likes") or 0),
                    "comments": int(item.get("comments") or 0),
                    "shares": int(item.get("shares") or 0),
                    "saved": int(item.get("saved") or 0),
                    "avg_score": round(float(item.get("avg_score") or 0.0), 2),
                }
            )
        ranked_desc = sorted(normalized, key=lambda x: (x["avg_score"], x["views"], x["likes"]), reverse=True)
        top = ranked_desc[:limit]
        active = [x for x in ranked_desc if x["videos"] > 0]
        pool = active if len(active) >= 2 else ranked_desc
        top_keys = {x["key"] for x in top}
        weak_candidates = [x for x in reversed(pool) if x["key"] not in top_keys]
        if not weak_candidates and len(pool) > 1:
            weak_candidates = list(reversed(pool))[:limit]
        return top, weak_candidates[:limit]

    @staticmethod
    def _summarize_ig_watch_ms(media_list: list[dict[str, Any]]) -> tuple[float | None, float | None]:
        weighted_sum = 0.0
        weight_total = 0
        raw_vals: list[float] = []
        for m in media_list:
            avg_ms = float(m.get("avg_watch_ms") or m.get("ig_reels_avg_watch_time") or 0.0)
            if avg_ms <= 0:
                continue
            raw_vals.append(avg_ms)
            plays = max(0, int(m.get("views") or m.get("plays") or m.get("reach") or 0))
            if plays > 0:
                weighted_sum += avg_ms * plays
                weight_total += plays
        if weight_total > 0:
            ms = round(weighted_sum / weight_total, 1)
            return ms, round(ms / 1000.0, 2)
        if raw_vals:
            ms = round(sum(raw_vals) / len(raw_vals), 1)
            return ms, round(ms / 1000.0, 2)
        return None, None

    def _summarize_platforms(
        self,
        episodes: list[dict[str, Any]],
        insights: dict[str, Any],
        engagement: dict[str, Any],
        cutoff_utc: dt.datetime,
    ) -> dict[str, Any]:
        ep_by_id = {
            int(ep["episode_id"]): ep
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_id") is not None
        }

        def _is_recent(ts_raw: str | None, ep: dict[str, Any] | None = None) -> bool:
            parsed = _parse_iso_dt(ts_raw)
            if parsed is None and ep is not None:
                parsed = _parse_iso_dt(
                    ep.get("last_uploaded_at") or ep.get("scheduled_date") or ep.get("updated_at")
                )
            if parsed is None:
                return False
            return parsed.astimezone(dt.timezone.utc) >= cutoff_utc

        yt_block = insights.get("youtube") or {}
        yt_notes = [str(n) for n in (yt_block.get("notes") or [])]
        yt_videos = yt_block.get("videos") or []
        yt_recent = [v for v in yt_videos if isinstance(v, dict) and _is_recent(v.get("published_at"), ep_by_id.get(v.get("episode_id")))]
        yt_ret_all = [float(v["avg_view_percentage"]) for v in yt_videos if isinstance(v, dict) and v.get("avg_view_percentage") is not None]
        yt_ret_recent = [float(v["avg_view_percentage"]) for v in yt_recent if v.get("avg_view_percentage") is not None]
        yt_scope_unavailable = any("yt_analytics_scope_unavailable" in n for n in yt_notes)
        if isinstance(yt_block.get("yt_analytics_scope_ok"), bool):
            yt_analytics_scope_ok = bool(yt_block["yt_analytics_scope_ok"])
        elif yt_scope_unavailable:
            yt_analytics_scope_ok = False
        elif yt_ret_all:
            yt_analytics_scope_ok = True
        else:
            yt_analytics_scope_ok = token_has_analytics_scope(self.cfg.resolve_youtube_token_path())

        ig_media = (insights.get("instagram") or {}).get("media") or []
        ig_recent = [m for m in ig_media if isinstance(m, dict) and _is_recent(m.get("timestamp"), ep_by_id.get(m.get("episode_id")))]
        ig_watch_ms_7d, ig_watch_sec_7d = self._summarize_ig_watch_ms(ig_recent)
        ig_watch_ms_all, ig_watch_sec_all = self._summarize_ig_watch_ms([m for m in ig_media if isinstance(m, dict)])

        fb_videos = (insights.get("facebook") or {}).get("videos") or []
        fb_recent = [
            fv for fv in fb_videos
            if isinstance(fv, dict) and _is_recent(fv.get("created_time") or fv.get("updated_time"), ep_by_id.get(fv.get("episode_id")))
        ]

        def _ig_views(m: dict[str, Any]) -> int:
            return max(int(m.get("views") or 0), int(m.get("plays") or 0), int(m.get("reach") or 0))

        yt_summary = {
            "channel_views_total": int(((insights.get("youtube") or {}).get("channel") or {}).get("views") or 0),
            "subscribers": int(((insights.get("youtube") or {}).get("channel") or {}).get("subscribers") or 0),
            "videos_7d": len(yt_recent),
            "views_7d": sum(int(v.get("views") or 0) for v in yt_recent),
            "likes_7d": sum(int(v.get("likes") or 0) for v in yt_recent),
            "comments_7d": sum(int(v.get("comments") or 0) for v in yt_recent),
            "avg_view_percentage_7d": round(sum(yt_ret_recent) / len(yt_ret_recent), 2) if yt_ret_recent else None,
            "videos_tracked": len(yt_videos),
            "views_tracked": sum(int(v.get("views") or 0) for v in yt_videos if isinstance(v, dict)),
            "likes_tracked": sum(int(v.get("likes") or 0) for v in yt_videos if isinstance(v, dict)),
            "comments_tracked": sum(int(v.get("comments") or 0) for v in yt_videos if isinstance(v, dict)),
            "avg_view_percentage_tracked": round(sum(yt_ret_all) / len(yt_ret_all), 2) if yt_ret_all else None,
            "yt_analytics_scope_ok": yt_analytics_scope_ok,
            **(
                {
                    "yt_analytics_remediation": (
                        f"YouTube Analytics scope (yt-analytics.readonly) unavailable for '{self.cfg.slug}'. "
                        f"Re-run `{_youtube_reauth_command(self.cfg)}`."
                    )
                }
                if not yt_analytics_scope_ok
                else {}
            ),
        }
        ig_summary = {
            "reels_7d": len(ig_recent),
            "views_7d": sum(_ig_views(m) for m in ig_recent),
            "reach_7d": sum(int(m.get("reach") or 0) for m in ig_recent),
            "likes_7d": sum(int(m.get("likes") or 0) for m in ig_recent),
            "comments_7d": sum(int(m.get("comments") or 0) for m in ig_recent),
            "shares_7d": sum(int(m.get("shares") or 0) for m in ig_recent),
            "saved_7d": sum(int(m.get("saved") or 0) for m in ig_recent),
            "ig_reels_avg_watch_time_ms_7d": ig_watch_ms_7d,
            "ig_reels_avg_watch_time_sec_7d": ig_watch_sec_7d,
            "reels_tracked": len(ig_media),
            "views_tracked": sum(_ig_views(m) for m in ig_media if isinstance(m, dict)),
            "likes_tracked": sum(int(m.get("likes") or 0) for m in ig_media if isinstance(m, dict)),
            "comments_tracked": sum(int(m.get("comments") or 0) for m in ig_media if isinstance(m, dict)),
            "shares_tracked": sum(int(m.get("shares") or 0) for m in ig_media if isinstance(m, dict)),
            "saved_tracked": sum(int(m.get("saved") or 0) for m in ig_media if isinstance(m, dict)),
            "ig_reels_avg_watch_time_ms": ig_watch_ms_all,
            "ig_reels_avg_watch_time_sec": ig_watch_sec_all,
            "account_insights": (insights.get("instagram") or {}).get("account_insights") or {},
        }
        fb_summary = {
            "videos_7d": len(fb_recent),
            "views_7d": sum(int(fv.get("views") or 0) for fv in fb_recent),
            "likes_7d": sum(int(fv.get("likes") or 0) for fv in fb_recent),
            "comments_7d": sum(int(fv.get("comments") or 0) for fv in fb_recent),
            "videos_tracked": len(fb_videos),
            "views_tracked": sum(int(fv.get("views") or 0) for fv in fb_videos if isinstance(fv, dict)),
            "likes_tracked": sum(int(fv.get("likes") or 0) for fv in fb_videos if isinstance(fv, dict)),
            "comments_tracked": sum(int(fv.get("comments") or 0) for fv in fb_videos if isinstance(fv, dict)),
            "page_insights": (
                (insights.get("facebook") or {}).get("page_insights")
                or engagement.get("facebook_page_insights")
                or {}
            ),
        }

        status_counts: dict[str, int] = {"pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
        curated_pending = 0
        published_7d = 0
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            st = str(ep.get("status") or "pending").strip().lower()
            status_counts[st] = status_counts.get(st, 0) + 1
            if st == "pending" and (ep.get("script_override") or ep.get("story_override")):
                curated_pending += 1
            if st == "uploaded" and _is_recent(ep.get("last_uploaded_at") or ep.get("scheduled_date") or ep.get("updated_at")):
                published_7d += 1

        return {
            "youtube": yt_summary,
            "instagram": ig_summary,
            "facebook": fb_summary,
            "totals_7d": {
                "views": yt_summary["views_7d"] + ig_summary["views_7d"] + fb_summary["views_7d"],
                "likes": yt_summary["likes_7d"] + ig_summary["likes_7d"] + fb_summary["likes_7d"],
                "comments": yt_summary["comments_7d"] + ig_summary["comments_7d"] + fb_summary["comments_7d"],
                "shares": ig_summary["shares_7d"],
                "saved": ig_summary["saved_7d"],
                "published_episodes": published_7d,
            },
            "totals_tracked": {
                "views": yt_summary["views_tracked"] + ig_summary["views_tracked"] + fb_summary["views_tracked"],
                "likes": yt_summary["likes_tracked"] + ig_summary["likes_tracked"] + fb_summary["likes_tracked"],
                "comments": yt_summary["comments_tracked"] + ig_summary["comments_tracked"] + fb_summary["comments_tracked"],
                "shares": ig_summary["shares_tracked"],
                "saved": ig_summary["saved_tracked"],
            },
            "catalog": {
                "total_episodes": len(episodes),
                "status_counts": status_counts,
                "curated_pending_scripts": curated_pending,
            },
        }

    def _build_pause_simplicity_guidance(self, platforms: dict[str, Any]) -> dict[str, Any]:
        ig = platforms["instagram"]
        yt = platforms["youtube"]
        watch_sec = ig.get("ig_reels_avg_watch_time_sec_7d")
        if watch_sec is None:
            watch_sec = ig.get("ig_reels_avg_watch_time_sec")
        yt_ret = yt.get("avg_view_percentage_7d")
        if yt_ret is None:
            yt_ret = yt.get("avg_view_percentage_tracked")

        batch_size = int(self.cfg.extra.get("script_batch_size", 2) or 2)
        cadence_days = int(self.cfg.extra.get("batch_cadence_days", 2) or 2)

        if watch_sec is not None and watch_sec < 4.5:
            watch_diag = (
                f"Early swipe-away signal (IG avg watch {watch_sec:.2f}s < 4.5s): "
                "tighten first-2s hook, clamp all scene/beat pauses <= 0.22s, and eliminate long dead air."
            )
        elif watch_sec is not None:
            watch_diag = (
                f"Healthy IG retention signal (avg watch {watch_sec:.2f}s): "
                "keep crisp <= 0.22s beat pauses and zero filler setup."
            )
        else:
            watch_diag = "IG avg watch time unavailable yet; keep all TTS/beat pauses <= 0.22s to protect 3s hold rate."

        is_zinker = (
            self.cfg.slug == "zinker"
            or str(self.cfg.creative_plugin or "").strip().lower() == "zinker"
        )
        if is_zinker:
            simplicity_note = (
                "Voice & tone rule: punchy, spoken Indian teen/college English with crisp Hinglish flavor where natural — "
                "keep dialogue snappy, relatable, and strictly nameless."
            )
            readability_level = "Snappy spoken Indian teen/college comedy (everyday English)"
        else:
            simplicity_note = (
                "Simplicity rule: warm, everyday spoken Telugu kids ages 4-11 and parents grasp on first listen "
                "(natural Tenglish captions, minimal loanwords, zero stiff bookish jargon)."
            )
            readability_level = "Ages 4-11 everyday spoken Telugu (natural Tenglish captions)"

        notes = [
            watch_diag,
            simplicity_note,
            f"Alternating cadence: keep at most {batch_size} upcoming pending scripts prepared every {cadence_days} days so weekly hook winners steer new scripts immediately.",
        ]
        if yt_ret is not None and yt_ret < 70.0:
            notes.append(f"YouTube retention at {yt_ret:.1f}% (<70%): trim exposition and deliver visual twist faster.")
        return {
            "ig_reels_avg_watch_time_sec": watch_sec,
            "yt_avg_view_percentage": yt_ret,
            "target_max_pause_sec": 0.22,
            "readability_level": readability_level,
            "script_batch_size": batch_size,
            "batch_cadence_days": cadence_days,
            "notes": notes,
        }

    def _build_action_priorities(
        self,
        platforms: dict[str, Any],
        tracks: tuple[list[dict[str, Any]], list[dict[str, Any]]],
        hooks: tuple[list[dict[str, Any]], list[dict[str, Any]]],
        slot_channel: dict[str, Any],
        engagement: dict[str, Any],
        insights: dict[str, Any],
    ) -> list[str]:
        top_tracks, weak_tracks = tracks
        top_hooks, weak_hooks = hooks
        priorities: list[str] = []

        if top_tracks or top_hooks:
            t_lbl = top_tracks[0]["key"] if top_tracks else "core"
            h_lbl = top_hooks[0]["key"] if top_hooks else "curiosity"
            priorities.append(
                f"Double down on winning formula: pair track '{t_lbl}' + hook '{h_lbl}' in the next {int(self.cfg.extra.get('script_batch_size', 2) or 2)}-episode script batch."
            )
        is_zinker = (
            self.cfg.slug == "zinker"
            or str(self.cfg.creative_plugin or "").strip().lower() == "zinker"
        )
        if weak_tracks or weak_hooks:
            wt = weak_tracks[0]["key"] if weak_tracks else "none"
            wh = weak_hooks[0]["key"] if weak_hooks else "none"
            if is_zinker:
                priorities.append(
                    f"Fix underperformers: rewrite weak track '{wt}' / hook '{wh}' openings with an immediate visual gag or relatable teen/college hook, punchy spoken comedy, and <= 0.22s pauses."
                )
            else:
                priorities.append(
                    f"Fix underperformers: rewrite weak track '{wt}' / hook '{wh}' openings with an immediate '?' hook, simple spoken Telugu words, and <= 0.22s pauses."
                )

        ig_watch = platforms["instagram"].get("ig_reels_avg_watch_time_sec_7d") or platforms["instagram"].get("ig_reels_avg_watch_time_sec")
        shares_saves = platforms["totals_7d"]["shares"] + platforms["totals_7d"]["saved"]
        if ig_watch is not None and ig_watch < 5.0:
            priorities.append(
                f"Boost IG watch time ({ig_watch:.2f}s -> 6s+) and shares/saves ({shares_saves} last 7d): open with a visual payoff in frame 1 and end with a save/tag CTA."
            )
        else:
            priorities.append(
                f"Lift shares & saves ({shares_saves} last 7d): run `--refresh-low-views` on 48h+ low-view YT Shorts and test save-worthy twist endings."
            )

        slot_recs = slot_channel.get("slot_rankings") or []
        if slot_recs:
            best = slot_recs[0]
            priorities.append(
                f"Prioritize top SlotOptimizer window '{best['slot']}' ({best.get('publish_time_ist')} IST / index {best.get('composite_index')}, confidence={slot_channel.get('confidence', 'low')})."
            )

        pl_ready = slot_channel.get("playlist_end_linking_readiness") or {}
        cov = float(pl_ready.get("playlist_coverage_pct") or 0.0)
        yt_c = int(engagement.get("youtube_comments_count") or 0)
        meta_errs = insights.get("meta_errors") or []
        yt_scope_ok = platforms["youtube"].get("yt_analytics_scope_ok")
        yt_notes = [str(n) for n in ((insights.get("youtube") or {}).get("notes") or [])]
        yt_scope_missing = (yt_scope_ok is False) or any(
            "yt_analytics_scope_unavailable" in n for n in yt_notes
        )
        if yt_scope_missing:
            reauth_cmd = _youtube_reauth_command(self.cfg)
            priorities.append(
                f"Restore YouTube retention metrics (avgViewPercentage): run `{reauth_cmd}` to grant yt-analytics.readonly."
            )
        if meta_errs:
            priorities.append(f"Resolve Meta/API insight warnings ({len(meta_errs)} reported) via `--health` check.")
        elif cov < 100.0 and pl_ready.get("uploaded_episodes", 0) > 0:
            priorities.append(f"Run `--sync-playlists` to raise YouTube playlist coverage from {cov:.1f}% to 100%.")
        elif not yt_scope_missing:
            priorities.append(f"Reply to recent audience comments ({yt_c} YT comments polled) and keep alternate-day script batching active.")

        return priorities[:5]

    def build_report(
        self,
        *,
        insights: dict[str, Any] | None = None,
        engagement: dict[str, Any] | None = None,
        slot_report: dict[str, Any] | None = None,
        sunday_actions: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Assemble redacted `(report_dict, markdown_text)` without mutating episode state."""
        secrets = _cfg_secret_values(self.cfg)
        now_dt = _channel_now(self.cfg.timezone)
        cutoff_utc = now_dt.astimezone(dt.timezone.utc) - dt.timedelta(days=7)

        ep_doc = _load_json_safe(self.cfg.paths.episodes_file, {"episodes": []})
        episodes: list[dict[str, Any]] = ep_doc.get("episodes") if isinstance(ep_doc.get("episodes"), list) else []
        insights_doc = insights if isinstance(insights, dict) and ("youtube" in insights or "instagram" in insights) else _load_json_safe(self.cfg.paths.insights_history_file, {})
        eng_doc = engagement if isinstance(engagement, dict) and engagement else _load_json_safe(self.cfg.paths.data_dir / "engagement_inbox.json", {})

        slot_channel: dict[str, Any] = {}
        if isinstance(slot_report, dict):
            if self.cfg.slug in (slot_report.get("channels") or {}):
                slot_channel = slot_report["channels"][self.cfg.slug]
            elif "slot_rankings" in slot_report:
                slot_channel = slot_report
        if not slot_channel:
            cached_slot = _load_json_safe(self.cfg.paths.slot_recommendations_file, {})
            if isinstance(cached_slot, dict) and "slot_rankings" in cached_slot:
                slot_channel = cached_slot
            else:
                slot_channel = SlotOptimizer([self.cfg]).analyze_channel(self.cfg)

        raw_tracks = insights_doc.get("track_ranking") or insights_doc.get("ranked_tracks") or []
        raw_hooks = insights_doc.get("hook_ranking") or insights_doc.get("ranked_hooks") or []
        if not raw_tracks and not raw_hooks and (insights_doc.get("youtube") or insights_doc.get("instagram") or insights_doc.get("facebook")):
            collector = BaseAnalyticsCollector(self.cfg, self.plugin, self.store)
            matched = collector.match_and_aggregate(
                episodes,
                insights_doc.get("youtube") or {},
                {
                    "ig_media": (insights_doc.get("instagram") or {}).get("media") or [],
                    "fb_videos": (insights_doc.get("facebook") or {}).get("videos") or [],
                },
            )
            raw_tracks = matched.get("track_ranking") or []
            raw_hooks = matched.get("hook_ranking") or []

        top_tracks, weak_tracks = self._rank_items(raw_tracks, limit=3)
        top_hooks, weak_hooks = self._rank_items(raw_hooks, limit=3)

        platforms = self._summarize_platforms(episodes, insights_doc, eng_doc, cutoff_utc)
        pause_simplicity = self._build_pause_simplicity_guidance(platforms)
        priorities = self._build_action_priorities(
            platforms,
            (top_tracks, weak_tracks),
            (top_hooks, weak_hooks),
            slot_channel,
            eng_doc,
            insights_doc,
        )

        top_videos: list[dict[str, Any]] = []
        for v in (insights_doc.get("youtube") or {}).get("videos") or []:
            if isinstance(v, dict):
                top_videos.append(
                    {
                        "platform": "youtube",
                        "episode_id": v.get("episode_id"),
                        "title": str(v.get("title") or "")[:90],
                        "views": int(v.get("views") or 0),
                        "likes": int(v.get("likes") or 0),
                    }
                )
        for m in (insights_doc.get("instagram") or {}).get("media") or []:
            if isinstance(m, dict):
                top_videos.append(
                    {
                        "platform": "instagram",
                        "episode_id": m.get("episode_id"),
                        "title": (str(m.get("caption") or "").splitlines() or [""])[0][:90],
                        "views": max(int(m.get("views") or 0), int(m.get("plays") or 0), int(m.get("reach") or 0)),
                        "likes": int(m.get("likes") or 0),
                        "shares": int(m.get("shares") or 0),
                        "saved": int(m.get("saved") or 0),
                        "avg_watch_ms": int(m.get("avg_watch_ms") or 0),
                    }
                )
        top_videos.sort(key=lambda x: (x["views"], x["likes"]), reverse=True)

        report_dict: dict[str, Any] = _redact_obj(
            {
                "channel": self.cfg.slug,
                "display_name": self.cfg.display_name,
                "generated_at": now_dt.isoformat(timespec="seconds"),
                "window_days": 7,
                "window_start": cutoff_utc.date().isoformat(),
                "window_end": now_dt.date().isoformat(),
                "yt_analytics_scope_ok": platforms["youtube"]["yt_analytics_scope_ok"],
                "platforms": platforms,
                "hooks_and_tracks": {
                    "top_tracks": top_tracks,
                    "weak_tracks": weak_tracks,
                    "top_hooks": top_hooks,
                    "weak_hooks": weak_hooks,
                    "top_videos": top_videos[:5],
                    "dynamic_guidance": insights_doc.get("dynamic_guidance") or "",
                    "suggested_future_hooks": (insights_doc.get("suggested_future_hooks") or [])[:5],
                },
                "slot_recommendations": {
                    "confidence": slot_channel.get("confidence"),
                    "sample_count": slot_channel.get("sample_count", 0),
                    "slot_rankings": (slot_channel.get("slot_rankings") or [])[:6],
                    "recommended_ist_us_windows": (slot_channel.get("recommended_ist_us_windows") or [])[:3],
                    "playlist_end_linking_readiness": slot_channel.get("playlist_end_linking_readiness") or {},
                },
                "pause_and_simplicity_guidance": pause_simplicity,
                "next_week_action_priorities": priorities,
                "sunday_actions": sunday_actions or {},
            },
            secrets,
        )

        md = self._format_markdown(report_dict)
        return report_dict, redact_secrets(md, secrets)

    def _format_markdown(self, rep: dict[str, Any]) -> str:
        p = rep["platforms"]
        yt = p["youtube"]
        ig = p["instagram"]
        fb = p["facebook"]
        tot7 = p["totals_7d"]
        tot_all = p["totals_tracked"]
        cat = p["catalog"]
        ht = rep["hooks_and_tracks"]
        slots = rep["slot_recommendations"]
        ps = rep["pause_and_simplicity_guidance"]

        ig_wt_7d = f"{ig['ig_reels_avg_watch_time_sec_7d']}s" if ig.get("ig_reels_avg_watch_time_sec_7d") is not None else "n/a"
        ig_wt_all = f"{ig['ig_reels_avg_watch_time_sec']}s" if ig.get("ig_reels_avg_watch_time_sec") is not None else "n/a"
        yt_ret_7d = f"{yt['avg_view_percentage_7d']}%" if yt.get("avg_view_percentage_7d") is not None else "n/a"

        lines: list[str] = [
            f"# Weekly Sunday Analytics — {rep['display_name']} (`{rep['channel']}`)",
            f"- Generated: `{rep['generated_at']}` | Window: `{rep['window_start']}` to `{rep['window_end']}` (7d)",
            f"- Catalog: `{cat['total_episodes']}` total | `{cat['status_counts']}` | Curated pending scripts: `{cat['curated_pending_scripts']}`",
            "",
            "## 1. Last 7 Days & Tracked Performance",
            "| Platform | 7d Views | 7d Likes | 7d Comments | 7d Shares | 7d Saves | Avg Watch / Retention | Tracked Views (All) |",
            "|---|---:|---:|---:|---:|---:|---|---:|",
            f"| YouTube Shorts | {yt['views_7d']} | {yt['likes_7d']} | {yt['comments_7d']} | — | — | {yt_ret_7d} | {yt['views_tracked']} (channel={yt['channel_views_total']}) |",
            f"| Instagram Reels | {ig['views_7d']} | {ig['likes_7d']} | {ig['comments_7d']} | {ig['shares_7d']} | {ig['saved_7d']} | {ig_wt_7d} (all={ig_wt_all}) | {ig['views_tracked']} |",
            f"| Facebook Reels | {fb['views_7d']} | {fb['likes_7d']} | {fb['comments_7d']} | — | — | — | {fb['views_tracked']} |",
            f"| **Total** | **{tot7['views']}** | **{tot7['likes']}** | **{tot7['comments']}** | **{tot7['shares']}** | **{tot7['saved']}** | **7d published: {tot7['published_episodes']}** | **{tot_all['views']}** |",
            *(
                [
                    f"> Note: YouTube Analytics scope (`yt-analytics.readonly`) unavailable (`avgViewPercentage` omitted). Re-run `{_youtube_reauth_command(self.cfg)}`."
                ]
                if yt.get("yt_analytics_scope_ok") is False
                else []
            ),
            "",
            "## 2. Top vs Weak Hooks & Tracks",
        ]

        def _fmt_bucket(items: list[dict[str, Any]], empty_msg: str) -> str:
            if not items:
                return f"- {empty_msg}"
            return "\n".join(
                f"- `{it['key']}`: avg_score={it['avg_score']} | videos={it['videos']} | views={it['views']} | likes={it['likes']} | shares+saves={it['shares'] + it['saved']}"
                for it in items
            )

        lines.extend([
            "**Top Tracks:**",
            _fmt_bucket(ht.get("top_tracks") or [], "No ranked tracks yet."),
            "**Weak Tracks:**",
            _fmt_bucket(ht.get("weak_tracks") or [], "None flagged."),
            "**Top Hooks:**",
            _fmt_bucket(ht.get("top_hooks") or [], "No ranked hooks yet."),
            "**Weak Hooks:**",
            _fmt_bucket(ht.get("weak_hooks") or [], "None flagged."),
            "",
            "## 3. SlotOptimizer Recommendations",
            f"- Confidence: `{slots.get('confidence', 'low')}` ({slots.get('sample_count', 0)} samples)",
            "| Slot | IST Window | Samples | Avg Views | Composite Index | Recommended Cron (UTC) |",
            "|---|---|---:|---:|---:|---|",
        ])
        for s in slots.get("slot_rankings") or []:
            lines.append(
                f"| `{s.get('slot')}` | {s.get('window_label') or s.get('publish_time_ist')} | {s.get('samples', 0)} | {s.get('avg_views', 0)} | {s.get('composite_index', 0)} | `{s.get('recommended_cron_utc', '')}` |"
            )

        lines.extend([
            "",
            "## 4. Pause & Simplicity Guidance",
            f"- Target max pause: `{ps['target_max_pause_sec']}s` | Readability: `{ps['readability_level']}` | Batch: `{ps['script_batch_size']}` scripts / `{ps['batch_cadence_days']}`d",
        ])
        for note in ps.get("notes") or []:
            lines.append(f"- {note}")

        lines.extend(["", "## 5. Next Week's Action Priorities"])
        for idx, pri in enumerate(rep.get("next_week_action_priorities") or [], start=1):
            lines.append(f"{idx}. {pri}")

        actions = rep.get("sunday_actions") or {}
        if actions:
            slot_adj = actions.get("slot_adjustments") or {}
            content_dec = actions.get("content_decisions") or {}
            low_res = actions.get("low_view_refreshes") or {}
            lines.extend(["", "## 6. Automated Sunday Actions Applied"])
            if slot_adj.get("shifted_slots"):
                shifts_txt = ", ".join(
                    f"`{s['slot']}` {s['from_ist']}→{s['to_ist']} IST"
                    for s in slot_adj["shifted_slots"]
                )
                lines.append(
                    f"- **Upload Time Shifts:** {shifts_txt} (`{len(slot_adj.get('updated_episode_ids') or [])}` pending episodes updated)"
                )
            else:
                lines.append(
                    f"- **Upload Time Shifts:** none ({slot_adj.get('skipped_reason') or 'no change'})"
                )
            lines.append(
                f"- **Pending Queue Decisions:** annotated `{len(content_dec.get('annotated_episode_ids') or [])}`, "
                f"hook-upgraded `{len(content_dec.get('rewritten_hook_ids') or [])}` upcoming pending episodes"
            )
            lines.append(
                f"- **Low-View Title Rescue:** refreshed `{int(low_res.get('updated_count') or 0)}` "
                f"(candidates={len(low_res.get('candidates') or [])})"
            )

        return "\n".join(lines).strip() + "\n"

    def generate(
        self,
        *,
        insights: dict[str, Any] | None = None,
        engagement: dict[str, Any] | None = None,
        slot_report: dict[str, Any] | None = None,
        sunday_actions: dict[str, Any] | None = None,
        dry_run: bool = False,
        emit_step_summary: bool = True,
        summary_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Build weekly report, optionally persist JSON/MD + Supabase config, and emit CI summary."""
        secrets = _cfg_secret_values(self.cfg)
        report_dict, md_text = self.build_report(
            insights=insights,
            engagement=engagement,
            slot_report=slot_report,
            sunday_actions=sunday_actions,
        )

        persisted = {
            "weekly_report_json": False,
            "weekly_report_md": False,
            "supabase_config": False,
            "supabase_runs": False,
            "github_step_summary": False,
        }

        if not dry_run:
            try:
                _save_json_atomic(self.report_json_path, report_dict)
                persisted["weekly_report_json"] = True
            except Exception:
                pass
            try:
                _save_text_atomic(self.report_md_path, md_text)
                persisted["weekly_report_md"] = True
            except Exception:
                pass

            compact_summary = _redact_obj(
                {
                    "generated_at": report_dict["generated_at"],
                    "yt_analytics_scope_ok": report_dict.get("yt_analytics_scope_ok"),
                    "totals_7d": report_dict["platforms"]["totals_7d"],
                    "ig_reels_avg_watch_time_sec_7d": report_dict["platforms"]["instagram"]["ig_reels_avg_watch_time_sec_7d"],
                    "top_track": (report_dict["hooks_and_tracks"]["top_tracks"] or [{}])[0].get("key"),
                    "top_hook": (report_dict["hooks_and_tracks"]["top_hooks"] or [{}])[0].get("key"),
                    "next_week_action_priorities": report_dict["next_week_action_priorities"],
                    "sunday_actions": report_dict.get("sunday_actions") or {},
                },
                secrets,
            )
            if self.store is not None:
                try:
                    if self.store.can_write():
                        persisted["supabase_config"] = bool(
                            self.store.upsert_config({"weekly_report": compact_summary})
                        )
                        persisted["supabase_runs"] = bool(
                            self.store.record_run(
                                "analytics.sunday_report",
                                episode_id=None,
                                slot=None,
                                status="ok",
                                details=compact_summary,
                            )
                        )
                except Exception:
                    pass

        if emit_step_summary:
            persisted["github_step_summary"] = emit_github_step_summary(
                md_text,
                summary_path=summary_path,
                extra_secrets=secrets,
            )

        report_dict["dry_run"] = dry_run
        report_dict["persisted"] = persisted
        report_dict["report_json_path"] = str(self.report_json_path)
        report_dict["report_md_path"] = str(self.report_md_path)
        return report_dict
