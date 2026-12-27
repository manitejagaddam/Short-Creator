from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from core.shared.quota_ledger import COST_TABLE, READ_MARGIN_UNITS
from core.shared.util import (
    parse_iso_dt as _parse_iso_dt,
)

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


def restore_visual_retry(cfg, episodes, slot, today, launch_start):
    """Recover a prepared Short moved to tomorrow by the old image failure path."""
    if cfg.slug != "tiny_genius" or slot not in cfg.slots:
        return False
    same_slot = [ep for ep in episodes if ep.get("slot") == slot]
    if any(ep.get("scheduled_date") == today.isoformat() for ep in same_slot):
        return False
    tomorrow = (today + dt.timedelta(days=1)).isoformat()
    matches = [
        ep for ep in same_slot
        if ep.get("scheduled_date") == tomorrow and ep.get("status") == "pending"
        and (ep.get("updated_at") or "")[:10] == today.isoformat()
        and (ep.get("postponed_reason") or "").startswith("Could not generate real AI/fetched image")
        and ep.get("script_override") and ep.get("publish_time_ist") == cfg.slots[slot].time_ist
        and not any(ep.get(k) for k in ("youtube_url", "instagram_url", "ig_media_id",
                                        "facebook_url", "upload_operations", "quarantined"))
    ]
    if len(matches) != 1:
        return False
    day = (today - launch_start).days + 1
    matches[0].update(scheduled_date=today.isoformat(), day=day, week=(day - 1) // 7 + 1)
    return True


class RecoveryMixin:
    def _postpone_episode(
        self,
        ep: dict[str, Any],
        reason: str,
        launch_start: dt.date,
        *,
        keep_status_if_generated: bool = False,
    ) -> bool:
        if (
            ep.get("status") in {"uploaded", "scheduled"}
            or ep.get("creator_locked")
            or any(
                ep.get(k)
                for k in ("youtube_url", "instagram_url", "ig_media_id", "facebook_url")
            )
        ):
            return False
        sched_date = self._episode_scheduled_date(ep, launch_start)
        sched_d = dt.date.fromisoformat(sched_date)
        today_d = self.now().date()
        base_d = max(today_d, sched_d)
        slot = str(ep.get("slot") or "")
        # A selected Short stays due for the next catch-up. Moving it to a
        # different date would also consume tomorrow's primary slot.
        selected = (ep.get("creator") or {}).get("selected") and not ep.get("creator_locked")
        is_daily_primary = False
        if not selected:
            is_daily_primary = bool(self.cfg.extra.get("daily_topics")) and slot in self.cfg.slots
            if is_daily_primary:
                if sched_d < today_d:
                    # Overdue daily-topics rows stay on their own date (backlog) so they
                    # never collide onto a future date's active primary slot.
                    selected = True
                elif sched_date == today_d.isoformat():
                    selected = self._has_curated_script(ep)
        candidate_d = sched_d if selected else base_d + dt.timedelta(days=1)
        if not selected and is_daily_primary:
            state_ref = getattr(self, "_state_ref", None)
            peers = state_ref.get("episodes", []) if isinstance(state_ref, dict) else []
            cand_iso = candidate_d.isoformat()
            ep_id_val = ep.get("episode_id")
            if any(
                isinstance(other, dict)
                and other is not ep
                and other.get("episode_id") != ep_id_val
                and str(other.get("slot") or "") == slot
                and str(other.get("scheduled_date") or "")[:10] == cand_iso
                for other in peers
            ):
                candidate_d = sched_d
        next_d = candidate_d
        ep["scheduled_date"] = next_d.isoformat()
        ep["day"] = (next_d - launch_start).days + 1
        ep["week"] = ((ep["day"] - 1) // 7) + 1
        if not keep_status_if_generated or ep.get("status") not in {"generated", "scheduled", "uploaded"}:
            ep["status"] = "pending"
        ep["postponed_reason"] = reason
        ep["updated_at"] = self.now().isoformat(timespec="seconds")
        ep_id = int(ep.get("episode_id") or 0)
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
        if ep.get("youtube_url"):
            return False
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
    def _checkpoint(self) -> None:
        """Persist state to disk right after a successful platform upload (crash safety)."""
        cb = self._checkpoint_cb
        if cb is None:
            return
        try:
            cb()
        except Exception as exc:
            raise RuntimeError("State checkpoint failed") from exc
