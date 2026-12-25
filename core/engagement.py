"""Multi-channel comment inbox, tag discovery, DM metadata, and low-view metadata refresh.

Strictly scoped to one `ChannelConfig` + `CreativePlugin`, never mixing credentials
or cross-channel policies, and never leaking secrets.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any

from core.auth import ChannelLockValidator
from core.config import REPO_ROOT, ChannelConfig
from core.telemetry import _channel_now, _load_json_safe, _save_json_atomic, redact_secrets
from core.uploaders import MetaChannelUploader, YouTubeChannelUploader
from core.plugins.base import CreativePlugin
from core.shared.llm_router import LLMClient
from core.shared.util import redact_obj
from core.shared.youtube_core import clip_title, extract_video_id

logger = logging.getLogger("core.engagement")

_SPAM_OR_UNSAFE_COMMENT_WORDS = (
    "http://",
    "https://",
    "www.",
    "telegram",
    "whatsapp",
    "crypto",
    "forex",
    "subscribe to my",
    "check my channel",
    "dm me",
    "onlyfans",
)

_ZINKER_NAME_CLEAN_RE = None


def _scrub_zinker_names(text: str) -> str:
    global _ZINKER_NAME_CLEAN_RE
    if _ZINKER_NAME_CLEAN_RE is None:
        import re

        _ZINKER_NAME_CLEAN_RE = re.compile(
            r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen|MainDoodle|CalmFriend|HyperFriend|ChillFriend|InventorFriend)(?:'s|’s)?\b",
            re.IGNORECASE,
        )
    return _ZINKER_NAME_CLEAN_RE.sub("our doodle buddy", str(text or "")).strip()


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
        yt_list_calls = 0
        if not dry_run:
            try:
                yt_comments = self.yt.list_channel_comments(max_results=max_items)
                yt_list_calls = 1
            except Exception as exc:
                logger.warning("YouTube comment sync failed: %s", redact_secrets(str(exc))[:300])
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

        prev_inbox = _load_json_safe(self.inbox_file, {})
        replied_ids = [
            str(cid)
            for cid in (prev_inbox.get("replied_comment_ids") or [])
            if str(cid or "").strip()
        ]
        summary = {
            "channel": self.cfg.slug,
            "updated_at": now_iso,
            "dry_run": dry_run,
            "youtube_comments_count": len(yt_comments),
            "youtube_comments": yt_comments[:max_items],
            "yt_list_calls": yt_list_calls,
            "replied_comment_ids": replied_ids[-500:],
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
            _save_json_atomic(self.inbox_file, redact_obj(summary))
        if bool(self.cfg.extra.get("auto_reply_comments", False)):
            summary["comment_replies"] = self.reply_to_new_comments(
                comments=yt_comments,
                dry_run=dry_run,
                max_replies=3,
            )
        return summary

    def _build_safe_comment_reply(self, comment_text: str) -> str:
        """Craft a warm, concise, policy-safe reply matched to the channel voice."""
        is_zinker = self.cfg.slug == "zinker"
        client = LLMClient(self.cfg.get_llm_config())
        if client.config.groq_api_key or client.config.gemini_api_key:
            sys_prompt = (
                f"You manage viewer comments for {self.cfg.display_name}. "
                "Write ONE warm, friendly, strictly G-rated YouTube Shorts comment reply in 8-20 words. "
                + (
                    "CRITICAL: NEVER use any character proper names (no Zink, Plum, Boing, Pebble, Tim, Sarah, etc.); speak warmly as the creator. "
                    if is_zinker
                    else "Keep tone encouraging for kids, parents, and teachers; optionally ask one tiny curiosity follow-up question. "
                )
                + "Return plain text only (no quotes, no links)."
            )
            user_prompt = f"Viewer comment: {comment_text[:280]}"
            raw, _ = client.generate_text(
                user_prompt,
                system_prompt=sys_prompt,
                timeout=20,
                max_tokens=400,
                temperature=0.65,
            )
            reply = " ".join(str(raw or "").strip().strip('"').strip("'").split())
            if reply and 3 <= len(reply.split()) <= 28 and not any(
                bad in reply.lower() for bad in _SPAM_OR_UNSAFE_COMMENT_WORDS
            ):
                return _scrub_zinker_names(reply) if is_zinker else reply[:200]

        if is_zinker:
            return "Haha love this reaction! Which friend in your group does this exact thing?"
        return "So glad this sparked curiosity! What surprised your family or class most?"

    def reply_to_new_comments(
        self,
        *,
        comments: list[dict[str, Any]] | None = None,
        dry_run: bool = True,
        max_replies: int = 3,
    ) -> dict[str, Any]:
        """Reply safely to up to `max_replies` unanswered non-spam YouTube comments per run."""
        inbox = _load_json_safe(self.inbox_file, {})
        replied_ids = [
            str(cid)
            for cid in (inbox.get("replied_comment_ids") or [])
            if str(cid or "").strip()
        ]
        replied_set = set(replied_ids)

        source_comments = comments if comments is not None else list(inbox.get("youtube_comments") or [])
        if comments is None and not source_comments and not dry_run:
            try:
                source_comments = self.yt.list_channel_comments(max_results=25)
            except Exception as exc:
                logger.warning("YouTube comment listing failed: %s", redact_secrets(str(exc))[:300])
                source_comments = []

        planned: list[dict[str, Any]] = []
        sent: list[dict[str, Any]] = []
        attempted_count = 0
        skipped_reason_counts: dict[str, int] = {}

        for item in source_comments:
            if len(planned) >= max_replies:
                break
            if not isinstance(item, dict):
                continue
            cid = str(item.get("top_comment_id") or item.get("comment_id") or "").strip()
            text = " ".join(str(item.get("text") or "").split())
            total_replies = int(item.get("total_replies") or 0)
            if not cid or not text:
                skipped_reason_counts["empty"] = skipped_reason_counts.get("empty", 0) + 1
                continue
            if cid in replied_set or total_replies > 0:
                skipped_reason_counts["already_replied"] = skipped_reason_counts.get("already_replied", 0) + 1
                continue
            low = text.lower()
            if any(bad in low for bad in _SPAM_OR_UNSAFE_COMMENT_WORDS):
                skipped_reason_counts["filtered_spam"] = skipped_reason_counts.get("filtered_spam", 0) + 1
                continue

            reply_text = self._build_safe_comment_reply(text)
            entry = {
                "comment_id": cid,
                "video_id": str(item.get("video_id") or ""),
                "comment_preview": text[:100],
                "reply_text": reply_text,
            }
            planned.append(entry)
            if not dry_run:
                attempted_count += 1
                res = self.yt.reply_to_comment(cid, reply_text)
                reply_id = str((res or {}).get("comment_id") or (res or {}).get("id") or "").strip()
                if res and reply_id:
                    replied_ids.append(cid)
                    replied_set.add(cid)
                    sent.append({**entry, "reply_id": reply_id})

        if not dry_run and sent:
            inbox["replied_comment_ids"] = replied_ids[-500:]
            inbox["last_reply_at"] = _channel_now(self.cfg.timezone).isoformat(timespec="seconds")
            inbox["recent_replies"] = (list(inbox.get("recent_replies") or []) + sent)[-25:]
            _save_json_atomic(self.inbox_file, redact_obj(inbox))

        return {
            "channel": self.cfg.slug,
            "dry_run": dry_run,
            "planned_count": len(planned),
            "attempted_count": attempted_count,
            "replied_count": len(sent),
            "planned": planned,
            "sent": sent,
            "skipped_counts": skipped_reason_counts,
        }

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
            if len(candidates) >= max_updates:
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
                except Exception as exc:
                    logger.warning("Ep %s: unparseable upload timestamp %r (%s); not age-gating.", ep.get("episode_id"), stamp_raw, exc)

            fresh_meta = self.plugin.build_metadata(ep, {"refresh_reason": "low_views"})
            new_title = clip_title(str(fresh_meta.get("youtube_title") or "").strip())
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
