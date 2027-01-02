"""Decide which optional YouTube operations fit after reserving due uploads."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from core.publishing.platforms import _extract_video_id, _sanitize_yt_starter_comment
from core.quota.youtube import COST_TABLE


@dataclass(frozen=True)
class UploadOptions:
    playlist: bool
    thumbnail: Path | None
    comment: str | None
    caption: tuple[Path, str, str] | None


def plan_options(
    runner, ep, metadata, thumbnail, caption, *, kids: bool
) -> UploadOptions:
    planned = runner._yt_upload_need_units()
    reserve = runner._yt_reserve_units
    logger = runner._get_logger()

    def include(label: str, cost: int) -> bool:
        nonlocal planned
        if runner.quota.can_spend(planned + cost, optional=True, reserve=reserve):
            planned += cost
            return True
        logger.info(
            "Skipping optional YouTube %s for Ep %s (quota: %s, reserved %d)",
            label,
            ep["episode_id"],
            runner.quota.summary(),
            reserve,
        )
        return False

    playlist_cost = COST_TABLE["playlist_insert"] + COST_TABLE["list"]
    if ep.get("dedicated_playlist"):
        playlist_cost += COST_TABLE["playlist_create"] + COST_TABLE["list"]
    playlist = include("playlist", playlist_cost)
    if thumbnail and not include("thumbnail", COST_TABLE["thumbnail"]):
        thumbnail = None

    comment = None
    if not kids and runner.cfg.extra.get("seed_yt_comments", True):
        fallback = metadata.get("comment_cta") or ep.get("comment_cta")
        try:
            text = (
                runner.plugin.build_starter_comment(ep, metadata, "youtube") or fallback
            )
            comment = _sanitize_yt_starter_comment(text)
        except Exception as exc:
            logger.warning(
                "Optional YouTube comment skipped for Ep %s (%s)",
                ep["episode_id"],
                type(exc).__name__,
            )
        if comment and not include("comment", COST_TABLE["comment"]):
            comment = None
    if caption is not None and not include("captions", COST_TABLE["caption"]):
        caption = None
    return UploadOptions(playlist, thumbnail, comment, caption)


def record_extras(quota, receipt):
    """Charge an upload's optional calls only once, even after a restart."""
    for field, label in (
        ("thumbnail_attempted", "thumbnail"),
        ("comment_id", "comment"),
    ):
        if receipt.get(field):
            attempt = receipt.get("operation_id")
            quota.record(
                COST_TABLE[label],
                label,
                day=receipt.get("quota_day"),
                operation_id=f"{attempt}:{label}" if attempt else None,
            )


def finish_upload(runner, ep, yt_res, plan: UploadOptions):
    """Best-effort playlist and subtitle work after checkpointing the video URL."""
    ep_id = ep["episode_id"]
    logger = runner._get_logger()
    vid = yt_res.get("video_id") or _extract_video_id(yt_res.get("url"))
    if vid and plan.playlist:
        try:
            if ep.get("dedicated_playlist"):
                ep.pop("youtube_playlist_id", None)
                ep["playlist_name"] = ep["dedicated_playlist"]
            pl_id = runner.yt.ensure_playlist_and_add(
                ep,
                video_id=vid,
                on_quota=runner.quota.record,
            )
            if pl_id:
                ep["youtube_playlist_id"] = pl_id
                if ep.get("dedicated_playlist"):
                    ep["dedicated_playlist_synced"] = ep["youtube_url"]
        except Exception as pl_exc:
            logger.warning("Playlist assignment skipped for Ep %s: %s", ep_id, pl_exc)
    elif vid:
        print(
            "  [youtube] Playlist assignment deferred (quota budget); run sync_playlists later."
        )
    if vid and plan.caption is not None:
        try:
            cap_path, cap_lang, cap_name = plan.caption
            cap_res = runner.yt.upload_caption(
                vid, cap_path, language=cap_lang, name=cap_name, logger=logger
            )
            if cap_res:
                runner.quota.record(COST_TABLE["caption"], "caption")
            else:
                logger.warning("Caption upload returned no result for Ep %s", ep_id)
        except Exception as cap_exc:
            logger.warning("Caption upload skipped for Ep %s: %s", ep_id, cap_exc)
