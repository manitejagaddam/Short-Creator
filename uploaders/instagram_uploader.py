"""Instagram Reels Graph API v21.0 uploader with Cloudinary or public URL hosting.

Uses only Python stdlib + installed `requests` (zero new pip dependencies).
Never prints META_ACCESS_TOKEN or CLOUDINARY_URL secrets.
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
from demo_short.pipeline_logger import get_logger, log_event  # noqa: E402
from shared.cloudinary_client import (  # noqa: E402
    delete_from_cloudinary as _delete_from_cloudinary,
    parse_cloudinary_url,
    probe_meta_ig,
    upload_instagram_reel,
    upload_to_cloudinary,
)


def _parse_cloudinary_url(raw_url: str) -> dict[str, str]:
    return parse_cloudinary_url(raw_url, var_name="CLOUDINARY_URL")


def check_instagram_config(verify_live: bool = False) -> dict[str, Any]:
    """Check Instagram Graph API & public media hosting readiness without printing secrets."""
    load_env()
    ig_user_id = os.getenv("IG_USER_ID", "").strip()
    meta_token = os.getenv("META_ACCESS_TOKEN", "").strip()
    cloudinary_url = os.getenv("CLOUDINARY_URL", "").strip()
    public_base = os.getenv("PUBLIC_MEDIA_BASE_URL", "").strip()

    cloudinary_valid = False
    cloudinary_error = None
    if cloudinary_url:
        try:
            _parse_cloudinary_url(cloudinary_url)
            cloudinary_valid = True
        except Exception as exc:
            cloudinary_error = str(exc)

    hosting_mode = "cloudinary" if cloudinary_valid else ("public_base_url" if public_base else "none")
    errors: list[str] = []
    if not ig_user_id:
        errors.append("Missing IG_USER_ID")
    if not meta_token:
        errors.append("Missing META_ACCESS_TOKEN")
    if cloudinary_error:
        errors.append(cloudinary_error)
    if hosting_mode == "none":
        errors.append("Missing CLOUDINARY_URL or PUBLIC_MEDIA_BASE_URL for public video URL")

    live_ok = True
    if verify_live and ig_user_id and meta_token and hosting_mode != "none":
        _, ig_err = probe_meta_ig(ig_user_id, meta_token, timeout=15)
        if ig_err:
            live_ok = False
            errors.append(ig_err)

    return {
        "has_ig_user_id": bool(ig_user_id),
        "has_meta_access_token": bool(meta_token),
        "hosting_mode": hosting_mode,
        "has_cloudinary": cloudinary_valid,
        "has_public_media_base_url": bool(public_base),
        "ready_to_upload": bool(ig_user_id and meta_token and hosting_mode != "none" and live_ok),
        "errors": errors,
    }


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
    load_env()
    cloudinary_raw = os.getenv("CLOUDINARY_URL", "").strip()
    vpath = Path(video_path)
    if not cloudinary_raw or not vpath.is_file():
        return None
    cfg = _parse_cloudinary_url(cloudinary_raw)
    ep_id = int(ep.get("episode_id", 0) or 0)
    public_id = f"tiny_genius/episodes/ep_{ep_id}" if ep_id > 0 else f"tiny_genius/episodes/{vpath.stem}"
    secure_url, returned_id = _upload_to_cloudinary(
        vpath,
        cfg,
        resource_type="video",
        public_id=public_id,
        overwrite=overwrite,
        invalidate=overwrite,
    )
    ep["cloudinary_public_id"] = returned_id
    return secure_url


def delete_episode_from_cloudinary(ep: dict[str, Any]) -> bool:
    """Delete an episode MP4 from Cloudinary only after all enabled platforms succeeded."""
    load_env()
    cloudinary_raw = os.getenv("CLOUDINARY_URL", "").strip()
    ep_id = int(ep.get("episode_id", 0) or 0)
    public_id = str(ep.get("cloudinary_public_id") or "").strip()
    if not public_id and "res.cloudinary.com" in str(ep.get("storage_video_url") or "") and ep_id > 0:
        public_id = f"tiny_genius/episodes/ep_{ep_id}"
    if not cloudinary_raw or not public_id:
        return False
    cfg = _parse_cloudinary_url(cloudinary_raw)
    deleted = _delete_from_cloudinary(public_id, cfg, resource_type="video")
    if deleted:
        ep.pop("cloudinary_public_id", None)
        if "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
            ep.pop("storage_video_url", None)
    return deleted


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
    load_env()
    preset_url = str(video_url or "").strip()
    vpath = Path(video_path) if video_path else None
    if not preset_url and (vpath is None or not vpath.exists()):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    cfg_status = check_instagram_config()
    if not cfg_status["ready_to_upload"] and not preset_url.startswith(("http://", "https://")):
        raise RuntimeError("Instagram uploader not configured: " + "; ".join(cfg_status["errors"]))

    out = upload_instagram_reel(
        ig_user_id=os.getenv("IG_USER_ID", "").strip(),
        access_token=os.getenv("META_ACCESS_TOKEN", "").strip(),
        video_path=video_path,
        caption=caption,
        cover_path=cover_path,
        share_to_feed=share_to_feed,
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
        video_url=video_url,
        cloudinary_url=os.getenv("CLOUDINARY_URL", "").strip(),
        public_media_base_url=os.getenv("PUBLIC_MEDIA_BASE_URL", "").strip(),
        tmp_prefix="kids_shorts_tmp",
        cloudinary_var_name="CLOUDINARY_URL",
    )
    log_event(
        "instagram.upload",
        status="ok",
        details={"media_id": out["media_id"], "url": out["url"], "hosting_mode": cfg_status["hosting_mode"]},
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
        log_event("instagram.check", status="ok" if rep["ready_to_upload"] else "not_ready", details={"hosting_mode": rep["hosting_mode"], "ready_to_upload": rep["ready_to_upload"]})
        print(json.dumps(rep, indent=2))
        return

    if args.upload:
        out = upload_reel(args.upload, args.caption)
        print(json.dumps(out, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
