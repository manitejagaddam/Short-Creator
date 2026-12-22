"""Supabase cloud persistence & media storage sync for Tiny Genius Studio.

Delegates core PostgREST, Auth, and Storage operations to `core.storage.ChannelSupabaseStore`
bound strictly to the `tiny_genius` `ChannelConfig`, while preserving all legacy
module-level functions and CLI flags (`--check`, `--push-all`, `--pull-all`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.shared.supabase_rest import (  # noqa: E402
    DEFAULT_TIMEOUT,
    SupabaseConfig,
    fetch_password_jwt as _shared_fetch_password_jwt,
    upload_media_file as _shared_upload_media_file,
)
from core.shared.supabase_rest import uniform_chunk as _uniform_chunk  # noqa: F401, E402
from core.shared.util import atomic_write_json, parse_iso_dt  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from core.storage import TG_EPISODE_COLUMNS as EPISODE_COLUMNS, TG_PLAYLIST_COLUMNS as PLAYLIST_COLUMNS  # noqa: F401, E402
from tinygenius.content_brain import _hydrate_tuning_from_sidecar, _merge_defaults  # noqa: E402

DEFAULT_BUCKET = "studio-media"


def _load_env_if_needed() -> None:
    if os.getenv("SUPABASE_URL") and (
        os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_ADMIN_PASSWORD")
    ):
        return
    env_path = ROOT_DIR / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k:
            os.environ.setdefault(k, v)


def _get_tg_config() -> ChannelConfig:
    _load_env_if_needed()
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    # Apply explicit non-Zinker os.environ overrides if set (e.g. CI or test monkeypatching)
    env_merged = dict(cfg.env)
    for key in (
        "SUPABASE_URL",
        "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_ANON_KEY",
        "SUPABASE_SECRET_KEY",
        "SUPABASE_ADMIN_EMAIL",
        "SUPABASE_ADMIN_PASSWORD",
        "SUPABASE_STORAGE_BUCKET",
    ):
        val = os.getenv(key, "").strip()
        if val:
            env_merged[key] = val
    if env_merged == cfg.env:
        return cfg
    return ChannelConfig(
        slug=cfg.slug,
        display_name=cfg.display_name,
        creative_plugin=cfg.creative_plugin,
        timezone=cfg.timezone,
        launch_start_date=cfg.launch_start_date,
        daily_quota=cfg.daily_quota,
        min_gap_minutes=cfg.min_gap_minutes,
        slots=cfg.slots,
        upload_targets=cfg.upload_targets,
        video_duration_range=cfg.video_duration_range,
        youtube_channel_id=cfg.youtube_channel_id,
        youtube_category_id=cfg.youtube_category_id,
        made_for_kids=cfg.made_for_kids,
        default_privacy=cfg.default_privacy,
        env_prefix=cfg.env_prefix,
        quotas=cfg.quotas,
        supabase=cfg.supabase,
        paths=cfg.paths,
        env=env_merged,
        extra=cfg.extra,
    )


def _get_store() -> ChannelSupabaseStore:
    return ChannelSupabaseStore(_get_tg_config())


def _supabase_config() -> SupabaseConfig:
    return _get_store().supabase_config


def _cfg() -> dict[str, str]:
    return _supabase_config().as_dict()


def is_configured() -> bool:
    return _get_store().configured


def _fetch_password_jwt(c: dict[str, str] | SupabaseConfig) -> str:
    return _shared_fetch_password_jwt(c)


def _auth_headers(extra: dict[str, str] | None = None) -> tuple[dict[str, str] | None, str]:
    """Build valid Supabase REST/Storage headers or return (None, mode_label)."""
    return _get_store().auth_headers(extra=extra)


def can_write() -> bool:
    return _get_store().can_write()


def check_supabase_health() -> dict[str, Any]:
    """Inspect Supabase REST connectivity, storage bucket reachability, and auth readiness."""
    return _get_store().check_health()


def _sanitize_episode_row(ep: dict[str, Any]) -> dict[str, Any]:
    return _get_store().sanitize_episode(ep)


def upsert_playlists(playlists: list[dict[str, Any]]) -> bool:
    return _get_store().upsert_playlists(playlists)


def upsert_episodes(episodes: list[dict[str, Any]]) -> bool:
    return _get_store().upsert_episodes(episodes)


def upsert_studio_config(state: dict[str, Any]) -> bool:
    return _get_store().upsert_config(state)


def upsert_content_brain(brain: dict[str, Any]) -> bool:
    store = _get_store()
    headers, _ = store.auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None:
        return False
    row = {
        "id": "default",
        "version": str(brain.get("version", "1.0.0")),
        "active_strategy": str(brain.get("active_strategy", "groq:openai/gpt-oss-120b")),
        "hook_frameworks": brain.get("hook_frameworks", {}),
        "retention_rules": brain.get("retention_rules", {}),
        "series_directives": brain.get("series_directives", {}),
        "banned_cliches": brain.get("banned_cliches", []),
        "winning_patterns": brain.get("winning_patterns", []),
        "critic_rubric": brain.get("critic_rubric", {}),
    }
    resp = requests.post(
        f"{store.supabase_config.url}/rest/v1/content_brain",
        params={"on_conflict": "id"},
        headers=headers,
        json=[row],
        timeout=DEFAULT_TIMEOUT,
    )
    return bool(resp.ok)


def insert_pipeline_run(entry: dict[str, Any]) -> bool:
    store = _get_store()
    raw_details = entry.get("details")
    details = (
        raw_details
        if isinstance(raw_details, dict)
        else ({"message": str(raw_details)} if raw_details else {})
    )
    return store.record_run(
        event_type=str(entry.get("event_type", "unknown")),
        episode_id=entry.get("episode_id"),
        slot=entry.get("slot"),
        status=str(entry.get("status", "info")),
        details=details,
        duration_sec=entry.get("duration_sec"),
    )


def upload_media_file(local_path: Path, object_path: str, content_type: str) -> str | None:
    """Upload MP4 or PNG to public `studio-media` bucket and return its public URL."""
    return _shared_upload_media_file(_supabase_config(), local_path, object_path, content_type)


def sync_episode_media(
    ep: dict[str, Any],
    video_path: Path | None = None,
    poster_path: Path | None = None,
) -> bool:
    """Upload available MP4/poster for one episode to Supabase Storage and update URL fields."""
    return _get_store().sync_media(ep, video_path=video_path, poster_path=poster_path)


def push_full_local_state(
    episodes_path: Path = ROOT_DIR / "data" / "episodes_status.json",
    playlists_path: Path = ROOT_DIR / "data" / "playlists.json",
    brain_path: Path = ROOT_DIR / "data" / "content_brain.json",
) -> dict[str, bool]:
    """Push local JSON catalog, playlists, config, and AI Content Brain into Supabase."""
    out = {"config": False, "playlists": False, "episodes": False, "brain": False}
    store = _get_store()
    if not store.can_write():
        return out
    if playlists_path.is_file():
        pl_data = json.loads(playlists_path.read_text(encoding="utf-8"))
        out["playlists"] = store.upsert_playlists(pl_data.get("playlists", []))
    if episodes_path.is_file():
        st = json.loads(episodes_path.read_text(encoding="utf-8"))
        out["config"] = store.upsert_config(st)
        out["episodes"] = store.upsert_episodes(st.get("episodes", []))
    if brain_path.is_file():
        br = json.loads(brain_path.read_text(encoding="utf-8"))
        out["brain"] = upsert_content_brain(br)
    return out


_LOCAL_ONLY_EPISODE_FIELDS: tuple[str, ...] = (
    "last_uploaded_at",
    "postponed_reason",
    "script_override",
    "topic_reference",
    "dedicated_playlist",
    "dedicated_playlist_synced",
    "series_cloudinary_url",
    "cloudinary_original",
    "archived_in",
    "ig_media_id",
    "youtube_uploaded_at",
    "upload_operations",
    "visual_verified",
    "cloudinary_public_id",
    "comment_cta",
    "tts_lang",
    "tts_voice",
    "voice_gender",
    "upload_targets",
    "made_for_kids",
    "dynamic_insights_note",
    "sunday_target_hook",
    "hook_framework",
    "slot_time_adjusted_from",
    "slot_time_adjusted_at",
    "slot_time_adjusted_reason",
    "title_refreshed",
    "media_attributions",
    "guess_prompt",
    "cheat_sheet",
    "bgm_preset",
    "subtitle_style",
    "tts_provider",
    "topic_category",
    "topic_source",
    "queue_llm_source",
    "daily_context",
    "quiz_question",
    "script_keywords",
    "hook_seed",
    "hook_changed",
    "facebook_caption",
    "custom_storyline",
    "setting_hint",
    "playlist_total",
    "series_total",
    "next_tease",
    "series_badge",
    "youtube_playlist_url",
)


def _parse_iso_dt(raw: Any) -> dt.datetime | None:
    return parse_iso_dt(raw)


def pull_cloud_state(
    episodes_path: Path = ROOT_DIR / "data" / "episodes_status.json",
    playlists_path: Path = ROOT_DIR / "data" / "playlists.json",
    brain_path: Path = ROOT_DIR / "data" / "content_brain.json",
) -> dict[str, int]:
    """Pull latest playlists, episodes, studio config, and AI Content Brain from Supabase if reachable."""
    summary = {"episodes": 0, "playlists": 0, "brain": 0}
    store = _get_store()
    headers, _ = store.auth_headers()
    if headers is None:
        return summary
    base_url = store.supabase_config.url

    r_pl = requests.get(
        f"{base_url}/rest/v1/playlists",
        params={"select": "*", "order": "publish_time_ist.asc,playlist_volume.asc"},
        headers=headers,
        timeout=DEFAULT_TIMEOUT,
    )
    if r_pl.ok and r_pl.json():
        pl_rows = r_pl.json()
        existing_pl = json.loads(playlists_path.read_text(encoding="utf-8")) if playlists_path.is_file() else {}
        old_by_key = {str(p.get("key")): p for p in (existing_pl.get("playlists") or []) if isinstance(p, dict)}
        merged_pls = []
        for row in pl_rows:
            prev = old_by_key.get(str(row.get("key")), {})
            if "episode_ids" not in row and "episode_ids" in prev:
                row["episode_ids"] = prev["episode_ids"]
            if "episode_count" not in row and "episode_count" in prev:
                row["episode_count"] = prev["episode_count"]
            merged_pls.append(row)
        existing_pl["playlists"] = merged_pls
        atomic_write_json(playlists_path, existing_pl)
        summary["playlists"] = len(merged_pls)

    cloud_cfg: dict[str, Any] = {}
    r_cfg = requests.get(
        f"{base_url}/rest/v1/studio_config",
        params={"id": "eq.default", "select": "config"},
        headers=headers,
        timeout=DEFAULT_TIMEOUT,
    )
    if r_cfg.ok and r_cfg.json():
        raw_cfg = r_cfg.json()[0].get("config")
        if isinstance(raw_cfg, dict):
            cloud_cfg = raw_cfg

    r_ep = requests.get(
        f"{base_url}/rest/v1/episodes",
        params={"select": "*", "order": "sequence_no.asc"},
        headers=headers,
        timeout=20,
    )
    if r_ep.ok and r_ep.json():
        ep_rows = r_ep.json()
        state = json.loads(episodes_path.read_text(encoding="utf-8")) if episodes_path.is_file() else {}
        old_by_id = {
            int(e["episode_id"]): e
            for e in (state.get("episodes") or [])
            if isinstance(e, dict) and e.get("episode_id") is not None
        }
        merged_eps: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        for row in ep_rows:
            eid = row.get("episode_id")
            eid_int = int(eid) if eid is not None else None
            if eid_int is not None:
                seen_ids.add(eid_int)
            prev = old_by_id.get(eid_int, {}) if eid_int is not None else {}

            row_dt = _parse_iso_dt(row.get("updated_at"))
            prev_dt = _parse_iso_dt(prev.get("updated_at"))
            if prev and prev_dt is not None and (row_dt is None or prev_dt > row_dt):
                merged = dict(prev)
                for url_key in (
                    "youtube_url",
                    "instagram_url",
                    "facebook_url",
                    "storage_video_url",
                    "storage_poster_url",
                ):
                    if not merged.get(url_key) and row.get(url_key):
                        merged[url_key] = row[url_key]
                merged_eps.append(merged)
                continue

            for local_key in _LOCAL_ONLY_EPISODE_FIELDS:
                if local_key not in row and local_key in prev and prev[local_key] is not None:
                    row[local_key] = prev[local_key]
            merged_eps.append(row)

        for eid_int, prev in old_by_id.items():
            if eid_int not in seen_ids:
                merged_eps.append(prev)

        cloud_last_up = str(cloud_cfg.get("last_uploaded_at") or "").strip()
        cloud_last_ep = cloud_cfg.get("last_uploaded_ep_id")
        cloud_dt = _parse_iso_dt(cloud_last_up)
        local_dt = _parse_iso_dt(state.get("last_uploaded_at"))
        if cloud_dt is not None:
            if local_dt is None or cloud_dt > local_dt:
                state["last_uploaded_at"] = cloud_last_up
                if cloud_last_ep is not None:
                    state["last_uploaded_ep_id"] = int(cloud_last_ep)
            if cloud_last_ep is not None:
                for row in merged_eps:
                    if row.get("episode_id") == int(cloud_last_ep):
                        row_dt = _parse_iso_dt(row.get("last_uploaded_at"))
                        if row_dt is None or cloud_dt > row_dt:
                            row["last_uploaded_at"] = cloud_last_up

        state["episodes"] = merged_eps
        atomic_write_json(episodes_path, state)
        summary["episodes"] = len(merged_eps)

    r_br = requests.get(
        f"{base_url}/rest/v1/content_brain",
        params={"id": "eq.default", "select": "*"},
        headers=headers,
        timeout=DEFAULT_TIMEOUT,
    )
    if r_br.ok and r_br.json():
        br_row = r_br.json()[0]
        br_row.pop("id", None)
        local_brain: dict[str, Any] = {}
        if brain_path.is_file():
            try:
                local_brain = json.loads(brain_path.read_text(encoding="utf-8"))
            except Exception:
                local_brain = {}
        cloud_br_dt = _parse_iso_dt(br_row.get("updated_at"))
        local_br_dt = _parse_iso_dt(local_brain.get("updated_at"))
        if not (local_brain and local_br_dt is not None and (cloud_br_dt is None or local_br_dt > cloud_br_dt)):
            hydrated = _hydrate_tuning_from_sidecar(_merge_defaults(br_row), brain_path)
            atomic_write_json(brain_path, hydrated)
            summary["brain"] = 1

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius Supabase cloud sync utility")
    parser.add_argument("--check", action="store_true", help="Check Supabase REST/Auth/Storage readiness")
    parser.add_argument("--push-all", action="store_true", help="Push local JSON state into Supabase")
    parser.add_argument("--pull-all", action="store_true", help="Pull Supabase state into local JSON cache")
    args = parser.parse_args()

    if args.check:
        print(json.dumps(check_supabase_health(), indent=2))
        return
    if args.push_all:
        print(json.dumps({"pushed": push_full_local_state()}, indent=2))
        return
    if args.pull_all:
        print(json.dumps({"pulled": pull_cloud_state()}, indent=2))
        return
    parser.print_help()


if __name__ == "__main__":
    main()
