"""CLI orchestrator and episode renderer for Zinker V2 AI Cinema Shorts.

Usage:
    python -m zinker_v2.runner --preflight
    python -m zinker_v2.runner --dry-run --ep 1
    python -m zinker_v2.runner --ep 1 --render-only
    python -m zinker_v2.runner --ep 1 --custom-storyline "Zink tries a shortcut..." --render-only
    python -m zinker_v2.runner --ep 1 --live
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
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.uploaders.auth_check import (  # noqa: E402
    check_zinker_env_vars,
    run_auth_check,
    verify_instagram_lock,
    verify_youtube_channel_lock,
)
from zinker_v2.config import (  # noqa: E402
    BIBLE_FILE,
    DAILY_QUOTA,
    EPISODES_FILE,
    FPS,
    HEIGHT,
    PLAYLISTS_FILE,
    SLOTS,
    V2_LOGS_DIR,
    WIDTH,
    ensure_v2_dirs,
    episode_v2_video_rel,
    get_ist_now,
    get_zinker_setting,
    load_zinker_env,
    save_episodes_state,
)

_SECRET_ENV_KEYS = (
    "ZINKER_GROQ_API_KEY",
    "ZINKER_GEMINI_API_KEY",
    "ZINKER_CLOUDFLARE_API_TOKEN",
    "ZINKER_META_ACCESS_TOKEN",
    "ZINKER_CLOUDINARY_URL",
    "ZINKER_SUPABASE_SECRET_KEY",
    "ZINKER_SUPABASE_ADMIN_PASSWORD",
)
_SECRET_PATTERNS = (
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z_\-]{16,}"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"sb_secret_[0-9A-Za-z_\-]{12,}"), "[REDACTED_SUPABASE_SECRET]"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"cloudinary://[^\s\"']+"), "cloudinary://[REDACTED]"),
)


def _redact(text: str) -> str:
    out = text
    for key in _SECRET_ENV_KEYS:
        val = get_zinker_setting(key, "")
        if len(val) >= 6:
            out = out.replace(val, f"[REDACTED_{key}]")
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return _redact(super().format(record))


def _get_logger(name: str = "zinker_v2_runner") -> logging.Logger:
    V2_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(f"zinker_v2.{name}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        log_path = V2_LOGS_DIR / f"zinker_v2_{get_ist_now().date().isoformat()}.log"
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(_RedactingFormatter("%(asctime)s | %(levelname)s | %(message)s"))
        logger.addHandler(fh)
    return logger


def _log_event(
    event_type: str,
    status: str,
    episode_id: int | None = None,
    slot: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    V2_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ev = {
        "timestamp": get_ist_now().isoformat(timespec="seconds"),
        "event_type": event_type,
        "episode_id": episode_id,
        "slot": slot,
        "status": status,
        "details": details or {},
    }
    line = _redact(json.dumps(ev, ensure_ascii=False))
    with open(V2_LOGS_DIR / "zinker_v2_events.jsonl", "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _load_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Missing {label}: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve_v2_video_path(ep: dict[str, Any]) -> Path:
    rel = episode_v2_video_rel(ep).replace("\\", "/")
    p = Path(rel)
    if p.is_absolute():
        return p
    return REPO_ROOT / p


def _save_state_safely(state: dict[str, Any]) -> None:
    save_episodes_state(state, EPISODES_FILE)
    try:
        from stickman.uploaders.supabase_zinker import can_write, upsert_zinker_episodes

        if can_write():
            upsert_zinker_episodes(state.get("episodes", []))
    except Exception:
        pass


def verify_video_specs(video_path: Path) -> tuple[bool, str]:
    """Run ffprobe to verify 1080x1920 H.264+AAC and Shorts duration (10-60s)."""
    if not video_path.exists():
        return False, f"Missing video file: {video_path}"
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
        return False, f"ffprobe failed: {res.stderr.strip()[:200]}"
    info = json.loads(res.stdout)
    streams = info.get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]
    dur = float(info.get("format", {}).get("duration", 0.0))
    if not v_streams or not a_streams:
        return False, "Missing video or audio stream"

    w = int(v_streams[0].get("width", 0))
    h = int(v_streams[0].get("height", 0))
    vcodec = str(v_streams[0].get("codec_name", "")).lower()
    acodec = str(a_streams[0].get("codec_name", "")).lower()

    if (w, h) != (WIDTH, HEIGHT):
        return False, f"Invalid resolution {w}x{h} (expected {WIDTH}x{HEIGHT})"
    if vcodec not in {"h264", "avc1"}:
        return False, f"Invalid video codec {vcodec} (expected h264)"
    if acodec != "aac":
        return False, f"Invalid audio codec {acodec} (expected aac)"
    if not (10.0 <= dur <= 60.0):
        return False, f"Duration {dur:.2f}s outside Shorts window (10.0-60.0s)"
    return True, f"{video_path.name}: {w}x{h} {vcodec}+{acodec}, {dur:.2f}s"


def _slot_publish_dt(sched_date: str, slot: str, ep: dict[str, Any]) -> dt.datetime:
    d = dt.date.fromisoformat(sched_date)
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    if ep.get("publish_time_ist"):
        try:
            hh, mm = str(ep["publish_time_ist"]).split(":")
            return dt.datetime(d.year, d.month, d.day, int(hh), int(mm), 0, tzinfo=ist)
        except Exception:
            pass
    hour, minute = {"morning_0900": (9, 0), "afternoon_1430": (14, 30)}.get(slot, (20, 0))
    return dt.datetime(d.year, d.month, d.day, hour, minute, 0, tzinfo=ist)


def render_v2_episode(
    ep: dict[str, Any],
    bible: dict[str, Any] | None = None,
    logger: logging.Logger | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Generate story, AI scene visuals, TTS+Whisper audio, and render 9:16 cinema MP4."""
    load_zinker_env()
    ensure_v2_dirs()

    from zinker_v2.audio_engine import synthesize_v2_audio
    from zinker_v2.cinema_renderer import render_v2_cinema_episode
    from zinker_v2.flux_visuals import generate_scene_images
    from zinker_v2.story_engine import generate_v2_story

    if logger is None:
        logger = _get_logger()
    if bible is None:
        bible = _load_json(BIBLE_FILE, "series_bible.json") if BIBLE_FILE.is_file() else {}

    ep_id = int(ep.get("episode_id") or ep.get("id") or 1)
    out_mp4 = _resolve_v2_video_path(ep)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    snapshot_dir = V2_LOGS_DIR / f"ep_{ep_id:02d}_keyframes"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    story = generate_v2_story(ep, bible)
    with tempfile.TemporaryDirectory(prefix=f"zinker_v2_ep_{ep_id:02d}_") as tmp:
        work_dir = Path(tmp)
        scene_images = generate_scene_images(ep, story, work_dir)
        audio_info = synthesize_v2_audio(ep, story, work_dir)
        rendered = render_v2_cinema_episode(
            ep=ep,
            story=story,
            scene_images=scene_images,
            audio_info=audio_info,
            out_mp4=out_mp4,
            snapshot_dir=snapshot_dir,
        )

    ok, spec_msg = verify_video_specs(rendered)
    logger.info("V2 Rendered EP%02d -> %s (%s)", ep_id, rendered, spec_msg)
    if not ok:
        raise RuntimeError(f"V2 Rendered EP{ep_id:02d} failed ffprobe check: {spec_msg}")
    return rendered, story


