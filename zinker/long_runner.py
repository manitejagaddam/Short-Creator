"""2-Day staggered pipeline orchestrator for Zinker Long Episodes (YT 16:9 + IG Reels 9:16 + FB).

Quota-safe cadence:
  - Day 1 (`run_long_prep`): picks best grounded+brain topic, writes 14-scene 3-Act script, generates
    first half (7) 1344x768 images after reserving Cloudflare neurons for daily Shorts, and stages PNGs
    in Zinker's Supabase Storage bucket (`zinker-media`).
  - Day 2 (`run_long_publish`): restores staged PNGs, generates remaining 7 images on fresh UTC day
    neurons, synthesizes audio (120-176s), renders BOTH 1920x1080 (YouTube/FB) and 1080x1920
    (Instagram Reels), verifies both with `ffprobe`, checks YouTube quota & 90m upload pacing,
    publishes to YouTube + Instagram + Facebook, and cleans up temporary cloud caches.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import logging
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from core.runner import BasePipelineRunner, verify_video_specs
from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.quota_ledger import COST_TABLE, READ_MARGIN_UNITS
from core.shared.supabase_rest import auth_headers, upload_media_file
from core.shared.util import parse_iso_dt
from core.shared.youtube_core import extract_video_id
from zinker.audio_engine import synthesize_v2_audio
from zinker.config import V2_CACHE_DIR, V2_LOGS_DIR, ensure_v2_dirs, slugify
from zinker.flux_visuals import ZinkerVisualPostponeError, generate_scene_images
from zinker.long_episode import (
    LONG_EPISODES_FILE,
    LONG_PLAYLIST_NAME,
    LONG_PLAYLIST_SLUG,
    gather_long_episode_context,
    generate_long_story,
    load_long_episodes_doc,
    save_long_episodes_doc,
    select_best_long_topic,
)
from zinker.long_renderer import render_long_dual_aspect
from zinker.metadata_builder import build_long_episode_metadata
from zinker.name_scrub import scrub_text

logger = logging.getLogger("zinker.long_runner")

LONG_PUBLISH_TIME_IST = "17:30"
LONG_CADENCE_DAYS = 2
LONG_YT_NEED_UNITS = COST_TABLE["upload"] + READ_MARGIN_UNITS
SHORTS_RESERVE_IMAGES_PER_PENDING = 10
LONG_DURATION_BOUNDS = (90.0, 180.0)
MAX_LONG_FAILED_ATTEMPTS = 3


def _verify_16x9_video(video_path: Path, duration_range: tuple[float, float] = LONG_DURATION_BOUNDS) -> tuple[bool, str]:
    """Run ffprobe to verify 1920x1080 H.264+AAC and duration bounds for YouTube/FB long video."""
    if not video_path.is_file():
        return False, f"16:9 video missing: {video_path}"
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return False, f"ffprobe failed: {(res.stderr or '').strip()[:200]}"
    info = json.loads(res.stdout or "{}")
    streams = info.get("streams") or []
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not v_streams or not a_streams:
        return False, "Missing video or audio stream"
    w = int(v_streams[0].get("width") or 0)
    h = int(v_streams[0].get("height") or 0)
    vc = str(v_streams[0].get("codec_name") or "").lower()
    ac = str(a_streams[0].get("codec_name") or "").lower()
    dur = float((info.get("format") or {}).get("duration") or 0.0)
    if (w, h) != (1920, 1080):
        return False, f"Invalid 16:9 resolution {w}x{h}"
    if vc not in {"h264", "avc1"} or ac != "aac":
        return False, f"Invalid codecs {vc}+{ac}"
    if not (duration_range[0] <= dur <= duration_range[1]):
        return False, f"Duration {dur:.2f}s outside {duration_range}"
    return True, f"Verified {video_path.name}: {w}x{h} {vc}+{ac}, {dur:.2f}s"


def _record_long_failure(ep: dict[str, Any], err: str, now_iso: str) -> None:
    ep["last_error"] = str(err)[:280]
    ep["updated_at"] = now_iso
    attempts = int(ep.get("attempts") or 0) + 1
    ep["attempts"] = attempts
    if attempts >= MAX_LONG_FAILED_ATTEMPTS:
        ep["quarantined"] = True
        ep["postponed_reason"] = f"Quarantined after {attempts} failed attempts: {ep['last_error'][:160]}"


def _cloudflare_ledger(runner: BasePipelineRunner) -> CloudflareNeuronLedger:
    per_image = int(getattr(runner.cfg.quotas, "cloudflare_neurons_per_image", 200) or 200)
    return CloudflareNeuronLedger(
        runner.cfg.paths.data_dir / "cloudflare_ledger.json",
        runner.cfg.quotas.cloudflare_neurons_day,
        neurons_per_image=per_image,
    )


def _shorts_images_needed_today(runner: BasePipelineRunner) -> int:
    """Estimate Cloudflare images still needed for today's unrendered Zinker Shorts (8-10 scenes/ep)."""
    try:
        shorts_state = runner.load_episodes(allow_missing=True)
        today_iso = runner.now().date().isoformat()
        pending_today = [
            e
            for e in (shorts_state.get("episodes") or [])
            if isinstance(e, dict)
            and str(e.get("status") or "pending").lower() == "pending"
            and str(e.get("scheduled_date") or "") <= today_iso
            and not e.get("quarantined")
        ]
        total = 0
        for e in pending_today:
            override = e.get("story_override")
            scenes = override.get("scenes") if isinstance(override, dict) else None
            if isinstance(scenes, list) and scenes:
                total += max(1, len(scenes))
            else:
                total += SHORTS_RESERVE_IMAGES_PER_PENDING
        return total
    except Exception:
        return 0


