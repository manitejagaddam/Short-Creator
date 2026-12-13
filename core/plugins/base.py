"""Abstract CreativePlugin interface separating channel art/story engines from core infra."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from core.config import ChannelConfig


class CreativePlugin(ABC):
    """Base strategy interface for channel-specific story, audio, visual, and metadata plugins."""

    def __init__(self, cfg: ChannelConfig) -> None:
        self.cfg = cfg

    @abstractmethod
    def generate_episode_media(
        self,
        ep: dict[str, Any],
        *,
        force: bool = False,
    ) -> tuple[Path, dict[str, Any]]:
        """Render the final MP4 (and optional poster/artifacts) for `ep`, returning `(video_path, creative_ctx)`."""

    @abstractmethod
    def build_metadata(
        self,
        ep: dict[str, Any],
        creative_ctx: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build YouTube/Instagram/Facebook title, description, caption, tags, and comment CTA."""

    def verify_creative_gates(
        self,
        ep: dict[str, Any],
        creative_ctx: dict[str, Any],
    ) -> tuple[bool, str]:
        """Run channel-specific creative QA gates after media generation."""
        return True, "OK"

    def preflight_checks(self, results: dict[str, Any]) -> None:
        """Append channel-specific creative dependency checks into `results`."""

    def sync_insights(self, verify_live: bool = True) -> dict[str, Any]:
        """Optional hook for refreshing channel-specific content brain / audience insights."""
        return {"ok": True, "skipped": True, "reason": "not_implemented"}

    def extra_editable_fields(self) -> set[str]:
        """Return additional episode JSON fields editable through Studio API."""
        return set()

    def classify_episode_analytics(self, ep: dict[str, Any]) -> tuple[str, str]:
        """Return `(track_or_series_key, hook_category)` for analytics aggregation."""
        track = str(ep.get("series_key") or ep.get("genre") or "general").strip() or "general"
        hook_type = str(ep.get("hook_type") or ep.get("hook_framework") or "default").strip() or "default"
        return track, hook_type

    def resolve_media_path(self, ep: dict[str, Any]) -> Path | None:
        """Resolve an existing local rendered MP4 path for `ep`, or `None` if absent."""
        raw = str(ep.get("video_path") or "").strip()
        if raw:
            p = Path(raw)
            if p.is_file():
                return p
            for base in (self.cfg.paths.root, self.cfg.paths.output_dir):
                cand = (base / raw).resolve()
                if cand.is_file():
                    return cand
        ep_id = int(ep.get("episode_id") or 0)
        if ep_id > 0 and self.cfg.paths.output_dir.is_dir():
            matches = sorted(self.cfg.paths.output_dir.rglob(f"ep_{ep_id:02d}_*.mp4"))
            if matches:
                return matches[0]
        return None

    def prepare_cover_media(
        self,
        ep: dict[str, Any],
        video_path: Path,
        creative_ctx: dict[str, Any] | None = None,
    ) -> Path | None:
        """Return an optional 9:16/1:1 poster or cover image for IG Reel cover_url / YT thumbnail."""
        return None

    def resolve_caption_srt(
        self,
        ep: dict[str, Any],
        creative_ctx: dict[str, Any] | None = None,
    ) -> tuple[Path, str, str] | None:
        """Return optional `(srt_path, language_code, track_name)` for YouTube `captions.insert`."""
        return None

    def build_starter_comment(
        self,
        ep: dict[str, Any],
        meta: dict[str, Any],
        platform: str,
    ) -> str | None:
        """Return optional starter CTA comment text tailored for `platform` ('youtube'|'instagram'|'facebook')."""
        return str(ep.get("comment_cta") or meta.get("comment_cta") or "").strip() or None

    def prepare_episode_script(
        self,
        ep: dict[str, Any],
        *,
        force: bool = False,
    ) -> bool:
        """Optional hook to pre-generate and attach a script onto a pending `ep`.

        Returns `True` if a script was generated and saved onto `ep`, `False` otherwise.
        """
        return False

    def replenish_queue(
        self,
        state: dict[str, Any],
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Optional hook to append NEW pending episodes when the upcoming queue runs low.

        Contract: the plugin mutates `state["episodes"]` IN PLACE (appending new episode dicts with
        `status="pending"`, fresh unique `episode_id`s, scheduled dates/slots, and topics/scripts
        chosen by the LLM from daily web context) and returns a summary dict, at minimum
        `{"added": <int>, "reason": <str>}` (optionally `episode_ids`, `topics`). The runner calls
        this FIRST in `prepare_script_batch` / `--trend-daily`, wraps it in try/except, saves state
        when `added > 0 and not dry_run`, then continues its normal script-batch logic. With
        `dry_run=True` the plugin should not make paid/side-effecting calls and may skip mutation.
        """
        return {"added": 0, "reason": "not_implemented"}

    def generate_daily_trend_episode(
        self,
        episodes: list[dict[str, Any]],
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Optional hook for injecting a daily live-trend premise into an upcoming pending slot."""
        return {"ok": True, "skipped": True, "reason": "not_implemented"}

    def apply_sunday_decisions(
        self,
        episodes: list[dict[str, Any]],
        *,
        insights: dict[str, Any] | None = None,
        engagement: dict[str, Any] | None = None,
        slot_report: dict[str, Any] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Optional Sunday hook to steer upcoming pending episodes and Content Brain."""
        return {
            "ok": True,
            "skipped": True,
            "reason": "not_implemented",
            "annotated_episode_ids": [],
            "rewritten_hook_ids": [],
        }


__all__ = ["CreativePlugin"]
