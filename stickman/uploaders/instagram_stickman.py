"""Instagram Reels & optional Facebook Page Reels uploader for Zinker.

Delegates Cloudinary cache management and Meta Graph API uploads to
`core.uploaders.MetaChannelUploader` while preserving Zinker's nameless
saveable caption formatting and legacy exported functions/CLI flags.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.uploaders import MetaChannelUploader  # noqa: E402
from shared.cloudinary_client import parse_cloudinary_url, upload_to_cloudinary  # noqa: E402
from stickman.config import load_zinker_env  # noqa: E402
from zinker_v2.metadata_builder import (  # noqa: E402
    _strip_names,
    build_v2_metadata,
    format_zinker_saveable_caption,
    resolve_zinker_continuity,
)


def _get_meta_uploader() -> tuple[ChannelConfig, MetaChannelUploader]:
    load_zinker_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = next((c for c in registry if c.slug == "zinker"), None) or ChannelRegistry.load(
        "zinker", repo_root=REPO_ROOT
    )
    if all(c.slug != cfg.slug for c in registry):
        registry.append(cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    return cfg, MetaChannelUploader(cfg, lock, repo_root=REPO_ROOT)


def _parse_cloudinary_url(raw_url: str) -> dict[str, str]:
    return parse_cloudinary_url(raw_url, var_name="ZINKER_CLOUDINARY_URL")


def _upload_to_cloudinary(
    media_path: Path,
    cfg: dict[str, str],
    resource_type: str = "video",
    public_id: str | None = None,
    overwrite: bool = False,
    invalidate: bool = False,
) -> tuple[str, str]:
    return upload_to_cloudinary(
        media_path,
        cfg,
        resource_type=resource_type,
        public_id=public_id,
        overwrite=overwrite,
        invalidate=invalidate,
        default_prefix="zinker_tmp",
    )


def upload_zinker_episode_to_cloudinary(
    ep: dict[str, Any],
    video_path: Path | str,
    overwrite: bool = True,
) -> str | None:
    """Persist a generated/scheduled Zinker MP4 in Zinker Cloudinary (replaces cleanly on regeneration)."""
    _, meta = _get_meta_uploader()
    return meta.upload_cloudinary_cache(ep, video_path, overwrite=overwrite)


def delete_zinker_episode_from_cloudinary(ep: dict[str, Any]) -> bool:
    """Delete a Zinker episode MP4 from Zinker Cloudinary only after all enabled platforms succeeded."""
    _, meta = _get_meta_uploader()
    return meta.delete_cloudinary_cache(ep)


def check_zinker_instagram_config(verify_live: bool = False) -> dict[str, Any]:
    _, meta = _get_meta_uploader()
    return meta.check_instagram_config(verify_live=verify_live)


def check_zinker_facebook_config(verify_live: bool = False) -> dict[str, Any]:
    """Validate ZINKER_FB_PAGE_ID and ZINKER_META_ACCESS_TOKEN without leaking secrets."""
    _, meta = _get_meta_uploader()
    return meta.check_facebook_config(verify_live=verify_live)


def format_zinker_reel_caption(
    caption: str,
    episode: dict[str, Any] | None = None,
    story: dict[str, Any] | None = None,
    platform: str = "instagram",
) -> str:
    """Format a nameless Zinker IG/FB Reel caption with continuity & saveable CTA."""
    raw = (caption or "").strip()
    if episode is not None:
        meta = build_v2_metadata(episode, story or {})
        cont = resolve_zinker_continuity(episode, story)
        if not raw:
            key = "facebook_caption" if platform == "facebook" else "instagram_caption"
            return str(meta.get(key) or meta.get("instagram_caption") or "")[:2200]
        return format_zinker_saveable_caption(
            raw,
            continuity_badge=cont.get("continuity_badge", ""),
            next_tease=cont.get("next_tease", ""),
            lesson=str((story or {}).get("lesson") or episode.get("lesson") or ""),
        )
    return format_zinker_saveable_caption(raw)


def upload_zinker_reel(
    video_path: Path | str | None,
    caption: str,
    share_to_feed: bool = True,
    poll_interval: float = 5.0,
    poll_timeout: float = 180.0,
    video_url: str | None = None,
    episode: dict[str, Any] | None = None,
    story: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Upload a vertical stickman story MP4 as a Reel to Zinker's 2nd Instagram account."""
    _, meta = _get_meta_uploader()
    formatted_caption = format_zinker_reel_caption(
        caption, episode=episode, story=story, platform="instagram"
    )
    return meta.upload_ig_reel(
        video_path=video_path,
        caption=formatted_caption,
        share_to_feed=share_to_feed,
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
        video_url=video_url,
    )


def upload_zinker_fb_reel(
    video_path: Path | str,
    description: str,
    title: str | None = None,
    scheduled_publish_time: int | None = None,
    episode: dict[str, Any] | None = None,
    story: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Upload a vertical video as a Facebook Page Reel for Zinker."""
    _, meta = _get_meta_uploader()
    formatted_description = format_zinker_reel_caption(
        description, episode=episode, story=story, platform="facebook"
    )
    clean_title = _strip_names(title)[:255] if title else None
    out = meta.upload_fb_reel(
        video_path=video_path,
        description=formatted_description,
        title=clean_title,
        scheduled_publish_time=scheduled_publish_time,
    )
    return {"video_id": out["video_id"], "url": out["url"]}


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker Instagram & Facebook Reels config check.")
    parser.add_argument("--live", action="store_true", help="Verify live Meta Graph API accounts")
    args = parser.parse_args()
    out = {
        "instagram": check_zinker_instagram_config(verify_live=args.live),
        "facebook": check_zinker_facebook_config(verify_live=args.live),
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
