"""Shared multi-channel pipeline runner (`BasePipelineRunner`).

Orchestrates episode state persistence, 9:16 video spec verification,
plugin-driven media generation & creative gates, Cloudinary cache lifecycle,
upload-speed pacing (`min_gap_minutes`), independent YouTube/Instagram/Facebook
uploads, and per-channel isolated Supabase syncing.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import inspect
import json
import logging
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import requests

from core.auth import ChannelLockValidator
from core.config import REPO_ROOT, ChannelConfig, ChannelRegistry
from core.storage import BaseSupabaseStore, ChannelSupabaseStore
from core.uploaders import MetaChannelUploader, YouTubeChannelUploader
from core.plugins.base import CreativePlugin
from core.shared.quota_ledger import COST_TABLE, READ_MARGIN_UNITS, YouTubeQuotaLedger
from core.shared.util import (
    SECRET_PATTERNS as _SECRET_PATTERNS,
    atomic_write_json,
    channel_now as _channel_now,
    parse_iso_dt as _parse_iso_dt,
    redact_obj,
    resolve_plugin_class as _util_resolve_plugin_class,
)
from core.shared.youtube_core import clip_title as _clip_yt_title
from core.scripts_store import (
    has_prepared_script,
    hydrate_episodes_from_scripts_file,
    sync_scripts_file,
)
from core.studio_readback import readback_studio_edits

_TARGET_ALIASES: dict[str, str] = {
    "yt": "yt",
    "youtube": "yt",
    "ig": "ig",
    "instagram": "ig",
    "fb": "fb",
    "facebook": "fb",
}

# Failed render/verify/gate/upload attempts before an episode is quarantined (kept `pending`
# with `quarantined: true`; clear with `--ep <id> --force`). Quota/budget postponements and
# plugin `PostponeError` ("not due yet") never count.
MAX_FAILED_ATTEMPTS = 3
EVENTS_LOG_MAX_BYTES = 5 * 1024 * 1024
EVENTS_LOG_BACKUPS = 2
EVENT_FLUSH_BATCH = 25
EVENT_FLUSH_TIME_CAP_SEC = 20.0

_TRANSIENT_ERROR_RE = re.compile(
    r"quota|rate.?limit|too many requests|\b429\b|timed? ?out|timeout|connection|temporar|"
    r"\b50[0234]\b|backend.?error|service unavailable|try again",
    re.I,
)

_YT_COMMENT_PROMO_LINE_RE = re.compile(
    r"^\s*(?:[▶▸►]\uFE0F?\s*)?(?:full\s+series\s+playlist\b|playlist\s*:|next\s+up\b|"
    r"series\s+finale\b|part\s+\d+\s+of\s+\d+\b|saveable\s+30-sec\s+fact\s*$|"
    r"telugu\s*&\s*tenglish\s+facts\s+for\s+kids\s*\(ages\s*4-10\)\s*[.!]?\s*$)",
    re.I,
)
_YT_COMMENT_INLINE_BLOAT_RE = re.compile(
    r"(?:next\s+up\s*\(part\s+\d+\s+of\s+\d+\)[^\n]*|"
    r"\[\s*part\s+\d+(?:\s+of\s+\d+)?\s*\]|\(\s*part\s+\d+(?:\s+of\s+\d+)?\s*\)|"
    r"\bpart\s+\d+\s+of\s+\d+\b|"
    r"(?:[▶▸►]\uFE0F?\s*)?full\s+series\s+playlist\s*:\s*\S*|"
    r"https?://\S+|"
    r"saveable\s+30-sec\s+fact\s*[:\-—|•]*\s*|"
    r"parent/teacher\s+prompt\s*[:\-—]*\s*|"
    r"telugu\s*&\s*tenglish\s+facts\s+for\s+kids\s*\(ages\s*4-10\)\s*[.!]?)",
    re.I,
)


def _sanitize_yt_starter_comment(text: str | None) -> str | None:
    """Return a single-line clean question/CTA for YouTube comments (never multi-line promo walls)."""
    if not text:
        return None
    for raw_line in str(text).splitlines():
        if _YT_COMMENT_PROMO_LINE_RE.match(raw_line):
            continue
        cleaned = _YT_COMMENT_INLINE_BLOAT_RE.sub("", raw_line)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" \t|•-")
        if cleaned:
            return cleaned
    return None


def verify_video_specs(
    video_path: Path | str,
    *,
    duration_range: tuple[float, float] = (10.0, 60.0),
    expected_size: tuple[int, int] | None = (1080, 1920),
) -> tuple[bool, str]:
    """Run ffprobe to verify resolution (`expected_size`), H.264+AAC codecs, and duration bounds."""
    vpath = Path(video_path)
    if not vpath.is_file():
        return False, f"Video file missing: {vpath}"

    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height",
            "-of",
            "json",
            str(vpath),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        err = (res.stderr or "").strip()[:200]
        return False, f"ffprobe failed: {err or f'exit {res.returncode}'}"

    try:
        info = json.loads(res.stdout or "{}")
    except Exception as exc:
        return False, f"ffprobe returned invalid JSON: {exc}"

    streams = info.get("streams") or []
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not v_streams or not a_streams:
        return False, "Missing video or audio stream"

    w = int(v_streams[0].get("width") or 0)
    h = int(v_streams[0].get("height") or 0)
    vcodec = str(v_streams[0].get("codec_name") or "").lower()
    acodec = str(a_streams[0].get("codec_name") or "").lower()
    dur = float((info.get("format") or {}).get("duration") or 0.0)

    if expected_size is not None:
        exp_w, exp_h = int(expected_size[0]), int(expected_size[1])
        if (w, h) != (exp_w, exp_h):
            return False, f"Invalid resolution {w}x{h} (expected {exp_w}x{exp_h})"
    if vcodec not in {"h264", "avc1"}:
        return False, f"Invalid video codec {vcodec or 'unknown'} (expected h264)"
    if acodec != "aac":
        return False, f"Invalid audio codec {acodec or 'unknown'} (expected aac)"

    min_dur, max_dur = float(duration_range[0]), float(duration_range[1])
    if not (min_dur <= dur <= max_dur):
        label = "Shorts window" if expected_size == (1080, 1920) else "window"
        return False, f"Duration {dur:.2f}s outside {min_dur:.1f}-{max_dur:.1f}s {label}"

    return True, f"Verified {vpath.name}: {w}x{h} {vcodec}+{acodec}, {dur:.2f}s"


def _extract_video_id(url: str | None) -> str:
    raw = str(url or "").strip()
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else ""


def _resolve_plugin_class(plugin_name: str) -> type[CreativePlugin]:
    """Dynamically load a `CreativePlugin` subclass via `core.plugins`."""
    return _util_resolve_plugin_class(plugin_name)


class BasePipelineRunner:
    """Generic multi-channel Shorts & Reels pipeline orchestrator."""

    def __init__(
        self,
        cfg: ChannelConfig,
        plugin: CreativePlugin,
        yt: YouTubeChannelUploader | None = None,
        meta: MetaChannelUploader | None = None,
        store: BaseSupabaseStore | None = None,
        *,
        lock: ChannelLockValidator | None = None,
        registry: list[ChannelConfig] | None = None,
        repo_root: Path = REPO_ROOT,
    ) -> None:
        self.cfg = cfg
        self.plugin = plugin
        self.repo_root = Path(repo_root)
        self.lock = lock or ChannelLockValidator(cfg, registry, repo_root=self.repo_root)
        self.yt = yt if yt is not None else YouTubeChannelUploader(cfg, self.lock, repo_root=self.repo_root)
        self.meta = meta if meta is not None else MetaChannelUploader(cfg, self.lock, repo_root=self.repo_root)
        self.store = store if store is not None else ChannelSupabaseStore(cfg)

        self._state_lock = threading.Lock()
        self._min_gap_override: int | None = None
        self._last_upload_at: dt.datetime | None = None
        self._last_upload_ep_id: int | None = None
        self._loaded_episode_snapshots: dict[int, str] = {}
        self._synced_config_sig: str | None = None
        self._logger: logging.Logger | None = None
        self._quota: YouTubeQuotaLedger | None = None
        self._pending_events: list[dict[str, Any]] = []
        self._events_lock = threading.Lock()
        self._checkpoint_cb: Any = None
        self._state_ref: dict[str, Any] | None = None
        self._yt_reserve_units: int = 0

    @property
    def quota(self) -> YouTubeQuotaLedger:
        """Lazy per-channel YouTube quota ledger (`<data_dir>/quota_ledger.json`, Pacific-day keyed)."""
        if self._quota is None:
            self._quota = YouTubeQuotaLedger(
                self.cfg.paths.data_dir / "quota_ledger.json",
                self.cfg.quotas.youtube_units_day,
            )
        return self._quota

    def _warn(self, msg: str, *args: Any) -> None:
        """Log a warning to the run log and echo it (redacted) to stdout so CI logs show it."""
        text = msg % args if args else msg
        try:
            self._get_logger().warning(text)
        except Exception:
            pass
        self._safe_print(f"  [warn] {self.redact(text)}")

    @staticmethod
    def _safe_print(text: str) -> None:
        """print() that never raises on consoles that cannot encode the text (e.g. cp1252)."""
        try:
            print(text)
        except UnicodeEncodeError:
            print(text.encode("ascii", "replace").decode("ascii"))

    def _log_msg(self, level: str, msg: str) -> None:
        """Adapter for helpers (e.g. Studio read-back) that take a `(level, message)` logger."""
        if level in {"warning", "error"}:
            self._warn(msg)
        else:
            try:
                self._get_logger().info(msg)
            except Exception:
                pass
            self._safe_print(f"  [info] {self.redact(msg)}")

    def now(self) -> dt.datetime:
        """Return current timezone-aware datetime for this channel."""
        return _channel_now(self.cfg.timezone)

    def _secret_values(self) -> list[str]:
        """Return secret env values from `self.cfg.env` for recursive redaction."""
        return [
            str(v).strip()
            for k, v in self.cfg.env.items()
            if any(tag in k.upper() for tag in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CLOUDINARY_URL"))
            and len(str(v or "").strip()) >= 6
        ]

    def redact(self, text: str) -> str:
        """Redact secrets belonging strictly to `self.cfg.env` and known token patterns."""
        out = str(text or "")
        for k, v in self.cfg.env.items():
            if any(tag in k.upper() for tag in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CLOUDINARY_URL")):
                val = str(v or "").strip()
                if len(val) >= 6:
                    out = out.replace(val, f"[REDACTED_{k}]")
        for pat, repl in _SECRET_PATTERNS:
            out = pat.sub(repl, out)
        return out

    def _get_logger(self) -> logging.Logger:
        if self._logger is not None:
            return self._logger
        self.cfg.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = (self.cfg.paths.logs_dir / f"{self.cfg.slug}_{self.now().date().isoformat()}.log").resolve()
        logger = logging.getLogger(f"core.runner.{self.cfg.slug}")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        existing_match = any(
            isinstance(h, logging.FileHandler) and Path(h.baseFilename).resolve() == log_path
            for h in logger.handlers
        )
        if not existing_match:
            for h in list(logger.handlers):
                logger.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
            fh = logging.FileHandler(log_path, encoding="utf-8")
            redact_fn = self.redact

            class _Fmt(logging.Formatter):
                def format(self, record: logging.LogRecord) -> str:
                    return redact_fn(super().format(record))

            fh.setFormatter(_Fmt("%(asctime)s | %(levelname)s | %(message)s"))
            logger.addHandler(fh)
        self._logger = logger
        return logger

    def close(self) -> None:
        """Flush buffered telemetry and close any open file logging handlers owned by this runner."""
        try:
            self.flush_events()
        except Exception:
            pass
        if self._logger is not None:
            for h in list(self._logger.handlers):
                self._logger.removeHandler(h)
                try:
                    h.close()
                except Exception:
                    pass
            self._logger = None

    def log_event(
        self,
        event_type: str,
        *,
        episode_id: int | None = None,
        slot: str | None = None,
        status: str = "info",
        details: dict[str, Any] | None = None,
        duration_sec: float | None = None,
        sync_store: bool = True,
    ) -> dict[str, Any]:
        """Write a redacted structured JSONL event to `cfg.paths.logs_dir` and Supabase."""
        self.cfg.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        entry: dict[str, Any] = {
            "timestamp": self.now().isoformat(timespec="seconds"),
            "channel": self.cfg.slug,
            "event_type": event_type,
            "episode_id": episode_id,
            "slot": slot,
            "status": status,
        }
        if duration_sec is not None:
            entry["duration_sec"] = round(float(duration_sec), 3)
        if details is not None:
            entry["details"] = redact_obj(details, self._secret_values())

        events_file = self.cfg.paths.logs_dir / f"{self.cfg.slug}_events.jsonl"
        self._rotate_events_file(events_file)
        with open(events_file, "a", encoding="utf-8") as fh:
            fh.write(self.redact(json.dumps(redact_obj(entry, self._secret_values()), ensure_ascii=False)) + "\n")

        if sync_store and self.store is not None:
            # Buffer and flush in one batched request (end of run / every EVENT_FLUSH_BATCH events)
            # so slow Supabase calls never stall the pipeline per event.
            with self._events_lock:
                self._pending_events.append(
                    {
                        "event_type": event_type,
                        "episode_id": episode_id,
                        "slot": slot,
                        "status": status,
                        "details": entry.get("details"),
                        "duration_sec": duration_sec,
                    }
                )
                flush_now = len(self._pending_events) >= EVENT_FLUSH_BATCH
            if flush_now:
                self.flush_events()
        return entry

    @staticmethod
    def _rotate_events_file(events_file: Path) -> None:
        """Rotate `<slug>_events.jsonl` -> `.1` -> `.2` once it exceeds EVENTS_LOG_MAX_BYTES."""
        try:
            if not events_file.is_file() or events_file.stat().st_size < EVENTS_LOG_MAX_BYTES:
                return
            for idx in range(EVENTS_LOG_BACKUPS, 0, -1):
                src = events_file if idx == 1 else events_file.with_name(f"{events_file.name}.{idx - 1}")
                dst = events_file.with_name(f"{events_file.name}.{idx}")
                if src.is_file():
                    if dst.is_file():
                        dst.unlink()
                    src.replace(dst)
        except OSError:
            pass

    def flush_events(self, *, time_cap_sec: float = EVENT_FLUSH_TIME_CAP_SEC) -> int:
        """Send buffered telemetry events to Supabase in one batch (best-effort, time-capped).

        Returns the number of events sent. Never raises.
        """
        with self._events_lock:
            batch = self._pending_events
            self._pending_events = []
        if not batch or self.store is None:
            return 0
        started = time.monotonic()
        try:
            if not self.store.can_write():
                return 0
            sent = 0
            batch_fn = getattr(self.store, "record_runs_batch", None)
            if callable(batch_fn):
                for i in range(0, len(batch), 50):
                    if time.monotonic() - started > time_cap_sec:
                        break
                    chunk = batch[i : i + 50]
                    if batch_fn(chunk, timeout=max(3.0, min(10.0, time_cap_sec - (time.monotonic() - started)))):
                        sent += len(chunk)
                    else:
                        break
            else:  # legacy stores without batch support
                for ev in batch:
                    if time.monotonic() - started > time_cap_sec:
                        break
                    if self.store.record_run(**ev):
                        sent += 1
            if sent < len(batch):
                self._warn("Telemetry flush sent %d/%d events to Supabase (dropped the rest).", sent, len(batch))
            return sent
        except Exception as exc:
            self._warn("Telemetry flush to Supabase failed: %s", exc)
            return 0

    def verify_video_specs(
        self,
        video_path: Path | str,
        *,
        duration_range: tuple[float, float] | None = None,
        expected_size: tuple[int, int] | None = (1080, 1920),
    ) -> tuple[bool, str]:
        """Verify H.264+AAC, resolution (`expected_size`), and duration bounds configured for this channel."""
        return verify_video_specs(
            video_path,
            duration_range=duration_range if duration_range is not None else self.cfg.video_duration_range,
            expected_size=expected_size,
        )

    def _episode_snapshot(self, ep: dict[str, Any]) -> str:
        payload = self.store.sanitize_episode(ep) if self.store is not None else ep
        return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)

    def load_episodes(self, *, allow_missing: bool = False) -> dict[str, Any]:
        """Load channel episode tracker JSON atomically under lock."""
        ep_file = self.cfg.paths.episodes_file
        with self._state_lock:
            if not ep_file.is_file():
                if allow_missing:
                    self._loaded_episode_snapshots = {}
                    return {
                        "channel_name": self.cfg.display_name,
                        "launch_start_date": self.cfg.launch_start_date,
                        "timezone": self.cfg.timezone,
                        "daily_quota": self.cfg.daily_quota,
                        "slots": list(self.cfg.slots.keys()),
                        "episodes": [],
                    }
                raise FileNotFoundError(f"Episode tracker not found for '{self.cfg.slug}': {ep_file}")
            state = json.loads(ep_file.read_text(encoding="utf-8"))
            self._loaded_episode_snapshots = {
                int(ep["episode_id"]): self._episode_snapshot(ep)
                for ep in (state.get("episodes") or [])
                if isinstance(ep, dict) and ep.get("episode_id") is not None
            }
            hydrate_episodes_from_scripts_file(self.cfg, state)
            return state

    def save_episodes(self, state: dict[str, Any], *, sync_supabase: bool = True) -> None:
        """Atomically persist episode tracker JSON and sync changed rows to Supabase."""
        ep_file = self.cfg.paths.episodes_file
        episodes = state.get("episodes") or []
        best_ts = _parse_iso_dt(state.get("last_uploaded_at"))
        best_iso = str(state.get("last_uploaded_at") or "").strip() or None
        best_id = state.get("last_uploaded_ep_id")
        for item in episodes:
            if not isinstance(item, dict):
                continue
            ep_ts = _parse_iso_dt(item.get("last_uploaded_at"))
            if ep_ts is not None and (best_ts is None or ep_ts > best_ts):
                best_ts = ep_ts
                best_iso = str(item["last_uploaded_at"])
                best_id = item.get("episode_id")
        if best_iso:
            state["last_uploaded_at"] = best_iso
            if best_id is not None:
                state["last_uploaded_ep_id"] = int(best_id)

        with self._state_lock:
            atomic_write_json(ep_file, state, indent=2, ensure_ascii=False)
            sync_scripts_file(self.cfg, state)

            current_snaps: dict[int, str] = {}
            changed_episodes: list[dict[str, Any]] = []
            for item in episodes:
                if not isinstance(item, dict) or item.get("episode_id") is None:
                    continue
                eid = int(item["episode_id"])
                snap = self._episode_snapshot(item)
                current_snaps[eid] = snap
                if not self._loaded_episode_snapshots or self._loaded_episode_snapshots.get(eid) != snap:
                    changed_episodes.append(item)

        if sync_supabase and self.store is not None:
            try:
                if self.store.can_write():
                    cfg_sig = json.dumps(
                        {k: v for k, v in state.items() if k != "episodes"},
                        sort_keys=True,
                        default=str,
                    )
                    if cfg_sig != self._synced_config_sig:
                        if self.store.upsert_config(state):
                            self._synced_config_sig = cfg_sig
                    ep_ok = True
                    if changed_episodes:
                        ep_ok = self.store.upsert_episodes(changed_episodes)
                    if ep_ok:
                        self._loaded_episode_snapshots = current_snaps
                    else:
                        self._warn(
                            "Supabase episode sync incomplete for %d changed episode(s); will retry on next save.",
                            len(changed_episodes),
                        )
            except Exception as exc:
                self._warn("Supabase state sync failed (local JSON was saved): %s", exc)

    def _launch_start_date(self, state: dict[str, Any] | None = None) -> dt.date:
        raw = (
            self.cfg.setting("LAUNCH_START_DATE", "")
            or str((state or {}).get("launch_start_date") or "")
            or self.cfg.launch_start_date
            or "2026-12-07"
        ).strip()
        return dt.date.fromisoformat(raw)

    def _episode_scheduled_date(self, ep: dict[str, Any], launch_start: dt.date) -> str:
        if ep.get("scheduled_date"):
            return str(ep["scheduled_date"])
        day_num = max(1, int(ep.get("day") or 1))
        return (launch_start + dt.timedelta(days=day_num - 1)).isoformat()

    def _episode_week(self, ep: dict[str, Any]) -> int:
        if ep.get("week"):
            return int(ep["week"])
        return ((max(1, int(ep.get("day") or 1)) - 1) // 7) + 1

    def _slot_publish_datetime(
        self,
        sched_date: str,
        slot: str,
        ep: dict[str, Any] | None = None,
    ) -> dt.datetime:
        d = dt.date.fromisoformat(sched_date)
        tz = self.now().tzinfo or dt.timezone(dt.timedelta(hours=5, minutes=30))
        time_str = str((ep or {}).get("publish_time_ist") or "").strip()
        if not time_str and slot in self.cfg.slots:
            time_str = self.cfg.slots[slot].time_ist
        if not time_str:
            backlog_slots = self.cfg.extra.get("backlog_slots")
            if isinstance(backlog_slots, dict) and slot in backlog_slots:
                time_str = str(backlog_slots[slot] or "").strip()
        if time_str:
            try:
                parts = time_str.split(":")
                hh, mm = int(parts[0]), int(parts[1][:2])
                return dt.datetime(d.year, d.month, d.day, hh, mm, 0, tzinfo=tz)
            except Exception:
                pass
        return dt.datetime(d.year, d.month, d.day, 9, 0, 0, tzinfo=tz)

    def _fb_upload_mode(self) -> str:
        return str(self.cfg.extra.get("fb_upload_mode", "standalone")).strip().lower() or "standalone"

    def _effective_targets(self, ep: dict[str, Any]) -> set[str]:
        configured = {
            _TARGET_ALIASES.get(t.strip().lower(), t.strip().lower())
            for t in self.cfg.upload_targets
            if str(t).strip()
        }
        raw_ep = ep.get("upload_targets")
        if isinstance(raw_ep, (list, tuple, set)) and raw_ep:
            ep_set = {
                _TARGET_ALIASES.get(str(t).strip().lower(), str(t).strip().lower())
                for t in raw_ep
                if str(t).strip()
            }
            targets = configured & ep_set if configured else ep_set
        elif isinstance(raw_ep, str) and raw_ep.strip():
            ep_set = {
                _TARGET_ALIASES.get(t.strip().lower(), t.strip().lower())
                for t in raw_ep.split(",")
                if t.strip()
            }
            targets = configured & ep_set if configured else ep_set
        else:
            targets = configured
        if self._fb_upload_mode() in {"off", "disabled", "ig_crosspost"}:
            targets.discard("fb")
        return targets

    def _effective_min_gap_minutes(self) -> int:
        if self._min_gap_override is not None:
            return max(0, int(self._min_gap_override))
        return max(0, int(self.cfg.min_gap_minutes))

    def _seed_last_upload_from_episodes(
        self,
        episodes: list[dict[str, Any]],
        exclude_ep_id: int,
        state: dict[str, Any] | None = None,
    ) -> None:
        if self._last_upload_at is not None:
            return
        latest_dt: dt.datetime | None = None
        latest_id: int | None = None
        has_explicit_upload_ts = False

        for item in episodes:
            if not isinstance(item, dict):
                continue
            eid = item.get("episode_id")
            if eid is None:
                continue
            if not (item.get("youtube_url") or item.get("instagram_url") or item.get("facebook_url")):
                continue
            ts = _parse_iso_dt(item.get("last_uploaded_at"))
            if ts is not None:
                has_explicit_upload_ts = True
                if int(eid) != exclude_ep_id and (latest_dt is None or ts > latest_dt):
                    latest_dt = ts
                    latest_id = int(eid)

        state_ts = _parse_iso_dt((state or {}).get("last_uploaded_at"))
        if state_ts is not None:
            has_explicit_upload_ts = True
            raw_sid = (state or {}).get("last_uploaded_ep_id")
            sid = int(raw_sid) if raw_sid is not None else None
            if sid != exclude_ep_id and (latest_dt is None or state_ts > latest_dt):
                latest_dt = state_ts
                latest_id = sid if sid is not None else latest_id

        # Legacy fallback only when no explicit `last_uploaded_at` exists anywhere.
        if not has_explicit_upload_ts:
            for item in episodes:
                if not isinstance(item, dict):
                    continue
                eid = item.get("episode_id")
                if eid is None or int(eid) == exclude_ep_id:
                    continue
                if not (item.get("youtube_url") or item.get("instagram_url") or item.get("facebook_url")):
                    continue
                ts = _parse_iso_dt(item.get("updated_at"))
                if ts is not None and (latest_dt is None or ts > latest_dt):
                    latest_dt = ts
                    latest_id = int(eid)

        if latest_dt is not None:
            self._last_upload_at = latest_dt
            self._last_upload_ep_id = latest_id

    def _postpone_episode(
        self,
        ep: dict[str, Any],
        reason: str,
        launch_start: dt.date,
        *,
        keep_status_if_generated: bool = False,
    ) -> bool:
        sched_date = self._episode_scheduled_date(ep, launch_start)
        base_d = max(self.now().date(), dt.date.fromisoformat(sched_date))
        next_d = base_d + dt.timedelta(days=1)
        ep["scheduled_date"] = next_d.isoformat()
        ep["day"] = (next_d - launch_start).days + 1
        ep["week"] = ((ep["day"] - 1) // 7) + 1
        if not keep_status_if_generated or ep.get("status") not in {"generated", "scheduled", "uploaded"}:
            ep["status"] = "pending"
        ep["postponed_reason"] = reason
        ep["updated_at"] = self.now().isoformat(timespec="seconds")
        ep_id = int(ep.get("episode_id") or 0)
        slot = str(ep.get("slot") or "")
        self._get_logger().warning("Postponed Ep %s [%s] -> %s: %s", ep_id, slot, next_d.isoformat(), reason)
        self.log_event(
            "episode.postponed",
            episode_id=ep_id,
            slot=slot,
            status="postponed",
            details={"reason": reason, "new_scheduled_date": next_d.isoformat()},
        )
        return True

    def _default_local_video_target(self, ep: dict[str, Any]) -> Path:
        ep_id = int(ep.get("episode_id") or 0)
        raw_vp = str(ep.get("video_path") or "").strip()
        if raw_vp:
            p = Path(raw_vp)
            return p if p.is_absolute() else (self.repo_root / p)
        return self.cfg.paths.output_dir / f"ep_{ep_id:02d}.mp4"

    def _sync_episode_to_store(self, ep: dict[str, Any]) -> None:
        if self.store is None:
            return
        try:
            if self.store.can_write():
                if self.store.upsert_episodes([ep]) and ep.get("episode_id") is not None:
                    self._loaded_episode_snapshots[int(ep["episode_id"])] = self._episode_snapshot(ep)
        except Exception as exc:
            self._warn("Supabase upsert for Ep %s failed: %s", ep.get("episode_id"), exc)

    # ------------------------------------------------------------------
    # Failure tracking / quarantine (bounded retries, no infinite re-render)
    # ------------------------------------------------------------------
    @staticmethod
    def _is_transient_error(message: str) -> bool:
        return bool(_TRANSIENT_ERROR_RE.search(str(message or "")))

    def _record_failure(self, ep: dict[str, Any], error: Any, *, count: bool = True) -> bool:
        """Store `last_error` on `ep`; when `count`, bump `attempts` and quarantine at the cap.

        Returns True if the episode is now quarantined.
        """
        msg = self.redact(str(error))[:300]
        ep["last_error"] = msg
        ep["updated_at"] = self.now().isoformat(timespec="seconds")
        ep_id = int(ep.get("episode_id") or 0)
        if not count:
            return bool(ep.get("quarantined"))
        attempts = int(ep.get("attempts") or 0) + 1
        ep["attempts"] = attempts
        if attempts >= MAX_FAILED_ATTEMPTS and not ep.get("quarantined"):
            ep["quarantined"] = True
            ep["quarantined_at"] = self.now().isoformat(timespec="seconds")
            ep["postponed_reason"] = (
                f"Quarantined after {attempts} failed attempts: {msg[:160]} "
                f"(clear with: --ep {ep_id} --force)"
            )
            self._warn(
                "!! QUARANTINED Ep %s after %d failed attempts (last error: %s). It is skipped by catch-up; "
                "re-run with `--ep %s --force` to clear attempts and retry.",
                ep_id,
                attempts,
                msg[:200],
                ep_id,
            )
            self.log_event(
                "episode.quarantined",
                episode_id=ep_id,
                slot=str(ep.get("slot") or ""),
                status="error",
                details={"attempts": attempts, "last_error": msg},
            )
            return True
        self._warn("Ep %s failed attempt %d/%d: %s", ep_id, attempts, MAX_FAILED_ATTEMPTS, msg[:200])
        return bool(ep.get("quarantined"))

    @staticmethod
    def _clear_failure_state(ep: dict[str, Any]) -> bool:
        changed = False
        for key in ("attempts", "last_error", "quarantined", "quarantined_at"):
            if key in ep:
                ep.pop(key, None)
                changed = True
        return changed

    def _is_quota_blocked(self, ep: dict[str, Any]) -> bool:
        raw = ep.get("quota_blocked_until")
        until = _parse_iso_dt(raw)
        if until is None:
            return False
        return dt.datetime.now(dt.timezone.utc) < until.astimezone(dt.timezone.utc)

    # ------------------------------------------------------------------
    # YouTube quota budgeting
    # ------------------------------------------------------------------
    def _yt_upload_need_units(self) -> int:
        return COST_TABLE["upload"] + READ_MARGIN_UNITS

    def _yt_reserve_for_due(self, episodes: list[dict[str, Any]], current: dict[str, Any]) -> int:
        """Units to hold back for the required uploads of OTHER episodes still due before the quota resets."""
        try:
            launch_start = self._launch_start_date(self._state_ref)
            now = self.now()
            today = now.date().isoformat()
            reset = self.quota.next_reset_utc()
            units = 0
            for other in episodes:
                if other is current or not isinstance(other, dict) or other.get("episode_id") is None:
                    continue
                if str(other.get("status") or "").lower() == "uploaded" or other.get("youtube_url"):
                    continue
                if other.get("quarantined") or self._is_quota_blocked(other):
                    continue
                if "yt" not in self._effective_targets(other):
                    continue
                sched = self._episode_scheduled_date(other, launch_start)
                if sched > today:
                    continue
                pub = self._slot_publish_datetime(sched, str(other.get("slot") or ""), other)
                if pub.astimezone(dt.timezone.utc) >= reset:
                    continue
                units += self._yt_upload_need_units()
            return units
        except Exception as exc:
            self._warn("YouTube quota reserve estimate failed (using 0): %s", exc)
            return 0

    def _postpone_for_quota(self, ep: dict[str, Any], reason: str, slot: str) -> bool:
        """Clean quota postponement: no attempt increment, date unchanged, retried after the PT reset."""
        reset = self.quota.next_reset_utc()
        ep["postponed_reason"] = reason
        ep["quota_blocked_until"] = reset.isoformat(timespec="seconds")
        ep["updated_at"] = self.now().isoformat(timespec="seconds")
        ep_id = int(ep.get("episode_id") or 0)
        self._warn("Postponed Ep %s [%s] (YouTube quota): %s", ep_id, slot, reason)
        self.log_event(
            "episode.quota_postponed",
            episode_id=ep_id,
            slot=slot,
            status="postponed",
            details={"reason": reason, "retry_after_utc": ep["quota_blocked_until"]},
        )
        return True

    def _postpone_missing_script(self, ep: dict[str, Any]) -> bool:
        """Skip video generation when no pre-generated script exists in scripts.json (no direct LLM->video)."""
        ep_id = int(ep.get("episode_id") or 0)
        slot = str(ep.get("slot") or "")
        scripts_name = self.cfg.paths.scripts_file.name
        reason = f"Waiting for pre-generated script in {scripts_name} (run --prepare-script-batch first)"
        print(f"  [script-wait] Ep {ep_id} [{slot}] skipped: {reason}")
        modified = False
        if ep.get("postponed_reason") != reason:
            ep["postponed_reason"] = reason
            ep["updated_at"] = self.now().isoformat(timespec="seconds")
            modified = True
        self.log_event(
            "episode.script_missing",
            episode_id=ep_id,
            slot=slot,
            status="skipped",
            details={"reason": reason, "scripts_file": str(self.cfg.paths.scripts_file)},
        )
        if modified:
            self._sync_episode_to_store(ep)
        return modified

    def _claimed_youtube_ids(self) -> set[str]:
        ids: set[str] = set()
        for item in (self._state_ref or {}).get("episodes") or []:
            if isinstance(item, dict) and item.get("youtube_url"):
                vid = _extract_video_id(item.get("youtube_url"))
                if vid:
                    ids.add(vid)
        return ids

    def _find_existing_youtube_upload(self, ep: dict[str, Any], title: str) -> dict[str, str] | None:
        """Duplicate guard (1 quota unit): same-title upload in the last 72h not claimed by another episode."""
        finder = getattr(self.yt, "find_recent_upload_by_title", None)
        if not callable(finder):
            return None
        try:
            found = finder(title, exclude_video_ids=self._claimed_youtube_ids())
            if self.cfg.resolved_youtube_channel_id:
                self.quota.record(COST_TABLE["list"], "list")
            return found
        except Exception as exc:
            self._get_logger().warning("Duplicate-upload lookup skipped for Ep %s: %s", ep.get("episode_id"), exc)
            return None

    def _checkpoint(self) -> None:
        """Persist state to disk right after a successful platform upload (crash safety)."""
        cb = self._checkpoint_cb
        if cb is None:
            return
        try:
            cb()
        except Exception as exc:
            self._warn("State checkpoint failed: %s", exc)

    def process_episode(
        self,
        ep: dict[str, Any],
        *,
        dry_run: bool = False,
        render_only: bool = False,
        force: bool = False,
        schedule_mode: bool = False,
        ig_schedule_mode: str = "queue",
    ) -> bool:
        """Process one episode: cache check -> render -> gates -> Cloudinary -> YT/IG/FB -> cleanup -> Supabase.

        Returns True if `ep` was mutated.
        """
        ep_id = int(ep["episode_id"])
        slot = str(ep.get("slot") or next(iter(self.cfg.slots.keys()), "default"))
        status = str(ep.get("status") or "pending")
        title = str(ep.get("title") or "Untitled")
        logger = self._get_logger()

        try:
            launch_start = self._launch_start_date(self._state_ref)
        except Exception:
            launch_start = self.now().date()
        sched_date = self._episode_scheduled_date(ep, launch_start)

        print(f"\n--- [{self.cfg.slug}] Day {ep.get('day')} ({sched_date}) [{slot}] Ep {ep_id}: {title} (status={status}) ---")
        logger.info("Processing Ep %s [%s] status=%s dry_run=%s render_only=%s force=%s", ep_id, slot, status, dry_run, render_only, force)

        modified = False
        if force and not dry_run:
            for stale_k in (
                "youtube_url",
                "instagram_url",
                "ig_media_id",
                "facebook_url",
                "youtube_scheduled_at",
                "facebook_scheduled_at",
                "postponed_reason",
                "storage_video_url",
                "cloudinary_public_id",
                "visual_verified",
                "quota_blocked_until",
            ):
                ep.pop(stale_k, None)
            self._clear_failure_state(ep)  # --force clears attempts/last_error/quarantine
            ep["status"] = "pending"
            status = "pending"
            existing_local = self.plugin.resolve_media_path(ep)
            if existing_local and existing_local.is_file():
                try:
                    existing_local.unlink()
                except OSError as exc:
                    logger.warning("Could not delete stale local MP4 %s: %s", existing_local, exc)
            modified = True

        if not force and ep.get("quarantined"):
            print(
                f"  [quarantined] Ep {ep_id} failed {int(ep.get('attempts') or 0)} attempts "
                f"(last: {str(ep.get('last_error') or 'n/a')[:120]}). Use `--ep {ep_id} --force` to retry."
            )
            return False
        if not force and self._is_quota_blocked(ep):
            print(f"  [quota-wait] Ep {ep_id} waits for YouTube quota reset ({ep.get('quota_blocked_until')}).")
            return False
        if ep.get("quota_blocked_until") and not self._is_quota_blocked(ep):
            ep.pop("quota_blocked_until", None)
            modified = True

        targets = self._effective_targets(ep)
        fb_mode = self._fb_upload_mode()
        fb_suppressed = fb_mode in {"off", "disabled", "ig_crosspost"}
        yt_enabled = "yt" in targets
        ig_enabled = "ig" in targets
        fb_enabled = ("fb" in targets) and not fb_suppressed

        need_yt = yt_enabled and not bool(ep.get("youtube_url"))
        need_ig = ig_enabled and not bool(ep.get("instagram_url") or ep.get("ig_media_id"))
        need_fb = fb_enabled and not bool(ep.get("facebook_url"))

        if not force and not render_only and status == "uploaded" and not (need_yt or need_ig or need_fb):
            print("  [skip] Already uploaded to all configured targets.")
            return False

        video_path = self.plugin.resolve_media_path(ep) or self._default_local_video_target(ep)
        has_cld_url = "res.cloudinary.com" in str(ep.get("storage_video_url") or "")
        needs_render = force or status == "pending" or (not video_path.is_file() and not has_cld_url)

        if dry_run:
            meta = self.plugin.build_metadata(ep, None)
            yt_rep = self.yt.check_youtube_config(verify_live=False) if yt_enabled else {"ready_to_upload": False, "errors": ["disabled"]}
            ig_rep = self.meta.check_instagram_config(verify_live=False) if ig_enabled else {"ready_to_upload": False, "errors": ["disabled"]}
            fb_rep = self.meta.check_facebook_config(verify_live=False) if fb_enabled else {"ready_to_upload": False, "errors": ["disabled"]}
            if video_path.is_file() and not force:
                spec_ok, spec_msg = self.verify_video_specs(video_path)
                print(f"  [dry-run] Video verify: {spec_msg} (ok={spec_ok})")
            elif needs_render and not self._has_curated_script(ep):
                print(
                    f"  [dry-run] Skipped video generation: no prepared script in "
                    f"{self.cfg.paths.scripts_file.name} (run --prepare-script-batch first)"
                )
            else:
                print(f"  [dry-run] Would generate via plugin '{self.cfg.creative_plugin}' -> {video_path}")
            print(f"  [dry-run] YT title: {meta.get('youtube_title', title)}")
            print(f"  [dry-run] Targets={sorted(targets)} | YT={yt_rep.get('ready_to_upload')} IG={ig_rep.get('ready_to_upload')} FB={fb_rep.get('ready_to_upload')}")
            self.log_event(
                "episode.dry_run",
                episode_id=ep_id,
                slot=slot,
                status="dry_run",
                details={
                    "targets": sorted(targets),
                    "youtube_title": meta.get("youtube_title"),
                    "has_prepared_script": self._has_curated_script(ep),
                },
                sync_store=False,
            )
            return False

        yt_quota_block: str | None = None
        if need_yt and not render_only and not self.quota.can_spend(self._yt_upload_need_units(), optional=False):
            yt_quota_block = (
                f"YouTube quota budget exhausted ({self.quota.summary()}); upload needs "
                f"{self._yt_upload_need_units()} units, retry after PT midnight reset"
            )
            if not (need_ig or need_fb):
                # Nothing else to publish: postpone before spending a render on it.
                return self._postpone_for_quota(ep, yt_quota_block, slot) or modified

        need_local_mp4 = force or status == "pending" or render_only or need_yt or need_fb or not has_cld_url

        if not force and status in {"generated", "scheduled"} and not video_path.is_file() and ep.get("storage_video_url") and need_local_mp4:
            try:
                dl = requests.get(str(ep["storage_video_url"]), timeout=120)
                if dl.ok and len(dl.content) > 100_000:
                    video_path.parent.mkdir(parents=True, exist_ok=True)
                    video_path.write_bytes(dl.content)
                    print(f"  [cloud-cache] Downloaded MP4 -> {video_path.name}")
                else:
                    logger.warning(
                        "Cached MP4 download for Ep %s not usable: HTTP %s, %d bytes, body=%r",
                        ep_id, dl.status_code, len(dl.content), dl.text[:120] if len(dl.content) < 2000 else "<binary>",
                    )
            except Exception as exc:
                logger.warning("Failed downloading cached MP4 for Ep %s: %s", ep_id, exc)

        creative_ctx: dict[str, Any] = {}
        just_rendered = False
        if needs_render:
            if not self._has_curated_script(ep):
                return self._postpone_missing_script(ep) or modified
            t0 = time.monotonic()
            try:
                rendered_path, creative_ctx = self.plugin.generate_episode_media(ep, force=force)
            except Exception as exc:
                if exc.__class__.__name__.endswith("PostponeError"):
                    return self._postpone_episode(ep, str(exc), launch_start)
                raise

            video_path = Path(rendered_path)
            just_rendered = True

            gate_ok, gate_msg = self.plugin.verify_creative_gates(ep, creative_ctx or {})
            if not gate_ok:
                self.log_event(
                    "creative.gate_blocked",
                    episode_id=ep_id,
                    slot=slot,
                    status="blocked",
                    details={"reason": gate_msg},
                )
                if self._record_failure(ep, f"Creative gate blocked: {gate_msg}"):
                    return True
                return self._postpone_episode(ep, f"Creative gate blocked: {gate_msg}", launch_start)

            spec_ok, spec_msg = self.verify_video_specs(video_path)
            self.log_event(
                "video.verify",
                episode_id=ep_id,
                slot=slot,
                status="ok" if spec_ok else "error",
                details={"message": spec_msg},
                duration_sec=time.monotonic() - t0,
            )
            if not spec_ok:
                print(f"  [verify-failed] {spec_msg}")
                try:  # drop the bad render so the next (bounded) attempt starts clean
                    video_path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not delete invalid render %s: %s", video_path, exc)
                self._record_failure(ep, f"Video verify failed: {spec_msg}")
                return True

            try:
                ep["video_path"] = video_path.resolve().relative_to(self.repo_root.resolve()).as_posix()
            except ValueError:
                ep["video_path"] = str(video_path)
            ep.pop("postponed_reason", None)
            if ep.get("status") == "pending":
                ep["status"] = "generated"
                status = "generated"
            ep["updated_at"] = self.now().isoformat(timespec="seconds")
            modified = True
        elif video_path.is_file():
            spec_ok, spec_msg = self.verify_video_specs(video_path)
            print(f"  [verify] {spec_msg}")
            if not spec_ok:
                # Previously this returned silently forever. Drop the invalid cache, force a
                # fresh (attempt-counted) render next run, and stop trusting the cloud copy.
                try:
                    video_path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not delete invalid cached MP4 %s: %s", video_path, exc)
                for stale_k in ("storage_video_url", "cloudinary_public_id", "visual_verified"):
                    ep.pop(stale_k, None)
                if ep.get("status") in {"generated", "scheduled"} and not (
                    ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url")
                ):
                    ep["status"] = "pending"
                self._record_failure(ep, f"Cached video failed verification: {spec_msg}")
                return True
            if not ep.get("visual_verified"):
                gate_ok, gate_msg = self.plugin.verify_creative_gates(ep, creative_ctx)
                if not gate_ok:
                    if self._record_failure(ep, f"Creative gate blocked: {gate_msg}"):
                        return True
                    return self._postpone_episode(ep, f"Creative gate blocked: {gate_msg}", launch_start)
                ep["visual_verified"] = True
                modified = True

        if just_rendered:
            ep["visual_verified"] = True

        # Upload MP4 to Cloudinary cache before platform publishing
        if video_path.is_file():
            need_cld = force or "res.cloudinary.com" not in str(ep.get("storage_video_url") or "")
            if need_cld:
                try:
                    cld_url = self.meta.upload_cloudinary_cache(ep, video_path, overwrite=True)
                    if cld_url:
                        ep["storage_video_url"] = cld_url
                        modified = True
                        print(f"  [cloudinary] Cached MP4: {cld_url}")
                except Exception as exc:
                    logger.warning("Cloudinary cache upload skipped for Ep %s: %s", ep_id, exc)
            if not ep.get("storage_video_url") and self.store is not None:
                try:
                    if self.store.sync_media(ep, video_path=video_path):
                        modified = True
                except Exception as exc:
                    logger.warning("Supabase media sync skipped for Ep %s: %s", ep_id, exc)

        if render_only:
            if modified:
                self._sync_episode_to_store(ep)
            print("  [render-only] Skipping uploads.")
            return modified

        # Upload-speed pacing check across episodes in this channel
        gap_min = self._effective_min_gap_minutes()
        now_dt = self.now()
        if (
            gap_min > 0
            and not force
            and not schedule_mode
            and self._last_upload_at is not None
            and self._last_upload_ep_id is not None
            and self._last_upload_ep_id != ep_id
            and (need_yt or need_ig or need_fb)
        ):
            elapsed = (now_dt.astimezone(dt.timezone.utc) - self._last_upload_at.astimezone(dt.timezone.utc)).total_seconds()
            gap_sec = gap_min * 60.0
            if elapsed < gap_sec:
                wait_min = max(1, int((gap_sec - elapsed + 59) // 60))
                reason = f"Upload pacing active: wait ~{wait_min}m (min_gap_minutes={gap_min})"
                print(f"  [pacing] {reason}")
                if ep.get("postponed_reason") != reason:
                    ep["postponed_reason"] = reason
                    ep["updated_at"] = now_dt.isoformat(timespec="seconds")
                    modified = True
                self.log_event(
                    "upload.paced",
                    episode_id=ep_id,
                    slot=slot,
                    status="paced",
                    details={"min_gap_minutes": gap_min, "wait_minutes": wait_min},
                )
                if modified:
                    self._sync_episode_to_store(ep)
                return modified

        meta = self.plugin.build_metadata(ep, creative_ctx or None)
        ep_raw_tags = (
            [str(t).strip() for t in ep["youtube_tags"] if str(t).strip()]
            if isinstance(ep.get("youtube_tags"), list) and ep["youtube_tags"]
            else []
        )
        yt_title = str(meta.get("youtube_title") or ep.get("youtube_title") or title).strip()
        yt_desc = str(meta.get("youtube_description") or ep.get("youtube_description") or "").strip()
        yt_tags = list(meta.get("youtube_tags") or ep_raw_tags)
        ig_caption = str(meta.get("instagram_caption") or ep.get("instagram_caption") or yt_title).strip()
        fb_caption = str(meta.get("facebook_caption") or ig_caption).strip()
        comment_cta = str(meta.get("comment_cta") or ep.get("comment_cta") or "").strip() or None

        publish_dt = self._slot_publish_datetime(sched_date, slot, ep)
        is_future_publish = schedule_mode and (publish_dt > now_dt + dt.timedelta(minutes=15))
        yt_publish_at = publish_dt.isoformat() if is_future_publish else None
        fb_sched_ts = int(publish_dt.timestamp()) if is_future_publish else None

        use_yt_cover = bool(
            self.cfg.extra.get(
                "upload_yt_cover_thumbnails",
                self.cfg.extra.get("upload_cover_thumbnails", True),
            )
        )
        use_ig_cover = bool(
            self.cfg.extra.get(
                "upload_ig_cover_thumbnails",
                self.cfg.extra.get("upload_cover_thumbnails", True),
            )
        )
        cover_path: Path | None = None
        if (need_yt and use_yt_cover) or (need_ig and use_ig_cover):
            try:
                cover_path = self.plugin.prepare_cover_media(ep, video_path, creative_ctx or None)
            except Exception as cov_exc:
                logger.warning("Cover media prep skipped for Ep %s: %s", ep_id, cov_exc)

        caption_info: tuple[Path, str, str] | None = None
        if self.cfg.extra.get("upload_yt_captions", True) and need_yt:
            try:
                caption_info = self.plugin.resolve_caption_srt(ep, creative_ctx or None)
            except Exception as cap_exc:
                logger.warning("Caption SRT resolution skipped for Ep %s: %s", ep_id, cap_exc)
                caption_info = None

        if fb_suppressed and ep.get("facebook_crosspost_mode") != fb_mode:
            ep["facebook_crosspost_mode"] = fb_mode
            modified = True

        seed_meta_comments = bool(self.cfg.extra.get("seed_meta_comments", False)) and not is_future_publish
        seed_yt_comments = bool(self.cfg.extra.get("seed_yt_comments", True))

        uploaded_any_now = False

        # Duplicate-upload guard: a previous run may have uploaded this video but lost state.
        if need_yt and not force and not yt_quota_block:
            dup = self._find_existing_youtube_upload(ep, _clip_yt_title(yt_title))
            if dup:
                ep["youtube_url"] = f"https://www.youtube.com/shorts/{dup['video_id']}"
                ep["updated_at"] = self.now().isoformat(timespec="seconds")
                modified = True
                need_yt = False
                self._warn(
                    "Ep %s: found existing YouTube upload %s with the same title; skipping duplicate upload.",
                    ep_id,
                    dup["video_id"],
                )
                self.log_event(
                    "youtube.duplicate_guard",
                    episode_id=ep_id,
                    slot=slot,
                    status="skipped",
                    details={"video_id": dup["video_id"], "title": dup.get("title")},
                )
                self._checkpoint()

        if need_yt and yt_quota_block:
            print(f"  [youtube] Skipped (quota): {yt_quota_block}")
        elif need_yt:
            yt_rep = self.yt.check_youtube_config(verify_live=True)
            if yt_rep.get("ready_to_upload") and not yt_rep.get("collision_blocked"):
                # Budget plan: the 1600-unit upload is required; every optional call must leave
                # enough headroom for the other still-due uploads (`self._yt_reserve_units`).
                kids = bool(ep.get("made_for_kids", self.cfg.made_for_kids))
                planned = self._yt_upload_need_units()

                def _optional_ok(label: str, cost: int) -> bool:
                    nonlocal planned
                    if self.quota.can_spend(planned + cost, optional=True, reserve=self._yt_reserve_units):
                        planned += cost
                        return True
                    logger.info(
                        "Skipping optional YouTube %s for Ep %s (quota: %s, reserved %d)",
                        label,
                        ep_id,
                        self.quota.summary(),
                        self._yt_reserve_units,
                    )
                    return False

                playlist_ok = _optional_ok("playlist", COST_TABLE["playlist_insert"] + COST_TABLE["list"])
                thumb_ok = bool(use_yt_cover and cover_path) and _optional_ok("thumbnail", COST_TABLE["thumbnail"])
                starter_comment = (
                    _sanitize_yt_starter_comment(
                        self.plugin.build_starter_comment(ep, meta, "youtube") or comment_cta
                    )
                    if seed_yt_comments
                    else None
                )
                comment_ok = (
                    seed_yt_comments
                    and bool(starter_comment)
                    and not kids
                    and _optional_ok("comment", COST_TABLE["comment"])
                )
                caption_ok = caption_info is not None and _optional_ok("captions", COST_TABLE["caption"])
                try:
                    yt_res = self.yt.upload_short(
                        video_path=video_path,
                        title=yt_title,
                        description=yt_desc,
                        tags=yt_tags,
                        thumbnail_path=cover_path if thumb_ok else None,
                        publish_at=yt_publish_at,
                        made_for_kids=ep.get("made_for_kids", self.cfg.made_for_kids),
                        comment_text=starter_comment if comment_ok else None,
                        logger=logger,
                    )
                    self.quota.record(COST_TABLE["upload"], "upload")
                    if yt_res.get("thumbnail_attempted"):
                        self.quota.record(COST_TABLE["thumbnail"], "thumbnail")
                    if yt_res.get("comment_id"):
                        self.quota.record(COST_TABLE["comment"], "comment")
                    self.quota.record(READ_MARGIN_UNITS, "list")
                    ep["youtube_url"] = yt_res["url"]
                    if yt_publish_at:
                        ep["youtube_scheduled_at"] = yt_publish_at
                    stamp_now = self.now()
                    ep["updated_at"] = stamp_now.isoformat(timespec="seconds")
                    ep["last_uploaded_at"] = stamp_now.isoformat(timespec="seconds")
                    self._last_upload_at = stamp_now
                    self._last_upload_ep_id = ep_id
                    modified = True
                    uploaded_any_now = True
                    self._checkpoint()  # URL & timestamp are on disk before any optional follow-up call
                    vid = yt_res.get("video_id") or _extract_video_id(yt_res.get("url"))
                    if vid and playlist_ok:
                        try:
                            pl_id = self.yt.ensure_playlist_and_add(ep, video_id=vid)
                            self.quota.record(COST_TABLE["playlist_insert"] + COST_TABLE["list"], "playlist_insert")
                            if pl_id:
                                ep["youtube_playlist_id"] = pl_id
                        except Exception as pl_exc:
                            logger.warning("Playlist assignment skipped for Ep %s: %s", ep_id, pl_exc)
                    elif vid:
                        print("  [youtube] Playlist assignment deferred (quota budget); run sync_playlists later.")
                    if vid and caption_info is not None and caption_ok:
                        try:
                            cap_path, cap_lang, cap_name = caption_info
                            cap_res = self.yt.upload_caption(vid, cap_path, language=cap_lang, name=cap_name, logger=logger)
                            self.quota.record(COST_TABLE["caption"], "caption")
                            if not cap_res:
                                logger.warning("Caption upload returned no result for Ep %s", ep_id)
                        except Exception as cap_exc:
                            logger.warning("Caption upload skipped for Ep %s: %s", ep_id, cap_exc)
                    self.log_event(
                        "youtube.upload",
                        episode_id=ep_id,
                        slot=slot,
                        status="ok",
                        details={"url": yt_res["url"], "publish_at": yt_publish_at, "quota": self.quota.summary()},
                    )
                    print(f"  [youtube] Uploaded: {yt_res['url']} | {self.quota.summary()}")
                except Exception as exc:
                    logger.error("YouTube upload failed for Ep %s: %s", ep_id, exc)
                    if re.search(r"quota ?exceeded|exceeded your .*quota|dailyLimitExceeded", str(exc), re.I):
                        # Google says today's budget is gone: align the ledger so later slots postpone cleanly.
                        self.quota.record(self.quota.remaining(), "quota_exceeded_signal")
                    self._record_failure(ep, f"YouTube upload failed: {exc}", count=not self._is_transient_error(str(exc)))
                    modified = True
                    self.log_event(
                        "youtube.upload",
                        episode_id=ep_id,
                        slot=slot,
                        status="error",
                        details={"error": str(exc)},
                    )
            else:
                print(f"  [youtube] Skipped: {'; '.join(yt_rep.get('errors') or ['not ready'])}")

        if need_ig:
            if schedule_mode and ig_schedule_mode != "publish_now":
                note = f"Queued ({ig_schedule_mode}): IG Graph API has no future publishAt."
                ep["instagram_schedule_note"] = note
                ep["updated_at"] = self.now().isoformat(timespec="seconds")
                modified = True
                print(f"  [instagram] {note}")
            else:
                ig_rep = self.meta.check_instagram_config(verify_live=True)
                limit_rep = self.meta.check_ig_publishing_limit()
                if limit_rep.get("ok") and limit_rep.get("remaining") == 0:
                    print("  [instagram] Skipped: 24h IG publishing quota reached (0 remaining).")
                elif ig_rep.get("ready_to_upload") and not ig_rep.get("collision_blocked"):
                    try:
                        cld_existing = str(ep.get("storage_video_url") or "").strip()
                        ig_res = self.meta.upload_ig_reel(
                            video_path=video_path if video_path.is_file() else None,
                            caption=ig_caption,
                            cover_path=cover_path if use_ig_cover else None,
                            video_url=cld_existing if "res.cloudinary.com" in cld_existing else None,
                        )
                        ig_media_id = str(ig_res.get("media_id") or "").strip()
                        ig_url = str(ig_res.get("url") or "").strip()
                        if not ig_url:
                            ig_url = (
                                f"https://www.instagram.com/reel/{ig_media_id}/"
                                if ig_media_id
                                else "https://www.instagram.com/"
                            )
                        if ig_media_id:
                            ep["ig_media_id"] = ig_media_id
                        ep["instagram_url"] = ig_url
                        stamp_now = self.now()
                        ep["updated_at"] = stamp_now.isoformat(timespec="seconds")
                        ep["last_uploaded_at"] = stamp_now.isoformat(timespec="seconds")
                        self._last_upload_at = stamp_now
                        self._last_upload_ep_id = ep_id
                        modified = True
                        uploaded_any_now = True
                        self._checkpoint()
                        if seed_meta_comments and ig_res.get("media_id"):
                            ig_starter = self.plugin.build_starter_comment(ep, meta, "instagram")
                            if ig_starter:
                                c_res = self.meta.post_ig_comment(ig_res["media_id"], ig_starter)
                                if c_res.get("ok"):
                                    print(f"  [instagram] Seeded starter comment ({c_res.get('comment_id')})")
                        self.log_event(
                            "instagram.upload",
                            episode_id=ep_id,
                            slot=slot,
                            status="ok",
                            details={"url": ig_url, "media_id": ig_media_id},
                        )
                        print(f"  [instagram] Uploaded: {ig_url}")
                    except Exception as exc:
                        logger.error("Instagram upload failed for Ep %s: %s", ep_id, exc)
                        self._record_failure(ep, f"Instagram upload failed: {exc}", count=not self._is_transient_error(str(exc)))
                        modified = True
                        self.log_event(
                            "instagram.upload",
                            episode_id=ep_id,
                            slot=slot,
                            status="error",
                            details={"error": str(exc)},
                        )
                else:
                    print(f"  [instagram] Skipped: {'; '.join(ig_rep.get('errors') or ['not ready'])}")

        if need_fb:
            fb_rep = self.meta.check_facebook_config(verify_live=True)
            if fb_rep.get("ready_to_upload") and not fb_rep.get("collision_blocked"):
                try:
                    fb_res = self.meta.upload_fb_reel(
                        video_path=video_path,
                        description=fb_caption,
                        title=yt_title,
                        scheduled_publish_time=fb_sched_ts,
                    )
                    ep["facebook_url"] = fb_res["url"]
                    if fb_sched_ts:
                        ep["facebook_scheduled_at"] = publish_dt.isoformat()
                    stamp_now = self.now()
                    ep["updated_at"] = stamp_now.isoformat(timespec="seconds")
                    ep["last_uploaded_at"] = stamp_now.isoformat(timespec="seconds")
                    self._last_upload_at = stamp_now
                    self._last_upload_ep_id = ep_id
                    modified = True
                    uploaded_any_now = True
                    self._checkpoint()
                    if seed_meta_comments and fb_res.get("video_id"):
                        fb_starter = self.plugin.build_starter_comment(ep, meta, "facebook")
                        if fb_starter:
                            fc_res = self.meta.post_fb_comment(fb_res["video_id"], fb_starter)
                            if fc_res.get("ok"):
                                print(f"  [facebook] Seeded starter comment ({fc_res.get('comment_id')})")
                    self.log_event(
                        "facebook.upload",
                        episode_id=ep_id,
                        slot=slot,
                        status="ok",
                        details={"url": fb_res["url"], "scheduled": bool(fb_sched_ts)},
                    )
                    print(f"  [facebook] Uploaded: {fb_res['url']}")
                except Exception as exc:
                    logger.error("Facebook upload failed for Ep %s: %s", ep_id, exc)
                    self._record_failure(ep, f"Facebook upload failed: {exc}", count=not self._is_transient_error(str(exc)))
                    modified = True
                    self.log_event(
                        "facebook.upload",
                        episode_id=ep_id,
                        slot=slot,
                        status="error",
                        details={"error": str(exc)},
                    )
            else:
                print(f"  [facebook] Skipped: {'; '.join(fb_rep.get('errors') or ['not ready'])}")

        if uploaded_any_now:
            stamp = self.now()
            self._last_upload_at = stamp
            self._last_upload_ep_id = ep_id
            ep["last_uploaded_at"] = stamp.isoformat(timespec="seconds")

        has_yt = bool(ep.get("youtube_url"))
        has_ig = bool(ep.get("instagram_url") or ep.get("ig_media_id"))
        has_fb = bool(ep.get("facebook_url"))

        missing_platforms = [
            label
            for label, is_missing in (
                ("YouTube", yt_enabled and not has_yt),
                ("Instagram", ig_enabled and not has_ig),
                ("Facebook", fb_enabled and not has_fb),
            )
            if is_missing
        ]

        if not missing_platforms and (has_yt or has_ig or has_fb):
            ep["status"] = "scheduled" if is_future_publish else "uploaded"
            ep.pop("postponed_reason", None)
            self._clear_failure_state(ep)
            ep.pop("quota_blocked_until", None)
            if ep.get("cloudinary_public_id") or "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
                try:
                    if self.meta.delete_cloudinary_cache(ep):
                        print(f"  [cloudinary] Deleted Ep {ep_id} cache after all configured targets succeeded.")
                except Exception as del_exc:
                    logger.warning("Cloudinary cleanup failed for Ep %s: %s", ep_id, del_exc)
            ep["updated_at"] = self.now().isoformat(timespec="seconds")
            modified = True
        elif has_yt or has_ig or has_fb or ep.get("storage_video_url"):
            ep["status"] = "scheduled" if (is_future_publish and (has_yt or has_fb)) else "generated"
            note = f"Retained in Cloudinary for auto-retry ({', '.join(missing_platforms)} pending)"
            if yt_quota_block:
                note = f"{note}; {yt_quota_block}"
            if ep.get("postponed_reason") != note:
                ep["postponed_reason"] = note
                ep["updated_at"] = self.now().isoformat(timespec="seconds")
                modified = True

        if modified:
            self._sync_episode_to_store(ep)

        return modified

    def _apply_studio_readback(self, state: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
        """Merge Studio (Supabase) edits for not-yet-uploaded episodes into `state` (best-effort)."""
        if dry_run:
            return {"ok": True, "skipped": True, "reason": "dry_run", "merged": {}}
        try:
            res = readback_studio_edits(
                self.store,
                self.plugin,
                state,
                now=self.now(),
                launch_start=self._launch_start_date(state),
                slots=self.cfg.slots,
                log=self._log_msg,
            )
            if res.get("merged"):
                self.save_episodes(state)
                self.log_event(
                    "studio.readback",
                    status="ok",
                    details={"merged": {str(k): v for k, v in res["merged"].items()}},
                )
            return res
        except Exception as exc:
            self._warn("Studio read-back failed (continuing with local state): %s", exc)
            return {"ok": False, "skipped": True, "reason": str(exc), "merged": {}}

    def _run_replenish(self, state: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
        """Call `plugin.replenish_queue` (new pending episodes from daily web context); never raises."""
        fn = getattr(self.plugin, "replenish_queue", None)
        if not callable(fn):
            return {"added": 0, "reason": "plugin_has_no_replenish_queue"}
        try:
            res = fn(state, dry_run=dry_run)
            res = dict(res) if isinstance(res, dict) else {"added": 0, "reason": "invalid_result"}
        except Exception as exc:
            self._warn("replenish_queue failed (continuing): %s", exc)
            return {"added": 0, "reason": f"error: {exc}"}
        try:
            added = int(res.get("added") or 0)
        except (TypeError, ValueError):
            added = 0
        if added > 0:
            self._log_msg("info", f"replenish_queue added {added} episode(s){' (dry-run)' if dry_run else ''}.")
            if not dry_run:
                self.save_episodes(state, sync_supabase=True)
            self.log_event(
                "queue.replenished",
                status="dry_run" if dry_run else "ok",
                details={k: v for k, v in res.items() if k in {"added", "reason", "episode_ids", "topics"}},
                sync_store=not dry_run,
            )
        elif res.get("modified") and not dry_run:
            # Plugin rescheduled/reclassified episodes without appending new ones.
            self._log_msg("info", "replenish_queue modified queue state; saving.")
            self.save_episodes(state, sync_supabase=True)
        return res

    def _process_episodes_safely(
        self,
        state: dict[str, Any],
        selected: list[dict[str, Any]],
        *,
        dry_run: bool,
        render_only: bool,
        force: bool,
        schedule_mode: bool,
        ig_schedule_mode: str = "queue",
    ) -> tuple[int, bool]:
        """Run `process_episode` for each selected episode with crash isolation.

        After EACH episode the state JSON is written and changed rows are synced to Supabase,
        so an exception/timeout at episode N never loses the uploaded URLs of 1..N-1. A failing
        episode records `last_error`/`attempts` and the loop continues.
        """
        episodes = state.get("episodes") or []
        self._state_ref = state
        self._checkpoint_cb = (
            None if dry_run else (lambda: self.save_episodes(state, sync_supabase=False))
        )
        processed = 0
        modified = False
        try:
            for ep in selected:
                processed += 1
                try:
                    self._yt_reserve_units = self._yt_reserve_for_due(episodes, ep) if not dry_run else 0
                    changed = self.process_episode(
                        ep,
                        dry_run=dry_run,
                        render_only=render_only,
                        force=force,
                        schedule_mode=schedule_mode,
                        ig_schedule_mode=ig_schedule_mode,
                    )
                except Exception as exc:
                    ep_id = ep.get("episode_id")
                    self._warn("Ep %s raised %s: %s", ep_id, exc.__class__.__name__, exc)
                    try:
                        self._get_logger().exception("Unhandled error processing Ep %s", ep_id)
                    except Exception:
                        pass
                    changed = False
                    if not dry_run:
                        self._record_failure(ep, f"{exc.__class__.__name__}: {exc}")
                        self.log_event(
                            "episode.error",
                            episode_id=int(ep_id) if ep_id is not None else None,
                            slot=str(ep.get("slot") or ""),
                            status="error",
                            details={"error": f"{exc.__class__.__name__}: {exc}"},
                        )
                        changed = True
                if changed:
                    modified = True
                    if not dry_run:
                        self.save_episodes(state)
        finally:
            self._checkpoint_cb = None
            self._yt_reserve_units = 0
            self.flush_events()
        return processed, modified

    def _resolve_target_date(
        self,
        state: dict[str, Any],
        explicit_date: str | None = None,
        explicit_day: int | None = None,
    ) -> tuple[dt.date, int]:
        launch_start = self._launch_start_date(state)
        if explicit_date:
            target_d = dt.date.fromisoformat(explicit_date)
            return target_d, (target_d - launch_start).days + 1
        if explicit_day is not None:
            target_d = launch_start + dt.timedelta(days=explicit_day - 1)
            return target_d, explicit_day
        today_d = self.now().date()
        return today_d, (today_d - launch_start).days + 1

    def _uploads_done_today(
        self,
        episodes: list[dict[str, Any]],
        today_date: dt.date | None = None,
    ) -> int:
        """Count episodes uploaded on `today_date` (default: today in channel timezone)."""
        now_dt = self.now()
        tz = now_dt.tzinfo or dt.timezone(dt.timedelta(hours=5, minutes=30))
        target_day = today_date or now_dt.date()
        target_iso = target_day.isoformat()
        count = 0
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            ep_status = str(ep.get("status") or "").strip().lower()
            ep_sched = str(ep.get("scheduled_date") or "").strip()[:10]
            if ep_status == "scheduled" and ep_sched and ep_sched != target_iso:
                continue
            has_url = bool(ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url"))
            is_uploaded = ep_status == "uploaded"
            if not (has_url or is_uploaded):
                continue
            ts = _parse_iso_dt(ep.get("last_uploaded_at"))
            if ts is not None:
                if ts.astimezone(tz).date() == target_day:
                    count += 1
            elif ep_sched == target_iso:
                count += 1
        return count

    def run_catchup(
        self,
        *,
        target_date: str | None = None,
        slot: str = "all",
        dry_run: bool = False,
        render_only: bool = False,
        force: bool = False,
        include_future_today: bool = False,
    ) -> dict[str, Any]:
        """Process incomplete episodes scheduled on or before `target_date`."""
        state = self.load_episodes()
        self._apply_studio_readback(state, dry_run=dry_run)
        episodes = state.get("episodes") or []
        launch_start = self._launch_start_date(state)
        resolved_date, _ = self._resolve_target_date(state, explicit_date=target_date)
        cutoff = resolved_date.isoformat()
        horizon = self.now() + dt.timedelta(minutes=20)

        enforce_quota = bool(self.cfg.extra.get("enforce_daily_quota", True))
        base_daily_quota = max(0, int(self.cfg.daily_quota or 0))
        backlog_extra = max(0, int(self.cfg.extra.get("backlog_extra_per_day") or 0))
        due_generated_backlog = 0
        if backlog_extra > 0 and base_daily_quota > 0:
            for ep in episodes:
                if not isinstance(ep, dict):
                    continue
                if str(ep.get("status") or "").strip().lower() != "generated":
                    continue
                if ep.get("quarantined") or self._is_quota_blocked(ep):
                    continue
                if self._episode_scheduled_date(ep, launch_start) <= cutoff:
                    due_generated_backlog += 1
        daily_quota = (
            base_daily_quota + min(backlog_extra, due_generated_backlog)
            if base_daily_quota > 0 and backlog_extra > 0
            else base_daily_quota
        )
        uploads_today = self._uploads_done_today(episodes, today_date=resolved_date)
        remaining_daily = max(0, daily_quota - uploads_today) if (enforce_quota and daily_quota > 0) else None

        if not force and remaining_daily == 0:
            print(
                f"  [quota] Daily quota reached for {self.cfg.slug} "
                f"({uploads_today}/{daily_quota} uploaded on {cutoff}); skipping catch-up."
            )
            self.log_event(
                "catchup.quota_reached",
                status="skipped",
                details={
                    "uploads_today": uploads_today,
                    "daily_quota": daily_quota,
                    "target_date": cutoff,
                },
                sync_store=not dry_run,
            )
            self.flush_events()
            return {
                "channel": self.cfg.slug,
                "mode": "catch_up",
                "target_date": cutoff,
                "matched": 0,
                "processed": 0,
                "modified": False,
                "uploads_today": uploads_today,
                "daily_quota": daily_quota,
                "skipped_reason": "daily_quota_reached",
            }

        selected: list[dict[str, Any]] = []
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            if self._episode_scheduled_date(ep, launch_start) > cutoff:
                continue
            if ep.get("status") == "uploaded" and not force:
                continue
            if not force and (ep.get("quarantined") or self._is_quota_blocked(ep)):
                continue
            ep_slot = str(ep.get("slot") or "")
            pub_dt = self._slot_publish_datetime(self._episode_scheduled_date(ep, launch_start), ep_slot, ep)
            if slot != "all" and ep_slot != slot:
                continue
            if not include_future_today and pub_dt > horizon:
                continue
            selected.append(ep)

        total_due = len(selected)
        if not force and selected:
            # Prioritize today's due slots chronologically before older backlog.
            selected.sort(
                key=lambda e: (
                    0 if self._episode_scheduled_date(e, launch_start) == cutoff else 1,
                    self._slot_publish_datetime(
                        self._episode_scheduled_date(e, launch_start),
                        str(e.get("slot") or ""),
                        e,
                    ),
                    int(e.get("episode_id") or 0),
                )
            )
            raw_cap = self.cfg.extra.get("max_catchup_per_run", 1)
            max_per_run = max(1, int(raw_cap if raw_cap is not None else 1))
            cap = min(remaining_daily, max_per_run) if remaining_daily is not None else max_per_run
            if len(selected) > cap:
                selected = selected[:cap]
                self.log_event(
                    "catchup.capped",
                    status="info",
                    details={
                        "total_due": total_due,
                        "cap": cap,
                        "uploads_today": uploads_today,
                        "daily_quota": daily_quota,
                        "max_catchup_per_run": max_per_run,
                        "selected_ids": [int(e.get("episode_id") or 0) for e in selected],
                    },
                    sync_store=not dry_run,
                )

        if selected:
            self._seed_last_upload_from_episodes(
                episodes,
                int(selected[0].get("episode_id") or -1),
                state=state,
            )

        processed, modified = self._process_episodes_safely(
            state,
            selected,
            dry_run=dry_run,
            render_only=render_only,
            force=force,
            schedule_mode=False,
        )

        return {
            "channel": self.cfg.slug,
            "mode": "catch_up",
            "target_date": cutoff,
            "matched": len(selected),
            "total_due": total_due,
            "processed": processed,
            "modified": modified,
            "uploads_today": uploads_today,
            "daily_quota": daily_quota,
        }

    def run_slot(
        self,
        *,
        ep_id: int | None = None,
        day: int | None = None,
        date: str | None = None,
        week: int | None = None,
        slot: str = "all",
        dry_run: bool = False,
        render_only: bool = False,
        force: bool = False,
        schedule_days: int | None = None,
        ig_schedule_mode: str = "queue",
    ) -> dict[str, Any]:
        """Process episodes matching `--ep`, `--day`, `--date`, `--week`, `--schedule-days`, or `--slot`."""
        state = self.load_episodes()
        self._apply_studio_readback(state, dry_run=dry_run)
        episodes = state.get("episodes") or []
        launch_start = self._launch_start_date(state)
        target_date, target_day = self._resolve_target_date(state, explicit_date=date, explicit_day=day)
        schedule_mode = schedule_days is not None and schedule_days > 0

        if ep_id is not None:
            selected = [
                ep
                for ep in episodes
                if int(ep.get("episode_id", 0)) == int(ep_id)
                and (slot == "all" or ep.get("slot") == slot)
            ]
        elif schedule_mode:
            start_iso = target_date.isoformat()
            end_iso = (target_date + dt.timedelta(days=int(schedule_days) - 1)).isoformat()
            selected = [
                ep
                for ep in episodes
                if isinstance(ep, dict)
                and start_iso <= self._episode_scheduled_date(ep, launch_start) <= end_iso
                and ep.get("status") != "uploaded"
                and (force or (not ep.get("quarantined") and not self._is_quota_blocked(ep)))
                and (slot == "all" or ep.get("slot") == slot)
            ]
        elif week is not None:
            selected = [
                ep
                for ep in episodes
                if self._episode_week(ep) == int(week) and (slot == "all" or ep.get("slot") == slot)
            ]
        else:
            t_iso = target_date.isoformat()
            selected = [
                ep
                for ep in episodes
                if (
                    self._episode_scheduled_date(ep, launch_start) == t_iso
                    or (day is not None and int(ep.get("day") or 0) == target_day)
                )
                and (slot == "all" or ep.get("slot") == slot)
            ]

        if selected:
            self._seed_last_upload_from_episodes(
                episodes,
                int(selected[0].get("episode_id") or -1),
                state=state,
            )

        processed, modified = self._process_episodes_safely(
            state,
            selected,
            dry_run=dry_run,
            render_only=render_only,
            force=force,
            schedule_mode=schedule_mode,
            ig_schedule_mode=ig_schedule_mode,
        )

        return {
            "channel": self.cfg.slug,
            "mode": "schedule" if schedule_mode else "slot",
            "target_date": target_date.isoformat(),
            "target_day": target_day,
            "matched": len(selected),
            "processed": processed,
            "modified": modified,
        }

    def run_preflight(self) -> dict[str, Any]:
        """Run isolated channel preflight checks (auth, tools, store, and plugin hooks)."""
        checks: list[dict[str, Any]] = []

        def rec(name: str, ok: bool, detail: str, warn_only: bool = False) -> None:
            status = "PASS" if ok else ("WARN" if warn_only else "FAIL")
            checks.append({"name": name, "status": status, "detail": detail})
            print(f"[{status}] {name}: {detail}")

        env_rep = self.lock.check_env_collisions()
        rec(
            "Env Isolation",
            bool(env_rep.get("isolated")),
            "Zero collisions across registry"
            if env_rep.get("isolated")
            else "; ".join(env_rep.get("isolation_collisions") or []),
        )

        ep_file = self.cfg.paths.episodes_file
        try:
            state = self.load_episodes()
            eps = state.get("episodes") or []
            rec("Episodes Catalog", len(eps) > 0, f"{len(eps)} episodes at {ep_file}")
        except Exception as exc:
            rec("Episodes Catalog", False, str(exc))

        if self.cfg.slug in {"tiny_genius", "zinker"}:
            from core.long_helpers import validate_long_catalog
            rec("Long episodes catalog", *validate_long_catalog(self.cfg.paths.data_dir / "long_episodes.json"))

        ffmpeg_ok = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
        rec("FFmpeg / FFprobe", ffmpeg_ok, "Found in PATH" if ffmpeg_ok else "Missing ffmpeg/ffprobe")

        if self.cfg.has_target("yt"):
            yt_rep = self.yt.check_youtube_config(verify_live=False)
            rec(
                "YouTube Lock",
                bool(yt_rep.get("ready_to_upload")),
                f"Channel {yt_rep.get('expected_channel_id') or 'unpinned'}"
                if yt_rep.get("ready_to_upload")
                else "; ".join(yt_rep.get("errors") or ["not ready"]),
                warn_only=not bool(yt_rep.get("collision_blocked")),
            )

        if self.cfg.has_target("ig") or self.cfg.has_target("fb"):
            meta_rep = self.lock.verify_meta_lock(verify_live=False)
            rec(
                "Meta Lock",
                bool(meta_rep.get("ig_ready") or meta_rep.get("fb_ready")),
                f"IG={meta_rep.get('ig_ready')} FB={meta_rep.get('fb_ready')} mode={meta_rep.get('hosting_mode')}",
                warn_only=not bool(meta_rep.get("collision_blocked")),
            )

        if self.store is not None:
            supa_rep = self.store.check_health()
            rec(
                "Supabase Store",
                bool(supa_rep.get("ok") or supa_rep.get("reachable")),
                str(supa_rep.get("detail") or supa_rep.get("status") or "checked"),
                warn_only=True,
            )

        plugin_results: dict[str, Any] = {"checks": checks}
        self.plugin.preflight_checks(plugin_results)

        fails = sum(1 for c in checks if c["status"] == "FAIL")
        warns = sum(1 for c in checks if c["status"] == "WARN")
        passes = sum(1 for c in checks if c["status"] == "PASS")
        return {
            "channel": self.cfg.slug,
            "passes": passes,
            "warns": warns,
            "fails": fails,
            "checks": checks,
            "plugin": plugin_results,
        }

    def print_status(self) -> dict[str, Any]:
        """Print concise status summary for this channel's episode catalog."""
        state = self.load_episodes(allow_missing=True)
        episodes = state.get("episodes") or []
        counts: dict[str, int] = {"pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
        for ep in episodes:
            st = str(ep.get("status") or "pending")
            counts[st] = counts.get(st, 0) + 1
        print(
            f"[{self.cfg.slug}] {self.cfg.display_name}: {len(episodes)} episodes | "
            f"quota={self.cfg.daily_quota}/day | min_gap={self.cfg.min_gap_minutes}m | "
            f"targets={','.join(self.cfg.upload_targets)} | {counts}"
        )
        return {"channel": self.cfg.slug, "total": len(episodes), "counts": counts}

    def _has_curated_script(self, ep: dict[str, Any]) -> bool:
        return has_prepared_script(ep, self.cfg.creative_plugin)

    def run_sunday_analytics(self, dry_run: bool = False) -> dict[str, Any]:
        """Collect insights, engagement, SlotOptimizer recs, apply Sunday decisions, and write weekly_report."""
        from core.engagement import ChannelEngagementManager
        from core.telemetry import SlotOptimizer, SundayAnalyticsReporter

        try:
            insights_summary = self.plugin.sync_insights(verify_live=not dry_run)
        except Exception as exc:
            insights_summary = {"ok": False, "error": self.redact(str(exc))}

        eng = ChannelEngagementManager(
            self.cfg,
            self.plugin,
            lock=self.lock,
            yt=self.yt,
            meta=self.meta,
            repo_root=self.repo_root,
        )
        try:
            engagement_summary = eng.sync_engagement(dry_run=dry_run)
        except Exception as exc:
            engagement_summary = {"ok": False, "error": self.redact(str(exc))}

        opt_configs = list(self.lock.registry) if self.lock and self.lock.registry else [self.cfg]
        if all(c.slug != self.cfg.slug for c in opt_configs):
            opt_configs.append(self.cfg)
        optimizer = SlotOptimizer(opt_configs)
        slot_report = optimizer.recommend(channel_slug=self.cfg.slug, persist=not dry_run)
        slot_channel = (slot_report.get("channels") or {}).get(self.cfg.slug, {})

        state = self.load_episodes(allow_missing=True)
        episodes: list[dict[str, Any]] = state.get("episodes") or []

        try:
            slot_adjustments = optimizer.apply_slot_adjustments(
                self.cfg,
                slot_channel,
                episodes=episodes,
                dry_run=dry_run,
            )
        except Exception as exc:
            slot_adjustments = {"ok": False, "applied": False, "error": self.redact(str(exc))}

        try:
            content_decisions = self.plugin.apply_sunday_decisions(
                episodes,
                insights=insights_summary,
                engagement=engagement_summary,
                slot_report=slot_channel,
                dry_run=dry_run,
            )
        except Exception as exc:
            content_decisions = {"ok": False, "error": self.redact(str(exc))}

        try:
            low_view_refreshes = eng.refresh_low_view_titles(episodes, dry_run=dry_run)
        except Exception as exc:
            low_view_refreshes = {"ok": False, "updated_count": 0, "error": self.redact(str(exc))}

        episodes_changed = bool(
            not dry_run
            and (
                slot_adjustments.get("applied")
                or content_decisions.get("annotated_episode_ids")
                or content_decisions.get("rewritten_hook_ids")
                or int(low_view_refreshes.get("updated_count") or 0) > 0
            )
        )
        if episodes_changed:
            self.save_episodes(state, sync_supabase=True)

        sunday_actions = {
            "slot_adjustments": slot_adjustments,
            "content_decisions": content_decisions,
            "low_view_refreshes": low_view_refreshes,
            "episodes_saved": episodes_changed,
        }

        reporter = SundayAnalyticsReporter(
            self.cfg,
            self.plugin,
            store=self.store,
            lock=self.lock,
            repo_root=self.repo_root,
        )
        weekly_report = reporter.generate(
            engagement=engagement_summary,
            slot_report=slot_report,
            sunday_actions=sunday_actions,
            dry_run=dry_run,
            emit_step_summary=True,
        )

        self.log_event(
            "analytics.sunday_report",
            status="dry_run" if dry_run else "ok",
            details={
                "totals_7d": (weekly_report.get("platforms") or {}).get("totals_7d"),
                "persisted": weekly_report.get("persisted"),
                "slot_shifts": len(slot_adjustments.get("shifted_slots") or []),
                "rewritten_hooks": len(content_decisions.get("rewritten_hook_ids") or []),
                "low_view_refreshes": int(low_view_refreshes.get("updated_count") or 0),
            },
            sync_store=not dry_run,
        )
        return {
            "channel": self.cfg.slug,
            "mode": "sunday_analytics",
            "dry_run": dry_run,
            "insights": insights_summary,
            "engagement": {
                "youtube_comments_count": engagement_summary.get("youtube_comments_count", 0),
                "instagram_conversations": engagement_summary.get("instagram_conversations"),
            },
            "slot_recommendations": slot_channel,
            "sunday_actions": sunday_actions,
            "weekly_report": weekly_report,
        }

    def prepare_script_batch(
        self,
        batch_size: int | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Ensure at most `batch_size` upcoming pending episodes have curated pre-generated scripts."""
        target_batch = max(
            0,
            int(batch_size if batch_size is not None else self.cfg.extra.get("script_batch_size", 2) or 2),
        )
        prepare_fn = getattr(self.plugin, "prepare_episode_script", None)

        state = self.load_episodes()
        # Plugin hook FIRST: let the channel append new pending episodes (topics/scripts chosen by
        # the LLM from daily web context) before we decide how many scripts still need preparing.
        replenish_res = self._run_replenish(state, dry_run=dry_run)
        self._apply_studio_readback(state, dry_run=dry_run)
        if not callable(prepare_fn):
            return {
                "channel": self.cfg.slug,
                "mode": "prepare_script_batch",
                "ok": False,
                "skipped": True,
                "reason": "plugin_missing_prepare_episode_script",
                "dry_run": dry_run,
                "replenish": replenish_res,
            }

        episodes: list[dict[str, Any]] = state.get("episodes") or []
        launch_start = self._launch_start_date(state)

        pending_eps = [
            ep
            for ep in episodes
            if isinstance(ep, dict) and str(ep.get("status") or "pending").strip().lower() == "pending"
        ]
        pending_eps.sort(
            key=lambda ep: (
                self._episode_scheduled_date(ep, launch_start),
                str(ep.get("publish_time_ist") or "99:99"),
                int(ep.get("episode_id") or 0),
            )
        )

        already_scripted = [ep for ep in pending_eps if self._has_curated_script(ep)]
        unscripted = [ep for ep in pending_eps if not self._has_curated_script(ep)]
        needed = max(0, target_batch - len(already_scripted))
        candidates = unscripted[:needed]

        if dry_run:
            return {
                "channel": self.cfg.slug,
                "mode": "prepare_script_batch",
                "ok": True,
                "dry_run": True,
                "batch_size": target_batch,
                "pending_total": len(pending_eps),
                "already_scripted_count": len(already_scripted),
                "already_scripted_ids": [ep.get("episode_id") for ep in already_scripted],
                "planned_episode_ids": [ep.get("episode_id") for ep in candidates],
                "generated_episode_ids": [],
                "replenish": replenish_res,
            }

        generated_ids: list[Any] = []
        modified = False
        for ep in candidates:
            try:
                ok = bool(prepare_fn(ep))
            except Exception as exc:
                self._warn("prepare_episode_script failed for Ep %s: %s", ep.get("episode_id"), exc)
                continue
            ep["status"] = "pending"
            if ok:
                ep["updated_at"] = self.now().isoformat(timespec="seconds")
                generated_ids.append(ep.get("episode_id"))
                modified = True

        if modified:
            self.save_episodes(state, sync_supabase=True)
        elif not dry_run and not self.cfg.paths.scripts_file.is_file():
            sync_scripts_file(self.cfg, state)

        self.log_event(
            "scripts.batch_prepared",
            status="ok",
            details={
                "batch_size": target_batch,
                "already_scripted_count": len(already_scripted),
                "generated_episode_ids": generated_ids,
            },
            sync_store=True,
        )
        return {
            "channel": self.cfg.slug,
            "mode": "prepare_script_batch",
            "ok": True,
            "dry_run": False,
            "batch_size": target_batch,
            "pending_total": len(pending_eps),
            "already_scripted_count": len(already_scripted),
            "generated_episode_ids": generated_ids,
            "modified": modified,
            "replenish": replenish_res,
        }

    def run_trend_daily(self, dry_run: bool = False) -> dict[str, Any]:
        """Inject today's live trend concept into 1 upcoming pending episode without touching published slots."""
        trend_fn = getattr(self.plugin, "generate_daily_trend_episode", None)
        if not callable(trend_fn):
            return {
                "channel": self.cfg.slug,
                "mode": "trend_daily",
                "ok": False,
                "skipped": True,
                "reason": "plugin_missing_generate_daily_trend_episode",
                "dry_run": dry_run,
            }

        state = self.load_episodes()
        self._run_replenish(state, dry_run=dry_run)
        episodes: list[dict[str, Any]] = state.get("episodes") or []
        orig_statuses = {
            int(ep["episode_id"]): str(ep.get("status") or "pending").strip().lower()
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_id") is not None
        }

        work_episodes = [copy.deepcopy(ep) for ep in episodes if isinstance(ep, dict)]
        res = trend_fn(work_episodes, dry_run=dry_run)

        _summary_keys = {
            "ok",
            "updated",
            "dry_run",
            "channel",
            "trend_headline",
            "trend_source",
            "llm_source",
            "trend_concept",
            "preview",
            "reason",
            "skipped",
        }
        updated_ep: dict[str, Any] | None = None
        from_work_ep = False
        if isinstance(res, dict):
            if isinstance(res.get("episode"), dict):
                updated_ep = res["episode"]
            elif isinstance(res.get("updated_episode"), dict):
                updated_ep = res["updated_episode"]
            elif res.get("episode_id") is not None:
                target_id = int(res["episode_id"])
                work_ep = next(
                    (
                        ep
                        for ep in work_episodes
                        if ep.get("episode_id") is not None and int(ep["episode_id"]) == target_id
                    ),
                    None,
                )
                is_summary = any(k in res for k in _summary_keys)
                if is_summary:
                    updated_ep = work_ep
                    from_work_ep = work_ep is not None
                elif any(
                    k in res
                    for k in ("title", "story_override", "script_override", "trend_topic", "hook", "hook_line")
                ):
                    updated_ep = res
                else:
                    updated_ep = work_ep
                    from_work_ep = work_ep is not None

        saved = False
        target_ep_id: int | None = None
        target_slot: str | None = None
        blocked_reason: str | None = None

        if updated_ep is not None and updated_ep.get("episode_id") is not None:
            target_ep_id = int(updated_ep["episode_id"])
            orig_status = orig_statuses.get(target_ep_id)
            if orig_status != "pending":
                blocked_reason = f"Refused trend update on episode {target_ep_id} with status={orig_status!r} (only 'pending' allowed)"
                self._get_logger().warning(blocked_reason)
            else:
                target_slot = str(updated_ep.get("slot") or "")
                if not dry_run:
                    for idx, orig_ep in enumerate(episodes):
                        if isinstance(orig_ep, dict) and orig_ep.get("episode_id") is not None and int(orig_ep["episode_id"]) == target_ep_id:
                            if from_work_ep:
                                merged = dict(updated_ep)
                            else:
                                merged = dict(orig_ep)
                                merged.update(updated_ep)
                            merged["status"] = "pending"
                            merged["updated_at"] = self.now().isoformat(timespec="seconds")
                            episodes[idx] = merged
                            saved = True
                            break
                    if saved:
                        self.save_episodes(state, sync_supabase=True)

        trend_topic_log = (
            (updated_ep or {}).get("trend_topic")
            if isinstance(updated_ep, dict)
            else None
        ) or (res.get("trend_headline") if isinstance(res, dict) else None)
        self.log_event(
            "trend.daily_prepared",
            episode_id=target_ep_id,
            slot=target_slot,
            status="blocked" if blocked_reason else ("dry_run" if dry_run else ("ok" if saved else "skipped")),
            details={
                "blocked_reason": blocked_reason,
                "saved": saved,
                "trend_topic": trend_topic_log,
            },
            sync_store=not dry_run,
        )
        out: dict[str, Any] = {
            "channel": self.cfg.slug,
            "mode": "trend_daily",
            "dry_run": dry_run,
            "episode_id": target_ep_id,
            "slot": target_slot,
            "saved": saved,
            "ok": blocked_reason is None and (dry_run or saved or not (isinstance(res, dict) and res.get("ok") is False)),
        }
        if blocked_reason:
            out["error"] = blocked_reason
        if isinstance(res, dict):
            out["plugin_result"] = res
        return out

    def _persist_synced_playlists(self, entries: list[dict[str, Any]]) -> None:
        """Persist updated playlist IDs/URLs to playlists_file and Supabase playlists table."""
        if not entries:
            return
        pfile = self.cfg.paths.playlists_file
        try:
            if pfile.is_file():
                existing = json.loads(pfile.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    existing["playlists"] = entries
                    payload: Any = existing
                else:
                    payload = entries
            else:
                payload = {"playlists": entries}
            with self._state_lock:
                atomic_write_json(pfile, payload, indent=2, ensure_ascii=False)
        except Exception as exc:
            self._get_logger().warning("Could not persist playlists file %s: %s", pfile, exc)

        if self.store.can_write():
            try:
                self.store.upsert_playlists(entries)
            except Exception as exc:
                self._get_logger().warning("Could not upsert synced playlists to Supabase: %s", exc)

    def run_long_step(
        self,
        *,
        ep_id: int | None = None,
        dry_run: bool = False,
        render_only: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """Dispatch one N-day long-video step via plugin `run_long_step` hook or Zinker delegation."""
        hook = getattr(self.plugin, "run_long_step", None)
        if callable(hook):
            try:
                sig = inspect.signature(hook)
                params = sig.parameters
                accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                candidate_kwargs: dict[str, Any] = {
                    "runner": self,
                    "ep_id": ep_id,
                    "dry_run": dry_run,
                    "render_only": render_only,
                    "force": force,
                }
                call_kwargs = (
                    candidate_kwargs
                    if accepts_var_kw
                    else {k: v for k, v in candidate_kwargs.items() if k in params}
                )
            except (TypeError, ValueError):
                call_kwargs = {
                    "ep_id": ep_id,
                    "dry_run": dry_run,
                    "render_only": render_only,
                    "force": force,
                }
            return hook(**call_kwargs)

        if self.cfg.slug == "zinker":
            from zinker import long_runner as _zk_long

            zk_step = getattr(_zk_long, "run_long_step", None)
            if callable(zk_step):
                return zk_step(
                    self,
                    ep_id=ep_id,
                    dry_run=dry_run,
                    render_only=render_only,
                    force=force,
                )
            state_path = self.cfg.paths.data_dir / _zk_long.LONG_EPISODES_FILE.name
            state = _zk_long.load_long_episodes_doc(state_path)
            episodes = state.get("episodes") or []
            today_iso = self.now().date().isoformat()
            publish_ready = [
                e
                for e in episodes
                if isinstance(e, dict)
                and (ep_id is None or int(e.get("episode_id") or 0) == int(ep_id))
                and (force or str(e.get("status") or "pending").lower() != "uploaded")
                and (force or not e.get("quarantined"))
                and (
                    str(e.get("status") or "").lower()
                    in {"staged_half", "generated", "ready_to_render", "video_ready"}
                    or (ep_id is not None)
                    or str(e.get("scheduled_date") or today_iso) <= today_iso
                )
            ]
            if publish_ready:
                return _zk_long.run_long_publish(
                    self,
                    ep_id=ep_id,
                    dry_run=dry_run,
                    render_only=render_only,
                    force=force,
                )
            return _zk_long.run_long_prep(
                self,
                dry_run=dry_run,
                allow_network=not dry_run,
            )

        return {
            "channel": self.cfg.slug,
            "mode": "long_step",
            "ok": True,
            "skipped": True,
            "reason": "long_step_not_implemented",
        }

    def run_cli(self, argv: list[str] | None = None) -> int:
        """Parse standard runner CLI flags and execute the requested operation."""
        try:
            return self._run_cli_inner(argv)
        finally:
            self.flush_events()

    def _run_cli_inner(self, argv: list[str] | None = None) -> int:
        parser = build_arg_parser(default_channel=self.cfg.slug)
        args = parser.parse_args(argv)

        if args.min_gap_minutes is not None:
            self._min_gap_override = max(0, int(args.min_gap_minutes))

        if args.preflight:
            rep = self.run_preflight()
            return 1 if rep["fails"] else 0

        if args.auth_check:
            rep = self.lock.run_auth_check(verify_live=True)
            print(self.redact(json.dumps(rep, indent=2, ensure_ascii=False)))
            return 2 if rep.get("collision_detected") else 0

        if args.status:
            self.print_status()
            return 0

        if args.sync_playlists:
            state = self.load_episodes()
            res = self.yt.sync_playlists(state.get("episodes") or [], logger=self._get_logger())
            created = int(res.get("created_playlists") or 0)
            added = int(res.get("added_videos") or 0)
            self.quota.record(
                COST_TABLE["list"]
                + created * COST_TABLE["playlist_create"]
                + added * (COST_TABLE["playlist_insert"] + COST_TABLE["list"]),
                "sync_playlists",
            )
            self._persist_synced_playlists(res.get("playlists") or [])
            self.save_episodes(state)
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.sync_insights:
            res = self.plugin.sync_insights(verify_live=not args.dry_run)
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.sunday_analytics:
            res = self.run_sunday_analytics(dry_run=bool(args.dry_run))
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.prepare_script_batch:
            default_batch = int(self.cfg.extra.get("script_batch_size", 2) or 2)
            batch_sz = args.batch_size if args.batch_size is not None else default_batch
            res = self.prepare_script_batch(batch_size=batch_sz, dry_run=bool(args.dry_run))
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.sync_scripts:
            state = self.load_episodes()
            out_path = sync_scripts_file(self.cfg, state)
            print(
                self.redact(
                    json.dumps(
                        redact_obj(
                            {
                                "channel": self.cfg.slug,
                                "mode": "sync_scripts",
                                "scripts_file": str(out_path),
                                "total": len(state.get("episodes") or []),
                            },
                            self._secret_values(),
                        ),
                        indent=2,
                        ensure_ascii=False,
                    )
                )
            )
            return 0

        if args.trend_daily:
            res = self.run_trend_daily(dry_run=bool(args.dry_run))
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.sync_engagement:
            from core.engagement import ChannelEngagementManager

            eng = ChannelEngagementManager(
                self.cfg,
                self.plugin,
                lock=self.lock,
                yt=self.yt,
                meta=self.meta,
                repo_root=self.repo_root,
            )
            res = eng.sync_engagement(dry_run=bool(args.dry_run))
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.reply_comments:
            from core.engagement import ChannelEngagementManager

            eng = ChannelEngagementManager(
                self.cfg,
                self.plugin,
                lock=self.lock,
                yt=self.yt,
                meta=self.meta,
                repo_root=self.repo_root,
            )
            res = eng.reply_to_new_comments(dry_run=not args.live)
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.refresh_low_views:
            from core.engagement import ChannelEngagementManager

            state = self.load_episodes()
            eng = ChannelEngagementManager(
                self.cfg,
                self.plugin,
                lock=self.lock,
                yt=self.yt,
                meta=self.meta,
                repo_root=self.repo_root,
            )
            res = eng.refresh_low_view_titles(
                state.get("episodes") or [],
                dry_run=not args.live,
            )
            if res.get("updated_count", 0) > 0:
                self.quota.record(
                    int(res["updated_count"]) * COST_TABLE["video_update"],
                    "video_update",
                )
                self.save_episodes(state)
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.dry_run:
            dry_run = True
        elif args.live or args.render_only:
            dry_run = False
        else:
            dry_run = self.cfg.setting("DRY_RUN", "true").lower() in {"1", "true", "yes"}

        if args.long_mode and self.cfg.slug == "tiny_genius":
            res = self.plugin.run_long_step(self, ep_id=args.ep, dry_run=dry_run, mode=args.long_mode,
                                            force=args.force, render_only=args.render_only, teaser=args.teaser)
            print(self.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return 0
        if args.long_mode and args.long_mode != "step":
            parser.error("Use the channel runner for this long action")
        if args.long_mode == "step":
            res = self.run_long_step(
                ep_id=args.ep,
                dry_run=dry_run,
                render_only=bool(args.render_only),
                force=bool(args.force),
            )
            print(self.redact(json.dumps(redact_obj(res, self._secret_values()), indent=2, ensure_ascii=False)))
            return 0

        if args.catch_up:
            summary = self.run_catchup(
                target_date=args.date,
                slot=args.slot,
                dry_run=dry_run,
                render_only=args.render_only,
                force=args.force,
                include_future_today=args.include_future_today,
            )
        else:
            summary = self.run_slot(
                ep_id=args.ep,
                day=args.day,
                date=args.date,
                week=args.week,
                slot=args.slot,
                dry_run=dry_run,
                render_only=args.render_only,
                force=args.force,
                schedule_days=args.schedule_days,
                ig_schedule_mode=args.ig_schedule_mode,
            )
        print(self.redact(json.dumps(redact_obj(summary, self._secret_values()), indent=2, ensure_ascii=False)))
        return 0


def add_long_arguments(parser):
    group = parser.add_mutually_exclusive_group()
    for mode in ("step", "prep", "publish", "status"):
        group.add_argument("--long-" + mode, dest="long_mode", action="store_const", const=mode)
    parser.add_argument("--teaser", action="store_true", help="Also render a vertical Tiny Genius teaser")


def build_arg_parser(default_channel: str | None = None) -> argparse.ArgumentParser:
    """Build unified CLI argument parser for `BasePipelineRunner`."""
    parser = argparse.ArgumentParser(description="Multi-channel Shorts & Reels pipeline runner")
    parser.add_argument("--channel", type=str, default=default_channel, help="Channel slug under core/channels/<slug>/")
    parser.add_argument("--live", action="store_true", help="Execute live generation and uploads")
    parser.add_argument("--dry-run", action="store_true", help="Simulate pipeline without modifying files or uploading")
    parser.add_argument("--render-only", action="store_true", help="Render & verify MP4 locally without uploading")
    parser.add_argument("--catch-up", action="store_true", help="Process incomplete episodes scheduled <= target date")
    parser.add_argument("--slot", type=str, default="all", help="Slot filter (default: all)")
    parser.add_argument("--day", type=int, default=None, help="Target launch day number")
    parser.add_argument("--date", type=str, default=None, help="Target scheduled date (YYYY-MM-DD)")
    parser.add_argument("--week", type=int, default=None, help="Target week number")
    parser.add_argument("--ep", type=int, default=None, help="Target specific episode_id")
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "Force regenerate MP4 & overwrite Cloudinary cache. With --ep <id> it also clears "
            "`attempts`/`last_error`/`quarantined` (episodes quarantined after 3 failed attempts)"
        ),
    )
    parser.add_argument("--preflight", action="store_true", help="Run isolated channel preflight checks")
    parser.add_argument("--auth-check", action="store_true", help="Verify N-way env isolation & live channel locks")
    parser.add_argument("--status", action="store_true", help="Print catalog status summary")
    parser.add_argument("--sync-playlists", action="store_true", help="Sync YouTube playlists from channel catalog")
    parser.add_argument("--sync-insights", action="store_true", help="Run creative plugin insights sync")
    parser.add_argument("--sunday-analytics", action="store_true", help="Run weekly Sunday analytics report (insights + engagement + slot recs)")
    parser.add_argument("--prepare-script-batch", action="store_true", help="Pre-script up to --batch-size upcoming pending episodes")
    parser.add_argument("--sync-scripts", action="store_true", help="Sync/rebuild channel scripts.json from episode state")
    parser.add_argument("--batch-size", type=int, default=None, help="Max upcoming pending episodes to pre-script (default from channel.yaml)")
    parser.add_argument("--trend-daily", action="store_true", help="Inject live daily trend concept into 1 upcoming pending episode")
    parser.add_argument("--sync-engagement", action="store_true", help="Collect comments, tags, IG DM counts, and FB page insights")
    parser.add_argument("--reply-comments", action="store_true", help="Safely auto-reply to up to 3 unanswered YouTube comments")
    parser.add_argument("--refresh-low-views", action="store_true", help="Preview/refresh low-view YouTube Shorts titles (<=25 views, >=48h)")
    parser.add_argument("--min-gap-minutes", type=int, default=None, help="Override upload-speed pacing gap in minutes")
    parser.add_argument("--schedule-days", type=int, default=None, help="Batch pre-schedule N days ahead")
    parser.add_argument("--ig-schedule-mode", choices=["queue", "publish_now", "skip"], default="queue")
    parser.add_argument("--include-future-today", action="store_true", help="Include later-today slots in --catch-up")
    add_long_arguments(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint resolving `--channel` via `ChannelRegistry` and running its plugin."""
    parser = build_arg_parser()
    args, _ = parser.parse_known_args(argv)
    if not args.channel:
        parser.error("--channel <slug> is required")
    registry = ChannelRegistry.load_all()
    cfg = ChannelRegistry.load(args.channel)
    plugin_cls = _resolve_plugin_class(cfg.creative_plugin)
    plugin = plugin_cls(cfg)
    lock = ChannelLockValidator(cfg, registry)
    runner = BasePipelineRunner(cfg, plugin, lock=lock, registry=registry)
    return runner.run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
