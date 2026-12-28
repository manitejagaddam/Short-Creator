"""Resume Tiny Genius deep dives from Git checkpoints and isolated Supabase assets."""
import datetime as dt
import json
import os
import re

from core import long_helpers as lh
from core.monitoring.stages import episode_stage
from core.shared.llm_router import LLMClient
from core.shared.ai_quota import image_capacity, workload
from core.quota.youtube import COST_TABLE, READ_MARGIN_UNITS
from core.shared.util import atomic_write_json
from tinygenius import visual_fetcher as media
from tinygenius.generate_audio import synthesize_long_audio
from tinygenius.long_episode import (
    LongDraftDeferred,
    _draft_within_ttl,
    _reason_code_from_message,
    generate_long_episode,
    validate_story,
)
from tinygenius.long_renderer import render_long_episode
from tinygenius.metadata_builder import build_long_upload_metadata

YT_COST = COST_TABLE["upload"] + READ_MARGIN_UNITS + COST_TABLE["thumbnail"] + COST_TABLE["list"]
_PROTECTED_STATUSES = frozenset({"uploaded", "scheduled", "generated"})
_DRAFT_KEYS = ("acts", "draft_created_at", "last_stage", "reason_code", "draft_attempts", "draft_attempts_date")
_DRAFT_BLOB_KEYS = ("acts", "outline", "facts", "draft_created_at", "last_stage")
_MAX_COOLDOWN_RECORDS = 60
_MAX_DRAFT_ATTEMPTS = 3
_MAX_DRAFT_ATTEMPTS_PER_DAY = _MAX_DRAFT_ATTEMPTS


def _resolve_logical_date(runner):
    raw = (os.environ.get("TARGET_DATE") or os.environ.get("INPUT_DATE") or "").strip()
    if raw:
        try:
            from core.ci.publication_status import resolve_target_date

            return resolve_target_date(raw)
        except Exception:
            try:
                return dt.date.fromisoformat(raw[:10])
            except ValueError:
                pass
    return runner.now().date()


def _sanitize_topic_key(raw):
    text = re.sub(r"[^a-z0-9]+", " ", str(raw or "").lower()).strip()
    return text[:80] if text else "unknown"


def _sanitize_reason_code(raw):
    text = re.sub(r"[^a-z0-9_:]", "", str(raw or "").lower()).strip()
    return text[:48] if text else "generation_deferred"


def _active_cooldown_keys(state, target_date_iso):
    rows = state.get("deferred_topics")
    if not isinstance(rows, list):
        return []
    out = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("target_date") or "") != target_date_iso:
            continue
        key = _sanitize_topic_key(row.get("topic_key"))
        if key != "unknown" and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _record_deferred_topic(state, *, topic_key, target_date_iso, reason_code):
    safe_key = _sanitize_topic_key(topic_key)
    safe_reason = _sanitize_reason_code(reason_code)
    rows = state.get("deferred_topics")
    if not isinstance(rows, list):
        rows = []
    for row in rows:
        if (
            isinstance(row, dict)
            and str(row.get("topic_key") or "") == safe_key
            and str(row.get("target_date") or "") == target_date_iso
        ):
            row["reason_code"] = safe_reason
            row["attempts"] = int(row.get("attempts") or 0) + 1
            state["deferred_topics"] = rows[-_MAX_COOLDOWN_RECORDS:]
            return dict(row)
    entry = {
        "topic_key": safe_key,
        "target_date": target_date_iso,
        "reason_code": safe_reason,
        "attempts": 1,
    }
    rows.append(entry)
    state["deferred_topics"] = rows[-_MAX_COOLDOWN_RECORDS:]
    return dict(entry)


def budget(runner, shorts, ledger, *, today=None):
    """Preserve due Shorts, including generated backlog awaiting a YouTube slot."""
    today = today if today is not None else _resolve_logical_date(runner)
    generated = sum(e.get("status") == "generated" and not e.get("youtube_url")
                    and not e.get("quarantined")
                    and lh.is_active_slot(e, runner)
                    and lh._short_scheduled_date(e, runner) <= today.isoformat()
                    for e in shorts)
    drain = (dt.date(2026, 12, 17) <= today <= dt.date(2026, 12, 25)
             and runner._uploads_done_today(shorts) + generated > 3
             and not lh.regular_shorts_complete(runner, shorts))
    reserve = lh.estimate_unrendered_shorts_images(runner, default_scenes_per_ep=12)
    yt = lh.estimate_due_shorts_yt_units(runner)
    if drain:
        yt = max(yt, generated * runner._yt_upload_need_units())
    return dict(drain=drain, reserve=reserve, available=image_capacity(runner.cfg, ledger, reserve),
                yt_reserve=yt, yt_ok=runner.quota.can_upload() and runner.quota.can_spend(YT_COST, reserve=yt))


