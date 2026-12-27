from __future__ import annotations

import datetime as dt
import heapq
import json
from typing import Any

from core.publishing.platforms import (
    _TARGET_ALIASES,
)
from core.shared.util import (
    parse_iso_dt as _parse_iso_dt,
)


def restore_dispatch_times(cfg, episodes, today):
    """Undo only identifiable optimizer edits for fixed daily slots."""
    if not cfg.extra.get("daily_topics"):
        return []
    restored = []
    for ep in episodes:
        slot = ep.get("slot")
        if (slot not in cfg.slots or ep.get("status") not in ("pending", "generated")
                or (ep.get("scheduled_date") or "") < today
                or any(ep.get(k) for k in ("youtube_url", "instagram_url", "ig_media_id",
                                           "facebook_url", "upload_operations"))):
            continue
        target = cfg.slots[slot].time_ist
        current = ep.get("publish_time_ist")
        reason = ep.get("slot_time_adjusted_reason") or ""
        if (current and current != target and ep.get("slot_time_adjusted_from") == target
                and reason.startswith(f"Sunday SlotOptimizer shifted {slot} ")
                and reason.endswith(f" -> {current} IST")):
            ep["publish_time_ist"] = target
            for field in ("slot_time_adjusted_from", "slot_time_adjusted_at", "slot_time_adjusted_reason"):
                ep.pop(field, None)
            restored.append(ep["episode_id"])
    return restored


def sync_dispatch_times(runner, state):
    restored = restore_dispatch_times(runner.cfg, state.get("episodes", []), runner.now().date().isoformat())
    if restored:
        runner.save_episodes(state)
        print(f"Aligned {len(restored)} optimizer-shifted episodes with their daily timers.")


def _emit_dispatch_outcome(
    runner,
    *,
    mode: str,
    target_date: str,
    slot: str,
    selected: list[dict[str, Any]],
    processed: int,
    skipped_reason: str = "",
    persist_outcome: bool = True,
) -> dict[str, Any]:
    """Emit a sanitized single-line JSONL outcome record (zero secrets/URLs/prompts)."""
    selected_ids = [
        int(ep["episode_id"])
        for ep in selected
        if isinstance(ep, dict) and str(ep.get("episode_id") or "").isascii() and str(ep.get("episode_id") or "").isdecimal()
    ]
    platforms = {
        "youtube": any(bool(ep.get("youtube_url")) for ep in selected if isinstance(ep, dict)),
        "instagram": any(
            bool(ep.get("instagram_url") or ep.get("ig_media_id"))
            for ep in selected
            if isinstance(ep, dict)
        ),
        "facebook": any(
            bool(ep.get("facebook_url") or ep.get("fb_video_id") or ep.get("fb_post_id"))
            for ep in selected
            if isinstance(ep, dict)
        ),
    }
    record = {
        "event": "pipeline_outcome",
        "channel": runner.cfg.slug,
        "mode": str(mode),
        "target_date": str(target_date),
        "slot": str(slot or "all"),
        "matched": len(selected),
        "processed": int(processed),
        "selected_ids": selected_ids,
        "skipped_reason": str(skipped_reason or ""),
        "platforms": platforms,
    }
    print(json.dumps(record, sort_keys=True, separators=(",", ":")))
    if persist_outcome:
        try:
            from core.pipeline.execution import write_dispatch_outcome

            write_dispatch_outcome(record)
        except OSError:
            pass
    return record


