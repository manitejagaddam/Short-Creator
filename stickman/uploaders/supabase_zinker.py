"""Isolated Supabase REST/Storage sync for the Zinker stickman project.

Reads ONLY ZINKER_SUPABASE_* variables via `stickman.config.get_zinker_setting`
so Tiny Genius's Supabase database and storage bucket are never touched.
Safe non-blocking no-op when write credentials are unset.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.supabase_rest import (  # noqa: E402
    DEFAULT_TIMEOUT,
    SupabaseConfig,
    auth_headers as _shared_auth_headers,
    check_supabase_rest_health,
    fetch_password_jwt as _shared_fetch_password_jwt,
    uniform_chunk as _uniform_chunk,
    upload_media_file as _shared_upload_media_file,
)
from stickman.config import get_zinker_setting, load_zinker_env  # noqa: E402

DEFAULT_BUCKET = "zinker-media"
_VALID_STATUSES = frozenset({"pending", "generated", "scheduled", "uploaded"})
_LEGACY_ZINKER_SLOTS = frozenset({"morning_0900", "evening_2000"})
_DEFAULT_ZINKER_LAUNCH_DATE = dt.date(2026, 12, 8)

ZINKER_EPISODE_COLUMNS = (
    "episode_id",
    "rank",
    "day",
    "scheduled_date",
    "slot",
    "publish_time_ist",
    "genre",
    "title",
    "hook_line",
    "problem",
    "escalation",
    "twist",
    "lesson",
    "next_tease",
    "characters",
    "props_used",
    "status",
    "video_path",
    "storage_video_url",
    "youtube_url",
    "instagram_url",
    "facebook_url",
)


def _supabase_config() -> SupabaseConfig:
    load_zinker_env()
    return SupabaseConfig(
        url=get_zinker_setting("ZINKER_SUPABASE_URL", ""),
        pub_key=get_zinker_setting("ZINKER_SUPABASE_PUBLISHABLE_KEY", ""),
        secret_key=get_zinker_setting("ZINKER_SUPABASE_SECRET_KEY", ""),
        email=get_zinker_setting("ZINKER_SUPABASE_ADMIN_EMAIL", ""),
        password=get_zinker_setting("ZINKER_SUPABASE_ADMIN_PASSWORD", ""),
        bucket=get_zinker_setting("ZINKER_SUPABASE_STORAGE_BUCKET", DEFAULT_BUCKET) or DEFAULT_BUCKET,
        timeout=DEFAULT_TIMEOUT,
    )


def _cfg() -> dict[str, str]:
    return _supabase_config().as_dict()


def is_configured() -> bool:
    return _supabase_config().configured


def _fetch_password_jwt(c: dict[str, str] | SupabaseConfig) -> str:
    return _shared_fetch_password_jwt(c)


def _auth_headers(extra: dict[str, str] | None = None) -> tuple[dict[str, str] | None, str]:
    return _shared_auth_headers(_supabase_config(), extra=extra)


def can_write() -> bool:
    headers, _ = _auth_headers()
    return headers is not None


def check_zinker_supabase_health() -> dict[str, Any]:
    return check_supabase_rest_health(
        _supabase_config(),
        probe_table="zinker_episodes",
        missing_detail="Missing ZINKER_SUPABASE_URL or key in stickman/.env",
    )


def _sanitize_zinker_episode_row(ep: dict[str, Any]) -> dict[str, Any]:
    ep_id = int(ep["episode_id"])
    day = max(1, int(ep.get("day") or 1))
    sched_date = str(ep.get("scheduled_date") or "").strip()
    if not sched_date:
        sched_date = (_DEFAULT_ZINKER_LAUNCH_DATE + dt.timedelta(days=day - 1)).isoformat()
    raw_status = str(ep.get("status") or "pending").strip().lower()
    status = raw_status if raw_status in _VALID_STATUSES else "pending"

    def _text(val: Any, default: str = "") -> str:
        return default if val is None else str(val)

    def _list(val: Any) -> list[Any]:
        return list(val) if isinstance(val, list) else (list(val) if val else [])

    def _opt_text(val: Any) -> str | None:
        s = "" if val is None else str(val).strip()
        return s or None

    return {
        "episode_id": ep_id,
        "rank": int(ep.get("rank") or ep_id),
        "day": day,
        "scheduled_date": sched_date,
        "slot": _text(ep.get("slot"), "morning_0900") or "morning_0900",
        "publish_time_ist": _text(ep.get("publish_time_ist"), "09:00") or "09:00",
        "genre": _text(ep.get("genre")),
        "title": _text(ep.get("title"), f"Zinker Episode {ep_id}") or f"Zinker Episode {ep_id}",
        "hook_line": _text(ep.get("hook_line")),
        "problem": _text(ep.get("problem")),
        "escalation": _list(ep.get("escalation")),
        "twist": _text(ep.get("twist")),
        "lesson": _text(ep.get("lesson")),
        "next_tease": _text(ep.get("next_tease")),
        "characters": _list(ep.get("characters")),
        "props_used": _list(ep.get("props_used")),
        "status": status,
        "video_path": _opt_text(ep.get("video_path")),
        "storage_video_url": _opt_text(ep.get("storage_video_url")),
        "youtube_url": _opt_text(ep.get("youtube_url")),
        "instagram_url": _opt_text(ep.get("instagram_url")),
        "facebook_url": _opt_text(ep.get("facebook_url")),
    }


def _compat_legacy_slot(row: dict[str, Any]) -> dict[str, Any]:
    """Map newer 3x/day slots (e.g. afternoon_1430) when DB still enforces 2-slot CHECK."""
    slot = str(row.get("slot") or "morning_0900")
    if slot in _LEGACY_ZINKER_SLOTS:
        return row
    time_str = str(row.get("publish_time_ist") or "14:30").strip()
    try:
        hour = int(time_str.split(":", 1)[0])
    except ValueError:
        hour = 14
    fallback_slot = "morning_0900" if hour < 12 else "evening_2000"
    patched = dict(row)
    patched["slot"] = fallback_slot
    return patched


def _is_slot_check_error(resp: requests.Response) -> bool:
    if resp.status_code != 400:
        return False
    body = resp.text or ""
    return "23514" in body and ("zinker_episodes_slot_check" in body or "slot" in body)


def _post_zinker_episode_batch(
    url: str,
    headers: dict[str, str],
    batch: list[dict[str, Any]],
) -> bool:
    endpoint = f"{url}/rest/v1/zinker_episodes"
    params = {"on_conflict": "episode_id"}
    resp = requests.post(endpoint, params=params, headers=headers, json=batch, timeout=20)
    if resp.ok:
        return True
    if _is_slot_check_error(resp):
        compat_batch = [_compat_legacy_slot(r) for r in batch]
        r_compat = requests.post(endpoint, params=params, headers=headers, json=compat_batch, timeout=20)
        if r_compat.ok:
            return True
    return False


def upsert_zinker_episodes(episodes: list[dict[str, Any]]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None or not episodes:
        return False
    c = _cfg()
    rows = [
        _sanitize_zinker_episode_row(ep)
        for ep in episodes
        if ep.get("episode_id") is not None
    ]
    if not rows:
        return False

    ok = True
    for i in range(0, len(rows), 25):
        chunk = _uniform_chunk(rows[i : i + 25])
        if _post_zinker_episode_batch(c["url"], headers, chunk):
            continue
        # Fall back to single-row writes so one invalid row never blocks the rest
        for row in chunk:
            if not _post_zinker_episode_batch(c["url"], headers, [row]):
                ok = False
    return ok


def upsert_zinker_playlists(playlists_doc: dict[str, Any] | list[dict[str, Any]]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None:
        return False
    c = _cfg()
    if isinstance(playlists_doc, list):
        entries = playlists_doc
    elif isinstance(playlists_doc.get("playlists"), list):
        entries = playlists_doc["playlists"]
    else:
        entries = [playlists_doc]
    rows = []
    for pl in entries:
        if not isinstance(pl, dict):
            continue
        key = str(pl.get("key") or pl.get("playlist_key") or "zinks_stickman_storytime").strip()
        if not key:
            continue
        rows.append(
            {
                "key": key,
                "playlist_name": str(pl.get("playlist_name") or pl.get("title") or "Zink's Stickman Storytime"),
                "description": str(pl.get("description") or ""),
                "privacy": str(pl.get("privacy") or "public"),
                "youtube_playlist_id": pl.get("youtube_playlist_id") or None,
                "youtube_playlist_url": pl.get("youtube_playlist_url") or None,
            }
        )
    if not rows:
        return False
    resp = requests.post(
        f"{c['url']}/rest/v1/zinker_playlists",
        params={"on_conflict": "key"},
        headers=headers,
        json=_uniform_chunk(rows),
        timeout=DEFAULT_TIMEOUT,
    )
    return resp.ok


def upsert_zinker_config(state: dict[str, Any]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None:
        return False
    c = _cfg()
    existing_cfg: dict[str, Any] = {}
    try:
        r_get = requests.get(
            f"{c['url']}/rest/v1/zinker_config",
            params={"id": "eq.default", "select": "config"},
            headers=headers,
            timeout=DEFAULT_TIMEOUT,
        )
        if r_get.ok and r_get.json():
            raw_cfg = r_get.json()[0].get("config")
            if isinstance(raw_cfg, dict):
                existing_cfg = dict(raw_cfg)
    except Exception:
        pass

    merged_cfg = {
        **existing_cfg,
        "channel_name": state.get("channel_name", existing_cfg.get("channel_name", "Zinker")),
        "launch_start_date": state.get("launch_start_date", existing_cfg.get("launch_start_date", "2026-12-08")),
        "timezone": state.get("timezone", existing_cfg.get("timezone", "Asia/Kolkata")),
        "daily_quota": state.get("daily_quota", existing_cfg.get("daily_quota", 3)),
        "slots": state.get("slots", existing_cfg.get("slots", ["morning_0900", "afternoon_1430", "evening_2000"])),
    }
    payload: dict[str, Any] = {
        "id": "default",
        "channel_name": str(state.get("channel_name") or "Zinker"),
        "config": merged_cfg,
    }
    if c["email"]:
        payload["admin_email"] = c["email"]

    resp = requests.post(
        f"{c['url']}/rest/v1/zinker_config",
        params={"on_conflict": "id"},
        headers=headers,
        json=[payload],
        timeout=DEFAULT_TIMEOUT,
    )
    return resp.ok


def sync_zinker_media(ep: dict[str, Any], video_path: Path | None) -> str | None:
    """Upload rendered MP4 to Zinker's `zinker-media` bucket if writable."""
    if not video_path or not video_path.is_file():
        return None
    obj_path = f"episodes/ep_{int(ep['episode_id']):02d}/{video_path.name}"
    return _shared_upload_media_file(_supabase_config(), video_path, obj_path, "video/mp4")


