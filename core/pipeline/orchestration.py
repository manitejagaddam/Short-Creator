from __future__ import annotations

import copy
import inspect
from typing import Any

from core.scripts_store import (
    has_prepared_script,
    sync_scripts_file,
)
from core.pipeline.episode_sync import readback_episode_edits


class OrchestrationMixin:
    def _sync_episode_edits(self, state: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
        """Merge Supabase edits for not-yet-uploaded episodes into `state` (best-effort)."""
        if dry_run:
            return {"ok": True, "skipped": True, "reason": "dry_run", "merged": {}}
        try:
            res = readback_episode_edits(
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
            self._warn("Episode sync failed (continuing with local state): %s", exc)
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
    def _has_curated_script(self, ep: dict[str, Any]) -> bool:
        return has_prepared_script(ep, self.cfg.creative_plugin)

    def run_sunday_analytics(self, dry_run: bool = False) -> dict[str, Any]:
        """Collect insights, engagement, SlotOptimizer recs, apply Sunday decisions, and write weekly_report."""
        from core.engagement import ChannelEngagementManager
        from core.shared.quota_ledger import COST_TABLE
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
        if not dry_run and engagement_summary.get("ok") is not False:
            list_units = int(engagement_summary.get("yt_list_calls") or 0) * COST_TABLE["list"]
            if list_units > 0:
                self.quota.record(list_units, "list")
            comment_replies = engagement_summary.get("comment_replies") or {}
            reply_calls = int(
                comment_replies["attempted_count"]
                if comment_replies.get("attempted_count") is not None
                else (comment_replies.get("replied_count") or 0)
            )
            if reply_calls > 0:
                self.quota.record(reply_calls * COST_TABLE["comment"], "comment")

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
        if not dry_run:
            updated_count = int(low_view_refreshes.get("updated_count") or 0)
            if updated_count > 0:
                self.quota.record(updated_count * COST_TABLE["video_update"], "video_update")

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
        self._sync_episode_edits(state, dry_run=dry_run)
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