def initialize(ep, today, cap):
    total = len(ep["story_override"]["scenes"])
    free = []
    plan = lh.compute_prep_plan(total, cap, len(free))
    ep.update(scenes_total=total, broll_scenes=free, rendered_scene_ids=[], scenes_done=0,
              max_images_per_day=cap, prep_days_needed=plan["prep_days_needed"], prep_day_index=0,
              scheduled_date=(today + dt.timedelta(days=max(2, plan["prep_days_needed"]-1))).isoformat())


def png(folder, sid):
    return folder / f"scene_{sid:03}.png"


@episode_stage("long_art")
def prep_batch(ep, folder, ledger, store, limits, save):
    day = ledger.date_key()
    allowed, reason = lh.can_prep_today(ep, day)
    if not allowed:
        return reason
    batch = lh.next_scenes_batch(ep, limits["available"])
    if not batch:
        return "Cloudflare reserved for Shorts"
    done = {}
    try:
        for sid in batch:
            path = png(folder, sid)
            if not media.has_scene_visual_detail(path):
                if not ledger.reserve_image(label="tg_long", reserve_images=limits["reserve"]):
                    break
                sc = ep["story_override"]["scenes"][sid-1]
                if not media.generate_cloudflare_scene_image(ep, sc, path, aspect="16:9",
                                                             on_quota_exhausted=ledger.mark_exhausted):
                    break
                if not media.has_scene_visual_detail(path):
                    raise ValueError(f"Insufficient visual detail in scene {sid}")
            done[sid] = path
    finally:
        # Never lose successful scenes to an exception or the next ephemeral CI runner.
        urls = lh.upload_staged_pngs_to_supabase(store, ep["episode_id"], done)
        durable = lh.durable_scene_ids(store, done, urls)
        lh.record_prep_batch(ep, day, durable, len(done)*ledger.neurons_per_image, urls)
        save()
    if done and not durable:
        raise RuntimeError("Long artwork did not reach persistent storage")
    return "Batch checkpointed" if set(durable) == set(batch) else "Image generation deferred"


def collect_assets(ep, folder):
    assets, credits = {}, []
    for sc in ep["story_override"]["scenes"]:
        sid = sc["id"]
        path = png(folder, sid)
        if path.suffix == ".png" and not media.has_scene_visual_detail(path):
            raise ValueError(f"Missing landscape art for scene {sid}")
        assets[sid] = path
    ep["media_attributions"] = credits
    return assets


@episode_stage("long_publish")
def publish(runner, ep, folder, episodes, save):
    master, thumb = folder/"deep_dive.mp4", folder/"thumbnail.png"
    ok, reason = lh.verify_16x9_video(master, duration_range=(180, 360), allowed_resolutions=((1920,1080),))
    if not ok:
        raise ValueError(reason)
    gap, reason = lh.check_cross_channel_gap(runner, episodes, min_gap_minutes=0 if lh.manual_finish(ep) else None)
    if not gap:
        return reason
    if not runner.cfg.has_target("yt") or ep.get("youtube_url"):
        return "YouTube disabled or already uploaded"
    reserve = lh.estimate_due_shorts_yt_units(runner)
    if not runner.quota.can_spend(YT_COST, reserve=reserve):
        return "YouTube quota reserved for Shorts"
    meta = build_long_upload_metadata(ep)
    found = None if ep.get("upload_operations", {}).get("youtube") else runner._find_existing_youtube_upload(ep, meta["youtube_title"])
    if not found:
        from core.pipeline.upload_guard import guarded
        found = guarded(runner, ep, "youtube", save, runner.yt.upload_long_video, long=True)(video_path=master, title=meta["youtube_title"],
            description=meta["youtube_description"], tags=meta["youtube_tags"], default_tags=meta["youtube_tags"],
            thumbnail_path=thumb, made_for_kids=runner.cfg.made_for_kids, auto_comment=False, hashtag_suffix="")

    url = ("https://www.youtube.com/watch?v=" + found["video_id"]) if found.get("video_id") else found.get("url")
    if not url:
        raise ValueError("YouTube upload returned no video ID")
    ep.update(meta, youtube_url=url, status="uploaded", last_uploaded_at=runner.now().isoformat(),
              dedicated_playlist="Long Videos")
    save()
    if found.get("thumbnail_attempted"):
        runner.quota.record(COST_TABLE["thumbnail"], "thumbnail")
    try:
        lh.cleanup_supabase_staging(runner.store, ep)
    except Exception:
        print("::warning::Video published. Staging cleanup remains pending.")
        return "Uploaded"
    ep["staged_scenes_urls"] = {}
    save()
    return "Uploaded"


