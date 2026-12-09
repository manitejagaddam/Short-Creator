"""Shared Cloudinary & Meta Graph API v21.0 Reels helpers.

Strictly credential-isolated: every function accepts explicit `access_token`,
`ig_user_id` / `fb_page_id`, and `cloudinary_url` / `cfg` arguments and never reads
environment files or `os.environ`.
"""

from __future__ import annotations

import hashlib
import time
import urllib.parse
from pathlib import Path
from typing import Any

import requests

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def parse_cloudinary_url(raw_url: str, var_name: str = "CLOUDINARY_URL") -> dict[str, str]:
    """Parse `cloudinary://<api_key>:<api_secret>@<cloud_name>` into credential parts."""
    parsed = urllib.parse.urlparse(raw_url.strip())
    if parsed.scheme != "cloudinary" or not parsed.username or not parsed.password or not parsed.hostname:
        raise ValueError(f"{var_name} must match cloudinary://<api_key>:<api_secret>@<cloud_name>")
    return {
        "api_key": urllib.parse.unquote(parsed.username),
        "api_secret": urllib.parse.unquote(parsed.password),
        "cloud_name": parsed.hostname,
    }


def cloudinary_sign(params: dict[str, Any], api_secret: str) -> str:
    """Compute Cloudinary SHA-1 upload/destroy signature from sorted parameters."""
    sorted_pairs = "&".join(
        f"{k}={params[k]}"
        for k in sorted(params)
        if params[k] is not None and params[k] != ""
    )
    payload = f"{sorted_pairs}{api_secret}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()


def upload_to_cloudinary(
    media_path: Path | str,
    cfg: dict[str, str],
    resource_type: str = "video",
    public_id: str | None = None,
    overwrite: bool = False,
    invalidate: bool = False,
    default_prefix: str = "shorts_tmp",
) -> tuple[str, str]:
    """Upload a local video or image file to Cloudinary and return `(secure_url, public_id)`."""
    mpath = Path(media_path)
    timestamp = int(time.time())
    resolved_public_id = public_id or f"{default_prefix}/{mpath.stem}_{timestamp}"
    sign_params: dict[str, Any] = {"public_id": resolved_public_id, "timestamp": timestamp}
    if overwrite:
        sign_params["overwrite"] = "true"
    if invalidate:
        sign_params["invalidate"] = "true"
    signature = cloudinary_sign(sign_params, cfg["api_secret"])

    url = f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/{resource_type}/upload"
    if resource_type == "video":
        mime = "video/mp4"
    elif mpath.suffix.lower() == ".png":
        mime = "image/png"
    else:
        mime = "image/jpeg"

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

    with open(mpath, "rb") as mf:
        resp = requests.post(
            url,
            data=form_data,
            files={"file": (mpath.name, mf, mime)},
            timeout=180,
        )
    if not resp.ok:
        raise RuntimeError(f"Cloudinary {resource_type} upload failed ({resp.status_code}): {resp.text[:300]}")
    data = resp.json()
    return str(data["secure_url"]), str(data["public_id"])


def delete_from_cloudinary(
    public_id: str,
    cfg: dict[str, str],
    resource_type: str = "video",
) -> bool:
    """Destroy an asset in Cloudinary by `public_id`. Returns True if deleted or absent."""
    timestamp = int(time.time())
    sign_params = {"public_id": public_id, "timestamp": timestamp}
    signature = cloudinary_sign(sign_params, cfg["api_secret"])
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


def probe_meta_ig(
    ig_user_id: str,
    access_token: str,
    timeout: int = 15,
) -> tuple[dict[str, Any], str | None]:
    """Verify an Instagram Graph API account using explicit `ig_user_id` and `access_token`."""
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{ig_user_id}",
            params={"fields": "id,username", "access_token": access_token},
            timeout=timeout,
        )
        if not resp.ok:
            try:
                err_msg = resp.json().get("error", {}).get("message", resp.text[:160])
            except Exception:
                err_msg = resp.text[:160]
            return {}, f"Instagram Graph API HTTP {resp.status_code}: {err_msg}"
        return resp.json(), None
    except Exception as exc:
        return {}, f"Instagram live check error: {exc}"


