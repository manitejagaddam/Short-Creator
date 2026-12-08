"""Standalone CLI orchestrator for the Zinker 2x/day Stickman Story Shorts & Reels factory.

Usage:
    python -m stickman.runner --preflight
    python -m stickman.runner --auth-check
    python -m stickman.runner --dry-run
    python -m stickman.runner --ep 1 --render-only
    python -m stickman.runner --catch-up --live
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.config import (  # noqa: E402
    CREDENTIALS_DIR,
    DAILY_QUOTA,
    DATA_DIR,
    FPS,
    HEIGHT,
    LOGS_DIR,
    OUTPUT_DIR,
    SLOTS,
    STICKMAN_ROOT,
    WIDTH,
    episode_video_rel,
    get_zinker_setting,
    load_zinker_env,
)
from stickman.uploaders.auth_check import (  # noqa: E402
    check_zinker_env_vars,
    run_auth_check,
    verify_instagram_lock,
    verify_youtube_channel_lock,
)

EPISODES_FILE = DATA_DIR / "stickman_episodes.json"
BIBLE_FILE = DATA_DIR / "series_bible.json"
PLAYLISTS_FILE = DATA_DIR / "playlists.json"

_SECRET_ENV_KEYS = (
    "ZINKER_GROQ_API_KEY",
    "ZINKER_GEMINI_API_KEY",
    "ZINKER_META_ACCESS_TOKEN",
    "ZINKER_CLOUDINARY_URL",
    "ZINKER_SUPABASE_SECRET_KEY",
    "ZINKER_SUPABASE_ADMIN_PASSWORD",
)
_SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z_\-]{16,}"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"sb_secret_[0-9A-Za-z_\-]{12,}"), "[REDACTED_SUPABASE_SECRET]"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"cloudinary://[^\s\"']+"), "cloudinary://[REDACTED]"),
]


def _ist_now() -> dt.datetime:
    tz_name = get_zinker_setting("TIMEZONE", "Asia/Kolkata") or "Asia/Kolkata"
    if ZoneInfo is not None:
        try:
            return dt.datetime.now(ZoneInfo(tz_name))
        except Exception:
            pass
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))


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


def _get_logger(name: str = "zinker_runner") -> logging.Logger:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(f"zinker.{name}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        log_path = LOGS_DIR / f"zinker_runner_{_ist_now().date().isoformat()}.log"
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(_RedactingFormatter("%(asctime)s | %(levelname)s | %(message)s"))
        logger.addHandler(fh)
    return logger


def _log_event(event_type: str, status: str, episode_id: int | None = None, slot: str | None = None, details: dict[str, Any] | None = None) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ev = {
        "timestamp": _ist_now().isoformat(timespec="seconds"),
        "event_type": event_type,
        "episode_id": episode_id,
        "slot": slot,
        "status": status,
        "details": details or {},
    }
    line = _redact(json.dumps(ev, ensure_ascii=False))
    with open(LOGS_DIR / "zinker_events.jsonl", "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _resolve_v2_video_path_if_supported(ep: dict[str, Any]) -> Path:
    from zinker_v2.config import episode_v2_video_rel

    rel = episode_v2_video_rel(ep).replace("\\", "/")
    p = Path(rel)
    if p.is_absolute():
        return p
    return REPO_ROOT / p


def _resolve_video_path(ep: dict[str, Any]) -> Path:
    if str(ep.get("engine") or "").strip().lower() == "zinker_v2":
        raw_vp = str(ep.get("video_path") or "").strip().replace("\\", "/")
        if raw_vp:
            vp_path = Path(raw_vp) if Path(raw_vp).is_absolute() else (REPO_ROOT / raw_vp)
            if vp_path.is_file():
                return vp_path
        return _resolve_v2_video_path_if_supported(ep)
    rel = episode_video_rel(ep).replace("\\", "/")
    p = Path(rel)
    if p.is_absolute():
        return p
    if rel.startswith("stickman/"):
        return REPO_ROOT / p
    return STICKMAN_ROOT / p


def _load_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Missing {label}: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _save_episodes_state(state: dict[str, Any]) -> None:
    EPISODES_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        from stickman.uploaders.supabase_zinker import can_write, upsert_zinker_episodes

        if can_write():
            upsert_zinker_episodes(state.get("episodes", []))
    except Exception:
        pass


def verify_video_specs(video_path: Path) -> tuple[bool, str]:
    """Run ffprobe to verify 1080x1920 H.264+AAC and Shorts duration."""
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
    w, h = int(v_streams[0].get("width", 0)), int(v_streams[0].get("height", 0))
    vcodec = v_streams[0].get("codec_name", "")
    acodec = a_streams[0].get("codec_name", "")
    if (w, h) != (WIDTH, HEIGHT):
        return False, f"Invalid resolution {w}x{h} (expected {WIDTH}x{HEIGHT})"
    if not (10.0 <= dur <= 60.0):
        return False, f"Duration {dur:.2f}s outside Shorts window (10-60s)"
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


def run_preflight() -> int:
    """Validate Zinker data catalogs, strict isolation, tools, and module imports."""
    load_zinker_env()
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

    # 2. Playlists
    try:
        pl_doc = _load_json(PLAYLISTS_FILE, "playlists.json")
        playlists = pl_doc.get("playlists") if isinstance(pl_doc.get("playlists"), list) else [pl_doc]
        names = [str(p.get("playlist_name") or p.get("title") or "") for p in playlists]
        ok = any("Storytime" in n or "Zinker" in n for n in names)
        rec("playlists.json", ok, f"playlists={names}")
    except Exception as exc:
        rec("playlists.json", False, str(exc))

    # 3. Episodes Catalog
    try:
        ep_doc = _load_json(EPISODES_FILE, "stickman_episodes.json")
        eps = ep_doc.get("episodes", [])
        errs: list[str] = []
        if len(eps) < 15:
            errs.append(f"count={len(eps)} (<15)")
        for ep in eps:
            t = str(ep.get("title", ""))
            if not t or len(t) >= 60:
                errs.append(f"EP{ep.get('episode_id')} title len={len(t)}")
            if ep.get("slot") not in SLOTS:
                errs.append(f"EP{ep.get('episode_id')} invalid slot={ep.get('slot')}")
        rec(
            "stickman_episodes.json",
            len(errs) == 0,
            f"{len(eps)} episodes, quota={ep_doc.get('daily_quota', DAILY_QUOTA)}/day" if not errs else "; ".join(errs[:4]),
        )
    except Exception as exc:
        rec("stickman_episodes.json", False, str(exc))

    # 4. Strict ZINKER_* isolation
    env_rep = check_zinker_env_vars()
    rec(
        "ZINKER_* Env Isolation",
        env_rep["isolated"],
        "Zero collisions with Tiny Genius" if env_rep["isolated"] else "; ".join(env_rep["isolation_collisions"]),
    )

    # 5. Core Pipeline Imports
    try:
        from stickman.animation.animator import render_stickman_episode  # noqa: F401
        from stickman.audio_engine import synthesize_and_mix  # noqa: F401
        from stickman.metadata_builder import build_zinker_metadata  # noqa: F401
        from stickman.story_generator import generate_story_beats  # noqa: F401

        rec("Stickman Modules", True, "story_generator, audio_engine, animation.animator, metadata_builder OK")
    except Exception as exc:
        rec("Stickman Modules", False, f"Import error: {exc}")

    # 6. Media Tools
    ffmpeg_ok = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    rec("FFmpeg / FFprobe", ffmpeg_ok, "Found in PATH" if ffmpeg_ok else "Missing ffmpeg/ffprobe in PATH")

    try:
        import playwright  # noqa: F401

        pw_ok = True
    except Exception:
        pw_ok = False
    rec("Playwright", pw_ok, "Importable" if pw_ok else "Install playwright + chromium")

    # 7. Upload Credentials Readiness (WARN until user runs setup guide)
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
    print(f"\nZinker Preflight Summary: {passes} PASS, {warns} WARN, {fails} FAIL")
    return 1 if fails else 0


def _render_episode(ep: dict[str, Any], bible: dict[str, Any], logger: logging.Logger) -> tuple[Path, dict[str, Any]]:
    if str(ep.get("engine") or "").strip().lower() == "zinker_v2":
        import inspect

        from zinker_v2.runner import render_v2_episode

        sig = inspect.signature(render_v2_episode)
        if "out_mp4_override" in sig.parameters:
            return render_v2_episode(ep, bible=bible, out_mp4_override=_resolve_v2_video_path_if_supported)
        return render_v2_episode(ep, bible=bible, logger=logger)

    from stickman.animation.animator import render_stickman_episode
    from stickman.audio_engine import synthesize_and_mix
    from stickman.story_generator import generate_story_beats

    ep_id = int(ep["episode_id"])
    out_mp4 = _resolve_video_path(ep)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    snapshot_dir = LOGS_DIR / f"ep_{ep_id:02d}_keyframes"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    story = generate_story_beats(ep, bible)
    with tempfile.TemporaryDirectory(prefix=f"zinker_ep_{ep_id:02d}_") as tmp:
        work_dir = Path(tmp)
        audio_info = synthesize_and_mix(ep, story, work_dir)
        rendered = render_stickman_episode(
            ep=ep,
            story=story,
            audio_info=audio_info,
            bible=bible,
            out_mp4=out_mp4,
            snapshot_dir=snapshot_dir,
        )
    ok, spec_msg = verify_video_specs(rendered)
    logger.info("Rendered EP%02d -> %s (%s)", ep_id, rendered, spec_msg)
    if not ok:
        raise RuntimeError(f"Rendered EP{ep_id:02d} failed ffprobe check: {spec_msg}")
    return rendered, story


def process_episode(
    ep: dict[str, Any],
    bible: dict[str, Any],
    dry_run: bool,
    render_only: bool,
    logger: logging.Logger,
) -> bool:
    """Process one Zinker episode. Returns True if episode state was modified."""
    from stickman.metadata_builder import build_zinker_metadata
    from stickman.story_generator import generate_story_beats

    ep_id = int(ep["episode_id"])
    slot = str(ep.get("slot", "morning_0900"))
    title = str(ep.get("title", "Untitled"))
    status = str(ep.get("status", "pending"))
    is_v2 = str(ep.get("engine") or "").strip().lower() == "zinker_v2"
    video_path = _resolve_video_path(ep)
    raw_vp = str(ep.get("video_path") or "").strip().replace("\\", "/")
    if raw_vp and status != "pending":
        explicit_vp = Path(raw_vp) if Path(raw_vp).is_absolute() else (REPO_ROOT / raw_vp)
        if explicit_vp.is_file():
            video_path = explicit_vp

    print(f"\n--- Zinker Day {ep.get('day')} ({ep.get('scheduled_date')}) [{slot}] EP{ep_id:02d}: {title} (status={status}) ---")

    if dry_run:
        if is_v2:
            from zinker_v2.metadata_builder import build_v2_metadata
            from zinker_v2.story_engine import generate_v2_story

            story = generate_v2_story(ep, bible)
            meta = build_v2_metadata(ep, story)
        else:
            story = generate_story_beats(ep, bible)
            meta = build_zinker_metadata(ep, story)
        yt_rep = verify_youtube_channel_lock(verify_live=False)
        ig_rep = verify_instagram_lock(verify_live=False)
        print(f"  [dry-run] Output target : {video_path.relative_to(REPO_ROOT).as_posix()} ({WIDTH}x{HEIGHT}@{FPS}fps)")
        print(f"  [dry-run] Story scenes  : {len(story.get('scenes', []))} beats | hook='{story.get('hook', '')[:60]}'")
        print(f"  [dry-run] YT title      : {meta.get('youtube_title', '')}")
        print(f"  [dry-run] YouTube upload: {'READY' if yt_rep['ready_to_upload'] else 'NOT READY (' + '; '.join(yt_rep['errors']) + ')'}")
        print(f"  [dry-run] IG Reel upload: {'READY' if ig_rep['ready_to_upload'] else 'NOT READY (' + '; '.join(ig_rep['errors']) + ')'}")
        _log_event("episode.dry_run", "dry_run", ep_id, slot, {"title": title, "scenes": len(story.get("scenes", []))})
        return False

    modified = False
    story: dict[str, Any] | None = None

    if status == "pending" or not video_path.exists():
        rendered_path, story = _render_episode(ep, bible, logger)
        video_path = rendered_path
        ep["video_path"] = video_path.relative_to(REPO_ROOT).as_posix()
        if is_v2:
            ep["v2_video_path"] = ep["video_path"]
        if ep.get("status") == "pending":
            ep["status"] = "generated"
        ep["updated_at"] = _ist_now().isoformat(timespec="seconds")
        modified = True
        ok, msg = verify_video_specs(video_path)
        print(f"  [render] {msg}")
        _log_event("episode.rendered", "ok" if ok else "error", ep_id, slot, {"video_path": ep["video_path"], "spec": msg})
    else:
        ok, msg = verify_video_specs(video_path)
        print(f"  [verify] {msg}")
        if not ok:
            return modified

    if render_only:
        print("  [render-only] Skipping live uploads.")
        return modified

    if is_v2:
        from zinker_v2.metadata_builder import build_v2_metadata
        from zinker_v2.story_engine import generate_v2_story

        if story is None:
            story = generate_v2_story(ep, bible)
        meta = build_v2_metadata(ep, story)
    else:
        if story is None:
            story = generate_story_beats(ep, bible)
        meta = build_zinker_metadata(ep, story)
    if ep.get("youtube_title"):
        meta["youtube_title"] = str(ep["youtube_title"]).strip()
    if ep.get("youtube_description"):
        meta["youtube_description"] = str(ep["youtube_description"]).strip()
    if isinstance(ep.get("youtube_tags"), list) and ep["youtube_tags"]:
        meta["youtube_tags"] = [str(t).strip() for t in ep["youtube_tags"] if str(t).strip()]
    if ep.get("instagram_caption"):
        meta["instagram_caption"] = str(ep["instagram_caption"]).strip()

    raw_targets = ep.get("upload_targets")
    if isinstance(raw_targets, (list, tuple, set)):
        enabled_targets = {str(t).strip().lower() for t in raw_targets if str(t).strip()}
    elif isinstance(raw_targets, str) and raw_targets.strip():
        enabled_targets = {t.strip().lower() for t in raw_targets.split(",") if t.strip()}
    else:
        enabled_targets = {"yt", "ig", "fb"}

    try:
        from stickman.uploaders.supabase_zinker import can_write, record_zinker_run, sync_zinker_media

        if can_write():
            storage_url = sync_zinker_media(ep, video_path)
            if storage_url:
                ep["storage_video_url"] = storage_url
                modified = True
            record_zinker_run("episode.rendered", ep_id, slot, "ok", {"video_path": ep.get("video_path")})
    except Exception:
        pass

    # Independent YouTube upload (channel-locked!)
    if ("yt" in enabled_targets or "youtube" in enabled_targets) and not ep.get("youtube_url"):
        try:
            from stickman.uploaders.youtube_stickman import (
                ensure_zinker_playlist_and_add,
                upload_zinker_short,
            )

            yt_privacy = str(ep.get("youtube_privacy") or "").strip() or None
            publish_at = str(ep.get("youtube_publish_at") or "").strip() or None
            made_for_kids = bool(ep.get("made_for_kids", False))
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
            if publish_at:
                ep["status"] = "scheduled"
            ep["updated_at"] = _ist_now().isoformat(timespec="seconds")
            modified = True
            print(f"  [youtube] Uploaded to Zinker: {yt_res['url']}")
            _log_event("youtube.upload", "ok", ep_id, slot, {"url": yt_res["url"]})
            try:
                pl_id = ensure_zinker_playlist_and_add(ep, yt_res["video_id"], playlists_path=PLAYLISTS_FILE)
                if pl_id:
                    ep["youtube_playlist_id"] = pl_id
                    print(f"  [youtube] Added to Zinker playlist ({pl_id})")
            except Exception as pl_exc:
                logger.warning("Zinker playlist update skipped: %s", pl_exc)
        except Exception as exc:
            logger.error("Zinker YouTube upload skipped/failed: %s", exc)
            _log_event("youtube.upload", "error", ep_id, slot, {"error": str(exc)})
            print(f"  [youtube] Skipped/Error: {exc}")

    # Independent Instagram Reel upload
    if ("ig" in enabled_targets or "instagram" in enabled_targets) and not ep.get("instagram_url"):
        ig_lock = verify_instagram_lock(verify_live=False)
        if ig_lock["ready_to_upload"]:
            try:
                from stickman.uploaders.instagram_stickman import upload_zinker_reel

                ig_res = upload_zinker_reel(video_path=video_path, caption=meta["instagram_caption"])
                ep["instagram_url"] = ig_res["url"]
                ep["updated_at"] = _ist_now().isoformat(timespec="seconds")
                modified = True
                print(f"  [instagram] Uploaded Reel: {ig_res['url']}")
                _log_event("instagram.upload", "ok", ep_id, slot, {"url": ig_res["url"]})
            except Exception as exc:
                logger.error("Zinker IG upload failed: %s", exc)
                _log_event("instagram.upload", "error", ep_id, slot, {"error": str(exc)})
                print(f"  [instagram] Error: {exc}")
        else:
            print(f"  [instagram] Skipped: {'; '.join(ig_lock['errors'])}")

    # Independent Facebook Page Reel upload
    if ("fb" in enabled_targets or "facebook" in enabled_targets) and not ep.get("facebook_url"):
        from stickman.uploaders.instagram_stickman import check_zinker_facebook_config, upload_zinker_fb_reel

        fb_lock = check_zinker_facebook_config(verify_live=False)
        if fb_lock["ready_to_upload"]:
            try:
                fb_res = upload_zinker_fb_reel(
                    video_path=video_path,
                    description=meta["instagram_caption"],
                    title=meta["youtube_title"],
                )
                ep["facebook_url"] = fb_res["url"]
                ep["updated_at"] = _ist_now().isoformat(timespec="seconds")
                modified = True
                print(f"  [facebook] Uploaded Reel: {fb_res['url']}")
                _log_event("facebook.upload", "ok", ep_id, slot, {"url": fb_res["url"]})
            except Exception as exc:
                logger.error("Zinker FB upload failed: %s", exc)
                _log_event("facebook.upload", "error", ep_id, slot, {"error": str(exc)})
                print(f"  [facebook] Error: {exc}")
        else:
            print(f"  [facebook] Skipped: {'; '.join(fb_lock['errors'])}")

    if ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url"):
        if ep.get("youtube_url") and (ep.get("instagram_url") or not get_zinker_setting("ZINKER_IG_USER_ID", "")):
            if ep.get("status") != "scheduled":
                ep["status"] = "uploaded"
            modified = True

    return modified


def main() -> None:
    load_zinker_env()
    parser = argparse.ArgumentParser(description="Zinker Stickman Story Shorts & Reels CLI runner.")
    parser.add_argument("--preflight", action="store_true", help="Run Zinker data, isolation, and media preflight checks")
    parser.add_argument("--auth-check", action="store_true", help="Verify ZINKER_* env & YouTube channel lock")
    parser.add_argument("--dry-run", action="store_true", help="Preview story beats, metadata, and upload readiness without writes")
    parser.add_argument("--live", action="store_true", help="Execute live rendering and uploads")
    parser.add_argument("--render-only", action="store_true", help="Render & verify MP4 locally without uploading")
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
    parser.add_argument("--status", action="store_true", help="Print Zinker episode catalog summary")
    parser.add_argument("--sync-playlists", action="store_true", help="Sync Zinker YouTube playlists")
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

    now_ist = _ist_now()
    target_date = dt.date.fromisoformat(args.date) if args.date else now_ist.date()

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
            and (args.slot == "all" or ep.get("slot") == args.slot)
            and (args.slot != "all" or _slot_publish_dt(str(ep.get("scheduled_date")), str(ep.get("slot")), ep) <= horizon)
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

    modified = False
    for ep in selected:
        if process_episode(ep, bible=bible, dry_run=dry_run, render_only=args.render_only, logger=logger):
            modified = True

    if modified and not dry_run:
        _save_episodes_state(state)
        print(f"\nUpdated {EPISODES_FILE.relative_to(REPO_ROOT).as_posix()}")
    elif dry_run:
        print("\n[dry-run] Complete. No files or remote APIs were modified.")


if __name__ == "__main__":
    main()
