"""Supabase cloud persistence & media storage sync for Tiny Genius Studio.

Uses pure `requests` against Supabase PostgREST, Auth, and Storage REST APIs
(zero extra third-party Python dependencies).

Supports:
  - `SUPABASE_SECRET_KEY` (`sb_secret_...` via `apikey` header, or legacy `service_role` JWT)
  - OR `SUPABASE_ADMIN_EMAIL` + `SUPABASE_ADMIN_PASSWORD` (`/auth/v1/token?grant_type=password`)
  - Safe non-blocking no-op when write credentials are not yet configured locally/in CI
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

DEFAULT_BUCKET = "studio-media"
DEFAULT_TIMEOUT = 15

_TOKEN_CACHE: dict[str, Any] = {
    "access_token": "",
    "expires_at": 0.0,
}

EPISODE_COLUMNS = (
    "episode_id",
    "sequence_no",
    "playlist_key",
    "day",
    "week",
    "week_label",
    "scheduled_date",
    "slot",
    "publish_time_ist",
    "series",
    "series_key",
    "playlist_name",
    "playlist_volume",
    "playlist_order",
    "visual_mode",
    "use_mascot",
    "title",
    "hook",
    "takeaway",
    "visual_idea",
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "instagram_caption",
    "status",
    "video_path",
    "poster_path",
    "storage_video_url",
    "storage_poster_url",
    "youtube_url",
    "youtube_playlist_id",
    "youtube_scheduled_at",
    "instagram_url",
    "instagram_schedule_note",
    "facebook_url",
    "facebook_scheduled_at",
    "critic_score",
    "llm_source",
    "visual_source",
)

PLAYLIST_COLUMNS = (
    "key",
    "series_key",
    "series",
    "playlist_name",
    "playlist_volume",
    "slot",
    "publish_time_ist",
    "visual_mode",
    "use_mascot",
    "description",
    "privacy",
    "youtube_playlist_id",
    "youtube_playlist_url",
)


def _load_env_if_needed() -> None:
    if os.getenv("SUPABASE_URL"):
        return
    env_path = ROOT_DIR / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k:
            os.environ.setdefault(k, v)


def _cfg() -> dict[str, str]:
    _load_env_if_needed()
    return {
        "url": os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
        "pub_key": (
            os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
            or os.getenv("SUPABASE_ANON_KEY", "").strip()
        ),
        "secret_key": os.getenv("SUPABASE_SECRET_KEY", "").strip(),
        "email": os.getenv("SUPABASE_ADMIN_EMAIL", "").strip(),
        "password": os.getenv("SUPABASE_ADMIN_PASSWORD", "").strip(),
        "bucket": os.getenv("SUPABASE_STORAGE_BUCKET", DEFAULT_BUCKET).strip() or DEFAULT_BUCKET,
    }


def is_configured() -> bool:
    c = _cfg()
    return bool(c["url"] and (c["pub_key"] or c["secret_key"]))


def _fetch_password_jwt(c: dict[str, str]) -> str:
    now = time.time()
    cached = _TOKEN_CACHE.get("access_token", "")
    if cached and float(_TOKEN_CACHE.get("expires_at", 0.0)) > now + 30:
        return str(cached)
    if not (c["url"] and c["pub_key"] and c["email"] and c["password"]):
        return ""
    resp = requests.post(
        f"{c['url']}/auth/v1/token",
        params={"grant_type": "password"},
        headers={
            "apikey": c["pub_key"],
            "Content-Type": "application/json",
        },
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
    """Build valid 2026 Supabase REST/Storage headers or return (None, mode_label)."""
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


def check_supabase_health() -> dict[str, Any]:
    """Inspect Supabase REST connectivity, storage bucket reachability, and auth readiness."""
    c = _cfg()
    info: dict[str, Any] = {
        "configured": is_configured(),
        "url": c["url"],
        "bucket": c["bucket"],
        "reachable": False,
        "writable": False,
        "auth_mode": "unconfigured",
        "episode_count": None,
        "detail": "",
    }
    if not info["configured"]:
        info["detail"] = "Missing SUPABASE_URL or key in .env"
        return info

    # 1. Verify PostgREST endpoint responds
    pub_or_sec = c["pub_key"] or c["secret_key"]
    try:
        r_ping = requests.get(
            f"{c['url']}/rest/v1/",
            headers={"apikey": pub_or_sec},
            timeout=10,
        )
        info["reachable"] = r_ping.status_code in (200, 401, 404)
    except Exception as exc:
        info["detail"] = f"REST unreachable: {exc}"
        return info

    # 2. Check write auth mode
    headers, mode = _auth_headers({"Prefer": "count=exact"})
    info["auth_mode"] = mode
    if headers is None:
        info["detail"] = (
            f"Supabase reachable ({c['url']}), React Studio Auth active; "
            f"add SUPABASE_SECRET_KEY or SUPABASE_ADMIN_PASSWORD in .env for unattended Python CLI sync."
        )
        return info

    try:
        r_ep = requests.get(
            f"{c['url']}/rest/v1/episodes",
            params={"select": "episode_id", "limit": "1"},
            headers=headers,
            timeout=10,
        )
        if r_ep.ok:
            info["writable"] = True
            cr = r_ep.headers.get("Content-Range", "")
            if "/" in cr:
                try:
                    info["episode_count"] = int(cr.split("/", 1)[1])
                except ValueError:
                    pass
            info["detail"] = f"Connected ({mode}), episodes={info['episode_count']}"
        else:
            info["detail"] = f"HTTP {r_ep.status_code}: {r_ep.text[:160]}"
    except Exception as exc:
        info["detail"] = f"Auth check failed: {exc}"
    return info


def _sanitize_episode_row(ep: dict[str, Any]) -> dict[str, Any]:
    from demo_short.output_paths import infer_series_key

    skey = str(ep.get("series_key") or "").strip() or infer_series_key(ep)
    vol = int(ep.get("playlist_volume") or 1)
    row: dict[str, Any] = {}
    non_null_text = {
        "hook",
        "takeaway",
        "visual_idea",
        "youtube_title",
        "youtube_description",
        "instagram_caption",
    }
    for col in EPISODE_COLUMNS:
        val = ep.get(col)
        if col in ("youtube_scheduled_at", "facebook_scheduled_at") and val == "":
            val = None
        elif col in non_null_text:
            val = "" if val is None else str(val)
        elif col == "youtube_tags":
            val = list(val) if isinstance(val, list) else (list(val) if val else [])
        elif col == "playlist_key":
            val = str(val or f"{skey}_v{vol}")
        elif col == "series_key":
            val = str(val or skey)
        elif col in ("playlist_volume", "playlist_order"):
            val = int(val or 1)
        elif col == "use_mascot":
            val = bool(val)
        elif col == "visual_mode":
            val = str(val or "storybook_ai")
        elif col == "publish_time_ist":
            val = str(val or "07:30")
        elif col == "status":
            val = str(val or "pending")
        row[col] = val
    return row


def _uniform_chunk(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ensure every object in a PostgREST bulk payload shares the same key set (avoids PGRST102)."""
    all_keys: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for k in row:
            if k not in seen:
                seen.add(k)
                all_keys.append(k)
    return [{k: row.get(k, None) for k in all_keys} for row in rows]


