"""Shared multi-channel local Command Center HTTP & REST API (`BaseDashboardApp`).

Uses strictly Python stdlib (`http.server.ThreadingHTTPServer`) with zero extra
dependencies. Serves static SPA bundles, byte-range `/media/...` streams,
channel-isolated episode/playlist/brain/settings/log/job APIs, and extensible
plugin-specific routes via `register_routes(extra_get, extra_post)`.
"""

from __future__ import annotations

import datetime as dt
import hmac
import inspect
import io
import json
import logging
import mimetypes
import re
import secrets
import subprocess
import sys
import threading
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from core.auth import ChannelLockValidator
from core.config import REPO_ROOT, ChannelConfig
from core.storage import BaseSupabaseStore, ChannelSupabaseStore
from core.shared.util import (
    atomic_write_json,
    atomic_write_text,
    channel_now as _channel_now,
    redact_obj,
    slugify as _shared_slugify,
)
from core.telemetry import redact_secrets
from core.uploaders import MetaChannelUploader, YouTubeChannelUploader
from core.plugins.base import CreativePlugin

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")

BASE_EDITABLE_EPISODE_FIELDS: frozenset[str] = frozenset(
    {
        "title",
        "hook",
        "hook_line",
        "takeaway",
        "visual_idea",
        "youtube_title",
        "youtube_description",
        "youtube_tags",
        "youtube_playlist_id",
        "youtube_privacy",
        "youtube_publish_at",
        "instagram_caption",
        "playlist_name",
        "playlist_slug",
        "status",
        "scheduled_date",
        "slot",
        "publish_time_ist",
        "youtube_url",
        "instagram_url",
        "facebook_url",
    }
)

VALID_STATUSES: frozenset[str] = frozenset({"pending", "generated", "scheduled", "uploaded"})

BASE_SETTINGS_KEYS: tuple[str, ...] = (
    "FREE_TIER_ONLY",
    "DRY_RUN",
    "TTS_PROVIDER",
    "EDGE_TTS_VOICE",
    "GEMINI_TTS_VOICE",
    "VISUAL_PROVIDER",
    "YOUTUBE_DEFAULT_PRIVACY",
    "LAUNCH_START_DATE",
    "TIMEZONE",
)

MAX_JOBS_HISTORY = 50


class _ThreadLocalStreamProxy:
    """Thread-safe stream router so concurrent job threads never clobber global sys.stdout/stderr."""

    def __init__(self, orig: Any) -> None:
        self._orig = orig
        self._tls = threading.local()

    def set_buffer(self, buf: io.StringIO | None) -> None:
        self._tls.buf = buf

    def write(self, data: str) -> int:
        buf = getattr(self._tls, "buf", None)
        if buf is not None:
            return buf.write(data)
        return self._orig.write(data)

    def flush(self) -> None:
        buf = getattr(self._tls, "buf", None)
        if buf is not None:
            buf.flush()
            return
        self._orig.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._orig, name)


class _ThreadScopedLogHandler(logging.Handler):
    """Capture logging records emitted on a single worker thread into its StringIO buffer."""

    def __init__(self, thread_id: int, buf: io.StringIO) -> None:
        super().__init__()
        self._thread_id = thread_id
        self._buf = buf
        self.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread != self._thread_id:
            return
        try:
            self._buf.write(self.format(record) + "\n")
        except Exception:
            pass


_STREAM_PROXY_LOCK = threading.Lock()
_STDOUT_PROXY: _ThreadLocalStreamProxy | None = None
_STDERR_PROXY: _ThreadLocalStreamProxy | None = None


def _ensure_stream_proxies() -> tuple[_ThreadLocalStreamProxy, _ThreadLocalStreamProxy]:
    global _STDOUT_PROXY, _STDERR_PROXY
    with _STREAM_PROXY_LOCK:
        if not isinstance(sys.stdout, _ThreadLocalStreamProxy):
            _STDOUT_PROXY = _ThreadLocalStreamProxy(sys.stdout)
            sys.stdout = _STDOUT_PROXY  # type: ignore[assignment]
        else:
            _STDOUT_PROXY = sys.stdout
        if not isinstance(sys.stderr, _ThreadLocalStreamProxy):
            _STDERR_PROXY = _ThreadLocalStreamProxy(sys.stderr)
            sys.stderr = _STDERR_PROXY  # type: ignore[assignment]
        else:
            _STDERR_PROXY = sys.stderr
        return _STDOUT_PROXY, _STDERR_PROXY


def _safe_resolve_under(base_dir: Path, rel_path: str) -> Path | None:
    cleaned = unquote(rel_path).replace("\\", "/").lstrip("/")
    if not cleaned or "\x00" in cleaned:
        return None
    parts = [p for p in cleaned.split("/") if p]
    if any(p in {".", ".."} for p in parts):
        return None
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / Path(*parts)).resolve()
    try:
        if not candidate.is_relative_to(base_resolved):
            return None
    except AttributeError:  # pragma: no cover
        if candidate != base_resolved and base_resolved not in candidate.parents:
            return None
    return candidate


def _is_under_any(path: Path, allowed_dirs: tuple[Path, ...]) -> bool:
    resolved = path.resolve()
    for base in allowed_dirs:
        base_res = base.resolve()
        if resolved == base_res or base_res in resolved.parents:
            return True
    return False


