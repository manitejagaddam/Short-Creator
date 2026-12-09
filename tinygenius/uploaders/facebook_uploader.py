"""Facebook Page Reels Graph API v21.0 uploader for Tiny Genius.

Delegates Facebook Reel verification and upload to `core.uploaders.MetaChannelUploader`
while preserving Tiny Genius saveable Reels caption formatting and CLI flags.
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
from core.uploaders import MetaChannelUploader  # noqa: E402
from tinygenius.daily_runner import load_env  # noqa: E402
from tinygenius.metadata_builder import (  # noqa: E402
    build_upload_metadata,
    format_saveable_reels_caption,
    resolve_series_continuity,
)
from tinygenius.pipeline_logger import get_logger, log_event  # noqa: E402


def _get_meta_uploader() -> MetaChannelUploader:
    load_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    return MetaChannelUploader(cfg, lock, repo_root=REPO_ROOT)


def check_facebook_config(verify_live: bool = True) -> dict[str, Any]:
    """Validate FB_PAGE_ID, META_ACCESS_TOKEN, and pages_manage_posts without leaking tokens."""
    return _get_meta_uploader().check_facebook_config(verify_live=verify_live)


def format_facebook_reel_description(
    description: str,
    episode: dict[str, Any] | None = None,
) -> str:
    """Format a Tiny Genius Facebook Reel description with continuity & parent/teacher saveable CTA."""
    raw = (description or "").strip()
    if episode is not None:
        meta = build_upload_metadata(episode)
        cont = resolve_series_continuity(episode)
        if not raw:
            return str(meta.get("facebook_caption") or meta.get("instagram_caption") or "")[:2200]
        return format_saveable_reels_caption(
            raw,
            continuity_badge=cont.get("continuity_badge", ""),
            next_tease=cont.get("next_tease", ""),
        )
    if not raw:
        return raw
    return format_saveable_reels_caption(raw)


def upload_facebook_reel(
    video_path: Path | str,
    description: str,
    title: str | None = None,
    scheduled_publish_time: int | None = None,
    episode: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Upload a vertical video as a Facebook Page Reel via Graph API v21.0."""
    meta = _get_meta_uploader()
    formatted_description = format_facebook_reel_description(description, episode=episode)
    out = meta.upload_fb_reel(
        video_path=video_path,
        description=formatted_description,
        title=title,
        scheduled_publish_time=scheduled_publish_time,
    )
    use_schedule = "scheduled_publish_time" in out
    log_event(
        "facebook.upload",
        status="ok",
        details={"video_id": out["video_id"], "url": out["url"], "scheduled": use_schedule},
    )
    get_logger("facebook_uploader").info(
        "Uploaded Facebook Reel: %s%s",
        out["url"],
        f" (scheduled_ts={scheduled_publish_time})" if use_schedule else "",
    )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Facebook Page Reels Graph API v21.0 uploader.")
    parser.add_argument("--check", action="store_true", help="Check FB Page & permissions without leaking tokens")
    parser.add_argument("--upload", type=Path, help="Upload an MP4 file as a Facebook Page Reel")
    parser.add_argument("--description", type=str, default="Fun learning for kids! #TinyGenius #Reels", help="Reel description")
    args = parser.parse_args()

    if args.check:
        rep = check_facebook_config(verify_live=True)
        log_event(
            "facebook.check",
            status="ok" if rep["ready_to_upload"] else "not_ready",
            details={
                "has_fb_page_id": rep["has_fb_page_id"],
                "has_pages_manage_posts": rep["has_pages_manage_posts"],
                "ready_to_upload": rep["ready_to_upload"],
            },
        )
        print(json.dumps(rep, indent=2))
        return

    if args.upload:
        out = upload_facebook_reel(args.upload, args.description)
        print(json.dumps(out, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
