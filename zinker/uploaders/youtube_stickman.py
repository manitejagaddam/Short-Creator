"""YouTube Data API v3 Shorts uploader & playlist manager for the Zinker channel.

Delegates channel-locked upload, OAuth, and playlist management to
`core.uploaders.YouTubeChannelUploader` while preserving all Zinker-specific
metadata/CTA rules and legacy exported functions/CLI flags.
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

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.uploaders import YouTubeChannelUploader  # noqa: E402
from core.shared.youtube_core import (  # noqa: E402
    YOUTUBE_SCOPES,
    add_video_to_playlist,
    create_playlist as _create_playlist,
    extract_video_id,
    list_my_playlists as _list_my_playlists,
    list_my_playlists_detailed,
    list_playlist_videos,
    load_client_config as _load_client_config,
    post_top_comment,
    refresh_access_token as _shared_refresh_access_token,
)
from zinker.config import DATA_DIR, load_zinker_env  # noqa: E402
from zinker.metadata_builder import (  # noqa: E402
    _strip_names_multiline,
    build_zinker_comment_cta,
    resolve_zinker_continuity,
)


def _get_yt_uploader() -> tuple[ChannelConfig, YouTubeChannelUploader]:
    load_zinker_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = next((c for c in registry if c.slug == "zinker"), None) or ChannelRegistry.load(
        "zinker", repo_root=REPO_ROOT
    )
    if all(c.slug != cfg.slug for c in registry):
        registry.append(cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    return cfg, YouTubeChannelUploader(cfg, lock, repo_root=REPO_ROOT)


def _refresh_youtube_access_token(cfg: dict[str, Any], token_path: Path) -> str:
    return _shared_refresh_access_token(
        cfg,
        token_path,
        record_refreshed_at=False,
        missing_refresh_msg="Zinker YouTube token missing refresh_token; re-run --auth.",
    )


def get_zinker_secrets_path() -> Path:
    cfg, _ = _get_yt_uploader()
    return cfg.resolve_youtube_secrets_path(REPO_ROOT)


def get_zinker_token_path() -> Path:
    cfg, _ = _get_yt_uploader()
    return cfg.resolve_youtube_token_path(REPO_ROOT)


def check_zinker_youtube_config(verify_live: bool = False) -> dict[str, Any]:
    _, yt = _get_yt_uploader()
    return yt.check_youtube_config(verify_live=verify_live)


def authenticate_zinker(open_browser: bool = True) -> Path:
    """Run local loopback OAuth flow for the 2nd YouTube Brand Channel (Zinker)."""
    cfg, yt = _get_yt_uploader()
    secrets_path = cfg.resolve_youtube_secrets_path(REPO_ROOT)
    if not secrets_path.exists():
        raise FileNotFoundError(
            f"Missing Zinker YouTube client secrets: {secrets_path}. "
            "See zinker/docs/ZINKER_SETUP_GUIDE.md to create a separate GCP OAuth client."
        )
    return yt.authenticate(open_browser=open_browser)


def _assert_channel_lock_and_get_token() -> str:
    _, yt = _get_yt_uploader()
    return yt._assert_lock_and_token(verify_live=True)


def post_zinker_comment(
    video_id: str,
    comment_text: str,
    access_token: str | None = None,
) -> dict[str, str] | None:
    """Post a nameless Zinker creator quiz/tag comment immediately after upload (non-fatal)."""
    clean_text = _strip_names_multiline(comment_text)
    if not video_id or not clean_text:
        return None
    try:
        token_path = get_zinker_token_path()
        tok = access_token or _assert_channel_lock_and_get_token()
        return post_top_comment(video_id, clean_text, tok, token_path=token_path)
    except Exception as exc:
        print(f"  [zinker-comment] Non-fatal skip for {video_id}: {exc}")
        return None


def upload_zinker_short(
    video_path: Path | str,
    title: str,
    description: str,
    tags: list[str] | None = None,
    privacy_status: str | None = None,
    publish_at: str | None = None,
    made_for_kids: bool = False,
    comment_text: str | None = None,
    auto_comment: bool = True,
) -> dict[str, str]:
    """Upload a vertical stickman story MP4 as a Short on the verified Zinker channel."""
    _, yt = _get_yt_uploader()
    clean_title = title.strip()[:100]
    cta_text: str | None = None
    if auto_comment:
        cta_text = (
            _strip_names_multiline(comment_text)
            if (comment_text or "").strip()
            else build_zinker_comment_cta(title=clean_title, description=description, tags=tags)
        )

    # Always publish Zinker Shorts publicly with comments enabled (never private or deferred via publishAt).
    return yt.upload_short(
        video_path=video_path,
        title=title,
        description=description,
        tags=tags,
        privacy_status="public",
        publish_at=None,
        made_for_kids=False,
        comment_text=cta_text,
        auto_comment=auto_comment,
        default_tags=["Zinker", "StickmanStories", "KidsStories", "Shorts"],
        category_id="24",
        hashtag_suffix="#Shorts #Zinker #StickmanStories",
        verify_live_lock=True,
    )


def list_zinker_youtube_playlists() -> list[dict[str, str]]:
    """Fetch existing playlists on the verified Zinker YouTube channel."""
    access_token = _assert_channel_lock_and_get_token()
    return list_my_playlists_detailed(access_token)


def _list_playlist_video_ids(access_token: str, playlist_id: str) -> set[str]:
    return set(list_playlist_videos(access_token, playlist_id).keys())


def _resolve_playlists_list(pl_doc: Any) -> list[dict[str, Any]]:
    if isinstance(pl_doc, dict) and isinstance(pl_doc.get("playlists"), list):
        return pl_doc["playlists"]
    if isinstance(pl_doc, dict) and pl_doc.get("playlist_name"):
        return [pl_doc]
    return []


def ensure_zinker_playlist_and_add(
    ep: dict[str, Any],
    video_id: str,
    playlists_path: Path | None = None,
) -> str | None:
    """Create/resolve Zinker's YouTube playlist and insert `video_id` if not present."""
    pl_file = playlists_path or (DATA_DIR / "playlists.json")
    if not pl_file.is_file():
        return None

    pl_doc = json.loads(pl_file.read_text(encoding="utf-8"))
    entries = _resolve_playlists_list(pl_doc)
    if not entries:
        return None

    target_entry = entries[0]
    ep_pl_name = str(ep.get("playlist_name", "")).strip()
    if ep_pl_name:
        for entry in entries:
            if str(entry.get("playlist_name") or entry.get("title") or "").strip() == ep_pl_name:
                target_entry = entry
                break

    pl_title = str(
        ep.get("playlist_name")
        or target_entry.get("playlist_name")
        or target_entry.get("title")
        or "Zinker AI Storytime"
    ).strip()
    pl_desc = str(
        ep.get("playlist_description")
        or target_entry.get("description")
        or "Bite-sized stickman story adventures for curious kids!"
    ).strip()
    pl_privacy = str(ep.get("youtube_privacy") or target_entry.get("privacy") or "public").strip()
    if pl_privacy not in {"public", "unlisted", "private"}:
        pl_privacy = "public"

    _, yt = _get_yt_uploader()
    if not ep.get("youtube_playlist_id") and target_entry.get("youtube_playlist_id"):
        ep["youtube_playlist_id"] = target_entry["youtube_playlist_id"]

    playlist_id = yt.ensure_playlist_and_add(
        ep,
        video_id=video_id,
        playlist_name=pl_title,
        playlist_description=pl_desc,
        privacy=pl_privacy,
    )
    if playlist_id:
        if str(target_entry.get("playlist_name") or "").strip() == pl_title and not target_entry.get(
            "youtube_playlist_id"
        ):
            target_entry["youtube_playlist_id"] = playlist_id
            target_entry["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={playlist_id}"
            pl_file.write_text(json.dumps(pl_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        ep["youtube_playlist_id"] = playlist_id
        ep["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={playlist_id}"

    cont = resolve_zinker_continuity(ep)
    if cont.get("continuity_badge"):
        ep.setdefault("series_badge", cont["continuity_badge"])
    if cont.get("next_tease") and not ep.get("next_tease"):
        ep["next_tease"] = cont["next_tease"]
    return playlist_id


def sync_zinker_playlists(
    episodes_path: Path | None = None,
    playlists_path: Path | None = None,
) -> dict[str, Any]:
    """Ensure Zinker playlists exist on YouTube and all uploaded episodes are added."""
    ep_file = episodes_path or (DATA_DIR / "stickman_episodes.json")
    pl_file = playlists_path or (DATA_DIR / "playlists.json")
    if not ep_file.is_file() or not pl_file.is_file():
        return {"synced": 0, "reason": "missing episodes or playlists json"}

    ep_doc = json.loads(ep_file.read_text(encoding="utf-8"))
    pl_doc = json.loads(pl_file.read_text(encoding="utf-8"))
    _, yt = _get_yt_uploader()
    res = yt.sync_playlists(ep_doc.get("episodes", []), playlists_catalog=pl_doc)
    pl_file.write_text(json.dumps(pl_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    last_pl_id = None
    for pl in res.get("playlists") or []:
        if isinstance(pl, dict) and pl.get("youtube_playlist_id"):
            last_pl_id = pl["youtube_playlist_id"]
    synced_count = sum(1 for ep in ep_doc.get("episodes", []) if extract_video_id(ep.get("youtube_url")))
    return {"synced_episodes": synced_count, "youtube_playlist_id": last_pl_id, **res}


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker YouTube Shorts OAuth & uploader.")
    parser.add_argument("--check", action="store_true", help="Check Zinker YouTube OAuth + channel lock")
    parser.add_argument("--live-check", action="store_true", help="Run live channels.list?mine=true channel lock check")
    parser.add_argument("--auth", action="store_true", help="Run loopback OAuth flow for Zinker Brand Channel")
    parser.add_argument("--no-browser", action="store_true", help="Print OAuth URL instead of opening browser")
    parser.add_argument("--sync-playlists", action="store_true", help="Create/sync Zinker YouTube playlists")
    args = parser.parse_args()

    if args.auth:
        authenticate_zinker(open_browser=not args.no_browser)
        return
    if args.sync_playlists:
        print(json.dumps(sync_zinker_playlists(), indent=2))
        return
    rep = check_zinker_youtube_config(verify_live=args.live_check)
    print(json.dumps(rep, indent=2))
    if rep["collision_blocked"]:
        sys.exit(2)


if __name__ == "__main__":
    main()
