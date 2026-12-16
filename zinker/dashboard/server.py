"""Local Command Center HTTP & REST API server for Zinker Stickman Shorts & Reels.

Delegates common REST/media/job/settings/log plumbing to
`core.dashboard.BaseDashboardApp` while registering Zinker-specific routes:
  - GET  /api/insights
  - POST /api/insights/sync
  - POST /api/storyline/draft
  - POST /api/storyline/create

Usage:
    python -m zinker.dashboard.server --port 8788
    python -m zinker.dashboard.server --port 8788 --no-browser
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import threading
import uuid
from http import HTTPStatus
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelRegistry  # noqa: E402
from core.dashboard import BaseDashboardApp  # noqa: E402
from core.runner import BasePipelineRunner, verify_video_specs  # noqa: E402
from zinker.config import (  # noqa: E402
    DEFAULT_PLAYLIST_NAME,
    DEFAULT_PLAYLIST_SLUG,
    TRACK_PLAYLISTS,
    ZINKER_ROOT,
    load_zinker_env,
    slugify,
)
from zinker.metadata_builder import build_v2_metadata  # noqa: E402
from zinker.name_scrub import scrub_episode_overrides, scrub_text  # noqa: E402
from zinker.plugin import ZinkerPlugin  # noqa: E402
from zinker.story_engine import generate_v2_story  # noqa: E402

WEB_DIST_DIR = ZINKER_ROOT / "web" / "dist"
VALID_SLOTS = {"morning_0900", "afternoon_1430", "evening_2000"}
VALID_ENGINES = {"zinker_v2"}
VALID_PRIVACY = {"public", "unlisted", "private"}


def _parse_positive_ep_id(raw_id: Any) -> int | None:
    if raw_id is None or str(raw_id).strip() == "":
        return None
    try:
        val = int(raw_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("episode_id must be a positive integer.") from exc
    if val <= 0:
        raise ValueError("episode_id must be a positive integer.")
    return val


def _build_draft_episode_from_storyline(
    app: BaseDashboardApp,
    payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    storyline = str(payload.get("storyline") or "").strip()
    if len(storyline) < 6:
        raise ValueError("Please enter a storyline of at least 6 characters.")

    style_mode = str(payload.get("style_mode") or "daily_short").strip().lower()
    if style_mode not in {"daily_short", "cringe_tease", "comedy_long", "auto"}:
        style_mode = "daily_short"

    raw_engine = str(payload.get("engine") or "zinker_v2").strip().lower()
    engine = raw_engine if raw_engine in VALID_ENGINES else "zinker_v2"

    default_slot = (
        "morning_0900"
        if style_mode == "daily_short"
        else ("afternoon_1430" if style_mode == "cringe_tease" else "evening_2000")
    )
    slot = str(payload.get("slot") or default_slot).strip()
    if slot not in VALID_SLOTS:
        slot = default_slot

    chars = payload.get("characters")
    if not isinstance(chars, list) or not chars:
        chars = ["MainDoodle", "CalmFriend", "HyperFriend"]
    chars = [str(c).strip() for c in chars if str(c).strip()][:5]

    state = app.load_episodes_state()
    eps = state.get("episodes", [])
    next_id = max((int(e.get("episode_id", 0)) for e in eps), default=0) + 1
    parsed_ep_id = _parse_positive_ep_id(payload.get("episode_id"))
    target_ep_id = parsed_ep_id if parsed_ep_id is not None else next_id
    now_iso_date = app.now().date().isoformat()
    if eps:
        last_day = max(int(e.get("day", 1)) for e in eps)
        last_date = max(str(e.get("scheduled_date", now_iso_date)) for e in eps)
    else:
        last_day = 1
        last_date = now_iso_date

    sched_date = str(payload.get("scheduled_date") or last_date or now_iso_date).strip()
    try:
        dt.date.fromisoformat(sched_date[:10])
    except ValueError as exc:
        raise ValueError(f"Invalid scheduled_date '{sched_date}'; expected YYYY-MM-DD.") from exc
    sched_date = sched_date[:10]
    if payload.get("genre"):
        genre = str(payload.get("genre")).strip()
    elif style_mode == "cringe_tease" or slot == "afternoon_1430":
        genre = "Cringe & Teasing Friends"
    elif style_mode == "daily_short" or slot == "morning_0900":
        genre = "Daily Life Relatable"
    else:
        genre = "Comedy Slapstick"

    track_for_playlist = style_mode if style_mode in TRACK_PLAYLISTS else {
        "morning_0900": "daily_short",
        "afternoon_1430": "cringe_tease",
    }.get(slot, "comedy_long")
    track_slug, track_name, _track_desc = TRACK_PLAYLISTS.get(track_for_playlist, (DEFAULT_PLAYLIST_SLUG, DEFAULT_PLAYLIST_NAME, ""))
    # Public playlist names are name-free; an explicit name from the form is scrubbed too.
    playlist_name = scrub_text(str(payload.get("playlist_name") or "").strip()) or track_name or DEFAULT_PLAYLIST_NAME
    playlist_slug = slugify(playlist_name, max_len=48, fallback=track_slug)

    rough_title = str(payload.get("title_override") or payload.get("title") or "").strip()
    if not rough_title:
        words = re.sub(r"[^a-zA-Z0-9\s'?!-]", "", storyline).split()[:6]
        rough_title = (" ".join(words) or "Stickman Doodle Surprise!").title()[:52]

    inferred_mode = {"morning_0900": "daily_short", "afternoon_1430": "cringe_tease"}.get(
        slot, "comedy_long"
    )
    ep: dict[str, Any] = {
        "episode_id": target_ep_id,
        "rank": target_ep_id,
        "day": int(payload.get("day") or (last_day + 1)),
        "scheduled_date": sched_date,
        "slot": slot,
        "publish_time_ist": {"morning_0900": "09:00", "afternoon_1430": "14:30"}.get(slot, "20:00"),
        "genre": genre,
        "runtime_mode": style_mode if style_mode in {"daily_short", "cringe_tease", "comedy_long"} else inferred_mode,
        "title": rough_title,
        "hook_line": storyline[:90],
        "problem": storyline,
        "escalation": [storyline],
        "twist": "",
        "lesson": scrub_text(str(payload.get("lesson") or "")),
        "next_tease": "",
        "characters": chars,
        "props_used": ["scarf", "notebook"],
        "custom_storyline": storyline,
        "setting_hint": str(payload.get("setting_hint") or "").strip(),
        "force_llm": True,
        "engine": engine,
        "playlist_name": playlist_name,
        "playlist_slug": playlist_slug,
        "youtube_playlist_id": str(payload.get("youtube_playlist_id") or "").strip(),
        "status": "pending",
    }

    bible_file = app.cfg.paths.data_dir / "series_bible.json"
    bible = json.loads(bible_file.read_text(encoding="utf-8")) if bible_file.is_file() else {}
    return ep, bible


def _handle_get_insights(app: BaseDashboardApp, _qs: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
    ins_file = app.cfg.paths.insights_history_file
    data = json.loads(ins_file.read_text(encoding="utf-8")) if ins_file.is_file() else {}
    return int(HTTPStatus.OK), {"ok": True, "insights": data}


def _handle_post_insights_sync(app: BaseDashboardApp, _payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    res = app.plugin.sync_insights(verify_live=True)
    return int(HTTPStatus.OK), {"ok": True, "insights": res, "brain": app.load_brain_payload()}


def _handle_post_storyline_draft(app: BaseDashboardApp, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    ep, bible = _build_draft_episode_from_storyline(app, payload)
    story = generate_v2_story(ep, bible, channel_cfg=app.cfg)
    meta = build_v2_metadata(ep, story)
    est_dur = round(sum(float(s.get("duration_hint", 4.5)) for s in story.get("scenes", [])), 1)
    return int(HTTPStatus.OK), {
        "ok": True,
        "episode_draft": ep,
        "story": story,
        "metadata": meta,
        "estimated_duration_sec": est_dur,
        "critic_score": story.get("critic_score"),
    }


def _handle_post_storyline_create(app: BaseDashboardApp, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    ep, _ = _build_draft_episode_from_storyline(app, payload)

    if payload.get("title"):
        ep["title"] = scrub_text(str(payload["title"]).strip())[:66]
    if payload.get("hook_line"):
        ep["hook_line"] = scrub_text(str(payload["hook_line"]).strip())
    if payload.get("lesson"):
        ep["lesson"] = scrub_text(str(payload["lesson"]).strip())
    if isinstance(payload.get("story_override"), dict) and payload["story_override"].get("scenes"):
        ep["story_override"] = payload["story_override"]
        if payload["story_override"].get("title"):
            ep["title"] = scrub_text(str(payload["story_override"]["title"]).strip())[:66]
        if payload["story_override"].get("hook"):
            ep["hook_line"] = scrub_text(str(payload["story_override"]["hook"]).strip())

    for meta_k in ("youtube_title", "youtube_description", "instagram_caption", "youtube_privacy", "youtube_publish_at"):
        if payload.get(meta_k):
            val = str(payload[meta_k]).strip()
            if meta_k == "youtube_privacy":
                val_low = val.lower()
                if val_low not in VALID_PRIVACY:
                    raise ValueError(f"Invalid youtube_privacy '{val}'; expected public, unlisted, or private.")
                val = val_low
            elif meta_k == "youtube_publish_at":
                try:
                    dt.datetime.fromisoformat(val.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise ValueError(f"Invalid youtube_publish_at ISO timestamp: '{val}'.") from exc
            ep[meta_k] = val
    if isinstance(payload.get("youtube_tags"), list):
        ep["youtube_tags"] = [str(t).strip() for t in payload["youtube_tags"] if str(t).strip()]
    elif isinstance(payload.get("youtube_tags_str"), str) and payload["youtube_tags_str"].strip():
        ep["youtube_tags"] = [t.strip() for t in payload["youtube_tags_str"].split(",") if t.strip()]
    # Core publishes these overrides verbatim: scrub character names before they are persisted.
    scrub_episode_overrides(ep)
    ep["made_for_kids"] = bool(payload.get("made_for_kids", False))

    targets: list[str] = []
    if payload.get("upload_youtube", True):
        targets.append("yt")
    if payload.get("upload_instagram", False):
        targets.append("ig")
    if payload.get("upload_facebook", False):
        targets.append("fb")
    ep["upload_targets"] = targets

    render_only = bool(payload.get("render_only", False)) or (len(targets) == 0)
    dry_run = bool(payload.get("dry_run", False))
    ep_id = int(ep["episode_id"])

    with app.state_lock:
        state = app.load_episodes_state()
        eps = state.setdefault("episodes", [])
        idx = next((i for i, e in enumerate(eps) if int(e.get("episode_id", 0)) == ep_id), -1)
        if idx >= 0:
            existing_status = str(eps[idx].get("status") or "").strip().lower()
            if existing_status == "uploaded":
                return int(HTTPStatus.CONFLICT), {
                    "ok": False,
                    "error": f"EP{ep_id:02d} is already uploaded; cannot overwrite via Storyline Studio.",
                }
            eps[idx] = ep
        else:
            eps.append(ep)
        app.save_episodes_state(state)

    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {
        "job_id": job_id,
        "action": "storyline_create",
        "params": {
            "episode_id": ep_id,
            "title": ep["title"],
            "engine": ep["engine"],
            "playlist": ep["playlist_name"],
            "targets": targets,
            "render_only": render_only,
            "dry_run": dry_run,
        },
        "command": f"storyline ({ep['engine']}) -> EP{ep_id:02d} ({', '.join(targets) or 'render_only'})",
        "status": "running",
        "exit_code": None,
        "started_at": app.now().isoformat(timespec="seconds"),
        "finished_at": None,
        "error": None,
        "result": None,
        "output_lines": [],
    }
    app.record_job(job)

    def _worker() -> None:
        runner: BasePipelineRunner | None = None
        try:
            app.append_job_output(
                job_id,
                f"[1/4] Preparing Storyline EP{ep_id:02d}: '{ep['title']}' ({ep['genre']}, slot={ep['slot']})",
            )
            runner = app.runner_factory()
            st_curr = app.load_episodes_state()
            ep_curr = next(
                (e for e in st_curr.get("episodes", []) if int(e.get("episode_id", -1)) == ep_id),
                ep,
            )

            if dry_run:
                app.append_job_output(job_id, "[dry-run] Generating zinker_v2 story beats & verifying upload locks...")
                runner.process_episode(ep_curr, dry_run=True, render_only=True, force=False)
                app.append_job_output(job_id, "[dry-run] Complete — zero files uploaded.")
                app.finish_job(job_id, 0, result_extra={"episode": app.enrich_episode(ep_curr)})
                return

            app.append_job_output(
                job_id,
                "[2/4] Rendering 1080x1920 Zinker V2 AI Cinema (Cloudflare FLUX + Edge TTS + Whisper + Ken Burns)...",
            )
            rendered_path, creative_ctx = app.plugin.generate_episode_media(ep_curr, force=True)
            gate_ok, gate_msg = app.plugin.verify_creative_gates(ep_curr, creative_ctx or {})
            if not gate_ok:
                raise RuntimeError(f"Creative gate blocked: {gate_msg}")
            spec_ok, spec_msg = verify_video_specs(rendered_path, duration_range=app.cfg.video_duration_range)
            if not spec_ok:
                raise RuntimeError(f"Video verify failed: {spec_msg}")
            app.append_job_output(job_id, f"[3/4] Rendered MP4 verified: {spec_msg} ({gate_msg})")

            try:
                rel_video_path = rendered_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
            except ValueError:
                rel_video_path = str(rendered_path)
            ep_curr["video_path"] = rel_video_path
            ep_curr["v2_video_path"] = rel_video_path
            ep_curr["engine"] = "zinker_v2"
            ep_curr["visual_verified"] = True
            ep_curr["status"] = "generated"
            ep_curr["updated_at"] = app.now().isoformat(timespec="seconds")
            story = creative_ctx.get("story") or {}
            if story.get("title"):
                ep_curr["title"] = scrub_text(str(story["title"]).strip())[:66]
            if story.get("hook"):
                ep_curr["hook_line"] = scrub_text(str(story["hook"]).strip())
            scrub_episode_overrides(ep_curr)

            def _persist_ep_curr(target_ep: dict[str, Any]) -> None:
                with app.state_lock:
                    st_latest = app.load_episodes_state()
                    eps_latest = st_latest.setdefault("episodes", [])
                    for i, e in enumerate(eps_latest):
                        if int(e.get("episode_id", -1)) == ep_id:
                            eps_latest[i] = target_ep
                            break
                    else:
                        eps_latest.append(target_ep)
                    app.save_episodes_state(st_latest)

            _persist_ep_curr(ep_curr)

            if render_only:
                app.append_job_output(job_id, "[4/4] Render-only complete. Ready to preview & publish!")
                app.finish_job(job_id, 0, result_extra={"episode": app.enrich_episode(ep_curr)})
                return

            app.append_job_output(
                job_id,
                f"[4/4] Uploading to {', '.join(targets).upper()} (Playlist: '{ep_curr.get('playlist_name')}', Privacy: {ep_curr.get('youtube_privacy', 'public')})...",
            )
            try:
                runner.process_episode(ep_curr, dry_run=False, render_only=False, force=False)
            finally:
                _persist_ep_curr(ep_curr)

            enriched = app.enrich_episode(ep_curr)
            app.append_job_output(
                job_id,
                f"Done! YouTube={enriched.get('youtube_url') or 'skipped'} | IG={enriched.get('instagram_url') or 'skipped'} | FB={enriched.get('facebook_url') or 'skipped'}",
            )
            app.finish_job(job_id, 0, result_extra={"episode": enriched})
        except Exception as exc:
            app.append_job_output(job_id, f"[error] {exc}")
            app.finish_job(job_id, 1, error=str(exc))
        finally:
            if runner is not None:
                runner.close()

    threading.Thread(target=_worker, name=f"zinker-story-{job_id}", daemon=True).start()
    with app.jobs_lock:
        snap = app.snapshot_job(app.jobs[job_id])
    return int(HTTPStatus.ACCEPTED), {"ok": True, "job_id": job_id, "episode_id": ep_id, "job": snap}


def create_zinker_dashboard_app(port: int = 8788, host: str = "127.0.0.1") -> BaseDashboardApp:
    """Create the `BaseDashboardApp` configured for Zinker with storyline & insights routes."""
    load_zinker_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = next((c for c in registry if c.slug == "zinker"), None) or ChannelRegistry.load(
        "zinker", repo_root=REPO_ROOT
    )
    if all(c.slug != cfg.slug for c in registry):
        registry.append(cfg)
    plugin = ZinkerPlugin(cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)

    def _runner_factory() -> BasePipelineRunner:
        return BasePipelineRunner(cfg, plugin, lock=lock, registry=registry, repo_root=REPO_ROOT)

    app = BaseDashboardApp(
        cfg=cfg,
        plugin=plugin,
        runner_factory=_runner_factory,
        web_dist_dir=WEB_DIST_DIR,
        port=port,
        lock=lock,
        repo_root=REPO_ROOT,
        host=host,
    )
    app.register_routes(
        extra_get={
            "/api/insights": _handle_get_insights,
        },
        extra_post={
            "/api/insights/sync": _handle_post_insights_sync,
            "/api/storyline/draft": _handle_post_storyline_draft,
            "/api/storyline/create": _handle_post_storyline_create,
        },
    )
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker Stickman Studio HTTP server.")
    parser.add_argument("--port", type=int, default=8788, help="Port to bind on 127.0.0.1 (default: 8788)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    args = parser.parse_args()

    app = create_zinker_dashboard_app(port=args.port)
    app.serve_forever(open_browser=not args.no_browser)


__all__ = ["create_zinker_dashboard_app", "main"]

if __name__ == "__main__":
    main()