@workload("long")
def run_long_step(runner, *, ep_id=None, dry_run=True, render_only=False, force=False, mode="step", teaser=False):
    path = runner.cfg.paths.data_dir / "long_episodes.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    episodes = state["episodes"]
    today = _resolve_logical_date(runner)
    today_iso = today.isoformat()
    ep = next((e for e in episodes if e["episode_id"] == ep_id), None) if ep_id is not None else lh.next_long_job(
        episodes, today_iso)
    if mode == "status":
        return {"episodes": [{k: e.get(k) for k in ("episode_id", "status", "title", "scheduled_date",
                            "scenes_done", "scenes_total", "last_prep_utc_date")} for e in episodes]}
    if ep_id is not None and not ep:
        raise ValueError("Unknown long episode")
    if ep and (ep.get("youtube_url") or ep.get("status") in _PROTECTED_STATUSES):
        return {"status": ep.get("status"), "episode_id": ep.get("episode_id")}
    if mode == "publish" and (not ep or ep["status"] != "video_ready"):
        return {"deferred": "No video ready to publish"}
    shorts = runner.load_episodes()["episodes"]
    ledger = runner.plugin.get_cloudflare_ledger()
    limits = budget(runner, shorts, ledger, today=today)
    if dry_run:
        return dict(dry_run=True, action=mode, status=ep["status"] if ep else "new", **limits)
    cap = max(1, int(runner.cfg.extra.get("long_max_images_per_day", 12)))
    batch_size = len(lh.next_scenes_batch(ep, cap)) if (ep and ep.get("status") != "drafting") else cap
    if mode != "script" and limits["drain"] and (not limits["yt_ok"] or limits["available"] < batch_size):
        return {"deferred": "December Shorts backlog reserve", **limits}

    def _persist_ep(target_ep):
        target_ep["updated_at"] = runner.now().isoformat()
        atomic_write_json(path, state)
        if runner.store.can_write():
            runner.store.upsert_long_episodes([target_ep])

    if not ep or ep.get("status") == "drafting":
        if mode != "script" and not limits["available"]:
            return {"deferred": "No spare neurons"}
        resuming_draft = ep is not None and ep.get("status") == "drafting"
        if resuming_draft:
            if ep.get("quarantined") and not (force and ep_id):
                return {"deferred": "Quarantined"}
            if force and ep_id:
                ep["quarantined"] = False
                ep["draft_attempts"] = 0
                ep.pop("postponed_reason", None)
            else:
                total_attempts = int(ep.get("draft_attempts") or 0)
                draft_topic = (
                    (ep.get("topic_reference") or {}).get("title")
                    or ep.get("title")
                    or "unknown"
                )
                ttl_expired = bool(ep.get("draft_created_at")) and not _draft_within_ttl(ep, runner.now())
                if ttl_expired or total_attempts >= _MAX_DRAFT_ATTEMPTS:
                    quarantine_reason = "draft_ttl_expired" if ttl_expired else "draft_retry_cap"
                    _record_deferred_topic(
                        state,
                        topic_key=draft_topic,
                        target_date_iso=today_iso,
                        reason_code=quarantine_reason,
                    )
                    for k in _DRAFT_BLOB_KEYS:
                        ep.pop(k, None)
                    ep["reason_code"] = quarantine_reason
                    ep["quarantined"] = True
                    ep["postponed_reason"] = (
                        "Draft TTL expired after 48h; quarantined and rotated topic"
                        if ttl_expired
                        else f"Quarantined after {total_attempts} failed draft cycles; rotated topic"
                    )
                    _persist_ep(ep)
                    return {
                        "deferred": "draft_ttl_expired" if ttl_expired else "draft_daily_retry_cap",
                        "episode_id": ep["episode_id"],
                        "status": "drafting",
                        "quarantined": True,
                        "rotated": True,
                    }
            eid = ep["episode_id"]
            existing_idx = episodes.index(ep)
            other_longs = [e for e in episodes if e is not ep]
        else:
            eid = max((e["episode_id"] for e in episodes), default=0) + 1
            existing_idx = None
            other_longs = list(episodes)

        def _on_checkpoint(draft_doc):
            nonlocal ep, existing_idx
            saved_doc = dict(draft_doc)
            saved_doc["episode_id"] = eid
            saved_doc["status"] = "drafting"
            saved_doc.setdefault("scheduled_date", None)
            if ep is not None and ep.get("draft_attempts") is not None:
                saved_doc["draft_attempts"] = int(ep.get("draft_attempts") or 0)
            if ep is not None and ep.get("draft_attempts_date"):
                saved_doc["draft_attempts_date"] = ep["draft_attempts_date"]
            if existing_idx is None:
                episodes.append(saved_doc)
                existing_idx = len(episodes) - 1
            else:
                episodes[existing_idx] = saved_doc
            ep = saved_doc
            _persist_ep(ep)

        cooled_keys = _active_cooldown_keys(state, today_iso)
        try:
            client = LLMClient(runner.cfg.get_llm_config())
            for attempt in range(2):
                try:
                    generated = generate_long_episode(
                        client,
                        eid,
                        shorts,
                        other_longs,
                        day=today,
                        draft=ep if resuming_draft else None,
                        on_checkpoint=_on_checkpoint,
                        now=runner.now(),
                        excluded_topic_keys=cooled_keys,
                    )
                    break
                except LongDraftDeferred as deferred:
                    if (attempt or resuming_draft or deferred.has_verified_facts
                            or deferred.reason_code != "not_enough_sources"
                            or not deferred.topic_title
                            or os.getenv("LONG_RESEARCH_FALLBACK") != "1"):
                        raise
                    # Rotate only an unverified fresh topic, never a verified draft.
                    _record_deferred_topic(state, topic_key=deferred.topic_title,
                        target_date_iso=today_iso, reason_code=deferred.reason_code)
                    atomic_write_json(path, state)
                    cooled_keys = [*cooled_keys, deferred.topic_title]
        except Exception as exc:
            draft_doc = exc.draft if isinstance(exc, LongDraftDeferred) else None
            has_verified = bool(isinstance(exc, LongDraftDeferred) and exc.has_verified_facts and isinstance(draft_doc, dict))
            reason_code = (
                exc.reason_code
                if isinstance(exc, LongDraftDeferred)
                else _reason_code_from_message(str(exc))
            )
            topic_title = (
                (getattr(exc, "topic_title", "") if isinstance(exc, LongDraftDeferred) else "")
                or ((draft_doc or {}).get("topic_reference") or {}).get("title")
                or (draft_doc or {}).get("title")
                or ((ep or {}).get("topic_reference") or {}).get("title")
                or (ep or {}).get("title")
                or "unknown"
            )
            if has_verified:
                attempts_total = (int(ep.get("draft_attempts") or 0) + 1) if ep is not None else 1
                draft_doc = dict(draft_doc)
                draft_doc["episode_id"] = eid
                draft_doc["status"] = "drafting"
                draft_doc.setdefault("scheduled_date", None)
                draft_doc["draft_attempts_date"] = today_iso
                draft_doc["draft_attempts"] = attempts_total
                if attempts_total >= _MAX_DRAFT_ATTEMPTS:
                    _record_deferred_topic(
                        state,
                        topic_key=topic_title,
                        target_date_iso=today_iso,
                        reason_code=reason_code,
                    )
                    for k in _DRAFT_BLOB_KEYS:
                        draft_doc.pop(k, None)
                    draft_doc["reason_code"] = reason_code
                    draft_doc["quarantined"] = True
                    draft_doc["postponed_reason"] = (
                        f"Quarantined after {attempts_total} failed draft cycles ({reason_code}); rotated topic"
                    )
                if existing_idx is None:
                    episodes.append(draft_doc)
                    existing_idx = len(episodes) - 1
                else:
                    episodes[existing_idx] = draft_doc
                ep = draft_doc
                _persist_ep(ep)
            else:
                _record_deferred_topic(
                    state,
                    topic_key=topic_title,
                    target_date_iso=today_iso,
                    reason_code=reason_code,
                )
                atomic_write_json(path, state)
            raise

        for k in _DRAFT_KEYS:
            generated.pop(k, None)
        ep = generated
        initialize(ep, today, cap)
        ep["scheduled_date"] = lh.long_publish_date(other_longs, today, ep["prep_days_needed"])
        ep["tts_provider"] = runner.cfg.extra.get("tts_provider", "auto")
        ep["subtitle_style"] = runner.cfg.extra.get("long_subtitle_style", "telugu")
        if existing_idx is None:
            episodes.append(ep)
        else:
            episodes[existing_idx] = ep
    if ep.get("quarantined") and not (force and ep_id):
        return {"deferred": "Quarantined"}
    if force and ep_id:
        ep.update(quarantined=False, attempts=0)

    def save():
        _persist_ep(ep)

    if ep.get("broll_scenes") and ep.get("status") != "video_ready":
        ep["broll_scenes"] = []
        ep["status"] = "script_ready"
    if mode == "script":
        save()
        return {"episode_id": ep["episode_id"], "status": ep["status"]}
    folder = runner.cfg.paths.output_dir / "long" / str(ep["episode_id"])
    folder.mkdir(parents=True, exist_ok=True)
    save()
    try:
        validate_story(ep, ep["story_override"])
        if ep.get("critic_score", 0) < 85:
            raise ValueError("Content Brain gate failed")
        lh.restore_staged_pngs_from_supabase(ep, folder, runner.store)
        missing = [sid for sid in ep["rendered_scene_ids"] if not media.has_scene_visual_detail(png(folder, sid))]
        staged_urls = ep.get("staged_scenes_urls")
        if not isinstance(staged_urls, dict):
            staged_urls = {}
        restore_failures = ep.get("restore_failures")
        if not isinstance(restore_failures, dict):
            restore_failures = {}
        missing_names = {png(folder, sid).name for sid in missing}
        for name in list(restore_failures):
            if name not in missing_names or name not in staged_urls:
                restore_failures.pop(name, None)
        if missing:
            staged_missing = [sid for sid in missing if png(folder, sid).name in staged_urls]
            if staged_missing:
                dropped_sids = []
                still_waiting = False
                for sid in staged_missing:
                    fname = png(folder, sid).name
                    count = int(restore_failures.get(fname, 0)) + 1
                    if count >= 3:
                        staged_urls.pop(fname, None)
                        restore_failures.pop(fname, None)
                        dropped_sids.append(sid)
                    else:
                        restore_failures[fname] = count
                        still_waiting = True
                if dropped_sids:
                    print(
                        f"::warning::long_staged_art_dropped episode_id={ep['episode_id']} scenes={sorted(dropped_sids)}"
                    )
                    ep["staged_scenes_urls"] = staged_urls
                    ep["rendered_scene_ids"] = sorted(set(ep["rendered_scene_ids"]) - set(dropped_sids))
                    ep.update(scenes_done=len(ep["rendered_scene_ids"]), status="script_ready")
                if restore_failures:
                    ep["restore_failures"] = restore_failures
                else:
                    ep.pop("restore_failures", None)
                save()
                if still_waiting:
                    return {"deferred": "Staged art restore incomplete"}
                missing = [sid for sid in ep["rendered_scene_ids"] if not media.has_scene_visual_detail(png(folder, sid))]
            if missing:
                ep["rendered_scene_ids"] = sorted(set(ep["rendered_scene_ids"]) - set(missing))
                ep.update(scenes_done=len(ep["rendered_scene_ids"]), status="script_ready")
        elif "restore_failures" in ep:
            ep.pop("restore_failures", None)
        if lh.next_scenes_batch(ep, 1):
            if mode == "publish":
                return {"deferred": "Missing staged art"}
            result = prep_batch(ep, folder, ledger, runner.store, limits, save)
            if lh.next_scenes_batch(ep, 1) or mode == "prep":
                return dict(status=ep["status"], detail=result)
        if mode == "prep":
            return {"status": ep["status"]}
        if not render_only:
            if (ep["scheduled_date"] > today_iso and not lh.manual_finish(ep)) or not limits["yt_ok"]:
                return {"deferred": "Waiting for scheduled date or YouTube reserve"}
            gap, reason = lh.check_cross_channel_gap(runner, episodes, min_gap_minutes=0 if lh.manual_finish(ep) else None)
            if not gap:
                return {"deferred": reason}
        if (ep["status"] != "video_ready" or not (folder/"deep_dive.mp4").exists()
                or not (folder/"thumbnail.png").exists() or render_only or force):
            assets = collect_assets(ep, folder)
            audio = synthesize_long_audio(ep, folder/"audio", gemini_api_key=runner.cfg.setting("GEMINI_API_KEY"))
            master, _ = render_long_episode(ep, assets, audio, folder, teaser=teaser)
            ok, reason = lh.verify_16x9_video(master, duration_range=(180,360), allowed_resolutions=((1920,1080),))
            if not ok:
                raise ValueError(reason)
            ep.update(status="video_ready", scenes_timing=audio["scenes_timing"], duration_sec=audio["total_duration"])
            save()
        result = "Render only" if render_only else publish(runner, ep, folder, episodes, save)
        return dict(status=ep["status"], detail=result, episode_id=ep["episode_id"])
    except Exception as exc:
        lh.record_long_failure(ep, runner.redact(str(exc)), runner.now().isoformat())
        save()
        raise
