"""YouTube Data API v3 Shorts uploader for Tiny Genius.

Delegates OAuth locking, refresh, Shorts upload, and comment posting to
`core.uploaders.YouTubeChannelUploader` while preserving all existing exports and CLI flags.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.shared.youtube_core import (  # noqa: E402
    load_client_config as _load_client_config,
    post_top_comment,
    refresh_access_token as _shared_refresh_access_token,
)
from core.uploaders import YouTubeChannelUploader  # noqa: E402
from tinygenius.daily_runner import load_env  # noqa: E402
from tinygenius.metadata_builder import build_youtube_comment_quiz  # noqa: E402
from tinygenius.pipeline_logger import get_logger, log_event  # noqa: E402


def _get_tg_uploader() -> tuple[ChannelConfig, YouTubeChannelUploader]:
    load_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    return cfg, YouTubeChannelUploader(cfg, lock, repo_root=REPO_ROOT)


def get_secrets_path() -> Path:
    load_env()
    raw = os.getenv("YOUTUBE_CLIENT_SECRETS_FILE", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (REPO_ROOT / p)
    return ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT).resolve_youtube_secrets_path(REPO_ROOT)


def get_token_path() -> Path:
    load_env()
    raw = os.getenv("YOUTUBE_TOKEN_FILE", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (REPO_ROOT / p)
    return ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT).resolve_youtube_token_path(REPO_ROOT)


def check_youtube_config() -> dict[str, Any]:
    """Validate client secrets structure and token status without printing secrets."""
    _, uploader = _get_tg_uploader()
    return uploader.check_youtube_config(verify_live=False)


def authenticate(open_browser: bool = True) -> Path:
    """Run local loopback OAuth flow and save tinygenius/credentials/youtube_token.json."""
    _, uploader = _get_tg_uploader()
    return uploader.authenticate(open_browser=open_browser)


def _refresh_access_token(cfg: dict[str, Any], token_path: Path) -> str:
    return _shared_refresh_access_token(
        cfg,
        token_path,
        record_refreshed_at=True,
        missing_refresh_msg="No refresh_token found in youtube_token.json; re-run --auth.",
    )


def post_youtube_comment(
    video_id: str,
    comment_text: str,
    access_token: str | None = None,
) -> dict[str, str] | None:
    """Post a creator top-level quiz/curiosity comment on a Short (non-fatal if disabled)."""
    logger = get_logger("youtube_uploader")
    text = (comment_text or "").strip()
    if not video_id or not text:
        return None

    try:
        token_path = get_token_path()
        tok = access_token
        if not tok:
            load_env()
            _, cfg = _load_client_config(get_secrets_path())
            tok = _refresh_access_token(cfg, token_path)

        out = post_top_comment(
            video_id,
            text,
            tok,
            token_path=token_path,
            logger=logger,
        )
        if out:
            log_event(
                "youtube.comment",
                status="ok",
                details={"video_id": video_id, "comment_id": out["comment_id"]},
            )
            logger.info("Posted creator quiz comment on %s (%s)", video_id, out["comment_id"])
        return out
    except Exception as exc:
        logger.warning("Auto-comment failed non-fatally for %s: %s", video_id, exc)
        return None


def upload_short(
    video_path: Path | str,
    title: str,
    description: str,
    tags: list[str] | None = None,
    privacy_status: str | None = None,
    thumbnail_path: Path | str | None = None,
    publish_at: str | None = None,
    made_for_kids: bool = False,
    comment_text: str | None = None,
    auto_comment: bool = True,
) -> dict[str, str]:
    """Upload a vertical video as a YouTube Short via `core.uploaders.YouTubeChannelUploader`."""
    _, uploader = _get_tg_uploader()
    logger = get_logger("youtube_uploader")
    clean_title = title.strip()[:100]

    quiz_text: str | None = None
    if auto_comment and not made_for_kids:
        quiz_text = (comment_text or "").strip() or build_youtube_comment_quiz(
            title=clean_title,
            description=description,
            tags=tags,
        )

    res = uploader.upload_short(
        video_path=video_path,
        title=clean_title,
        description=description,
        tags=tags,
        privacy_status=privacy_status,
        thumbnail_path=thumbnail_path,
        publish_at=publish_at,
        made_for_kids=made_for_kids,
        comment_text=quiz_text,
        auto_comment=auto_comment,
        verify_live_lock=True,
        logger=logger,
    )

    out: dict[str, str] = {
        "video_id": res["video_id"],
        "url": res["url"],
    }
    if res.get("comment_id"):
        out["comment_id"] = res["comment_id"]
    if res.get("comment_url"):
        out["comment_url"] = res["comment_url"]
    if publish_at:
        out["scheduled_at"] = publish_at

    log_event(
        "youtube.upload",
        status="ok",
        details={
            "video_id": out["video_id"],
            "url": out["url"],
            "privacy": res.get("privacy_status"),
            "publish_at": publish_at,
        },
    )
    logger.info(
        "Uploaded Short: %s (%s%s)",
        out["url"],
        res.get("privacy_status", "public"),
        f", scheduled={publish_at}" if publish_at else "",
    )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="YouTube Shorts OAuth & resumable uploader.")
    parser.add_argument("--check", action="store_true", help="Validate secrets/token files without printing secrets")
    parser.add_argument("--auth", action="store_true", help="Run loopback OAuth flow to save youtube_token.json")
    parser.add_argument("--no-browser", action="store_true", help="Print OAuth URL without launching browser")
    parser.add_argument("--upload", type=Path, help="Upload an MP4 file as a YouTube Short")
    parser.add_argument("--title", type=str, default="Fun Kids Educational Short!", help="Video title")
    parser.add_argument("--description", type=str, default="Learn something amazing! #Shorts", help="Video description")
    parser.add_argument("--privacy", type=str, default=None, help="private | unlisted | public")
    args = parser.parse_args()

    if args.check:
        rep = check_youtube_config()
        log_event(
            "youtube.check",
            status="ok" if rep["ready_to_upload"] else "not_ready",
            details={
                "secrets_valid": rep["secrets_valid"],
                "token_exists": rep["token_exists"],
                "client_type": rep["client_type"],
            },
        )
        print(json.dumps(rep, indent=2))
        return

    if args.auth:
        authenticate(open_browser=not args.no_browser)
        return

    if args.upload:
        out = upload_short(args.upload, args.title, args.description, privacy_status=args.privacy)
        print(json.dumps(out, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