def _stage_dir_for(ep_id: int) -> Path:
    return V2_CACHE_DIR / f"long_ep_{ep_id:02d}"


def _supabase_stage_prefix(ep_id: int) -> str:
    return f"long_staging/long_ep_{ep_id:02d}"


def _upload_staged_pngs_to_supabase(runner: BasePipelineRunner, ep: dict[str, Any]) -> dict[str, str]:
    """Upload locally cached PNGs for `ep` to Supabase Storage so Day 2 runners can restore them."""
    store = runner.store
    if store is None or not store.can_write():
        return dict(ep.get("staged_scenes_urls") or {})
    ep_id = int(ep["episode_id"])
    stage_dir = _stage_dir_for(ep_id)
    if not stage_dir.is_dir():
        return dict(ep.get("staged_scenes_urls") or {})
    urls: dict[str, str] = dict(ep.get("staged_scenes_urls") or {})
    prefix = _supabase_stage_prefix(ep_id)
    for png in sorted(stage_dir.glob("*.png")):
        if png.name in urls and urls[png.name].startswith("http"):
            continue
        url = upload_media_file(
            store.supabase_config,
            png,
            f"{prefix}/{png.name}",
            "image/png",
        )
        if url:
            urls[png.name] = url
    return urls


def _restore_staged_pngs_from_supabase(runner: BasePipelineRunner, ep: dict[str, Any]) -> int:
    """Download any missing staged scene PNGs from `ep['staged_scenes_urls']` into local cache."""
    urls = ep.get("staged_scenes_urls") or {}
    if not isinstance(urls, dict) or not urls:
        return 0
    ep_id = int(ep["episode_id"])
    stage_dir = _stage_dir_for(ep_id)
    stage_dir.mkdir(parents=True, exist_ok=True)
    restored = 0
    headers: dict[str, str] = {}
    sup_origin: tuple[str, str] | None = None
    if runner.store is not None and runner.store.can_write():
        h, _ = auth_headers(runner.store.supabase_config)
        if h:
            headers = {k: v for k, v in h.items() if k.lower() != "content-type"}
            parsed_sup = urlparse(runner.store.supabase_config.url)
            sup_origin = (parsed_sup.scheme.lower(), parsed_sup.netloc.lower())
    for fname, url in urls.items():
        dst = stage_dir / Path(str(fname)).name
        if dst.is_file() and dst.stat().st_size > 4096:
            continue
        try:
            parsed_u = urlparse(str(url))
            same_origin = (
                sup_origin is not None
                and (parsed_u.scheme.lower(), parsed_u.netloc.lower()) == sup_origin
            )
            req_headers = headers if (headers and same_origin) else None
            resp = requests.get(str(url), headers=req_headers, timeout=45)
            if resp.ok and len(resp.content) > 4096:
                dst.write_bytes(resp.content)
                restored += 1
        except Exception as exc:
            logger.warning("Failed restoring staged PNG %s: %s", fname, exc)
    return restored


