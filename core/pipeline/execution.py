from __future__ import annotations

import datetime as dt
import re
import time
from pathlib import Path
from typing import Any

import requests

from core.publishing.platforms import (
    _extract_video_id,
    _sanitize_yt_starter_comment,
)
from core.quota.youtube import COST_TABLE
from core.monitoring.events import episode_scope
from core.ci.artifact_retention import fingerprint, record_published_video
from core.shared.youtube_core import clip_title as _clip_yt_title

_SAFE_OUTCOME_CODE_RE = re.compile(r"^[a-z0-9_:-]{1,64}$")
_SAFE_OUTCOME_SLOT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SAFE_OUTCOME_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def write_dispatch_outcome(record: dict[str, Any], *, env: dict[str, str] | None = None) -> Path | None:
    """Atomically write a sanitized dispatch outcome sidecar (zero secrets/URLs/text)."""
    import json
    import os
    import uuid

    source = env if env is not None else os.environ
    explicit = (source.get("DISPATCH_OUTCOME_PATH") or "").strip()
    runner_temp = (source.get("RUNNER_TEMP") or "").strip()
    if explicit:
        dest = Path(explicit)
    elif runner_temp:
        dest = Path(runner_temp) / "dispatch_outcome.json"
    else:
        return None

    channel = str(record.get("channel") or "").strip()
    mode = str(record.get("mode") or "").strip()
    slot = str(record.get("slot") or "all").strip()
    target_date = str(record.get("target_date") or "").strip()
    skipped_reason = str(record.get("skipped_reason") or "").strip()
    raw_ids = record.get("selected_ids") if isinstance(record.get("selected_ids"), list) else []
    selected_ids: list[int] = []
    for item in raw_ids[:50]:
        if type(item) is int and item > 0 and item not in selected_ids:
            selected_ids.append(item)
    raw_platforms = record.get("platforms") if isinstance(record.get("platforms"), dict) else {}
    platforms = {
        name: bool(raw_platforms.get(name, False))
        for name in ("youtube", "instagram", "facebook")
    }
    safe_payload = {
        "event": "pipeline_outcome",
        "channel": channel if _SAFE_OUTCOME_CODE_RE.fullmatch(channel) else "",
        "mode": mode if _SAFE_OUTCOME_CODE_RE.fullmatch(mode) else "",
        "target_date": target_date if _SAFE_OUTCOME_DATE_RE.fullmatch(target_date) else "",
        "slot": slot if _SAFE_OUTCOME_SLOT_RE.fullmatch(slot) else "all",
        "matched": max(0, int(record.get("matched") or 0)),
        "processed": max(0, int(record.get("processed") or 0)),
        "selected_ids": selected_ids,
        "skipped_reason": skipped_reason if _SAFE_OUTCOME_CODE_RE.fullmatch(skipped_reason) else "",
        "platforms": platforms,
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(safe_payload, sort_keys=True, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dest


class ExecutionMixin:
    def _retire_relay(self, ep):
        """A failed cleanup can be retried without republishing the episode."""
        if self.cfg.slug == "tiny_genius":
            from core.ci.short_retention import ordinary_relay

            if not ordinary_relay(ep):
                return False
        try:
            if self.meta.delete_cloudinary_cache(ep):
                ep.pop("relay_cleanup_pending", None)
                ep.pop("relay_sha256", None)
                return True
        except Exception as exc:
            self._get_logger().warning("Relay cleanup pending for Ep %s (%s)", ep["episode_id"], type(exc).__name__)
        if self.cfg.slug == "tiny_genius":
            ep["relay_cleanup_pending"] = ep.get("storage_video_url")
        return False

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
                "youtube_uploaded_at",
                "instagram_url",
                "ig_media_id",
                "facebook_url",
                "youtube_scheduled_at",
                "facebook_scheduled_at",
                "postponed_reason",
                "storage_video_url",
                "series_cloudinary_url",
                "relay_cleanup_pending",
                "relay_sha256",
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
        verified_relay = has_cld_url and ep.get("visual_verified") and ep.get("cloudinary_public_id")
        if (not force and verified_relay and status == "pending"
                and (ep.get("youtube_url") or ep.get("ig_media_id") or ep.get("instagram_url"))):
            # A partial upload may have checkpointed before the final status transition.
            status = "generated"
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
                    # A downloaded relay is already durable. If a later step
                    # changes the file, the fingerprint no longer exempts it.
                    if self.cfg.slug == "tiny_genius" and ep.get("cloudinary_public_id"):
                        from urllib.parse import urlsplit

                        source = urlsplit(ep["storage_video_url"])
                        if (source.hostname == "res.cloudinary.com"
                                and source.path.endswith("/" + ep["cloudinary_public_id"] + ".mp4")):
                            record_published_video(video_path)
                    print(f"  [cloud-cache] Downloaded MP4 -> {video_path.name}")
                elif dl.status_code in (404, 410):
                    # Preserve existing platform receipts. Force would erase them
                    # and republish the Short to targets that already succeeded.
                    for key in ("storage_video_url", "cloudinary_public_id", "visual_verified"):
                        ep.pop(key, None)
                    modified = True
                    needs_render = True
                    self._warn("Ep %s cached MP4 expired (HTTP %s), rebuilding from the saved script", ep_id, dl.status_code)
                else:
                    logger.warning(
                        "Cached MP4 download for Ep %s not usable: HTTP %s, %d bytes, body=%r",
                        ep_id, dl.status_code, len(dl.content), dl.text[:120] if len(dl.content) < 2000 else "<binary>",
                    )
            except Exception as exc:
                logger.warning("Failed downloading cached MP4 for Ep %s: %s", ep_id, exc)
            if video_path.is_file():
                needs_render = False
            elif not needs_render:
                self._record_failure(ep, "Cached MP4 unavailable, retry download before publishing", count=False)
                return True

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
                for stale_k in ("storage_video_url", "cloudinary_public_id", "cloudinary_original", "visual_verified"):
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

        # Keep devotional sources even if an older relational row lost chapter metadata.
        series = bool((ep.get("topic_reference") or {}).get("chapter")
                      or ep.get("series_cloudinary_url")
                      or ep.get("series_key") == "devotional_stories")
        # Upload MP4 to Cloudinary cache before platform publishing
        if video_path.is_file():
            need_cld = force or "res.cloudinary.com" not in str(ep.get("storage_video_url") or "")
            if need_cld:
                try:
                    cld_url = self.meta.upload_cloudinary_cache(ep, video_path, overwrite=True)
                    if cld_url:
                        ep["storage_video_url"] = cld_url
                        if self.cfg.slug == "tiny_genius":
                            ep["relay_sha256"] = fingerprint(video_path)
                        modified = True
                        # A fresh relay already holds these exact bytes if publication
                        # is paced or a platform times out before final delivery.
                        if ep.get("cloudinary_public_id") and "res.cloudinary.com" in cld_url:
                            record_published_video(video_path)
                        print("  [cloudinary] Cached MP4")
                except Exception as exc:
                    logger.warning("Cloudinary cache upload skipped for Ep %s: %s", ep_id, exc)
            if not ep.get("storage_video_url") and self.store is not None:
                try:
                    if self.cfg.slug == "tiny_genius":
                        # Retry the same relay ID. A separate studio/<hash>
                        # upload would survive the episode's relay cleanup.
                        url = self.meta.upload_cloudinary_cache(ep, video_path, overwrite=True)
                        if url and ep.get("cloudinary_public_id"):
                            ep["storage_video_url"] = url
                            ep["relay_sha256"] = fingerprint(video_path)
                            modified = True
                            record_published_video(video_path)
                    elif self.store.sync_media(ep, video_path=video_path):
                        modified = True
                except Exception as exc:
                    logger.warning("Cloudinary media sync skipped for Ep %s: %s", ep_id, exc)

        if series and "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
            ep["series_cloudinary_url"] = ep["storage_video_url"]
            modified = True

        if just_rendered and ep.get("storage_video_url"):
            self._checkpoint()

        if render_only:
            if ep.get("cloudinary_public_id") and "res.cloudinary.com" in str(ep.get("storage_video_url") or "") and video_path.is_file():
                record_published_video(video_path)
            if modified:
                self._sync_episode_to_store(ep)
            print("  [render-only] Skipping uploads.")
            return modified

        # Upload-speed pacing check across episodes in this channel
        now_dt = self.now()
        gap_min = self._short_gap_minutes(ep, now_dt)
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

        from core.pipeline.upload_guard import guarded
        uploaded_any_now = False

        duplicate_title = False
        # Duplicate-upload guard: a previous run may have uploaded this video but lost state.
        if need_yt and not force and not yt_quota_block and not ep.get("upload_operations", {}).get("youtube"):
            dup = self._find_existing_youtube_upload(ep, _clip_yt_title(yt_title))
            if dup:
                duplicate_title = True
                ep["youtube_url"] = f"https://www.youtube.com/shorts/{dup['video_id']}"
                dup_pub_at = str(dup.get("published_at") or "").strip()
                if dup_pub_at:
                    ep["youtube_uploaded_at"] = dup_pub_at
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
                # Budget plan: the upload is required; every optional call must leave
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

                playlist_cost = COST_TABLE["playlist_insert"] + COST_TABLE["list"]
                if ep.get("dedicated_playlist"):
                    playlist_cost += COST_TABLE["playlist_create"] + COST_TABLE["list"]
                playlist_ok = _optional_ok("playlist", playlist_cost)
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
                    yt_res = guarded(self, ep, "youtube", self._checkpoint, self.yt.upload_short, force=force)(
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
                    if yt_res.get("thumbnail_attempted"):
                        self.quota.record(COST_TABLE["thumbnail"], "thumbnail")
                    if yt_res.get("comment_id"):
                        self.quota.record(COST_TABLE["comment"], "comment")
                    ep["youtube_url"] = yt_res["url"]
                    if yt_publish_at:
                        ep["youtube_scheduled_at"] = yt_publish_at
                    stamp_now = self.now()
                    ep["youtube_uploaded_at"] = stamp_now.isoformat(timespec="seconds")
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
                            if ep.get("dedicated_playlist"):
                                ep.pop("youtube_playlist_id", None)
                                ep["playlist_name"] = ep["dedicated_playlist"]
                            pl_id = self.yt.ensure_playlist_and_add(
                                ep,
                                video_id=vid,
                                on_quota=self.quota.record,
                            )
                            if pl_id:
                                ep["youtube_playlist_id"] = pl_id
                                if ep.get("dedicated_playlist"):
                                    ep["dedicated_playlist_synced"] = ep["youtube_url"]
                        except Exception as pl_exc:
                            logger.warning("Playlist assignment skipped for Ep %s: %s", ep_id, pl_exc)
                    elif vid:
                        print("  [youtube] Playlist assignment deferred (quota budget); run sync_playlists later.")
                    if vid and caption_info is not None and caption_ok:
                        try:
                            cap_path, cap_lang, cap_name = caption_info
                            cap_res = self.yt.upload_caption(vid, cap_path, language=cap_lang, name=cap_name, logger=logger)
                            if cap_res:
                                self.quota.record(COST_TABLE["caption"], "caption")
                            else:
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
                        ig_res = guarded(self, ep, "instagram", self._checkpoint, self.meta.upload_ig_reel, force=force)(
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
                    fb_res = guarded(self, ep, "facebook", self._checkpoint, self.meta.upload_fb_reel, force=force)(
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
            if series:
                if not ep.get("storage_video_url"):
                    logger.warning("Devotional source MP4 unavailable for compilation: %s", ep_id)
            elif (has_yt and has_ig and not is_future_publish and not duplicate_title
                  and ep.get("cloudinary_public_id")):
                # Ordinary Shorts need a relay only until both platform receipts exist.
                self._retire_relay(ep)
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

        # Skip the recovery archive for a delivered Short or a durable series
        # source. Never treat a duplicate-title match as proof of a fresh render.
        delivered = has_yt and has_ig and not is_future_publish and not missing_platforms and not duplicate_title
        retained = ep.get("series_cloudinary_url") if series else delivered
        if retained and video_path.is_file() and (not just_rendered or uploaded_any_now or series):
            try:
                record_published_video(video_path)
            except OSError as exc:
                logger.warning("Could not record artifact receipt for Ep %s: %s", ep_id, exc)

        return modified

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
            if not dry_run and not render_only and not force and self.cfg.slug == "tiny_genius":
                for previous in episodes:
                    pending_url = previous.get("relay_cleanup_pending")
                    if pending_url and pending_url == previous.get("storage_video_url"):
                        if self._retire_relay(previous):
                            modified = True
                            self.save_episodes(state)
                        break
            if not dry_run and not render_only:
                import os

                initial_ids = [
                    int(ep["episode_id"])
                    for ep in selected
                    if isinstance(ep, dict)
                    and str(ep.get("episode_id") or "").isascii()
                    and str(ep.get("episode_id") or "").isdecimal()
                    and int(ep["episode_id"]) > 0
                ]
                try:
                    write_dispatch_outcome(
                        {
                            "channel": self.cfg.slug,
                            "mode": "executing",
                            "target_date": (os.environ.get("TARGET_DATE") or "").strip(),
                            "slot": str(selected[0].get("slot") or "all") if len(selected) == 1 else "all",
                            "matched": len(selected),
                            "processed": 0,
                            "selected_ids": initial_ids,
                            "skipped_reason": "",
                            "platforms": {},
                        }
                    )
                except OSError:
                    pass
            for ep in selected:
                processed += 1
                try:
                    self._yt_reserve_units = self._yt_reserve_for_due(episodes, ep) if not dry_run else 0
                    with episode_scope(ep):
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
