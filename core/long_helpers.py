"""Shared multi-day (2-3+ day) Long Episode state machine, staging, and budget helpers.

Used by both Tiny Genius and Zinker long-form pipelines so multi-day FLUX
scene preparation never starves daily 3x/day Shorts of Cloudflare neurons or
YouTube Data API quota, while keeping per-channel credential/storage isolation.
"""

from __future__ import annotations

import datetime as dt
import heapq
import json
import logging
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

import requests

from core.shared.supabase_rest import auth_headers
from core.shared.util import parse_iso_dt

logger = logging.getLogger("core.long_helpers")

# ---------------------------------------------------------------------------
# State machine constants & helpers
# ---------------------------------------------------------------------------

MAX_FAILED_ATTEMPTS = 3

STATUS_DRAFTING = "drafting"
STATUS_SCRIPT_READY = "script_ready"
STATUS_RENDERING_DAY_1 = "rendering_day_1"
STATUS_RENDERING_DAY_2 = "rendering_day_2"
STATUS_RENDERING_DAY_3 = "rendering_day_3"
STATUS_VIDEO_READY = "video_ready"
STATUS_UPLOADED = "uploaded"

LONG_BASE_STATUSES: tuple[str, ...] = (
    STATUS_DRAFTING,
    STATUS_SCRIPT_READY,
    STATUS_RENDERING_DAY_1,
    STATUS_RENDERING_DAY_2,
    STATUS_RENDERING_DAY_3,
    STATUS_VIDEO_READY,
    STATUS_UPLOADED,
)

RENDERING_DAY_RE = re.compile(r"^rendering_day_([1-9]\d*)$", re.IGNORECASE)

_LEGACY_STATUS_MAP: dict[str, str] = {
    "pending": STATUS_SCRIPT_READY,
    "staged_half": STATUS_RENDERING_DAY_1,
    "generated": STATUS_VIDEO_READY,
    "scheduled": STATUS_VIDEO_READY,
}


def rendering_day_status(day_index: int) -> str:
    """Return canonical `rendering_day_<k>` status string for 1-based `day_index`."""
    idx = max(1, int(day_index))
    return f"rendering_day_{idx}"


def parse_rendering_day(status: Any) -> int | None:
    """Return 1-based day index if `status` matches `rendering_day_<k>`, else None."""
    text = str(status or "").strip().lower()
    m = RENDERING_DAY_RE.match(text)
    if m:
        return int(m.group(1))
    return None


def is_rendering_status(status: Any) -> bool:
    """Return True if `status` is any `rendering_day_<k>` state."""
    return parse_rendering_day(status) is not None


def is_valid_long_status(status: Any) -> bool:
    """Return True if `status` is a canonical long-episode state machine value."""
    text = str(status or "").strip().lower()
    if text in {STATUS_DRAFTING, STATUS_SCRIPT_READY, STATUS_VIDEO_READY, STATUS_UPLOADED}:
        return True
    return parse_rendering_day(text) is not None


def normalize_long_status(status: Any) -> str:
    """Normalize canonical or legacy long-episode statuses to the N-day state machine."""
    text = str(status or "").strip().lower()
    if not text:
        return STATUS_SCRIPT_READY
    if text in _LEGACY_STATUS_MAP:
        return _LEGACY_STATUS_MAP[text]
    day_k = parse_rendering_day(text)
    if day_k is not None:
        return rendering_day_status(day_k)
    if text in {STATUS_DRAFTING, STATUS_SCRIPT_READY, STATUS_VIDEO_READY, STATUS_UPLOADED}:
        return text
    return STATUS_SCRIPT_READY


def _status_rank(status: Any) -> int:
    norm = normalize_long_status(status)
    if norm == STATUS_DRAFTING:
        return -1
    if norm == STATUS_SCRIPT_READY:
        return 0
    day_k = parse_rendering_day(norm)
    if day_k is not None:
        return day_k
    if norm == STATUS_VIDEO_READY:
        return 1000
    if norm == STATUS_UPLOADED:
        return 2000
    return 0


