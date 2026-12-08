"""Daily 2x/day Kids Educational Shorts & Reels Pipeline Orchestrator.

Reads `data/episodes_status.json`, resolves today's schedule (`Asia/Kolkata`,
starting `LAUNCH_START_DATE=2026-12-07`), and orchestrates script -> TTS ->
Whisper word sync -> 1080x1920 render -> independent YouTube/Instagram uploads
with full redacted logging to `logs/`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
DATA_FILE = ROOT_DIR / "data" / "episodes_status.json"

if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from demo_short.metadata_builder import build_upload_metadata  # noqa: E402
from demo_short.pipeline_logger import (  # noqa: E402
    get_ist_now,
    get_logger,
    list_log_files,
    log_event,
    read_recent_events,
)
from demo_short.tts_providers import get_tts_provider, is_free_tier_only, list_provider_status  # noqa: E402


def _parse_env_stdlib(env_path: Path) -> None:
    """Zero-dependency .env parser fallback when python-dotenv is absent."""
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        if key:
            os.environ.setdefault(key, val)


def load_env() -> None:
    env_path = ROOT_DIR / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path)
    except ImportError:
        _parse_env_stdlib(env_path)


def load_episodes_state(path: Path = DATA_FILE) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"Episode tracker not found at {path}. Generate data/episodes_status.json first."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def save_episodes_state(state: dict[str, Any], path: Path = DATA_FILE) -> None:
    path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        from uploaders.supabase_store import can_write, upsert_episodes, upsert_studio_config

        if can_write():
            upsert_studio_config(state)
            upsert_episodes(state.get("episodes", []))
    except Exception:
        pass


def _get_launch_start_date(state: dict[str, Any]) -> dt.date:
    raw = (os.getenv("LAUNCH_START_DATE", "") or state.get("launch_start_date", "") or "2026-12-07").strip()
    return dt.date.fromisoformat(raw)


def _episode_scheduled_date(ep: dict[str, Any], launch_start: dt.date) -> str:
    if ep.get("scheduled_date"):
        return str(ep["scheduled_date"])
    day_num = max(1, int(ep.get("day", 1)))
    return (launch_start + dt.timedelta(days=day_num - 1)).isoformat()


def _episode_week(ep: dict[str, Any]) -> int:
    if ep.get("week"):
        return int(ep["week"])
    return ((max(1, int(ep.get("day", 1))) - 1) // 7) + 1


def resolve_target_date(state: dict[str, Any], explicit_date: str | None, explicit_day: int | None) -> tuple[dt.date, int]:
    launch_start = _get_launch_start_date(state)
    if explicit_date:
        target_d = dt.date.fromisoformat(explicit_date)
        day_num = (target_d - launch_start).days + 1
        return target_d, day_num
    if explicit_day is not None:
        target_d = launch_start + dt.timedelta(days=explicit_day - 1)
        return target_d, explicit_day

    today_ist = get_ist_now().date()
    day_num = (today_ist - launch_start).days + 1
    return today_ist, day_num


def check_youtube_credentials() -> tuple[bool, str]:
    from uploaders.youtube_uploader import check_youtube_config

    rep = check_youtube_config()
    if rep["ready_to_upload"]:
        return True, f"YouTube OAuth ready ({rep['client_type']}, token valid)"
    return False, "; ".join(rep["errors"]) or "YouTube not configured"


def check_instagram_credentials(verify_live: bool = False) -> tuple[bool, str]:
    from uploaders.instagram_uploader import check_instagram_config

    rep = check_instagram_config(verify_live=verify_live)
    if rep["ready_to_upload"]:
        return True, f"Instagram Graph API ready (mode={rep['hosting_mode']})"
    return False, "; ".join(rep["errors"]) or "Instagram not configured"


def check_facebook_credentials() -> tuple[bool, str]:
    from uploaders.facebook_uploader import check_facebook_config

    rep = check_facebook_config(verify_live=True)
    if rep["ready_to_upload"]:
        return True, f"Facebook Page Reels ready ({rep.get('page_name') or rep.get('fb_page_id')})"
    return False, "; ".join(rep["errors"]) or "Facebook not configured"


def verify_video_specs(video_path: Path) -> tuple[bool, str]:
    if not video_path.exists():
        return False, f"Video file missing: {video_path}"
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stdout)
    streams = info.get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    dur = float(info.get("format", {}).get("duration", 0.0))
    if not v_streams or not a_streams:
        return False, "Missing video or audio stream"
    w, h = v_streams[0].get("width"), v_streams[0].get("height")
    if (w, h) != (1080, 1920):
        return False, f"Invalid resolution {w}x{h} (expected 1080x1920)"
    if not (24.0 <= dur <= 60.0):
        return False, f"Duration {dur:.2f}s outside 24-60s Shorts window"
    return True, f"Verified {video_path.name}: {w}x{h}, {dur:.2f}s, video+audio OK"


def _build_caption(ep: dict[str, Any]) -> str:
    title = ep.get("title", "")
    hook = ep.get("hook", "")
    takeaway = ep.get("takeaway", "")
    series = ep.get("series", "KidsEducation").replace(" ", "").replace("&", "")
    return (
        f"{title}\n\n"
        f"{hook}\n{takeaway}\n\n"
        f"Question for you: What was your favorite part? Comment below!\n\n"
        f"#KidsEducation #{series} #LearningIsFun #Shorts #ReelsKids"
    )


def _slot_publish_datetime_ist(sched_date: str, slot: str, ep: dict[str, Any] | None = None) -> dt.datetime:
    d = dt.date.fromisoformat(sched_date)
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    if ep and ep.get("publish_time_ist"):
        try:
            hh, mm = str(ep["publish_time_ist"]).split(":")
            return dt.datetime(d.year, d.month, d.day, int(hh), int(mm), 0, tzinfo=ist)
        except Exception:
            pass
    slot_map = {
        "morning": (7, 30),
        "afternoon": (16, 30),
        "slot_1_0730": (7, 30),
        "slot_2_1030": (10, 30),
        "slot_3_1330": (13, 30),
        "slot_4_1630": (16, 30),
        "slot_5_1900": (19, 0),
        "slot_6_2100": (21, 0),
    }
    hour, minute = slot_map.get(slot, (7, 30))
    return dt.datetime(d.year, d.month, d.day, hour, minute, 0, tzinfo=ist)


def process_slot(
    ep: dict[str, Any],
    dry_run: bool,
    launch_start: dt.date,
    schedule_mode: bool = False,
    ig_schedule_mode: str = "queue",
    force: bool = False,
) -> bool:
    """Process one episode slot. Returns True if state dict was modified."""
    ep_id = int(ep["episode_id"])
    slot = ep["slot"]
    status = ep.get("status", "pending")
    title = ep.get("title", "Untitled")
    sched_date = _episode_scheduled_date(ep, launch_start)
    ep_logger = get_logger("daily_runner", episode_id=ep_id, slot=slot)

    print(f"\n--- Day {ep.get('day')} ({sched_date}) [{slot.upper()}] Ep {ep_id}: {title} (status={status}) ---")
    ep_logger.info("Processing Ep %s [%s] scheduled=%s status=%s dry_run=%s force=%s", ep_id, slot, sched_date, status, dry_run, force)

    yt_ok, yt_msg = check_youtube_credentials()
    ig_ok, ig_msg = check_instagram_credentials()
    fb_ok, fb_msg = check_facebook_credentials()

    modified = False
    if force and not dry_run:
        for stale_k in (
            "youtube_url",
            "instagram_url",
            "facebook_url",
            "youtube_scheduled_at",
            "postponed_reason",
            "storage_video_url",
            "cloudinary_public_id",
        ):
            ep.pop(stale_k, None)
        ep["status"] = "pending"
        status = "pending"
        modified = True
        print(f"  [force] Reset Ep {ep_id} for fresh cloud regeneration and Cloudinary overwrite.")

    need_yt = not bool(ep.get("youtube_url"))
    need_ig = not bool(ep.get("instagram_url"))
    need_fb = not bool(ep.get("facebook_url"))

    yt_enabled = yt_ok or bool(ep.get("youtube_url")) or (ROOT_DIR / os.getenv("YOUTUBE_CLIENT_SECRETS_FILE", "credentials/youtube_client_secrets.json")).exists()
    ig_enabled = ig_ok or bool(ep.get("instagram_url")) or bool(os.getenv("IG_USER_ID", "").strip())
    fb_enabled = fb_ok or bool(ep.get("facebook_url")) or bool(os.getenv("FB_PAGE_ID", "").strip())

    all_needed_done = (not yt_enabled or not need_yt) and (not ig_enabled or not need_ig) and (not fb_enabled or not need_fb)
    if not force and status == "uploaded" and all_needed_done:
        print("  [skip] Already uploaded to all enabled platforms.")
        ep_logger.info("Skipped Ep %s [%s]: already uploaded to all enabled platforms.", ep_id, slot)
        return False

    tts = get_tts_provider()
    visual_provider = os.getenv("VISUAL_PROVIDER", "playwright_svg")
    custom_dir = ROOT_DIR / "custom_scenes" / f"ep_{ep_id}"
    if custom_dir.exists() and any(custom_dir.glob("scene_*.png")):
        visual_provider = f"custom_scenes/ep_{ep_id}"

    from demo_short.output_paths import resolve_episode_media_rel

    video_rel = resolve_episode_media_rel(ep, "video", ROOT_DIR)
    video_path = ROOT_DIR / video_rel
    if force and not dry_run and video_path.exists():
        try:
            video_path.unlink()
        except OSError:
            pass

    # 1. Determine live Meta readiness upfront so partial retries don't download MP4 needlessly
    ig_live_ok, ig_live_msg = (ig_ok, ig_msg)
    fb_live_ok, fb_live_msg = (fb_ok, fb_msg)
    if not dry_run:
        if ig_enabled and need_ig and not (schedule_mode and ig_schedule_mode != "publish_now"):
            ig_live_ok, ig_live_msg = check_instagram_credentials(verify_live=True)
        if fb_enabled and need_fb:
            fb_live_ok, fb_live_msg = check_facebook_credentials(verify_live=True)

    has_cld_url = "res.cloudinary.com" in str(ep.get("storage_video_url") or "")
    need_local_mp4 = force or status == "pending" or need_yt or (fb_enabled and need_fb and fb_live_ok) or not has_cld_url

    # Reuse cloud-stored generated MP4 if present and needed locally, or generate fresh AI video if pending/missing
    if not force and status in {"generated", "scheduled"} and not video_path.exists() and not dry_run and ep.get("storage_video_url") and need_local_mp4:
        try:
            import requests as _req

            dl = _req.get(str(ep["storage_video_url"]), timeout=120)
            if dl.ok and len(dl.content) > 100_000:
                video_path.parent.mkdir(parents=True, exist_ok=True)
                video_path.write_bytes(dl.content)
                print(f"  [cloud-cache] Downloaded pre-generated MP4 from cloud storage -> {video_path.name}")
        except Exception as dl_exc:
            ep_logger.warning("Could not download storage_video_url (%s); regenerating cleanly.", dl_exc)

    if status == "pending" or (not video_path.exists() and not dry_run and not has_cld_url):
        if dry_run:
            msg = (
                f"Would generate script -> TTS ({tts.name}) -> Whisper sync -> "
                f"visuals ({visual_provider}) -> render {video_rel}"
            )
            print(f"  [dry-run] {msg}")
            log_event("slot.dry_run", episode_id=ep_id, slot=slot, status="dry_run", details={"plan": msg})
        else:
            from demo_short.episode_generator import EpisodePostponeError, generate_episode

            try:
                generated_path = generate_episode(ep)
            except EpisodePostponeError as post_exc:
                base_d = max(get_ist_now().date(), dt.date.fromisoformat(sched_date))
                next_d = base_d + dt.timedelta(days=1)
                ep["scheduled_date"] = next_d.isoformat()
                ep["day"] = (next_d - launch_start).days + 1
                ep["week"] = ((ep["day"] - 1) // 7) + 1
                ep["status"] = "pending"
                ep["postponed_reason"] = str(post_exc)
                ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                ep_logger.warning("Postponed Ep %s [%s] -> %s: %s", ep_id, slot, next_d.isoformat(), post_exc)
                log_event(
                    "episode.postponed",
                    episode_id=ep_id,
                    slot=slot,
                    status="postponed",
                    details={"reason": str(post_exc), "new_scheduled_date": next_d.isoformat()},
                )
                print(f"  [postponed] Rescheduled Ep {ep_id} to {next_d.isoformat()} (never posting unfinished shorts): {post_exc}")
                return True

            video_path = generated_path
            ep["video_path"] = generated_path.relative_to(ROOT_DIR).as_posix()
            ep.pop("postponed_reason", None)
            if ep.get("status") == "pending":
                ep["status"] = "generated"
                status = "generated"
            ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
            modified = True

    # 2. Verify local video if present (or skip local probe when only IG retry from Cloudinary URL is needed)
    if video_path.exists() and (status in {"generated", "scheduled", "uploaded"} or dry_run):
        ok, msg = verify_video_specs(video_path)
        print(f"  [verify] {msg}")
        ep_logger.info("Verify %s: ok=%s (%s)", video_path.name, ok, msg)
        log_event("video.verify", episode_id=ep_id, slot=slot, status="ok" if ok else "error", details={"message": msg})
        if not ok and not dry_run:
            return modified
    elif not dry_run and has_cld_url and not need_local_mp4:
        print("  [cloudinary] Reusing persisted Cloudinary MP4 for Meta reel retry.")

    # 2b. Persist generated video directly to Cloudinary (primary cloud store), falling back to Supabase Storage
    if not dry_run and video_path.exists():
        cld_url: str | None = None
        need_cld_upload = force or "res.cloudinary.com" not in str(ep.get("storage_video_url") or "")
        if need_cld_upload:
            try:
                from uploaders.instagram_uploader import upload_episode_to_cloudinary

                cld_url = upload_episode_to_cloudinary(ep, video_path, overwrite=True)
                if cld_url:
                    ep["storage_video_url"] = cld_url
                    modified = True
                    print(f"  [cloudinary] Stored Tiny Genius MP4: {cld_url}")
            except Exception as cld_exc:
                ep_logger.warning("Cloudinary episode persistence skipped (%s).", cld_exc)
        if not cld_url and not ep.get("storage_video_url"):
            try:
                from uploaders.supabase_store import sync_episode_media

                if sync_episode_media(
                    ep,
                    video_path=video_path,
                    poster_path=None,
                ):
                    modified = True
            except Exception:
                pass

    # 3. Independent YouTube, Instagram & Facebook uploads with Tiny Genius metadata + poster
    meta = build_upload_metadata(ep)
    yt_title = meta["youtube_title"]
    yt_desc = meta["youtube_description"]
    yt_tags = meta["youtube_tags"]
    ig_caption = meta["instagram_caption"]

    publish_dt = _slot_publish_datetime_ist(sched_date, slot, ep)
    is_future_publish = schedule_mode and (publish_dt > get_ist_now() + dt.timedelta(minutes=15))
    yt_publish_at = publish_dt.isoformat() if is_future_publish else None
    fb_sched_ts = int(publish_dt.timestamp()) if is_future_publish else None

    if dry_run:
        yt_state = "ALREADY UPLOADED" if not need_yt else (
            f"READY (schedule {yt_publish_at})" if (yt_ok and yt_publish_at) else ("READY" if yt_ok else f"SKIPPED ({yt_msg})")
        )
        if not need_ig:
            ig_state = "ALREADY UPLOADED"
        elif schedule_mode and ig_schedule_mode != "publish_now":
            ig_state = f"QUEUED ({ig_schedule_mode}; IG Graph API has no future publishAt)"
        else:
            ig_state = "READY" if ig_ok else f"SKIPPED ({ig_msg})"
        fb_state = "ALREADY UPLOADED" if not need_fb else (
            f"READY (schedule {publish_dt.isoformat()})" if (fb_ok and fb_sched_ts) else ("READY" if fb_ok else f"SKIPPED ({fb_msg})")
        )
        print(f"  [metadata] YT title ({len(yt_title)}c): {yt_title}")
        print(f"  [metadata] YT tags ({len(yt_tags)}): {', '.join(yt_tags[:5])}...")
        print(f"  [metadata] IG/FB caption ({len(ig_caption)}c): {ig_caption.splitlines()[0][:80]}...")
        print(f"  [dry-run] YouTube upload: {yt_state}")
        print(f"  [dry-run] Instagram upload: {ig_state}")
        print(f"  [dry-run] Facebook upload: {fb_state}")
        log_event(
            "metadata.preview",
            episode_id=ep_id,
            slot=slot,
            status="dry_run",
            details={"title": yt_title, "tags_count": len(yt_tags), "publish_at": yt_publish_at},
        )
        return False

    # 3b. Per-platform independent uploads: any platform ready publishes now;
    # incomplete episodes remain in Cloudinary and auto-retry on subsequent runs until all succeed.
    if need_yt:
        if yt_ok:
            try:
                from uploaders.youtube_uploader import upload_short

                yt_res = upload_short(
                    video_path=video_path,
                    title=yt_title,
                    description=yt_desc,
                    tags=yt_tags,
                    thumbnail_path=None,
                    publish_at=yt_publish_at,
                )
                ep["youtube_url"] = yt_res["url"]
                if yt_publish_at:
                    ep["youtube_scheduled_at"] = yt_publish_at
                ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                modified = True
                try:
                    from uploaders.youtube_playlist_manager import ensure_video_in_series_playlist, extract_video_id

                    vid = yt_res.get("video_id") or extract_video_id(yt_res.get("url"))
                    if vid:
                        pl_id = ensure_video_in_series_playlist(ep, vid)
                        if pl_id:
                            print(f"  [youtube] Added to Series playlist: {ep.get('playlist_name', ep.get('series'))} ({pl_id})")
                except Exception as pl_exc:
                    ep_logger.warning("YouTube playlist assignment skipped: %s", pl_exc)
                log_event(
                    "youtube.upload_ep",
                    episode_id=ep_id,
                    slot=slot,
                    status="ok",
                    details={"title": yt_title, "tags_count": len(yt_tags), "url": yt_res["url"], "publish_at": yt_publish_at},
                )
                print(f"  [youtube] {'Scheduled' if yt_publish_at else 'Uploaded'}: {yt_res['url']}" + (f" ({yt_publish_at})" if yt_publish_at else ""))
            except Exception as exc:
                ep_logger.error("YouTube upload failed: %s", exc)
                log_event(
                    "youtube.upload",
                    episode_id=ep_id,
                    slot=slot,
                    status="error",
                    details={"title": yt_title, "tags_count": len(yt_tags), "error": str(exc)},
                )
                print(f"  [youtube] Error: {exc}")
        else:
            print(f"  [youtube] Skipped: {yt_msg}")

    if need_ig:
        if schedule_mode and ig_schedule_mode != "publish_now":
            note = f"Queued ({ig_schedule_mode}): IG Graph API does not support future publishAt; run --catch-up when PC is online or schedule via Meta Business Suite."
            ep["instagram_schedule_note"] = note
            ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
            modified = True
            print(f"  [instagram] {note}")
        elif ig_live_ok:
            try:
                from uploaders.instagram_uploader import upload_reel

                cld_existing = str(ep.get("storage_video_url") or "").strip()
                ig_res = upload_reel(
                    video_path=video_path if video_path.exists() else None,
                    caption=ig_caption,
                    cover_path=None,
                    video_url=cld_existing if "res.cloudinary.com" in cld_existing else None,
                )
                ep["instagram_url"] = ig_res["url"]
                ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                modified = True
                log_event(
                    "instagram.upload_ep",
                    episode_id=ep_id,
                    slot=slot,
                    status="ok",
                    details={"title": yt_title, "tags_count": len(yt_tags), "url": ig_res["url"]},
                )
                print(f"  [instagram] Uploaded: {ig_res['url']}")
            except Exception as exc:
                ep_logger.error("Instagram upload failed: %s", exc)
                log_event(
                    "instagram.upload",
                    episode_id=ep_id,
                    slot=slot,
                    status="error",
                    details={"title": yt_title, "tags_count": len(yt_tags), "error": str(exc)},
                )
                print(f"  [instagram] Error: {exc}")
        else:
            print(f"  [instagram] Pending retry (kept in Cloudinary): {ig_live_msg}")

    if need_fb:
        if fb_live_ok:
            try:
                from uploaders.facebook_uploader import upload_facebook_reel

                fb_res = upload_facebook_reel(
                    video_path=video_path,
                    description=ig_caption,
                    title=yt_title,
                    scheduled_publish_time=fb_sched_ts,
                )
                ep["facebook_url"] = fb_res["url"]
                if fb_sched_ts:
                    ep["facebook_scheduled_at"] = publish_dt.isoformat()
                ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                modified = True
                log_event(
                    "facebook.upload_ep",
                    episode_id=ep_id,
                    slot=slot,
                    status="ok",
                    details={"title": yt_title, "tags_count": len(yt_tags), "url": fb_res["url"], "scheduled": bool(fb_sched_ts)},
                )
                print(f"  [facebook] {'Scheduled' if fb_sched_ts else 'Uploaded'}: {fb_res['url']}" + (f" ({publish_dt.isoformat()})" if fb_sched_ts else ""))
            except Exception as exc:
                ep_logger.error("Facebook upload failed: %s", exc)
                log_event(
                    "facebook.upload",
                    episode_id=ep_id,
                    slot=slot,
                    status="error",
                    details={"title": yt_title, "tags_count": len(yt_tags), "error": str(exc)},
                )
                print(f"  [facebook] Error: {exc}")
        else:
            print(f"  [facebook] Pending retry (kept in Cloudinary): {fb_live_msg}")

    has_yt = bool(ep.get("youtube_url"))
    has_ig = bool(ep.get("instagram_url"))
    has_fb = bool(ep.get("facebook_url"))
    missing_platforms = [
        name
        for name, missing in (
            ("YouTube", yt_enabled and not has_yt),
            ("Instagram", ig_enabled and not has_ig),
            ("Facebook", fb_enabled and not has_fb),
        )
        if missing
    ]
    if not missing_platforms and (has_yt or has_ig or has_fb):
        new_st = "scheduled" if is_future_publish else "uploaded"
        ep["status"] = new_st
        ep.pop("postponed_reason", None)
        if ep.get("cloudinary_public_id") or "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
            try:
                from uploaders.instagram_uploader import delete_episode_from_cloudinary

                if delete_episode_from_cloudinary(ep):
                    print(f"  [cloudinary] Deleted EP{ep_id} from Cloudinary after all platforms succeeded.")
            except Exception as del_exc:
                ep_logger.warning("Cloudinary cleanup failed for Ep %s: %s", ep_id, del_exc)
        ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
        modified = True
    elif has_yt or has_ig or has_fb or ep.get("storage_video_url"):
        new_st = "scheduled" if (is_future_publish and (has_yt or has_fb)) else "generated"
        ep["status"] = new_st
        reason_note = f"Retained in Cloudinary for auto-retry ({', '.join(missing_platforms)} pending)"
        if ep.get("postponed_reason") != reason_note:
            ep["postponed_reason"] = reason_note
            ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
            modified = True

    return modified


def print_week_status_table(state: dict[str, Any], target_date: dt.date, target_day: int) -> None:
    episodes = state.get("episodes", [])
    launch_start = _get_launch_start_date(state)
    counts = {"pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
    weeks: dict[int, dict[str, Any]] = {}

    for ep in episodes:
        st = ep.get("status", "pending")
        counts[st] = counts.get(st, 0) + 1
        wk = _episode_week(ep)
        sdate = _episode_scheduled_date(ep, launch_start)
        bucket = weeks.setdefault(
            wk,
            {"min_date": sdate, "max_date": sdate, "pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0, "total": 0},
        )
        bucket["min_date"] = min(bucket["min_date"], sdate)
        bucket["max_date"] = max(bucket["max_date"], sdate)
        bucket[st] = bucket.get(st, 0) + 1
        bucket["total"] += 1

    print(
        f"Catalog Summary: {len(episodes)} episodes | daily_quota={state.get('daily_quota', 2)} | "
        f"launch_start={launch_start.isoformat()} | {counts}"
    )
    print(
        f"Target Date: {target_date.isoformat()} (Day {target_day}, Asia/Kolkata) | "
        f"FREE_TIER_ONLY={is_free_tier_only()} | TTS Providers: {list_provider_status()}"
    )
    print("\nWeek-Wise Schedule Summary:")
    print(f"{'Week':<6} {'Date Range':<25} {'Total':>5} {'Pending':>8} {'Generated':>10} {'Scheduled':>10} {'Uploaded':>9}")
    print("-" * 79)
    for wk in sorted(weeks):
        b = weeks[wk]
        rng = f"{b['min_date']} -> {b['max_date']}"
        print(f"W{wk:<5} {rng:<25} {b['total']:>5} {b['pending']:>8} {b['generated']:>10} {b['scheduled']:>10} {b['uploaded']:>9}")


def print_logs_view(limit: int = 20) -> None:
    files = list_log_files()
    print("Log Files under logs/:")
    if not files:
        print("  (none yet)")
    else:
        for f in files:
            print(f"  - {f.relative_to(ROOT_DIR).as_posix()} ({f.stat().st_size} bytes)")

    events = read_recent_events(limit=limit)
    print(f"\nRecent Pipeline Events (last {len(events)}):")
    if not events:
        print("  (no JSONL events recorded yet)")
        return
    for ev in events:
        ep_tag = f"Ep {ev['episode_id']} [{ev.get('slot', '-')}]" if ev.get("episode_id") else "global"
        dur_tag = f" ({ev['duration_sec']}s)" if "duration_sec" in ev else ""
        details = f" -> {ev['details']}" if ev.get("details") else ""
        print(f"  {ev.get('timestamp')} | {ev.get('event_type')} | {ep_tag} | {ev.get('status')}{dur_tag}{details}")


def main() -> None:
    load_env()
    parser = argparse.ArgumentParser(description="Run daily 2x/day Kids Educational Shorts & Reels pipeline.")
    parser.add_argument("--ep", type=int, default=None, help="Target a specific episode_id (e.g. 30)")
    parser.add_argument("--force", action="store_true", help="Force regenerate MP4 & overwrite Cloudinary video")
    parser.add_argument("--day", type=int, default=None, help="Target launch day (1-30)")
    parser.add_argument("--date", type=str, default=None, help="Target scheduled date (YYYY-MM-DD)")
    parser.add_argument("--week", type=int, default=None, help="Run all slots for week N (1-5)")
    parser.add_argument("--catch-up", action="store_true", help="Include incomplete episodes scheduled <= target date")
    parser.add_argument("--schedule-days", type=int, default=None, help="Batch-generate and pre-schedule N days ahead (travel mode)")
    parser.add_argument(
        "--ig-schedule-mode",
        choices=["queue", "publish_now", "skip"],
        default="queue",
        help="How to handle Instagram during --schedule-days (IG API has no future publishAt)",
    )
    parser.add_argument(
        "--slot",
        choices=[
            "all",
            "morning",
            "afternoon",
            "slot_1_0730",
            "slot_2_1030",
            "slot_3_1330",
            "slot_4_1630",
            "slot_5_1900",
            "slot_6_2100",
        ],
        default="all",
        help="Slot filter",
    )
    parser.add_argument("--dry-run", action="store_true", help="Simulate pipeline without modifying files or uploading")
    parser.add_argument("--live", action="store_true", help="Execute live generation and uploads regardless of DRY_RUN env")
    parser.add_argument("--status", action="store_true", help="Print week-wise catalog status summary and exit")
    parser.add_argument("--logs", action="store_true", help="Print recent pipeline JSONL events and log file paths")
    parser.add_argument(
        "--sync-playlists",
        action="store_true",
        help="Build series playlists catalog and sync YouTube playlists & episode ordering",
    )
    parser.add_argument(
        "--replenish-playlists",
        action="store_true",
        help="Independently check each of the 6 playlists and generate Vol N+1 via Groq gpt-oss-120b when low",
    )
    parser.add_argument(
        "--include-future-today",
        action="store_true",
        help="Include later-today IST slots during --catch-up even before their scheduled hour",
    )
    args = parser.parse_args()

    if args.logs:
        print_logs_view()
        return

    if args.sync_playlists:
        from uploaders.youtube_playlist_manager import sync_all_playlists

        summary = sync_all_playlists()
        print(f"Synced YouTube Series playlists: {summary}")
        return

    if args.replenish_playlists:
        from uploaders.playlist_replenisher import check_and_replenish_playlists

        rep = check_and_replenish_playlists(min_pending=1, batch_size=10, sync_youtube=True, dry_run=args.dry_run)
        print(json.dumps({"replenished": rep}, indent=2))
        return

    if args.dry_run:
        dry_run = True
    elif args.live:
        dry_run = False
    else:
        dry_run = os.getenv("DRY_RUN", "true").strip().lower() in {"1", "true", "yes"}
    if os.getenv("CI", "").strip().lower() in {"1", "true", "yes"}:
        try:
            from uploaders.supabase_store import can_write, pull_cloud_state

            if can_write():
                pulled = pull_cloud_state()
                print(f"[supabase] Synced latest cloud state before run: {pulled}")
        except Exception as exc:
            print(f"[supabase] Cloud pre-sync skipped: {exc}")

    state = load_episodes_state()
    episodes = state.get("episodes", [])
    launch_start = _get_launch_start_date(state)
    target_date, target_day = resolve_target_date(state, args.date, args.day)

    runner_logger = get_logger("daily_runner")
    runner_logger.info(
        "Runner start date=%s day=%s week=%s catch_up=%s slot=%s dry_run=%s",
        target_date.isoformat(),
        target_day,
        args.week,
        args.catch_up,
        args.slot,
        dry_run,
    )

    print_week_status_table(state, target_date, target_day)
    if args.status:
        log_event("runner.status", status="ok", details={"target_date": target_date.isoformat(), "target_day": target_day})
        return

    schedule_mode = args.schedule_days is not None and args.schedule_days > 0
    if args.ep is not None:
        selected = [
            ep
            for ep in episodes
            if int(ep.get("episode_id", 0)) == args.ep and (args.slot == "all" or ep.get("slot") == args.slot)
        ]
    elif schedule_mode:
        start_iso = target_date.isoformat()
        end_iso = (target_date + dt.timedelta(days=args.schedule_days - 1)).isoformat()
        selected = [
            ep
            for ep in episodes
            if start_iso <= _episode_scheduled_date(ep, launch_start) <= end_iso
            and ep.get("status") != "uploaded"
            and (args.slot == "all" or ep.get("slot") == args.slot)
        ]
    elif args.week is not None:
        selected = [
            ep
            for ep in episodes
            if _episode_week(ep) == args.week and (args.slot == "all" or ep.get("slot") == args.slot)
        ]
    elif args.catch_up:
        cutoff = target_date.isoformat()
        now_ist = get_ist_now() + dt.timedelta(minutes=20)
        selected = [
            ep
            for ep in episodes
            if _episode_scheduled_date(ep, launch_start) <= cutoff
            and ep.get("status") != "uploaded"
            and (
                args.slot == "all"
                or ep.get("slot") == args.slot
                or (ep.get("status") in {"generated", "scheduled"} and bool(ep.get("storage_video_url")))
            )
            and (
                args.include_future_today
                or args.slot != "all"
                or _slot_publish_datetime_ist(_episode_scheduled_date(ep, launch_start), ep["slot"], ep) <= now_ist
            )
        ]
    else:
        t_iso = target_date.isoformat()
        selected = [
            ep
            for ep in episodes
            if (_episode_scheduled_date(ep, launch_start) == t_iso or int(ep.get("day", 0)) == target_day)
            and (args.slot == "all" or ep.get("slot") == args.slot)
        ]

    if not selected:
        print(f"\nNo matching episodes found (date={target_date.isoformat()}, day={target_day}, week={args.week}, slot={args.slot}).")
        return

    modified = False
    for ep in selected:
        if process_slot(
            ep,
            dry_run=dry_run,
            launch_start=launch_start,
            schedule_mode=schedule_mode,
            ig_schedule_mode=args.ig_schedule_mode,
            force=args.force,
        ):
            modified = True

    if modified and not dry_run:
        save_episodes_state(state)
        print(f"\nUpdated {DATA_FILE}")
        try:
            from uploaders.playlist_replenisher import check_and_replenish_playlists

            repl = check_and_replenish_playlists(min_pending=1, batch_size=10, sync_youtube=True, dry_run=False)
            if repl:
                print(f"[auto-replenish] Created next playlist volumes independently: {repl}")
        except Exception as exc:
            runner_logger.warning("Playlist auto-replenish skipped: %s", exc)
    elif dry_run:
        print("\n[dry-run] Complete. No files or API states were modified.")


if __name__ == "__main__":
    main()