def _cleanup_supabase_staging(runner: BasePipelineRunner, ep: dict[str, Any]) -> None:
    """Best-effort deletion of temporary staged PNGs in Supabase Storage after publish."""
    store = runner.store
    urls = ep.get("staged_scenes_urls") or {}
    if store is None or not store.can_write() or not isinstance(urls, dict) or not urls:
        return
    ep_id = int(ep["episode_id"])
    prefix = _supabase_stage_prefix(ep_id)
    headers, _ = auth_headers(store.supabase_config)
    if headers is None:
        return
    sup = store.supabase_config
    for fname in list(urls.keys()):
        obj = f"{prefix}/{Path(str(fname)).name}".lstrip("/")
        try:
            requests.delete(
                f"{sup.url}/storage/v1/object/{sup.bucket}/{obj}",
                headers=headers,
                timeout=15,
            )
        except Exception:
            pass


def _next_long_schedule_date(state: dict[str, Any], now: dt.datetime) -> str:
    """Pick the next 2-day cadence publish date (`>= tomorrow` if no pending exists)."""
    today = now.date()
    latest: dt.date | None = None
    for item in state.get("episodes") or []:
        if not isinstance(item, dict):
            continue
        raw = str(item.get("scheduled_date") or "").strip()
        try:
            d = dt.date.fromisoformat(raw[:10])
            if latest is None or d > latest:
                latest = d
        except ValueError:
            continue
    candidate = today + dt.timedelta(days=1)
    if latest is not None and latest >= today:
        candidate = max(candidate, latest + dt.timedelta(days=LONG_CADENCE_DAYS))
    return candidate.isoformat()


def _resolve_long_outputs(ep: dict[str, Any], runner: BasePipelineRunner) -> tuple[Path, Path, Path]:
    ep_id = int(ep["episode_id"])
    slug = slugify(str(ep.get("title") or f"long_{ep_id}"), max_len=48, fallback=f"long_{ep_id}")
    out_dir = runner.cfg.paths.output_dir / LONG_PLAYLIST_SLUG
    out_dir.mkdir(parents=True, exist_ok=True)
    return (
        out_dir / f"long_ep_{ep_id:02d}_{slug}_16x9.mp4",
        out_dir / f"long_ep_{ep_id:02d}_{slug}_9x16.mp4",
        out_dir / f"long_ep_{ep_id:02d}_{slug}_thumb.png",
    )


