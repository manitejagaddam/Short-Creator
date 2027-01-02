"""Publish Shorts to Meta with durable receipts and independent optional comments."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from core.pipeline.upload_guard import guarded


@dataclass(frozen=True)
class PublishResult:
    modified: bool = False
    uploaded: bool = False


@dataclass
class MetaReels:
    runner: Any
    episode: dict[str, Any]
    slot: str
    metadata: dict[str, Any]
    video: Path
    force: bool
    seed_comments: bool

    @property
    def episode_id(self) -> int:
        return int(self.episode["episode_id"])

    def instagram(
        self, caption: str, cover: Path | None, *, queue_mode: str | None
    ) -> PublishResult:
        if queue_mode is not None:
            note = f"Queued ({queue_mode}): IG Graph API has no future publishAt."
            self.episode.update(
                instagram_schedule_note=note,
                updated_at=self.runner.now().isoformat(timespec="seconds"),
            )
            print(f"  [instagram] {note}")
            return PublishResult(modified=True)

        meta = self.runner.meta
        if not self._ready("instagram", meta.check_instagram_config(verify_live=True)):
            return PublishResult()
        limit = meta.check_ig_publishing_limit()
        if limit.get("ok") and limit.get("remaining") == 0:
            print(
                "  [instagram] Skipped: 24h IG publishing quota reached (0 remaining)."
            )
            return PublishResult()

        relay = str(self.episode.get("storage_video_url") or "").strip()
        return self._publish(
            "instagram",
            meta.upload_ig_reel,
            dict(
                video_path=self.video if self.video.is_file() else None,
                caption=caption,
                cover_path=cover,
                video_url=relay if "res.cloudinary.com" in relay else None,
            ),
        )

    def facebook(
        self, title: str, caption: str, *, scheduled: datetime | None
    ) -> PublishResult:
        meta = self.runner.meta
        if not self._ready("facebook", meta.check_facebook_config(verify_live=True)):
            return PublishResult()
        return self._publish(
            "facebook",
            meta.upload_fb_reel,
            dict(
                video_path=self.video,
                title=title,
                description=caption,
                scheduled_publish_time=int(scheduled.timestamp())
                if scheduled
                else None,
            ),
            scheduled=scheduled,
        )

    @staticmethod
    def _ready(platform, report):
        if report.get("ready_to_upload") and not report.get("collision_blocked"):
            return True
        print(
            f"  [{platform}] Skipped: {'; '.join(report.get('errors') or ['not ready'])}"
        )
        return False

    def _publish(self, platform, upload, payload, *, scheduled=None) -> PublishResult:
        runner, ep = self.runner, self.episode
        event = dict(episode_id=self.episode_id, slot=self.slot)
        try:
            receipt = guarded(
                runner, ep, platform, runner._checkpoint, upload, force=self.force
            )(**payload)
            details = self._store_receipt(platform, receipt, scheduled)
        except Exception as exc:
            message = f"{platform.capitalize()} upload failed: {exc}"
            runner._get_logger().error("Ep %s: %s", self.episode_id, message)
            runner._record_failure(
                ep, message, count=not runner._is_transient_error(str(exc))
            )
            runner.log_event(
                f"{platform}.upload",
                **event,
                status="error",
                details={"error": str(exc)},
            )
            return PublishResult(modified=True)

        runner.log_event(f"{platform}.upload", **event, status="ok", details=details)
        print(f"  [{platform}] Uploaded: {details['url']}")
        if self.seed_comments and scheduled is None:
            self._comment(platform, receipt)
        return PublishResult(modified=True, uploaded=True)

    def _store_receipt(self, platform, receipt, scheduled):
        ep = self.episode
        url = str(receipt.get("url") or "").strip()
        if platform == "instagram":
            media_id = str(receipt.get("media_id") or "").strip()
            if not media_id and not url:
                raise ValueError("Instagram receipt lacks a media ID or URL")
            if media_id:
                ep["ig_media_id"] = media_id
            url = url or f"https://www.instagram.com/reel/{media_id}/"
            ep["instagram_url"] = url
            ep.pop("instagram_schedule_note", None)
            details = dict(url=url, media_id=media_id)
        else:
            if not url:
                raise ValueError("Facebook receipt lacks a URL")
            ep["facebook_url"] = url
            if scheduled:
                ep["facebook_scheduled_at"] = scheduled.isoformat()
            details = dict(url=url, scheduled=scheduled is not None)

        stamp = self.runner.now()
        ep["updated_at"] = ep["last_uploaded_at"] = stamp.isoformat(timespec="seconds")
        self.runner._last_upload_at = stamp
        self.runner._last_upload_ep_id = self.episode_id
        self.runner._checkpoint()
        return details

    def _comment(self, platform, receipt):
        media_id = receipt.get("media_id" if platform == "instagram" else "video_id")
        if not media_id:
            return
        try:
            text = self.runner.plugin.build_starter_comment(
                self.episode, self.metadata, platform
            )
            if text:
                meta = self.runner.meta
                post = (
                    meta.post_ig_comment
                    if platform == "instagram"
                    else meta.post_fb_comment
                )
                result = post(media_id, text)
                if result.get("ok"):
                    print(
                        f"  [{platform}] Seeded starter comment ({result.get('comment_id')})"
                    )
        except Exception as exc:
            self.runner._get_logger().warning(
                "Optional %s comment skipped for Ep %s (%s)",
                platform,
                self.episode_id,
                type(exc).__name__,
            )
