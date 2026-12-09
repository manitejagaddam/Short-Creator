"""Isolated Supabase REST/Storage sync for the Zinker stickman project.

Delegates persistence to `core.storage.ChannelSupabaseStore` configured for
`channels/zinker/channel.yaml` (`ZINKER_SUPABASE_*`), preserving all legacy
exported functions and CLI flags (`--check`, `--push-all`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config import ChannelRegistry  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from shared.supabase_rest import (  # noqa: E402
    DEFAULT_TIMEOUT,
    SupabaseConfig,
    fetch_password_jwt as _shared_fetch_password_jwt,
)
from stickman.config import load_zinker_env  # noqa: E402

DEFAULT_BUCKET = "zinker-media"

ZINKER_EPISODE_COLUMNS = (
    "episode_id",
    "rank",
    "day",
    "scheduled_date",
    "slot",
    "publish_time_ist",
    "genre",
    "title",
    "hook_line",
    "problem",
    "escalation",
    "twist",
    "lesson",
    "next_tease",
    "characters",
    "props_used",
    "status",
    "video_path",
    "storage_video_url",
    "youtube_url",
    "instagram_url",
    "facebook_url",
)


def _get_zinker_store() -> ChannelSupabaseStore:
    load_zinker_env()
    cfg = ChannelRegistry.load("zinker", repo_root=REPO_ROOT)
    return ChannelSupabaseStore(cfg)


def _supabase_config() -> SupabaseConfig:
    return _get_zinker_store().supabase_config


def _cfg() -> dict[str, str]:
    return _supabase_config().as_dict()


def is_configured() -> bool:
    return _get_zinker_store().configured


def _fetch_password_jwt(c: dict[str, str] | SupabaseConfig) -> str:
    return _shared_fetch_password_jwt(c)


def _auth_headers(extra: dict[str, str] | None = None) -> tuple[dict[str, str] | None, str]:
    return _get_zinker_store().auth_headers(extra=extra)


def can_write() -> bool:
    return _get_zinker_store().can_write()


def check_zinker_supabase_health() -> dict[str, Any]:
    return _get_zinker_store().check_health()


def _sanitize_zinker_episode_row(ep: dict[str, Any]) -> dict[str, Any]:
    return _get_zinker_store().sanitize_episode(ep)


def upsert_zinker_episodes(episodes: list[dict[str, Any]]) -> bool:
    return _get_zinker_store().upsert_episodes(episodes)


def upsert_zinker_playlists(playlists_doc: dict[str, Any] | list[dict[str, Any]]) -> bool:
    return _get_zinker_store().upsert_playlists(playlists_doc)


def upsert_zinker_config(state: dict[str, Any]) -> bool:
    return _get_zinker_store().upsert_config(state)


def sync_zinker_media(ep: dict[str, Any], video_path: Path | None) -> str | None:
    """Upload rendered MP4 to Zinker's `zinker-media` bucket if writable."""
    if not video_path or not video_path.is_file():
        return None
    store = _get_zinker_store()
    ep_copy = dict(ep)
    if store.sync_media(ep_copy, video_path=video_path):
        url = ep_copy.get("storage_video_url")
        if url:
            ep["storage_video_url"] = url
            return str(url)
    return str(ep_copy["storage_video_url"]) if ep_copy.get("storage_video_url") else None


def record_zinker_run(
    event_type: str,
    episode_id: int | None,
    slot: str | None,
    status: str,
    details: dict[str, Any] | None = None,
) -> None:
    _get_zinker_store().record_run(
        event_type,
        episode_id=episode_id,
        slot=slot,
        status=status,
        details=details,
    )


def push_full_zinker_state(
    episodes_path: Path = REPO_ROOT / "stickman" / "data" / "stickman_episodes.json",
    playlists_path: Path = REPO_ROOT / "stickman" / "data" / "playlists.json",
) -> dict[str, bool]:
    """Push Zinker local JSON catalog, playlists, and config into isolated Zinker Supabase."""
    out = {"config": False, "playlists": False, "episodes": False}
    store = _get_zinker_store()
    if not store.can_write():
        return out
    if playlists_path.is_file():
        pl_data = json.loads(playlists_path.read_text(encoding="utf-8"))
        out["playlists"] = store.upsert_playlists(pl_data)
    if episodes_path.is_file():
        st = json.loads(episodes_path.read_text(encoding="utf-8"))
        out["config"] = store.upsert_config(st)
        out["episodes"] = store.upsert_episodes(st.get("episodes", []))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker isolated Supabase cloud sync utility")
    parser.add_argument("--check", action="store_true", help="Check Zinker Supabase REST/Auth/Storage readiness")
    parser.add_argument("--push-all", action="store_true", help="Push local Zinker JSON state into Zinker Supabase")
    args = parser.parse_args()

    if args.check:
        print(json.dumps(check_zinker_supabase_health(), indent=2))
        return
    if args.push_all:
        print(json.dumps({"pushed": push_full_zinker_state()}, indent=2))
        return
    parser.print_help()


if __name__ == "__main__":
    main()
