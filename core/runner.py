"""Shared multi-channel pipeline runner (`BasePipelineRunner`).

Orchestrates episode state persistence, 9:16 video spec verification,
plugin-driven media generation & creative gates, Cloudinary cache lifecycle,
upload-speed pacing (`min_gap_minutes`), independent YouTube/Instagram/Facebook
uploads, and per-channel isolated Supabase syncing.
"""

from __future__ import annotations

import argparse
import datetime as dt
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
from core.plugins import resolve_plugin_class
from core.plugins.base import CreativePlugin

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

_TARGET_ALIASES: dict[str, str] = {
    "yt": "yt",
    "youtube": "yt",
    "ig": "ig",
    "instagram": "ig",
    "fb": "fb",
    "facebook": "fb",
}

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z_\-]{16,}"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"sb_secret_[0-9A-Za-z_\-]{12,}"), "[REDACTED_SUPABASE_SECRET]"),
    (re.compile(r"hf_[0-9A-Za-z]{16,}"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"EAA[0-9A-Za-z]{12,}"), "[REDACTED_META_TOKEN]"),
    (re.compile(r"cloudinary://[^\s\"']+"), "cloudinary://[REDACTED]"),
    (re.compile(r"(?i)(Bearer\s+)[0-9A-Za-z\._\-]{12,}"), r"\1[REDACTED]"),
)


def _channel_now(timezone_name: str) -> dt.datetime:
    tz_clean = (timezone_name or "Asia/Kolkata").strip() or "Asia/Kolkata"
    if ZoneInfo is not None:
        try:
            return dt.datetime.now(ZoneInfo(tz_clean))
        except Exception:
            pass
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))


def _parse_iso_dt(raw: str | None) -> dt.datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        norm = text.replace("Z", "+00:00")
        if re.search(r"[+-]\d{4}$", norm):
            norm = f"{norm[:-2]}:{norm[-2:]}"
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except Exception:
        return None


def verify_video_specs(
    video_path: Path | str,
    *,
    duration_range: tuple[float, float] = (10.0, 60.0),
) -> tuple[bool, str]:
    """Run ffprobe to verify 1080x1920 H.264+AAC and Shorts duration bounds."""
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

    if (w, h) != (1080, 1920):
        return False, f"Invalid resolution {w}x{h} (expected 1080x1920)"
    if vcodec not in {"h264", "avc1"}:
        return False, f"Invalid video codec {vcodec or 'unknown'} (expected h264)"
    if acodec != "aac":
        return False, f"Invalid audio codec {acodec or 'unknown'} (expected aac)"

    min_dur, max_dur = float(duration_range[0]), float(duration_range[1])
    if not (min_dur <= dur <= max_dur):
        return False, f"Duration {dur:.2f}s outside {min_dur:.1f}-{max_dur:.1f}s Shorts window"

    return True, f"Verified {vpath.name}: {w}x{h} {vcodec}+{acodec}, {dur:.2f}s"


def _extract_video_id(url: str | None) -> str:
    raw = str(url or "").strip()
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else ""


