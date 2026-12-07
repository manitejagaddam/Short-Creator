"""Local Command Center HTTP & REST API server for Tiny Genius Shorts & Reels.

Uses strictly Python stdlib (`http.server.ThreadingHTTPServer`, `json`,
`subprocess`, `threading`, `mimetypes`, `urllib.parse`, etc.) with zero new pip
dependencies. Serves static dashboard files, byte-range media previews,
overview/episode/log/job read endpoints, and safe edit/swap/action APIs.

Usage:
    python dashboard/server.py --port 8787
    python dashboard/server.py --port 8787 --no-browser
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
DASHBOARD_DIR = Path(__file__).resolve().parent
WEB_DIST_DIR = ROOT_DIR / "web" / "dist"
DATA_FILE = ROOT_DIR / "data" / "episodes_status.json"
PLAYLISTS_FILE = ROOT_DIR / "data" / "playlists.json"
BRAIN_FILE = ROOT_DIR / "data" / "content_brain.json"
ENV_FILE = ROOT_DIR / ".env"

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import (  # noqa: E402
    check_instagram_credentials,
    check_youtube_credentials,
    load_env,
    load_episodes_state,
    save_episodes_state,
)
from demo_short.metadata_builder import BRAND_NAME, INSTAGRAM_HANDLE, build_upload_metadata  # noqa: E402
from demo_short.pipeline_logger import (  # noqa: E402
    LOGS_DIR,
    get_ist_now,
    list_log_files,
    log_event,
    read_recent_events,
    redact_text,
    redact_value,
)
from demo_short.poster_generator import ensure_episode_poster  # noqa: E402
from uploaders.facebook_uploader import check_facebook_config  # noqa: E402
from uploaders.instagram_uploader import check_instagram_config  # noqa: E402
from uploaders.youtube_playlist_manager import build_playlists_catalog  # noqa: E402
from uploaders.youtube_uploader import check_youtube_config  # noqa: E402

mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")

STATE_LOCK = threading.Lock()
ENV_LOCK = threading.Lock()
JOBS_LOCK = threading.Lock()

ALLOWED_MEDIA_TOP_PREFIXES = ("assets/brand/", "output/", "custom_scenes/", "demo_short/assets/")
ALLOWED_MEDIA_EXACT = {"demo_short.mp4"}

ALLOWED_SETTINGS_KEYS = (
    "FREE_TIER_ONLY",
    "TTS_PROVIDER",
    "GEMINI_TTS_VOICE",
    "VISUAL_PROVIDER",
    "YOUTUBE_DEFAULT_PRIVACY",
    "LAUNCH_START_DATE",
    "TIMEZONE",
)

EDITABLE_EPISODE_FIELDS = {
    "title",
    "hook",
    "takeaway",
    "visual_idea",
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "instagram_caption",
    "status",
    "scheduled_date",
    "slot",
    "youtube_url",
    "instagram_url",
    "facebook_url",
}

VALID_STATUSES = {"pending", "generated", "scheduled", "uploaded"}
VALID_SLOTS = {
    "morning",
    "afternoon",
    "slot_1_0730",
    "slot_2_1030",
    "slot_3_1330",
    "slot_4_1630",
    "slot_5_1900",
    "slot_6_2100",
}

JOBS: dict[str, dict[str, Any]] = {}
JOB_ORDER: list[str] = []
MAX_JOBS_HISTORY = 50


def _read_env_dict() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_FILE.exists():
        return values
    for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}:
            v = v[1:-1]
        if k:
            values[k] = v
    return values


def _safe_resolve_under(base_dir: Path, rel_path: str) -> Path | None:
    cleaned = unquote(rel_path).replace("\\", "/").lstrip("/")
    if not cleaned or "\x00" in cleaned:
        return None
    parts = [p for p in cleaned.split("/") if p]
    if any(p in {".", ".."} for p in parts):
        return None
    candidate = (base_dir / Path(*parts)).resolve()
    base_resolved = base_dir.resolve()
    try:
        if not candidate.is_relative_to(base_resolved):
            return None
    except AttributeError:  # pragma: no cover
        if str(candidate) != str(base_resolved) and not str(candidate).startswith(str(base_resolved) + os.sep):
            return None
    return candidate


def _is_allowed_media_rel(rel_posix: str) -> bool:
    if rel_posix in ALLOWED_MEDIA_EXACT:
        return True
    return any(rel_posix.startswith(prefix) for prefix in ALLOWED_MEDIA_TOP_PREFIXES)


def _enrich_episode(ep: dict[str, Any]) -> dict[str, Any]:
    ep_id = int(ep["episode_id"])
    slot = str(ep.get("slot", "morning"))
    video_rel = str(ep.get("video_path") or f"output/ep_{ep_id:02d}_{slot}.mp4").replace("\\", "/")
    poster_rel = str(ep.get("poster_path") or f"output/ep_{ep_id:02d}_{slot}_poster.png").replace("\\", "/")

    video_exists = (ROOT_DIR / video_rel).is_file()
    poster_exists = (ROOT_DIR / poster_rel).is_file()
    custom_dir = ROOT_DIR / "custom_scenes" / f"ep_{ep_id}"
    custom_scenes_count = len(list(custom_dir.glob("scene_*.png"))) if custom_dir.is_dir() else 0

    out = dict(ep)
    out["video_rel"] = video_rel
    out["video_exists"] = video_exists
    out["video_url"] = f"/media/{video_rel}" if video_exists else None
    out["poster_rel"] = poster_rel
    out["poster_exists"] = poster_exists
    out["poster_url"] = f"/media/{poster_rel}" if poster_exists else None
    out["custom_scenes_count"] = custom_scenes_count
    return out


def _get_scheduler_status() -> dict[str, Any]:
    ps_script = ROOT_DIR / "automation" / "setup_windows_scheduler.ps1"
    if not ps_script.exists():
        return {"available": False, "installed_count": 0, "tasks": [], "raw_output": "Script not found"}
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_script), "-Status"],
            cwd=str(ROOT_DIR),
            capture_output=True,
            text=True,
            timeout=10,
        )
        raw = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
        tasks: list[dict[str, str]] = []
        for line in raw.splitlines():
            m = re.match(r"^(TinyGenius_\S+)\s+State=(\S+)\s*(.*)$", line.strip())
            if m:
                tasks.append({"name": m.group(1), "state": m.group(2), "details": m.group(3).strip()})
        installed_count = sum(1 for t in tasks if t["state"].lower() != "notinstalled")
        return {
            "available": res.returncode == 0,
            "installed_count": installed_count,
            "tasks": tasks,
            "raw_output": raw.strip(),
        }
    except Exception as exc:
        return {"available": False, "installed_count": 0, "tasks": [], "raw_output": str(exc)}


def _get_uploader_readiness() -> dict[str, Any]:
    load_env()
    ig_rep = check_instagram_config()

    def _yt():
        ok, msg = check_youtube_credentials()
        yt_cfg = check_youtube_config()
        return {"ready": ok, "has_playlist_scope": bool(yt_cfg.get("has_playlist_scope")), "details": msg}

    def _fb():
        rep = check_facebook_config(verify_live=True)
        msg = (
            f"Facebook Page Reels ready ({rep.get('page_name') or rep.get('fb_page_id')})"
            if rep.get("ready_to_upload")
            else ("; ".join(rep.get("errors", [])) or "Facebook not configured")
        )
        return {"ready": bool(rep.get("ready_to_upload")), "details": msg}

    with ThreadPoolExecutor(max_workers=2) as pool:
        yt_fut = pool.submit(_yt)
        fb_fut = pool.submit(_fb)
        yt_info = yt_fut.result(timeout=8)
        fb_info = fb_fut.result(timeout=8)

    ig_ok, ig_msg = check_instagram_credentials()
    return {
        "youtube": yt_info,
        "instagram": {"ready": ig_ok, "details": ig_msg},
        "facebook": fb_info,
        "cloudinary": {
            "ready": bool(ig_rep.get("has_cloudinary")),
            "details": "CLOUDINARY_URL configured" if ig_rep.get("has_cloudinary") else "Missing CLOUDINARY_URL",
        },
    }


def _load_playlists_payload() -> dict[str, Any]:
    with STATE_LOCK:
        if PLAYLISTS_FILE.is_file():
            data = json.loads(PLAYLISTS_FILE.read_text(encoding="utf-8"))
        else:
            data = build_playlists_catalog()
    yt_cfg = check_youtube_config()
    data["has_playlist_scope"] = bool(yt_cfg.get("has_playlist_scope", False))
    return data


def _load_brain_payload() -> dict[str, Any]:
    with STATE_LOCK:
        if BRAIN_FILE.is_file():
            raw = BRAIN_FILE.read_text(encoding="utf-8").strip()
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
    return {}


def _save_brain_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Brain payload must be a JSON object")
    data = dict(payload)
    data["updated_at"] = get_ist_now().isoformat(timespec="seconds")
    with STATE_LOCK:
        BRAIN_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = BRAIN_FILE.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_path.replace(BRAIN_FILE)
    log_event("dashboard.brain_update", status="ok", details={"keys": sorted(data.keys())})
    return data


def _build_overview() -> dict[str, Any]:
    load_env()
    with STATE_LOCK:
        state = load_episodes_state()

    episodes = [_enrich_episode(ep) for ep in state.get("episodes", [])]
    ist_now = get_ist_now()
    today_iso = ist_now.date().isoformat()
    launch_start = str(state.get("launch_start_date", os.getenv("LAUNCH_START_DATE", "2026-12-07")))
    timezone_name = str(state.get("timezone", os.getenv("TIMEZONE", "Asia/Kolkata")))

    counts = {"total": len(episodes), "pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
    weeks_map: dict[int, dict[str, Any]] = {}
    series_map: dict[str, dict[str, Any]] = {}
    pl_payload = _load_playlists_payload()
    pl_by_series = {p.get("series"): p for p in pl_payload.get("playlists", []) if p.get("series")}

    for ep in episodes:
        st = str(ep.get("status", "pending"))
        counts[st] = counts.get(st, 0) + 1

        wk = int(ep.get("week", 1))
        sdate = str(ep.get("scheduled_date", launch_start))
        wb = weeks_map.setdefault(
            wk,
            {
                "week": wk,
                "week_label": ep.get("week_label", f"Week {wk}"),
                "min_date": sdate,
                "max_date": sdate,
                "total": 0,
                "pending": 0,
                "generated": 0,
                "scheduled": 0,
                "uploaded": 0,
            },
        )
        wb["min_date"] = min(wb["min_date"], sdate)
        wb["max_date"] = max(wb["max_date"], sdate)
        wb["total"] += 1
        wb[st] = wb.get(st, 0) + 1

        ser = str(ep.get("series", "Other"))
        pl_info = pl_by_series.get(ser, {})
        sb = series_map.setdefault(
            ser,
            {
                "series": ser,
                "playlist_name": pl_info.get("playlist_name") or ep.get("playlist_name") or f"Tiny Genius: {ser}",
                "youtube_playlist_id": pl_info.get("youtube_playlist_id") or ep.get("youtube_playlist_id"),
                "youtube_playlist_url": pl_info.get("youtube_playlist_url"),
                "publish_time_ist": pl_info.get("publish_time_ist") or ep.get("publish_time_ist") or "",
                "visual_mode": pl_info.get("visual_mode") or ep.get("visual_mode") or "storybook_ai",
                "use_mascot": bool(pl_info.get("use_mascot", ep.get("use_mascot", False))),
                "total": 0,
                "pending": 0,
                "generated": 0,
                "scheduled": 0,
                "uploaded": 0,
            },
        )
        sb["total"] += 1
        sb[st] = sb.get(st, 0) + 1

    today_slots = [ep for ep in episodes if ep.get("scheduled_date") == today_iso]
    upcoming_slots = [
        ep
        for ep in episodes
        if ep.get("scheduled_date", "") > today_iso and ep.get("status") != "uploaded"
    ][:6]

    env_vals = _read_env_dict()
    for k in ALLOWED_SETTINGS_KEYS:
        if k not in env_vals and os.getenv(k):
            env_vals[k] = os.getenv(k, "")

    with ThreadPoolExecutor(max_workers=2) as pool:
        sched_fut = pool.submit(_get_scheduler_status)
        upl_fut = pool.submit(_get_uploader_readiness)
        scheduler_status = sched_fut.result(timeout=12)
        uploaders = upl_fut.result(timeout=12)

    secrets_file = ROOT_DIR / os.getenv("YOUTUBE_CLIENT_SECRETS_FILE", "credentials/youtube_client_secrets.json")
    token_file = ROOT_DIR / os.getenv("YOUTUBE_TOKEN_FILE", "credentials/youtube_token.json")

    return {
        "brand_name": state.get("brand_name", BRAND_NAME),
        "instagram_handle": state.get("instagram_handle", INSTAGRAM_HANDLE),
        "ist_now": ist_now.isoformat(timespec="seconds"),
        "today_date": today_iso,
        "launch_start_date": launch_start,
        "timezone": timezone_name,
        "daily_quota": state.get("daily_quota", 2),
        "counts": counts,
        "weeks": [weeks_map[w] for w in sorted(weeks_map)],
        "series": list(series_map.values()),
        "playlists": pl_payload.get("playlists", []),
        "has_playlist_scope": bool(pl_payload.get("has_playlist_scope", False)),
        "today_slots": today_slots,
        "upcoming_slots": upcoming_slots,
        "scheduler": scheduler_status,
        "uploaders": uploaders,
        "env_keys": {
            "has_gemini_key": bool(os.getenv("GEMINI_API_KEY", "").strip()),
            "has_groq_key": bool(os.getenv("GROQ_API_KEY", "").strip()),
            "has_cloudflare_ai": bool(os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()) and bool(os.getenv("CLOUDFLARE_API_TOKEN", "").strip()),
            "has_hf_token": bool(os.getenv("HF_TOKEN", "").strip()),
            "has_youtube_secrets": secrets_file.is_file(),
            "has_youtube_token": token_file.is_file(),
            "has_ig_user_id": bool(os.getenv("IG_USER_ID", "").strip()),
            "has_fb_page_id": bool(os.getenv("FB_PAGE_ID", "").strip()),
            "has_meta_token": bool(os.getenv("META_ACCESS_TOKEN", "").strip()),
            "has_cloudinary_url": bool(os.getenv("CLOUDINARY_URL", "").strip()),
        },
        "settings": {k: env_vals.get(k, "") for k in ALLOWED_SETTINGS_KEYS},
    }


def _recompute_week_fields(sched_date: str, launch_start_iso: str) -> tuple[int, int, str]:
    start_d = dt.date.fromisoformat(launch_start_iso)
    cur_d = dt.date.fromisoformat(sched_date)
    day_num = max(1, (cur_d - start_d).days + 1)
    wk = ((day_num - 1) // 7) + 1
    w_start = (start_d + dt.timedelta(days=(wk - 1) * 7)).isoformat()
    w_end = (start_d + dt.timedelta(days=min(wk * 7, 30) - 1)).isoformat()
    return day_num, wk, f"Week {wk} ({w_start} to {w_end})"


def _update_episode(episode_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    with STATE_LOCK:
        state = load_episodes_state()
        episodes = state.get("episodes", [])
        target = next((ep for ep in episodes if int(ep.get("episode_id", -1)) == episode_id), None)
        if target is None:
            raise KeyError(f"Episode {episode_id} not found")

        for field, val in payload.items():
            if field not in EDITABLE_EPISODE_FIELDS:
                raise ValueError(f"Field '{field}' is not editable")

            if field == "status":
                s_val = str(val).strip()
                if s_val not in VALID_STATUSES:
                    raise ValueError(f"Invalid status '{s_val}' (must be one of {sorted(VALID_STATUSES)})")
                target["status"] = s_val
            elif field == "slot":
                sl_val = str(val).strip()
                if sl_val not in VALID_SLOTS:
                    raise ValueError(f"Invalid slot '{sl_val}' (must be morning or afternoon)")
                target["slot"] = sl_val
            elif field == "scheduled_date":
                d_str = str(val).strip()
                dt.date.fromisoformat(d_str)
                launch_start_iso = str(state.get("launch_start_date", "2026-12-07"))
                day_num, wk, wk_label = _recompute_week_fields(d_str, launch_start_iso)
                target["scheduled_date"] = d_str
                target["day"] = day_num
                target["week"] = wk
                target["week_label"] = wk_label
            elif field == "youtube_title":
                yt_t = str(val).strip()
                if len(yt_t) > 75:
                    raise ValueError(f"youtube_title exceeds 75 chars ({len(yt_t)} chars)")
                target["youtube_title"] = yt_t
            elif field == "youtube_tags":
                if isinstance(val, str):
                    tags = [t.strip() for t in val.split(",") if t.strip()]
                elif isinstance(val, list):
                    tags = [str(t).strip() for t in val if str(t).strip()]
                else:
                    raise ValueError("youtube_tags must be a list of strings or comma-separated string")
                joined_len = len(",".join(tags))
                if joined_len > 460:
                    raise ValueError(f"youtube_tags joined length exceeds 460 chars ({joined_len} chars)")
                target["youtube_tags"] = tags
            elif field in {"youtube_url", "instagram_url", "facebook_url"}:
                s = str(val).strip() if val is not None else ""
                target[field] = s or None
            else:
                target[field] = str(val) if val is not None else ""

        target["updated_at"] = get_ist_now().isoformat(timespec="seconds")
        save_episodes_state(state)
        enriched = _enrich_episode(target)

    log_event(
        "dashboard.episode_update",
        episode_id=episode_id,
        slot=enriched.get("slot"),
        status="ok",
        details={"updated_fields": sorted(payload.keys())},
    )
    return enriched


def _swap_episodes(ep_a_id: int, ep_b_id: int) -> dict[str, Any]:
    if ep_a_id == ep_b_id:
        raise ValueError("ep_a and ep_b must be different episode IDs")

    with STATE_LOCK:
        state = load_episodes_state()
        episodes = state.get("episodes", [])
        ep_a = next((ep for ep in episodes if int(ep.get("episode_id", -1)) == ep_a_id), None)
        ep_b = next((ep for ep in episodes if int(ep.get("episode_id", -1)) == ep_b_id), None)
        if ep_a is None or ep_b is None:
            raise KeyError("One or both episode IDs were not found")

        swap_keys = ("day", "scheduled_date", "week", "week_label", "slot")
        a_vals = {k: ep_a.get(k) for k in swap_keys}
        b_vals = {k: ep_b.get(k) for k in swap_keys}
        for k in swap_keys:
            ep_a[k] = b_vals[k]
            ep_b[k] = a_vals[k]

        now_iso = get_ist_now().isoformat(timespec="seconds")
        ep_a["updated_at"] = now_iso
        ep_b["updated_at"] = now_iso

        episodes.sort(
            key=lambda e: (
                str(e.get("scheduled_date", "")),
                0 if e.get("slot") == "morning" else 1,
                int(e.get("episode_id", 0)),
            )
        )
        for idx, ep in enumerate(episodes, start=1):
            ep["sequence_no"] = idx

        state["episodes"] = episodes
        save_episodes_state(state)

    log_event(
        "dashboard.episode_swap",
        status="ok",
        details={"ep_a": ep_a_id, "ep_b": ep_b_id},
    )
    return {"ok": True, "swapped": [ep_a_id, ep_b_id], "ep_a": _enrich_episode(ep_a), "ep_b": _enrich_episode(ep_b)}


def _update_settings(payload: dict[str, Any]) -> dict[str, str]:
    updates: dict[str, str] = {}
    for k, v in payload.items():
        if k not in ALLOWED_SETTINGS_KEYS:
            raise ValueError(f"Setting '{k}' is not editable via dashboard")
        val = str(v).strip()
        if "\n" in val or "\r" in val:
            raise ValueError(f"Invalid newline in setting '{k}'")
        if k == "LAUNCH_START_DATE" and val:
            dt.date.fromisoformat(val)
        updates[k] = val

    with ENV_LOCK:
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
        remaining = dict(updates)
        new_lines: list[str] = []
        for raw_line in lines:
            stripped = raw_line.strip()
            matched_key = None
            if stripped and not stripped.startswith("#") and "=" in stripped:
                cand_key = stripped.split("=", 1)[0].strip()
                if cand_key.startswith("export "):
                    cand_key = cand_key[7:].strip()
                if cand_key in remaining:
                    matched_key = cand_key
            if matched_key is not None:
                new_lines.append(f"{matched_key}={remaining.pop(matched_key)}")
            else:
                new_lines.append(raw_line)
        for k, v in remaining.items():
            new_lines.append(f"{k}={v}")
        ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        for k, v in updates.items():
            os.environ[k] = v

    log_event("dashboard.settings_update", status="ok", details={"keys": sorted(updates.keys())})
    return updates


def _record_job(job: dict[str, Any]) -> None:
    with JOBS_LOCK:
        JOBS[job["job_id"]] = job
        JOB_ORDER.insert(0, job["job_id"])
        while len(JOB_ORDER) > MAX_JOBS_HISTORY:
            old_id = JOB_ORDER.pop()
            JOBS.pop(old_id, None)


def _append_job_output(job_id: str, line: str) -> None:
    safe_line = redact_text(line.rstrip("\r\n"))
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            buf = job["output_lines"]
            buf.append(safe_line)
            if len(buf) > 400:
                del buf[: len(buf) - 400]


def _finish_job(job_id: str, exit_code: int, error: str | None = None) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job["exit_code"] = exit_code
            job["status"] = "completed" if exit_code == 0 else "failed"
            job["finished_at"] = get_ist_now().isoformat(timespec="seconds")
            if error:
                job["error"] = redact_text(error)


def _snapshot_job(job: dict[str, Any]) -> dict[str, Any]:
    tail = job.get("output_lines", [])[-120:]
    return {
        "job_id": job["job_id"],
        "action": job["action"],
        "params": job["params"],
        "command": job["command"],
        "status": job["status"],
        "exit_code": job["exit_code"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
        "error": job.get("error"),
        "output_tail": "\n".join(tail),
    }


def _launch_action_job(payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action", "")).strip()
    valid_actions = {
        "preflight",
        "dry_run",
        "run_catchup",
        "run_slot",
        "generate_poster",
        "schedule_days",
        "sync_playlists",
        "replenish_playlists",
        "scheduler_install",
        "scheduler_uninstall",
    }
    if action not in valid_actions:
        raise ValueError(f"Unsupported action '{action}'")

    dry_run = bool(payload.get("dry_run", False))
    py = sys.executable
    cmd: list[str] | None = None

    if action == "preflight":
        cmd = [py, str(ROOT_DIR / "automation" / "preflight_check.py")]
    elif action == "dry_run":
        cmd = [py, str(ROOT_DIR / "daily_runner.py"), "--dry-run"]
        if payload.get("date"):
            cmd.extend(["--date", str(payload["date"])])
        elif payload.get("day"):
            cmd.extend(["--day", str(int(payload["day"]))])
        if payload.get("slot") in VALID_SLOTS:
            cmd.extend(["--slot", str(payload["slot"])])
    elif action == "run_catchup":
        cmd = [py, str(ROOT_DIR / "daily_runner.py"), "--catch-up", "--dry-run" if dry_run else "--live"]
    elif action == "run_slot":
        ep_id = payload.get("episode_id")
        day_val = payload.get("day")
        slot_val = payload.get("slot")
        if ep_id is not None:
            with STATE_LOCK:
                st = load_episodes_state()
            ep_match = next((e for e in st.get("episodes", []) if int(e["episode_id"]) == int(ep_id)), None)
            if ep_match is None:
                raise KeyError(f"Episode {ep_id} not found")
            day_val = int(ep_match["day"])
            slot_val = str(ep_match["slot"])
        if day_val is None or slot_val not in VALID_SLOTS:
            raise ValueError("run_slot requires episode_id or (day and slot)")
        cmd = [
            py,
            str(ROOT_DIR / "daily_runner.py"),
            "--day",
            str(int(day_val)),
            "--slot",
            str(slot_val),
            "--dry-run" if dry_run else "--live",
        ]
    elif action == "schedule_days":
        days = int(payload.get("days", 3))
        if days < 1 or days > 30:
            raise ValueError("days must be between 1 and 30")
        ig_mode = str(payload.get("ig_mode", "queue")).strip()
        if ig_mode not in {"queue", "publish_now", "skip"}:
            raise ValueError("ig_mode must be queue, publish_now, or skip")
        cmd = [
            py,
            str(ROOT_DIR / "daily_runner.py"),
            "--schedule-days",
            str(days),
            "--ig-schedule-mode",
            ig_mode,
        ]
        if payload.get("date"):
            dt.date.fromisoformat(str(payload["date"]))
            cmd.extend(["--date", str(payload["date"])])
        cmd.append("--dry-run" if dry_run else "--live")
    elif action == "scheduler_install":
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT_DIR / "automation" / "setup_windows_scheduler.ps1"),
            "-Install",
        ]
    elif action == "scheduler_uninstall":
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT_DIR / "automation" / "setup_windows_scheduler.ps1"),
            "-Uninstall",
        ]
    elif action == "sync_playlists":
        cmd = [py, str(ROOT_DIR / "uploaders" / "youtube_playlist_manager.py"), "--sync"]
    elif action == "replenish_playlists":
        cmd = [py, str(ROOT_DIR / "daily_runner.py"), "--replenish-playlists"]

    job_id = uuid.uuid4().hex[:12]
    cmd_str = " ".join(cmd) if cmd else f"internal:{action}"
    job: dict[str, Any] = {
        "job_id": job_id,
        "action": action,
        "params": redact_value(payload),
        "command": cmd_str,
        "status": "running",
        "exit_code": None,
        "started_at": get_ist_now().isoformat(timespec="seconds"),
        "finished_at": None,
        "error": None,
        "output_lines": [],
    }
    _record_job(job)

    def _worker() -> None:
        try:
            if action == "generate_poster":
                ep_id = int(payload["episode_id"])
                with STATE_LOCK:
                    st = load_episodes_state()
                ep_match = next((e for e in st.get("episodes", []) if int(e["episode_id"]) == ep_id), None)
                if ep_match is None:
                    raise KeyError(f"Episode {ep_id} not found")
                _append_job_output(job_id, f"Generating 1080x1920 cover poster for Ep {ep_id} [{ep_match['slot']}]...")
                poster_path = ensure_episode_poster(ep_match, force=True)
                rel_poster = poster_path.relative_to(ROOT_DIR).as_posix()
                with STATE_LOCK:
                    st2 = load_episodes_state()
                    ep2 = next((e for e in st2.get("episodes", []) if int(e["episode_id"]) == ep_id), None)
                    if ep2 is not None:
                        ep2["poster_path"] = rel_poster
                        ep2["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                        save_episodes_state(st2)
                _append_job_output(job_id, f"Saved poster: {rel_poster}")
                log_event("dashboard.generate_poster", episode_id=ep_id, slot=ep_match.get("slot"), status="ok", details={"poster_path": rel_poster})
                _finish_job(job_id, 0)
                return

            assert cmd is not None
            proc = subprocess.Popen(
                cmd,
                cwd=str(ROOT_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            if proc.stdout is not None:
                for line in proc.stdout:
                    _append_job_output(job_id, line)
            rc = proc.wait()
            _finish_job(job_id, rc)
        except Exception as exc:
            _append_job_output(job_id, f"[error] {exc}")
            _finish_job(job_id, 1, str(exc))

    threading.Thread(target=_worker, name=f"job-{job_id}", daemon=True).start()
    with JOBS_LOCK:
        snap = _snapshot_job(JOBS[job_id])
    return {"ok": True, "job_id": job_id, "job": snap}


class DashboardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep console quiet for static/polling noise; errors are logged cleanly.
        return

    def _send_json(self, status: int, data: Any) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        if length > 2 * 1024 * 1024:
            raise ValueError("Request body too large")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _serve_file(self, path: Path, support_range: bool = False) -> None:
        if not path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "File not found"})
            return

        size = path.stat().st_size
        ctype, _ = mimetypes.guess_type(str(path))
        content_type = ctype or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"

        range_header = self.headers.get("Range") if support_range else None
        if range_header and range_header.startswith("bytes="):
            spec = range_header[6:].split(",", 1)[0].strip()
            if "-" not in spec:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            start_s, end_s = spec.split("-", 1)
            try:
                if start_s == "":
                    suffix_len = int(end_s)
                    start = max(0, size - suffix_len)
                    end = size - 1
                else:
                    start = int(start_s)
                    end = int(end_s) if end_s else size - 1
            except ValueError:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return

            if start < 0 or end < start or start >= size:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            end = min(end, size - 1)
            chunk_len = (end - start) + 1
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(chunk_len))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(path, "rb") as fh:
                fh.seek(start)
                remaining = chunk_len
                while remaining > 0:
                    buf = fh.read(min(65536, remaining))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    remaining -= len(buf)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        if support_range:
            self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            while True:
                buf = fh.read(65536)
                if not buf:
                    break
                self.wfile.write(buf)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/":
            web_index = WEB_DIST_DIR / "index.html"
            if web_index.is_file():
                self._serve_file(web_index)
            else:
                self._serve_file(DASHBOARD_DIR / "index.html")
            return

        if path == "/legacy":
            self._serve_file(DASHBOARD_DIR / "index.html")
            return

        if path.startswith(("/assets/", "/mascot/", "/brand/")):
            target = _safe_resolve_under(WEB_DIST_DIR, path.lstrip("/"))
            if target is not None and target.is_file():
                self._serve_file(target)
                return

        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = _safe_resolve_under(DASHBOARD_DIR, rel)
            if target is None or target.name == "server.py":
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden static path"})
                return
            self._serve_file(target)
            return

        if path.startswith("/media/"):
            rel = path[len("/media/"):]
            target = _safe_resolve_under(ROOT_DIR, rel)
            if target is None:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid media path"})
                return
            rel_posix = target.relative_to(ROOT_DIR.resolve()).as_posix()
            if not _is_allowed_media_rel(rel_posix):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Media path outside allowed directories"})
                return
            self._serve_file(target, support_range=True)
            return

        if path == "/api/overview":
            try:
                self._send_json(HTTPStatus.OK, _build_overview())
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": redact_text(str(exc))})
            return

        if path == "/api/playlists":
            try:
                self._send_json(HTTPStatus.OK, _load_playlists_payload())
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": redact_text(str(exc))})
            return

        if path == "/api/brain":
            try:
                brain = _load_brain_payload()
                self._send_json(HTTPStatus.OK, {"ok": True, "brain": brain})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": redact_text(str(exc))})
            return

        if path == "/api/episodes":
            try:
                with STATE_LOCK:
                    state = load_episodes_state()
                eps = [_enrich_episode(ep) for ep in state.get("episodes", [])]
                self._send_json(HTTPStatus.OK, {"total": len(eps), "episodes": eps})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": redact_text(str(exc))})
            return

        if path == "/api/logs":
            try:
                limit = max(1, min(200, int((qs.get("limit") or ["100"])[0])))
                events = list(reversed(read_recent_events(limit=limit)))
                log_files = [
                    {
                        "name": f.name,
                        "rel_path": f.relative_to(ROOT_DIR).as_posix(),
                        "size_bytes": f.stat().st_size,
                        "modified_at": dt.datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds"),
                    }
                    for f in sorted(list_log_files(), key=lambda p: p.stat().st_mtime, reverse=True)
                    if f.suffix.lower() == ".log"
                ]
                req_file = (qs.get("file") or [""])[0].strip()
                selected_name = req_file or (log_files[0]["name"] if log_files else "")
                tail_text = ""
                if selected_name:
                    safe_log = _safe_resolve_under(LOGS_DIR, selected_name)
                    if safe_log is None or safe_log.suffix.lower() != ".log":
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid log file name"})
                        return
                    if safe_log.is_file():
                        all_lines = safe_log.read_text(encoding="utf-8", errors="replace").splitlines()
                        tail_text = redact_text("\n".join(all_lines[-250:]))
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "events": events,
                        "files": log_files,
                        "selected_file": selected_name,
                        "tail": tail_text,
                    },
                )
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": redact_text(str(exc))})
            return

        if path == "/api/jobs":
            with JOBS_LOCK:
                jobs_list = [_snapshot_job(JOBS[jid]) for jid in JOB_ORDER if jid in JOBS]
            self._send_json(HTTPStatus.OK, {"jobs": jobs_list})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            payload = self._read_json_body()
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": redact_text(str(exc))})
            return

        if path == "/api/episodes/swap":
            try:
                ep_a = int(payload["ep_a"])
                ep_b = int(payload["ep_b"])
                res = _swap_episodes(ep_a, ep_b)
                self._send_json(HTTPStatus.OK, res)
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": redact_text(str(exc))})
            return

        m_ep = re.match(r"^/api/episodes/(\d+)$", path)
        if m_ep:
            try:
                ep_id = int(m_ep.group(1))
                updated = _update_episode(ep_id, payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "episode": updated})
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": redact_text(str(exc))})
            return

        if path == "/api/settings":
            try:
                updated_settings = _update_settings(payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "updated": updated_settings})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": redact_text(str(exc))})
            return

        if path == "/api/brain":
            try:
                brain_payload = payload.get("brain") if "brain" in payload and isinstance(payload["brain"], dict) else payload
                saved_brain = _save_brain_payload(brain_payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "brain": saved_brain})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": redact_text(str(exc))})
            return

        if path == "/api/actions/run":
            try:
                job_res = _launch_action_job(payload)
                self._send_json(HTTPStatus.ACCEPTED, job_res)
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": redact_text(str(exc))})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="Tiny Genius Command Center local HTTP server.")
    parser.add_argument("--port", type=int, default=8787, help="Port to bind on 127.0.0.1 (default: 8787)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), DashboardHandler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Tiny Genius Command Center running at {url} (Ctrl+C to stop)")

    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Tiny Genius Command Center...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