def record_long_failure(
    ep: dict[str, Any],
    err: str,
    now_iso: str,
    *,
    is_postponement: bool = False,
    max_attempts: int = MAX_FAILED_ATTEMPTS,
) -> dict[str, Any]:
    """Record a failure or postponement on `ep`.

    Postponements and quota/budget errors never increment `attempts` or trigger
    quarantine. Real failures increment `attempts` and set `quarantined=True`
    once `attempts >= max_attempts`.
    """
    msg = str(err or "unknown error").strip()
    ep["updated_at"] = now_iso
    if is_postponement:
        ep["postponed_reason"] = msg[:220]
        return ep
    ep["last_error"] = msg[:280]
    attempts = int(ep.get("attempts") or 0) + 1
    ep["attempts"] = attempts
    if attempts >= max(1, int(max_attempts)):
        ep["quarantined"] = True
        ep["postponed_reason"] = f"Quarantined after {attempts} failed attempts: {ep['last_error'][:160]}"
    return ep


# ---------------------------------------------------------------------------
# Multi-day prep planning & state transitions
# ---------------------------------------------------------------------------


def _extract_scene_ids(ep: dict[str, Any]) -> list[int]:
    story = ep.get("story_override") or ep.get("script_override")
    if isinstance(story, dict) and isinstance(story.get("scenes"), list) and story["scenes"]:
        ids: list[int] = []
        for idx, sc in enumerate(story["scenes"], start=1):
            if isinstance(sc, dict) and sc.get("id") is not None:
                try:
                    ids.append(int(sc["id"]))
                    continue
                except (TypeError, ValueError):
                    pass
            ids.append(idx)
        return ids
    raw_scenes = ep.get("scenes")
    if isinstance(raw_scenes, list) and raw_scenes:
        return list(range(1, len(raw_scenes) + 1))
    total = int(ep.get("scenes_total") or ep.get("scene_count") or 0)
    if total > 0:
        return list(range(1, total + 1))
    return []


def _resolve_total_scenes(ep: dict[str, Any]) -> int:
    explicit = int(ep.get("scenes_total") or ep.get("scene_count") or 0)
    ids = _extract_scene_ids(ep)
    return max(explicit, len(ids))


def long_publish_date(episodes, today, prep_days):
    """Day one includes today's batch. Keep two calendar days between releases."""
    earliest = today + dt.timedelta(days=max(1, int(prep_days) - 1))
    has_release = False
    for ep in episodes:
        if normalize_long_status(ep.get("status")) != STATUS_UPLOADED and not ep.get("youtube_url"):
            continue
        stamp = ep.get("last_uploaded_at") or ep.get("scheduled_date")
        if stamp:
            try:
                released = dt.date.fromisoformat(str(stamp)[:10])
            except ValueError:
                continue
            has_release = True
            earliest = max(earliest, released + dt.timedelta(days=2))
    if not has_release:
        earliest = max(earliest, today + dt.timedelta(days=2))
    return earliest.isoformat()


def next_long_job(episodes, today):
    """Publish due masters first, then finish active prep before starting new work."""
    queue = []
    for index, ep in enumerate(episodes):
        status = normalize_long_status(ep.get("status"))
        if status == STATUS_UPLOADED or ep.get("quarantined"):
            continue
        due = ep.get("scheduled_date") or today
        rank = (0 if due <= today else 3) if status == STATUS_VIDEO_READY else (
            1 if is_rendering_status(status) or ep.get("scenes_done") else 2
        )
        heapq.heappush(queue, (rank, due, index, ep))
    return heapq.heappop(queue)[-1] if queue else None


def compute_prep_plan(
    total_scenes: int,
    max_images_per_day: int,
    third_party_scenes: int = 0,
) -> dict[str, Any]:
    """Compute a multi-day image prep plan given total scenes and daily image cap."""
    total = max(0, int(total_scenes))
    third_party = max(0, min(total, int(third_party_scenes)))
    ai_needed = max(0, total - third_party)
    max_per_day = max(1, int(max_images_per_day))
    prep_days_needed = math.ceil(ai_needed / max_per_day) if ai_needed > 0 else 0

    batch_sizes: list[int] = []
    rem = ai_needed
    while rem > 0:
        take = min(max_per_day, rem)
        batch_sizes.append(take)
        rem -= take

    return {
        "total_scenes": total,
        "third_party_scenes": third_party,
        "ai_scenes_needed": ai_needed,
        "max_images_per_day": max_per_day,
        "prep_days_needed": prep_days_needed,
        "batch_sizes": batch_sizes,
    }


