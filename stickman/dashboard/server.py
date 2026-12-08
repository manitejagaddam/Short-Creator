"""Local Command Center HTTP & REST API server for Zinker Stickman Shorts & Reels.

Uses strictly Python stdlib HTTP/threading plus the isolated `stickman/` modules
with zero collisions against Tiny Genius (runs cleanly on 127.0.0.1:8788).

Endpoints:
    GET  /                       -> Serve Zinker React Studio (`stickman/web/dist/index.html`)
    GET  /media/stickman/...     -> Range-capable MP4 & keyframe PNG preview streaming
    GET  /api/overview           -> Catalog metrics, runway, readiness, playlists, safe env
    GET  /api/episodes           -> Enriched episode catalog
    POST /api/episodes/<id>      -> Edit script/schedule/SEO metadata
    POST /api/episodes/swap      -> Swap two episodes' schedule dates & slots
    GET  /api/playlists          -> Playlists catalog (+ ?live=1 YouTube playlists fetch)
    POST /api/playlists          -> Create/add a playlist entry (and optionally on YouTube)
    GET  /api/brain              -> Load `stickman/data/content_brain.json`
    POST /api/brain              -> Persist `stickman/data/content_brain.json`
    POST /api/settings           -> Persist non-secret ZINKER_* settings in `stickman/.env`
    GET  /api/logs               -> Structured events + tail of `stickman/logs/*.log`
    GET  /api/jobs               -> Active/recent background pipeline & storyline jobs
    POST /api/actions/run        -> Trigger preflight / dry_run / render / catchup / sync_playlists
    POST /api/storyline/draft    -> Turn a storyline prompt into animated beats + YT/IG metadata
    POST /api/storyline/create   -> Create/save episode, render MP4, and upload to selected targets

Usage:
    python stickman/dashboard/server.py --port 8788
    python stickman/dashboard/server.py --port 8788 --no-browser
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
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.config import (  # noqa: E402
    DAILY_QUOTA,
    DATA_DIR,
    DEFAULT_PLAYLIST_NAME,
    DEFAULT_PLAYLIST_SLUG,
    LOGS_DIR,
    SLOTS,
    STICKMAN_ROOT,
    episode_video_rel,
    get_zinker_setting,
    load_zinker_env,
    slugify,
)
from stickman.metadata_builder import build_zinker_metadata  # noqa: E402
from stickman.runner import (  # noqa: E402
    _get_logger,
    _ist_now,
    _log_event,
    _redact,
    _render_episode,
    _resolve_video_path,
    process_episode,
    verify_video_specs,
)
from stickman.story_generator import generate_story_beats  # noqa: E402
from stickman.uploaders.auth_check import (  # noqa: E402
    verify_instagram_lock,
    verify_youtube_channel_lock,
)
from stickman.uploaders.instagram_stickman import check_zinker_facebook_config  # noqa: E402
from stickman.uploaders.supabase_zinker import check_zinker_supabase_health  # noqa: E402
from zinker_v2.config import V2_LOGS_DIR, episode_v2_video_rel  # noqa: E402
from zinker_v2.metadata_builder import build_v2_metadata  # noqa: E402
from zinker_v2.runner import render_v2_episode  # noqa: E402
from zinker_v2.story_engine import generate_v2_story  # noqa: E402

WEB_DIST_DIR = STICKMAN_ROOT / "web" / "dist"
EPISODES_FILE = DATA_DIR / "stickman_episodes.json"
PLAYLISTS_FILE = DATA_DIR / "playlists.json"
BRAIN_FILE = DATA_DIR / "content_brain.json"
BIBLE_FILE = DATA_DIR / "series_bible.json"
ENV_FILE = STICKMAN_ROOT / ".env"

mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")

STATE_LOCK = threading.Lock()
ENV_LOCK = threading.Lock()
JOBS_LOCK = threading.Lock()

ALLOWED_MEDIA_PREFIXES = (
    "stickman/output/",
    "stickman/logs/",
    "stickman/assets/",
    "zinker_v2/output/",
    "zinker_v2/logs/",
)

ALLOWED_SETTINGS_KEYS = (
    "ZINKER_FREE_TIER_ONLY",
    "ZINKER_DRY_RUN",
    "ZINKER_TTS_PROVIDER",
    "ZINKER_EDGE_TTS_VOICE",
    "ZINKER_YOUTUBE_DEFAULT_PRIVACY",
    "ZINKER_TIMEZONE",
)

EDITABLE_EPISODE_FIELDS = {
    "title",
    "genre",
    "hook_line",
    "problem",
    "escalation",
    "twist",
    "lesson",
    "next_tease",
    "characters",
    "props_used",
    "playlist_name",
    "playlist_slug",
    "youtube_playlist_id",
    "youtube_privacy",
    "youtube_publish_at",
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "instagram_caption",
    "custom_storyline",
    "setting_hint",
    "runtime_mode",
    "engine",
    "status",
    "scheduled_date",
    "slot",
    "publish_time_ist",
    "youtube_url",
    "instagram_url",
    "facebook_url",
}

VALID_STATUSES = {"pending", "generated", "scheduled", "uploaded"}
VALID_SLOTS = {"morning_0900", "afternoon_1430", "evening_2000"}
VALID_ENGINES = {"zinker_v2", "stickman_svg"}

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
        k, v = k.strip(), v.strip()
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
    if str(candidate) != str(base_resolved) and not str(candidate).startswith(str(base_resolved) + os.sep):
        return None
    return candidate


def _load_episodes_state() -> dict[str, Any]:
    if not EPISODES_FILE.is_file():
        return {"channel_name": "Zinker", "daily_quota": DAILY_QUOTA, "slots": list(SLOTS), "episodes": []}
    return json.loads(EPISODES_FILE.read_text(encoding="utf-8"))


def _save_episodes_state(state: dict[str, Any]) -> None:
    tmp = EPISODES_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(EPISODES_FILE)
    try:
        from stickman.uploaders.supabase_zinker import can_write, upsert_zinker_episodes

        if can_write():
            upsert_zinker_episodes(state.get("episodes", []))
    except Exception:
        pass


def _enrich_episode(ep: dict[str, Any]) -> dict[str, Any]:
    ep_id = int(ep["episode_id"])
    engine = str(ep.get("engine") or "").strip().lower()
    is_v2 = engine == "zinker_v2" or str(ep.get("video_path") or "").replace("\\", "/").startswith("zinker_v2/")

    v2_canonical = episode_v2_video_rel(ep).replace("\\", "/")
    legacy_canonical = episode_video_rel(ep).replace("\\", "/")

    candidates: list[str] = []
    if is_v2:
        for raw_c in (ep.get("v2_video_path"), ep.get("video_path"), v2_canonical, legacy_canonical):
            c = str(raw_c or "").strip().replace("\\", "/")
            if c and c not in candidates:
                candidates.append(c)
    else:
        for raw_c in (ep.get("video_path"), legacy_canonical):
            c = str(raw_c or "").strip().replace("\\", "/")
            if c and c not in candidates:
                candidates.append(c)

    rel = candidates[0] if candidates else legacy_canonical
    video_file = REPO_ROOT / rel
    for cand in candidates:
        cand_path = REPO_ROOT / cand
        if cand_path.is_file():
            rel = cand
            video_file = cand_path
            break
    video_exists = video_file.is_file()

    v2_kf_dir = V2_LOGS_DIR / f"ep_{ep_id:02d}_keyframes"
    legacy_kf_dir = LOGS_DIR / f"ep_{ep_id:02d}_keyframes"
    v2_kfs = (
        sorted(f"/media/zinker_v2/logs/ep_{ep_id:02d}_keyframes/{p.name}" for p in v2_kf_dir.glob("keyframe_*.png"))
        if v2_kf_dir.is_dir()
        else []
    )
    legacy_kfs = (
        sorted(f"/media/stickman/logs/ep_{ep_id:02d}_keyframes/{p.name}" for p in legacy_kf_dir.glob("keyframe_*.png"))
        if legacy_kf_dir.is_dir()
        else []
    )
    if is_v2 or rel.startswith("zinker_v2/"):
        keyframes = v2_kfs or legacy_kfs
    else:
        keyframes = legacy_kfs

    out = dict(ep)
    out["video_rel"] = rel
    out["video_exists"] = video_exists
    out["video_url"] = f"/media/{rel}" if video_exists else None
    out["keyframes"] = keyframes
    out["preview_image_url"] = keyframes[0] if keyframes else None
    return out


def _load_playlists_payload(fetch_live_yt: bool = False) -> dict[str, Any]:
    with STATE_LOCK:
        if PLAYLISTS_FILE.is_file():
            data = json.loads(PLAYLISTS_FILE.read_text(encoding="utf-8"))
        else:
            data = {"channel_name": "Zinker", "daily_quota": DAILY_QUOTA, "slots": list(SLOTS), "playlists": []}

    yt_rep = verify_youtube_channel_lock(verify_live=False)
    data["has_playlist_scope"] = bool(yt_rep.get("ready_to_upload"))
    if fetch_live_yt and yt_rep.get("ready_to_upload"):
        try:
            from stickman.uploaders.youtube_stickman import list_zinker_youtube_playlists

            data["youtube_playlists"] = list_zinker_youtube_playlists()
        except Exception as exc:
            data["youtube_playlists_error"] = _redact(str(exc))
    return data


def _add_or_create_playlist(payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("playlist_name") or payload.get("title") or "").strip()
    if not title:
        raise ValueError("playlist_name is required")
    desc = str(payload.get("description") or f"Zinker Stickman Shorts — {title}").strip()
    privacy = str(payload.get("privacy") or "public").strip()
    if privacy not in {"public", "unlisted", "private"}:
        privacy = "public"
    create_on_youtube = bool(payload.get("create_on_youtube", False))

    key = slugify(title, max_len=48, fallback="zinker_playlist")
    yt_id = str(payload.get("youtube_playlist_id") or "").strip()
    yt_url = f"https://www.youtube.com/playlist?list={yt_id}" if yt_id else ""

    if create_on_youtube and not yt_id:
        from stickman.uploaders.youtube_stickman import (
            _assert_channel_lock_and_get_token,
            _create_playlist,
            _list_my_playlists,
        )

        tok = _assert_channel_lock_and_get_token()
        existing = _list_my_playlists(tok)
        yt_id = existing.get(title, "")
        if not yt_id:
            yt_id = _create_playlist(tok, title, desc, privacy=privacy)
        yt_url = f"https://www.youtube.com/playlist?list={yt_id}"

    with STATE_LOCK:
        pl_doc = json.loads(PLAYLISTS_FILE.read_text(encoding="utf-8")) if PLAYLISTS_FILE.is_file() else {"channel_name": "Zinker", "playlists": []}
        entries = pl_doc.setdefault("playlists", [])
        match = next((e for e in entries if e.get("key") == key or str(e.get("playlist_name", "")).strip().lower() == title.lower()), None)
        if match is None:
            match = {
                "key": key,
                "slug": key,
                "series_key": key,
                "series": title,
                "playlist_name": title,
                "channel_name": "Zinker",
                "playlist_volume": len(entries) + 1,
                "slot": "all",
                "publish_times_ist": ["09:00", "20:00"],
                "visual_mode": "stickman_svg_playwright",
                "description": desc,
                "privacy": privacy,
                "youtube_playlist_id": yt_id,
                "youtube_playlist_url": yt_url,
                "episode_count": 0,
                "pending_count": 0,
                "uploaded_count": 0,
                "episode_ids": [],
            }
            entries.append(match)
        else:
            match["description"] = desc
            match["privacy"] = privacy
            if yt_id:
                match["youtube_playlist_id"] = yt_id
                match["youtube_playlist_url"] = yt_url
        PLAYLISTS_FILE.write_text(json.dumps(pl_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {"ok": True, "playlist": match}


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
    data["updated_at"] = _ist_now().isoformat(timespec="seconds")
    with STATE_LOCK:
        tmp = BRAIN_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(BRAIN_FILE)
    _log_event("dashboard.brain_update", "ok", details={"keys": sorted(data.keys())})
    return data


def _read_recent_events(limit: int = 80) -> list[dict[str, Any]]:
    ev_path = LOGS_DIR / "zinker_events.jsonl"
    if not ev_path.is_file():
        return []
    lines = ev_path.read_text(encoding="utf-8", errors="replace").splitlines()
    events: list[dict[str, Any]] = []
    for raw in lines[-limit:]:
        try:
            events.append(json.loads(raw))
        except Exception:
            continue
    return list(reversed(events))


def _get_uploader_readiness() -> dict[str, Any]:
    load_zinker_env()
    yt = verify_youtube_channel_lock(verify_live=False)
    ig = verify_instagram_lock(verify_live=False)
    fb = check_zinker_facebook_config(verify_live=False)
    sb = check_zinker_supabase_health()
    return {
        "youtube": {
            "ready": bool(yt.get("ready_to_upload")),
            "channel_id": yt.get("expected_channel_id"),
            "details": f"Channel-locked ({yt.get('expected_channel_id')})" if yt.get("ready_to_upload") else "; ".join(yt.get("errors", [])),
        },
        "instagram": {
            "ready": bool(ig.get("ready_to_upload")),
            "ig_user_id": get_zinker_setting("ZINKER_IG_USER_ID", ""),
            "details": f"Instagram ready ({ig.get('hosting_mode')})" if ig.get("ready_to_upload") else "; ".join(ig.get("errors", [])),
        },
        "facebook": {
            "ready": bool(fb.get("ready_to_upload")),
            "fb_page_id": get_zinker_setting("ZINKER_FB_PAGE_ID", ""),
            "details": f"FB Page ready ({get_zinker_setting('ZINKER_FB_PAGE_ID', '')})" if fb.get("ready_to_upload") else "; ".join(fb.get("errors", [])),
        },
        "supabase": sb,
        "groq": {
            "ready": bool(get_zinker_setting("ZINKER_GROQ_API_KEY", "")),
            "model": get_zinker_setting("ZINKER_GROQ_MODEL", "openai/gpt-oss-120b"),
        },
        "cloudflare": {
            "ready": bool(get_zinker_setting("ZINKER_CLOUDFLARE_ACCOUNT_ID", "") and get_zinker_setting("ZINKER_CLOUDFLARE_API_TOKEN", "")),
            "model": get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell"),
        },
    }


def _build_overview() -> dict[str, Any]:
    load_zinker_env()
    with STATE_LOCK:
        state = _load_episodes_state()

    episodes = [_enrich_episode(ep) for ep in state.get("episodes", [])]
    ist_now = _ist_now()
    today_iso = ist_now.date().isoformat()
    launch_start = str(state.get("launch_start_date", "2026-12-08"))
    timezone_name = str(state.get("timezone", get_zinker_setting("ZINKER_TIMEZONE", "Asia/Kolkata")))

    counts = {"total": len(episodes), "pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
    genres_map: dict[str, dict[str, Any]] = {}
    for ep in episodes:
        st = str(ep.get("status", "pending"))
        counts[st] = counts.get(st, 0) + 1
        g = str(ep.get("genre") or "Custom Story")
        gb = genres_map.setdefault(g, {"genre": g, "total": 0, "uploaded": 0, "generated": 0, "pending": 0})
        gb["total"] += 1
        gb[st] = gb.get(st, 0) + 1

    env_vals = _read_env_dict()
    safe_settings = {k: env_vals.get(k, get_zinker_setting(k, "")) for k in ALLOWED_SETTINGS_KEYS}
    return {
        "brand": "Zinker Stickman Studio",
        "channel_name": "Zinker",
        "daily_quota": int(state.get("daily_quota", DAILY_QUOTA)),
        "slots": state.get("slots", list(SLOTS)),
        "launch_start_date": launch_start,
        "timezone": timezone_name,
        "today_ist": today_iso,
        "now_ist": ist_now.isoformat(timespec="seconds"),
        "counts": counts,
        "genres": list(genres_map.values()),
        "playlists": _load_playlists_payload(fetch_live_yt=False).get("playlists", []),
        "uploaders": _get_uploader_readiness(),
        "settings": safe_settings,
        "recent_logs": _read_recent_events(limit=25),
    }


def _update_episode(ep_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    with STATE_LOCK:
        state = _load_episodes_state()
        episodes = state.get("episodes", [])
        ep = next((e for e in episodes if int(e["episode_id"]) == ep_id), None)
        if ep is None:
            raise KeyError(f"Episode {ep_id} not found")

        for k, val in payload.items():
            if k not in EDITABLE_EPISODE_FIELDS:
                raise ValueError(f"Field '{k}' is not editable")
            if k == "status" and val not in VALID_STATUSES:
                raise ValueError(f"Invalid status '{val}'")
            if k == "slot" and val not in VALID_SLOTS:
                raise ValueError(f"Invalid slot '{val}'")
            if k == "engine":
                val = str(val or "").strip().lower()
                if val not in VALID_ENGINES:
                    raise ValueError(f"Invalid engine '{val}'")
            if k == "scheduled_date" and val:
                dt.date.fromisoformat(str(val))
            ep[k] = val

        ep["updated_at"] = _ist_now().isoformat(timespec="seconds")
        _save_episodes_state(state)
    _log_event("dashboard.episode_update", "ok", ep_id, ep.get("slot"), {"fields": sorted(payload.keys())})
    return _enrich_episode(ep)


def _swap_episodes(ep_a_id: int, ep_b_id: int) -> dict[str, Any]:
    if ep_a_id == ep_b_id:
        raise ValueError("Cannot swap an episode with itself")
    with STATE_LOCK:
        state = _load_episodes_state()
        episodes = state.get("episodes", [])
        ep_a = next((e for e in episodes if int(e["episode_id"]) == ep_a_id), None)
        ep_b = next((e for e in episodes if int(e["episode_id"]) == ep_b_id), None)
        if ep_a is None or ep_b is None:
            raise KeyError("One or both episode IDs were not found")
        for k in ("day", "scheduled_date", "slot", "publish_time_ist"):
            ep_a[k], ep_b[k] = ep_b.get(k), ep_a.get(k)
        now_iso = _ist_now().isoformat(timespec="seconds")
        ep_a["updated_at"] = now_iso
        ep_b["updated_at"] = now_iso
        state["episodes"] = episodes
        _save_episodes_state(state)
    _log_event("dashboard.episode_swap", "ok", details={"ep_a": ep_a_id, "ep_b": ep_b_id})
    return {"ok": True, "ep_a": _enrich_episode(ep_a), "ep_b": _enrich_episode(ep_b)}


def _update_settings(payload: dict[str, Any]) -> dict[str, str]:
    updates: dict[str, str] = {}
    for k, v in payload.items():
        if k not in ALLOWED_SETTINGS_KEYS:
            raise ValueError(f"Setting '{k}' is not editable")
        val = str(v).strip()
        if "\n" in val or "\r" in val:
            raise ValueError(f"Invalid newline in '{k}'")
        updates[k] = val

    with ENV_LOCK:
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
        remaining = dict(updates)
        new_lines: list[str] = []
        for raw_line in lines:
            stripped = raw_line.strip()
            matched_key = None
            if stripped and not stripped.startswith("#") and "=" in stripped:
                cand = stripped.split("=", 1)[0].strip()
                if cand in remaining:
                    matched_key = cand
            if matched_key is not None:
                new_lines.append(f"{matched_key}={remaining.pop(matched_key)}")
            else:
                new_lines.append(raw_line)
        for k, v in remaining.items():
            new_lines.append(f"{k}={v}")
        ENV_FILE.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        for k, v in updates.items():
            os.environ[k] = v

    _log_event("dashboard.settings_update", "ok", details={"keys": sorted(updates.keys())})
    return updates


def _build_draft_episode_from_storyline(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    storyline = str(payload.get("storyline") or "").strip()
    if len(storyline) < 6:
        raise ValueError("Please enter a storyline of at least 6 characters.")

    style_mode = str(payload.get("style_mode") or "daily_short").strip().lower()
    if style_mode not in {"daily_short", "cringe_tease", "comedy_long", "auto"}:
        style_mode = "daily_short"

    raw_engine = str(payload.get("engine") or "zinker_v2").strip().lower()
    engine = raw_engine if raw_engine in VALID_ENGINES else "zinker_v2"

    default_slot = (
        "morning_0900"
        if style_mode == "daily_short"
        else ("afternoon_1430" if style_mode == "cringe_tease" else "evening_2000")
    )
    slot = str(payload.get("slot") or default_slot).strip()
    if slot not in VALID_SLOTS:
        slot = default_slot

    chars = payload.get("characters")
    if not isinstance(chars, list) or not chars:
        chars = ["MainDoodle", "CalmFriend", "HyperFriend"]
    chars = [str(c).strip() for c in chars if str(c).strip()][:5]

    with STATE_LOCK:
        state = _load_episodes_state()
        eps = state.get("episodes", [])
        next_id = max((int(e.get("episode_id", 0)) for e in eps), default=0) + 1
        target_ep_id = int(payload["episode_id"]) if payload.get("episode_id") else next_id
        if eps:
            last_day = max(int(e.get("day", 1)) for e in eps)
            last_date = max(str(e.get("scheduled_date", _ist_now().date().isoformat())) for e in eps)
        else:
            last_day = 1
            last_date = _ist_now().date().isoformat()

    sched_date = str(payload.get("scheduled_date") or last_date or _ist_now().date().isoformat()).strip()
    if payload.get("genre"):
        genre = str(payload.get("genre")).strip()
    elif style_mode == "cringe_tease" or slot == "afternoon_1430":
        genre = "Cringe & Teasing Friends"
    elif style_mode == "daily_short" or slot == "morning_0900":
        genre = "Daily Life Relatable"
    else:
        genre = "Comedy Slapstick"
    playlist_name = str(payload.get("playlist_name") or DEFAULT_PLAYLIST_NAME).strip() or DEFAULT_PLAYLIST_NAME
    playlist_slug = slugify(playlist_name, max_len=48, fallback=DEFAULT_PLAYLIST_SLUG)

    rough_title = str(payload.get("title_override") or payload.get("title") or "").strip()
    if not rough_title:
        words = re.sub(r"[^a-zA-Z0-9\s'?!-]", "", storyline).split()[:6]
        rough_title = (" ".join(words) or "Stickman Doodle Surprise!").title()[:52]

    inferred_mode = {"morning_0900": "daily_short", "afternoon_1430": "cringe_tease"}.get(slot, "comedy_long")
    ep = {
        "episode_id": target_ep_id,
        "rank": target_ep_id,
        "day": int(payload.get("day") or (last_day + 1)),
        "scheduled_date": sched_date,
        "slot": slot,
        "publish_time_ist": {"morning_0900": "09:00", "afternoon_1430": "14:30"}.get(slot, "20:00"),
        "genre": genre,
        "runtime_mode": style_mode if style_mode in {"daily_short", "cringe_tease", "comedy_long"} else inferred_mode,
        "title": rough_title,
        "hook_line": storyline[:90],
        "problem": storyline,
        "escalation": [storyline],
        "twist": "",
        "lesson": str(payload.get("lesson") or "Stay curious and laugh together!"),
        "next_tease": "",
        "characters": chars,
        "props_used": ["scarf", "notebook"],
        "custom_storyline": storyline,
        "setting_hint": str(payload.get("setting_hint") or "").strip(),
        "force_llm": True,
        "engine": engine,
        "playlist_name": playlist_name,
        "playlist_slug": playlist_slug,
        "youtube_playlist_id": str(payload.get("youtube_playlist_id") or "").strip(),
        "status": "pending",
    }

    bible = json.loads(BIBLE_FILE.read_text(encoding="utf-8")) if BIBLE_FILE.is_file() else {}
    return ep, bible


def _record_job(job: dict[str, Any]) -> None:
    with JOBS_LOCK:
        JOBS[job["job_id"]] = job
        JOB_ORDER.insert(0, job["job_id"])
        while len(JOB_ORDER) > MAX_JOBS_HISTORY:
            old_id = JOB_ORDER.pop()
            JOBS.pop(old_id, None)


def _append_job_output(job_id: str, line: str) -> None:
    safe_line = _redact(line.rstrip("\r\n"))
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            buf = job["output_lines"]
            buf.append(safe_line)
            if len(buf) > 400:
                del buf[: len(buf) - 400]


def _finish_job(job_id: str, exit_code: int, result_extra: dict[str, Any] | None = None, error: str | None = None) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is not None:
            job["exit_code"] = exit_code
            job["status"] = "completed" if exit_code == 0 else "failed"
            job["finished_at"] = _ist_now().isoformat(timespec="seconds")
            if result_extra:
                job["result"] = result_extra
            if error:
                job["error"] = _redact(error)


def _snapshot_job(job: dict[str, Any]) -> dict[str, Any]:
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
        "result": job.get("result"),
        "output_tail": "\n".join(job.get("output_lines", [])[-160:]),
    }


def _launch_storyline_create_job(payload: dict[str, Any]) -> dict[str, Any]:
    load_zinker_env()
    ep, bible = _build_draft_episode_from_storyline(payload)

    if payload.get("title"):
        ep["title"] = str(payload["title"]).strip()[:59]
    if payload.get("hook_line"):
        ep["hook_line"] = str(payload["hook_line"]).strip()
    if payload.get("lesson"):
        ep["lesson"] = str(payload["lesson"]).strip()
    if isinstance(payload.get("story_override"), dict) and payload["story_override"].get("scenes"):
        ep["story_override"] = payload["story_override"]
        if payload["story_override"].get("title"):
            ep["title"] = str(payload["story_override"]["title"]).strip()[:59]
        if payload["story_override"].get("hook"):
            ep["hook_line"] = str(payload["story_override"]["hook"]).strip()

    for meta_k in ("youtube_title", "youtube_description", "instagram_caption", "youtube_privacy", "youtube_publish_at"):
        if payload.get(meta_k):
            ep[meta_k] = str(payload[meta_k]).strip()
    if isinstance(payload.get("youtube_tags"), list):
        ep["youtube_tags"] = [str(t).strip() for t in payload["youtube_tags"] if str(t).strip()]
    elif isinstance(payload.get("youtube_tags_str"), str) and payload["youtube_tags_str"].strip():
        ep["youtube_tags"] = [t.strip() for t in payload["youtube_tags_str"].split(",") if t.strip()]
    ep["made_for_kids"] = bool(payload.get("made_for_kids", False))

    targets: list[str] = []
    if payload.get("upload_youtube", True):
        targets.append("yt")
    if payload.get("upload_instagram", False):
        targets.append("ig")
    if payload.get("upload_facebook", False):
        targets.append("fb")
    ep["upload_targets"] = targets

    render_only = bool(payload.get("render_only", False)) or (len(targets) == 0)
    dry_run = bool(payload.get("dry_run", False))
    ep_id = int(ep["episode_id"])

    with STATE_LOCK:
        state = _load_episodes_state()
        eps = state.setdefault("episodes", [])
        idx = next((i for i, e in enumerate(eps) if int(e.get("episode_id", 0)) == ep_id), -1)
        if idx >= 0:
            eps[idx] = ep
        else:
            eps.append(ep)
        _save_episodes_state(state)

    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "job_id": job_id,
        "action": "storyline_create",
        "params": {
            "episode_id": ep_id,
            "title": ep["title"],
            "engine": ep["engine"],
            "playlist": ep["playlist_name"],
            "targets": targets,
            "render_only": render_only,
            "dry_run": dry_run,
        },
        "command": f"storyline ({ep['engine']}) -> EP{ep_id:02d} ({', '.join(targets) or 'render_only'})",
        "status": "running",
        "exit_code": None,
        "started_at": _ist_now().isoformat(timespec="seconds"),
        "finished_at": None,
        "error": None,
        "result": None,
        "output_lines": [],
    }
    _record_job(job)

    def _worker() -> None:
        logger = _get_logger("storyline_studio")
        try:
            _append_job_output(job_id, f"[1/4] Preparing Storyline EP{ep_id:02d}: '{ep['title']}' ({ep['genre']}, slot={ep['slot']})")
            with STATE_LOCK:
                st_curr = _load_episodes_state()
                ep_curr = next((e for e in st_curr["episodes"] if int(e["episode_id"]) == ep_id), ep)

            # Force fresh render for storyline creation unless reusing identical file on dry-run
            engine = str(ep_curr.get("engine") or "zinker_v2").strip().lower()
            if engine not in VALID_ENGINES:
                engine = "zinker_v2"
            ep_curr["engine"] = engine

            if engine == "zinker_v2":
                vpath = REPO_ROOT / episode_v2_video_rel(ep_curr).replace("\\", "/")
            else:
                vpath = _resolve_video_path(ep_curr)
            if not dry_run and vpath.exists():
                vpath.unlink(missing_ok=True)
            if not dry_run and ep_curr.get("video_path"):
                old_vp = REPO_ROOT / str(ep_curr["video_path"]).replace("\\", "/")
                if old_vp.exists():
                    old_vp.unlink(missing_ok=True)
            ep_curr["status"] = "pending"

            if dry_run:
                _append_job_output(job_id, f"[dry-run] Generating {engine} story beats & verifying upload locks...")
                process_episode(ep_curr, bible=bible, dry_run=True, render_only=True, logger=logger)
                _append_job_output(job_id, "[dry-run] Complete — zero files uploaded.")
                _finish_job(job_id, 0, {"episode": _enrich_episode(ep_curr)})
                return

            if engine == "zinker_v2":
                _append_job_output(
                    job_id,
                    "[2/4] Rendering 1080x1920 Zinker V2 AI Cinema (Cloudflare FLUX + Edge TTS + Whisper + Ken Burns)...",
                )
                rendered_path, story = render_v2_episode(ep_curr, bible=bible, logger=logger)
            else:
                _append_job_output(job_id, "[2/4] Rendering 1080x1920 stickman animation + Edge TTS + Whisper captions...")
                rendered_path, story = _render_episode(ep_curr, bible, logger)
            ok, spec_msg = verify_video_specs(rendered_path)
            _append_job_output(job_id, f"[3/4] Rendered MP4 verified: {spec_msg}")

            rel_video_path = rendered_path.relative_to(REPO_ROOT).as_posix()
            ep_curr["video_path"] = rel_video_path
            if engine == "zinker_v2":
                ep_curr["v2_video_path"] = rel_video_path
            ep_curr["status"] = "generated"
            ep_curr["updated_at"] = _ist_now().isoformat(timespec="seconds")
            if story.get("title"):
                ep_curr["title"] = str(story["title"]).strip()[:59]
            if story.get("hook"):
                ep_curr["hook_line"] = str(story["hook"]).strip()
            with STATE_LOCK:
                st2 = _load_episodes_state()
                for i, e in enumerate(st2["episodes"]):
                    if int(e["episode_id"]) == ep_id:
                        st2["episodes"][i] = ep_curr
                        break
                _save_episodes_state(st2)

            if render_only:
                _append_job_output(job_id, "[4/4] Render-only complete. Ready to preview & publish!")
                _finish_job(job_id, 0, {"episode": _enrich_episode(ep_curr)})
                return

            _append_job_output(
                job_id,
                f"[4/4] Uploading to {', '.join(targets).upper()} (Playlist: '{ep_curr.get('playlist_name')}', Privacy: {ep_curr.get('youtube_privacy', 'public')})...",
            )
            process_episode(ep_curr, bible=bible, dry_run=False, render_only=False, logger=logger)
            with STATE_LOCK:
                st3 = _load_episodes_state()
                for i, e in enumerate(st3["episodes"]):
                    if int(e["episode_id"]) == ep_id:
                        st3["episodes"][i] = ep_curr
                        break
                _save_episodes_state(st3)

            enriched = _enrich_episode(ep_curr)
            _append_job_output(
                job_id,
                f"Done! YouTube={enriched.get('youtube_url') or 'skipped'} | IG={enriched.get('instagram_url') or 'skipped'} | FB={enriched.get('facebook_url') or 'skipped'}",
            )
            _finish_job(job_id, 0, {"episode": enriched})
        except Exception as exc:
            _append_job_output(job_id, f"[error] {exc}")
            _finish_job(job_id, 1, None, str(exc))

    threading.Thread(target=_worker, name=f"zinker-story-{job_id}", daemon=True).start()
    with JOBS_LOCK:
        snap = _snapshot_job(JOBS[job_id])
    return {"ok": True, "job_id": job_id, "episode_id": ep_id, "job": snap}


def _launch_action_job(payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action", "")).strip()
    valid_actions = {
        "preflight",
        "auth_check",
        "dry_run",
        "run_catchup",
        "run_slot",
        "render_only",
        "sync_playlists",
        "scheduler_install",
        "scheduler_uninstall",
    }
    if action not in valid_actions:
        raise ValueError(f"Unsupported Zinker action '{action}'")

    dry_run = bool(payload.get("dry_run", False))
    engine = str(payload.get("engine") or "zinker_v2").strip().lower()
    runner_mod = "stickman.runner" if engine == "stickman_svg" else "zinker_v2.runner"
    py = sys.executable
    cmd: list[str] = [py, "-m", runner_mod]

    if action == "preflight":
        cmd.append("--preflight")
    elif action == "auth_check":
        cmd.append("--auth-check")
    elif action == "sync_playlists":
        cmd = [py, "-m", "stickman.runner", "--sync-playlists"]
    elif action == "scheduler_install":
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(REPO_ROOT / "zinker_v2" / "automation" / "setup_zinker_scheduler.ps1"),
            "-Install",
        ]
    elif action == "scheduler_uninstall":
        cmd = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(REPO_ROOT / "zinker_v2" / "automation" / "setup_zinker_scheduler.ps1"),
            "-Uninstall",
        ]
    elif action == "dry_run":
        cmd.append("--dry-run")
        if payload.get("ep") or payload.get("episode_id"):
            cmd.extend(["--ep", str(int(payload.get("ep") or payload.get("episode_id")))])
        elif payload.get("day"):
            cmd.extend(["--day", str(int(payload["day"]))])
        if payload.get("slot") in VALID_SLOTS:
            cmd.extend(["--slot", str(payload["slot"])])
    elif action == "run_catchup":
        cmd.extend(["--catch-up", "--dry-run" if dry_run else "--live"])
        if payload.get("slot") in VALID_SLOTS:
            cmd.extend(["--slot", str(payload["slot"])])
    elif action in {"run_slot", "render_only"}:
        ep_id = payload.get("episode_id") or payload.get("ep")
        if ep_id:
            cmd.extend(["--ep", str(int(ep_id))])
        elif payload.get("day"):
            cmd.extend(["--day", str(int(payload["day"]))])
        if payload.get("slot") in VALID_SLOTS:
            cmd.extend(["--slot", str(payload["slot"])])
        if action == "render_only":
            cmd.append("--render-only")
        else:
            cmd.append("--dry-run" if dry_run else "--live")

    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "job_id": job_id,
        "action": action,
        "params": payload,
        "command": " ".join(cmd),
        "status": "running",
        "exit_code": None,
        "started_at": _ist_now().isoformat(timespec="seconds"),
        "finished_at": None,
        "error": None,
        "result": None,
        "output_lines": [],
    }
    _record_job(job)

    def _worker() -> None:
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(REPO_ROOT),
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
            _finish_job(job_id, 1, None, str(exc))

    threading.Thread(target=_worker, name=f"zinker-job-{job_id}", daemon=True).start()
    with JOBS_LOCK:
        snap = _snapshot_job(JOBS[job_id])
    return {"ok": True, "job_id": job_id, "job": snap}


class ZinkerDashboardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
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
        if length > 4 * 1024 * 1024:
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
                start = max(0, size - int(end_s)) if start_s == "" else int(start_s)
                end = (size - 1) if (start_s == "" or not end_s) else int(end_s)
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

        if path == "/" or path == "/index.html":
            idx = WEB_DIST_DIR / "index.html"
            if idx.is_file():
                self._serve_file(idx)
            else:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Zinker web UI not built yet. Run npm run build in stickman/web."})
            return

        if path.startswith(("/assets/", "/brand/")):
            target = _safe_resolve_under(WEB_DIST_DIR, path.lstrip("/"))
            if target is not None and target.is_file():
                self._serve_file(target)
                return

        if path.startswith("/media/"):
            rel = path[len("/media/"):]
            target = _safe_resolve_under(REPO_ROOT, rel)
            if target is None:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid media path"})
                return
            rel_posix = target.relative_to(REPO_ROOT.resolve()).as_posix()
            if not any(rel_posix.startswith(p) for p in ALLOWED_MEDIA_PREFIXES):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Media path outside Zinker media directories"})
                return
            self._serve_file(target, support_range=True)
            return

        if path == "/api/overview":
            try:
                self._send_json(HTTPStatus.OK, _build_overview())
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _redact(str(exc))})
            return

        if path == "/api/episodes":
            try:
                with STATE_LOCK:
                    state = _load_episodes_state()
                eps = [_enrich_episode(ep) for ep in state.get("episodes", [])]
                self._send_json(HTTPStatus.OK, {"total": len(eps), "episodes": eps})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _redact(str(exc))})
            return

        if path == "/api/playlists":
            try:
                live = (qs.get("live") or ["0"])[0] in {"1", "true", "yes"}
                self._send_json(HTTPStatus.OK, _load_playlists_payload(fetch_live_yt=live))
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _redact(str(exc))})
            return

        if path == "/api/brain":
            try:
                self._send_json(HTTPStatus.OK, {"ok": True, "brain": _load_brain_payload()})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _redact(str(exc))})
            return

        if path == "/api/insights":
            try:
                from zinker_v2.insights_engine import INSIGHTS_FILE

                data = json.loads(INSIGHTS_FILE.read_text(encoding="utf-8")) if INSIGHTS_FILE.is_file() else {}
                self._send_json(HTTPStatus.OK, {"ok": True, "insights": data})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _redact(str(exc))})
            return

        if path == "/api/logs":
            try:
                limit = max(1, min(200, int((qs.get("limit") or ["80"])[0])))
                events = _read_recent_events(limit=limit)
                log_files = sorted(LOGS_DIR.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) if LOGS_DIR.is_dir() else []
                tail_text = ""
                selected_name = log_files[0].name if log_files else ""
                if log_files:
                    tail_text = _redact("\n".join(log_files[0].read_text(encoding="utf-8", errors="replace").splitlines()[-200:]))
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "events": events,
                        "files": [{"name": f.name, "size_bytes": f.stat().st_size} for f in log_files],
                        "selected_file": selected_name,
                        "tail": tail_text,
                    },
                )
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _redact(str(exc))})
            return

        if path == "/api/jobs":
            with JOBS_LOCK:
                jobs_list = [_snapshot_job(JOBS[jid]) for jid in JOB_ORDER if jid in JOBS]
            self._send_json(HTTPStatus.OK, {"jobs": jobs_list})
            return

        # SPA fallback
        idx = WEB_DIST_DIR / "index.html"
        if idx.is_file() and not path.startswith("/api/"):
            self._serve_file(idx)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            payload = self._read_json_body()
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        if path == "/api/storyline/draft":
            try:
                load_zinker_env()
                ep, bible = _build_draft_episode_from_storyline(payload)
                if ep.get("engine") == "zinker_v2":
                    story = generate_v2_story(ep, bible)
                    meta = build_v2_metadata(ep, story)
                else:
                    story = generate_story_beats(ep, bible)
                    meta = build_zinker_metadata(ep, story)
                est_dur = round(sum(float(s.get("duration_hint", 4.5)) for s in story.get("scenes", [])), 1)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "episode_draft": ep,
                        "story": story,
                        "metadata": meta,
                        "estimated_duration_sec": est_dur,
                        "critic_score": story.get("critic_score"),
                    },
                )
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        if path == "/api/storyline/create":
            try:
                res = _launch_storyline_create_job(payload)
                self._send_json(HTTPStatus.ACCEPTED, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        if path == "/api/playlists":
            try:
                res = _add_or_create_playlist(payload)
                self._send_json(HTTPStatus.OK, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        if path == "/api/episodes/swap":
            try:
                res = _swap_episodes(int(payload["ep_a"]), int(payload["ep_b"]))
                self._send_json(HTTPStatus.OK, res)
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        m_ep = re.match(r"^/api/episodes/(\d+)$", path)
        if m_ep:
            try:
                updated = _update_episode(int(m_ep.group(1)), payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "episode": updated})
            except KeyError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        if path == "/api/settings":
            try:
                updated_settings = _update_settings(payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "updated": updated_settings})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        if path == "/api/brain":
            try:
                brain_payload = payload.get("brain") if isinstance(payload.get("brain"), dict) else payload
                saved = _save_brain_payload(brain_payload)
                self._send_json(HTTPStatus.OK, {"ok": True, "brain": saved})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        if path == "/api/insights/sync":
            try:
                from zinker_v2.insights_engine import sync_zinker_insights

                res = sync_zinker_insights(apply_to_queue=True, dry_run=False)
                self._send_json(HTTPStatus.OK, {"ok": True, "insights": res, "brain": _load_brain_payload()})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": _redact(str(exc))})
            return

        if path == "/api/actions/run":
            try:
                res = _launch_action_job(payload)
                self._send_json(HTTPStatus.ACCEPTED, res)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": _redact(str(exc))})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})


def main() -> None:
    load_zinker_env()
    parser = argparse.ArgumentParser(description="Zinker Stickman Studio HTTP server.")
    parser.add_argument("--port", type=int, default=8788, help="Port to bind on 127.0.0.1 (default: 8788)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    args = parser.parse_args()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), ZinkerDashboardHandler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Zinker Stickman Studio running at {url} (Ctrl+C to stop)")

    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Zinker Studio...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
