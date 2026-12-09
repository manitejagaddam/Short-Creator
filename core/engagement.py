"""Multi-channel comment inbox, tag discovery, DM metadata, and low-view metadata refresh.

Strictly scoped to one `ChannelConfig` + `CreativePlugin`, never mixing credentials
or cross-channel policies, and never leaking secrets.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from core.auth import ChannelLockValidator
from core.config import REPO_ROOT, ChannelConfig
from core.telemetry import _channel_now, _load_json_safe, _save_json_atomic, redact_secrets
from core.uploaders import MetaChannelUploader, YouTubeChannelUploader
from core.plugins.base import CreativePlugin
from core.shared.youtube_core import extract_video_id


class ChannelEngagementManager:
    """Unified engagement polling and metadata-rescue workflows for one channel."""

    def __init__(
        self,
        cfg: ChannelConfig,
        plugin: CreativePlugin,
        *,
        lock: ChannelLockValidator | None = None,
        yt: YouTubeChannelUploader | None = None,
        meta: MetaChannelUploader | None = None,
        repo_root: Path = REPO_ROOT,
    ) -> None:
        self.cfg = cfg
        self.plugin = plugin
        self.repo_root = Path(repo_root)
        self.lock = lock or ChannelLockValidator(cfg, [cfg], repo_root=self.repo_root)
        self.yt = yt or YouTubeChannelUploader(cfg, self.lock, repo_root=self.repo_root)
        self.meta = meta or MetaChannelUploader(cfg, self.lock, repo_root=self.repo_root)

    @property
    def inbox_file(self) -> Path:
        return self.cfg.paths.data_dir / "engagement_inbox.json"

    def sync_engagement(
        self,
        *,
        dry_run: bool = False,
        max_items: int = 25,
    ) -> dict[str, Any]:
        """Collect YouTube channel comments, Meta tags/tagged feeds, IG DM counts, and FB page insights."""
        now_iso = _channel_now(self.cfg.timezone).isoformat(timespec="seconds")
        yt_comments: list[dict[str, Any]] = []
        if not dry_run:
            try:
                yt_comments = self.yt.list_channel_comments(max_results=max_items)
            except Exception:
                yt_comments = []

        tags_rep: dict[str, Any] = {"instagram": {"ok": False, "items": []}, "facebook": {"ok": False, "items": []}}
        ig_convos: dict[str, Any] = {"ok": False, "conversations": []}
        fb_insights: dict[str, Any] = {"ok": False, "metrics": {}}
        ig_limit: dict[str, Any] = {"ok": False}

        if not dry_run:
            tags_rep = self.meta.fetch_tags(limit=min(25, max_items))
            ig_convos = self.meta.fetch_ig_conversations(limit=min(20, max_items))
            fb_insights = self.meta.fetch_fb_page_insights(period="days_28")
            ig_limit = self.meta.check_ig_publishing_limit()

        summary = {
            "channel": self.cfg.slug,
            "updated_at": now_iso,
            "dry_run": dry_run,
            "youtube_comments_count": len(yt_comments),
            "youtube_comments": yt_comments[:max_items],
            "instagram_tags": {
                "ok": bool((tags_rep.get("instagram") or {}).get("ok")),
                "permission_missing": bool((tags_rep.get("instagram") or {}).get("permission_missing")),
                "count": len((tags_rep.get("instagram") or {}).get("items") or []),
                "items": ((tags_rep.get("instagram") or {}).get("items") or [])[:max_items],
            },
            "facebook_tagged": {
                "ok": bool((tags_rep.get("facebook") or {}).get("ok")),
                "permission_missing": bool((tags_rep.get("facebook") or {}).get("permission_missing")),
                "count": len((tags_rep.get("facebook") or {}).get("items") or []),
                "items": ((tags_rep.get("facebook") or {}).get("items") or [])[:max_items],
            },
            "instagram_conversations": {
                "ok": bool(ig_convos.get("ok")),
                "count": len(ig_convos.get("conversations") or []),
            },
            "instagram_publishing_limit": ig_limit,
            "facebook_page_insights": fb_insights.get("metrics") or {},
        }
        if not dry_run:
            _save_json_atomic(self.inbox_file, json.loads(redact_secrets(json.dumps(summary))))
        return summary

    def refresh_low_view_titles(
        self,
        episodes: list[dict[str, Any]],
        *,
        dry_run: bool = True,
        min_age_hours: int = 48,
        max_views: int = 25,
        max_updates: int = 3,
    ) -> dict[str, Any]:
        """Refresh stale low-view YouTube Shorts once (`videos.update`) using Content Brain hooks."""
        insights = _load_json_safe(self.cfg.paths.insights_history_file, {})
        yt_videos = ((insights.get("youtube") or {}).get("videos")) or []
        views_by_vid = {
            str(v.get("video_id") or ""): int(v.get("views") or 0)
            for v in yt_videos
            if isinstance(v, dict) and v.get("video_id")
        }
        now_utc = dt.datetime.now(dt.timezone.utc)
        candidates: list[dict[str, Any]] = []
        updated: list[dict[str, Any]] = []

        for ep in episodes:
            if len(updated) >= max_updates:
                break
            if not isinstance(ep, dict) or ep.get("title_refreshed"):
                continue
            vid = extract_video_id(ep.get("youtube_url"))
            if not vid or vid not in views_by_vid:
                continue
            views = views_by_vid[vid]
            if views > max_views:
                continue
            stamp_raw = str(ep.get("last_uploaded_at") or ep.get("updated_at") or "").strip()
            if stamp_raw:
                try:
                    ts = dt.datetime.fromisoformat(stamp_raw.replace("Z", "+00:00"))
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=dt.timezone.utc)
                    if (now_utc - ts.astimezone(dt.timezone.utc)).total_seconds() < (min_age_hours * 3600):
                        continue
                except Exception:
                    pass

            fresh_meta = self.plugin.build_metadata(ep, {"refresh_reason": "low_views"})
            new_title = str(fresh_meta.get("youtube_title") or "").strip()[:100]
            new_desc = str(fresh_meta.get("youtube_description") or "").strip()
            new_tags = list(fresh_meta.get("youtube_tags") or [])
            if not new_title:
                continue

            item = {
                "episode_id": int(ep.get("episode_id") or 0),
                "video_id": vid,
                "current_views": views,
                "new_title": new_title,
                "applied": False,
            }
            candidates.append(item)
            if not dry_run:
                self.yt.update_video_metadata(
                    vid,
                    title=new_title,
                    description=new_desc or None,
                    tags=new_tags or None,
                )
                ep["title_refreshed"] = True
                ep["youtube_title"] = new_title
                ep["updated_at"] = _channel_now(self.cfg.timezone).isoformat(timespec="seconds")
                item["applied"] = True
                updated.append(item)

        return {
            "channel": self.cfg.slug,
            "dry_run": dry_run,
            "candidates": candidates,
            "updated_count": len(updated),
        }


__all__ = ["ChannelEngagementManager"]
