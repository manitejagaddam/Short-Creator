"""Multi-day N-step pipeline orchestrator for Zinker Long Episodes (YT 16:9 + IG Reels 9:16 + FB).

Quota-safe variable N-day cadence (2-4 days for 24-40+ scenes):
  - Step 0 (`script_ready`): picks best grounded+brain topic, writes 24-40+ scene 3-Act script
    with `reels_cutdown_scene_ids` (<175s), computes `prep_days_needed` & `scheduled_date`.
  - Steps 1..k (`rendering_day_1` .. `rendering_day_k`): generates at most 1 UTC-day batch of
    1344x768 (`@cf/black-forest-labs/flux-2-klein-4b`) scene PNGs after reserving Cloudflare
    neurons for Zinker's daily Shorts. Wrapped in `try/finally` so even partial batches upload
    newly generated PNGs to Supabase Storage and checkpoint to `long_episodes.json` +
    `zinker_long_episodes`.
  - Final Render (`video_ready`): synthesizes
    multi-voice audio, renders 1920x1080 YouTube master + `.srt` captions + <175s 9:16 IG Reels
    cutdown + 1280x720 thumbnail, and verifies both MP4s with `ffprobe`.
  - Publish (`uploaded`): enforces Shorts YouTube quota reserve (`estimate_due_shorts_yt_units`)
    and cross-channel upload gap (`check_cross_channel_gap`), uploads YT via `upload_long_video`
    (`watch?v=`, zero `#Shorts`), uploads IG Reels cutdown (respecting `fb_upload_mode`), and
    cleans up Supabase staging + Cloudinary caches.
"""

from __future__ import annotations

import copy
import datetime as dt
import inspect
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from core.long_helpers import (
    STATUS_SCRIPT_READY,
    STATUS_UPLOADED,
    STATUS_VIDEO_READY,
    can_prep_today,
    check_cross_channel_gap,
    cleanup_supabase_staging,
    compute_prep_plan,
    estimate_due_shorts_yt_units,
    estimate_unrendered_shorts_images,
    durable_scene_ids,
    long_publish_date,
    next_long_job,
    next_scenes_batch,
    normalize_long_status,
    record_long_failure,
    record_prep_batch,
    restore_staged_pngs_from_supabase,
    upload_staged_pngs_to_supabase,
    verify_16x9_video,
)
from core.runner import BasePipelineRunner, verify_video_specs
from core.shared.cloudflare_flux import DEFAULT_FLUX2_MODEL, resolve_flux_model
from core.shared.ai_quota import image_capacity, workload
from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.quota_ledger import COST_TABLE, READ_MARGIN_UNITS
from core.shared.whisper_align import build_srt_chunks
from core.shared.youtube_core import extract_video_id
from zinker import long_renderer as _long_renderer
from zinker.audio_engine import synthesize_v2_audio
from zinker.config import V2_CACHE_DIR, V2_LOGS_DIR, ensure_v2_dirs, slugify
from zinker.flux_visuals import ZinkerVisualPostponeError, generate_scene_images
from zinker.long_episode import (
    LONG_EPISODES_FILE,
    LONG_PLAYLIST_NAME,
    LONG_PLAYLIST_SLUG,
    gather_long_episode_context,
    generate_long_story,
    generate_long_story_bible,
    load_long_episodes_doc,
    save_long_episodes_doc,
)
from zinker.long_renderer import render_long_dual_aspect
from zinker.metadata_builder import build_long_episode_metadata
from zinker.name_scrub import scrub_text

logger = logging.getLogger("zinker.long_runner")

STATUS_DRAFTING = "drafting"
_PROTECTED_STATUSES = frozenset({STATUS_UPLOADED, "scheduled", "generated"})
_DRAFT_TTL_HOURS = 48
_DRAFT_FIELDS = (
    "draft_story_bible",
    "draft_acts",
    "draft_created_at",
    "draft_last_stage",
    "draft_reason_code",
    "draft_attempts",
    "draft_attempts_date",
)
_DRAFT_BLOB_FIELDS = ("draft_story_bible", "draft_acts", "draft_created_at", "draft_last_stage")
_MAX_DRAFT_ATTEMPTS = 3
_MAX_COOLDOWN_RECORDS = 60
_RESET_ACTS_ON_REASONS = frozenset({"long_critic_gate_failed", "long_name_leak_blocked"})
_ORIG_GENERATE_LONG_STORY = generate_long_story

LONG_PUBLISH_TIME_IST = "17:30"
DEFAULT_MAX_IMAGES_PER_DAY = 15  # Up to 44 scenes in three batches, subject to Shorts reserves.
LONG_YT_NEED_UNITS = COST_TABLE["upload"] + READ_MARGIN_UNITS
LONG_DURATION_BOUNDS = (120.0, 420.0)
IG_CUTDOWN_DURATION_BOUNDS = (10.0, 175.0)
MAX_LONG_FAILED_ATTEMPTS = 3
ZINKER_LONG_TABLE = "zinker_long_episodes"

_STAGE_PNG_SID_RE = re.compile(r"^s0*(\d+)_", re.IGNORECASE)
_WORK_PNG_SID_RE = re.compile(r"^scene_0*(\d+)\.png$", re.IGNORECASE)
_SHORTS_TAG_RE = re.compile(r"(?:^|\s)#shorts\b", re.IGNORECASE)


def _cloudflare_ledger(runner: BasePipelineRunner) -> CloudflareNeuronLedger:
    per_image = int(getattr(runner.cfg.quotas, "cloudflare_neurons_per_image", 200) or 200)
    return CloudflareNeuronLedger(
        runner.cfg.paths.data_dir / "cloudflare_ledger.json",
        runner.cfg.quotas.cloudflare_neurons_day,
        neurons_per_image=per_image,
    )


def _max_images_per_day(runner: BasePipelineRunner) -> int:
    raw = runner.cfg.extra.get("long_max_images_per_day") if hasattr(runner.cfg, "extra") else None
    try:
        if raw is not None and int(raw) > 0:
            return max(1, int(raw))
    except (TypeError, ValueError):
        pass
    return DEFAULT_MAX_IMAGES_PER_DAY


def _state_file_path(runner: BasePipelineRunner) -> Path:
    return runner.cfg.paths.data_dir / LONG_EPISODES_FILE.name


def _stage_dir_for(ep_id: int) -> Path:
    return V2_CACHE_DIR / f"long_ep_{int(ep_id):02d}"


def _sync_long_episodes(runner: BasePipelineRunner, episodes: list[dict[str, Any]]) -> bool:
    """Best-effort upsert of Zinker long episodes into Supabase `zinker_long_episodes`."""
    if not episodes:
        return False
    store = getattr(runner, "store", None)
    if store is None:
        return False
    upsert_fn = getattr(store, "upsert_long_episodes", None)
    if not callable(upsert_fn):
        return False
    can_write = getattr(store, "can_write", None)
    if callable(can_write):
        try:
            if not can_write():
                return False
        except Exception:
            return False
    try:
        return bool(upsert_fn(episodes, table=ZINKER_LONG_TABLE))
    except Exception as exc:
        logger.warning("Failed syncing %s to Supabase: %s", ZINKER_LONG_TABLE, exc)
        return False


def _story_scene_ids(story: dict[str, Any]) -> list[int]:
    ids: list[int] = []
    for idx, sc in enumerate(story.get("scenes") or [], start=1):
        if isinstance(sc, dict) and sc.get("id") is not None:
            try:
                ids.append(int(sc["id"]))
                continue
            except (TypeError, ValueError):
                pass
        ids.append(idx)
    return ids


def _all_ai_scenes_done(ep: dict[str, Any]) -> bool:
    story = ep.get("story_override")
    if not isinstance(story, dict) or not (story.get("scenes") or []):
        return False
    return not next_scenes_batch(ep, 10**6, force=True)


def _mirror_workdir_pngs_to_stage_dir(work_dir: Path, stage_dir: Path) -> None:
    """Ensure any scene PNGs written into `work_dir` also exist in `stage_dir` (mock-safe)."""
    if not work_dir.is_dir():
        return
    stage_dir.mkdir(parents=True, exist_ok=True)
    existing_sids: set[int] = set()
    for p in stage_dir.glob("*.png"):
        m = _STAGE_PNG_SID_RE.match(p.name)
        if m and p.stat().st_size > 0:
            existing_sids.add(int(m.group(1)))
    for wp in sorted(work_dir.glob("scene_*.png")):
        if not wp.is_file() or wp.stat().st_size <= 0:
            continue
        m = _WORK_PNG_SID_RE.match(wp.name)
        if not m:
            continue
        sid = int(m.group(1))
        if sid not in existing_sids:
            dst = stage_dir / f"s{sid:02d}_staged.png"
            shutil.copyfile(wp, dst)
            existing_sids.add(sid)


def _scan_stage_dir_scenes(stage_dir: Path, valid_scene_ids: set[int] | list[int]) -> dict[int, Path]:
    """Return `{scene_id: path}` for valid scene PNGs present in `stage_dir`."""
    allowed = {int(s) for s in valid_scene_ids}
    found: dict[int, Path] = {}
    if not stage_dir.is_dir():
        return found
    for png in sorted(stage_dir.glob("*.png")):
        if not png.is_file() or png.stat().st_size <= 0:
            continue
        m = _STAGE_PNG_SID_RE.match(png.name)
        if not m:
            continue
        sid = int(m.group(1))
        if (not allowed or sid in allowed) and sid not in found:
            found[sid] = png
    return found


def _resolve_logical_date(runner: BasePipelineRunner) -> dt.date:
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


def _sanitize_topic_key(raw: Any) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", str(raw or "").lower()).strip()
    return text[:80] if text else "unknown"


