"""Isolated Supabase REST/Storage sync for the Zinker stickman project.

Reads ONLY ZINKER_SUPABASE_* variables via `stickman.config.get_zinker_setting`
so Tiny Genius's Supabase database and storage bucket are never touched.
Safe non-blocking no-op when write credentials are unset.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.config import get_zinker_setting, load_zinker_env  # noqa: E402

DEFAULT_BUCKET = "zinker-media"
DEFAULT_TIMEOUT = 15

_TOKEN_CACHE: dict[str, Any] = {
    "access_token": "",
    "expires_at": 0.0,
}


def _cfg() -> dict[str, str]:
    load_zinker_env()
    return {
        "url": get_zinker_setting("ZINKER_SUPABASE_URL", "").rstrip("/"),
        "pub_key": get_zinker_setting("ZINKER_SUPABASE_PUBLISHABLE_KEY", ""),
        "secret_key": get_zinker_setting("ZINKER_SUPABASE_SECRET_KEY", ""),
        "email": get_zinker_setting("ZINKER_SUPABASE_ADMIN_EMAIL", ""),
        "password": get_zinker_setting("ZINKER_SUPABASE_ADMIN_PASSWORD", ""),
        "bucket": get_zinker_setting("ZINKER_SUPABASE_STORAGE_BUCKET", DEFAULT_BUCKET) or DEFAULT_BUCKET,
    }


def is_configured() -> bool:
    c = _cfg()
    return bool(c["url"] and (c["pub_key"] or c["secret_key"]))


def _fetch_password_jwt(c: dict[str, str]) -> str:
    now = time.time()
    cached = str(_TOKEN_CACHE.get("access_token", ""))
    if cached and float(_TOKEN_CACHE.get("expires_at", 0.0)) > now + 30:
        return cached
    if not (c["url"] and c["pub_key"] and c["email"] and c["password"]):
        return ""
    resp = requests.post(
        f"{c['url']}/auth/v1/token",
        params={"grant_type": "password"},
        headers={"apikey": c["pub_key"], "Content-Type": "application/json"},
        json={"email": c["email"], "password": c["password"]},
        timeout=DEFAULT_TIMEOUT,
    )
    if not resp.ok:
        return ""
    data = resp.json()
    tok = str(data.get("access_token") or "")
    exp_in = int(data.get("expires_in") or 3600)
    if tok:
        _TOKEN_CACHE["access_token"] = tok
        _TOKEN_CACHE["expires_at"] = now + max(60, exp_in)
    return tok


def _auth_headers(extra: dict[str, str] | None = None) -> tuple[dict[str, str] | None, str]:
    c = _cfg()
    if not c["url"]:
        return None, "unconfigured"
    headers: dict[str, str] = {"Content-Type": "application/json"}
    mode = "none"
    if c["secret_key"]:
        headers["apikey"] = c["secret_key"]
        if c["secret_key"].startswith("eyJ"):
            headers["Authorization"] = f"Bearer {c['secret_key']}"
        mode = "secret_key"
    elif c["pub_key"] and c["email"] and c["password"]:
        jwt = _fetch_password_jwt(c)
        if not jwt:
            return None, "password_auth_failed"
        headers["apikey"] = c["pub_key"]
        headers["Authorization"] = f"Bearer {jwt}"
        mode = "password_jwt"
    else:
        return None, "read_only_no_write_key"
    if extra:
        headers.update(extra)
    return headers, mode


def can_write() -> bool:
    headers, _ = _auth_headers()
    return headers is not None


def check_zinker_supabase_health() -> dict[str, Any]:
    c = _cfg()
    headers, mode = _auth_headers()
    info: dict[str, Any] = {
        "configured": is_configured(),
        "url": c["url"],
        "bucket": c["bucket"],
        "auth_mode": mode,
        "writable": headers is not None,
        "reachable": False,
    }
    if not is_configured():
        return info
    try:
        key = c["pub_key"] or c["secret_key"]
        r = requests.get(
            f"{c['url']}/rest/v1/zinker_episodes",
            params={"select": "episode_id", "limit": "1"},
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            timeout=DEFAULT_TIMEOUT,
        )
        info["reachable"] = r.status_code in (200, 401, 403)
    except Exception:
        info["reachable"] = False
    return info


def upsert_zinker_episodes(episodes: list[dict[str, Any]]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None or not episodes:
        return False
    c = _cfg()
    rows = []
    for ep in episodes:
        rows.append(
            {
                "episode_id": int(ep["episode_id"]),
                "rank": int(ep.get("rank", ep["episode_id"])),
                "day": int(ep.get("day", 1)),
                "scheduled_date": ep.get("scheduled_date"),
                "slot": ep.get("slot", "morning_0900"),
                "publish_time_ist": ep.get("publish_time_ist", "09:00"),
                "genre": ep.get("genre", ""),
                "title": ep.get("title", ""),
                "hook_line": ep.get("hook_line", ""),
                "problem": ep.get("problem", ""),
                "escalation": ep.get("escalation", []),
                "twist": ep.get("twist", ""),
                "lesson": ep.get("lesson", ""),
                "next_tease": ep.get("next_tease", ""),
                "characters": ep.get("characters", []),
                "props_used": ep.get("props_used", []),
                "status": ep.get("status", "pending"),
                "video_path": ep.get("video_path"),
                "youtube_url": ep.get("youtube_url"),
                "instagram_url": ep.get("instagram_url"),
                "facebook_url": ep.get("facebook_url"),
            }
        )
    resp = requests.post(
        f"{c['url']}/rest/v1/zinker_episodes",
        params={"on_conflict": "episode_id"},
        headers=headers,
        json=rows,
        timeout=DEFAULT_TIMEOUT,
    )
    return resp.ok


def upsert_zinker_playlists(playlists_doc: dict[str, Any]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None:
        return False
    c = _cfg()
    entries = playlists_doc.get("playlists") if isinstance(playlists_doc.get("playlists"), list) else [playlists_doc]
    rows = []
    for pl in entries:
        key = str(pl.get("key") or pl.get("playlist_key") or "zinks_stickman_storytime")
        rows.append(
            {
                "key": key,
                "playlist_name": str(pl.get("playlist_name") or pl.get("title") or "Zink's Stickman Storytime"),
                "description": str(pl.get("description") or ""),
                "privacy": str(pl.get("privacy") or "public"),
                "youtube_playlist_id": pl.get("youtube_playlist_id"),
                "youtube_playlist_url": pl.get("youtube_playlist_url"),
            }
        )
    if not rows:
        return False
    resp = requests.post(
        f"{c['url']}/rest/v1/zinker_playlists",
        params={"on_conflict": "key"},
        headers=headers,
        json=rows,
        timeout=DEFAULT_TIMEOUT,
    )
    return resp.ok


def sync_zinker_media(ep: dict[str, Any], video_path: Path | None) -> str | None:
    """Upload rendered MP4 to Zinker's `zinker-media` bucket if writable."""
    if not video_path or not video_path.exists():
        return None
    headers, _ = _auth_headers()
    if headers is None:
        return None
    c = _cfg()
    obj_path = f"episodes/ep_{int(ep['episode_id']):02d}/{video_path.name}"
    up_headers = {k: v for k, v in headers.items() if k != "Content-Type"}
    up_headers["Content-Type"] = "video/mp4"
    up_headers["x-upsert"] = "true"
    with open(video_path, "rb") as vf:
        resp = requests.post(
            f"{c['url']}/storage/v1/object/{c['bucket']}/{obj_path}",
            headers=up_headers,
            data=vf,
            timeout=120,
        )
    if not resp.ok:
        return None
    return f"{c['url']}/storage/v1/object/public/{c['bucket']}/{obj_path}"


def record_zinker_run(event_type: str, episode_id: int | None, slot: str | None, status: str, details: dict[str, Any] | None = None) -> None:
    headers, _ = _auth_headers({"Prefer": "return=minimal"})
    if headers is None:
        return
    c = _cfg()
    try:
        requests.post(
            f"{c['url']}/rest/v1/zinker_pipeline_runs",
            headers=headers,
            json={
                "event_type": event_type,
                "episode_id": episode_id,
                "slot": slot,
                "status": status,
                "details": details or {},
            },
            timeout=DEFAULT_TIMEOUT,
        )
    except Exception:
        pass