def fetch_fb_page_info(
    fb_page_id: str,
    access_token: str,
    timeout: int = 20,
) -> tuple[dict[str, Any], str | None]:
    """Fetch Facebook Page metadata (`id`, `name`, `access_token`) from Graph API v21.0."""
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{fb_page_id}",
            params={"fields": "id,name,access_token", "access_token": access_token},
            timeout=timeout,
        )
        if not resp.ok:
            try:
                err = resp.json().get("error", {}).get("message", resp.text[:200])
            except Exception:
                err = resp.text[:200]
            return {}, f"Page lookup HTTP {resp.status_code}: {err}"
        return resp.json(), None
    except Exception as exc:
        return {}, f"Page lookup error: {exc}"


def check_fb_permissions(
    access_token: str,
    timeout: int = 20,
) -> tuple[dict[str, str], str | None]:
    """Fetch granted Meta permissions for the supplied user `access_token`."""
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/me/permissions",
            params={"access_token": access_token},
            timeout=timeout,
        )
        if not resp.ok:
            try:
                err = resp.json().get("error", {}).get("message", resp.text[:200])
            except Exception:
                err = resp.text[:200]
            return {}, f"Permissions lookup HTTP {resp.status_code}: {err}"
        perms: dict[str, str] = {}
        for item in resp.json().get("data", []):
            if isinstance(item, dict) and item.get("permission"):
                perms[str(item["permission"])] = str(item.get("status", ""))
        return perms, None
    except Exception as exc:
        return {}, f"Permissions lookup error: {exc}"


def probe_meta_fb(
    fb_page_id: str,
    access_token: str,
    *,
    check_permissions: bool = False,
    timeout: int = 20,
) -> dict[str, Any]:
    """Probe Facebook Page access token and optional `pages_manage_posts` permission."""
    errors: list[str] = []
    has_pages_manage_posts = False
    if check_permissions:
        perms, perm_err = check_fb_permissions(access_token, timeout=timeout)
        if perm_err:
            errors.append(perm_err)
        else:
            has_pages_manage_posts = perms.get("pages_manage_posts") == "granted"
            if not has_pages_manage_posts:
                errors.append("Missing granted permission: pages_manage_posts")

    page_data, page_err = fetch_fb_page_info(fb_page_id, access_token, timeout=timeout)
    page_name: str | None = None
    page_token = ""
    if page_err:
        errors.append(page_err)
    else:
        page_name = page_data.get("name")
        page_token = str(page_data.get("access_token") or "")
        if not page_token:
            errors.append("Page lookup succeeded but returned no Page access_token")

    return {
        "page_name": page_name,
        "page_access_token": page_token or None,
        "has_page_access_token": bool(page_token),
        "has_pages_manage_posts": has_pages_manage_posts,
        "errors": errors,
    }