def _check_cross_channel_gap(runner: BasePipelineRunner) -> tuple[bool, str]:
    """Enforce `min_gap_minutes` against Zinker's Shorts tracker (`stickman_episodes.json`)."""
    gap_min = max(0, int(runner.cfg.min_gap_minutes))
    if gap_min <= 0:
        return True, ""
    try:
        shorts_state = runner.load_episodes(allow_missing=True)
    except Exception:
        return True, ""
    latest_ts = parse_iso_dt(shorts_state.get("last_uploaded_at"))
    for item in shorts_state.get("episodes") or []:
        if isinstance(item, dict):
            ts = parse_iso_dt(item.get("last_uploaded_at"))
            if ts is not None and (latest_ts is None or ts > latest_ts):
                latest_ts = ts
    if latest_ts is None:
        return True, ""
    elapsed = (runner.now().astimezone(dt.timezone.utc) - latest_ts.astimezone(dt.timezone.utc)).total_seconds()
    gap_sec = gap_min * 60.0
    if elapsed < gap_sec:
        wait_min = max(1, int((gap_sec - elapsed + 59) // 60))
        return False, f"Upload pacing active vs recent Short: wait ~{wait_min}m (min_gap_minutes={gap_min})"
    return True, ""


def run_long_prep(
    runner: BasePipelineRunner,
    *,
    dry_run: bool = False,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Day 1 phase: pick best grounded+brain topic, generate 14-scene script, and generate first half of 16:9 scenes."""
    ensure_v2_dirs()
    state = load_long_episodes_doc(runner.cfg.paths.data_dir / LONG_EPISODES_FILE.name)
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])
    now = runner.now()

    target_ep = next(
        (
            e
            for e in episodes
            if isinstance(e, dict)
            and str(e.get("status") or "pending").lower() in {"pending", "staged_half"}
            and not e.get("quarantined")
        ),
        None,
    )

    if target_ep is None:
        next_id = max([int(e.get("episode_id") or 0) for e in episodes if isinstance(e, dict)], default=0) + 1
        sched_date = _next_long_schedule_date(state, now)
        if dry_run:
            ctx = gather_long_episode_context(runner.cfg, long_episodes=episodes, allow_network=False)
            return {
                "channel": runner.cfg.slug,
                "mode": "long_prep",
                "dry_run": True,
                "would_create_episode_id": next_id,
                "scheduled_date": sched_date,
                "recommended_hook_framework": ctx["recommended_hook_framework"],
                "daily_context_loaded": bool(ctx.get("daily_context_block")),
            }
        ctx = gather_long_episode_context(runner.cfg, long_episodes=episodes, allow_network=allow_network)
        topic = select_best_long_topic(ctx, channel_cfg=runner.cfg)
        target_ep = {
            "episode_id": next_id,
            "episode_code": f"SP{next_id:02d}",
            "is_long_episode": True,
            "runtime_mode": "long_special",
            "scheduled_date": sched_date,
            "publish_time_ist": LONG_PUBLISH_TIME_IST,
            "playlist_key": LONG_PLAYLIST_SLUG,
            "playlist_name": LONG_PLAYLIST_NAME,
            "status": "pending",
            "title": topic["title"],
            "hook": topic["hook"],
            "trend_angle": topic.get("trend_angle") or "",
            "topic_source": topic.get("topic_source") or "college_life",
            "topic_score": topic.get("topic_score"),
            "act1_setup": topic.get("act1_setup") or "",
            "act2_chaos": topic.get("act2_chaos") or [],
            "act3_twist": topic.get("act3_twist") or "",
            "setting_hint": topic.get("setting_hint") or "",
            "characters": topic.get("characters") or ["MainDoodle", "CalmFriend", "HyperFriend", "ChillFriend"],
            "hook_framework": ctx["recommended_hook_framework"],
            "created_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
        }
        story = generate_long_story(target_ep, ctx, channel_cfg=runner.cfg)
        target_ep["story_override"] = story
        target_ep["title"] = scrub_text(story.get("title") or target_ep["title"])
        target_ep["hook"] = scrub_text(story.get("hook") or target_ep["hook"])
        target_ep["critic_score"] = story.get("critic_score")
        episodes.append(target_ep)
        save_long_episodes_doc(state, runner.cfg.paths.data_dir / LONG_EPISODES_FILE.name)
    elif dry_run:
        return {
            "channel": runner.cfg.slug,
            "mode": "long_prep",
            "dry_run": True,
            "existing_episode_id": target_ep.get("episode_id"),
            "status": target_ep.get("status"),
            "scheduled_date": target_ep.get("scheduled_date"),
            "title": target_ep.get("title"),
        }

    story = dict(target_ep.get("story_override") or {})
    scenes = list(story.get("scenes") or [])
    ep_id = int(target_ep["episode_id"])
    cf_ledger = _cloudflare_ledger(runner)
    reserve_imgs = _shorts_images_needed_today(runner)
    avail_imgs = cf_ledger.remaining_images(reserve_images=reserve_imgs)
    half_target = max(1, (len(scenes) + 1) // 2)
    batch_budget = min(half_target, avail_imgs) if avail_imgs > 0 else 0

    generated_count = 0
    if batch_budget > 0:
        with tempfile.TemporaryDirectory(prefix=f"zinker_long_prep_{ep_id:02d}_") as tmp:
            built = generate_scene_images(
                target_ep,
                story,
                Path(tmp),
                target_w=1344,
                target_h=768,
                cf_width=1344,
                cf_height=768,
                cache_subdir=f"long_ep_{ep_id:02d}",
                max_new_images=batch_budget,
                cf_ledger=cf_ledger,
            )
            generated_count = len(built)

    staged_urls = _upload_staged_pngs_to_supabase(runner, target_ep)
    if staged_urls:
        target_ep["staged_scenes_urls"] = staged_urls
    if generated_count >= half_target:
        target_ep["status"] = "staged_half"
    target_ep["updated_at"] = runner.now().isoformat(timespec="seconds")
    save_long_episodes_doc(state, runner.cfg.paths.data_dir / LONG_EPISODES_FILE.name)

    runner.log_event(
        "long_episode.prepped",
        episode_id=ep_id,
        status=str(target_ep.get("status")),
        details={
            "title": target_ep.get("title"),
            "scenes_total": len(scenes),
            "staged_images": generated_count,
            "cloudflare": cf_ledger.summary(),
        },
    )
    return {
        "channel": runner.cfg.slug,
        "mode": "long_prep",
        "ok": True,
        "episode_id": ep_id,
        "title": target_ep.get("title"),
        "scheduled_date": target_ep.get("scheduled_date"),
        "staged_images": generated_count,
        "cloudflare": cf_ledger.summary(),
    }


def run_long_publish(
    runner: BasePipelineRunner,
    *,
    ep_id: int | None = None,
    dry_run: bool = False,
    render_only: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Day 2 phase: complete remaining 16:9 scenes, render 16:9 + 9:16 MP4s, and upload to YT + IG + FB."""
    ensure_v2_dirs()
    state_path = runner.cfg.paths.data_dir / LONG_EPISODES_FILE.name
    state = load_long_episodes_doc(state_path)
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])
    today_iso = runner.now().date().isoformat()

    candidates = [
        e
        for e in episodes
        if isinstance(e, dict)
        and (ep_id is None or int(e.get("episode_id") or 0) == int(ep_id))
        and (force or str(e.get("status") or "pending").lower() != "uploaded")
        and (ep_id is not None or str(e.get("scheduled_date") or today_iso) <= today_iso)
        and (force or not e.get("quarantined"))
    ]
    if not candidates:
        return {"channel": runner.cfg.slug, "mode": "long_publish", "matched": 0, "ok": True}

    ep = candidates[0]
    eid = int(ep["episode_id"])
    if dry_run:
        return {
            "channel": runner.cfg.slug,
            "mode": "long_publish",
            "dry_run": True,
            "matched": 1,
            "episode_id": eid,
            "title": ep.get("title"),
            "status": ep.get("status"),
            "targets": list(runner.cfg.upload_targets),
        }

    # Ensure script exists
    if not (isinstance(ep.get("story_override"), dict) and len(ep["story_override"].get("scenes") or []) >= 12):
        ctx = gather_long_episode_context(runner.cfg, long_episodes=episodes, allow_network=True)
        ep["story_override"] = generate_long_story(ep, ctx, channel_cfg=runner.cfg)
        save_long_episodes_doc(state, state_path)

    story = copy.deepcopy(ep["story_override"])
    out_16x9, out_9x16, thumb_png = _resolve_long_outputs(ep, runner)

    # Render if missing or forced
    if force or not out_16x9.is_file() or not out_9x16.is_file():
        _restore_staged_pngs_from_supabase(runner, ep)
        cf_ledger = _cloudflare_ledger(runner)
        snapshot_dir = V2_LOGS_DIR / f"long_ep_{eid:02d}_keyframes"
        with tempfile.TemporaryDirectory(prefix=f"zinker_long_pub_{eid:02d}_") as tmp:
            work_dir = Path(tmp)
            try:
                scene_imgs = generate_scene_images(
                    ep,
                    story,
                    work_dir,
                    target_w=1344,
                    target_h=768,
                    cf_width=1344,
                    cf_height=768,
                    cache_subdir=f"long_ep_{eid:02d}",
                    cf_ledger=cf_ledger,
                )
            except ZinkerVisualPostponeError as exc:
                ep["postponed_reason"] = str(exc)[:220]
                ep["updated_at"] = runner.now().isoformat(timespec="seconds")
                save_long_episodes_doc(state, state_path)
                return {"channel": runner.cfg.slug, "mode": "long_publish", "ok": False, "postponed": str(exc)}

            audio_info = synthesize_v2_audio(ep, story, work_dir, channel_cfg=runner.cfg)
            render_res = render_long_dual_aspect(
                ep=ep,
                story=story,
                scene_images=scene_imgs,
                audio_info=audio_info,
                out_16x9_mp4=out_16x9,
                out_9x16_mp4=out_9x16,
                thumb_png=thumb_png,
                snapshot_dir=snapshot_dir,
            )
        ep["duration_sec"] = render_res["duration_sec"]
        ep["scenes_timing"] = render_res["scenes_timing"]

        def _rel(p: Path) -> str:
            try:
                return p.resolve().relative_to(runner.repo_root.resolve()).as_posix()
            except ValueError:
                return str(p.resolve())

        ep["video_16x9_path"] = _rel(out_16x9)
        ep["video_9x16_path"] = _rel(out_9x16)
        ep["thumbnail_path"] = _rel(thumb_png)

        ok_16, msg_16 = _verify_16x9_video(out_16x9, duration_range=LONG_DURATION_BOUNDS)
        ok_9, msg_9 = verify_video_specs(out_9x16, duration_range=LONG_DURATION_BOUNDS)
        if not ok_16 or not ok_9:
            out_16x9.unlink(missing_ok=True)
            out_9x16.unlink(missing_ok=True)
            reason = msg_16 if not ok_16 else msg_9
            _record_long_failure(ep, reason, runner.now().isoformat(timespec="seconds"))
            save_long_episodes_doc(state, state_path)
            raise RuntimeError(f"Long video verification failed: {reason}")
        ep["status"] = "generated"
        ep["updated_at"] = runner.now().isoformat(timespec="seconds")
        save_long_episodes_doc(state, state_path)

    if render_only:
        return {
            "channel": runner.cfg.slug,
            "mode": "long_publish",
            "render_only": True,
            "ok": True,
            "episode_id": eid,
            "video_16x9": str(out_16x9),
            "video_9x16": str(out_9x16),
            "thumbnail": str(thumb_png),
        }

    # Respect 90m upload pacing vs Shorts
    if not force:
        gap_ok, gap_reason = _check_cross_channel_gap(runner)
        if not gap_ok:
            ep["postponed_reason"] = gap_reason
            save_long_episodes_doc(state, state_path)
            return {"channel": runner.cfg.slug, "mode": "long_publish", "ok": True, "paced": gap_reason}

    meta = build_long_episode_metadata(
        ep,
        story,
        scenes_timing=ep.get("scenes_timing"),
        duration_sec=ep.get("duration_sec"),
        playlist_name=LONG_PLAYLIST_NAME,
    )

    fb_mode = str(runner.cfg.extra.get("fb_upload_mode", "standalone")).strip().lower() or "standalone"
    fb_suppressed = fb_mode in {"off", "disabled", "ig_crosspost"}
    yt_enabled = runner.cfg.has_target("yt") and not bool(ep.get("youtube_url"))
    ig_enabled = runner.cfg.has_target("ig") and not bool(ep.get("instagram_url"))
    fb_enabled = runner.cfg.has_target("fb") and not fb_suppressed and not bool(ep.get("facebook_url"))
    long_cld_ep_id = 100_000 + eid

    # 1. YouTube regular Video upload (16:9, NO #Shorts)
    if yt_enabled:
        if not runner.quota.can_spend(LONG_YT_NEED_UNITS, optional=False):
            ep["postponed_reason"] = f"YouTube quota low ({runner.quota.summary()})"
            save_long_episodes_doc(state, state_path)
        else:
            yt_rep = runner.yt.check_youtube_config(verify_live=True)
            if yt_rep.get("ready_to_upload") and not yt_rep.get("collision_blocked"):
                planned_units = LONG_YT_NEED_UNITS

                def _can_reserve_optional(cost: int) -> bool:
                    nonlocal planned_units
                    if runner.quota.can_spend(planned_units + cost, optional=True):
                        planned_units += cost
                        return True
                    return False

                thumb_ok = thumb_png.is_file() and _can_reserve_optional(COST_TABLE["thumbnail"])
                comment_ok = bool(meta.get("youtube_comment_cta")) and _can_reserve_optional(COST_TABLE["comment"])
                yt_res = runner.yt.upload_short(
                    video_path=out_16x9,
                    title=meta["youtube_title"],
                    description=meta["youtube_description"],
                    tags=meta["youtube_tags"],
                    default_tags=meta["youtube_tags"],
                    hashtag_suffix="",
                    thumbnail_path=thumb_png if thumb_ok else None,
                    made_for_kids=False,
                    comment_text=meta["youtube_comment_cta"] if comment_ok else None,
                )
                runner.quota.record(COST_TABLE["upload"], "upload")
                runner.quota.record(READ_MARGIN_UNITS, "list")
                if yt_res.get("thumbnail_attempted"):
                    runner.quota.record(COST_TABLE["thumbnail"], "thumbnail")
                if comment_ok:
                    runner.quota.record(COST_TABLE["comment"], "comment")
                vid = yt_res.get("video_id") or extract_video_id(yt_res.get("url"))
                ep["youtube_url"] = f"https://www.youtube.com/watch?v={vid}" if vid else yt_res["url"]
                if vid and runner.quota.can_spend(COST_TABLE["playlist_insert"] + COST_TABLE["list"], optional=True):
                    try:
                        pl_id = runner.yt.ensure_playlist_and_add(
                            ep, video_id=vid, playlist_name=LONG_PLAYLIST_NAME
                        )
                        runner.quota.record(COST_TABLE["playlist_insert"] + COST_TABLE["list"], "playlist_insert")
                        if pl_id:
                            ep["youtube_playlist_id"] = pl_id
                    except Exception as exc:
                        logger.warning("Long playlist insert skipped: %s", exc)
                save_long_episodes_doc(state, state_path)
            else:
                ep["postponed_reason"] = f"YouTube skipped: {yt_rep.get('error') or 'not ready or collision blocked'}"
                save_long_episodes_doc(state, state_path)

    # 2. Instagram Reels upload (uses native 9:16 vertical render via Cloudinary)
    if ig_enabled:
        ig_rep = runner.meta.check_instagram_config(verify_live=True)
        limit_rep = runner.meta.check_ig_publishing_limit()
        if ig_rep.get("ready_to_upload") and not ig_rep.get("collision_blocked") and limit_rep.get("remaining") != 0:
            try:
                cld_ep = {**ep, "episode_id": long_cld_ep_id}
                cld_url = ep.get("storage_video_url") or runner.meta.upload_cloudinary_cache(
                    cld_ep, out_9x16, overwrite=True
                )
                if cld_url:
                    ep["storage_video_url"] = cld_url
                    if cld_ep.get("cloudinary_public_id"):
                        ep["cloudinary_public_id"] = cld_ep["cloudinary_public_id"]
                    save_long_episodes_doc(state, state_path)
                ig_res = runner.meta.upload_ig_reel(
                    video_path=out_9x16 if out_9x16.is_file() else None,
                    caption=meta["instagram_caption"],
                    video_url=cld_url if cld_url and "res.cloudinary.com" in cld_url else None,
                    poll_timeout=300.0,
                )
                ep["instagram_url"] = ig_res["url"]
                if ig_res.get("media_id") and meta.get("youtube_comment_cta"):
                    runner.meta.post_ig_comment(ig_res["media_id"], meta["youtube_comment_cta"])
                save_long_episodes_doc(state, state_path)
            except Exception as exc:
                logger.warning("Instagram long Reels upload failed for long_ep %s: %s", eid, exc)
                ep["last_error"] = f"IG failed: {str(exc)[:200]}"
                save_long_episodes_doc(state, state_path)
        else:
            reason = (
                "IG publishing limit reached"
                if limit_rep.get("remaining") == 0
                else (ig_rep.get("error") or "IG not ready or collision blocked")
            )
            ep["postponed_reason"] = f"Instagram skipped: {reason}"
            save_long_episodes_doc(state, state_path)

    # 3. Facebook Page Video/Reel upload
    if fb_enabled:
        fb_rep = runner.meta.check_facebook_config(verify_live=True)
        if fb_rep.get("ready_to_upload") and not fb_rep.get("collision_blocked"):
            try:
                fb_res = runner.meta.upload_fb_reel(
                    video_path=out_16x9,
                    description=meta["facebook_caption"],
                    title=meta["youtube_title"],
                )
                ep["facebook_url"] = fb_res["url"]
                if fb_res.get("video_id") and meta.get("youtube_comment_cta"):
                    runner.meta.post_fb_comment(fb_res["video_id"], meta["youtube_comment_cta"])
                save_long_episodes_doc(state, state_path)
            except Exception as exc:
                logger.warning("Facebook long video upload failed for long_ep %s: %s", eid, exc)
                ep["last_error"] = f"FB failed: {str(exc)[:200]}"
                save_long_episodes_doc(state, state_path)
        else:
            ep["postponed_reason"] = f"Facebook skipped: {fb_rep.get('error') or 'not ready or collision blocked'}"
            save_long_episodes_doc(state, state_path)

    # Finalize + clean temporary caches when all configured targets succeeded
    missing = [
        t
        for t, ok in (
            ("yt", not runner.cfg.has_target("yt") or bool(ep.get("youtube_url"))),
            ("ig", not runner.cfg.has_target("ig") or bool(ep.get("instagram_url"))),
            ("fb", not runner.cfg.has_target("fb") or fb_suppressed or bool(ep.get("facebook_url"))),
        )
        if not ok
    ]
    if not missing:
        ep["status"] = "uploaded"
        ep.pop("postponed_reason", None)
        ep.pop("last_error", None)
        if ep.get("cloudinary_public_id") or "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
            cld_cleanup = {**ep, "episode_id": long_cld_ep_id}
            runner.meta.delete_cloudinary_cache(cld_cleanup)
            ep.pop("cloudinary_public_id", None)
            ep.pop("storage_video_url", None)
        _cleanup_supabase_staging(runner, ep)
        ep.pop("staged_scenes_urls", None)
    ep["updated_at"] = runner.now().isoformat(timespec="seconds")
    save_long_episodes_doc(state, state_path)

    return {
        "channel": runner.cfg.slug,
        "mode": "long_publish",
        "ok": True,
        "episode_id": eid,
        "status": ep.get("status"),
        "youtube_url": ep.get("youtube_url"),
        "instagram_url": ep.get("instagram_url"),
        "facebook_url": ep.get("facebook_url"),
    }


def print_long_status(runner: BasePipelineRunner) -> dict[str, Any]:
    state = load_long_episodes_doc(runner.cfg.paths.data_dir / LONG_EPISODES_FILE.name)
    eps = state.get("episodes") or []
    counts: dict[str, int] = {}
    for e in eps:
        st = str(e.get("status") or "pending")
        counts[st] = counts.get(st, 0) + 1
    cf_ledger = _cloudflare_ledger(runner)
    print(f"[zinker-long] {len(eps)} long episodes | {counts} | {cf_ledger.summary()}")
    return {"total": len(eps), "counts": counts, "cloudflare": cf_ledger.summary()}


__all__ = [
    "print_long_status",
    "run_long_prep",
    "run_long_publish",
]
