"""YouTube Data API v3 Shorts uploader with loopback OAuth & resumable upload.

Uses only Python stdlib + installed `requests` (zero new pip dependencies).
Never prints client secrets, refresh tokens, or access tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import load_env  # noqa: E402
from demo_short.metadata_builder import build_youtube_comment_quiz  # noqa: E402
from demo_short.pipeline_logger import get_logger, log_event  # noqa: E402
from shared.youtube_core import (  # noqa: E402
    YOUTUBE_SCOPES,
    authenticate_oauth,
    load_client_config as _load_client_config,
    post_top_comment,
    refresh_access_token as _shared_refresh_access_token,
    token_has_comment_scope as _token_has_comment_scope,
    upload_short_video,
)


def _resolve_path(env_key: str, default_rel: str) -> Path:
    raw = os.getenv(env_key, default_rel).strip() or default_rel
    p = Path(raw)
    return p if p.is_absolute() else (ROOT_DIR / p)


def get_secrets_path() -> Path:
    return _resolve_path("YOUTUBE_CLIENT_SECRETS_FILE", "./credentials/youtube_client_secrets.json")


def get_token_path() -> Path:
    return _resolve_path("YOUTUBE_TOKEN_FILE", "./credentials/youtube_token.json")


def check_youtube_config() -> dict[str, Any]:
    """Validate client secrets structure and token status without printing secrets."""
    load_env()
    secrets_path = get_secrets_path()
    token_path = get_token_path()

    report: dict[str, Any] = {
        "secrets_file": str(secrets_path),
        "secrets_exists": secrets_path.exists(),
        "secrets_valid": False,
        "client_type": None,
        "token_file": str(token_path),
        "token_exists": token_path.exists(),
        "token_valid": False,
        "has_refresh_token": False,
        "has_playlist_scope": False,
        "ready_to_upload": False,
        "errors": [],
    }

    if not secrets_path.exists():
        report["errors"].append(f"Missing client secrets file: {secrets_path}")
    else:
        try:
            ctype, cfg = _load_client_config(secrets_path)
            report["secrets_valid"] = True
            report["client_type"] = ctype
            report["redirect_uris_count"] = len(cfg.get("redirect_uris", []))
        except Exception as exc:
            report["errors"].append(f"Invalid client secrets: {exc}")

    if not token_path.exists():
        report["errors"].append(f"Missing OAuth token file (run --auth): {token_path}")
    else:
        try:
            tok = json.loads(token_path.read_text(encoding="utf-8"))
            has_refresh = bool(tok.get("refresh_token"))
            has_access = bool(tok.get("access_token") or tok.get("token"))
            report["has_refresh_token"] = has_refresh
            report["has_playlist_scope"] = _token_has_comment_scope(token_path)
            report["token_valid"] = has_refresh or has_access
            if not report["token_valid"]:
                report["errors"].append("Token file exists but has neither refresh_token nor access_token.")
        except Exception as exc:
            report["errors"].append(f"Invalid token JSON: {exc}")

    report["ready_to_upload"] = bool(report["secrets_valid"] and report["has_refresh_token"])
    return report


def authenticate(open_browser: bool = True) -> Path:
    """Run local loopback OAuth flow and save credentials/youtube_token.json."""
    load_env()
    return authenticate_oauth(
        get_secrets_path(),
        get_token_path(),
        scopes=YOUTUBE_SCOPES,
        open_browser=open_browser,
        prompt="consent",
        success_message="Authorization complete! You may close this window.",
    )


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
    """Upload a vertical video as a YouTube Short (General/Family Education category 27, comments enabled)."""
    load_env()
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    secrets_path = get_secrets_path()
    token_path = get_token_path()
    if not secrets_path.exists():
        raise FileNotFoundError(f"Missing YouTube client secrets: {secrets_path}")
    if not token_path.exists():
        raise FileNotFoundError(f"Missing YouTube token file (run --auth): {token_path}")

    _, cfg = _load_client_config(secrets_path)
    access_token = _refresh_access_token(cfg, token_path)
    privacy = (privacy_status or os.getenv("YOUTUBE_DEFAULT_PRIVACY", "public")).strip()
    logger = get_logger("youtube_uploader")

    res = upload_short_video(
        video_path=vpath,
        access_token=access_token,
        title=title,
        description=description,
        tags=tags,
        default_tags=["KidsEducation", "IndianHistory", "LearningIsFun", "Shorts"],
        category_id="27",
        privacy_status=privacy,
        publish_at=publish_at,
        made_for_kids=made_for_kids,
        thumbnail_path=thumbnail_path,
        hashtag_suffix="#Shorts #KidsEducation",
        logger=logger,
    )
    video_id = res["video_id"]
    clean_title = title.strip()[:100]

    comment_res: dict[str, str] | None = None
    if auto_comment and not made_for_kids:
        try:
            quiz_text = (comment_text or "").strip() or build_youtube_comment_quiz(
                title=clean_title,
                description=description,
                tags=tags,
            )
            comment_res = post_youtube_comment(video_id, quiz_text, access_token=access_token)
        except Exception as exc:
            logger.warning("Non-fatal quiz comment error for %s: %s", video_id, exc)

    out: dict[str, str] = {
        "video_id": video_id,
        "url": res["url"],
    }
    if comment_res and comment_res.get("comment_id"):
        out["comment_id"] = comment_res["comment_id"]
        if comment_res.get("comment_url"):
            out["comment_url"] = comment_res["comment_url"]
    if publish_at:
        out["scheduled_at"] = publish_at
    log_event(
        "youtube.upload",
        status="ok",
        details={"video_id": video_id, "url": out["url"], "privacy": res["privacy_status"], "publish_at": publish_at},
    )
    logger.info(
        "Uploaded Short: %s (%s%s)",
        out["url"],
        res["privacy_status"],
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
        log_event("youtube.check", status="ok" if rep["ready_to_upload"] else "not_ready", details={"secrets_valid": rep["secrets_valid"], "token_exists": rep["token_exists"], "client_type": rep["client_type"]})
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
