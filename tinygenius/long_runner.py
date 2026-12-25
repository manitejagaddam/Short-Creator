"""Resume Tiny Genius deep dives from Git checkpoints and isolated Supabase assets."""
import datetime as dt
import json

from core import long_helpers as lh
from core.shared.llm_router import LLMClient
from core.shared.ai_quota import image_capacity, workload
from core.shared.quota_ledger import COST_TABLE, READ_MARGIN_UNITS
from core.shared.util import atomic_write_json
from tinygenius import visual_fetcher as media
from tinygenius.generate_audio import synthesize_long_audio
from tinygenius.long_episode import generate_long_episode, validate_story
from tinygenius.long_renderer import render_long_episode
from tinygenius.metadata_builder import build_long_upload_metadata

YT_COST = COST_TABLE["upload"] + READ_MARGIN_UNITS + COST_TABLE["thumbnail"] + COST_TABLE["list"]


def budget(runner, shorts, ledger):
    """Preserve due Shorts, including generated backlog awaiting a YouTube slot."""
    today = runner.now().date()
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
    ep = next((e for e in episodes if e["episode_id"] == ep_id), None) if ep_id is not None else lh.next_long_job(
        episodes, runner.now().date().isoformat())
    if mode == "status":
        return {"episodes": [{k: e.get(k) for k in ("episode_id", "status", "title", "scheduled_date",
                            "scenes_done", "scenes_total", "last_prep_utc_date")} for e in episodes]}
    if ep_id is not None and not ep:
        raise ValueError("Unknown long episode")
    if ep and (ep.get("youtube_url") or ep["status"] == "uploaded"):
        return {"status": "uploaded", "episode_id": ep_id}
    if mode == "publish" and (not ep or ep["status"] != "video_ready"):
        return {"deferred": "No video ready to publish"}
    today = runner.now().date()
    shorts = runner.load_episodes()["episodes"]
    ledger = runner.plugin.get_cloudflare_ledger()
    limits = budget(runner, shorts, ledger)
    if dry_run:
        return dict(dry_run=True, action=mode, status=ep["status"] if ep else "new", **limits)
    cap = max(1, int(runner.cfg.extra.get("long_max_images_per_day", 12)))
    batch_size = len(lh.next_scenes_batch(ep, cap)) if ep else cap
    if mode != "script" and limits["drain"] and (not limits["yt_ok"] or limits["available"] < batch_size):
        return {"deferred": "December Shorts backlog reserve", **limits}
    if not ep:
        if mode != "script" and not limits["available"]:
            return {"deferred": "No spare neurons"}
        eid = max((e["episode_id"] for e in episodes), default=0) + 1
        ep = generate_long_episode(LLMClient(runner.cfg.get_llm_config()), eid, shorts, episodes, day=runner.now().date())
        initialize(ep, today, cap)
        ep["scheduled_date"] = lh.long_publish_date(episodes, today, ep["prep_days_needed"])
        ep["tts_provider"] = runner.cfg.extra.get("tts_provider", "auto")
        ep["subtitle_style"] = runner.cfg.extra.get("long_subtitle_style", "telugu")
        episodes.append(ep)
    if ep.get("quarantined") and not (force and ep_id):
        return {"deferred": "Quarantined"}
    if force and ep_id:
        ep.update(quarantined=False, attempts=0)

    def save():
        ep["updated_at"] = runner.now().isoformat()
        atomic_write_json(path, state)
        if runner.store.can_write():
            runner.store.upsert_long_episodes([ep])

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
            if (ep["scheduled_date"] > today.isoformat() and not lh.manual_finish(ep)) or not limits["yt_ok"]:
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
