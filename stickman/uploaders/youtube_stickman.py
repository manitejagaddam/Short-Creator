"""YouTube Data API v3 Shorts uploader & playlist manager for the Zinker channel.

Strictly isolated from Tiny Genius:
  - Uses ZINKER_YOUTUBE_CLIENT_SECRETS_FILE & ZINKER_YOUTUBE_TOKEN_FILE
  - Enforces channel-lock via `auth_check.verify_youtube_channel_lock(verify_live=True)`
    before every upload or playlist mutation.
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

from shared.youtube_core import (  # noqa: E402
    YOUTUBE_SCOPES,
    add_video_to_playlist,
    authenticate_oauth,
    create_playlist as _create_playlist,
    extract_video_id,
    list_my_playlists as _list_my_playlists,
    list_my_playlists_detailed,
    list_playlist_videos,
    load_client_config as _load_client_config,
    post_top_comment,
    refresh_access_token as _shared_refresh_access_token,
    upload_short_video,
)
from stickman.config import DATA_DIR, get_zinker_setting, load_zinker_env  # noqa: E402
from stickman.uploaders.auth_check import (  # noqa: E402
    DEFAULT_ZINKER_SECRETS_REL,
    DEFAULT_ZINKER_TOKEN_REL,
    resolve_repo_path,
    verify_youtube_channel_lock,
)
from zinker_v2.metadata_builder import (  # noqa: E402
    _strip_names_multiline,
    build_zinker_comment_cta,
    resolve_zinker_continuity,
)


def _refresh_youtube_access_token(cfg: dict[str, Any], token_path: Path) -> str:
    return _shared_refresh_access_token(
        cfg,
        token_path,
        record_refreshed_at=False,
        missing_refresh_msg="Zinker YouTube token missing refresh_token; re-run --auth.",
    )


def get_zinker_secrets_path() -> Path:
    return resolve_repo_path(
        get_zinker_setting("ZINKER_YOUTUBE_CLIENT_SECRETS_FILE", DEFAULT_ZINKER_SECRETS_REL),
        DEFAULT_ZINKER_SECRETS_REL,
    )


def get_zinker_token_path() -> Path:
    return resolve_repo_path(
        get_zinker_setting("ZINKER_YOUTUBE_TOKEN_FILE", DEFAULT_ZINKER_TOKEN_REL),
        DEFAULT_ZINKER_TOKEN_REL,
    )


def check_zinker_youtube_config(verify_live: bool = False) -> dict[str, Any]:
    return verify_youtube_channel_lock(verify_live=verify_live)


def authenticate_zinker(open_browser: bool = True) -> Path:
    """Run local loopback OAuth flow for the 2nd YouTube Brand Channel (Zinker)."""
    load_zinker_env()
    secrets_path = get_zinker_secrets_path()
    token_path = get_zinker_token_path()
    if not secrets_path.exists():
        raise FileNotFoundError(
            f"Missing Zinker YouTube client secrets: {secrets_path}. "
            "See docs/ZINKER_SETUP_GUIDE.md to create a separate GCP OAuth client."
        )
    return authenticate_oauth(
        secrets_path,
        token_path,
        scopes=YOUTUBE_SCOPES,
        open_browser=open_browser,
        prompt="consent select_account",
        success_message="Zinker YouTube authorization complete! You may close this window.",
        pre_auth_notice="IMPORTANT: In Google's channel selector, pick ONLY the 'Zinker' Brand Channel (NOT Tiny Genius)!",
    )


def _assert_channel_lock_and_get_token() -> str:
    lock = verify_youtube_channel_lock(verify_live=True)
    if lock["collision_blocked"] or not lock["channel_verified"] or not lock["ready_to_upload"]:
        raise RuntimeError(
            "YouTube upload blocked by Zinker channel-lock: "
            + ("; ".join(lock["errors"]) or "channel unverified")
        )
    _, cfg = _load_client_config(get_zinker_secrets_path())
    return _refresh_youtube_access_token(cfg, get_zinker_token_path())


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
    load_zinker_env()
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    access_token = _assert_channel_lock_and_get_token()
    # Always publish Zinker Shorts publicly with comments enabled (never private or deferred via publishAt).
    res = upload_short_video(
        video_path=vpath,
        access_token=access_token,
        title=title,
        description=description,
        tags=tags,
        default_tags=["Zinker", "StickmanStories", "KidsStories", "Shorts"],
        category_id="24",
        privacy_status="public",
        publish_at=None,
        made_for_kids=False,
        hashtag_suffix="#Shorts #Zinker #StickmanStories",
    )
    video_id = res["video_id"]
    clean_title = title.strip()[:100]

    comment_res: dict[str, str] | None = None
    if auto_comment:
        try:
            cta_text = (
                _strip_names_multiline(comment_text)
                if (comment_text or "").strip()
                else build_zinker_comment_cta(title=clean_title, description=description, tags=tags)
            )
            comment_res = post_zinker_comment(video_id, cta_text, access_token=access_token)
        except Exception as exc:
            print(f"  [zinker-comment] Non-fatal error for {video_id}: {exc}")

    out: dict[str, str] = {
        "video_id": video_id,
        "url": res["url"],
    }
    if comment_res and comment_res.get("comment_id"):
        out["comment_id"] = comment_res["comment_id"]
        if comment_res.get("comment_url"):
            out["comment_url"] = comment_res["comment_url"]
    return out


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

    pl_title = str(ep.get("playlist_name") or target_entry.get("playlist_name") or target_entry.get("title") or "Zink's Stickman Storytime").strip()
    pl_desc = str(ep.get("playlist_description") or target_entry.get("description") or "Bite-sized stickman story adventures for curious kids!").strip()
    pl_privacy = str(ep.get("youtube_privacy") or target_entry.get("privacy") or "public").strip()
    if pl_privacy not in {"public", "unlisted", "private"}:
        pl_privacy = "public"

    access_token = _assert_channel_lock_and_get_token()
    playlist_id = str(ep.get("youtube_playlist_id") or target_entry.get("youtube_playlist_id") or "").strip()
    if not playlist_id:
        existing = _list_my_playlists(access_token)
        playlist_id = existing.get(pl_title, "")
        if not playlist_id:
            playlist_id = _create_playlist(access_token, pl_title, pl_desc, privacy=pl_privacy)
        if str(target_entry.get("playlist_name") or "").strip() == pl_title:
            target_entry["youtube_playlist_id"] = playlist_id
            target_entry["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={playlist_id}"
            pl_file.write_text(json.dumps(pl_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    existing_vids = _list_playlist_video_ids(access_token, playlist_id)
    if video_id not in existing_vids:
        add_video_to_playlist(access_token, playlist_id, video_id)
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
    added = 0
    last_pl_id = None
    for ep in ep_doc.get("episodes", []):
        vid = extract_video_id(ep.get("youtube_url"))
        if vid:
            last_pl_id = ensure_zinker_playlist_and_add(ep, vid, playlists_path=pl_file)
            added += 1
    return {"synced_episodes": added, "youtube_playlist_id": last_pl_id}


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