def record_zinker_run(
    event_type: str,
    episode_id: int | None,
    slot: str | None,
    status: str,
    details: dict[str, Any] | None = None,
) -> None:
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


def push_full_zinker_state(
    episodes_path: Path = REPO_ROOT / "stickman" / "data" / "stickman_episodes.json",
    playlists_path: Path = REPO_ROOT / "stickman" / "data" / "playlists.json",
) -> dict[str, bool]:
    """Push Zinker local JSON catalog, playlists, and config into isolated Zinker Supabase."""
    out = {"config": False, "playlists": False, "episodes": False}
    if not can_write():
        return out
    if playlists_path.is_file():
        pl_data = json.loads(playlists_path.read_text(encoding="utf-8"))
        out["playlists"] = upsert_zinker_playlists(pl_data)
    if episodes_path.is_file():
        st = json.loads(episodes_path.read_text(encoding="utf-8"))
        out["config"] = upsert_zinker_config(st)
        out["episodes"] = upsert_zinker_episodes(st.get("episodes", []))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker isolated Supabase cloud sync utility")
    parser.add_argument("--check", action="store_true", help="Check Zinker Supabase REST/Auth/Storage readiness")
    parser.add_argument("--push-all", action="store_true", help="Push local Zinker JSON state into Zinker Supabase")
    args = parser.parse_args()

    if args.check:
        print(json.dumps(check_zinker_supabase_health(), indent=2))
        return
    if args.push_all:
        print(json.dumps({"pushed": push_full_zinker_state()}, indent=2))
        return
    parser.print_help()


if __name__ == "__main__":
    main()