def next_scenes_batch(
    ep: dict[str, Any],
    remaining_budget: int,
    *,
    force: bool = False,
) -> list[int]:
    """Return the next ordered list of scene IDs to generate in this batch."""
    budget = max(0, int(remaining_budget))
    if budget <= 0:
        return []

    all_ids = _extract_scene_ids(ep)
    if not all_ids:
        return []

    done_ids: set[int] = set()
    raw_rendered = ep.get("rendered_scene_ids")
    if isinstance(raw_rendered, list) and raw_rendered:
        for val in raw_rendered:
            try:
                done_ids.add(int(val))
            except (TypeError, ValueError):
                continue
    else:
        scenes_done = ep.get("scenes_done")
        if isinstance(scenes_done, list):
            for val in scenes_done:
                try:
                    done_ids.add(int(val))
                except (TypeError, ValueError):
                    continue
        elif scenes_done is not None:
            try:
                done_count = max(0, int(scenes_done))
                done_ids.update(all_ids[:done_count])
            except (TypeError, ValueError):
                pass

    raw_broll = ep.get("broll_scenes") or ep.get("third_party_scene_ids")
    if isinstance(raw_broll, list):
        for val in raw_broll:
            try:
                done_ids.add(int(val))
            except (TypeError, ValueError):
                continue

    pending = [sid for sid in all_ids if sid not in done_ids]
    if not pending:
        return []

    if force:
        limit = budget
    else:
        raw_cap = ep.get("max_images_per_day")
        cap = max(1, int(raw_cap)) if raw_cap is not None and int(raw_cap) > 0 else budget
        limit = min(budget, cap)

    return pending[:limit]


def manual_finish(ep: dict[str, Any]) -> bool:
    """Only the explicitly selected, unfinished episode may use remaining daily credit."""
    return (os.getenv("INPUT_ACTION") == "finish_long"
            and os.getenv("INPUT_EP") == str(ep.get("episode_id"))
            and not ep.get("quarantined") and not ep.get("youtube_url")
            and normalize_long_status(ep.get("status")) != STATUS_UPLOADED)


def can_prep_today(
    ep: dict[str, Any],
    utc_date_key: str,
    *,
    force: bool = False,
) -> tuple[bool, str]:
    """Enforce max 1 prep batch per `last_prep_utc_date` (unless `force=True`)."""
    norm_status = normalize_long_status(ep.get("status"))
    if not force:
        if ep.get("quarantined"):
            return False, "Episode is quarantined"
        if norm_status in {STATUS_VIDEO_READY, STATUS_UPLOADED}:
            return False, f"Episode status '{norm_status}' does not require image prep"
        last_prep = str(ep.get("last_prep_utc_date") or "").strip()
        if last_prep and last_prep == str(utc_date_key or "").strip() and not manual_finish(ep):
            return False, f"Already prepped a batch on UTC {last_prep}; waiting for next UTC reset"
    elif norm_status == STATUS_UPLOADED:
        return False, "Episode is already uploaded"
    return True, ("forced" if force else "")


def record_prep_batch(
    ep: dict[str, Any],
    utc_date_key: str,
    scene_ids: list[int],
    neurons_est: int,
    staged_urls: dict[str, str] | None = None,
) -> None:
    """Record one completed prep batch, advancing day index, scene progress, status, and schedule."""
    clean_ids = [int(x) for x in scene_ids]
    existing_ids: list[int] = []
    for raw in ep.get("rendered_scene_ids") or []:
        try:
            existing_ids.append(int(raw))
        except (TypeError, ValueError):
            continue

    merged_ids = sorted(set(existing_ids) | set(clean_ids))
    ep["rendered_scene_ids"] = merged_ids
    ep["scenes_done"] = len(merged_ids)
    if isinstance(ep.get("scenes_rendered"), int):
        ep["scenes_rendered"] = len(merged_ids)

    if staged_urls:
        merged_urls = dict(ep.get("staged_scenes_urls") or {})
        merged_urls.update({str(k): str(v) for k, v in staged_urls.items() if v})
        ep["staged_scenes_urls"] = merged_urls

    if not clean_ids:
        return

    prep_day_index = int(ep.get("prep_day_index") or 0) + 1
    ep["prep_day_index"] = prep_day_index
    ep["last_prep_utc_date"] = str(utc_date_key)
    ep["status"] = rendering_day_status(prep_day_index)

    batches = list(ep.get("batches") or [])
    batches.append(
        {
            "day_index": prep_day_index,
            "utc_date": str(utc_date_key),
            "scene_ids": clean_ids,
            "count": len(clean_ids),
            "neurons_est": max(0, int(neurons_est)),
        }
    )
    ep["batches"] = batches

    total_scenes = _resolve_total_scenes(ep)
    if total_scenes > 0:
        ep["scenes_total"] = total_scenes
    broll_count = len(ep.get("broll_scenes") or []) if isinstance(ep.get("broll_scenes"), list) else 0
    ai_target = max(len(merged_ids), total_scenes - broll_count) if total_scenes > 0 else len(merged_ids)
    remaining_scenes = max(0, ai_target - len(merged_ids))
    max_per_day = max(1, int(ep.get("max_images_per_day") or len(clean_ids) or 12))
    remaining_days = math.ceil(remaining_scenes / max_per_day) if remaining_scenes > 0 else 0
    ep["prep_days_needed"] = prep_day_index + remaining_days

    try:
        base_date = dt.date.fromisoformat(str(utc_date_key).strip()[:10])
    except ValueError:
        base_date = dt.datetime.now(dt.timezone.utc).date()
    min_ready_date = (base_date + dt.timedelta(days=remaining_days)).isoformat()
    existing_sched = str(ep.get("scheduled_date") or "").strip()[:10]
    ep["scheduled_date"] = max(existing_sched, min_ready_date) if existing_sched else min_ready_date


