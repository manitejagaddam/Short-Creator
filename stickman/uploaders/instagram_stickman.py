"""Instagram Reels & optional Facebook Page Reels uploader for Zinker.

Strictly reads ZINKER_IG_USER_ID, ZINKER_FB_PAGE_ID, ZINKER_META_ACCESS_TOKEN,
ZINKER_CLOUDINARY_URL, and ZINKER_PUBLIC_MEDIA_BASE_URL, and blocks uploads if
account IDs collide with Tiny Genius.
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

from shared.cloudinary_client import (  # noqa: E402
    delete_from_cloudinary as _delete_from_cloudinary,
    parse_cloudinary_url,
    probe_meta_fb,
    upload_facebook_reel,
    upload_instagram_reel,
    upload_to_cloudinary,
)
from stickman.config import get_zinker_setting, load_zinker_env  # noqa: E402
from stickman.uploaders.auth_check import (  # noqa: E402
    _read_tiny_genius_env_value,
    verify_instagram_lock,
)
from zinker_v2.metadata_builder import (  # noqa: E402
    _strip_names,
    build_v2_metadata,
    format_zinker_saveable_caption,
    resolve_zinker_continuity,
)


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
    load_zinker_env()
    cloudinary_raw = get_zinker_setting("ZINKER_CLOUDINARY_URL", "")
    vpath = Path(video_path)
    if not cloudinary_raw or not vpath.is_file():
        return None
    cfg = _parse_cloudinary_url(cloudinary_raw)
    ep_id = int(ep.get("episode_id", 0) or 0)
    public_id = f"zinker/episodes/ep_{ep_id:02d}" if ep_id > 0 else f"zinker/episodes/{vpath.stem}"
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


def delete_zinker_episode_from_cloudinary(ep: dict[str, Any]) -> bool:
    """Delete a Zinker episode MP4 from Zinker Cloudinary only after all enabled platforms succeeded."""
    load_zinker_env()
    cloudinary_raw = get_zinker_setting("ZINKER_CLOUDINARY_URL", "")
    ep_id = int(ep.get("episode_id", 0) or 0)
    public_id = str(ep.get("cloudinary_public_id") or "").strip()
    if not public_id and "res.cloudinary.com" in str(ep.get("storage_video_url") or "") and ep_id > 0:
        public_id = f"zinker/episodes/ep_{ep_id:02d}"
    if not cloudinary_raw or not public_id:
        return False
    cfg = _parse_cloudinary_url(cloudinary_raw)
    deleted = _delete_from_cloudinary(public_id, cfg, resource_type="video")
    if deleted:
        ep.pop("cloudinary_public_id", None)
        if "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
            ep.pop("storage_video_url", None)
    return deleted


def check_zinker_instagram_config(verify_live: bool = False) -> dict[str, Any]:
    return verify_instagram_lock(verify_live=verify_live)


def check_zinker_facebook_config(verify_live: bool = False) -> dict[str, Any]:
    """Validate ZINKER_FB_PAGE_ID and ZINKER_META_ACCESS_TOKEN without leaking secrets."""
    load_zinker_env()
    page_id = get_zinker_setting("ZINKER_FB_PAGE_ID", "")
    token = get_zinker_setting("ZINKER_META_ACCESS_TOKEN", "")
    tg_page_id = _read_tiny_genius_env_value("FB_PAGE_ID")

    errors: list[str] = []
    collision_blocked = False
    if page_id and tg_page_id and page_id == tg_page_id:
        collision_blocked = True
        errors.append("BLOCKED: ZINKER_FB_PAGE_ID matches Tiny Genius FB_PAGE_ID.")
    if not page_id:
        errors.append("Missing ZINKER_FB_PAGE_ID")
    if not token:
        errors.append("Missing ZINKER_META_ACCESS_TOKEN")

    page_name = None
    has_page_token = False
    if verify_live and page_id and token and not collision_blocked:
        probe = probe_meta_fb(page_id, token, check_permissions=False, timeout=20)
        page_name = probe["page_name"]
        has_page_token = probe["has_page_access_token"]
        errors.extend(probe["errors"])

    ready = bool(page_id and token and not collision_blocked and (not verify_live or has_page_token) and not errors)
    return {
        "has_fb_page_id": bool(page_id),
        "fb_page_id": page_id or None,
        "page_name": page_name,
        "has_page_access_token": has_page_token,
        "collision_blocked": collision_blocked,
        "ready_to_upload": ready,
        "errors": errors,
    }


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
    load_zinker_env()
    preset_url = str(video_url or "").strip()
    vpath = Path(video_path) if video_path else None
    if not preset_url and (vpath is None or not vpath.exists()):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    lock = verify_instagram_lock(verify_live=False)
    if lock["collision_blocked"] or (not lock["ready_to_upload"] and not preset_url.startswith(("http://", "https://"))):
        raise RuntimeError("Zinker Instagram upload blocked/not ready: " + "; ".join(lock["errors"]))

    formatted_caption = format_zinker_reel_caption(
        caption, episode=episode, story=story, platform="instagram"
    )
    return upload_instagram_reel(
        ig_user_id=get_zinker_setting("ZINKER_IG_USER_ID", ""),
        access_token=get_zinker_setting("ZINKER_META_ACCESS_TOKEN", ""),
        video_path=video_path,
        caption=formatted_caption,
        share_to_feed=share_to_feed,
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
        video_url=video_url,
        cloudinary_url=get_zinker_setting("ZINKER_CLOUDINARY_URL", ""),
        public_media_base_url=get_zinker_setting("ZINKER_PUBLIC_MEDIA_BASE_URL", ""),
        tmp_prefix="zinker_tmp",
        cloudinary_var_name="ZINKER_CLOUDINARY_URL",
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
    load_zinker_env()
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    fb_cfg = check_zinker_facebook_config(verify_live=True)
    if fb_cfg["collision_blocked"] or not fb_cfg["ready_to_upload"]:
        raise RuntimeError("Zinker Facebook upload blocked/not ready: " + "; ".join(fb_cfg["errors"]))

    formatted_description = format_zinker_reel_caption(
        description, episode=episode, story=story, platform="facebook"
    )
    clean_title = _strip_names(title)[:255] if title else None
    out = upload_facebook_reel(
        fb_page_id=get_zinker_setting("ZINKER_FB_PAGE_ID", ""),
        access_token=get_zinker_setting("ZINKER_META_ACCESS_TOKEN", ""),
        video_path=vpath,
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
