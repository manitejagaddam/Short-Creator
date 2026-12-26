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
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any

from core.auth import ChannelLockValidator
from core.config import REPO_ROOT, ChannelConfig, ChannelRegistry
from core.pipeline.execution import ExecutionMixin
from core.pipeline.orchestration import OrchestrationMixin
from core.pipeline.publishing import _TARGET_ALIASES as _TARGET_ALIASES
from core.pipeline.publishing import (
    _YT_COMMENT_INLINE_BLOAT_RE as _YT_COMMENT_INLINE_BLOAT_RE,
)
from core.pipeline.publishing import (
    _YT_COMMENT_PROMO_LINE_RE as _YT_COMMENT_PROMO_LINE_RE,
)
from core.pipeline.publishing import PublishingMixin
from core.pipeline.publishing import _extract_video_id as _extract_video_id
from core.pipeline.publishing import (
    _sanitize_yt_starter_comment as _sanitize_yt_starter_comment,
)
from core.pipeline.publishing import verify_video_specs as verify_video_specs
from core.pipeline.recovery import _TRANSIENT_ERROR_RE as _TRANSIENT_ERROR_RE
from core.pipeline.recovery import EVENT_FLUSH_BATCH as EVENT_FLUSH_BATCH
from core.pipeline.recovery import EVENT_FLUSH_TIME_CAP_SEC as EVENT_FLUSH_TIME_CAP_SEC
from core.pipeline.recovery import EVENTS_LOG_BACKUPS as EVENTS_LOG_BACKUPS
from core.pipeline.recovery import EVENTS_LOG_MAX_BYTES as EVENTS_LOG_MAX_BYTES
from core.pipeline.recovery import MAX_FAILED_ATTEMPTS as MAX_FAILED_ATTEMPTS
from core.pipeline.recovery import RecoveryMixin
from core.pipeline.scheduling import SchedulingMixin
from core.plugins.base import CreativePlugin
from core.scripts_store import (
    hydrate_episodes_from_scripts_file,
    sync_scripts_file,
)
from core.shared.quota_ledger import COST_TABLE, YouTubeQuotaLedger
from core.shared.util import SECRET_PATTERNS as _SECRET_PATTERNS
from core.shared.util import (
    atomic_write_json,
    redact_obj,
)
from core.shared.util import channel_now as _channel_now
from core.shared.util import parse_iso_dt as _parse_iso_dt
from core.shared.util import resolve_plugin_class as _util_resolve_plugin_class
from core.storage import BaseSupabaseStore, ChannelSupabaseStore
from core.uploaders import MetaChannelUploader, YouTubeChannelUploader


def _resolve_plugin_class(plugin_name: str) -> type[CreativePlugin]:
    """Dynamically load a `CreativePlugin` subclass via `core.plugins`."""
    return _util_resolve_plugin_class(plugin_name)


class BasePipelineRunner(
    SchedulingMixin,
    RecoveryMixin,
    PublishingMixin,
    ExecutionMixin,
    OrchestrationMixin,
):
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
        """Adapter for helpers (e.g. Episode sync) that take a `(level, message)` logger."""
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
            # Keep pending IDs in the private tracker across ephemeral runners.
            # Rebuild rows from the latest state so episode edits survive retries.
            pending = set(state.get("_pending_episode_sync", []))
            current_snaps: dict[int, str] = {}
            changed_episodes: list[dict[str, Any]] = []
            for item in episodes:
                if not isinstance(item, dict) or item.get("episode_id") is None:
                    continue
                eid = int(item["episode_id"])
                try:
                    snap = self._episode_snapshot(item)
                except (TypeError, ValueError, KeyError):
                    # Preserve upload receipts even if an episode field is malformed.
                    atomic_write_json(ep_file, state, indent=2, ensure_ascii=False)
                    raise
                current_snaps[eid] = snap
                if eid in pending or self._loaded_episode_snapshots.get(eid) != snap:
                    changed_episodes.append(item)
            if self.store is not None and changed_episodes:
                state["_pending_episode_sync"] = sorted({int(ep["episode_id"]) for ep in changed_episodes})
            atomic_write_json(ep_file, state, indent=2, ensure_ascii=False)
            self._last_tracker_write = write_token = object()
            sync_scripts_file(self.cfg, state)

        if sync_supabase and self.store is not None:
            try:
                if self.store.can_write():
                    cfg_sig = json.dumps(
                        {k: v for k, v in state.items() if k not in ("episodes", "_pending_episode_sync")},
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
                        with self._state_lock:
                            if self._last_tracker_write is write_token:
                                self._loaded_episode_snapshots = current_snaps
                                if state.pop("_pending_episode_sync", None):
                                    atomic_write_json(ep_file, state, indent=2, ensure_ascii=False)
                    else:
                        self._warn(
                            "Supabase episode sync incomplete for %d changed episode(s); will retry on next save.",
                            len(changed_episodes),
                        )
            except Exception as exc:
                self._warn("Supabase state sync failed (local JSON was saved): %s", exc)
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

        long_catalog = self.cfg.paths.data_dir / "long_episodes.json"
        if self.cfg.extra.get("long_episodes") is not False and (
            bool(self.cfg.extra.get("long_episodes"))
            or self.cfg.extra.get("long_max_images_per_day") is not None
            or long_catalog.is_file()
            or self.cfg.slug in {c.slug for c in ChannelRegistry.load_all()}
        ):
            from core.long_helpers import validate_long_catalog
            rec("Long episodes catalog", *validate_long_catalog(long_catalog))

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
            if not dry_run and args.long_mode != "status":
                from core.ci.dispatch import long_result
                long_result(res)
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