def _sanitize_reason_code(raw: Any) -> str:
    text = re.sub(r"[^a-z0-9_:]", "", str(raw or "").lower()).strip()
    return text[:48] if text else "deferred"


def _active_cooldown_keys(state: dict[str, Any], target_date_iso: str) -> list[str]:
    rows = state.get("deferred_topics")
    if not isinstance(rows, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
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


def _record_deferred_topic(
    state: dict[str, Any],
    *,
    topic_key: Any,
    target_date_iso: str,
    reason_code: Any,
) -> dict[str, Any]:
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


def _quarantine_expired_or_capped_draft(
    runner: BasePipelineRunner,
    state: dict[str, Any],
    state_path: Path,
    ep: dict[str, Any],
    *,
    force: bool = False,
) -> str | None:
    if force:
        ep["quarantined"] = False
        ep["draft_attempts"] = 0
        ep.pop("postponed_reason", None)
        return None
    now = runner.now()
    today_iso = _resolve_logical_date(runner).isoformat()
    ttl_expired = bool(ep.get("draft_created_at")) and not _draft_within_ttl(ep, now)
    attempts_total = int(ep.get("draft_attempts") or 0)
    if not ttl_expired and attempts_total < _MAX_DRAFT_ATTEMPTS:
        return None
    reason = "draft_ttl_expired" if ttl_expired else "draft_retry_cap"
    topic_title = (ep.get("topic_reference") or {}).get("title") or ep.get("title") or "unknown"
    _record_deferred_topic(
        state,
        topic_key=topic_title,
        target_date_iso=today_iso,
        reason_code=reason,
    )
    for key in _DRAFT_BLOB_FIELDS:
        ep.pop(key, None)
    ep["draft_reason_code"] = reason
    ep["quarantined"] = True
    ep["postponed_reason"] = (
        "Draft TTL expired after 48h; quarantined and rotated topic"
        if ttl_expired
        else f"Quarantined after {attempts_total} failed draft cycles; rotated topic"
    )
    ep["updated_at"] = now.isoformat(timespec="seconds")
    save_long_episodes_doc(state, state_path)
    _sync_long_episodes(runner, [ep])
    return reason


def _next_long_schedule_date(
    state: dict[str, Any],
    now: dt.datetime | dt.date,
    *,
    prep_days_needed: int = 2,
) -> str:
    """Pick the next cadence publish date accounting for multi-day prep duration."""
    base_day = now.date() if isinstance(now, dt.datetime) else now
    return long_publish_date(state.get("episodes") or [], base_day, prep_days_needed)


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


def _landscape_flux_model() -> str:
    return resolve_flux_model(DEFAULT_FLUX2_MODEL, width=1344, height=768)


def _call_generate_scene_images(
    ep: dict[str, Any],
    story: dict[str, Any],
    work_dir: Path,
    *,
    ep_id: int,
    max_new_images: int | None,
    cf_ledger: CloudflareNeuronLedger,
    rendered_scene_ids: set[int] | list[int] | None = None,
    target_scene_ids: set[int] | list[int] | None = None,
) -> list[Path]:
    """Invoke `generate_scene_images` with 1344x768 landscape FLUX.2 and optional kwargs."""
    flux_model = _landscape_flux_model()
    kwargs: dict[str, Any] = {
        "target_w": 1344,
        "target_h": 768,
        "cf_width": 1344,
        "cf_height": 768,
        "cache_subdir": f"long_ep_{ep_id:02d}",
        "max_new_images": max_new_images,
        "cf_ledger": cf_ledger,
    }
    optional: dict[str, Any] = {"model": flux_model}
    if rendered_scene_ids is not None:
        optional["rendered_scene_ids"] = rendered_scene_ids
    if target_scene_ids is not None:
        optional["target_scene_ids"] = target_scene_ids
    try:
        params = inspect.signature(generate_scene_images).parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        for k, v in optional.items():
            if accepts_var_kw or k in params:
                kwargs[k] = v
    except (TypeError, ValueError):
        pass
    return generate_scene_images(ep, story, work_dir, **kwargs)


def _draft_within_ttl(ep: dict[str, Any], now: dt.datetime, ttl_hours: int = _DRAFT_TTL_HOURS) -> bool:
    raw = ep.get("draft_created_at")
    if not isinstance(raw, str) or not raw.strip():
        return False
    try:
        created = dt.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=dt.timezone.utc)
    now_utc = now.astimezone(dt.timezone.utc) if now.tzinfo else now.replace(tzinfo=dt.timezone.utc)
    age = (now_utc - created.astimezone(dt.timezone.utc)).total_seconds()
    return 0 <= age <= ttl_hours * 3600


def _clear_draft_fields(ep: dict[str, Any]) -> None:
    for key in _DRAFT_FIELDS:
        ep.pop(key, None)


def _generate_story_with_checkpoint(
    runner: BasePipelineRunner,
    state: dict[str, Any],
    state_path: Path,
    ep: dict[str, Any],
    ctx: dict[str, Any],
    *,
    append_if_new: bool = False,
) -> dict[str, Any]:
    """Generate a Zinker long story with resumable `drafting` checkpoints (story_bible + acts).

    Always delegates final normalization, Stage C critic, nameless gate, and Reels cutdown
    to `generate_long_story` without weakening any rule.
    """
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])
    now = runner.now()
    today_iso = _resolve_logical_date(runner).isoformat()

    def _persist_draft(stage: str, reason_code: str = "", *, keep_cleared: bool = False) -> None:
        ep["status"] = STATUS_DRAFTING
        if not keep_cleared:
            ep.setdefault("draft_created_at", now.isoformat(timespec="seconds"))
            ep["draft_last_stage"] = stage
        if reason_code:
            ep["draft_reason_code"] = _sanitize_reason_code(reason_code)
        else:
            ep.pop("draft_reason_code", None)
        ep["updated_at"] = runner.now().isoformat(timespec="seconds")
        if append_if_new and ep not in episodes:
            episodes.append(ep)
        save_long_episodes_doc(state, state_path)
        _sync_long_episodes(runner, [ep])

    if generate_long_story is not _ORIG_GENERATE_LONG_STORY:
        return generate_long_story(ep, ctx, channel_cfg=runner.cfg)

    from zinker import long_episode as zle

    quarantine_reason = _quarantine_expired_or_capped_draft(runner, state, state_path, ep)
    if quarantine_reason:
        raise zle.ZinkerScriptPostponeError(
            f"{quarantine_reason}: {ep.get('postponed_reason') or quarantine_reason}"
        )

    client = zle._resolve_llm_client(runner.cfg, temperature=0.78)
    if not zle._client_can_call_llm(client):
        raise zle.ZinkerScriptPostponeError(
            "long_script_failed: no live Groq/Gemini LLM credentials or mock client available."
        )

    system_prompt = (
        f"{zle.VOICE}\n"
        "You are the head comedy writer for Zinker: hand-drawn watercolour stickman comedy for Indian teens and "
        "college students (15-25). Write a cohesive, high-retention 24-40 scene 3-Act comedy special (3-6 min runtime). "
        "CRITICAL RULES:\n"
        "1) One third-person narrator throughout. No conversations. Establish ordinary people, raise expectations, then overturn them with a surprising but earned joke.\n"
        "2) ZERO character proper names anywhere (use 'the student', 'his sister', 'the topper', 'Mom').\n"
        "3) Every scene `image_prompt` (>= 20 words) describes a WIDESCREEN 16:9 watercolour stickman frame with "
        "consistent signature accessories and NO text/speech bubbles.\n"
        "4) Target 450-850 spoken words across 24-40 scenes (180-360s), mixing snappy 1.5-3.0s silent/reaction punch beats "
        "(`narration: \"\"` or <=4 words, `music_mood: 'record_stop'`/`'awkward_silence'`) with comic narration.\n"
        "5) Last spoken line = callback punchline. Put engagement ask ONLY in `end_card_text` and `comment_cta`.\n"
        "Return ONLY valid JSON."
    )

    ttl_ok = _draft_within_ttl(ep, now)
    story_bible = copy.deepcopy(ep["draft_story_bible"]) if (ttl_ok and isinstance(ep.get("draft_story_bible"), dict) and ep["draft_story_bible"]) else None
    draft_acts = copy.deepcopy(ep["draft_acts"]) if (ttl_ok and isinstance(ep.get("draft_acts"), dict) and story_bible is not None) else {}
    if not ttl_ok:
        _clear_draft_fields(ep)

    if story_bible is None:
        story_bible, src = generate_long_story_bible(ep, ctx, client=client, system_prompt=system_prompt)
        ep["draft_story_bible"] = copy.deepcopy(story_bible)
        ep["draft_acts"] = {}
        ep["llm_source"] = src
        _persist_draft("story_bible")

    try:
        if isinstance(story_bible.get("scenes"), list) and len(story_bible["scenes"]) >= zle.LONG_MIN_SCENES:
            raw_story = {
                **story_bible,
                "story_bible": {k: v for k, v in story_bible.items() if k != "scenes"},
            }
        else:
            act_specs = (
                ("act1", "Act 1: Setup", "6-8", 7, "120-190", "50-85s"),
                ("act2", "Act 2a/2b: Escalation", "10-16", 13, "210-390", "85-155s"),
                ("act3", "Act 3: Climax & Callback", "8-14", 10, "140-270", "55-120s"),
            )
            act_scenes: dict[str, list[dict[str, Any]]] = {}
            act_raws: dict[str, dict[str, Any]] = {}
            short_circuit = False
            for act_key, act_label, sc_range, target_n, word_b, dur_b in act_specs:
                cached = draft_acts.get(act_key)
                if isinstance(cached, dict) and isinstance(cached.get("scenes"), list) and cached["scenes"]:
                    act_scenes[act_key] = list(cached["scenes"])
                    act_raws[act_key] = dict(cached.get("raw") or {})
                else:
                    if act_key == "act1":
                        prior_tail = "Cold open at 0.0s; plant the recurring prop/running gag."
                    elif act_key == "act2":
                        prior_tail = " | ".join(
                            f"{s.get('name', '')}: {str(s.get('narration') or '')[:90]}"
                            for s in act_scenes["act1"][-2:]
                        )
                    else:
                        prior_tail = " | ".join(
                            f"{s.get('name', '')}: {str(s.get('narration') or '')[:90]}"
                            for s in act_scenes["act2"][-2:]
                        )
                    scenes_out, raw_out = zle._expand_act_scenes(
                        client=client,
                        system_prompt=system_prompt,
                        bible=story_bible,
                        ep=ep,
                        act_key=act_key,
                        act_label=act_label,
                        scene_count_range=sc_range,
                        target_count=target_n,
                        word_budget=word_b,
                        duration_budget=dur_b,
                        prior_tail_summary=prior_tail,
                    )
                    act_scenes[act_key] = scenes_out
                    act_raws[act_key] = raw_out if isinstance(raw_out, dict) else {}
                    draft_acts[act_key] = {"scenes": copy.deepcopy(scenes_out), "raw": copy.deepcopy(act_raws[act_key])}
                    ep["draft_acts"] = copy.deepcopy(draft_acts)
                    _persist_draft(f"act_{act_key}")
                if act_key == "act1" and len(act_scenes["act1"]) >= zle.LONG_MIN_SCENES:
                    raw1 = act_raws["act1"]
                    raw_story = {
                        "title": raw1.get("title") or story_bible.get("title") or ep.get("title"),
                        "hook": raw1.get("hook") or story_bible.get("hook") or ep.get("hook"),
                        "hook_framework": raw1.get("hook_framework") or story_bible.get("hook_framework"),
                        "comment_cta": raw1.get("comment_cta"),
                        "end_card_text": raw1.get("end_card_text"),
                        "reels_cutdown_scene_ids": raw1.get("reels_cutdown_scene_ids"),
                        "story_bible": story_bible,
                        "scenes": act_scenes["act1"],
                    }
                    short_circuit = True
                    break
            if not short_circuit:
                raw3 = act_raws["act3"]
                raw_story = {
                    "title": raw3.get("title") or story_bible.get("title") or ep.get("title"),
                    "hook": raw3.get("hook") or story_bible.get("hook") or ep.get("hook"),
                    "hook_framework": raw3.get("hook_framework") or story_bible.get("hook_framework"),
                    "comment_cta": raw3.get("comment_cta"),
                    "end_card_text": raw3.get("end_card_text"),
                    "reels_cutdown_scene_ids": raw3.get("reels_cutdown_scene_ids"),
                    "story_bible": story_bible,
                    "scenes": act_scenes["act1"] + act_scenes["act2"] + act_scenes["act3"],
                }

        ep_with_story = {**ep, "story_override": raw_story}
        story = generate_long_story(ep_with_story, ctx, channel_cfg=runner.cfg, llm_client=client)
    except Exception as exc:
        code = type(exc).__name__.lower()
        msg_prefix = str(exc).split(":", 1)[0]
        if re.fullmatch(r"[a-z0-9_]{1,40}", msg_prefix):
            code = msg_prefix
        stage = str(ep.get("draft_last_stage") or "story_bible")
        if code in _RESET_ACTS_ON_REASONS:
            ep["draft_acts"] = {}
            stage = "story_bible"
        attempts_total = int(ep.get("draft_attempts") or 0) + 1
        ep["draft_attempts"] = attempts_total
        ep["draft_attempts_date"] = today_iso
        keep_cleared = False
        if attempts_total >= _MAX_DRAFT_ATTEMPTS:
            topic_title = (ep.get("topic_reference") or {}).get("title") or ep.get("title") or "unknown"
            _record_deferred_topic(
                state,
                topic_key=topic_title,
                target_date_iso=today_iso,
                reason_code=code,
            )
            for key in _DRAFT_BLOB_FIELDS:
                ep.pop(key, None)
            ep["quarantined"] = True
            ep["postponed_reason"] = (
                f"Quarantined after {attempts_total} failed draft cycles ({code}); rotated topic"
            )
            keep_cleared = True
        _persist_draft(stage, code, keep_cleared=keep_cleared)
        raise

    return story