def run_preflight() -> int:
    """Validate Zinker V2 catalogs, env isolation, AI keys, tools, and uploads."""
    load_zinker_env()
    ensure_v2_dirs()
    results: list[tuple[str, str, str]] = []

    def rec(name: str, ok: bool, detail: str, warn_only: bool = False) -> None:
        status = "PASS" if ok else ("WARN" if warn_only else "FAIL")
        results.append((status, name, detail))
        print(f"[{status}] {name}: {detail}")

    # 1. Series Bible
    try:
        bible = _load_json(BIBLE_FILE, "series_bible.json")
        chars = bible.get("characters", {})
        char_names = set(chars.keys()) if isinstance(chars, dict) else {str(c.get("name", "")) for c in chars}
        ok = bible.get("channel_name") == "Zinker" and {"Zink", "Plum", "Boing", "Pebble"}.issubset(char_names)
        rec("series_bible.json", ok, f"channel={bible.get('channel_name')}, characters={sorted(char_names)}")
    except Exception as exc:
        rec("series_bible.json", False, str(exc))

    # 2. Playlists & Episodes
    try:
        pl_doc = _load_json(PLAYLISTS_FILE, "playlists.json")
        playlists = pl_doc.get("playlists") if isinstance(pl_doc.get("playlists"), list) else [pl_doc]
        names = [str(p.get("playlist_name") or p.get("title") or "") for p in playlists]
        rec("playlists.json", bool(names), f"playlists={names}")
    except Exception as exc:
        rec("playlists.json", False, str(exc))

    try:
        ep_doc = _load_json(EPISODES_FILE, "stickman_episodes.json")
        eps = ep_doc.get("episodes", [])
        errs = [
            f"EP{ep.get('episode_id')} slot={ep.get('slot')}"
            for ep in eps
            if ep.get("slot") not in SLOTS
        ]
        rec(
            "stickman_episodes.json",
            len(eps) > 0 and not errs,
            f"{len(eps)} episodes, quota={ep_doc.get('daily_quota', DAILY_QUOTA)}/day" if not errs else "; ".join(errs[:4]),
        )
    except Exception as exc:
        rec("stickman_episodes.json", False, str(exc))

    # 3. Strict ZINKER_* Env Isolation
    env_rep = check_zinker_env_vars()
    rec(
        "ZINKER_* Env Isolation",
        env_rep["isolated"],
        "Zero collisions with Tiny Genius" if env_rep["isolated"] else "; ".join(env_rep["isolation_collisions"]),
    )

    # 4. V2 Module Imports
    try:
        from zinker_v2.audio_engine import synthesize_v2_audio  # noqa: F401
        from zinker_v2.cinema_renderer import render_v2_cinema_episode  # noqa: F401
        from zinker_v2.flux_visuals import generate_scene_images  # noqa: F401
        from zinker_v2.metadata_builder import build_v2_metadata  # noqa: F401
        from zinker_v2.story_engine import generate_v2_story  # noqa: F401

        rec("Zinker V2 Modules", True, "story_engine, metadata_builder, flux_visuals, audio_engine, cinema_renderer OK")
    except Exception as exc:
        rec("Zinker V2 Modules", False, f"Import error: {exc}")

    # 5. AI Visuals & LLM Keys
    cf_acc = get_zinker_setting("ZINKER_CLOUDFLARE_ACCOUNT_ID", "")
    cf_tok = get_zinker_setting("ZINKER_CLOUDFLARE_API_TOKEN", "")
    cf_mod = get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell")
    rec(
        "Cloudflare FLUX Keys",
        bool(cf_acc and cf_tok),
        f"Configured (model={cf_mod})" if (cf_acc and cf_tok) else "Missing ZINKER_CLOUDFLARE_ACCOUNT_ID / TOKEN (fallback only)",
        warn_only=True,
    )

    groq_key = get_zinker_setting("ZINKER_GROQ_API_KEY", "")
    gem_key = get_zinker_setting("ZINKER_GEMINI_API_KEY", "")
    rec(
        "Zinker LLM Keys",
        bool(groq_key or gem_key),
        f"groq={'yes' if groq_key else 'no'}, gemini={'yes' if gem_key else 'no'}",
        warn_only=True,
    )

    # 6. Media & Python Deps
    ffmpeg_ok = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    rec("FFmpeg / FFprobe", ffmpeg_ok, "Found in PATH" if ffmpeg_ok else "Missing ffmpeg/ffprobe in PATH")

    try:
        import cv2  # noqa: F401
        import edge_tts  # noqa: F401
        from PIL import Image  # noqa: F401

        deps_ok = True
        deps_msg = "cv2, PIL, edge_tts importable"
    except Exception as exc:
        deps_ok = False
        deps_msg = str(exc)
    rec("Media Python Deps", deps_ok, deps_msg)

    # 7. Channel Locks
    yt_rep = verify_youtube_channel_lock(verify_live=False)
    rec(
        "YouTube Channel-Lock",
        yt_rep["ready_to_upload"],
        f"Ready (channel={yt_rep['expected_channel_id']})" if yt_rep["ready_to_upload"] else "; ".join(yt_rep["errors"]),
        warn_only=not yt_rep["collision_blocked"],
    )

    ig_rep = verify_instagram_lock(verify_live=False)
    rec(
        "Instagram Config",
        ig_rep["ready_to_upload"],
        f"Ready (mode={ig_rep['hosting_mode']})" if ig_rep["ready_to_upload"] else "; ".join(ig_rep["errors"]),
        warn_only=not ig_rep["collision_blocked"],
    )

    fails = sum(1 for st, _, _ in results if st == "FAIL")
    warns = sum(1 for st, _, _ in results if st == "WARN")
    passes = sum(1 for st, _, _ in results if st == "PASS")
    print(f"\nZinker V2 Preflight Summary: {passes} PASS, {warns} WARN, {fails} FAIL")
    return 1 if fails else 0


