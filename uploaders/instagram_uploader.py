"""Instagram Reels Graph API v21.0 uploader with Cloudinary or public URL hosting.

Uses only Python stdlib + installed `requests` (zero new pip dependencies).
Never prints META_ACCESS_TOKEN or CLOUDINARY_URL secrets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import load_env  # noqa: E402
from demo_short.pipeline_logger import get_logger, log_event  # noqa: E402

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def _parse_cloudinary_url(raw_url: str) -> dict[str, str]:
    parsed = urllib.parse.urlparse(raw_url.strip())
    if parsed.scheme != "cloudinary" or not parsed.username or not parsed.password or not parsed.hostname:
        raise ValueError("CLOUDINARY_URL must match cloudinary://<api_key>:<api_secret>@<cloud_name>")
    return {
        "api_key": urllib.parse.unquote(parsed.username),
        "api_secret": urllib.parse.unquote(parsed.password),
        "cloud_name": parsed.hostname,
    }


def _cloudinary_sign(params: dict[str, Any], api_secret: str) -> str:
    sorted_pairs = "&".join(f"{k}={params[k]}" for k in sorted(params) if params[k] is not None and params[k] != "")
    payload = f"{sorted_pairs}{api_secret}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()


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
        try:
            resp = requests.get(
                f"{GRAPH_API_BASE}/{ig_user_id}",
                params={"fields": "id,username", "access_token": meta_token},
                timeout=15,
            )
            if not resp.ok:
                live_ok = False
                err_msg = resp.json().get("error", {}).get("message", resp.text[:160])
                errors.append(f"Instagram Graph API HTTP {resp.status_code}: {err_msg}")
        except Exception as exc:
            live_ok = False
            errors.append(f"Instagram live check error: {exc}")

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
    timestamp = int(time.time())
    resolved_public_id = public_id or f"kids_shorts_tmp/{media_path.stem}_{timestamp}"
    sign_params: dict[str, Any] = {"public_id": resolved_public_id, "timestamp": timestamp}
    if overwrite:
        sign_params["overwrite"] = "true"
    if invalidate:
        sign_params["invalidate"] = "true"
    signature = _cloudinary_sign(sign_params, cfg["api_secret"])

    url = f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/{resource_type}/upload"
    mime = "video/mp4" if resource_type == "video" else ("image/png" if media_path.suffix.lower() == ".png" else "image/jpeg")
    form_data = {
        "api_key": cfg["api_key"],
        "timestamp": str(timestamp),
        "public_id": resolved_public_id,
        "signature": signature,
    }
    if overwrite:
        form_data["overwrite"] = "true"
    if invalidate:
        form_data["invalidate"] = "true"
    with open(media_path, "rb") as mf:
        resp = requests.post(
            url,
            data=form_data,
            files={"file": (media_path.name, mf, mime)},
            timeout=180,
        )
    if not resp.ok:
        raise RuntimeError(f"Cloudinary {resource_type} upload failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    return data["secure_url"], data["public_id"]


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


def _delete_from_cloudinary(public_id: str, cfg: dict[str, str], resource_type: str = "video") -> bool:
    timestamp = int(time.time())
    sign_params = {"public_id": public_id, "timestamp": timestamp}
    signature = _cloudinary_sign(sign_params, cfg["api_secret"])
    url = f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/{resource_type}/destroy"
    resp = requests.post(
        url,
        data={
            "api_key": cfg["api_key"],
            "timestamp": str(timestamp),
            "public_id": public_id,
            "signature": signature,
            "resource_type": resource_type,
        },
        timeout=30,
    )
    if not resp.ok:
        return False
    res_status = str(resp.json().get("result", "")).lower()
    return res_status in {"ok", "not found"}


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

    ig_user_id = os.getenv("IG_USER_ID", "").strip()
    access_token = os.getenv("META_ACCESS_TOKEN", "").strip()
    cloudinary_raw = os.getenv("CLOUDINARY_URL", "").strip()
    public_base = os.getenv("PUBLIC_MEDIA_BASE_URL", "").strip()

    cloudinary_cfg: dict[str, str] | None = None
    tmp_public_id: str | None = None
    tmp_cover_public_id: str | None = None
    cover_url: str | None = None

    if preset_url.startswith(("http://", "https://")):
        resolved_video_url = preset_url
        if cloudinary_raw and cover_path and Path(cover_path).exists():
            cloudinary_cfg = _parse_cloudinary_url(cloudinary_raw)
            cover_url, tmp_cover_public_id = _upload_to_cloudinary(Path(cover_path), cloudinary_cfg, resource_type="image")
    elif cloudinary_raw and vpath is not None:
        cloudinary_cfg = _parse_cloudinary_url(cloudinary_raw)
        resolved_video_url, tmp_public_id = _upload_to_cloudinary(vpath, cloudinary_cfg, resource_type="video")
        if cover_path and Path(cover_path).exists():
            cover_url, tmp_cover_public_id = _upload_to_cloudinary(Path(cover_path), cloudinary_cfg, resource_type="image")
    elif vpath is not None:
        resolved_video_url = f"{public_base.rstrip('/')}/{urllib.parse.quote(vpath.name)}"
        if cover_path and Path(cover_path).exists():
            cover_url = f"{public_base.rstrip('/')}/{urllib.parse.quote(Path(cover_path).name)}"
    else:
        raise ValueError("Either video_path or video_url must be provided for upload_reel.")

    try:
        # Step 1: Create Reels media container
        media_payload: dict[str, Any] = {
            "media_type": "REELS",
            "video_url": resolved_video_url,
            "caption": caption[:2200],
            "share_to_feed": "true" if share_to_feed else "false",
            "access_token": access_token,
        }
        if cover_url:
            media_payload["cover_url"] = cover_url
        else:
            media_payload["thumb_offset"] = 0

        create_resp = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media",
            data=media_payload,
            timeout=30,
        )
        if not create_resp.ok:
            raise RuntimeError(f"IG media container creation failed ({create_resp.status_code}): {create_resp.text[:400]}")
        creation_id = create_resp.json()["id"]

        # Step 2: Poll container status until FINISHED
        deadline = time.monotonic() + poll_timeout
        while True:
            status_resp = requests.get(
                f"{GRAPH_API_BASE}/{creation_id}",
                params={"fields": "status_code,status", "access_token": access_token},
                timeout=30,
            )
            if not status_resp.ok:
                raise RuntimeError(f"IG status poll failed ({status_resp.status_code}): {status_resp.text[:300]}")
            sdata = status_resp.json()
            code = sdata.get("status_code", "")
            if code == "FINISHED":
                break
            if code in {"ERROR", "EXPIRED"}:
                raise RuntimeError(f"IG media processing failed ({code}): {sdata.get('status')}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for IG container {creation_id} (last status={code})")
            time.sleep(poll_interval)

        # Step 3: Publish Reel
        pub_resp = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30,
        )
        if not pub_resp.ok:
            raise RuntimeError(f"IG media_publish failed ({pub_resp.status_code}): {pub_resp.text[:400]}")
        media_id = pub_resp.json()["id"]

        # Step 4: Fetch permalink
        link_resp = requests.get(
            f"{GRAPH_API_BASE}/{media_id}",
            params={"fields": "permalink", "access_token": access_token},
            timeout=30,
        )
        permalink = ""
        if link_resp.ok:
            permalink = link_resp.json().get("permalink", "")

        out = {"media_id": media_id, "url": permalink}
        log_event("instagram.upload", status="ok", details={"media_id": media_id, "url": permalink, "hosting_mode": cfg_status["hosting_mode"]})
        get_logger("instagram_uploader").info("Uploaded Reel: %s", permalink or media_id)
        return out
    finally:
        if cloudinary_cfg and tmp_public_id:
            try:
                _delete_from_cloudinary(tmp_public_id, cloudinary_cfg, resource_type="video")
            except Exception:
                pass
        if cloudinary_cfg and tmp_cover_public_id:
            try:
                _delete_from_cloudinary(tmp_cover_public_id, cloudinary_cfg, resource_type="image")
            except Exception:
                pass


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
