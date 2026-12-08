"""Instagram Reels & optional Facebook Page Reels uploader for Zinker.

Strictly reads ZINKER_IG_USER_ID, ZINKER_FB_PAGE_ID, ZINKER_META_ACCESS_TOKEN,
ZINKER_CLOUDINARY_URL, and ZINKER_PUBLIC_MEDIA_BASE_URL, and blocks uploads if
account IDs collide with Tiny Genius.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.config import get_zinker_setting, load_zinker_env  # noqa: E402
from stickman.uploaders.auth_check import (  # noqa: E402
    _read_tiny_genius_env_value,
    verify_instagram_lock,
)

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def _parse_cloudinary_url(raw_url: str) -> dict[str, str]:
    parsed = urllib.parse.urlparse(raw_url.strip())
    if parsed.scheme != "cloudinary" or not parsed.username or not parsed.password or not parsed.hostname:
        raise ValueError("ZINKER_CLOUDINARY_URL must match cloudinary://<api_key>:<api_secret>@<cloud_name>")
    return {
        "api_key": urllib.parse.unquote(parsed.username),
        "api_secret": urllib.parse.unquote(parsed.password),
        "cloud_name": parsed.hostname,
    }


def _cloudinary_sign(params: dict[str, Any], api_secret: str) -> str:
    sorted_pairs = "&".join(f"{k}={params[k]}" for k in sorted(params) if params[k] is not None and params[k] != "")
    payload = f"{sorted_pairs}{api_secret}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()


def _upload_to_cloudinary(
    media_path: Path,
    cfg: dict[str, str],
    resource_type: str = "video",
    public_id: str | None = None,
    overwrite: bool = False,
    invalidate: bool = False,
) -> tuple[str, str]:
    timestamp = int(time.time())
    resolved_public_id = public_id or f"zinker_tmp/{media_path.stem}_{timestamp}"
    sign_params: dict[str, Any] = {"public_id": resolved_public_id, "timestamp": timestamp}
    if overwrite:
        sign_params["overwrite"] = "true"
    if invalidate:
        sign_params["invalidate"] = "true"
    signature = _cloudinary_sign(sign_params, cfg["api_secret"])

    url = f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/{resource_type}/upload"
    mime = "video/mp4" if resource_type == "video" else "image/jpeg"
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
        raise RuntimeError(f"Zinker Cloudinary upload failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    return str(data["secure_url"]), str(data["public_id"])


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
        try:
            resp = requests.get(
                f"{GRAPH_API_BASE}/{page_id}",
                params={"fields": "id,name,access_token", "access_token": token},
                timeout=20,
            )
            if resp.ok:
                data = resp.json()
                page_name = data.get("name")
                has_page_token = bool(data.get("access_token"))
                if not has_page_token:
                    errors.append("Facebook Page lookup returned no Page access_token")
            else:
                errors.append(f"FB page lookup failed ({resp.status_code}): {resp.text[:200]}")
        except Exception as exc:
            errors.append(f"FB live check failed: {exc}")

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


def upload_zinker_reel(
    video_path: Path | str | None,
    caption: str,
    share_to_feed: bool = True,
    poll_interval: float = 5.0,
    poll_timeout: float = 180.0,
    video_url: str | None = None,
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

    ig_user_id = get_zinker_setting("ZINKER_IG_USER_ID", "")
    access_token = get_zinker_setting("ZINKER_META_ACCESS_TOKEN", "")
    cloudinary_raw = get_zinker_setting("ZINKER_CLOUDINARY_URL", "")
    public_base = get_zinker_setting("ZINKER_PUBLIC_MEDIA_BASE_URL", "")

    cloudinary_cfg: dict[str, str] | None = None
    tmp_public_id: str | None = None
    if preset_url.startswith(("http://", "https://")):
        resolved_video_url = preset_url
    elif cloudinary_raw and vpath is not None:
        cloudinary_cfg = _parse_cloudinary_url(cloudinary_raw)
        resolved_video_url, tmp_public_id = _upload_to_cloudinary(vpath, cloudinary_cfg, resource_type="video")
    elif vpath is not None:
        resolved_video_url = f"{public_base.rstrip('/')}/{urllib.parse.quote(vpath.name)}"
    else:
        raise ValueError("Either video_path or video_url must be provided for upload_zinker_reel.")

    try:
        create_resp = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media",
            data={
                "media_type": "REELS",
                "video_url": resolved_video_url,
                "caption": caption[:2200],
                "share_to_feed": "true" if share_to_feed else "false",
                "thumb_offset": 0,
                "access_token": access_token,
            },
            timeout=30,
        )
        if not create_resp.ok:
            raise RuntimeError(f"Zinker IG container creation failed ({create_resp.status_code}): {create_resp.text[:400]}")
        creation_id = str(create_resp.json()["id"])

        deadline = time.monotonic() + poll_timeout
        while True:
            status_resp = requests.get(
                f"{GRAPH_API_BASE}/{creation_id}",
                params={"fields": "status_code,status", "access_token": access_token},
                timeout=30,
            )
            if not status_resp.ok:
                raise RuntimeError(f"Zinker IG status poll failed ({status_resp.status_code}): {status_resp.text[:300]}")
            sdata = status_resp.json()
            code = sdata.get("status_code", "")
            if code == "FINISHED":
                break
            if code in {"ERROR", "EXPIRED"}:
                raise RuntimeError(f"Zinker IG media failed ({code}): {sdata.get('status')}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for Zinker IG container {creation_id} (last={code})")
            time.sleep(poll_interval)

        pub_resp = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30,
        )
        if not pub_resp.ok:
            raise RuntimeError(f"Zinker IG publish failed ({pub_resp.status_code}): {pub_resp.text[:400]}")
        media_id = str(pub_resp.json()["id"])

        link_resp = requests.get(
            f"{GRAPH_API_BASE}/{media_id}",
            params={"fields": "permalink", "access_token": access_token},
            timeout=30,
        )
        permalink = str(link_resp.json().get("permalink", "")) if link_resp.ok else ""
        return {"media_id": media_id, "url": permalink}
    finally:
        if cloudinary_cfg and tmp_public_id:
            try:
                _delete_from_cloudinary(tmp_public_id, cloudinary_cfg, resource_type="video")
            except Exception:
                pass


def upload_zinker_fb_reel(
    video_path: Path | str,
    description: str,
    title: str | None = None,
    scheduled_publish_time: int | None = None,
) -> dict[str, str]:
    """Upload a vertical video as a Facebook Page Reel for Zinker."""
    load_zinker_env()
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    fb_cfg = check_zinker_facebook_config(verify_live=True)
    if fb_cfg["collision_blocked"] or not fb_cfg["ready_to_upload"]:
        raise RuntimeError("Zinker Facebook upload blocked/not ready: " + "; ".join(fb_cfg["errors"]))

    page_id = get_zinker_setting("ZINKER_FB_PAGE_ID", "")
    user_token = get_zinker_setting("ZINKER_META_ACCESS_TOKEN", "")
    page_resp = requests.get(
        f"{GRAPH_API_BASE}/{page_id}",
        params={"fields": "id,name,access_token", "access_token": user_token},
        timeout=20,
    )
    if not page_resp.ok or not page_resp.json().get("access_token"):
        raise RuntimeError("Failed to fetch Zinker FB Page access_token")
    page_token = str(page_resp.json()["access_token"])

    start_resp = requests.post(
        f"{GRAPH_API_BASE}/{page_id}/video_reels",
        params={"upload_phase": "start", "access_token": page_token},
        timeout=30,
    )
    if not start_resp.ok:
        raise RuntimeError(f"Zinker FB start failed ({start_resp.status_code}): {start_resp.text[:300]}")
    sdata = start_resp.json()
    video_id = str(sdata["video_id"])
    upload_url = str(sdata["upload_url"])

    file_size = vpath.stat().st_size
    with open(vpath, "rb") as vf:
        bin_resp = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {page_token}",
                "offset": "0",
                "file_size": str(file_size),
            },
            data=vf,
            timeout=300,
        )
    if not bin_resp.ok:
        raise RuntimeError(f"Zinker FB binary upload failed ({bin_resp.status_code}): {bin_resp.text[:300]}")

    now_ts = int(time.time())
    use_schedule = scheduled_publish_time is not None and scheduled_publish_time >= (now_ts + 600)
    fin_params: dict[str, Any] = {
        "upload_phase": "finish",
        "video_id": video_id,
        "video_state": "SCHEDULED" if use_schedule else "PUBLISHED",
        "description": description[:2200],
        "access_token": page_token,
    }
    if title:
        fin_params["title"] = title[:255]
    if use_schedule and scheduled_publish_time is not None:
        fin_params["scheduled_publish_time"] = int(scheduled_publish_time)

    fin_resp = requests.post(f"{GRAPH_API_BASE}/{page_id}/video_reels", params=fin_params, timeout=60)
    if not fin_resp.ok:
        raise RuntimeError(f"Zinker FB finish failed ({fin_resp.status_code}): {fin_resp.text[:300]}")
    return {"video_id": video_id, "url": f"https://www.facebook.com/reel/{video_id}"}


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