def _resolve_plugin_class(plugin_name: str) -> type[CreativePlugin]:
    """Dynamically load a `CreativePlugin` subclass via `core.plugins`."""
    return resolve_plugin_class(plugin_name)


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
        self._logger: logging.Logger | None = None

    def now(self) -> dt.datetime:
        """Return current timezone-aware datetime for this channel."""
        return _channel_now(self.cfg.timezone)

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
        """Close any open file logging handlers owned by this runner."""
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
            entry["details"] = json.loads(self.redact(json.dumps(details, ensure_ascii=False)))

        events_file = self.cfg.paths.logs_dir / f"{self.cfg.slug}_events.jsonl"
        with open(events_file, "a", encoding="utf-8") as fh:
            fh.write(self.redact(json.dumps(entry, ensure_ascii=False)) + "\n")

        if sync_store and self.store is not None:
            try:
                if self.store.can_write():
                    self.store.record_run(
                        event_type,
                        episode_id=episode_id,
                        slot=slot,
                        status=status,
                        details=entry.get("details"),
                        duration_sec=duration_sec,
                    )
            except Exception:
                pass
        return entry

    def verify_video_specs(self, video_path: Path | str) -> tuple[bool, str]:
        """Verify 1080x1920 H.264+AAC and duration bounds configured for this channel."""
        return verify_video_specs(video_path, duration_range=self.cfg.video_duration_range)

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
            ep_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = ep_file.with_suffix(ep_file.suffix + ".tmp")
            tmp_path.write_text(
                json.dumps(state, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            tmp_path.replace(ep_file)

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
                    self.store.upsert_config(state)
                    if changed_episodes:
                        self.store.upsert_episodes(changed_episodes)
                    self._loaded_episode_snapshots = current_snaps
            except Exception:
                pass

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
        if time_str:
            try:
                hh, mm = time_str.split(":", 1)
                return dt.datetime(d.year, d.month, d.day, int(hh), int(mm), 0, tzinfo=tz)
            except Exception:
                pass
        return dt.datetime(d.year, d.month, d.day, 9, 0, 0, tzinfo=tz)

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
            return configured & ep_set if configured else ep_set
        if isinstance(raw_ep, str) and raw_ep.strip():
            ep_set = {
                _TARGET_ALIASES.get(t.strip().lower(), t.strip().lower())
                for t in raw_ep.split(",")
                if t.strip()
            }
            return configured & ep_set if configured else ep_set
        return configured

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
                self.store.upsert_episodes([ep])
        except Exception:
            pass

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
            launch_start = dt.date.fromisoformat(self.cfg.launch_start_date)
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
                "facebook_url",
                "youtube_scheduled_at",
                "facebook_scheduled_at",
                "postponed_reason",
                "storage_video_url",
                "cloudinary_public_id",
                "visual_verified",
            ):
                ep.pop(stale_k, None)
            ep["status"] = "pending"
            status = "pending"
            existing_local = self.plugin.resolve_media_path(ep)
            if existing_local and existing_local.is_file():
                try:
                    existing_local.unlink()
                except OSError:
                    pass
            modified = True

        targets = self._effective_targets(ep)
        yt_enabled = "yt" in targets
        ig_enabled = "ig" in targets
        fb_enabled = "fb" in targets

        need_yt = yt_enabled and not bool(ep.get("youtube_url"))
        need_ig = ig_enabled and not bool(ep.get("instagram_url"))
        need_fb = fb_enabled and not bool(ep.get("facebook_url"))

        if not force and not render_only and status == "uploaded" and not (need_yt or need_ig or need_fb):
            print("  [skip] Already uploaded to all configured targets.")
            return False

        video_path = self.plugin.resolve_media_path(ep) or self._default_local_video_target(ep)

        if dry_run:
            meta = self.plugin.build_metadata(ep, None)
            yt_rep = self.yt.check_youtube_config(verify_live=False) if yt_enabled else {"ready_to_upload": False, "errors": ["disabled"]}
            ig_rep = self.meta.check_instagram_config(verify_live=False) if ig_enabled else {"ready_to_upload": False, "errors": ["disabled"]}
            fb_rep = self.meta.check_facebook_config(verify_live=False) if fb_enabled else {"ready_to_upload": False, "errors": ["disabled"]}
            if video_path.is_file():
                spec_ok, spec_msg = self.verify_video_specs(video_path)
                print(f"  [dry-run] Video verify: {spec_msg} (ok={spec_ok})")
            else:
                print(f"  [dry-run] Would generate via plugin '{self.cfg.creative_plugin}' -> {video_path}")
            print(f"  [dry-run] YT title: {meta.get('youtube_title', title)}")
            print(f"  [dry-run] Targets={sorted(targets)} | YT={yt_rep.get('ready_to_upload')} IG={ig_rep.get('ready_to_upload')} FB={fb_rep.get('ready_to_upload')}")
            self.log_event(
                "episode.dry_run",
                episode_id=ep_id,
                slot=slot,
                status="dry_run",
                details={"targets": sorted(targets), "youtube_title": meta.get("youtube_title")},
                sync_store=False,
            )
            return False

        has_cld_url = "res.cloudinary.com" in str(ep.get("storage_video_url") or "")
        need_local_mp4 = force or status == "pending" or render_only or need_yt or need_fb or not has_cld_url

        if not force and status in {"generated", "scheduled"} and not video_path.is_file() and ep.get("storage_video_url") and need_local_mp4:
            try:
                dl = requests.get(str(ep["storage_video_url"]), timeout=120)
                if dl.ok and len(dl.content) > 100_000:
                    video_path.parent.mkdir(parents=True, exist_ok=True)
                    video_path.write_bytes(dl.content)
                    print(f"  [cloud-cache] Downloaded MP4 -> {video_path.name}")
            except Exception as exc:
                logger.warning("Failed downloading cached MP4 for Ep %s: %s", ep_id, exc)

        creative_ctx: dict[str, Any] = {}
        just_rendered = False
        if force or status == "pending" or (not video_path.is_file() and not has_cld_url):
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
                return modified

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
                return modified
            if not ep.get("visual_verified"):
                gate_ok, gate_msg = self.plugin.verify_creative_gates(ep, creative_ctx)
                if not gate_ok:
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
                except Exception:
                    pass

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
        yt_title = str(ep.get("youtube_title") or meta.get("youtube_title") or title).strip()
        yt_desc = str(ep.get("youtube_description") or meta.get("youtube_description") or "").strip()
        yt_tags = (
            [str(t).strip() for t in ep["youtube_tags"] if str(t).strip()]
            if isinstance(ep.get("youtube_tags"), list) and ep["youtube_tags"]
            else list(meta.get("youtube_tags") or [])
        )
        ig_caption = str(ep.get("instagram_caption") or meta.get("instagram_caption") or yt_title).strip()
        fb_caption = str(meta.get("facebook_caption") or ig_caption).strip()
        comment_cta = str(ep.get("comment_cta") or meta.get("comment_cta") or "").strip() or None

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
            except Exception:
                caption_info = None

        seed_meta_comments = bool(self.cfg.extra.get("seed_meta_comments", True)) and not is_future_publish

        uploaded_any_now = False

        if need_yt:
            yt_rep = self.yt.check_youtube_config(verify_live=True)
            if yt_rep.get("ready_to_upload") and not yt_rep.get("collision_blocked"):
                try:
                    yt_res = self.yt.upload_short(
                        video_path=video_path,
                        title=yt_title,
                        description=yt_desc,
                        tags=yt_tags,
                        thumbnail_path=cover_path if use_yt_cover else None,
                        publish_at=yt_publish_at,
                        made_for_kids=ep.get("made_for_kids", self.cfg.made_for_kids),
                        comment_text=self.plugin.build_starter_comment(ep, meta, "youtube") or comment_cta,
                        logger=logger,
                    )
                    ep["youtube_url"] = yt_res["url"]
                    if yt_publish_at:
                        ep["youtube_scheduled_at"] = yt_publish_at
                    ep["updated_at"] = self.now().isoformat(timespec="seconds")
                    modified = True
                    uploaded_any_now = True
                    vid = yt_res.get("video_id") or _extract_video_id(yt_res.get("url"))
                    try:
                        if vid:
                            pl_id = self.yt.ensure_playlist_and_add(ep, video_id=vid)
                            if pl_id:
                                ep["youtube_playlist_id"] = pl_id
                    except Exception as pl_exc:
                        logger.warning("Playlist assignment skipped for Ep %s: %s", ep_id, pl_exc)
                    if vid and caption_info is not None:
                        try:
                            cap_path, cap_lang, cap_name = caption_info
                            self.yt.upload_caption(vid, cap_path, language=cap_lang, name=cap_name, logger=logger)
                        except Exception as cap_exc:
                            logger.warning("Caption upload skipped for Ep %s: %s", ep_id, cap_exc)
                    self.log_event(
                        "youtube.upload",
                        episode_id=ep_id,
                        slot=slot,
                        status="ok",
                        details={"url": yt_res["url"], "publish_at": yt_publish_at},
                    )
                    print(f"  [youtube] Uploaded: {yt_res['url']}")
                except Exception as exc:
                    logger.error("YouTube upload failed for Ep %s: %s", ep_id, exc)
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
                        ep["instagram_url"] = ig_res["url"]
                        ep["updated_at"] = self.now().isoformat(timespec="seconds")
                        modified = True
                        uploaded_any_now = True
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
                            details={"url": ig_res["url"]},
                        )
                        print(f"  [instagram] Uploaded: {ig_res['url']}")
                    except Exception as exc:
                        logger.error("Instagram upload failed for Ep %s: %s", ep_id, exc)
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
                    ep["updated_at"] = self.now().isoformat(timespec="seconds")
                    modified = True
                    uploaded_any_now = True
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
        has_ig = bool(ep.get("instagram_url"))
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
            if ep.get("postponed_reason") != note:
                ep["postponed_reason"] = note
                ep["updated_at"] = self.now().isoformat(timespec="seconds")
                modified = True

        if modified:
            self._sync_episode_to_store(ep)

        return modified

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
        episodes = state.get("episodes") or []
        launch_start = self._launch_start_date(state)
        resolved_date, _ = self._resolve_target_date(state, explicit_date=target_date)
        cutoff = resolved_date.isoformat()
        horizon = self.now() + dt.timedelta(minutes=20)

        selected: list[dict[str, Any]] = []
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            if self._episode_scheduled_date(ep, launch_start) > cutoff:
                continue
            if ep.get("status") == "uploaded" and not force:
                continue
            ep_slot = str(ep.get("slot") or "")
            pub_dt = self._slot_publish_datetime(self._episode_scheduled_date(ep, launch_start), ep_slot, ep)
            if slot != "all" and ep_slot != slot and pub_dt > horizon:
                continue
            if not include_future_today and pub_dt > horizon:
                continue
            selected.append(ep)

        if selected:
            self._seed_last_upload_from_episodes(
                episodes,
                int(selected[0].get("episode_id") or -1),
                state=state,
            )

        processed = 0
        modified = False
        for ep in selected:
            processed += 1
            if self.process_episode(
                ep,
                dry_run=dry_run,
                render_only=render_only,
                force=force,
                schedule_mode=False,
            ):
                modified = True

        if modified and not dry_run:
            self.save_episodes(state)

        return {
            "channel": self.cfg.slug,
            "mode": "catch_up",
            "target_date": cutoff,
            "matched": len(selected),
            "processed": processed,
            "modified": modified,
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
                if start_iso <= self._episode_scheduled_date(ep, launch_start) <= end_iso
                and ep.get("status") != "uploaded"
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

        processed = 0
        modified = False
        for ep in selected:
            processed += 1
            if self.process_episode(
                ep,
                dry_run=dry_run,
                render_only=render_only,
                force=force,
                schedule_mode=schedule_mode,
                ig_schedule_mode=ig_schedule_mode,
            ):
                modified = True

        if modified and not dry_run:
            self.save_episodes(state)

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

    @staticmethod
    def _has_curated_script(ep: dict[str, Any]) -> bool:
        return bool(ep.get("script_override")) or bool(ep.get("story_override"))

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
        if not callable(prepare_fn):
            return {
                "channel": self.cfg.slug,
                "mode": "prepare_script_batch",
                "ok": False,
                "skipped": True,
                "reason": "plugin_missing_prepare_episode_script",
                "dry_run": dry_run,
            }

        state = self.load_episodes()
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
            }

        generated_ids: list[Any] = []
        modified = False
        for ep in candidates:
            ok = bool(prepare_fn(ep))
            ep["status"] = "pending"
            if ok:
                ep["updated_at"] = self.now().isoformat(timespec="seconds")
                generated_ids.append(ep.get("episode_id"))
                modified = True

        if modified:
            self.save_episodes(state, sync_supabase=True)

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
        episodes: list[dict[str, Any]] = state.get("episodes") or []
        orig_statuses = {
            int(ep["episode_id"]): str(ep.get("status") or "pending").strip().lower()
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_id") is not None
        }

        work_episodes = [dict(ep) for ep in episodes if isinstance(ep, dict)]
        res = trend_fn(work_episodes, dry_run=dry_run)

        updated_ep: dict[str, Any] | None = None
        if isinstance(res, dict):
            if isinstance(res.get("episode"), dict):
                updated_ep = res["episode"]
            elif isinstance(res.get("updated_episode"), dict):
                updated_ep = res["updated_episode"]
            elif res.get("episode_id") is not None and any(
                k in res for k in ("title", "story_override", "script_override", "trend_topic", "hook", "hook_line")
            ):
                updated_ep = res
            elif res.get("episode_id") is not None:
                target_id = int(res["episode_id"])
                updated_ep = next(
                    (
                        ep
                        for ep in work_episodes
                        if ep.get("episode_id") is not None and int(ep["episode_id"]) == target_id
                    ),
                    None,
                )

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
                            merged = dict(orig_ep)
                            merged.update(updated_ep)
                            merged["status"] = "pending"
                            merged["updated_at"] = self.now().isoformat(timespec="seconds")
                            episodes[idx] = merged
                            saved = True
                            break
                    if saved:
                        self.save_episodes(state, sync_supabase=True)

        self.log_event(
            "trend.daily_prepared",
            episode_id=target_ep_id,
            slot=target_slot,
            status="blocked" if blocked_reason else ("dry_run" if dry_run else ("ok" if saved else "skipped")),
            details={
                "blocked_reason": blocked_reason,
                "saved": saved,
                "trend_topic": (updated_ep or {}).get("trend_topic") if isinstance(updated_ep, dict) else None,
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

    def run_cli(self, argv: list[str] | None = None) -> int:
        """Parse standard runner CLI flags and execute the requested operation."""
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
            self.save_episodes(state)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        if args.sync_insights:
            res = self.plugin.sync_insights(verify_live=not args.dry_run)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        if args.sunday_analytics:
            res = self.run_sunday_analytics(dry_run=bool(args.dry_run))
            print(self.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return 0

        if args.prepare_script_batch:
            default_batch = int(self.cfg.extra.get("script_batch_size", 2) or 2)
            batch_sz = args.batch_size if args.batch_size is not None else default_batch
            res = self.prepare_script_batch(batch_size=batch_sz, dry_run=bool(args.dry_run))
            print(self.redact(json.dumps(res, indent=2, ensure_ascii=False)))
            return 0

        if args.trend_daily:
            res = self.run_trend_daily(dry_run=bool(args.dry_run))
            print(self.redact(json.dumps(res, indent=2, ensure_ascii=False)))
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
            print(json.dumps(res, indent=2, ensure_ascii=False))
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
            print(self.redact(json.dumps(res, indent=2, ensure_ascii=False)))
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
                self.save_episodes(state)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0

        if args.dry_run:
            dry_run = True
        elif args.live or args.render_only:
            dry_run = False
        else:
            dry_run = self.cfg.setting("DRY_RUN", "true").lower() in {"1", "true", "yes"}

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
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0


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
    parser.add_argument("--force", action="store_true", help="Force regenerate MP4 & overwrite Cloudinary cache")
    parser.add_argument("--preflight", action="store_true", help="Run isolated channel preflight checks")
    parser.add_argument("--auth-check", action="store_true", help="Verify N-way env isolation & live channel locks")
    parser.add_argument("--status", action="store_true", help="Print catalog status summary")
    parser.add_argument("--sync-playlists", action="store_true", help="Sync YouTube playlists from channel catalog")
    parser.add_argument("--sync-insights", action="store_true", help="Run creative plugin insights sync")
    parser.add_argument("--sunday-analytics", action="store_true", help="Run weekly Sunday analytics report (insights + engagement + slot recs)")
    parser.add_argument("--prepare-script-batch", action="store_true", help="Pre-script up to --batch-size upcoming pending episodes")
    parser.add_argument("--batch-size", type=int, default=None, help="Max upcoming pending episodes to pre-script (default from channel.yaml)")
    parser.add_argument("--trend-daily", action="store_true", help="Inject live daily trend concept into 1 upcoming pending episode")
    parser.add_argument("--sync-engagement", action="store_true", help="Collect comments, tags, IG DM counts, and FB page insights")
    parser.add_argument("--reply-comments", action="store_true", help="Safely auto-reply to up to 3 unanswered YouTube comments")
    parser.add_argument("--refresh-low-views", action="store_true", help="Preview/refresh low-view YouTube Shorts titles (<=25 views, >=48h)")
    parser.add_argument("--min-gap-minutes", type=int, default=None, help="Override upload-speed pacing gap in minutes")
    parser.add_argument("--schedule-days", type=int, default=None, help="Batch pre-schedule N days ahead")
    parser.add_argument("--ig-schedule-mode", choices=["queue", "publish_now", "skip"], default="queue")
    parser.add_argument("--include-future-today", action="store_true", help="Include later-today slots in --catch-up")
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