class SchedulingMixin:
    def _short_priority(self, ep, launch_start, cutoff):
        """Finish today's playable primary slots first, then other ready work."""
        date = self._episode_scheduled_date(ep, launch_start)
        slot = ep.get("slot") or ""
        rendered = ep.get("status") in ("generated", "scheduled")
        ready = rendered or self._has_curated_script(ep)
        # An unfinished serial chapter owns the devotional slot even after midnight.
        serial_due = (bool((ep.get("topic_reference") or {}).get("chapter"))
                      and date < cutoff and slot in self.cfg.slots
                      and self._slot_publish_datetime(cutoff, slot) <= self.now() + dt.timedelta(minutes=20))
        return (
            not ready,
            not (serial_due or (date == cutoff and slot in self.cfg.slots)),
            not rendered,
            self._slot_publish_datetime(date, slot, ep),
            -float((ep.get("creator") or {}).get("score") or 0),
            int(ep.get("episode_id") or 0),
        )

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

    def _short_gap_minutes(self, ep, now):
        gap = self._effective_min_gap_minutes()
        # A delayed morning receipt must not consume the next scheduled slot.
        if (self._min_gap_override is None and self.cfg.extra.get("daily_topics")
                and ep.get("scheduled_date") == now.date().isoformat()
                and ep.get("slot") in self.cfg.slots):
            due = self._slot_publish_datetime(ep["scheduled_date"], ep["slot"], ep)
            late = dt.timedelta(minutes=55)
            if due <= now - late:
                return min(gap, 15)
            state = getattr(self, "_state_ref", None)
            last = getattr(self, "_last_upload_at", None)
            if due <= now and isinstance(state, dict) and isinstance(last, dt.datetime):
                for prev in state.get("episodes", []):
                    if (prev.get("episode_id") != self._last_upload_ep_id
                            or not prev.get("youtube_url")
                            or prev.get("scheduled_date") != ep["scheduled_date"]
                            or prev.get("slot") not in self.cfg.slots
                            or prev["slot"] == ep["slot"]):
                        continue
                    prior = self._slot_publish_datetime(prev["scheduled_date"], prev["slot"], prev)
                    if prior + dt.timedelta(minutes=gap) <= due and prior + late <= last <= now:
                        return min(gap, 15)
        if (self._min_gap_override is None and (self.cfg.extra.get("daily_topics") or self.cfg.extra.get("script_creator"))
                and ep.get("scheduled_date") == now.date().isoformat()
                and ep.get("slot") in self.cfg.slots and now.hour >= 21
                and self._slot_publish_datetime(ep["scheduled_date"], ep["slot"], ep) <= now):
            return min(gap, 15)
        return gap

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
        youtube_receipts = set()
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
            timestamp = ep.get("last_uploaded_at")
            if "yt" in self._effective_targets(ep):
                url = ep.get("youtube_url")
                if not url or url in youtube_receipts:
                    continue
                timestamp = ep.get("youtube_scheduled_at") or ep.get("youtube_uploaded_at") or timestamp
            else:
                url = None
            ts = _parse_iso_dt(timestamp)
            if ts is not None:
                if ts.astimezone(tz).date() != target_day:
                    continue
            elif ep_sched != target_iso:
                continue
            if url:
                youtube_receipts.add(url)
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
        self._sync_episode_edits(state, dry_run=dry_run)
        episodes = state.get("episodes") or []
        if not dry_run and not render_only:
            sync_dispatch_times(self, state)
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

        from core.scripts.due_check import needs_crosspost

        recovery_only = not force and remaining_daily == 0
        if recovery_only:
            # Limit selection itself, not just the early-exit check. No fresh
            # episode or script may take a slot reserved for platform recovery.
            episodes = [ep for ep in episodes if isinstance(ep, dict)
                        and ep.get("status") != "uploaded" and not ep.get("quarantined")
                        and (slot == "all" or ep.get("slot") == slot)
                        and needs_crosspost(ep, self._effective_targets(ep))]
        if recovery_only and not episodes:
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
            _emit_dispatch_outcome(
                self,
                mode="catch_up",
                target_date=cutoff,
                slot=slot,
                selected=[],
                processed=0,
                skipped_reason="daily_quota_reached",
                persist_outcome=not dry_run,
            )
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

        if slot in self.cfg.slots and not force and not render_only:
            from core.ci.publication_status import slot_already_delivered

            if slot_already_delivered(episodes, resolved_date, slot):
                _emit_dispatch_outcome(
                    self,
                    mode="catch_up",
                    target_date=cutoff,
                    slot=slot,
                    selected=[],
                    processed=0,
                    skipped_reason="slot_already_delivered",
                    persist_outcome=not dry_run,
                )
                return {
                    "channel": self.cfg.slug,
                    "mode": "catch_up",
                    "target_date": cutoff,
                    "matched": 0,
                    "processed": 0,
                    "modified": False,
                    "skipped_reason": "slot_already_delivered",
                }

        failed_slots = []
        if (not recovery_only and not dry_run and not force and not render_only and self.cfg.extra.get("daily_topics")
                and cutoff == self.now().date().isoformat()):
            from core.recovery.episodes import restore_visual_retry
            from core.topics import prepare
            if restore_visual_retry(self.cfg, episodes, slot, resolved_date, launch_start):
                self.save_episodes(state)
            failed_slots = prepare(self, state, live=True, slot=slot, due=None if include_future_today else horizon)
            episodes = state["episodes"]

        selected: list[dict[str, Any]] = []
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            if ep.get("slot") == "bonus_2300":
                continue
            if self._episode_scheduled_date(ep, launch_start) > cutoff:
                continue
            if ep.get("status") == "uploaded" and not force:
                continue
            if not force and (ep.get("quarantined") or self._is_quota_blocked(ep)):
                continue
            if (self.cfg.extra.get("daily_topics") and ep.get("status") == "pending"
                    and not self._has_curated_script(ep)
                    and not (ep.get("storage_video_url") and ep.get("visual_verified") and ep.get("youtube_url"))):
                continue
            ep_slot = str(ep.get("slot") or "")
            pub_dt = self._slot_publish_datetime(self._episode_scheduled_date(ep, launch_start), ep_slot, ep)
            if slot != "all" and ep_slot != slot:
                continue
            if not include_future_today and pub_dt > horizon:
                continue
            selected.append(ep)

        if failed_slots and not selected:
            raise RuntimeError("No ready Short for unfilled slots: " + ", ".join(failed_slots))
        total_due = len(selected)
        if not force and selected:
            raw_cap = self.cfg.extra.get("max_catchup_per_run", 1)
            max_per_run = max(1, int(raw_cap if raw_cap is not None else 1))
            cap = max_per_run if recovery_only or remaining_daily is None else min(remaining_daily, max_per_run)
            selected = heapq.nsmallest(cap, selected, key=lambda e: self._short_priority(e, launch_start, cutoff))
            if total_due > cap:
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
                state["episodes"],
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

        skipped_reason = "" if selected else "no_matching_episode"
        _emit_dispatch_outcome(
            self,
            mode="catch_up",
            target_date=cutoff,
            slot=slot,
            selected=selected,
            processed=processed,
            skipped_reason=skipped_reason,
            persist_outcome=not dry_run,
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
            **({"skipped_reason": skipped_reason} if skipped_reason else {}),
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
        self._sync_episode_edits(state, dry_run=dry_run)
        episodes = state.get("episodes") or []
        if not dry_run and not render_only:
            sync_dispatch_times(self, state)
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
            direct_topics = (not dry_run and not force and not render_only and self.cfg.extra.get("daily_topics")
                             and target_date == self.now().date())
            if direct_topics:
                from core.topics import prepare
                prepare(self, state, live=True, slot=slot)
                episodes = state["episodes"]
            selected = [
                ep
                for ep in episodes
                if (
                    self._episode_scheduled_date(ep, launch_start) == t_iso
                    or (day is not None and int(ep.get("day") or 0) == target_day)
                )
                and (slot == "all" or ep.get("slot") == slot)
                and (not direct_topics or ep.get("status") != "pending" or self._has_curated_script(ep))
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

        out_mode = "schedule" if schedule_mode else "slot"
        skipped_reason = "" if selected else "no_matching_episode"
        _emit_dispatch_outcome(
            self,
            mode=out_mode,
            target_date=target_date.isoformat(),
            slot=slot,
            selected=selected,
            processed=processed,
            skipped_reason=skipped_reason,
            persist_outcome=not dry_run,
        )
        return {
            "channel": self.cfg.slug,
            "mode": out_mode,
            "target_date": target_date.isoformat(),
            "target_day": target_day,
            "matched": len(selected),
            "processed": processed,
            "modified": modified,
            **({"skipped_reason": skipped_reason} if skipped_reason else {}),
        }
