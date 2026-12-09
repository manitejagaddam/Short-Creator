"""Facebook Page Reels Graph API v21.0 uploader.

Uses only Python stdlib + installed `requests` (zero new pip dependencies).
Never prints or logs META_ACCESS_TOKEN or Page access tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import load_env  # noqa: E402
from demo_short.metadata_builder import (  # noqa: E402
    build_upload_metadata,
    format_saveable_reels_caption,
    resolve_series_continuity,
)
from demo_short.pipeline_logger import get_logger, log_event  # noqa: E402
from shared.cloudinary_client import (  # noqa: E402
    probe_meta_fb,
    upload_facebook_reel as _shared_upload_facebook_reel,
)


def check_facebook_config(verify_live: bool = True) -> dict[str, Any]:
    """Validate FB_PAGE_ID, META_ACCESS_TOKEN, and pages_manage_posts without leaking tokens."""
    load_env()
    page_id = os.getenv("FB_PAGE_ID", "").strip()
    meta_token = os.getenv("META_ACCESS_TOKEN", "").strip()

    report: dict[str, Any] = {
        "has_fb_page_id": bool(page_id),
        "fb_page_id": page_id or None,
        "has_meta_access_token": bool(meta_token),
        "page_name": None,
        "has_page_access_token": False,
        "has_pages_manage_posts": False,
        "ready_to_upload": False,
        "errors": [],
    }

    if not page_id:
        report["errors"].append("Missing FB_PAGE_ID")
    if not meta_token:
        report["errors"].append("Missing META_ACCESS_TOKEN")

    if verify_live and page_id and meta_token:
        probe = probe_meta_fb(page_id, meta_token, check_permissions=True, timeout=20)
        report["page_name"] = probe["page_name"]
        report["has_page_access_token"] = probe["has_page_access_token"]
        report["has_pages_manage_posts"] = probe["has_pages_manage_posts"]
        report["errors"].extend(probe["errors"])
        report["ready_to_upload"] = bool(
            report["has_pages_manage_posts"] and report["has_page_access_token"]
        )

    return report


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
    load_env()
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    cfg = check_facebook_config(verify_live=True)
    if not cfg["ready_to_upload"]:
        raise RuntimeError("Facebook uploader not ready: " + "; ".join(cfg["errors"]))

    page_id = os.getenv("FB_PAGE_ID", "").strip()
    user_token = os.getenv("META_ACCESS_TOKEN", "").strip()
    formatted_description = format_facebook_reel_description(description, episode=episode)
    out = _shared_upload_facebook_reel(
        fb_page_id=page_id,
        access_token=user_token,
        video_path=vpath,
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