def upload_instagram_reel(
    *,
    ig_user_id: str,
    access_token: str,
    video_path: Path | str | None,
    caption: str,
    cover_path: Path | str | None = None,
    share_to_feed: bool = True,
    poll_interval: float = 5.0,
    poll_timeout: float = 180.0,
    video_url: str | None = None,
    cloudinary_url: str = "",
    public_media_base_url: str = "",
    tmp_prefix: str = "shorts_tmp",
    cloudinary_var_name: str = "CLOUDINARY_URL",
) -> dict[str, str]:
    """Upload a vertical video as an Instagram Reel via Graph API v21.0 using explicit creds."""
    preset_url = str(video_url or "").strip()
    vpath = Path(video_path) if video_path else None
    if not preset_url and (vpath is None or not vpath.exists()):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    cloudinary_raw = (cloudinary_url or "").strip()
    public_base = (public_media_base_url or "").strip()

    cloudinary_cfg: dict[str, str] | None = None
    tmp_public_id: str | None = None
    tmp_cover_public_id: str | None = None
    cover_url: str | None = None

    if preset_url.startswith(("http://", "https://")):
        resolved_video_url = preset_url
        if cloudinary_raw and cover_path and Path(cover_path).exists():
            cloudinary_cfg = parse_cloudinary_url(cloudinary_raw, var_name=cloudinary_var_name)
            cover_url, tmp_cover_public_id = upload_to_cloudinary(
                Path(cover_path),
                cloudinary_cfg,
                resource_type="image",
                default_prefix=tmp_prefix,
            )
    elif cloudinary_raw and vpath is not None:
        cloudinary_cfg = parse_cloudinary_url(cloudinary_raw, var_name=cloudinary_var_name)
        resolved_video_url, tmp_public_id = upload_to_cloudinary(
            vpath,
            cloudinary_cfg,
            resource_type="video",
            default_prefix=tmp_prefix,
        )
        if cover_path and Path(cover_path).exists():
            cover_url, tmp_cover_public_id = upload_to_cloudinary(
                Path(cover_path),
                cloudinary_cfg,
                resource_type="image",
                default_prefix=tmp_prefix,
            )
    elif vpath is not None and public_base:
        resolved_video_url = f"{public_base.rstrip('/')}/{urllib.parse.quote(vpath.name)}"
        if cover_path and Path(cover_path).exists():
            cover_url = f"{public_base.rstrip('/')}/{urllib.parse.quote(Path(cover_path).name)}"
    elif vpath is not None:
        raise RuntimeError("Missing CLOUDINARY_URL or PUBLIC_MEDIA_BASE_URL for public video URL")
    else:
        raise ValueError("Either video_path or video_url must be provided for upload_instagram_reel.")

    try:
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
        creation_id = str(create_resp.json()["id"])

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

        pub_resp = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30,
        )
        if not pub_resp.ok:
            raise RuntimeError(f"IG media_publish failed ({pub_resp.status_code}): {pub_resp.text[:400]}")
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
                delete_from_cloudinary(tmp_public_id, cloudinary_cfg, resource_type="video")
            except Exception:
                pass
        if cloudinary_cfg and tmp_cover_public_id:
            try:
                delete_from_cloudinary(tmp_cover_public_id, cloudinary_cfg, resource_type="image")
            except Exception:
                pass


def upload_facebook_reel(
    *,
    fb_page_id: str,
    access_token: str,
    video_path: Path | str,
    description: str,
    title: str | None = None,
    scheduled_publish_time: int | None = None,
) -> dict[str, str]:
    """Upload a vertical video as a Facebook Page Reel via Graph API v21.0 using explicit creds."""
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    page_data, page_err = fetch_fb_page_info(fb_page_id, access_token, timeout=20)
    if page_err or not page_data.get("access_token"):
        raise RuntimeError(page_err or "Failed to obtain Page access_token")
    page_token = str(page_data["access_token"])

    start_resp = requests.post(
        f"{GRAPH_API_BASE}/{fb_page_id}/video_reels",
        params={"upload_phase": "start", "access_token": page_token},
        timeout=30,
    )
    if not start_resp.ok:
        raise RuntimeError(f"FB video_reels start failed ({start_resp.status_code}): {start_resp.text[:300]}")
    start_data = start_resp.json()
    video_id = str(start_data["video_id"])
    upload_url = str(start_data["upload_url"])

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
        raise RuntimeError(f"FB rupload binary upload failed ({bin_resp.status_code}): {bin_resp.text[:300]}")

    now_ts = int(time.time())
    use_schedule = scheduled_publish_time is not None and scheduled_publish_time >= (now_ts + 600)
    fin_params: dict[str, Any] = {
        "upload_phase": "finish",
        "video_id": video_id,
        "video_state": "SCHEDULED" if use_schedule else "PUBLISHED",
        "description": description[:2200],
        "access_token": page_token,
    }
    if use_schedule and scheduled_publish_time is not None:
        fin_params["scheduled_publish_time"] = str(scheduled_publish_time)
    if title:
        fin_params["title"] = title[:255]

    fin_resp = requests.post(
        f"{GRAPH_API_BASE}/{fb_page_id}/video_reels",
        params=fin_params,
        timeout=60,
    )
    if not fin_resp.ok:
        raise RuntimeError(f"FB video_reels finish failed ({fin_resp.status_code}): {fin_resp.text[:300]}")

    out: dict[str, str] = {"video_id": video_id, "url": f"https://www.facebook.com/reel/{video_id}"}
    if use_schedule:
        out["scheduled_publish_time"] = str(scheduled_publish_time)
    return out