def merge_long_episode_fields(ours: dict[str, Any], theirs: dict[str, Any]) -> dict[str, Any]:
    """Monotonically merge two versions of a long episode dict (safe for git/state conflicts)."""
    def _int_ids(doc: dict[str, Any]) -> list[int]:
        out: list[int] = []
        for val in doc.get("rendered_scene_ids") or []:
            try:
                out.append(int(val))
            except (TypeError, ValueError):
                continue
        return out

    def _score_doc(doc: dict[str, Any]) -> tuple[int, int, int, str]:
        return (
            _status_rank(doc.get("status")),
            max(int(doc.get("scenes_done") or 0), len(_int_ids(doc))),
            int(doc.get("prep_day_index") or 0),
            str(doc.get("updated_at") or ""),
        )

    ours_wins = _score_doc(ours) >= _score_doc(theirs)
    winner = dict(ours if ours_wins else theirs)
    loser = theirs if ours_wins else ours

    merged_ids = sorted(set(_int_ids(ours)) | set(_int_ids(theirs)))
    if merged_ids:
        winner["rendered_scene_ids"] = merged_ids

    done_max = max(
        int(ours.get("scenes_done") or 0),
        int(theirs.get("scenes_done") or 0),
        len(merged_ids),
    )
    if done_max > 0 or "scenes_done" in ours or "scenes_done" in theirs:
        winner["scenes_done"] = done_max

    if isinstance(ours.get("scenes_rendered"), dict) or isinstance(theirs.get("scenes_rendered"), dict):
        sr_l = loser.get("scenes_rendered") if isinstance(loser.get("scenes_rendered"), dict) else {}
        sr_w = winner.get("scenes_rendered") if isinstance(winner.get("scenes_rendered"), dict) else {}
        winner["scenes_rendered"] = {**sr_l, **sr_w}
    elif "scenes_rendered" in ours or "scenes_rendered" in theirs:
        winner["scenes_rendered"] = max(
            int(ours.get("scenes_rendered") or 0),
            int(theirs.get("scenes_rendered") or 0),
            done_max,
        )

    prep_idx = max(int(ours.get("prep_day_index") or 0), int(theirs.get("prep_day_index") or 0))
    if prep_idx > 0 or "prep_day_index" in ours or "prep_day_index" in theirs:
        winner["prep_day_index"] = prep_idx

    last_prep = max(
        str(ours.get("last_prep_utc_date") or ""),
        str(theirs.get("last_prep_utc_date") or ""),
    )
    if last_prep:
        winner["last_prep_utc_date"] = last_prep

    urls_l = loser.get("staged_scenes_urls") if isinstance(loser.get("staged_scenes_urls"), dict) else {}
    urls_w = winner.get("staged_scenes_urls") if isinstance(winner.get("staged_scenes_urls"), dict) else {}
    if urls_l or urls_w:
        winner["staged_scenes_urls"] = {**urls_l, **urls_w}

    merged_batches: list[dict[str, Any]] = []
    seen_batch_keys: set[tuple[Any, ...]] = set()
    for src_doc in (loser, winner):
        for b in src_doc.get("batches") or []:
            if not isinstance(b, dict):
                continue
            key = (
                b.get("day_index"),
                str(b.get("utc_date") or ""),
                tuple(int(x) for x in (b.get("scene_ids") or [])),
            )
            if key not in seen_batch_keys:
                seen_batch_keys.add(key)
                merged_batches.append(dict(b))
    if merged_batches:
        merged_batches.sort(key=lambda b: (int(b.get("day_index") or 0), str(b.get("utc_date") or "")))
        winner["batches"] = merged_batches

    # Highest status wins cleanly
    if _status_rank(loser.get("status")) > _status_rank(winner.get("status")):
        winner["status"] = loser.get("status")

    for field in (
        "youtube_url",
        "instagram_url",
        "ig_media_id",
        "facebook_url",
        "last_uploaded_at",
        "youtube_playlist_id",
        "video_16x9_path",
        "video_9x16_path",
        "thumbnail_path",
        "storage_video_url",
        "cloudinary_public_id",
        "duration_sec",
        "scenes_timing",
        "scheduled_date",
    ):
        if not winner.get(field) and loser.get(field):
            winner[field] = loser[field]

    max_ts = max(str(ours.get("updated_at") or ""), str(theirs.get("updated_at") or ""))
    if max_ts:
        winner["updated_at"] = max_ts

    return winner


