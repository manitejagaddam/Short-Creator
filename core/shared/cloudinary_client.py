"""Shared Cloudinary & Meta Graph API v21.0 Reels helpers.

Strictly credential-isolated: every function accepts explicit `access_token`,
`ig_user_id` / `fb_page_id`, and `cloudinary_url` / `cfg` arguments and never reads
environment files or `os.environ`.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

import requests

from core.shared.util import GRAPH_API_BASE  # single Graph API version constant

logger = logging.getLogger(__name__)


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
        mf_size = mf.tell()
    if not resp.ok:
        raise RuntimeError(f"Cloudinary {resource_type} upload failed ({resp.status_code}): {resp.text[:300]}")
    from core.monitoring.events import record
    record("media_out", mf_size)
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
            return {}, f"Instagram Graph API HTTP {resp.status_code}: {_redact_meta_error(err_msg, access_token)}"
        return resp.json(), None
    except Exception as exc:
        return {}, f"Instagram live check error: {_redact_meta_error(exc, access_token)}"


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
            return {}, f"Page lookup HTTP {resp.status_code}: {_redact_meta_error(err, access_token)}"
        return resp.json(), None
    except Exception as exc:
        return {}, f"Page lookup error: {_redact_meta_error(exc, access_token)}"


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
            return {}, f"Permissions lookup HTTP {resp.status_code}: {_redact_meta_error(err, access_token)}"
        perms: dict[str, str] = {}
        for item in resp.json().get("data", []):
            if isinstance(item, dict) and item.get("permission"):
                perms[str(item["permission"])] = str(item.get("status", ""))
        return perms, None
    except Exception as exc:
        return {}, f"Permissions lookup error: {_redact_meta_error(exc, access_token)}"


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


class InstagramNotPublished(RuntimeError):
    """The Graph publish endpoint has definitely not been called."""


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
            try:
                cloudinary_cfg = parse_cloudinary_url(cloudinary_raw, var_name=cloudinary_var_name)
                cover_url, tmp_cover_public_id = upload_to_cloudinary(
                    Path(cover_path),
                    cloudinary_cfg,
                    resource_type="image",
                    default_prefix=tmp_prefix,
                )
            except Exception as exc:
                logger.warning(
                    "IG cover upload to Cloudinary failed (%s); falling back to thumb_offset=0",
                    type(exc).__name__,
                )
                cloudinary_cfg = None
                cover_url = None
                tmp_cover_public_id = None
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

    publish_started = False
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
            raise RuntimeError(
                f"IG media container creation failed ({create_resp.status_code}): "
                f"{_redact_meta_error(create_resp.text, access_token)}"
            )
        creation_id = str(create_resp.json()["id"])

        deadline = time.monotonic() + poll_timeout
        while True:
            try:
                status_resp = requests.get(
                    f"{GRAPH_API_BASE}/{creation_id}",
                    params={"fields": "status_code,status", "access_token": access_token},
                    timeout=30,
                )
            except requests.RequestException as exc:
                raise RuntimeError(
                    f"IG status poll error: {_redact_meta_error(exc, access_token)}"
                ) from None
            if not status_resp.ok:
                raise RuntimeError(
                    f"IG status poll failed ({status_resp.status_code}): "
                    f"{_redact_meta_error(status_resp.text, access_token)}"
                )
            sdata = status_resp.json()
            code = sdata.get("status_code", "")
            if code == "FINISHED":
                break
            if code in {"ERROR", "EXPIRED"}:
                raise RuntimeError(
                    f"IG media processing failed ({code}): "
                    f"{_redact_meta_error(sdata.get('status'), access_token)}"
                )
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for IG container {creation_id} (last status={code})")
            time.sleep(poll_interval)

        publish_started = True
        pub_resp = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
            data={"creation_id": creation_id, "access_token": access_token},
            timeout=30,
        )
        if not pub_resp.ok:
            raise RuntimeError(
                f"IG media_publish failed ({pub_resp.status_code}): "
                f"{_redact_meta_error(pub_resp.text, access_token)}"
            )
        media_id = str(pub_resp.json()["id"])

        if not media_id or media_id == "None":
            raise RuntimeError("Missing published Instagram media ID")
        # Publication is confirmed. A failed optional lookup must not lose the receipt.
        permalink = ""
        try:
            link_resp = requests.get(
                f"{GRAPH_API_BASE}/{media_id}",
                params={"fields": "permalink", "access_token": access_token},
                timeout=30,
            )
            if link_resp.ok:
                permalink = str(link_resp.json().get("permalink") or "")
        except (requests.RequestException, ValueError, AttributeError):
            logger.warning("Instagram permalink unavailable; keeping confirmed media ID")
        return {"media_id": media_id, "url": permalink or f"https://www.instagram.com/reel/{media_id}/"}
    except Exception as exc:
        if publish_started:
            raise
        raise InstagramNotPublished(_redact_meta_error(exc, access_token)) from None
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
        data={"upload_phase": "start", "access_token": page_token},
        timeout=30,
    )
    if not start_resp.ok:
        raise RuntimeError(
            f"FB video_reels start failed ({start_resp.status_code}): "
            f"{_redact_meta_error(start_resp.text, page_token)}"
        )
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
        raise RuntimeError(
            f"FB rupload binary upload failed ({bin_resp.status_code}): "
            f"{_redact_meta_error(bin_resp.text, page_token)}"
        )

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
        data=fin_params,
        timeout=60,
    )
    if not fin_resp.ok:
        raise RuntimeError(
            f"FB video_reels finish failed ({fin_resp.status_code}): "
            f"{_redact_meta_error(fin_resp.text, page_token)}"
        )

    out: dict[str, str] = {"video_id": video_id, "url": f"https://www.facebook.com/reel/{video_id}"}
    if use_schedule:
        out["scheduled_publish_time"] = str(scheduled_publish_time)
    return out


DEFAULT_FB_PAGE_INSIGHT_METRICS: tuple[str, ...] = (
    "page_post_engagements",
    "page_views_total",
    "page_follows",
    "page_video_views",
)


def _redact_meta_error(raw: Any, token: str = "") -> str:
    """Redact Meta access tokens and credentials from HTTP/network exception messages."""
    text = str(raw or "")
    tok = token.strip()
    if tok and len(tok) >= 6:
        text = text.replace(tok, "[REDACTED]")
        quoted_tok = urllib.parse.quote(tok, safe="")
        if quoted_tok != tok:
            text = text.replace(quoted_tok, "[REDACTED]")
    text = re.sub(r"access_token=[^&\s\"']+", "access_token=[REDACTED]", text)
    text = re.sub(r"EAA[0-9A-Za-z]{12,}", "[REDACTED_META_TOKEN]", text)
    return text[:240]


def _resolve_fb_page_token(fb_page_id: str, access_token: str, timeout: int = 15) -> tuple[str | None, str | None]:
    """Fetch Page access_token for `fb_page_id` using the parent User/Page token."""
    page_data, page_err = fetch_fb_page_info(fb_page_id, access_token, timeout=timeout)
    if page_err or not page_data.get("access_token"):
        return None, page_err or "Failed to resolve Facebook Page access_token"
    return str(page_data["access_token"]), None


def _safe_meta_comment_post(
    endpoint: str,
    params: dict[str, Any],
    timeout: int = 20,
) -> dict[str, Any]:
    """Post a Meta IG/FB comment cleanly, returning structured status even if unpermitted."""
    try:
        resp = requests.post(endpoint, data=params, timeout=timeout)
    except Exception as exc:
        return {"ok": False, "error": _redact_meta_error(exc, str(params.get("access_token") or "")), "permission_missing": False}
    if resp.ok:
        data = resp.json()
        cid = str(data.get("id") or "")
        return {"ok": True, "comment_id": cid}
    err_code = None
    try:
        err_code = (resp.json().get("error") or {}).get("code")
    except Exception:
        pass
    return {
        "ok": False,
        "status_code": resp.status_code,
        "error_code": err_code,
        "permission_missing": resp.status_code in {400, 403} and err_code in {10, 200},
        "error": _redact_meta_error(resp.text, str(params.get("access_token") or "")),
    }


def check_ig_publishing_limit(
    ig_user_id: str,
    access_token: str,
    *,
    timeout: int = 15,
) -> dict[str, Any]:
    """Read current 24h Instagram content publishing usage vs quota_total."""
    out: dict[str, Any] = {"ok": False, "quota_usage": None, "quota_total": None, "remaining": None}
    if not ig_user_id or not access_token:
        return out
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{ig_user_id}/content_publishing_limit",
            params={"fields": "config,quota_usage", "access_token": access_token},
            timeout=timeout,
        )
        if not resp.ok:
            out["status_code"] = resp.status_code
            out["error"] = _redact_meta_error(resp.text, access_token)
            return out
        rows = resp.json().get("data") or []
        first = rows[0] if rows and isinstance(rows[0], dict) else {}
        usage = int(first.get("quota_usage") or 0)
        cfg = first.get("config") or {}
        total = int(cfg.get("quota_total") or 100)
        out.update(
            {
                "ok": True,
                "quota_usage": usage,
                "quota_total": total,
                "remaining": max(0, total - usage),
                "quota_duration": int(cfg.get("quota_duration") or 86400),
            }
        )
    except Exception as exc:
        out["error"] = _redact_meta_error(exc, access_token)
    return out


def post_ig_media_comment(
    media_id: str,
    access_token: str,
    message: str,
    *,
    timeout: int = 20,
) -> dict[str, Any]:
    """Post a starter/reply comment on an IG media node (`instagram_manage_comments`)."""
    clean_msg = (message or "").strip()[:2200]
    if not media_id or not access_token or not clean_msg:
        return {"ok": False, "error": "Missing media_id, token, or message"}
    return _safe_meta_comment_post(
        f"{GRAPH_API_BASE}/{media_id}/comments",
        {"message": clean_msg, "access_token": access_token},
        timeout=timeout,
    )


def post_fb_video_comment(
    fb_page_id: str,
    access_token: str,
    video_id: str,
    message: str,
    *,
    timeout: int = 20,
) -> dict[str, Any]:
    """Post a starter/reply comment on a Facebook Reel/video (`pages_manage_engagement`)."""
    clean_msg = (message or "").strip()[:8000]
    if not fb_page_id or not access_token or not video_id or not clean_msg:
        return {"ok": False, "error": "Missing fb_page_id, video_id, token, or message"}
    page_token, page_err = _resolve_fb_page_token(fb_page_id, access_token, timeout=timeout)
    if not page_token:
        return {"ok": False, "error": page_err or "Missing FB page token"}
    return _safe_meta_comment_post(
        f"{GRAPH_API_BASE}/{video_id}/comments",
        {"message": clean_msg, "access_token": page_token},
        timeout=timeout,
    )


def fetch_fb_page_insights(
    fb_page_id: str,
    access_token: str,
    *,
    metrics: tuple[str, ...] = DEFAULT_FB_PAGE_INSIGHT_METRICS,
    period: str = "days_28",
    timeout: int = 20,
) -> dict[str, Any]:
    """Fetch current non-deprecated Facebook Page insights using the resolved Page token."""
    out: dict[str, Any] = {"ok": False, "period": period, "metrics": {}, "errors": []}
    if not fb_page_id or not access_token:
        out["errors"].append("Missing FB_PAGE_ID or META_ACCESS_TOKEN")
        return out
    page_token, page_err = _resolve_fb_page_token(fb_page_id, access_token, timeout=timeout)
    if not page_token:
        out["errors"].append(page_err or "Failed to obtain FB Page token")
        return out
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{fb_page_id}/insights",
            params={
                "metric": ",".join(metrics),
                "period": period,
                "access_token": page_token,
            },
            timeout=timeout,
        )
        if not resp.ok:
            out["errors"].append(
                f"FB page insights HTTP {resp.status_code}: {_redact_meta_error(resp.text, page_token)}"
            )
            return out
        for row in resp.json().get("data") or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "")
            vals = row.get("values") or []
            latest_val = (vals[-1] or {}).get("value") if vals and isinstance(vals[-1], dict) else 0
            out["metrics"][name] = latest_val
        out["ok"] = True
    except Exception as exc:
        out["errors"].append(_redact_meta_error(exc, page_token))
    return out


def fetch_ig_tags(
    ig_user_id: str,
    access_token: str,
    *,
    limit: int = 20,
    timeout: int = 20,
) -> dict[str, Any]:
    """Fetch media where the Instagram Business account has been tagged."""
    out: dict[str, Any] = {"ok": False, "items": [], "permission_missing": False, "error": None}
    if not ig_user_id or not access_token:
        out["error"] = "Missing IG_USER_ID or META_ACCESS_TOKEN"
        return out
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{ig_user_id}/tags",
            params={
                "fields": "id,caption,media_type,permalink,timestamp,username,like_count,comments_count",
                "limit": max(1, min(50, int(limit))),
                "access_token": access_token,
            },
            timeout=timeout,
        )
        if resp.ok:
            out["ok"] = True
            out["items"] = list(resp.json().get("data") or [])
        else:
            out["permission_missing"] = resp.status_code in {400, 403}
            out["error"] = f"HTTP {resp.status_code}: {_redact_meta_error(resp.text, access_token)}"
    except Exception as exc:
        out["error"] = _redact_meta_error(exc, access_token)
    return out


def fetch_fb_tagged(
    fb_page_id: str,
    access_token: str,
    *,
    limit: int = 20,
    timeout: int = 20,
) -> dict[str, Any]:
    """Fetch posts tagging the Facebook Page (`pages_manage_engagement` / Page token)."""
    out: dict[str, Any] = {"ok": False, "items": [], "permission_missing": False, "error": None}
    if not fb_page_id or not access_token:
        out["error"] = "Missing FB_PAGE_ID or META_ACCESS_TOKEN"
        return out
    page_token, page_err = _resolve_fb_page_token(fb_page_id, access_token, timeout=timeout)
    if not page_token:
        out["error"] = page_err
        return out
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{fb_page_id}/tagged",
            params={
                "fields": "id,message,permalink_url,created_time",
                "limit": max(1, min(50, int(limit))),
                "access_token": page_token,
            },
            timeout=timeout,
        )
        if resp.ok:
            out["ok"] = True
            out["items"] = list(resp.json().get("data") or [])
        else:
            out["permission_missing"] = resp.status_code in {400, 403}
            out["error"] = f"HTTP {resp.status_code}: {_redact_meta_error(resp.text, page_token)}"
    except Exception as exc:
        out["error"] = _redact_meta_error(exc, page_token)
    return out


def fetch_ig_conversations(
    ig_user_id: str,
    access_token: str,
    *,
    limit: int = 20,
    timeout: int = 20,
) -> dict[str, Any]:
    """Fetch recent Instagram Direct conversations (`instagram_manage_messages`)."""
    out: dict[str, Any] = {"ok": False, "conversations": [], "error": None}
    if not ig_user_id or not access_token:
        out["error"] = "Missing IG_USER_ID or META_ACCESS_TOKEN"
        return out
    try:
        resp = requests.get(
            f"{GRAPH_API_BASE}/{ig_user_id}/conversations",
            params={
                "platform": "instagram",
                "fields": "id,updated_time,participants,messages.limit(3){id,message,created_time,from}",
                "limit": max(1, min(25, int(limit))),
                "access_token": access_token,
            },
            timeout=timeout,
        )
        if resp.ok:
            out["ok"] = True
            out["conversations"] = list(resp.json().get("data") or [])
        else:
            out["error"] = f"HTTP {resp.status_code}: {_redact_meta_error(resp.text, access_token)}"
    except Exception as exc:
        out["error"] = _redact_meta_error(exc, access_token)
    return out


def _poll_ig_container(
    creation_id: str,
    access_token: str,
    *,
    poll_interval: float = 4.0,
    poll_timeout: float = 120.0,
) -> None:
    """Wait until an Instagram Graph API media container reaches FINISHED."""
    deadline = time.monotonic() + poll_timeout
    while time.monotonic() < deadline:
        try:
            st_resp = requests.get(
                f"{GRAPH_API_BASE}/{creation_id}",
                params={"fields": "status_code,status", "access_token": access_token},
                timeout=20,
            )
        except requests.RequestException as exc:
            raise RuntimeError(
                f"Instagram media container poll error: {_redact_meta_error(exc, access_token)}"
            ) from None
        if st_resp.ok:
            status_code = str(st_resp.json().get("status_code") or "").upper()
            if status_code == "FINISHED":
                return
            if status_code in {"ERROR", "EXPIRED"}:
                raise RuntimeError(
                    f"Instagram media container failed ({status_code}): "
                    f"{_redact_meta_error(st_resp.text, access_token)}"
                )
        time.sleep(poll_interval)
    raise RuntimeError(f"Instagram container {creation_id} timed out after {poll_timeout:.0f}s")


def publish_ig_story(
    *,
    ig_user_id: str,
    access_token: str,
    media_path: Path | str,
    is_video: bool = False,
    cloudinary_url: str = "",
    tmp_prefix: str = "ig_story_tmp",
    cloudinary_var_name: str = "CLOUDINARY_URL",
) -> dict[str, str]:
    """Publish a single Instagram Story image or video via temporary Cloudinary staging."""
    mpath = Path(media_path)
    if not mpath.is_file():
        raise FileNotFoundError(f"Story media not found: {mpath}")
    if not cloudinary_url:
        raise RuntimeError(f"Missing {cloudinary_var_name} for Instagram Story hosting.")
    cld_cfg = parse_cloudinary_url(cloudinary_url, var_name=cloudinary_var_name)
    rtype = "video" if is_video else "image"
    pub_url, tmp_id = upload_to_cloudinary(mpath, cld_cfg, resource_type=rtype, default_prefix=tmp_prefix)
    try:
        payload: dict[str, Any] = {"media_type": "STORIES", "access_token": access_token}
        payload["video_url" if is_video else "image_url"] = pub_url
        c_resp = requests.post(f"{GRAPH_API_BASE}/{ig_user_id}/media", data=payload, timeout=60)
        if not c_resp.ok:
            raise RuntimeError(
                f"IG Story container failed ({c_resp.status_code}): "
                f"{_redact_meta_error(c_resp.text, access_token)}"
            )
        cid = str(c_resp.json()["id"])
        _poll_ig_container(cid, access_token)
        p_resp = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
            data={"creation_id": cid, "access_token": access_token},
            timeout=60,
        )
        if not p_resp.ok:
            raise RuntimeError(
                f"IG Story publish failed ({p_resp.status_code}): "
                f"{_redact_meta_error(p_resp.text, access_token)}"
            )
        mid = str(p_resp.json()["id"])
        return {"media_id": mid}
    finally:
        if tmp_id:
            try:
                delete_from_cloudinary(tmp_id, cld_cfg, resource_type=rtype)
            except Exception:
                pass


def publish_ig_carousel(
    *,
    ig_user_id: str,
    access_token: str,
    image_paths: list[Path | str],
    caption: str,
    cloudinary_url: str = "",
    tmp_prefix: str = "ig_carousel_tmp",
    cloudinary_var_name: str = "CLOUDINARY_URL",
) -> dict[str, str]:
    """Publish a 2-10 slide Instagram Carousel post via temporary Cloudinary staging."""
    slides = [Path(p) for p in image_paths if Path(p).is_file()][:10]
    if len(slides) < 2:
        raise ValueError("Instagram Carousel requires at least 2 valid image slides.")
    if not cloudinary_url:
        raise RuntimeError(f"Missing {cloudinary_var_name} for Instagram Carousel hosting.")
    cld_cfg = parse_cloudinary_url(cloudinary_url, var_name=cloudinary_var_name)
    tmp_ids: list[str] = []
    child_ids: list[str] = []
    try:
        for slide in slides:
            url, pid = upload_to_cloudinary(slide, cld_cfg, resource_type="image", default_prefix=tmp_prefix)
            if pid:
                tmp_ids.append(pid)
            r_child = requests.post(
                f"{GRAPH_API_BASE}/{ig_user_id}/media",
                data={"image_url": url, "is_carousel_item": "true", "access_token": access_token},
                timeout=60,
            )
            if not r_child.ok:
                raise RuntimeError(
                    f"IG Carousel child failed ({r_child.status_code}): "
                    f"{_redact_meta_error(r_child.text, access_token)}"
                )
            child_ids.append(str(r_child.json()["id"]))

        r_parent = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media",
            data={
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "caption": (caption or "")[:2200],
                "access_token": access_token,
            },
            timeout=60,
        )
        if not r_parent.ok:
            raise RuntimeError(
                f"IG Carousel parent failed ({r_parent.status_code}): "
                f"{_redact_meta_error(r_parent.text, access_token)}"
            )
        parent_id = str(r_parent.json()["id"])
        _poll_ig_container(parent_id, access_token)
        r_pub = requests.post(
            f"{GRAPH_API_BASE}/{ig_user_id}/media_publish",
            data={"creation_id": parent_id, "access_token": access_token},
            timeout=60,
        )
        if not r_pub.ok:
            raise RuntimeError(
                f"IG Carousel publish failed ({r_pub.status_code}): "
                f"{_redact_meta_error(r_pub.text, access_token)}"
            )
        media_id = str(r_pub.json()["id"])
        try:
            l_resp = requests.get(
                f"{GRAPH_API_BASE}/{media_id}",
                params={"fields": "permalink", "access_token": access_token},
                timeout=20,
            )
        except requests.RequestException as exc:
            raise RuntimeError(
                f"IG Carousel permalink lookup error: {_redact_meta_error(exc, access_token)}"
            ) from None
        permalink = str(l_resp.json().get("permalink", "")) if l_resp.ok else ""
        if not permalink and media_id:
            permalink = f"https://www.instagram.com/p/{media_id}/"
        return {"media_id": media_id, "url": permalink}
    finally:
        for pid in tmp_ids:
            try:
                delete_from_cloudinary(pid, cld_cfg, resource_type="image")
            except Exception:
                pass