def process_v2_episode(
    ep: dict[str, Any],
    bible: dict[str, Any],
    dry_run: bool,
    render_only: bool,
    force: bool,
    logger: logging.Logger,
) -> bool:
    """Process one Zinker V2 episode. Returns True if episode state was modified."""
    from zinker_v2.metadata_builder import build_v2_metadata
    from zinker_v2.story_engine import generate_v2_story

    ep_id = int(ep["episode_id"])
    slot = str(ep.get("slot", "morning_0900"))
    title = str(ep.get("title", "Untitled"))
    status = str(ep.get("status", "pending"))
    video_path = _resolve_v2_video_path(ep)

    print(f"\n--- Zinker V2 Day {ep.get('day')} ({ep.get('scheduled_date')}) [{slot}] EP{ep_id:02d}: {title} (status={status}) ---")

    if dry_run:
        story = generate_v2_story(ep, bible)
        meta = build_v2_metadata(ep, story)
        yt_rep = verify_youtube_channel_lock(verify_live=False)
        ig_rep = verify_instagram_lock(verify_live=False)
        print(f"  [dry-run] Output target : {video_path.relative_to(REPO_ROOT).as_posix()} ({WIDTH}x{HEIGHT}@{FPS}fps)")
        print(
            f"  [dry-run] Story scenes  : {len(story.get('scenes', []))} beats "
            f"| critic={story.get('critic_score', 'n/a')} | hook='{story.get('hook', '')[:60]}'"
        )
        print(f"  [dry-run] YT title      : {meta.get('youtube_title', '')}")
        print(f"  [dry-run] YouTube upload: {'READY' if yt_rep['ready_to_upload'] else 'NOT READY (' + '; '.join(yt_rep['errors']) + ')'}")
        print(f"  [dry-run] IG Reel upload: {'READY' if ig_rep['ready_to_upload'] else 'NOT READY (' + '; '.join(ig_rep['errors']) + ')'}")
        _log_event("v2.episode.dry_run", "dry_run", ep_id, slot, {"title": title, "scenes": len(story.get("scenes", []))})
        return False

    modified = False
    story: dict[str, Any] | None = None

    if force:
        for stale_k in (
            "youtube_url",
            "instagram_url",
            "facebook_url",
            "postponed_reason",
            "storage_video_url",
            "cloudinary_public_id",
        ):
            ep.pop(stale_k, None)
        ep["status"] = "pending"
        status = "pending"
        modified = True
        print(f"  [force] Reset Zinker EP{ep_id:02d} for fresh cloud regeneration and Cloudinary overwrite.")

    def _postpone_episode(reason: str, keep_generated: bool = False) -> bool:
        try:
            cur_d = dt.date.fromisoformat(str(ep.get("scheduled_date") or get_ist_now().date().isoformat()))
        except Exception:
            cur_d = get_ist_now().date()
        next_d = max(get_ist_now().date(), cur_d) + dt.timedelta(days=1)
        ep["scheduled_date"] = next_d.isoformat()
        if not keep_generated or ep.get("status") not in {"generated", "uploaded"}:
            ep["status"] = "pending"
        ep["postponed_reason"] = reason
        ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
        logger.warning("Postponed EP%02d [%s] -> %s: %s", ep_id, slot, next_d.isoformat(), reason)
        _log_event("v2.episode.postponed", "postponed", ep_id, slot, {"new_scheduled_date": next_d.isoformat(), "reason": reason})
        print(f"  [postponed] Rescheduled EP{ep_id:02d} to {next_d.isoformat()} (never posting unfinished/partial shorts): {reason}")
        return True

    raw_targets = ep.get("upload_targets")
    if isinstance(raw_targets, (list, tuple, set)):
        enabled_targets = {str(t).strip().lower() for t in raw_targets if str(t).strip()}
    elif isinstance(raw_targets, str) and raw_targets.strip():
        enabled_targets = {t.strip().lower() for t in raw_targets.split(",") if t.strip()}
    else:
        enabled_targets = {"yt", "ig", "fb"}

    yt_enabled = ("yt" in enabled_targets or "youtube" in enabled_targets) and (bool(ep.get("youtube_url")) or bool(get_zinker_setting("ZINKER_YOUTUBE_CHANNEL_ID", "")))
    ig_enabled = ("ig" in enabled_targets or "instagram" in enabled_targets) and (bool(ep.get("instagram_url")) or bool(get_zinker_setting("ZINKER_IG_USER_ID", "")))
    fb_enabled = ("fb" in enabled_targets or "facebook" in enabled_targets) and (bool(ep.get("facebook_url")) or bool(get_zinker_setting("ZINKER_FB_PAGE_ID", "")))

    need_yt = yt_enabled and not bool(ep.get("youtube_url"))
    need_ig = ig_enabled and not bool(ep.get("instagram_url"))
    need_fb = fb_enabled and not bool(ep.get("facebook_url"))

    ig_live = {"ready_to_upload": False, "errors": []}
    fb_live = {"ready_to_upload": False, "errors": []}
    if not render_only:
        if need_ig:
            ig_live = verify_instagram_lock(verify_live=True)
        if need_fb:
            from stickman.uploaders.instagram_stickman import check_zinker_facebook_config

            fb_live = check_zinker_facebook_config(verify_live=True)

    has_cld_url = "res.cloudinary.com" in str(ep.get("storage_video_url") or "")
    need_local_mp4 = force or status == "pending" or need_yt or (need_fb and bool(fb_live.get("ready_to_upload"))) or not has_cld_url

    if not force and not video_path.exists() and ep.get("status") in {"generated", "scheduled"} and ep.get("storage_video_url") and need_local_mp4:
        try:
            import requests as _req

            dl = _req.get(str(ep["storage_video_url"]), timeout=120)
            if dl.ok and len(dl.content) > 100_000:
                video_path.parent.mkdir(parents=True, exist_ok=True)
                video_path.write_bytes(dl.content)
                print(f"  [cloud-cache] Downloaded pre-generated MP4 from cloud storage -> {video_path.name}")
        except Exception as dl_exc:
            logger.warning("Could not download Zinker storage_video_url (%s); regenerating.", dl_exc)

    just_rendered = False
    if force or status == "pending" or (not video_path.exists() and not has_cld_url):
        from zinker_v2.flux_visuals import ZinkerVisualPostponeError
        from zinker_v2.story_engine import ZinkerScriptPostponeError

        try:
            rendered_path, story = render_v2_episode(ep, bible=bible, logger=logger)
        except (ZinkerVisualPostponeError, ZinkerScriptPostponeError) as post_exc:
            return _postpone_episode(str(post_exc))

        just_rendered = True
        video_path = rendered_path
        rel_path = video_path.relative_to(REPO_ROOT).as_posix()
        ep["video_path"] = rel_path
        ep["v2_video_path"] = rel_path
        ep["engine"] = "zinker_v2"
        ep.pop("postponed_reason", None)
        if ep.get("status") == "pending":
            ep["status"] = "generated"
        ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
        modified = True
        ok, msg = verify_video_specs(video_path)
        print(f"  [render] {msg} | critic={story.get('critic_score', 'n/a')}")
        _log_event("v2.episode.rendered", "ok" if ok else "error", ep_id, slot, {"video_path": rel_path, "spec": msg})
    elif video_path.exists():
        ok, msg = verify_video_specs(video_path)
        print(f"  [verify] {msg}")
        if not ok:
            return modified
    elif has_cld_url and not need_local_mp4:
        print("  [cloudinary] Reusing persisted Zinker Cloudinary MP4 for Meta reel retry.")

    snapshot_dir = V2_LOGS_DIR / f"ep_{ep_id:02d}_keyframes"
    if just_rendered or not ep.get("visual_verified") or snapshot_dir.exists():
        if story is None:
            from zinker_v2.story_engine import ZinkerScriptPostponeError

            try:
                story = generate_v2_story(ep, bible)
            except ZinkerScriptPostponeError as post_exc:
                return _postpone_episode(str(post_exc))

        from zinker_v2.flux_visuals import verify_episode_visuals

        vis_ok, vis_msg = verify_episode_visuals(
            ep_id=ep_id,
            expected_scenes=len(story.get("scenes") or []),
            snapshot_dir=snapshot_dir,
        )
        if not vis_ok:
            _log_event("v2.visual_gate.blocked", "blocked", ep_id, slot, {"reason": vis_msg})
            return _postpone_episode(f"Visual gate blocked: {vis_msg}")
        ep["visual_verified"] = True
        modified = True
        print(f"  [visual-gate] {vis_msg}")

    # Persist generated MP4 directly to Zinker Cloudinary (replaces cleanly on regeneration)
    cld_url: str | None = None
    need_cld_upload = force or "res.cloudinary.com" not in str(ep.get("storage_video_url") or "")
    if need_cld_upload and video_path.exists():
        try:
            from stickman.uploaders.instagram_stickman import upload_zinker_episode_to_cloudinary

            cld_url = upload_zinker_episode_to_cloudinary(ep, video_path, overwrite=True)
            if cld_url:
                ep["storage_video_url"] = cld_url
                modified = True
                print(f"  [cloudinary] Stored Zinker MP4: {cld_url}")
        except Exception as cld_exc:
            logger.warning("Zinker Cloudinary persistence skipped (%s).", cld_exc)

    try:
        from stickman.uploaders.supabase_zinker import can_write, record_zinker_run, sync_zinker_media

        if can_write():
            if not cld_url and not ep.get("storage_video_url"):
                storage_url = sync_zinker_media(ep, video_path)
                if storage_url:
                    ep["storage_video_url"] = storage_url
                    modified = True
            record_zinker_run("v2.episode.rendered", ep_id, slot, "ok", {"video_path": ep.get("video_path"), "storage_video_url": ep.get("storage_video_url")})
    except Exception:
        pass

    if render_only:
        print("  [render-only] Skipping live uploads.")
        return modified

    meta = build_v2_metadata(ep, story or {})
    if ep.get("youtube_title"):
        meta["youtube_title"] = str(ep["youtube_title"]).strip()
    if ep.get("youtube_description"):
        meta["youtube_description"] = str(ep["youtube_description"]).strip()
    if isinstance(ep.get("youtube_tags"), list) and ep["youtube_tags"]:
        meta["youtube_tags"] = [str(t).strip() for t in ep["youtube_tags"] if str(t).strip()]
    if ep.get("instagram_caption"):
        meta["instagram_caption"] = str(ep["instagram_caption"]).strip()

    # Channel-locked per-platform independent uploads:
    # YouTube/IG/FB upload as soon as each platform accepts; incomplete episodes stay in Cloudinary.
    if need_yt:
        yt_lock = verify_youtube_channel_lock(verify_live=True)
        if not yt_lock.get("ready_to_upload"):
            err_msg = "; ".join(yt_lock.get("errors") or ["Channel lock check failed"])
            print(f"  [youtube] Blocked by ZINKER_* channel lock: {err_msg}")
            _log_event("v2.youtube.blocked", "blocked", ep_id, slot, {"error": err_msg})
        else:
            try:
                from stickman.uploaders.youtube_stickman import (
                    ensure_zinker_playlist_and_add,
                    upload_zinker_short,
                )

                yt_privacy = "public"
                publish_at = None
                made_for_kids = False
                yt_res = upload_zinker_short(
                    video_path=video_path,
                    title=meta["youtube_title"],
                    description=meta["youtube_description"],
                    tags=meta.get("youtube_tags"),
                    privacy_status=yt_privacy,
                    publish_at=publish_at,
                    made_for_kids=made_for_kids,
                )
                ep["youtube_url"] = yt_res["url"]
                ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                modified = True
                print(f"  [youtube] Uploaded to Zinker: {yt_res['url']}")
                _log_event("v2.youtube.upload", "ok", ep_id, slot, {"url": yt_res["url"]})
                try:
                    pl_id = ensure_zinker_playlist_and_add(ep, yt_res["video_id"], playlists_path=PLAYLISTS_FILE)
                    if pl_id:
                        ep["youtube_playlist_id"] = pl_id
                        print(f"  [youtube] Added to Zinker playlist ({pl_id})")
                except Exception as pl_exc:
                    logger.warning("Zinker playlist update skipped: %s", pl_exc)
            except Exception as exc:
                logger.error("Zinker V2 YouTube upload skipped/failed: %s", exc)
                _log_event("v2.youtube.upload", "error", ep_id, slot, {"error": str(exc)})
                print(f"  [youtube] Skipped/Error: {exc}")

    defer_social_until_pub = False

    # Channel-locked Instagram Reel upload
    if not defer_social_until_pub and need_ig:
        if ig_live.get("ready_to_upload"):
            try:
                from stickman.uploaders.instagram_stickman import upload_zinker_reel

                cld_existing = str(ep.get("storage_video_url") or "").strip()
                ig_res = upload_zinker_reel(
                    video_path=video_path if video_path.exists() else None,
                    caption=meta["instagram_caption"],
                    video_url=cld_existing if "res.cloudinary.com" in cld_existing else None,
                )
                ep["instagram_url"] = ig_res["url"]
                ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                modified = True
                print(f"  [instagram] Uploaded Reel: {ig_res['url']}")
                _log_event("v2.instagram.upload", "ok", ep_id, slot, {"url": ig_res["url"]})
            except Exception as exc:
                logger.error("Zinker V2 IG upload failed: %s", exc)
                _log_event("v2.instagram.upload", "error", ep_id, slot, {"error": str(exc)})
                print(f"  [instagram] Error: {exc}")
        else:
            print(f"  [instagram] Pending retry (kept in Cloudinary): {'; '.join(ig_live.get('errors') or ['unavailable'])}")

    # Channel-locked Facebook Page Reel upload
    if not defer_social_until_pub and need_fb:
        from stickman.uploaders.instagram_stickman import upload_zinker_fb_reel

        if fb_live.get("ready_to_upload"):
            try:
                fb_res = upload_zinker_fb_reel(
                    video_path=video_path,
                    description=meta.get("facebook_caption") or meta["instagram_caption"],
                    title=meta["youtube_title"],
                )
                ep["facebook_url"] = fb_res["url"]
                ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
                modified = True
                print(f"  [facebook] Uploaded Reel: {fb_res['url']}")
                _log_event("v2.facebook.upload", "ok", ep_id, slot, {"url": fb_res["url"]})
            except Exception as exc:
                logger.error("Zinker V2 FB upload failed: %s", exc)
                _log_event("v2.facebook.upload", "error", ep_id, slot, {"error": str(exc)})
                print(f"  [facebook] Error: {exc}")
        else:
            print(f"  [facebook] Pending retry (kept in Cloudinary): {'; '.join(fb_live.get('errors') or ['unavailable'])}")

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
    if not missing_platforms and (has_yt or has_ig or has_fb) and not defer_social_until_pub:
        ep["status"] = "uploaded"
        ep.pop("postponed_reason", None)
        if ep.get("cloudinary_public_id") or "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
            try:
                from stickman.uploaders.instagram_stickman import delete_zinker_episode_from_cloudinary

                if delete_zinker_episode_from_cloudinary(ep):
                    print(f"  [cloudinary] Deleted EP{ep_id:02d} from Zinker Cloudinary after all platforms succeeded.")
            except Exception as del_exc:
                logger.warning("Zinker Cloudinary cleanup failed for EP%02d: %s", ep_id, del_exc)
        ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
        modified = True
    elif has_yt or has_ig or has_fb or ep.get("storage_video_url"):
        ep["status"] = "scheduled" if (defer_social_until_pub and has_yt) else "generated"
        reason_note = f"Retained in Zinker Cloudinary for auto-retry ({', '.join(missing_platforms)} pending)"
        if ep.get("postponed_reason") != reason_note:
            ep["postponed_reason"] = reason_note
            ep["updated_at"] = get_ist_now().isoformat(timespec="seconds")
            modified = True

    return modified