# ---------------------------------------------------------------------------
# Shared Supabase PNG staging (safe multi-day checkpointing)
# ---------------------------------------------------------------------------


def _stage_object_prefix(ep_id: int, prefix: str = "long_staging") -> str:
    clean = str(prefix or "long_staging").strip("/") or "long_staging"
    ep_tag = f"long_ep_{int(ep_id):02d}"
    if clean.endswith(ep_tag):
        return clean
    return f"{clean}/{ep_tag}"


def _iter_scene_png_paths(
    scene_files: Path | str | dict[Any, Path | str] | Iterable[Path | str],
) -> list[Path]:
    if isinstance(scene_files, (Path, str)):
        p = Path(scene_files)
        if p.is_dir():
            return sorted(p.glob("*.png"))
        return [p] if p.is_file() else []
    if isinstance(scene_files, dict):
        paths = [Path(v) for v in scene_files.values() if v]
        return sorted((p for p in paths if p.is_file()), key=lambda x: x.name)
    paths = [Path(v) for v in scene_files if v]
    return [p for p in paths if p.is_file()]


def durable_scene_ids(store: Any, files: dict[int, Path], urls: dict[str, str]) -> list[int]:
    """A local file alone cannot survive a hosted runner restart."""
    local_only = not os.getenv("GITHUB_ACTIONS") and not store.can_write()
    return sorted(sid for sid, path in files.items() if local_only or urls.get(path.name))


def upload_staged_pngs_to_supabase(
    store: Any,
    ep_id: int,
    scene_files: Path | str | dict[Any, Path | str] | Iterable[Path | str],
    prefix: str = "long_staging",
) -> dict[str, str]:
    """Keep the compatibility entry point for both long runners and old manifests."""
    from core.shared.private_media import archive
    urls = {}
    for png in _iter_scene_png_paths(scene_files):
        try:
            ref = archive(store.cfg.slug, png, store.cfg.setting("CLOUDINARY_URL"))
            urls[png.name] = "cloudinary://" + ref["public_id"]
        except Exception as exc:
            logger.warning("Cloudinary staging failed for %s (%s)", png.name, type(exc).__name__)
    return urls