def _create_long_episode_entry(
    runner: BasePipelineRunner,
    state: dict[str, Any],
    state_path: Path,
    *,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Select topic, generate Phase 2 multi-act script, compute N-day plan, and persist `script_ready`."""
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])
    now = runner.now()
    next_id = max([int(e.get("episode_id") or 0) for e in episodes if isinstance(e, dict)], default=0) + 1
    max_per_day = _max_images_per_day(runner)

    from core.topics import long_topic, SLOTS
    from zinker.long_episode import load_episodes_doc

    ctx = gather_long_episode_context(runner.cfg, long_episodes=episodes, allow_network=False)
    logical_date = _resolve_logical_date(runner)
    cooled_keys = _active_cooldown_keys(state, logical_date.isoformat())
    history = load_episodes_doc(runner.cfg).get("episodes", []) + episodes + [
        {"title": k} for k in cooled_keys
    ]
    category = SLOTS["zinker"][(next_id - 1) % 3]
    selected = long_topic(category, history, logical_date)
    topic = dict(title=selected["title"], hook=f"A {category} mix-up involving {selected['title']}",
                 trend_angle="Turn this into a fictional misunderstanding, escalate twice and end on a callback. No names or brands.",
                 setting_hint=category, topic_source="daily_topics", topic_score=selected["score"])
    target_ep: dict[str, Any] = {
        "episode_id": next_id,
        "episode_code": f"SP{next_id:02d}",
        "channel": runner.cfg.slug,
        "is_long_episode": True,
        "runtime_mode": "long_special",
        "aspect": "16:9",
        "scheduled_date": _next_long_schedule_date(state, logical_date, prep_days_needed=2),
        "publish_time_ist": LONG_PUBLISH_TIME_IST,
        "playlist_key": LONG_PLAYLIST_SLUG,
        "playlist_name": LONG_PLAYLIST_NAME,
        "status": STATUS_SCRIPT_READY,
        "max_images_per_day": max_per_day,
        "prep_day_index": 0,
        "scenes_done": 0,
        "rendered_scene_ids": [],
        "batches": [],
        "staged_scenes_urls": {},
        "last_prep_utc_date": None,
        "topic_reference": selected,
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
    story = _generate_story_with_checkpoint(runner, state, state_path, target_ep, ctx, append_if_new=True)
    scenes = list(story.get("scenes") or [])
    broll_ids = list(target_ep.get("broll_scenes") or [])
    plan = compute_prep_plan(len(scenes), max_per_day, third_party_scenes=len(broll_ids))

    _clear_draft_fields(target_ep)
    target_ep["status"] = STATUS_SCRIPT_READY
    target_ep["story_override"] = story
    target_ep["title"] = scrub_text(story.get("title") or target_ep["title"])
    target_ep["hook"] = scrub_text(story.get("hook") or target_ep["hook"])
    target_ep["critic_score"] = story.get("critic_score")
    target_ep["llm_source"] = story.get("llm_source")
    target_ep["scenes_total"] = len(scenes)
    target_ep["prep_days_needed"] = plan["prep_days_needed"]
    target_ep["scheduled_date"] = _next_long_schedule_date(
        state, now, prep_days_needed=max(1, int(plan["prep_days_needed"] or 1))
    )
    if target_ep not in episodes:
        episodes.append(target_ep)
    save_long_episodes_doc(state, state_path)
    _sync_long_episodes(runner, [target_ep])
    return target_ep


def _ensure_story_populated(
    runner: BasePipelineRunner,
    state: dict[str, Any],
    state_path: Path,
    ep: dict[str, Any],
    *,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Ensure `ep` has a valid multi-scene `story_override` and N-day plan fields."""
    story = ep.get("story_override")
    raw_status = str(ep.get("status") or "").strip().lower()
    if raw_status in _PROTECTED_STATUSES and isinstance(story, dict):
        return story
    if isinstance(story, dict) and len(story.get("scenes") or []) >= 12:
        if not ep.get("scenes_total"):
            ep["scenes_total"] = len(story.get("scenes") or [])
        ep.setdefault("max_images_per_day", _max_images_per_day(runner))
        if raw_status != STATUS_DRAFTING:
            ep["status"] = normalize_long_status(ep.get("status"))
        return story

    episodes = state.get("episodes") or []
    ctx = gather_long_episode_context(runner.cfg, long_episodes=episodes, allow_network=allow_network)
    generated = _generate_story_with_checkpoint(runner, state, state_path, ep, ctx, append_if_new=False)
    scenes = list(generated.get("scenes") or [])
    max_per_day = int(ep.get("max_images_per_day") or _max_images_per_day(runner))
    broll_ids = list(ep.get("broll_scenes") or [])
    plan = compute_prep_plan(len(scenes), max_per_day, third_party_scenes=len(broll_ids))

    _clear_draft_fields(ep)
    ep["story_override"] = generated
    ep["title"] = scrub_text(generated.get("title") or ep.get("title") or "")
    ep["hook"] = scrub_text(generated.get("hook") or ep.get("hook") or "")
    ep["critic_score"] = generated.get("critic_score")
    ep["llm_source"] = generated.get("llm_source")
    ep["scenes_total"] = len(scenes)
    ep["max_images_per_day"] = max_per_day
    ep["prep_days_needed"] = plan["prep_days_needed"]
    ep["status"] = STATUS_SCRIPT_READY
    ep["updated_at"] = runner.now().isoformat(timespec="seconds")
    save_long_episodes_doc(state, state_path)
    _sync_long_episodes(runner, [ep])
    return generated


def _prep_one_batch(
    runner: BasePipelineRunner,
    state: dict[str, Any],
    state_path: Path,
    ep: dict[str, Any],
    *,
    force: bool = False,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Generate at most 1 UTC-day batch of 16:9 FLUX.2 scene PNGs with `try/finally` Supabase checkpointing."""
    ep_id = int(ep["episode_id"])
    story = _ensure_story_populated(runner, state, state_path, ep, allow_network=allow_network)
    all_scene_ids = _story_scene_ids(story)
    cf_ledger = _cloudflare_ledger(runner)
    utc_date_key = cf_ledger.date_key()
    now_iso = runner.now().isoformat(timespec="seconds")

    if _all_ai_scenes_done(ep):
        return {
            "channel": runner.cfg.slug,
            "mode": "long_prep",
            "ok": True,
            "episode_id": ep_id,
            "status": normalize_long_status(ep.get("status")),
            "title": ep.get("title"),
            "scheduled_date": ep.get("scheduled_date"),
            "staged_images": 0,
            "scenes_done": int(ep.get("scenes_done") or len(ep.get("rendered_scene_ids") or [])),
            "scenes_total": len(all_scene_ids),
            "all_scenes_done": True,
            "cloudflare": cf_ledger.summary(),
        }

    can_today, can_reason = can_prep_today(ep, utc_date_key, force=force)
    if not can_today:
        return {
            "channel": runner.cfg.slug,
            "mode": "long_prep",
            "ok": True,
            "waiting_utc_reset": True,
            "reason": can_reason,
            "episode_id": ep_id,
            "status": normalize_long_status(ep.get("status")),
            "title": ep.get("title"),
            "scheduled_date": ep.get("scheduled_date"),
            "staged_images": 0,
            "scenes_done": int(ep.get("scenes_done") or len(ep.get("rendered_scene_ids") or [])),
            "scenes_total": len(all_scene_ids),
            "all_scenes_done": False,
            "cloudflare": cf_ledger.summary(),
        }

    reserve_imgs = estimate_unrendered_shorts_images(runner)
    avail_imgs = image_capacity(runner.cfg, cf_ledger, reserve_imgs)
    batch_ids = next_scenes_batch(ep, avail_imgs, force=force)

    if not batch_ids:
        reason = (
            f"Cloudflare neuron reserve active for Shorts "
            f"(reserve_images={reserve_imgs}, {cf_ledger.summary()})"
        )
        record_long_failure(ep, reason, now_iso, is_postponement=True)
        save_long_episodes_doc(state, state_path)
        _sync_long_episodes(runner, [ep])
        return {
            "channel": runner.cfg.slug,
            "mode": "long_prep",
            "ok": True,
            "postponed": reason,
            "episode_id": ep_id,
            "status": normalize_long_status(ep.get("status")),
            "title": ep.get("title"),
            "scheduled_date": ep.get("scheduled_date"),
            "staged_images": 0,
            "shorts_image_reserve": reserve_imgs,
            "scenes_done": int(ep.get("scenes_done") or len(ep.get("rendered_scene_ids") or [])),
            "scenes_total": len(all_scene_ids),
            "all_scenes_done": False,
            "cloudflare": cf_ledger.summary(),
        }

    stage_dir = _stage_dir_for(ep_id)
    stage_dir.mkdir(parents=True, exist_ok=True)
    restore_staged_pngs_from_supabase(ep, stage_dir, store=runner.store)

    prev_ids = {int(x) for x in (ep.get("rendered_scene_ids") or []) if str(x).isdigit()}
    existing_urls = dict(ep.get("staged_scenes_urls") or {})
    flux_model = _landscape_flux_model()

    prep_error: Exception | None = None
    is_postponement = False
    newly_done_ids: list[int] = []

    with tempfile.TemporaryDirectory(prefix=f"zinker_long_prep_{ep_id:02d}_") as tmp:
        work_dir = Path(tmp)
        try:
            _call_generate_scene_images(
                ep,
                story,
                work_dir,
                ep_id=ep_id,
                max_new_images=len(batch_ids),
                cf_ledger=cf_ledger,
                rendered_scene_ids=prev_ids,
                target_scene_ids=batch_ids,
            )
        except ZinkerVisualPostponeError as exc:
            prep_error = exc
            is_postponement = True
            record_long_failure(ep, str(exc), runner.now().isoformat(timespec="seconds"), is_postponement=True)
        except Exception as exc:
            prep_error = exc
            is_postponement = False
            record_long_failure(ep, str(exc), runner.now().isoformat(timespec="seconds"), is_postponement=False)
        finally:
            _mirror_workdir_pngs_to_stage_dir(work_dir, stage_dir)
            disk_scene_map = _scan_stage_dir_scenes(stage_dir, all_scene_ids)
            new_png_paths = [
                p
                for p in sorted(stage_dir.glob("*.png"))
                if p.is_file()
                and p.stat().st_size > 0
                and not str(existing_urls.get(p.name) or "").startswith(("http", "cloudinary://"))
            ]
            uploaded_urls: dict[str, str] = {}
            if new_png_paths:
                uploaded_urls = upload_staged_pngs_to_supabase(runner.store, ep_id, new_png_paths) or {}

            new_files = {sid: path for sid, path in disk_scene_map.items() if sid not in prev_ids}
            newly_done_ids = durable_scene_ids(runner.store, new_files, {**existing_urls, **uploaded_urls})
            if new_files and not newly_done_ids and prep_error is None:
                prep_error = RuntimeError("Long artwork did not reach persistent storage")
            if newly_done_ids or uploaded_urls:
                neurons_per_img = int(getattr(cf_ledger, "neurons_per_image", 200) or 200)
                record_prep_batch(
                    ep,
                    utc_date_key,
                    newly_done_ids,
                    neurons_est=len(newly_done_ids) * neurons_per_img,
                    staged_urls=uploaded_urls,
                )
                if prep_error is None:
                    ep.pop("postponed_reason", None)
            ep["visual_source"] = flux_model
            ep["updated_at"] = runner.now().isoformat(timespec="seconds")
            save_long_episodes_doc(state, state_path)
            _sync_long_episodes(runner, [ep])

    if prep_error is not None and not is_postponement:
        raise prep_error

    all_done = _all_ai_scenes_done(ep)
    runner.log_event(
        "long_episode.prepped",
        episode_id=ep_id,
        status=str(ep.get("status")),
        details={
            "title": ep.get("title"),
            "scenes_total": len(all_scene_ids),
            "scenes_done": int(ep.get("scenes_done") or 0),
            "staged_images": len(newly_done_ids),
            "batch_target": len(batch_ids),
            "all_scenes_done": all_done,
            "postponed": str(prep_error) if prep_error else None,
            "cloudflare": cf_ledger.summary(),
        },
    )
    out: dict[str, Any] = {
        "channel": runner.cfg.slug,
        "mode": "long_prep",
        "ok": prep_error is None,
        "episode_id": ep_id,
        "status": ep.get("status"),
        "title": ep.get("title"),
        "scheduled_date": ep.get("scheduled_date"),
        "staged_images": len(newly_done_ids),
        "planned_images": len(batch_ids),
        "scenes_done": int(ep.get("scenes_done") or 0),
        "scenes_total": len(all_scene_ids),
        "prep_day_index": int(ep.get("prep_day_index") or 0),
        "prep_days_needed": int(ep.get("prep_days_needed") or 0),
        "all_scenes_done": all_done,
        "shorts_image_reserve": reserve_imgs,
        "cloudflare": cf_ledger.summary(),
    }
    if prep_error is not None:
        out["postponed"] = str(prep_error)
    return out


def _render_long_episode(
    runner: BasePipelineRunner,
    state: dict[str, Any],
    state_path: Path,
    ep: dict[str, Any],
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Restore/verify all staged PNGs, synthesize audio, render 16:9 + <175s 9:16 + .srt + thumb -> `video_ready`."""
    eid = int(ep["episode_id"])
    story = copy.deepcopy(_ensure_story_populated(runner, state, state_path, ep, allow_network=True))
    all_scene_ids = _story_scene_ids(story)
    out_16x9, out_9x16, thumb_png = _resolve_long_outputs(ep, runner)
    out_srt = out_16x9.with_suffix(".srt")

    if not force and normalize_long_status(ep.get("status")) == STATUS_VIDEO_READY and out_16x9.is_file() and out_9x16.is_file():
        return {
            "ok": True,
            "already_rendered": True,
            "video_16x9": out_16x9,
            "video_9x16": out_9x16,
            "thumbnail": thumb_png,
            "srt_path": Path(ep["srt_path"]) if ep.get("srt_path") and Path(ep["srt_path"]).is_file() else (out_srt if out_srt.is_file() else None),
        }

    stage_dir = _stage_dir_for(eid)
    stage_dir.mkdir(parents=True, exist_ok=True)
    restore_staged_pngs_from_supabase(ep, stage_dir, store=runner.store)

    cf_ledger = _cloudflare_ledger(runner)
    utc_date_key = cf_ledger.date_key()
    reserve_imgs = estimate_unrendered_shorts_images(runner)
    avail_imgs = image_capacity(runner.cfg, cf_ledger, reserve_imgs)
    prev_ids = {int(x) for x in (ep.get("rendered_scene_ids") or []) if str(x).isdigit()}
    existing_urls = dict(ep.get("staged_scenes_urls") or {})
    snapshot_dir = V2_LOGS_DIR / f"long_ep_{eid:02d}_keyframes"

    def _rel(p: Path) -> str:
        try:
            return p.resolve().relative_to(runner.repo_root.resolve()).as_posix()
        except ValueError:
            return str(p.resolve())

    render_res: dict[str, Any] = {}
    audio_info: dict[str, Any] = {}
    scene_imgs: list[Path] = []
    postpone_err: ZinkerVisualPostponeError | None = None

    with tempfile.TemporaryDirectory(prefix=f"zinker_long_pub_{eid:02d}_") as tmp:
        work_dir = Path(tmp)
        try:
            scene_imgs = _call_generate_scene_images(
                ep,
                story,
                work_dir,
                ep_id=eid,
                max_new_images=avail_imgs,
                cf_ledger=cf_ledger,
                rendered_scene_ids=prev_ids,
            )
        except ZinkerVisualPostponeError as exc:
            postpone_err = exc
            record_long_failure(ep, str(exc), runner.now().isoformat(timespec="seconds"), is_postponement=True)
        finally:
            _mirror_workdir_pngs_to_stage_dir(work_dir, stage_dir)
            disk_scene_map = _scan_stage_dir_scenes(stage_dir, all_scene_ids)
            new_png_paths = [
                p
                for p in sorted(stage_dir.glob("*.png"))
                if p.is_file()
                and p.stat().st_size > 0
                and not str(existing_urls.get(p.name) or "").startswith(("http", "cloudinary://"))
            ]
            uploaded_urls = upload_staged_pngs_to_supabase(runner.store, eid, new_png_paths) if new_png_paths else {}
            new_files = {sid: path for sid, path in disk_scene_map.items() if sid not in prev_ids}
            newly_done_ids = durable_scene_ids(runner.store, new_files, {**existing_urls, **uploaded_urls})
            if newly_done_ids or uploaded_urls:
                neurons_per_img = int(getattr(cf_ledger, "neurons_per_image", 200) or 200)
                record_prep_batch(
                    ep,
                    utc_date_key,
                    newly_done_ids,
                    neurons_est=len(newly_done_ids) * neurons_per_img,
                    staged_urls=uploaded_urls or None,
                )
            save_long_episodes_doc(state, state_path)
            _sync_long_episodes(runner, [ep])

        if postpone_err is not None:
            return {"ok": False, "postponed": str(postpone_err)}

        if len(scene_imgs) < len(all_scene_ids):
            msg = (
                f"Incomplete scene visuals for final render: {len(scene_imgs)}/{len(all_scene_ids)} ready "
                f"(shorts_reserve={reserve_imgs}, {cf_ledger.summary()})"
            )
            record_long_failure(ep, msg, runner.now().isoformat(timespec="seconds"), is_postponement=True)
            save_long_episodes_doc(state, state_path)
            _sync_long_episodes(runner, [ep])
            return {"ok": False, "postponed": msg}

        audio_info = synthesize_v2_audio(ep, story, work_dir, channel_cfg=runner.cfg)
        render_fn = getattr(_long_renderer, "render_long_episode_bundle", None) or render_long_dual_aspect
        render_kwargs: dict[str, Any] = {
            "ep": ep,
            "story": story,
            "scene_images": scene_imgs,
            "audio_info": audio_info,
            "out_16x9_mp4": out_16x9,
            "out_9x16_mp4": out_9x16,
            "thumb_png": thumb_png,
            "snapshot_dir": snapshot_dir,
        }
        try:
            r_params = inspect.signature(render_fn).parameters
            accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in r_params.values())
            if "srt_path" in r_params:
                render_kwargs["srt_path"] = out_srt
            elif "out_srt" in r_params:
                render_kwargs["out_srt"] = out_srt
            if not accepts_var_kw:
                render_kwargs = {k: v for k, v in render_kwargs.items() if k in r_params}
        except (TypeError, ValueError):
            pass
        render_res = render_fn(**render_kwargs)

    resolved_srt: Path | None = None
    raw_srt = render_res.get("srt_path") or render_res.get("captions_srt_path")
    if raw_srt and Path(raw_srt).is_file():
        resolved_srt = Path(raw_srt)
    elif out_srt.is_file():
        resolved_srt = out_srt
    else:
        word_timings = list(audio_info.get("word_timings") or audio_info.get("words") or [])
        if word_timings:
            try:
                out_srt.write_text(build_srt_chunks(word_timings, max_words=6), encoding="utf-8")
                resolved_srt = out_srt
            except Exception as exc:
                logger.warning("Fallback .srt write failed for long_ep %s: %s", eid, exc)

    ep["duration_sec"] = render_res.get("duration_sec") or round(float(audio_info.get("total_duration") or 0.0), 2)
    ep["scenes_timing"] = render_res.get("scenes_timing") or []
    ep["video_16x9_path"] = _rel(out_16x9)
    ep["video_9x16_path"] = _rel(out_9x16)
    ep["thumbnail_path"] = _rel(thumb_png)
    if resolved_srt is not None:
        ep["srt_path"] = _rel(resolved_srt)

    ok_16, msg_16 = verify_16x9_video(
        out_16x9,
        duration_range=LONG_DURATION_BOUNDS,
        allowed_resolutions=((1920, 1080),),
    )
    ok_9, msg_9 = (
        verify_video_specs(out_9x16, duration_range=IG_CUTDOWN_DURATION_BOUNDS)
        if (out_9x16.is_file() or runner.cfg.has_target("ig"))
        else (True, "IG cutdown skipped")
    )
    if not ok_16 or not ok_9:
        out_16x9.unlink(missing_ok=True)
        out_9x16.unlink(missing_ok=True)
        reason = msg_16 if not ok_16 else msg_9
        record_long_failure(ep, reason, runner.now().isoformat(timespec="seconds"), is_postponement=False)
        save_long_episodes_doc(state, state_path)
        _sync_long_episodes(runner, [ep])
        raise RuntimeError(f"Long video verification failed: {reason}")

    ep["status"] = STATUS_VIDEO_READY
    ep["visual_source"] = _landscape_flux_model()
    ep.pop("postponed_reason", None)
    ep["updated_at"] = runner.now().isoformat(timespec="seconds")
    save_long_episodes_doc(state, state_path)
    _sync_long_episodes(runner, [ep])

    return {
        "ok": True,
        "video_16x9": out_16x9,
        "video_9x16": out_9x16,
        "thumbnail": thumb_png,
        "srt_path": resolved_srt,
    }


def _strip_shorts_tag(text: str) -> str:
    cleaned = _SHORTS_TAG_RE.sub("", str(text or ""))
    return re.sub(r" {2,}", " ", cleaned).strip()


def _publish_long_episode(
    runner: BasePipelineRunner,
    state: dict[str, Any],
    state_path: Path,
    ep: dict[str, Any],
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Publish rendered `video_ready` long episode to YT (16:9 + .srt), IG Reels (<175s 9:16), and FB."""
    eid = int(ep["episode_id"])
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])
    story = copy.deepcopy(ep.get("story_override") or {})
    out_16x9, out_9x16, thumb_png = _resolve_long_outputs(ep, runner)
    raw_srt = ep.get("srt_path")
    srt_file = Path(raw_srt) if raw_srt else out_16x9.with_suffix(".srt")
    if not srt_file.is_absolute() and not srt_file.is_file():
        candidate_srt = runner.repo_root / srt_file
        if candidate_srt.is_file():
            srt_file = candidate_srt

    if not force:
        min_gap_override = getattr(runner, "_min_gap_override", None)
        gap_ok, gap_reason = check_cross_channel_gap(
            runner, episodes, min_gap_minutes=min_gap_override
        )
        if not gap_ok:
            record_long_failure(ep, gap_reason, runner.now().isoformat(timespec="seconds"), is_postponement=True)
            save_long_episodes_doc(state, state_path)
            _sync_long_episodes(runner, [ep])
            return {
                "channel": runner.cfg.slug,
                "mode": "long_publish",
                "ok": True,
                "paced": gap_reason,
                "episode_id": eid,
                "status": ep.get("status"),
            }

    meta_kwargs: dict[str, Any] = {
        "scenes_timing": ep.get("scenes_timing"),
        "duration_sec": ep.get("duration_sec"),
        "playlist_name": LONG_PLAYLIST_NAME,
    }
    try:
        m_params = inspect.signature(build_long_episode_metadata).parameters
        if "media_attributions" in m_params:
            meta_kwargs["media_attributions"] = ep.get("media_attributions") or story.get("media_attributions")
    except (TypeError, ValueError):
        pass
    meta = build_long_episode_metadata(ep, story, **meta_kwargs)

    yt_title = _strip_shorts_tag(meta.get("youtube_title") or ep.get("title") or "")
    yt_desc = _strip_shorts_tag(meta.get("youtube_description") or "")
    yt_tags = [t for t in (meta.get("youtube_tags") or []) if str(t).strip().lower() != "shorts"]

    fb_mode = str(runner.cfg.extra.get("fb_upload_mode", "standalone")).strip().lower() or "standalone"
    fb_suppressed = fb_mode in {"off", "disabled", "ig_crosspost"}
    yt_enabled = runner.cfg.has_target("yt") and not bool(ep.get("youtube_url"))
    ig_enabled = runner.cfg.has_target("ig") and not bool(ep.get("instagram_url"))
    fb_enabled = runner.cfg.has_target("fb") and not fb_suppressed and not bool(ep.get("facebook_url"))
    from core.pipeline.upload_guard import guarded

    def checkpoint():
        save_long_episodes_doc(state, state_path)

    attempts_before = int(ep.get("attempts") or 0)
    long_cld_ep_id = 100_000 + eid

    # 1. YouTube regular Video upload (16:9, watch?v=, zero #Shorts, optional .srt)
    if yt_enabled:
        yt_reserve = estimate_due_shorts_yt_units(runner)
        if not runner.quota.can_upload() or not runner.quota.can_spend(LONG_YT_NEED_UNITS, optional=True, reserve=yt_reserve):
            reason = f"YouTube quota reserved for Shorts ({runner.quota.summary()}, shorts_reserve={yt_reserve})"
            record_long_failure(ep, reason, runner.now().isoformat(timespec="seconds"), is_postponement=True)
            save_long_episodes_doc(state, state_path)
            _sync_long_episodes(runner, [ep])
        else:
            yt_rep = runner.yt.check_youtube_config(verify_live=True)
            if yt_rep.get("ready_to_upload") and not yt_rep.get("collision_blocked"):
                planned_units = LONG_YT_NEED_UNITS

                def _can_reserve_optional(cost: int) -> bool:
                    nonlocal planned_units
                    if runner.quota.can_spend(planned_units + cost, optional=True, reserve=yt_reserve):
                        planned_units += cost
                        return True
                    return False

                thumb_ok = thumb_png.is_file() and _can_reserve_optional(COST_TABLE["thumbnail"])
                captions_ok = srt_file.is_file() and _can_reserve_optional(COST_TABLE["caption"])
                comment_ok = bool(meta.get("youtube_comment_cta")) and _can_reserve_optional(COST_TABLE["comment"])

                try:
                    if hasattr(runner.yt, "upload_long_video"):
                        yt_res = guarded(runner, ep, "youtube", checkpoint, runner.yt.upload_long_video, long=True, force=force)(
                            video_path=out_16x9,
                            title=yt_title,
                            description=yt_desc,
                            tags=yt_tags,
                            default_tags=yt_tags,
                            hashtag_suffix="",
                            thumbnail_path=thumb_png if thumb_ok else None,
                            made_for_kids=bool(runner.cfg.made_for_kids),
                            comment_text=meta["youtube_comment_cta"] if comment_ok else None,
                            captions_srt_path=srt_file if captions_ok else None,
                        )
                    else:
                        yt_res = guarded(runner, ep, "youtube", checkpoint, runner.yt.upload_short, long=True, force=force)(
                            video_path=out_16x9,
                            title=yt_title,
                            description=yt_desc,
                            tags=yt_tags,
                            default_tags=yt_tags,
                            hashtag_suffix="",
                            thumbnail_path=thumb_png if thumb_ok else None,
                            made_for_kids=bool(runner.cfg.made_for_kids),
                            comment_text=meta["youtube_comment_cta"] if comment_ok else None,
                            is_short=False,
                        )
                    op_id = yt_res.get("operation_id")
                    op_day = yt_res.get("quota_day")
                    if yt_res.get("thumbnail_attempted"):
                        runner.quota.record(
                            COST_TABLE["thumbnail"],
                            "thumbnail",
                            operation_id=f"{op_id}:thumbnail" if op_id else None,
                            day=op_day,
                        )
                    if yt_res.get("captions_attempted") or yt_res.get("caption_id"):
                        runner.quota.record(
                            COST_TABLE["caption"],
                            "caption",
                            operation_id=f"{op_id}:caption" if op_id else None,
                            day=op_day,
                        )
                    if yt_res.get("comment_id"):
                        runner.quota.record(
                            COST_TABLE["comment"],
                            "comment",
                            operation_id=f"{op_id}:comment" if op_id else None,
                            day=op_day,
                        )

                    vid = yt_res.get("video_id") or extract_video_id(yt_res.get("url"))
                    ep["youtube_url"] = f"https://www.youtube.com/watch?v={vid}" if vid else yt_res["url"]
                    ep["youtube_title"] = yt_title
                    ep["youtube_description"] = yt_desc
                    ep["youtube_tags"] = yt_tags
                    ep["last_uploaded_at"] = runner.now().isoformat(timespec="seconds")

                    checkpoint()
                    if vid and runner.quota.can_spend(
                        COST_TABLE["playlist_insert"] + COST_TABLE["list"],
                        optional=True,
                        reserve=yt_reserve,
                    ):
                        try:
                            pl_id = runner.yt.ensure_playlist_and_add(
                                ep,
                                video_id=vid,
                                playlist_name=LONG_PLAYLIST_NAME,
                                on_quota=runner.quota.record,
                            )
                            if pl_id:
                                ep["youtube_playlist_id"] = pl_id
                        except Exception as exc:
                            logger.warning("Long playlist insert skipped: %s", exc)
                    save_long_episodes_doc(state, state_path)
                    _sync_long_episodes(runner, [ep])
                except Exception as exc:
                    is_q = "quota" in str(exc).lower() or "429" in str(exc)
                    logger.warning("YouTube long upload failed for long_ep %s: %s", eid, exc)
                    record_long_failure(
                        ep,
                        f"YT failed: {str(exc)[:200]}",
                        runner.now().isoformat(timespec="seconds"),
                        is_postponement=is_q,
                    )
                    save_long_episodes_doc(state, state_path)
                    _sync_long_episodes(runner, [ep])
            else:
                reason = f"YouTube skipped: {yt_rep.get('error') or 'not ready or collision blocked'}"
                record_long_failure(ep, reason, runner.now().isoformat(timespec="seconds"), is_postponement=True)
                save_long_episodes_doc(state, state_path)
                _sync_long_episodes(runner, [ep])

    # 2. Instagram Reels cutdown upload (<175s 9:16 vertical render via Cloudinary)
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
                ig_res = guarded(runner, ep, "instagram", checkpoint, runner.meta.upload_ig_reel, long=True, force=force)(
                    video_path=out_9x16 if out_9x16.is_file() else None,
                    caption=meta["instagram_caption"],
                    video_url=cld_url if cld_url and "res.cloudinary.com" in cld_url else None,
                    poll_timeout=300.0,
                )
                ep["instagram_url"] = ig_res["url"]
                ep["instagram_caption"] = meta["instagram_caption"]
                ep["last_uploaded_at"] = runner.now().isoformat(timespec="seconds")
                if ig_res.get("media_id") and meta.get("youtube_comment_cta"):
                    runner.meta.post_ig_comment(ig_res["media_id"], meta["youtube_comment_cta"])
                save_long_episodes_doc(state, state_path)
                _sync_long_episodes(runner, [ep])
            except Exception as exc:
                logger.warning("Instagram long Reels upload failed for long_ep %s: %s", eid, exc)
                record_long_failure(
                    ep,
                    f"IG failed: {str(exc)[:200]}",
                    runner.now().isoformat(timespec="seconds"),
                    is_postponement=False,
                )
                save_long_episodes_doc(state, state_path)
                _sync_long_episodes(runner, [ep])
        else:
            reason = (
                "IG publishing limit reached"
                if limit_rep.get("remaining") == 0
                else (ig_rep.get("error") or "IG not ready or collision blocked")
            )
            record_long_failure(
                ep,
                f"Instagram skipped: {reason}",
                runner.now().isoformat(timespec="seconds"),
                is_postponement=True,
            )
            save_long_episodes_doc(state, state_path)
            _sync_long_episodes(runner, [ep])

    # 3. Facebook Page Video/Reel upload (suppressed when fb_upload_mode is ig_crosspost or off)
    if fb_enabled:
        fb_rep = runner.meta.check_facebook_config(verify_live=True)
        if fb_rep.get("ready_to_upload") and not fb_rep.get("collision_blocked"):
            try:
                fb_res = guarded(runner, ep, "facebook", checkpoint, runner.meta.upload_fb_reel, long=True, force=force)(
                    video_path=out_16x9,
                    description=meta["facebook_caption"],
                    title=yt_title,
                )
                ep["facebook_url"] = fb_res["url"]
                ep["last_uploaded_at"] = runner.now().isoformat(timespec="seconds")
                if fb_res.get("video_id") and meta.get("youtube_comment_cta"):
                    runner.meta.post_fb_comment(fb_res["video_id"], meta["youtube_comment_cta"])
                save_long_episodes_doc(state, state_path)
                _sync_long_episodes(runner, [ep])
            except Exception as exc:
                logger.warning("Facebook long video upload failed for long_ep %s: %s", eid, exc)
                record_long_failure(
                    ep,
                    f"FB failed: {str(exc)[:200]}",
                    runner.now().isoformat(timespec="seconds"),
                    is_postponement=False,
                )
                save_long_episodes_doc(state, state_path)
                _sync_long_episodes(runner, [ep])
        else:
            reason = f"Facebook skipped: {fb_rep.get('error') or 'not ready or collision blocked'}"
            record_long_failure(ep, reason, runner.now().isoformat(timespec="seconds"), is_postponement=True)
            save_long_episodes_doc(state, state_path)
            _sync_long_episodes(runner, [ep])

    # 4. Finalize + clean temporary caches once all enabled targets succeeded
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
        ep["status"] = STATUS_UPLOADED
        ep.pop("postponed_reason", None)
        ep.pop("last_error", None)
        checkpoint()
        try:
            if ep.get("cloudinary_public_id") or "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
                cld_cleanup = {**ep, "episode_id": long_cld_ep_id}
                runner.meta.delete_cloudinary_cache(cld_cleanup)
                ep.pop("cloudinary_public_id", None)
                ep.pop("storage_video_url", None)
            cleanup_supabase_staging(runner.store, ep)
            ep.pop("staged_scenes_urls", None)
        except Exception:
            print("::warning::Long episode published. Temporary media cleanup remains pending.")

    ep["updated_at"] = runner.now().isoformat(timespec="seconds")
    save_long_episodes_doc(state, state_path)
    _sync_long_episodes(runner, [ep])

    return {
        "channel": runner.cfg.slug,
        "mode": "long_publish",
        "ok": not missing,
        "postponed": bool(missing and ep.get("postponed_reason") and
                          int(ep.get("attempts") or 0) == attempts_before and not ep.get("quarantined")),
        "episode_id": eid,
        "status": ep.get("status"),
        "youtube_url": ep.get("youtube_url"),
        "instagram_url": ep.get("instagram_url"),
        "facebook_url": ep.get("facebook_url"),
    }


@workload("long")
def run_long_prep(
    runner: BasePipelineRunner,
    *,
    dry_run: bool = False,
    allow_network: bool = True,
    ep_id: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Prep phase: create `script_ready` episode if needed and run 1 UTC-day 16:9 image batch."""
    ensure_v2_dirs()
    state_path = _state_file_path(runner)
    state = load_long_episodes_doc(state_path)
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])

    def _pick_target_ep() -> dict[str, Any] | None:
        return next(
            (
                e
                for e in episodes
                if isinstance(e, dict)
                and (ep_id is None or int(e.get("episode_id") or 0) == int(ep_id))
                and (force or str(e.get("status") or "").strip().lower() not in _PROTECTED_STATUSES)
                and normalize_long_status(e.get("status")) != STATUS_UPLOADED
                and normalize_long_status(e.get("status")) != STATUS_VIDEO_READY
                and (force or not e.get("quarantined"))
            ),
            None,
        )

    if ep_id is not None and not force:
        explicit_ep = next(
            (e for e in episodes if isinstance(e, dict) and int(e.get("episode_id") or 0) == int(ep_id)),
            None,
        )
        if explicit_ep is not None and str(explicit_ep.get("status") or "").strip().lower() in _PROTECTED_STATUSES:
            return {
                "channel": runner.cfg.slug,
                "mode": "long_prep",
                "ok": True,
                "action": "already_completed",
                "episode_id": int(ep_id),
                "status": str(explicit_ep.get("status")),
            }

    target_ep = _pick_target_ep()
    rotated_from_id: int | None = None
    rotated_reason: str | None = None

    if target_ep is None:
        next_id = max([int(e.get("episode_id") or 0) for e in episodes if isinstance(e, dict)], default=0) + 1
        sched_date = _next_long_schedule_date(state, _resolve_logical_date(runner), prep_days_needed=2)
        if dry_run:
            ctx = gather_long_episode_context(runner.cfg, long_episodes=episodes, allow_network=False)
            cf_ledger = _cloudflare_ledger(runner)
            reserve_imgs = estimate_unrendered_shorts_images(runner)
            return {
                "channel": runner.cfg.slug,
                "mode": "long_prep",
                "dry_run": True,
                "would_create_episode_id": next_id,
                "scheduled_date": sched_date,
                "recommended_hook_framework": ctx["recommended_hook_framework"],
                "daily_context_loaded": bool(ctx.get("daily_context_block")),
                "shorts_image_reserve": reserve_imgs,
                "available_images": image_capacity(runner.cfg, cf_ledger, reserve_imgs),
            }
        target_ep = _create_long_episode_entry(runner, state, state_path, allow_network=allow_network)
    elif dry_run:
        cf_ledger = _cloudflare_ledger(runner)
        reserve_imgs = estimate_unrendered_shorts_images(runner)
        avail_imgs = image_capacity(runner.cfg, cf_ledger, reserve_imgs)
        return {
            "channel": runner.cfg.slug,
            "mode": "long_prep",
            "dry_run": True,
            "existing_episode_id": target_ep.get("episode_id"),
            "status": normalize_long_status(target_ep.get("status")),
            "scheduled_date": target_ep.get("scheduled_date"),
            "title": target_ep.get("title"),
            "scenes_done": int(target_ep.get("scenes_done") or len(target_ep.get("rendered_scene_ids") or [])),
            "scenes_total": int(target_ep.get("scenes_total") or len(_story_scene_ids(target_ep.get("story_override") or {}))),
            "next_batch": next_scenes_batch(target_ep, avail_imgs, force=force),
            "shorts_image_reserve": reserve_imgs,
            "available_images": avail_imgs,
        }
    elif not force and ep_id is None:
        story_obj = target_ep.get("story_override")
        needs_story = not (
            isinstance(story_obj, dict) and len(story_obj.get("scenes") or []) >= 12
        )
        if str(target_ep.get("status") or "").strip().lower() == STATUS_DRAFTING or needs_story:
            quarantine_reason = _quarantine_expired_or_capped_draft(
                runner, state, state_path, target_ep, force=False
            )
            if quarantine_reason in ("draft_ttl_expired", "draft_retry_cap"):
                # Bounded single-retry rotation: never loop if the replacement also fails.
                rotated_from_id = int(target_ep["episode_id"])
                rotated_reason = quarantine_reason
                replacement = _pick_target_ep()
                if replacement is None:
                    replacement = _create_long_episode_entry(
                        runner, state, state_path, allow_network=allow_network
                    )
                target_ep = replacement

    res = _prep_one_batch(runner, state, state_path, target_ep, force=force, allow_network=allow_network)
    if rotated_from_id is not None:
        res["rotated_from_episode_id"] = rotated_from_id
        res["rotated_reason"] = rotated_reason
    return res