def main() -> None:
    load_zinker_env()
    parser = argparse.ArgumentParser(description="Zinker V2 AI Cinema Shorts & Reels CLI runner.")
    parser.add_argument("--preflight", action="store_true", help="Run Zinker V2 data, isolation, AI key, and tool checks")
    parser.add_argument("--auth-check", action="store_true", help="Verify ZINKER_* env & YouTube channel lock")
    parser.add_argument("--dry-run", action="store_true", help="Preview story beats, critic score, and metadata without rendering")
    parser.add_argument("--render-only", action="store_true", help="Render & verify MP4 locally without uploading")
    parser.add_argument("--live", action="store_true", help="Execute live rendering and channel-locked uploads")
    parser.add_argument("--ep", type=int, default=None, help="Target a specific episode_id (e.g., 1)")
    parser.add_argument("--day", type=int, default=None, help="Target schedule day number")
    parser.add_argument("--date", type=str, default=None, help="Target scheduled date (YYYY-MM-DD)")
    parser.add_argument(
        "--slot",
        choices=["all", "morning_0900", "afternoon_1430", "evening_2000"],
        default="all",
        help="Target slot filter",
    )
    parser.add_argument("--catch-up", action="store_true", help="Process incomplete episodes scheduled <= target date")
    parser.add_argument("--sync-insights", action="store_true", help="Collect live YT/IG/FB analytics & comments to adapt Content Brain")
    parser.add_argument("--sync-playlists", action="store_true", help="Sync Zinker YouTube playlists")
    parser.add_argument("--status", action="store_true", help="Print Zinker episode catalog summary")
    parser.add_argument("--force", action="store_true", help="Force re-render even if output MP4 already exists")
    parser.add_argument("--custom-storyline", type=str, default="", help="Override storyline/prompt for the selected episode")
    parser.add_argument("--setting-hint", type=str, default="", help="Optional setting hint for AI scene generation")
    args = parser.parse_args()

    if args.preflight:
        sys.exit(run_preflight())

    if args.auth_check:
        report = run_auth_check(verify_live=True)
        print(json.dumps(report, indent=2))
        sys.exit(2 if report["collision_detected"] else 0)

    if args.sync_playlists:
        from stickman.uploaders.youtube_stickman import sync_zinker_playlists

        print(json.dumps(sync_zinker_playlists(EPISODES_FILE, PLAYLISTS_FILE), indent=2))
        return

    if args.sync_insights:
        from zinker_v2.insights_engine import sync_zinker_insights

        res = sync_zinker_insights(apply_to_queue=True, dry_run=args.dry_run)
        print(
            json.dumps(
                {
                    "updated_at": res["updated_at"],
                    "youtube_videos": res["youtube"]["videos_count"],
                    "ig_media": res["instagram"]["media_count"],
                    "fb_videos": res["facebook"]["videos_count"],
                    "comments_collected": len(res["recent_comments"]),
                    "top_performing_track": res["top_performing_track"],
                    "dynamic_guidance": res["dynamic_guidance"],
                },
                indent=2,
            )
        )
        return

    state = _load_json(EPISODES_FILE, "stickman_episodes.json")
    bible = _load_json(BIBLE_FILE, "series_bible.json")
    episodes: list[dict[str, Any]] = state.get("episodes", [])
    logger = _get_logger()

    if args.status:
        counts: dict[str, int] = {}
        for ep in episodes:
            st = str(ep.get("status", "pending"))
            counts[st] = counts.get(st, 0) + 1
        print(f"Zinker Catalog: {len(episodes)} episodes | quota={state.get('daily_quota', DAILY_QUOTA)}/day | {counts}")
        return

    if args.dry_run:
        dry_run = True
    elif args.live or args.render_only:
        dry_run = False
    else:
        dry_run = get_zinker_setting("ZINKER_DRY_RUN", "true").lower() in {"1", "true", "yes"}

    now_ist = get_ist_now()
    target_date = dt.date.fromisoformat(args.date) if args.date else now_ist.date()

    # Auto-sync live analytics & audience comments before batch/live runs so scripts dynamically adapt
    if not dry_run and not args.render_only:
        try:
            from zinker_v2.insights_engine import sync_zinker_insights

            sync_zinker_insights(apply_to_queue=True, dry_run=False)
            state = _load_json(EPISODES_FILE, "stickman_episodes.json")
            episodes = state.get("episodes", [])
        except Exception as ins_exc:
            logger.warning("Non-fatal Zinker insights sync skipped: %s", ins_exc)

    if args.ep is not None:
        selected = [
            ep
            for ep in episodes
            if int(ep.get("episode_id", 0)) == args.ep and (args.slot == "all" or ep.get("slot") == args.slot)
        ]
    elif args.day is not None:
        selected = [
            ep
            for ep in episodes
            if int(ep.get("day", 0)) == args.day and (args.slot == "all" or ep.get("slot") == args.slot)
        ]
    elif args.catch_up:
        cutoff = target_date.isoformat()
        horizon = now_ist + dt.timedelta(minutes=20)
        selected = [
            ep
            for ep in episodes
            if str(ep.get("scheduled_date", "")) <= cutoff
            and ep.get("status") != "uploaded"
            and (
                args.slot == "all"
                or ep.get("slot") == args.slot
                or _slot_publish_dt(str(ep.get("scheduled_date")), str(ep.get("slot")), ep) <= horizon
            )
            and _slot_publish_dt(str(ep.get("scheduled_date")), str(ep.get("slot")), ep) <= horizon
        ]
    else:
        t_iso = target_date.isoformat()
        selected = [
            ep
            for ep in episodes
            if str(ep.get("scheduled_date", "")) == t_iso and (args.slot == "all" or ep.get("slot") == args.slot)
        ]

    if not selected and dry_run and episodes:
        print(f"[dry-run] No episodes scheduled for {target_date.isoformat()} (slot={args.slot}); previewing EP01.")
        selected = [episodes[0]]

    if not selected:
        print(f"No matching Zinker episodes found (date={target_date.isoformat()}, slot={args.slot}, ep={args.ep}).")
        return

    has_custom = bool(args.custom_storyline.strip() or args.setting_hint.strip())
    force_render = bool(args.force or has_custom)

    modified = False
    for ep in selected:
        target_ep = dict(ep) if has_custom else ep
        if args.custom_storyline.strip():
            target_ep["custom_storyline"] = args.custom_storyline.strip()
        if args.setting_hint.strip():
            target_ep["setting_hint"] = args.setting_hint.strip()

        if process_v2_episode(
            target_ep,
            bible=bible,
            dry_run=dry_run,
            render_only=args.render_only,
            force=force_render,
            logger=logger,
        ):
            if not has_custom:
                modified = True

    if modified and not dry_run:
        _save_state_safely(state)
        print(f"\nUpdated {EPISODES_FILE.relative_to(REPO_ROOT).as_posix()}")
    elif dry_run:
        print("\n[dry-run] Complete. No files or remote APIs were modified.")


if __name__ == "__main__":
    main()