def restore_staged_pngs_from_supabase(
    ep: dict[str, Any],
    dst_dir: Path | str,
    store: Any = None,
) -> int:
    """Download missing staged scene PNGs from `ep['staged_scenes_urls']` into `dst_dir`."""
    urls = ep.get("staged_scenes_urls") or {}
    if not isinstance(urls, dict) or not urls:
        return 0
    target_dir = Path(dst_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    headers: dict[str, str] = {}
    sup_origin: tuple[str, str] | None = None
    if store is not None and store.can_write():
        h, _ = auth_headers(store.supabase_config)
        if h:
            headers = {k: v for k, v in h.items() if k.lower() != "content-type"}
            parsed_sup = urlparse(store.supabase_config.url)
            sup_origin = (parsed_sup.scheme.lower(), parsed_sup.netloc.lower())

    restored = 0
    for fname, url in urls.items():
        if not url:
            continue
        dst = target_dir / Path(str(fname)).name
        if dst.is_file() and dst.stat().st_size > 4096:
            continue
        try:
            if str(url).startswith("cloudinary://"):
                from core.shared.private_media import download
                pid = str(url).removeprefix("cloudinary://")
                ref = dict(public_id=pid, resource_type="image", format="png", sha256=pid.split("/")[-1])
                dst.write_bytes(download(store.cfg.slug, ref, store.cfg.setting("CLOUDINARY_URL")))
                restored += 1
                continue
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


def cleanup_supabase_staging(
    store: Any,
    ep: dict[str, Any],
    prefix: str = "long_staging",
) -> int:
    """Best-effort deletion of temporary staged PNGs in Supabase Storage after publish."""
    urls = ep.get("staged_scenes_urls") or {}
    if store is None or not store.can_write() or not isinstance(urls, dict) or not urls:
        return 0
    headers, _ = auth_headers(store.supabase_config)
    if headers is None:
        return 0

    ep_id = int(ep.get("episode_id") or 0)
    obj_prefix = _stage_object_prefix(ep_id, prefix=prefix)
    sup = store.supabase_config
    deleted = 0
    marker_public = f"/storage/v1/object/public/{sup.bucket}/"
    marker_obj = f"/storage/v1/object/{sup.bucket}/"

    for fname, url in list(urls.items()):
        raw_url = str(url or "")
        if raw_url.startswith("cloudinary://"):
            # Content-addressed originals may be shared by multiple episodes.
            continue
        if marker_public in raw_url:
            obj = raw_url.split(marker_public, 1)[1].lstrip("/")
        elif marker_obj in raw_url:
            obj = raw_url.split(marker_obj, 1)[1].lstrip("/")
        else:
            obj = f"{obj_prefix}/{Path(str(fname)).name}".lstrip("/")
        try:
            resp = requests.delete(
                f"{sup.url}/storage/v1/object/{sup.bucket}/{obj}",
                headers=headers,
                timeout=15,
            )
            if resp.ok:
                deleted += 1
        except Exception as exc:
            logger.warning("Failed deleting staged PNG %s: %s", obj, exc)
    return deleted


# ---------------------------------------------------------------------------
# Shared Shorts reservation, upload gap pacing & 16:9 ffprobe QA
# ---------------------------------------------------------------------------


def _short_scheduled_date(ep: dict[str, Any], runner: Any) -> str:
    raw = str(ep.get("scheduled_date") or "").strip()
    if raw:
        return raw[:10]
    try:
        if hasattr(runner, "_launch_start_date"):
            launch_start = runner._launch_start_date(None)
        else:
            raw_start = str(getattr(runner.cfg, "launch_start_date", "") or "2026-12-07").strip()
            launch_start = dt.date.fromisoformat(raw_start[:10])
        day_num = max(1, int(ep.get("day") or 1))
        return (launch_start + dt.timedelta(days=day_num - 1)).isoformat()
    except Exception:
        return ""


def _short_has_yt_target(ep: dict[str, Any], runner: Any) -> bool:
    if hasattr(runner, "_effective_targets"):
        try:
            return "yt" in runner._effective_targets(ep)
        except Exception:
            pass
    cfg = getattr(runner, "cfg", None)
    if cfg is not None and hasattr(cfg, "has_target") and not cfg.has_target("yt"):
        return False
    raw_ep = ep.get("upload_targets")
    if isinstance(raw_ep, (list, tuple, set)) and raw_ep:
        norm = {str(t).strip().lower() for t in raw_ep if str(t).strip()}
        return bool(norm & {"yt", "youtube"})
    if isinstance(raw_ep, str) and raw_ep.strip():
        norm = {t.strip().lower() for t in raw_ep.split(",") if t.strip()}
        return bool(norm & {"yt", "youtube"})
    return True


def is_active_slot(ep: dict[str, Any], runner: Any) -> bool:
    """Return False for episodes on retired slots absent from `runner.cfg.slots`."""
    cfg = getattr(runner, "cfg", None)
    slots = getattr(cfg, "slots", None)
    if not slots:
        return True
    slot = str(ep.get("slot") or "").strip()
    if not slot:
        return True
    return slot in slots


def regular_shorts_complete(runner: Any, episodes: list[dict[str, Any]]) -> bool:
    """Release today's leftover capacity only after distinct confirmed YouTube uploads."""
    from core.ci.publication_status import receipts_today

    cfg = getattr(runner, "cfg", None)
    quota = int(getattr(cfg, "daily_quota", 0) or 0)
    if quota <= 0 or not getattr(cfg, "extra", {}).get("enforce_daily_quota", True):
        return False
    regular = (ep for ep in episodes if isinstance(ep, dict)
               and ep.get("status") == "uploaded" and ep.get("slot") != "bonus_2300")
    return receipts_today(regular, runner.now().date()) >= quota


def estimate_unrendered_shorts_images(
    runner: Any,
    *,
    default_scenes_per_ep: int = 10,
) -> int:
    """Estimate Cloudflare images still needed for today's unrendered Shorts."""
    try:
        shorts_state = runner.load_episodes(allow_missing=True)
        if regular_shorts_complete(runner, shorts_state.get("episodes") or []):
            return 0
        today_iso = runner.now().date().isoformat()
        total = 0
        for e in shorts_state.get("episodes") or []:
            if not isinstance(e, dict):
                continue
            if str(e.get("status") or "pending").lower() != "pending":
                continue
            if e.get("quarantined"):
                continue
            if not is_active_slot(e, runner):
                continue
            sched = _short_scheduled_date(e, runner)
            if sched and sched > today_iso:
                continue
            override = e.get("story_override") or e.get("script_override")
            scenes = override.get("scenes") if isinstance(override, dict) else override
            if isinstance(scenes, list) and scenes:
                total += max(1, len(scenes))
            else:
                total += max(1, int(default_scenes_per_ep))
        return total
    except Exception:
        return 0


def estimate_due_shorts_yt_units(
    runner: Any,
    *,
    units_per_short: int = 1605,
) -> int:
    """Estimate YouTube Data API units to reserve for Shorts due before quota reset."""
    try:
        cfg = getattr(runner, "cfg", None)
        if cfg is not None and hasattr(cfg, "has_target") and not cfg.has_target("yt"):
            return 0
        shorts_state = runner.load_episodes(allow_missing=True)
        if regular_shorts_complete(runner, shorts_state.get("episodes") or []):
            return 0
        now = runner.now()
        now_utc = dt.datetime.now(dt.timezone.utc)
        today_iso = now.date().isoformat()
        quota = getattr(runner, "quota", None)
        reset_utc = quota.next_reset_utc() if quota is not None and hasattr(quota, "next_reset_utc") else None

        total_units = 0
        per_short = max(0, int(units_per_short))
        for e in shorts_state.get("episodes") or []:
            if not isinstance(e, dict):
                continue
            if str(e.get("status") or "pending").lower() == "uploaded" or e.get("youtube_url"):
                continue
            if e.get("quarantined"):
                continue
            if not is_active_slot(e, runner):
                continue
            blocked_until = parse_iso_dt(e.get("quota_blocked_until"))
            if blocked_until is not None and now_utc < blocked_until.astimezone(dt.timezone.utc):
                continue
            if not _short_has_yt_target(e, runner):
                continue
            sched = _short_scheduled_date(e, runner)
            if sched and sched > today_iso:
                continue
            if reset_utc is not None and sched and hasattr(runner, "_slot_publish_datetime"):
                try:
                    pub_dt = runner._slot_publish_datetime(sched, str(e.get("slot") or ""), e)
                    if pub_dt.astimezone(dt.timezone.utc) >= reset_utc:
                        continue
                except Exception:
                    pass
            total_units += per_short
        return total_units
    except Exception:
        return 0


def check_cross_channel_gap(
    runner: Any,
    long_episodes: list[dict[str, Any]] | None,
    min_gap_minutes: int | None = None,
) -> tuple[bool, str]:
    """Enforce `min_gap_minutes` against both Shorts and Long upload timestamps."""
    gap_min = max(
        0,
        int(
            min_gap_minutes
            if min_gap_minutes is not None
            else getattr(getattr(runner, "cfg", None), "min_gap_minutes", 0)
        ),
    )
    if gap_min <= 0:
        return True, ""

    latest_ts: dt.datetime | None = None
    try:
        shorts_state = runner.load_episodes(allow_missing=True)
        latest_ts = parse_iso_dt(shorts_state.get("last_uploaded_at"))
        for item in shorts_state.get("episodes") or []:
            if isinstance(item, dict):
                ts = parse_iso_dt(item.get("last_uploaded_at"))
                if ts is not None and (latest_ts is None or ts > latest_ts):
                    latest_ts = ts
    except Exception:
        pass

    for item in long_episodes or ():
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
        return False, f"Upload pacing active vs recent upload: wait ~{wait_min}m (min_gap_minutes={gap_min})"
    return True, ""


def verify_16x9_video(
    video_path: Path | str,
    *,
    duration_range: tuple[float, float] = (120.0, 600.0),
    allowed_resolutions: tuple[tuple[int, int], ...] = ((1920, 1080), (1280, 720)),
) -> tuple[bool, str]:
    """Run ffprobe to verify 16:9 (1920x1080 or 1280x720) H.264+AAC and duration bounds."""
    vpath = Path(video_path)
    if not vpath.is_file():
        return False, f"16:9 video missing: {vpath}"

    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height",
            "-of",
            "json",
            str(vpath),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        err = (res.stderr or "").strip()[:200]
        return False, f"ffprobe failed: {err or f'exit {res.returncode}'}"

    try:
        info = json.loads(res.stdout or "{}")
    except Exception as exc:
        return False, f"ffprobe returned invalid JSON: {exc}"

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

    if (w, h) not in set(allowed_resolutions):
        expected_txt = ", ".join(f"{ew}x{eh}" for ew, eh in allowed_resolutions)
        return False, f"Invalid 16:9 resolution {w}x{h} (expected {expected_txt})"
    if vc not in {"h264", "avc1"} or ac != "aac":
        return False, f"Invalid codecs {vc}+{ac} (expected h264+aac)"
    min_dur, max_dur = float(duration_range[0]), float(duration_range[1])
    if not (min_dur <= dur <= max_dur):
        return False, f"Duration {dur:.2f}s outside {min_dur:.1f}-{max_dur:.1f}s"

    return True, f"Verified {vpath.name}: {w}x{h} {vc}+{ac}, {dur:.2f}s"


__all__ = [
    "LONG_BASE_STATUSES",
    "MAX_FAILED_ATTEMPTS",
    "RENDERING_DAY_RE",
    "STATUS_DRAFTING",
    "STATUS_RENDERING_DAY_1",
    "STATUS_RENDERING_DAY_2",
    "STATUS_RENDERING_DAY_3",
    "STATUS_SCRIPT_READY",
    "STATUS_UPLOADED",
    "STATUS_VIDEO_READY",
    "can_prep_today",
    "check_cross_channel_gap",
    "cleanup_supabase_staging",
    "compute_prep_plan",
    "estimate_due_shorts_yt_units",
    "estimate_unrendered_shorts_images",
    "is_active_slot",
    "is_rendering_status",
    "is_valid_long_status",
    "merge_long_episode_fields",
    "next_scenes_batch",
    "normalize_long_status",
    "parse_rendering_day",
    "record_long_failure",
    "record_prep_batch",
    "rendering_day_status",
    "restore_staged_pngs_from_supabase",
    "upload_staged_pngs_to_supabase",
    "validate_long_catalog",
    "verify_16x9_video",
]


def validate_long_catalog(path: Path) -> tuple[bool, str]:
    """Offline schema and checkpoint consistency check shared by channel preflights."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        episodes = data["episodes"]
        if not isinstance(episodes, list):
            raise ValueError("episodes must be an array")
        seen = set()
        for ep in episodes:
            eid = ep["episode_id"]
            if type(eid) is not int or eid <= 0 or eid in seen:
                raise ValueError("Invalid or duplicate long episode ID")
            seen.add(eid)
            if not is_valid_long_status(ep["status"]) or not ep["title"].strip():
                raise ValueError(f"Invalid status or title for long episode {eid}")
            status_norm = normalize_long_status(ep["status"])
            sched_raw = ep.get("scheduled_date")
            if sched_raw is None or not str(sched_raw).strip():
                if status_norm != STATUS_DRAFTING:
                    raise ValueError(f"Missing scheduled_date for long episode {eid}")
            else:
                dt.date.fromisoformat(str(sched_raw).strip())
            if ep.get("last_prep_utc_date"):
                dt.date.fromisoformat(ep["last_prep_utc_date"])
            ids = ep.get("rendered_scene_ids", [])
            free = ep.get("broll_scenes", [])
            if (len(set(ids + free)) != len(ids + free) or not set(ids + free) <= set(_extract_scene_ids(ep))
                    or len(ids) != ep.get("scenes_done", len(ids))):
                raise ValueError(f"Inconsistent scene checkpoint {eid}")
        return True, f"{len(episodes)} long episodes"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return False, str(exc)