def upsert_playlists(playlists: list[dict[str, Any]]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None or not playlists:
        return False
    c = _cfg()
    payload = []
    for pl in playlists:
        item = {col: pl[col] for col in PLAYLIST_COLUMNS if col in pl}
        if item.get("key"):
            payload.append(item)
    if not payload:
        return False
    resp = requests.post(
        f"{c['url']}/rest/v1/playlists",
        params={"on_conflict": "key"},
        headers=headers,
        json=_uniform_chunk(payload),
        timeout=DEFAULT_TIMEOUT,
    )
    return resp.ok


def upsert_episodes(episodes: list[dict[str, Any]]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None or not episodes:
        return False
    c = _cfg()
    rows = [_sanitize_episode_row(ep) for ep in episodes if ep.get("episode_id") is not None]
    if not rows:
        return False
    # Batch in chunks of 25 for fast reliable PostgREST writes
    ok = True
    for i in range(0, len(rows), 25):
        chunk = _uniform_chunk(rows[i : i + 25])
        resp = requests.post(
            f"{c['url']}/rest/v1/episodes",
            params={"on_conflict": "episode_id"},
            headers=headers,
            json=chunk,
            timeout=20,
        )
        if not resp.ok:
            ok = False
    return ok


def upsert_studio_config(state: dict[str, Any]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None:
        return False
    c = _cfg()
    cfg_payload = {
        "id": "default",
        "config": {
            "channel_name": state.get("channel_name", "Tiny Genius"),
            "launch_start_date": state.get("launch_start_date", "2026-12-07"),
            "timezone": state.get("timezone", "Asia/Kolkata"),
            "daily_quota": state.get("daily_quota", 6),
            "social_handles": state.get("social_handles", {}),
            "notes": state.get("notes", ""),
        },
    }
    resp = requests.post(
        f"{c['url']}/rest/v1/studio_config",
        params={"on_conflict": "id"},
        headers=headers,
        json=[cfg_payload],
        timeout=DEFAULT_TIMEOUT,
    )
    return resp.ok


def upsert_content_brain(brain: dict[str, Any]) -> bool:
    headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None:
        return False
    c = _cfg()
    row = {
        "id": "default",
        "version": str(brain.get("version", "1.0.0")),
        "active_strategy": str(brain.get("active_strategy", "groq:openai/gpt-oss-120b")),
        "hook_frameworks": brain.get("hook_frameworks", {}),
        "retention_rules": brain.get("retention_rules", {}),
        "series_directives": brain.get("series_directives", {}),
        "banned_cliches": brain.get("banned_cliches", []),
        "winning_patterns": brain.get("winning_patterns", []),
        "critic_rubric": brain.get("critic_rubric", {}),
    }
    resp = requests.post(
        f"{c['url']}/rest/v1/content_brain",
        params={"on_conflict": "id"},
        headers=headers,
        json=[row],
        timeout=DEFAULT_TIMEOUT,
    )
    return resp.ok


def insert_pipeline_run(entry: dict[str, Any]) -> bool:
    headers, _ = _auth_headers({"Prefer": "return=minimal"})
    if headers is None:
        return False
    c = _cfg()
    row = {
        "event_type": str(entry.get("event_type", "unknown")),
        "episode_id": entry.get("episode_id"),
        "slot": entry.get("slot"),
        "status": str(entry.get("status", "info")),
        "duration_sec": entry.get("duration_sec"),
        "details": entry.get("details") if isinstance(entry.get("details"), dict) else ({"message": str(entry.get("details"))} if entry.get("details") else {}),
    }
    resp = requests.post(
        f"{c['url']}/rest/v1/pipeline_runs",
        headers=headers,
        json=[row],
        timeout=4,
    )
    return resp.ok


def upload_media_file(local_path: Path, object_path: str, content_type: str) -> str | None:
    """Upload MP4 or PNG to public `studio-media` bucket and return its public URL."""
    if not local_path.is_file():
        return None
    if local_path.stat().st_size > 49 * 1024 * 1024:
        return None
    headers, _ = _auth_headers({"x-upsert": "true", "Content-Type": content_type})
    if headers is None:
        return None
    c = _cfg()
    clean_obj = object_path.lstrip("/")
    with open(local_path, "rb") as fh:
        resp = requests.post(
            f"{c['url']}/storage/v1/object/{c['bucket']}/{clean_obj}",
            headers=headers,
            data=fh,
            timeout=120,
        )
    if not resp.ok:
        return None
    return f"{c['url']}/storage/v1/object/public/{c['bucket']}/{clean_obj}"


def sync_episode_media(
    ep: dict[str, Any],
    video_path: Path | None = None,
    poster_path: Path | None = None,
) -> bool:
    """Upload available MP4/poster for one episode to Supabase Storage and update URL fields."""
    if not can_write():
        return False
    from demo_short.output_paths import storage_object_key

    changed = False
    if video_path and video_path.is_file():
        v_url = upload_media_file(video_path, storage_object_key(ep, "video"), "video/mp4")
        if v_url and ep.get("storage_video_url") != v_url:
            ep["storage_video_url"] = v_url
            changed = True
    if poster_path and poster_path.is_file():
        p_url = upload_media_file(poster_path, storage_object_key(ep, "poster"), "image/png")
        if p_url and ep.get("storage_poster_url") != p_url:
            ep["storage_poster_url"] = p_url
            changed = True
    return changed


def push_full_local_state(
    episodes_path: Path = ROOT_DIR / "data" / "episodes_status.json",
    playlists_path: Path = ROOT_DIR / "data" / "playlists.json",
    brain_path: Path = ROOT_DIR / "data" / "content_brain.json",
) -> dict[str, bool]:
    """Push local JSON catalog, playlists, config, and AI Content Brain into Supabase."""
    out = {"config": False, "playlists": False, "episodes": False, "brain": False}
    if not can_write():
        return out
    if playlists_path.is_file():
        pl_data = json.loads(playlists_path.read_text(encoding="utf-8"))
        out["playlists"] = upsert_playlists(pl_data.get("playlists", []))
    if episodes_path.is_file():
        st = json.loads(episodes_path.read_text(encoding="utf-8"))
        out["config"] = upsert_studio_config(st)
        out["episodes"] = upsert_episodes(st.get("episodes", []))
    if brain_path.is_file():
        br = json.loads(brain_path.read_text(encoding="utf-8"))
        out["brain"] = upsert_content_brain(br)
    return out


def pull_cloud_state(
    episodes_path: Path = ROOT_DIR / "data" / "episodes_status.json",
    playlists_path: Path = ROOT_DIR / "data" / "playlists.json",
    brain_path: Path = ROOT_DIR / "data" / "content_brain.json",
) -> dict[str, int]:
    """Pull latest playlists, episodes, and AI Content Brain from Supabase if reachable."""
    summary = {"episodes": 0, "playlists": 0, "brain": 0}
    headers, _ = _auth_headers()
    if headers is None:
        return summary
    c = _cfg()

    r_pl = requests.get(
        f"{c['url']}/rest/v1/playlists",
        params={"select": "*", "order": "publish_time_ist.asc,playlist_volume.asc"},
        headers=headers,
        timeout=DEFAULT_TIMEOUT,
    )
    if r_pl.ok and r_pl.json():
        pl_rows = r_pl.json()
        existing_pl = json.loads(playlists_path.read_text(encoding="utf-8")) if playlists_path.is_file() else {}
        old_by_key = {str(p.get("key")): p for p in (existing_pl.get("playlists") or []) if isinstance(p, dict)}
        merged_pls = []
        for row in pl_rows:
            prev = old_by_key.get(str(row.get("key")), {})
            if "episode_ids" not in row and "episode_ids" in prev:
                row["episode_ids"] = prev["episode_ids"]
            if "episodes_count" not in row and "episodes_count" in prev:
                row["episodes_count"] = prev["episodes_count"]
            merged_pls.append(row)
        existing_pl["playlists"] = merged_pls
        playlists_path.write_text(json.dumps(existing_pl, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        summary["playlists"] = len(merged_pls)

    r_ep = requests.get(
        f"{c['url']}/rest/v1/episodes",
        params={"select": "*", "order": "sequence_no.asc"},
        headers=headers,
        timeout=20,
    )
    if r_ep.ok and r_ep.json():
        ep_rows = r_ep.json()
        state = json.loads(episodes_path.read_text(encoding="utf-8")) if episodes_path.is_file() else {}
        state["episodes"] = ep_rows
        episodes_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        summary["episodes"] = len(ep_rows)

    r_br = requests.get(
        f"{c['url']}/rest/v1/content_brain",
        params={"id": "eq.default", "select": "*"},
        headers=headers,
        timeout=DEFAULT_TIMEOUT,
    )
    if r_br.ok and r_br.json():
        br_row = r_br.json()[0]
        br_row.pop("id", None)
        brain_path.write_text(json.dumps(br_row, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        summary["brain"] = 1

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius Supabase cloud sync utility")
    parser.add_argument("--check", action="store_true", help="Check Supabase REST/Auth/Storage readiness")
    parser.add_argument("--push-all", action="store_true", help="Push local JSON state into Supabase")
    parser.add_argument("--pull-all", action="store_true", help="Pull Supabase state into local JSON cache")
    args = parser.parse_args()

    if args.check:
        print(json.dumps(check_supabase_health(), indent=2))
        return
    if args.push_all:
        print(json.dumps({"pushed": push_full_local_state()}, indent=2))
        return
    if args.pull_all:
        print(json.dumps({"pulled": pull_cloud_state()}, indent=2))
        return
    parser.print_help()


if __name__ == "__main__":
    main()