def _read_env_dict(env_file: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_file.is_file():
        return values
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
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


def _slugify(text: str, max_len: int = 48, fallback: str = "playlist") -> str:
    return _shared_slugify(text, max_len, fallback)


class BaseDashboardApp:
    """Reusable stdlib HTTP & REST API server bound to one isolated `ChannelConfig`."""

    def __init__(
        self,
        cfg: ChannelConfig,
        plugin: CreativePlugin,
        runner_factory: Callable[[], Any],
        web_dist_dir: Path | str,
        port: int = 8787,
        *,
        store: BaseSupabaseStore | None = None,
        lock: ChannelLockValidator | None = None,
        repo_root: Path = REPO_ROOT,
        host: str = "127.0.0.1",
    ) -> None:
        self.cfg = cfg
        self.plugin = plugin
        self.runner_factory = runner_factory
        self.web_dist_dir = Path(web_dist_dir)
        self.port = int(port)
        self.host = host
        self.repo_root = Path(repo_root)
        self.lock = lock or ChannelLockValidator(cfg, [cfg], repo_root=self.repo_root)
        self.store = store if store is not None else ChannelSupabaseStore(cfg)
        self.yt = YouTubeChannelUploader(cfg, self.lock, repo_root=self.repo_root)
        self.meta = MetaChannelUploader(cfg, self.lock, repo_root=self.repo_root)

        self.state_lock = threading.RLock()
        self.env_lock = threading.Lock()
        self.jobs_lock = threading.Lock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self.job_order: list[str] = []
        self.auth_token: str = secrets.token_urlsafe(32)

        self._extra_get_routes: list[tuple[str, Callable[..., Any]]] = []
        self._extra_post_routes: list[tuple[str, Callable[..., Any]]] = []
        self.server: ThreadingHTTPServer | None = None
        self._server_thread: threading.Thread | None = None

    def register_routes(
        self,
        extra_get: dict[str, Callable[..., Any]] | None = None,
        extra_post: dict[str, Callable[..., Any]] | None = None,
    ) -> None:
        """Register plugin-specific GET or POST endpoint handlers."""
        for route, fn in (extra_get or {}).items():
            self._extra_get_routes.append((str(route), fn))
        for route, fn in (extra_post or {}).items():
            self._extra_post_routes.append((str(route), fn))

    def now(self) -> dt.datetime:
        return _channel_now(self.cfg.timezone)

    def _secret_values(self) -> list[str]:
        return [
            str(v).strip()
            for k, v in self.cfg.env.items()
            if any(tag in k.upper() for tag in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CLOUDINARY_URL"))
            and len(str(v or "").strip()) >= 6
        ]

    def redact(self, text: str) -> str:
        return redact_secrets(text, self._secret_values())

    def log_event(
        self,
        event_type: str,
        *,
        episode_id: int | None = None,
        slot: str | None = None,
        status: str = "info",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.cfg.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {
            "timestamp": self.now().isoformat(timespec="seconds"),
            "channel": self.cfg.slug,
            "event_type": event_type,
            "episode_id": episode_id,
            "slot": slot,
            "status": status,
        }
        if details is not None:
            entry["details"] = redact_obj(details, self._secret_values())

        ev_file = self.cfg.paths.logs_dir / f"{self.cfg.slug}_events.jsonl"
        with open(ev_file, "a", encoding="utf-8") as fh:
            fh.write(self.redact(json.dumps(redact_obj(entry, self._secret_values()), ensure_ascii=False)) + "\n")
        return entry

    def allowed_media_dirs(self) -> tuple[Path, ...]:
        """Return strictly scoped media directories belonging to this channel."""
        dirs = [
            self.cfg.paths.output_dir,
            self.cfg.paths.logs_dir,
            self.cfg.paths.root / "assets",
            self.cfg.paths.root / "custom_scenes",
            self.cfg.paths.root / "output",
            self.cfg.paths.root / "logs",
            self.repo_root / "assets",
        ]
        return tuple(dirs)

    def allowed_settings_keys(self) -> tuple[str, ...]:
        """Return non-secret `.env` setting keys writable through `/api/settings`."""
        prefix = self.cfg.env_prefix
        keys: list[str] = []
        for k in BASE_SETTINGS_KEYS:
            keys.append(f"{prefix}{k}" if prefix else k)
        return tuple(keys)

    def editable_episode_fields(self) -> set[str]:
        return set(BASE_EDITABLE_EPISODE_FIELDS) | set(self.plugin.extra_editable_fields())

    def valid_slots(self) -> set[str]:
        if self.cfg.slots:
            return set(self.cfg.slots.keys()) | {"morning", "afternoon"}
        return {"morning", "afternoon", "morning_0900", "afternoon_1430", "evening_2000"}

    def load_episodes_state(self) -> dict[str, Any]:
        ep_file = self.cfg.paths.episodes_file
        with self.state_lock:
            if not ep_file.is_file():
                return {
                    "channel_name": self.cfg.display_name,
                    "launch_start_date": self.cfg.launch_start_date,
                    "timezone": self.cfg.timezone,
                    "daily_quota": self.cfg.daily_quota,
                    "slots": list(self.cfg.slots.keys()),
                    "episodes": [],
                }
            return json.loads(ep_file.read_text(encoding="utf-8"))

    def save_episodes_state(self, state: dict[str, Any]) -> None:
        ep_file = self.cfg.paths.episodes_file
        with self.state_lock:
            atomic_write_json(ep_file, state, indent=2, ensure_ascii=False)

        if self.store is not None:
            try:
                if self.store.can_write():
                    self.store.upsert_config(state)
                    self.store.upsert_episodes(state.get("episodes") or [])
            except Exception:
                pass

    def enrich_episode(self, ep: dict[str, Any]) -> dict[str, Any]:
        ep_id = int(ep.get("episode_id") or 0)
        resolved = self.plugin.resolve_media_path(ep)
        video_rel = ""
        if resolved is not None and resolved.is_file():
            try:
                video_rel = resolved.resolve().relative_to(self.repo_root.resolve()).as_posix()
            except ValueError:
                video_rel = str(resolved)
        else:
            video_rel = str(ep.get("video_path") or "").replace("\\", "/")

        video_exists = bool(resolved is not None and resolved.is_file())
        poster_rel = str(ep.get("poster_path") or "").replace("\\", "/")
        poster_exists = bool(poster_rel and (self.repo_root / poster_rel).is_file())

        kf_dir = self.cfg.paths.logs_dir / f"ep_{ep_id:02d}_keyframes"
        keyframes: list[str] = []
        if kf_dir.is_dir():
            def _kf_sort_key(p: Path) -> tuple[int, str]:
                m = re.search(r"keyframe_(\d+)", p.stem) or re.search(r"(\d+)", p.stem)
                return (int(m.group(1)) if m else 10**9, p.name)

            for p in sorted(kf_dir.glob("keyframe_*.png"), key=_kf_sort_key):
                try:
                    rel_kf = p.resolve().relative_to(self.repo_root.resolve()).as_posix()
                    keyframes.append(f"/media/{rel_kf}")
                except ValueError:
                    pass

        out = dict(ep)
        out["video_rel"] = video_rel
        out["video_exists"] = video_exists
        out["video_url"] = f"/media/{video_rel}" if video_exists and video_rel else None
        out["poster_rel"] = poster_rel
        out["poster_exists"] = poster_exists
        out["poster_url"] = f"/media/{poster_rel}" if poster_exists else None
        out["keyframes"] = keyframes
        out["preview_image_url"] = keyframes[0] if keyframes else (out["poster_url"] if poster_exists else None)
        return out

    def load_playlists_payload(self, fetch_live_yt: bool = False) -> dict[str, Any]:
        pl_file = self.cfg.paths.playlists_file
        with self.state_lock:
            if pl_file.is_file():
                data = json.loads(pl_file.read_text(encoding="utf-8"))
            else:
                data = {
                    "channel_name": self.cfg.display_name,
                    "daily_quota": self.cfg.daily_quota,
                    "slots": list(self.cfg.slots.keys()),
                    "playlists": [],
                }
        yt_rep = self.yt.check_youtube_config(verify_live=False)
        data["has_playlist_scope"] = bool(yt_rep.get("has_playlist_scope"))
        if fetch_live_yt and yt_rep.get("ready_to_upload"):
            data["youtube_ready"] = True
        return data

    def save_playlist_entry(self, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("playlist_name") or payload.get("title") or "").strip()
        if not title:
            raise ValueError("playlist_name is required")
        desc = str(payload.get("description") or f"{self.cfg.display_name} — {title}").strip()
        privacy = str(payload.get("privacy") or self.cfg.default_privacy or "public").strip()
        if privacy not in {"public", "unlisted", "private"}:
            privacy = "public"

        key = _slugify(title)
        yt_id = str(payload.get("youtube_playlist_id") or "").strip()
        yt_url = f"https://www.youtube.com/playlist?list={yt_id}" if yt_id else ""
        pl_file = self.cfg.paths.playlists_file

        with self.state_lock:
            pl_doc = (
                json.loads(pl_file.read_text(encoding="utf-8"))
                if pl_file.is_file()
                else {"channel_name": self.cfg.display_name, "playlists": []}
            )
            entries = pl_doc.setdefault("playlists", [])
            match = next(
                (
                    e
                    for e in entries
                    if e.get("key") == key
                    or str(e.get("playlist_name") or "").strip().lower() == title.lower()
                ),
                None,
            )
            if match is None:
                match = {
                    "key": key,
                    "slug": key,
                    "series_key": key,
                    "series": title,
                    "playlist_name": title,
                    "channel_name": self.cfg.display_name,
                    "playlist_volume": len(entries) + 1,
                    "description": desc,
                    "privacy": privacy,
                    "youtube_playlist_id": yt_id,
                    "youtube_playlist_url": yt_url,
                    "episode_ids": [],
                }
                entries.append(match)
            else:
                match["description"] = desc
                match["privacy"] = privacy
                if yt_id:
                    match["youtube_playlist_id"] = yt_id
                    match["youtube_playlist_url"] = yt_url
            atomic_write_json(pl_file, pl_doc, indent=2, ensure_ascii=False)

        if self.store is not None and self.store.can_write():
            try:
                self.store.upsert_playlists(entries)
            except Exception:
                pass
        return {"ok": True, "playlist": match}

    def load_brain_payload(self) -> dict[str, Any]:
        bfile = self.cfg.paths.content_brain_file
        with self.state_lock:
            if bfile.is_file():
                raw = bfile.read_text(encoding="utf-8").strip()
                if raw:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        return data
        return {}

    def save_brain_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Brain payload must be a JSON object")
        data = dict(payload)
        data["updated_at"] = self.now().isoformat(timespec="seconds")
        bfile = self.cfg.paths.content_brain_file
        with self.state_lock:
            atomic_write_json(bfile, data, indent=2, ensure_ascii=False)
        self.log_event("dashboard.brain_update", status="ok", details={"keys": sorted(data.keys())})
        return data

    def _get_uploader_readiness(self) -> dict[str, Any]:
        def _yt() -> dict[str, Any]:
            rep = self.yt.check_youtube_config(verify_live=False)
            return {
                "ready": bool(rep.get("ready_to_upload")),
                "has_playlist_scope": bool(rep.get("has_playlist_scope")),
                "channel_id": rep.get("expected_channel_id"),
                "details": (
                    f"YouTube OAuth ready ({rep.get('client_type')})"
                    if rep.get("ready_to_upload")
                    else ("; ".join(rep.get("errors") or []) or "YouTube not configured")
                ),
            }

        def _meta() -> dict[str, Any]:
            ig = self.meta.check_instagram_config(verify_live=False)
            fb = self.meta.check_facebook_config(verify_live=False)
            return {"ig": ig, "fb": fb}

        with ThreadPoolExecutor(max_workers=2) as pool:
            yt_fut = pool.submit(_yt)
            meta_fut = pool.submit(_meta)
            yt_info = yt_fut.result(timeout=8)
            meta_info = meta_fut.result(timeout=8)

        ig = meta_info["ig"]
        fb = meta_info["fb"]
        supa = self.store.check_health() if self.store is not None else {"ok": False, "status": "disabled"}

        return {
            "youtube": yt_info,
            "instagram": {
                "ready": bool(ig.get("ready_to_upload")),
                "details": (
                    f"Instagram ready ({ig.get('hosting_mode')})"
                    if ig.get("ready_to_upload")
                    else ("; ".join(ig.get("errors") or []) or "Instagram not configured")
                ),
            },
            "facebook": {
                "ready": bool(fb.get("ready_to_upload")),
                "details": (
                    f"Facebook Page ready ({fb.get('fb_page_id')})"
                    if fb.get("ready_to_upload")
                    else ("; ".join(fb.get("errors") or []) or "Facebook not configured")
                ),
            },
            "cloudinary": {
                "ready": bool(ig.get("has_cloudinary")),
                "details": "CLOUDINARY_URL configured" if ig.get("has_cloudinary") else "Missing CLOUDINARY_URL",
            },
            "supabase": supa,
        }

    def read_recent_events(self, limit: int = 100) -> list[dict[str, Any]]:
        logs_dir = self.cfg.paths.logs_dir
        if not logs_dir.is_dir():
            return []
        candidates = [
            logs_dir / f"{self.cfg.slug}_events.jsonl",
            logs_dir / "pipeline_events.jsonl",
            logs_dir / "zinker_events.jsonl",
            logs_dir / "zinker_v2_events.jsonl",
        ]
        events: list[dict[str, Any]] = []
        for ev_path in candidates:
            if not ev_path.is_file():
                continue
            for raw in ev_path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict):
                        events.append(obj)
                except Exception:
                    continue
        events.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)
        return events[:limit]

    def build_overview(self) -> dict[str, Any]:
        state = self.load_episodes_state()
        episodes = [self.enrich_episode(ep) for ep in state.get("episodes") or [] if isinstance(ep, dict)]
        now_dt = self.now()
        today_iso = now_dt.date().isoformat()
        launch_start = str(state.get("launch_start_date") or self.cfg.launch_start_date)
        timezone_name = str(state.get("timezone") or self.cfg.timezone)

        counts: dict[str, int] = {"total": len(episodes), "pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
        weeks_map: dict[int, dict[str, Any]] = {}
        series_map: dict[str, dict[str, Any]] = {}
        genres_map: dict[str, dict[str, Any]] = {}

        pl_payload = self.load_playlists_payload(fetch_live_yt=False)
        pl_by_series = {p.get("series"): p for p in pl_payload.get("playlists") or [] if isinstance(p, dict) and p.get("series")}

        for ep in episodes:
            st = str(ep.get("status") or "pending")
            counts[st] = counts.get(st, 0) + 1

            wk = int(ep.get("week") or (((max(1, int(ep.get("day") or 1)) - 1) // 7) + 1))
            sdate = str(ep.get("scheduled_date") or launch_start)
            wb = weeks_map.setdefault(
                wk,
                {
                    "week": wk,
                    "week_label": ep.get("week_label") or f"Week {wk}",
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

            ser = str(ep.get("series") or ep.get("genre") or "General")
            pl_info = pl_by_series.get(ser, {})
            sb = series_map.setdefault(
                ser,
                {
                    "series": ser,
                    "playlist_name": pl_info.get("playlist_name") or ep.get("playlist_name") or ser,
                    "youtube_playlist_id": pl_info.get("youtube_playlist_id") or ep.get("youtube_playlist_id"),
                    "youtube_playlist_url": pl_info.get("youtube_playlist_url"),
                    "total": 0,
                    "pending": 0,
                    "generated": 0,
                    "scheduled": 0,
                    "uploaded": 0,
                },
            )
            sb["total"] += 1
            sb[st] = sb.get(st, 0) + 1

            genre = str(ep.get("genre") or ep.get("series") or "General")
            gb = genres_map.setdefault(
                genre, {"genre": genre, "total": 0, "pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
            )
            gb["total"] += 1
            gb[st] = gb.get(st, 0) + 1

        today_slots = [ep for ep in episodes if ep.get("scheduled_date") == today_iso]
        upcoming_slots = [
            ep for ep in episodes if str(ep.get("scheduled_date") or "") > today_iso and ep.get("status") != "uploaded"
        ][:6]

        env_vals = _read_env_dict(self.cfg.paths.env_file)
        allowed_keys = self.allowed_settings_keys()
        settings = {k: env_vals.get(k, self.cfg.setting(k, "")) for k in allowed_keys}

        return {
            "slug": self.cfg.slug,
            "brand": self.cfg.display_name,
            "brand_name": self.cfg.display_name,
            "channel_name": self.cfg.display_name,
            "creative_plugin": self.cfg.creative_plugin,
            "ist_now": now_dt.isoformat(timespec="seconds"),
            "now_ist": now_dt.isoformat(timespec="seconds"),
            "today_date": today_iso,
            "today_ist": today_iso,
            "launch_start_date": launch_start,
            "timezone": timezone_name,
            "daily_quota": int(state.get("daily_quota") or self.cfg.daily_quota),
            "min_gap_minutes": self.cfg.min_gap_minutes,
            "slots": list(self.cfg.slots.keys()),
            "upload_targets": list(self.cfg.upload_targets),
            "counts": counts,
            "weeks": [weeks_map[w] for w in sorted(weeks_map)],
            "series": list(series_map.values()),
            "genres": list(genres_map.values()),
            "playlists": pl_payload.get("playlists") or [],
            "has_playlist_scope": bool(pl_payload.get("has_playlist_scope", False)),
            "today_slots": today_slots,
            "upcoming_slots": upcoming_slots,
            "uploaders": self._get_uploader_readiness(),
            "env_keys": {
                "has_gemini_key": bool(self.cfg.setting("GEMINI_API_KEY", "")),
                "has_groq_key": bool(self.cfg.setting("GROQ_API_KEY", "")),
                "has_cloudflare_ai": bool(self.cfg.setting("CLOUDFLARE_ACCOUNT_ID", ""))
                and bool(self.cfg.setting("CLOUDFLARE_API_TOKEN", "")),
                "has_youtube_secrets": self.cfg.resolve_youtube_secrets_path(self.repo_root).is_file(),
                "has_youtube_token": self.cfg.resolve_youtube_token_path(self.repo_root).is_file(),
                "has_ig_user_id": bool(self.cfg.setting("IG_USER_ID", "")),
                "has_fb_page_id": bool(self.cfg.setting("FB_PAGE_ID", "")),
                "has_meta_token": bool(self.cfg.setting("META_ACCESS_TOKEN", "")),
                "has_cloudinary_url": bool(self.cfg.setting("CLOUDINARY_URL", "")),
            },
            "settings": settings,
            "recent_logs": self.read_recent_events(limit=25),
        }

    def update_episode(self, episode_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        editable = self.editable_episode_fields()
        valid_slots = self.valid_slots()
        with self.state_lock:
            state = self.load_episodes_state()
            episodes = state.get("episodes") or []
            target = next((ep for ep in episodes if int(ep.get("episode_id", -1)) == episode_id), None)
            if target is None:
                raise KeyError(f"Episode {episode_id} not found")

            launch_start_iso = str(state.get("launch_start_date") or self.cfg.launch_start_date)
            for field, val in payload.items():
                if field not in editable:
                    raise ValueError(f"Field '{field}' is not editable")
                if field == "status":
                    s_val = str(val).strip()
                    if s_val not in VALID_STATUSES:
                        raise ValueError(f"Invalid status '{s_val}'")
                    target["status"] = s_val
                elif field == "slot":
                    sl_val = str(val).strip()
                    if valid_slots and sl_val not in valid_slots:
                        raise ValueError(f"Invalid slot '{sl_val}'")
                    target["slot"] = sl_val
                    if sl_val in self.cfg.slots:
                        target["publish_time_ist"] = self.cfg.slots[sl_val].time_ist
                elif field == "scheduled_date":
                    d_str = str(val).strip()
                    if d_str:
                        start_d = dt.date.fromisoformat(launch_start_iso)
                        cur_d = dt.date.fromisoformat(d_str)
                        day_num = max(1, (cur_d - start_d).days + 1)
                        wk = ((day_num - 1) // 7) + 1
                        target["scheduled_date"] = d_str
                        target["day"] = day_num
                        target["week"] = wk
                elif field == "youtube_tags":
                    if isinstance(val, str):
                        tags = [t.strip() for t in val.split(",") if t.strip()]
                    elif isinstance(val, list):
                        tags = [str(t).strip() for t in val if str(t).strip()]
                    else:
                        raise ValueError("youtube_tags must be a list or comma-separated string")
                    target["youtube_tags"] = tags
                elif field in {"youtube_url", "instagram_url", "facebook_url"}:
                    s = str(val).strip() if val is not None else ""
                    target[field] = s or None
                else:
                    target[field] = val

            target["updated_at"] = self.now().isoformat(timespec="seconds")
            self.save_episodes_state(state)
            enriched = self.enrich_episode(target)
        self.log_event(
            "dashboard.episode_update",
            episode_id=episode_id,
            slot=enriched.get("slot"),
            status="ok",
            details={"updated_fields": sorted(payload.keys())},
        )
        return enriched

    def swap_episodes(self, ep_a_id: int, ep_b_id: int) -> dict[str, Any]:
        if ep_a_id == ep_b_id:
            raise ValueError("ep_a and ep_b must be different episode IDs")

        with self.state_lock:
            state = self.load_episodes_state()
            episodes = state.get("episodes") or []
            ep_a = next((ep for ep in episodes if int(ep.get("episode_id", -1)) == ep_a_id), None)
            ep_b = next((ep for ep in episodes if int(ep.get("episode_id", -1)) == ep_b_id), None)
            if ep_a is None or ep_b is None:
                raise KeyError("One or both episode IDs were not found")

            for k in ("day", "scheduled_date", "week", "week_label", "slot", "publish_time_ist"):
                if k in ep_a or k in ep_b:
                    ep_a[k], ep_b[k] = ep_b.get(k), ep_a.get(k)

            now_iso = self.now().isoformat(timespec="seconds")
            ep_a["updated_at"] = now_iso
            ep_b["updated_at"] = now_iso
            state["episodes"] = episodes
            self.save_episodes_state(state)
            ep_a_out = self.enrich_episode(ep_a)
            ep_b_out = self.enrich_episode(ep_b)

        self.log_event("dashboard.episode_swap", status="ok", details={"ep_a": ep_a_id, "ep_b": ep_b_id})
        return {
            "ok": True,
            "swapped": [ep_a_id, ep_b_id],
            "ep_a": ep_a_out,
            "ep_b": ep_b_out,
        }

    def update_settings(self, payload: dict[str, Any]) -> dict[str, str]:
        """Persist non-secret settings strictly to `self.cfg.paths.env_file` (never mutating `os.environ`)."""
        allowed = set(self.allowed_settings_keys())
        prefix = self.cfg.env_prefix
        updates: dict[str, str] = {}
        for raw_k, v in payload.items():
            key = str(raw_k).strip()
            if prefix and not key.startswith(prefix) and f"{prefix}{key}" in allowed:
                key = f"{prefix}{key}"
            if key not in allowed:
                raise ValueError(f"Setting '{raw_k}' is not editable via dashboard")
            val = str(v).strip()
            if "\n" in val or "\r" in val:
                raise ValueError(f"Invalid newline in setting '{key}'")
            if key.endswith("LAUNCH_START_DATE") and val:
                dt.date.fromisoformat(val)
            updates[key] = val

        env_file = self.cfg.paths.env_file
        with self.env_lock:
            env_file.parent.mkdir(parents=True, exist_ok=True)
            lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.is_file() else []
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
            atomic_write_text(env_file, "\n".join(new_lines) + "\n", encoding="utf-8")
            for k, v in updates.items():
                self.cfg.env[k] = v

        self.log_event("dashboard.settings_update", status="ok", details={"keys": sorted(updates.keys())})
        return updates

    def record_job(self, job: dict[str, Any]) -> None:
        with self.jobs_lock:
            self.jobs[job["job_id"]] = job
            self.job_order.insert(0, job["job_id"])
            while len(self.job_order) > MAX_JOBS_HISTORY:
                old_id = self.job_order.pop()
                self.jobs.pop(old_id, None)

    def append_job_output(self, job_id: str, line: str) -> None:
        safe_line = self.redact(line.rstrip("\r\n"))
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if job is not None:
                buf = job["output_lines"]
                buf.append(safe_line)
                if len(buf) > 400:
                    del buf[: len(buf) - 400]

    def finish_job(
        self,
        job_id: str,
        exit_code: int,
        *,
        result_extra: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if job is not None:
                job["exit_code"] = exit_code
                job["status"] = "completed" if exit_code == 0 else "failed"
                job["finished_at"] = self.now().isoformat(timespec="seconds")
                if result_extra is not None:
                    job["result"] = result_extra
                if error:
                    job["error"] = self.redact(error)

    def snapshot_job(self, job: dict[str, Any]) -> dict[str, Any]:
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

    def launch_action_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "").strip()
        valid_actions = {
            "preflight",
            "auth_check",
            "dry_run",
            "run_catchup",
            "run_slot",
            "render_only",
            "schedule_days",
            "sync_playlists",
            "sync_insights",
            "scheduler_install",
            "scheduler_uninstall",
        }
        if action not in valid_actions:
            raise ValueError(f"Unsupported action '{action}'")

        scheduler_script: Path | None = None
        if action in {"scheduler_install", "scheduler_uninstall"}:
            if sys.platform != "win32":
                raise ValueError(f"Action '{action}' is only supported on Windows hosts")
            auto_dir = self.cfg.paths.root / "automation"
            candidates = [
                auto_dir / f"setup_{self.cfg.slug}_scheduler.ps1",
                auto_dir / "setup_windows_scheduler.ps1",
            ]
            if auto_dir.is_dir():
                candidates.extend(sorted(auto_dir.glob("setup_*scheduler*.ps1")))
            scheduler_script = next((p for p in candidates if p.is_file()), None)
            if scheduler_script is None:
                raise ValueError(f"Scheduler script not found for channel '{self.cfg.slug}'")

        job_id = uuid.uuid4().hex[:12]
        job: dict[str, Any] = {
            "job_id": job_id,
            "action": action,
            "params": redact_obj(payload, self._secret_values()),
            "command": f"runner:{self.cfg.slug}:{action}",
            "status": "running",
            "exit_code": None,
            "started_at": self.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "error": None,
            "result": None,
            "output_lines": [],
        }
        self.record_job(job)

        def _worker() -> None:
            buf = io.StringIO()
            stdout_proxy, stderr_proxy = _ensure_stream_proxies()
            log_handler = _ThreadScopedLogHandler(threading.get_ident(), buf)
            root_logger = logging.getLogger()
            root_logger.addHandler(log_handler)
            stdout_proxy.set_buffer(buf)
            stderr_proxy.set_buffer(buf)
            runner: Any = None
            try:
                if action in {"scheduler_install", "scheduler_uninstall"}:
                    assert scheduler_script is not None
                    flag = "-Install" if action == "scheduler_install" else "-Uninstall"
                    proc = subprocess.run(
                        [
                            "powershell",
                            "-NoProfile",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            str(scheduler_script),
                            flag,
                        ],
                        capture_output=True,
                        text=True,
                        cwd=str(self.repo_root),
                        timeout=120,
                    )
                    if proc.stdout:
                        buf.write(proc.stdout)
                    if proc.stderr:
                        buf.write(proc.stderr)
                    rc = int(proc.returncode)
                    res: Any = {"ok": rc == 0, "script": str(scheduler_script), "flag": flag}
                else:
                    runner = self.runner_factory()
                    dry_run = bool(payload.get("dry_run", False))
                    if action == "preflight":
                        res = runner.run_preflight()
                        rc = 1 if res.get("fails") else 0
                    elif action == "auth_check":
                        res = runner.lock.run_auth_check(verify_live=True)
                        rc = 2 if res.get("collision_detected") else 0
                    elif action == "dry_run":
                        res = runner.run_slot(
                            ep_id=int(payload["episode_id"]) if payload.get("episode_id") or payload.get("ep") else None,
                            day=int(payload["day"]) if payload.get("day") else None,
                            date=str(payload["date"]) if payload.get("date") else None,
                            slot=str(payload.get("slot") or "all"),
                            dry_run=True,
                        )
                        rc = 0
                    elif action == "run_catchup":
                        res = runner.run_catchup(
                            target_date=str(payload["date"]) if payload.get("date") else None,
                            slot=str(payload.get("slot") or "all"),
                            dry_run=dry_run,
                            force=bool(payload.get("force", False)),
                        )
                        rc = 0
                    elif action in {"run_slot", "render_only"}:
                        ep_val = payload.get("episode_id") or payload.get("ep")
                        res = runner.run_slot(
                            ep_id=int(ep_val) if ep_val is not None else None,
                            day=int(payload["day"]) if payload.get("day") else None,
                            date=str(payload["date"]) if payload.get("date") else None,
                            slot=str(payload.get("slot") or "all"),
                            dry_run=dry_run if action == "run_slot" else False,
                            render_only=(action == "render_only"),
                            force=bool(payload.get("force", False)),
                        )
                        rc = 0
                    elif action == "schedule_days":
                        days = int(payload.get("days", 3))
                        res = runner.run_slot(
                            date=str(payload["date"]) if payload.get("date") else None,
                            slot=str(payload.get("slot") or "all"),
                            dry_run=dry_run,
                            schedule_days=days,
                            ig_schedule_mode=str(payload.get("ig_mode") or "queue"),
                        )
                        rc = 0
                    elif action == "sync_playlists":
                        st = runner.load_episodes()
                        res = runner.yt.sync_playlists(st.get("episodes") or [], logger=runner._get_logger())
                        if hasattr(runner, "_persist_synced_playlists"):
                            runner._persist_synced_playlists(res.get("playlists") or [])
                        runner.save_episodes(st)
                        rc = 0
                    elif action == "sync_insights":
                        res = runner.plugin.sync_insights(verify_live=not dry_run)
                        rc = 0
                    else:  # pragma: no cover
                        res = {}
                        rc = 1

                for line in buf.getvalue().splitlines():
                    self.append_job_output(job_id, line)
                self.finish_job(job_id, rc, result_extra=res if isinstance(res, dict) else {"result": res})
            except Exception as exc:
                for line in buf.getvalue().splitlines():
                    self.append_job_output(job_id, line)
                self.append_job_output(job_id, f"[error] {exc}")
                self.finish_job(job_id, 1, error=str(exc))
            finally:
                if runner is not None:
                    try:
                        runner.close()
                    except Exception:
                        pass
                stdout_proxy.set_buffer(None)
                stderr_proxy.set_buffer(None)
                root_logger.removeHandler(log_handler)

        threading.Thread(target=_worker, name=f"dash-job-{job_id}", daemon=True).start()
        with self.jobs_lock:
            snap = self.snapshot_job(self.jobs[job_id])
        return {"ok": True, "job_id": job_id, "job": snap}

    def _invoke_extra_handler(self, fn: Callable[..., Any], arg: Any) -> tuple[int, Any]:
        sig = inspect.signature(fn)
        pos_params = [
            p
            for p in sig.parameters.values()
            if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
        if has_varargs or len(pos_params) >= 2:
            res = fn(self, arg)
        elif len(pos_params) == 1:
            res = fn(arg)
        else:
            res = fn()
        if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], int):
            return res[0], res[1]
        return int(HTTPStatus.OK), res

    def _make_handler_class(self) -> type[BaseHTTPRequestHandler]:
        app = self

        class _DashboardHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _allowed_hosts(self) -> set[str]:
                base = app.host or "127.0.0.1"
                hosts = {f"{base}:{app.port}"}
                if base in {"127.0.0.1", "localhost"}:
                    hosts.update({f"127.0.0.1:{app.port}", f"localhost:{app.port}"})
                return {h.lower() for h in hosts}

            def _allowed_origins(self) -> set[str]:
                base = app.host or "127.0.0.1"
                origins = {f"http://{base}:{app.port}"}
                if base in {"127.0.0.1", "localhost"}:
                    origins.update({f"http://127.0.0.1:{app.port}", f"http://localhost:{app.port}"})
                return {o.lower() for o in origins}

            def _cors_origin(self) -> str:
                req_origin = (self.headers.get("Origin") or "").strip()
                if req_origin and req_origin.lower() in self._allowed_origins():
                    return req_origin
                return f"http://{app.host or '127.0.0.1'}:{app.port}"

            def _validate_request_origin(self) -> bool:
                host_hdr = (self.headers.get("Host") or "").strip().lower()
                if host_hdr not in self._allowed_hosts():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden Host header"})
                    return False
                sec_fetch = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                if sec_fetch == "cross-site":
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-site request blocked"})
                    return False
                origin = (self.headers.get("Origin") or "").strip().lower()
                if origin and origin not in self._allowed_origins():
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": "Forbidden Origin header"})
                    return False
                return True

            def _require_dashboard_token(self) -> bool:
                provided = (self.headers.get("X-Dashboard-Token") or "").strip()
                if not provided or not hmac.compare_digest(provided, app.auth_token):
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "Missing or invalid X-Dashboard-Token"},
                    )
                    return False
                return True

            def _serve_html_with_token(self, path: Path) -> None:
                if not path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "File not found"})
                    return
                html_text = path.read_text(encoding="utf-8")
                token_json = json.dumps(app.auth_token)
                inject = (
                    f"<script>(function(){{var t={token_json};window.__DASHBOARD_TOKEN__=t;"
                    'var o=window.fetch;if(typeof o==="function"){window.fetch=function(i,n){'
                    'var u=typeof i==="string"?i:(i&&i.url)||"";'
                    'if(u.indexOf("/api/")===0||u.indexOf(window.location.origin+"/api/")===0){'
                    'n=n?Object.assign({},n):{};'
                    'var h=new Headers(n.headers||(typeof Request!=="undefined"&&i instanceof Request?i.headers:undefined)||undefined);'
                    'if(!h.has("X-Dashboard-Token")){h.set("X-Dashboard-Token",t);}n.headers=h;}'
                    "return o.call(this,i,n);};}})();</script>"
                )
                head_match = re.search(r"<head[^>]*>", html_text, flags=re.IGNORECASE)
                if head_match:
                    idx = head_match.end()
                    html_text = html_text[:idx] + inject + html_text[idx:]
                else:
                    html_text = inject + html_text
                raw = html_text.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(raw)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, status: int, data: Any) -> None:
                raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", self._cors_origin())
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Dashboard-Token")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(raw)

            def do_OPTIONS(self) -> None:  # noqa: N802
                if not self._validate_request_origin():
                    return
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Access-Control-Allow-Origin", self._cors_origin())
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Dashboard-Token")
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
                if not self._validate_request_origin():
                    return
                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)

                if path.startswith("/api/") and not self._require_dashboard_token():
                    return

                for route_pat, handler_fn in app._extra_get_routes:
                    if path == route_pat or re.fullmatch(route_pat, path):
                        try:
                            status, body = app._invoke_extra_handler(handler_fn, qs)
                            self._send_json(status, body)
                        except KeyError as exc:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                        except ValueError as exc:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                        except Exception as exc:
                            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                        return

                if path in {"/", "/index.html"}:
                    web_index = app.web_dist_dir / "index.html"
                    if web_index.is_file():
                        self._serve_html_with_token(web_index)
                    else:
                        self._send_json(
                            HTTPStatus.SERVICE_UNAVAILABLE,
                            {"error": f"{app.cfg.display_name} web UI not built yet at {app.web_dist_dir}"},
                        )
                    return

                if path.startswith(("/assets/", "/mascot/", "/brand/")):
                    target = _safe_resolve_under(app.web_dist_dir, path.lstrip("/"))
                    if target is not None and target.is_file():
                        self._serve_file(target)
                        return

                if path.startswith("/media/"):
                    rel = path[len("/media/") :]
                    target = _safe_resolve_under(app.repo_root, rel)
                    if target is None:
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid media path"})
                        return
                    if not _is_under_any(target, app.allowed_media_dirs()):
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Media path outside allowed channel directories"})
                        return
                    self._serve_file(target, support_range=True)
                    return

                if path == "/api/overview":
                    try:
                        self._send_json(HTTPStatus.OK, app.build_overview())
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                    return

                if path == "/api/episodes":
                    try:
                        st = app.load_episodes_state()
                        eps = [app.enrich_episode(ep) for ep in st.get("episodes") or [] if isinstance(ep, dict)]
                        self._send_json(HTTPStatus.OK, {"total": len(eps), "episodes": eps})
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                    return

                m_ep = re.match(r"^/api/episodes/(\d+)$", path)
                if m_ep:
                    try:
                        ep_id = int(m_ep.group(1))
                        st = app.load_episodes_state()
                        match = next(
                            (ep for ep in st.get("episodes") or [] if int(ep.get("episode_id", -1)) == ep_id),
                            None,
                        )
                        if match is None:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Episode {ep_id} not found"})
                        else:
                            self._send_json(HTTPStatus.OK, {"ok": True, "episode": app.enrich_episode(match)})
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                    return

                if path == "/api/playlists":
                    try:
                        live = (qs.get("live") or ["0"])[0] in {"1", "true", "yes"}
                        self._send_json(HTTPStatus.OK, app.load_playlists_payload(fetch_live_yt=live))
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                    return

                if path == "/api/brain":
                    try:
                        self._send_json(HTTPStatus.OK, {"ok": True, "brain": app.load_brain_payload()})
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                    return

                if path == "/api/settings":
                    env_vals = _read_env_dict(app.cfg.paths.env_file)
                    allowed_keys = app.allowed_settings_keys()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "settings": {k: env_vals.get(k, app.cfg.setting(k, "")) for k in allowed_keys},
                            "allowed_keys": list(allowed_keys),
                        },
                    )
                    return

                if path == "/api/logs":
                    try:
                        limit = max(1, min(200, int((qs.get("limit") or ["100"])[0])))
                        events = app.read_recent_events(limit=limit)
                        logs_dir = app.cfg.paths.logs_dir
                        log_files = (
                            sorted(logs_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
                            if logs_dir.is_dir()
                            else []
                        )
                        req_file = (qs.get("file") or [""])[0].strip()
                        selected_name = req_file or (log_files[0].name if log_files else "")
                        tail_text = ""
                        if selected_name:
                            safe_log = _safe_resolve_under(logs_dir, selected_name)
                            if safe_log is None or safe_log.suffix.lower() != ".log":
                                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid log file name"})
                                return
                            if safe_log.is_file():
                                lines = safe_log.read_text(encoding="utf-8", errors="replace").splitlines()
                                tail_text = app.redact("\n".join(lines[-250:]))
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                "events": events,
                                "files": [
                                    {
                                        "name": f.name,
                                        "size_bytes": f.stat().st_size,
                                        "modified_at": dt.datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds"),
                                    }
                                    for f in log_files
                                ],
                                "selected_file": selected_name,
                                "tail": tail_text,
                            },
                        )
                    except Exception as exc:
                        self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                    return

                if path == "/api/jobs":
                    with app.jobs_lock:
                        jobs_list = [app.snapshot_job(app.jobs[jid]) for jid in app.job_order if jid in app.jobs]
                    self._send_json(HTTPStatus.OK, {"jobs": jobs_list})
                    return

                web_index = app.web_dist_dir / "index.html"
                if web_index.is_file() and not path.startswith("/api/"):
                    self._serve_html_with_token(web_index)
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

            def do_POST(self) -> None:  # noqa: N802
                if not self._validate_request_origin():
                    return
                parsed = urlparse(self.path)
                path = parsed.path
                if path.startswith("/api/") and not self._require_dashboard_token():
                    return

                try:
                    payload = self._read_json_body()
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                    return

                for route_pat, handler_fn in app._extra_post_routes:
                    if path == route_pat or re.fullmatch(route_pat, path):
                        try:
                            status, body = app._invoke_extra_handler(handler_fn, payload)
                            self._send_json(status, body)
                        except KeyError as exc:
                            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                        except ValueError as exc:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                        except Exception as exc:
                            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": app.redact(str(exc))})
                        return

                if path == "/api/episodes/swap":
                    try:
                        res = app.swap_episodes(int(payload["ep_a"]), int(payload["ep_b"]))
                        self._send_json(HTTPStatus.OK, res)
                    except KeyError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                    return

                m_ep = re.match(r"^/api/episodes/(\d+)$", path)
                if m_ep:
                    try:
                        ep_id = int(m_ep.group(1))
                        updated = app.update_episode(ep_id, payload)
                        self._send_json(HTTPStatus.OK, {"ok": True, "episode": updated})
                    except KeyError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                    return

                if path == "/api/playlists":
                    try:
                        self._send_json(HTTPStatus.OK, app.save_playlist_entry(payload))
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                    return

                if path == "/api/settings":
                    try:
                        updated_settings = app.update_settings(payload)
                        self._send_json(HTTPStatus.OK, {"ok": True, "updated": updated_settings})
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                    return

                if path == "/api/brain":
                    try:
                        brain_payload = (
                            payload.get("brain")
                            if "brain" in payload and isinstance(payload["brain"], dict)
                            else payload
                        )
                        saved = app.save_brain_payload(brain_payload)
                        self._send_json(HTTPStatus.OK, {"ok": True, "brain": saved})
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                    return

                if path == "/api/actions/run":
                    try:
                        res = app.launch_action_job(payload)
                        self._send_json(HTTPStatus.ACCEPTED, res)
                    except KeyError as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    except Exception as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": app.redact(str(exc))})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

        return _DashboardHandler

    def build_server(self) -> ThreadingHTTPServer:
        """Create and bind the `ThreadingHTTPServer` without entering `serve_forever`."""
        handler_cls = self._make_handler_class()
        self.server = ThreadingHTTPServer((self.host, self.port), handler_cls)
        self.port = int(self.server.server_address[1])
        return self.server

    def start_background(self) -> threading.Thread:
        """Start the HTTP server in a daemon thread (useful for tests/embedded runs)."""
        srv = self.server or self.build_server()
        t = threading.Thread(target=srv.serve_forever, name=f"dashboard-{self.cfg.slug}", daemon=True)
        t.start()
        self._server_thread = t
        return t

    def shutdown(self) -> None:
        """Stop the running HTTP server cleanly."""
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def serve_forever(self, *, open_browser: bool = False) -> None:
        """Start HTTP server and block until interrupted."""
        srv = self.server or self.build_server()
        url = f"http://{self.host}:{self.port}/"
        print(f"{self.cfg.display_name} Command Center running at {url} (Ctrl+C to stop)")
        print(f"Dashboard auth token (X-Dashboard-Token): {self.auth_token}")
        if open_browser:
            threading.Timer(0.4, lambda: webbrowser.open(url)).start()
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print(f"\nShutting down {self.cfg.display_name} Command Center...")
        finally:
            srv.server_close()
            self.server = None


__all__ = [
    "BASE_EDITABLE_EPISODE_FIELDS",
    "BASE_SETTINGS_KEYS",
    "BaseDashboardApp",
    "VALID_STATUSES",
]
