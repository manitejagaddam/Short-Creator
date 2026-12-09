"""Instagram Reels Graph API v21.0 uploader for Tiny Genius.

Delegates Cloudinary cache management & Instagram Graph API Reel publishing to
`core.uploaders.MetaChannelUploader` while preserving existing exports and CLI flags.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelRegistry  # noqa: E402
from core.shared.cloudinary_client import parse_cloudinary_url, upload_to_cloudinary  # noqa: E402
from core.uploaders import MetaChannelUploader  # noqa: E402
from tinygenius.daily_runner import load_env  # noqa: E402
from tinygenius.pipeline_logger import get_logger, log_event  # noqa: E402


def _get_meta_uploader() -> MetaChannelUploader:
    load_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    return MetaChannelUploader(cfg, lock, repo_root=REPO_ROOT)


def _parse_cloudinary_url(raw_url: str) -> dict[str, str]:
    return parse_cloudinary_url(raw_url, var_name="CLOUDINARY_URL")


def check_instagram_config(verify_live: bool = False) -> dict[str, Any]:
    """Check Instagram Graph API & public media hosting readiness without printing secrets."""
    return _get_meta_uploader().check_instagram_config(verify_live=verify_live)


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
        default_prefix="kids_shorts_tmp",
    )


def upload_episode_to_cloudinary(
    ep: dict[str, Any],
    video_path: Path | str,
    overwrite: bool = True,
) -> str | None:
    """Persist a generated/scheduled Tiny Genius MP4 in Cloudinary (replaces cleanly on regeneration)."""
    return _get_meta_uploader().upload_cloudinary_cache(ep, video_path, overwrite=overwrite)


def delete_episode_from_cloudinary(ep: dict[str, Any]) -> bool:
    """Delete an episode MP4 from Cloudinary only after all enabled platforms succeeded."""
    return _get_meta_uploader().delete_cloudinary_cache(ep)


def upload_reel(
    video_path: Path | str | None,
    caption: str,
    cover_path: Path | str | None = None,
    share_to_feed: bool = True,
    poll_interval: float = 5.0,
    poll_timeout: float = 180.0,
    video_url: str | None = None,
) -> dict[str, str]:
    """Upload a vertical video as an Instagram Reel via Graph API v21.0."""
    meta = _get_meta_uploader()
    cfg_status = meta.check_instagram_config(verify_live=False)
    out = meta.upload_ig_reel(
        video_path=video_path,
        caption=caption,
        cover_path=cover_path,
        share_to_feed=share_to_feed,
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
        video_url=video_url,
    )
    log_event(
        "instagram.upload",
        status="ok",
        details={
            "media_id": out["media_id"],
            "url": out["url"],
            "hosting_mode": cfg_status["hosting_mode"],
        },
    )
    get_logger("instagram_uploader").info("Uploaded Reel: %s", out["url"] or out["media_id"])
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Instagram Reels Graph API v21.0 uploader.")
    parser.add_argument("--check", action="store_true", help="Check Instagram/Cloudinary config without printing secrets")
    parser.add_argument("--upload", type=Path, help="Upload an MP4 file as an Instagram Reel")
    parser.add_argument("--caption", type=str, default="Fun learning for kids! #KidsEducation #Reels", help="Reel caption")
    args = parser.parse_args()

    if args.check:
        rep = check_instagram_config()
        log_event(
            "instagram.check",
            status="ok" if rep["ready_to_upload"] else "not_ready",
            details={"hosting_mode": rep["hosting_mode"], "ready_to_upload": rep["ready_to_upload"]},
        )
        print(json.dumps(rep, indent=2))
        return

    if args.upload:
        out = upload_reel(args.upload, args.caption)
        print(json.dumps(out, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