@workload("long")
def run_long_publish(
    runner: BasePipelineRunner,
    *,
    ep_id: int | None = None,
    dry_run: bool = False,
    render_only: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Render (if not yet `video_ready`) and publish a ready long episode to YT + IG Reels + FB."""
    ensure_v2_dirs()
    state_path = _state_file_path(runner)
    state = load_long_episodes_doc(state_path)
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])
    today_iso = _resolve_logical_date(runner).isoformat()

    candidates = [
        e
        for e in episodes
        if isinstance(e, dict)
        and (ep_id is None or int(e.get("episode_id") or 0) == int(ep_id))
        and (force or str(e.get("status") or "").strip().lower() != STATUS_DRAFTING)
        and (force or normalize_long_status(e.get("status")) != STATUS_UPLOADED)
        and (ep_id is not None or force or str(e.get("scheduled_date") or today_iso) <= today_iso)
        and (force or not e.get("quarantined"))
    ]
    if not candidates:
        return {"channel": runner.cfg.slug, "mode": "long_publish", "matched": 0, "ok": True}

    ep = candidates[0]
    eid = int(ep["episode_id"])
    if dry_run:
        yt_reserve = estimate_due_shorts_yt_units(runner)
        return {
            "channel": runner.cfg.slug,
            "mode": "long_publish",
            "dry_run": True,
            "matched": 1,
            "episode_id": eid,
            "title": ep.get("title"),
            "status": normalize_long_status(ep.get("status")),
            "scheduled_date": ep.get("scheduled_date"),
            "targets": list(runner.cfg.upload_targets),
            "shorts_yt_reserve": yt_reserve,
            "youtube_quota": runner.quota.summary(),
        }

    render_res = _render_long_episode(runner, state, state_path, ep, force=force)
    if not render_res.get("ok"):
        return {
            "channel": runner.cfg.slug,
            "mode": "long_publish",
            "ok": False,
            "episode_id": eid,
            "postponed": render_res.get("postponed"),
        }

    if render_only:
        return {
            "channel": runner.cfg.slug,
            "mode": "long_publish",
            "render_only": True,
            "ok": True,
            "episode_id": eid,
            "status": ep.get("status"),
            "video_16x9": str(render_res["video_16x9"]),
            "video_9x16": str(render_res["video_9x16"]),
            "thumbnail": str(render_res["thumbnail"]),
            "srt_path": str(render_res["srt_path"]) if render_res.get("srt_path") else None,
        }

    return _publish_long_episode(runner, state, state_path, ep, force=force)


@workload("long")
def run_long_step(
    runner: BasePipelineRunner,
    *,
    ep_id: int | None = None,
    dry_run: bool = False,
    render_only: bool = False,
    force: bool = False,
    allow_network: bool | None = None,
    script_only: bool = False,
) -> dict[str, Any]:
    """Advance Zinker's multi-day long pipeline by one step:
    - No active episode: create `script_ready` + run Day-1 image prep batch.
    - `script_ready` / `rendering_day_<k>` incomplete: run 1 UTC-day batch (`can_prep_today` + Shorts reserve).
    - All scenes done (`rendering_day_<k>` complete): render 16:9 + <175s 9:16 + .srt + thumb -> `video_ready`.
    - `video_ready` and due (`scheduled_date <= today` or `ep_id`/`force`): publish when YT quota + gap allow -> `uploaded`.
    """
    ensure_v2_dirs()
    state_path = _state_file_path(runner)
    state = load_long_episodes_doc(state_path)
    episodes: list[dict[str, Any]] = state.setdefault("episodes", [])
    today_iso = _resolve_logical_date(runner).isoformat()
    net_ok = (not dry_run) if allow_network is None else bool(allow_network)

    if ep_id is not None:
        target_ep = next(
            (e for e in episodes if isinstance(e, dict) and int(e.get("episode_id") or 0) == int(ep_id)),
            None,
        )
        if target_ep is None:
            return {
                "channel": runner.cfg.slug,
                "mode": "long_step",
                "ok": False,
                "matched": 0,
                "error": f"Long episode {ep_id} not found",
            }
        if not force and str(target_ep.get("status") or "").strip().lower() in _PROTECTED_STATUSES:
            return {
                "channel": runner.cfg.slug,
                "mode": "long_step",
                "ok": True,
                "action": "already_completed",
                "episode_id": int(ep_id),
                "status": str(target_ep.get("status")),
            }
        if not force and normalize_long_status(target_ep.get("status")) == STATUS_UPLOADED:
            return {
                "channel": runner.cfg.slug,
                "mode": "long_step",
                "ok": True,
                "action": "already_uploaded",
                "episode_id": int(ep_id),
                "status": STATUS_UPLOADED,
            }
    else:
        target_ep = next_long_job(episodes, today_iso)

    if target_ep is None:
        if dry_run:
            prep_preview = run_long_prep(runner, dry_run=True, allow_network=False, force=force)
            return {**prep_preview, "mode": "long_step", "action": "create_and_prep_day_1"}
        target_ep = _create_long_episode_entry(runner, state, state_path, allow_network=net_ok)
    elif str(target_ep.get("status") or "").strip().lower() == STATUS_DRAFTING and not dry_run:
        quarantine_reason = _quarantine_expired_or_capped_draft(
            runner, state, state_path, target_ep, force=bool(force and ep_id is not None)
        )
        if quarantine_reason:
            return {
                "channel": runner.cfg.slug,
                "mode": "long_step",
                "action": "deferred",
                "deferred": quarantine_reason,
                "episode_id": int(target_ep["episode_id"]),
                "status": STATUS_DRAFTING,
                "quarantined": True,
                "rotated": True,
            }
        _ensure_story_populated(runner, state, state_path, target_ep, allow_network=net_ok)

    if script_only:
        return {"episode_id": target_ep["episode_id"], "status": target_ep["status"]}
    eid = int(target_ep["episode_id"])
    norm_status = normalize_long_status(target_ep.get("status"))

    if norm_status == STATUS_UPLOADED and force:
        res = run_long_publish(runner, ep_id=eid, dry_run=dry_run, render_only=render_only, force=True)
        return {**res, "mode": "long_step", "action": "forced_republish"}

    if norm_status == STATUS_VIDEO_READY:
        if dry_run:
            yt_reserve = estimate_due_shorts_yt_units(runner)
            gap_ok, gap_reason = check_cross_channel_gap(runner, episodes)
            return {
                "channel": runner.cfg.slug,
                "mode": "long_step",
                "dry_run": True,
                "action": "publish" if (ep_id is not None or force or str(target_ep.get("scheduled_date") or today_iso) <= today_iso) else "waiting_schedule",
                "episode_id": eid,
                "status": norm_status,
                "scheduled_date": target_ep.get("scheduled_date"),
                "title": target_ep.get("title"),
                "shorts_yt_reserve": yt_reserve,
                "youtube_quota": runner.quota.summary(),
                "gap_ok": gap_ok,
                "gap_reason": gap_reason,
            }
        if render_only:
            render_res = _render_long_episode(runner, state, state_path, target_ep, force=force)
            return {
                "channel": runner.cfg.slug,
                "mode": "long_step",
                "render_only": True,
                "ok": bool(render_res.get("ok")),
                "episode_id": eid,
                "status": target_ep.get("status"),
                "video_16x9": str(render_res.get("video_16x9") or ""),
                "video_9x16": str(render_res.get("video_9x16") or ""),
                "thumbnail": str(render_res.get("thumbnail") or ""),
            }
        if ep_id is None and not force and str(target_ep.get("scheduled_date") or today_iso) > today_iso:
            return {
                "channel": runner.cfg.slug,
                "mode": "long_step",
                "ok": True,
                "action": "waiting_schedule",
                "episode_id": eid,
                "status": norm_status,
                "scheduled_date": target_ep.get("scheduled_date"),
            }
        pub_res = _publish_long_episode(runner, state, state_path, target_ep, force=force)
        return {**pub_res, "mode": "long_step", "action": "publish"}

    # Status is `script_ready` or `rendering_day_<k>`
    if dry_run:
        cf_ledger = _cloudflare_ledger(runner)
        reserve_imgs = estimate_unrendered_shorts_images(runner)
        avail_imgs = image_capacity(runner.cfg, cf_ledger, reserve_imgs)
        can_today, can_reason = can_prep_today(target_ep, cf_ledger.date_key(), force=force)
        done_now = _all_ai_scenes_done(target_ep)
        return {
            "channel": runner.cfg.slug,
            "mode": "long_step",
            "dry_run": True,
            "action": "render_and_publish" if done_now else ("prep_batch" if can_today else "waiting_utc_reset"),
            "episode_id": eid,
            "status": norm_status,
            "title": target_ep.get("title"),
            "scheduled_date": target_ep.get("scheduled_date"),
            "scenes_done": int(target_ep.get("scenes_done") or len(target_ep.get("rendered_scene_ids") or [])),
            "scenes_total": int(target_ep.get("scenes_total") or len(_story_scene_ids(target_ep.get("story_override") or {}))),
            "can_prep_today": can_today,
            "wait_reason": can_reason,
            "next_batch": [] if done_now else next_scenes_batch(target_ep, avail_imgs, force=force),
            "shorts_image_reserve": reserve_imgs,
            "available_images": avail_imgs,
            "cloudflare": cf_ledger.summary(),
        }

    prep_res: dict[str, Any] | None = None
    if not _all_ai_scenes_done(target_ep):
        prep_res = _prep_one_batch(runner, state, state_path, target_ep, force=force, allow_network=net_ok)
        if not _all_ai_scenes_done(target_ep):
            step_action = (
                "waiting_utc_reset"
                if prep_res.get("waiting_utc_reset")
                else ("postponed" if prep_res.get("postponed") else "prep_batch")
            )
            return {**prep_res, "mode": "long_step", "action": step_action}

    # Keep staged images until release day instead of losing an early MP4 with the CI runner.
    if ep_id is None and not force and not render_only and str(target_ep.get("scheduled_date") or today_iso) > today_iso:
        return {
            "channel": runner.cfg.slug,
            "mode": "long_step",
            "action": "waiting_schedule",
            "ok": True,
            "episode_id": eid,
            "status": target_ep.get("status"),
            "scheduled_date": target_ep.get("scheduled_date"),
            "staged_images": int((prep_res or {}).get("staged_images") or 0),
        }

    # All scenes are ready -> final render -> `video_ready`
    render_res = _render_long_episode(runner, state, state_path, target_ep, force=force)
    if not render_res.get("ok"):
        return {
            "channel": runner.cfg.slug,
            "mode": "long_step",
            "action": "render",
            "ok": False,
            "episode_id": eid,
            "status": target_ep.get("status"),
            "postponed": render_res.get("postponed"),
        }

    if render_only:
        return {
            "channel": runner.cfg.slug,
            "mode": "long_step",
            "action": "render_only",
            "render_only": True,
            "ok": True,
            "episode_id": eid,
            "status": target_ep.get("status"),
            "video_16x9": str(render_res["video_16x9"]),
            "video_9x16": str(render_res["video_9x16"]),
            "thumbnail": str(render_res["thumbnail"]),
            "srt_path": str(render_res["srt_path"]) if render_res.get("srt_path") else None,
        }

    pub_res = _publish_long_episode(runner, state, state_path, target_ep, force=force)
    return {
        **pub_res,
        "mode": "long_step",
        "action": "render_and_publish",
        "staged_images": int((prep_res or {}).get("staged_images") or 0),
    }


def get_long_status(runner: BasePipelineRunner) -> dict[str, Any]:
    """Return structured status for Zinker's multi-day long episodes and quota reserves."""
    state = load_long_episodes_doc(_state_file_path(runner))
    eps = [e for e in (state.get("episodes") or []) if isinstance(e, dict)]
    counts: dict[str, int] = {}
    active: list[dict[str, Any]] = []
    for e in eps:
        st = normalize_long_status(e.get("status"))
        counts[st] = counts.get(st, 0) + 1
        if st != STATUS_UPLOADED:
            active.append(
                {
                    "episode_id": e.get("episode_id"),
                    "title": e.get("title"),
                    "status": st,
                    "scenes_done": int(e.get("scenes_done") or len(e.get("rendered_scene_ids") or [])),
                    "scenes_total": int(e.get("scenes_total") or len(_story_scene_ids(e.get("story_override") or {}))),
                    "prep_day_index": int(e.get("prep_day_index") or 0),
                    "prep_days_needed": int(e.get("prep_days_needed") or 0),
                    "last_prep_utc_date": e.get("last_prep_utc_date"),
                    "scheduled_date": e.get("scheduled_date"),
                    "quarantined": bool(e.get("quarantined")),
                    "postponed_reason": e.get("postponed_reason"),
                }
            )
    cf_ledger = _cloudflare_ledger(runner)
    return {
        "channel": runner.cfg.slug,
        "total": len(eps),
        "counts": counts,
        "active_episodes": active,
        "cloudflare": cf_ledger.summary(),
        "shorts_image_reserve": estimate_unrendered_shorts_images(runner),
        "youtube_quota": runner.quota.summary(),
        "shorts_yt_reserve": estimate_due_shorts_yt_units(runner),
    }


def print_long_status(runner: BasePipelineRunner) -> dict[str, Any]:
    summary = get_long_status(runner)
    print(
        f"[zinker-long] {summary['total']} long episodes | {summary['counts']} | "
        f"{summary['cloudflare']} (shorts_img_reserve={summary['shorts_image_reserve']}) | "
        f"{summary['youtube_quota']} (shorts_yt_reserve={summary['shorts_yt_reserve']})"
    )
    return summary


__all__ = [
    "DEFAULT_MAX_IMAGES_PER_DAY",
    "IG_CUTDOWN_DURATION_BOUNDS",
    "LONG_DURATION_BOUNDS",
    "ZINKER_LONG_TABLE",
    "get_long_status",
    "print_long_status",
    "run_long_prep",
    "run_long_publish",
    "run_long_step",
]
