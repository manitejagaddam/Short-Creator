"""Facebook Page Reels Graph API v21.0 uploader.

Uses only Python stdlib + installed `requests` (zero new pip dependencies).
Never prints or logs META_ACCESS_TOKEN or Page access tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import load_env  # noqa: E402
from demo_short.pipeline_logger import get_logger, log_event  # noqa: E402

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"


def _fetch_page_info(page_id: str, user_token: str) -> tuple[dict[str, Any], str | None]:
    resp = requests.get(
        f"{GRAPH_API_BASE}/{page_id}",
        params={"fields": "id,name,access_token", "access_token": user_token},
        timeout=20,
    )
    if not resp.ok:
        err = resp.json().get("error", {}).get("message", resp.text[:200])
        return {}, f"Page lookup HTTP {resp.status_code}: {err}"
    return resp.json(), None


def _check_permissions(user_token: str) -> tuple[dict[str, str], str | None]:
    resp = requests.get(
        f"{GRAPH_API_BASE}/me/permissions",
        params={"access_token": user_token},
        timeout=20,
    )
    if not resp.ok:
        err = resp.json().get("error", {}).get("message", resp.text[:200])
        return {}, f"Permissions lookup HTTP {resp.status_code}: {err}"
    perms: dict[str, str] = {}
    for item in resp.json().get("data", []):
        if isinstance(item, dict) and item.get("permission"):
            perms[str(item["permission"])] = str(item.get("status", ""))
    return perms, None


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
        perms, perm_err = _check_permissions(meta_token)
        if perm_err:
            report["errors"].append(perm_err)
        else:
            has_manage = perms.get("pages_manage_posts") == "granted"
            report["has_pages_manage_posts"] = has_manage
            if not has_manage:
                report["errors"].append("Missing granted permission: pages_manage_posts")

        page_data, page_err = _fetch_page_info(page_id, meta_token)
        if page_err:
            report["errors"].append(page_err)
        else:
            report["page_name"] = page_data.get("name")
            has_ptok = bool(page_data.get("access_token"))
            report["has_page_access_token"] = has_ptok
            if not has_ptok:
                report["errors"].append("Page lookup succeeded but returned no Page access_token")

        report["ready_to_upload"] = bool(
            report["has_pages_manage_posts"] and report["has_page_access_token"]
        )

    return report


def upload_facebook_reel(
    video_path: Path | str,
    description: str,
    title: str | None = None,
    scheduled_publish_time: int | None = None,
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
    page_data, page_err = _fetch_page_info(page_id, user_token)
    if page_err or not page_data.get("access_token"):
        raise RuntimeError(page_err or "Failed to obtain Page access_token")
    page_token = str(page_data["access_token"])

    # Step 1: Start Reel upload session
    start_resp = requests.post(
        f"{GRAPH_API_BASE}/{page_id}/video_reels",
        params={"upload_phase": "start", "access_token": page_token},
        timeout=30,
    )
    if not start_resp.ok:
        raise RuntimeError(f"FB video_reels start failed ({start_resp.status_code}): {start_resp.text[:300]}")
    start_data = start_resp.json()
    video_id = str(start_data["video_id"])
    upload_url = str(start_data["upload_url"])

    # Step 2: Binary upload to rupload.facebook.com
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

    # Step 3: Finish & publish (or schedule) Reel
    now_ts = int(time.time())
    use_schedule = scheduled_publish_time is not None and scheduled_publish_time >= (now_ts + 600)
    fin_params: dict[str, Any] = {
        "upload_phase": "finish",
        "video_id": video_id,
        "video_state": "SCHEDULED" if use_schedule else "PUBLISHED",
        "description": description[:2200],
        "access_token": page_token,
    }
    if use_schedule:
        fin_params["scheduled_publish_time"] = str(scheduled_publish_time)
    if title:
        fin_params["title"] = title[:255]

    fin_resp = requests.post(
        f"{GRAPH_API_BASE}/{page_id}/video_reels",
        params=fin_params,
        timeout=60,
    )
    if not fin_resp.ok:
        raise RuntimeError(f"FB video_reels finish failed ({fin_resp.status_code}): {fin_resp.text[:300]}")

    out: dict[str, str] = {"video_id": video_id, "url": f"https://www.facebook.com/reel/{video_id}"}
    if use_schedule:
        out["scheduled_publish_time"] = str(scheduled_publish_time)
    log_event(
        "facebook.upload",
        status="ok",
        details={"video_id": video_id, "url": out["url"], "scheduled": use_schedule},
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
