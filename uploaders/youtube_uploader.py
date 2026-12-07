"""YouTube Data API v3 Shorts uploader with loopback OAuth & resumable upload.

Uses only Python stdlib + installed `requests` (zero new pip dependencies).
Never prints client secrets, refresh tokens, or access tokens.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import http.server
import json
import os
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from daily_runner import load_env  # noqa: E402
from demo_short.pipeline_logger import get_logger, log_event  # noqa: E402

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_PLAYLIST_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
YOUTUBE_SCOPES = f"{YOUTUBE_UPLOAD_SCOPE} {YOUTUBE_PLAYLIST_SCOPE}"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_RESUMABLE_UPLOAD_URL = (
    "https://www.googleapis.com/upload/youtube/v3/videos"
    "?uploadType=resumable&part=snippet,status"
)


def _resolve_path(env_key: str, default_rel: str) -> Path:
    raw = os.getenv(env_key, default_rel).strip() or default_rel
    p = Path(raw)
    return p if p.is_absolute() else (ROOT_DIR / p)


def get_secrets_path() -> Path:
    return _resolve_path("YOUTUBE_CLIENT_SECRETS_FILE", "./credentials/youtube_client_secrets.json")


def get_token_path() -> Path:
    return _resolve_path("YOUTUBE_TOKEN_FILE", "./credentials/youtube_token.json")


def _load_client_config(secrets_path: Path) -> tuple[str, dict[str, Any]]:
    data = json.loads(secrets_path.read_text(encoding="utf-8"))
    for key in ("installed", "web"):
        if key in data and isinstance(data[key], dict):
            cfg = data[key]
            for req in ("client_id", "client_secret"):
                if not cfg.get(req):
                    raise ValueError(f"Client secrets '{key}' section missing '{req}'.")
            return key, cfg
    raise ValueError("Client secrets JSON must contain an 'installed' or 'web' object.")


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
            scope_str = str(tok.get("scope", ""))
            report["has_refresh_token"] = has_refresh
            report["has_playlist_scope"] = (
                "youtube.force-ssl" in scope_str
                or "https://www.googleapis.com/auth/youtube" in scope_str.split()
            )
            report["token_valid"] = has_refresh or has_access
            if not report["token_valid"]:
                report["errors"].append("Token file exists but has neither refresh_token nor access_token.")
        except Exception as exc:
            report["errors"].append(f"Invalid token JSON: {exc}")

    report["ready_to_upload"] = bool(report["secrets_valid"] and report["has_refresh_token"])
    return report


def _pick_redirect_uri(client_type: str, cfg: dict[str, Any]) -> tuple[str, int, str]:
    """Choose loopback host/port/path compatible with installed or web OAuth clients."""
    for uri in cfg.get("redirect_uris", []):
        parsed = urllib.parse.urlparse(uri)
        if parsed.hostname in {"localhost", "127.0.0.1"} and parsed.port:
            return parsed.hostname, parsed.port, parsed.path or "/"
    # Default loopback port (8080 works well for web clients; port 0 for installed)
    port = 8080 if client_type == "web" else 0
    return "localhost", port, "/"


def authenticate(open_browser: bool = True) -> Path:
    """Run local loopback OAuth flow and save credentials/youtube_token.json."""
    load_env()
    secrets_path = get_secrets_path()
    token_path = get_token_path()
    if not secrets_path.exists():
        raise FileNotFoundError(f"Client secrets not found: {secrets_path}")

    client_type, cfg = _load_client_config(secrets_path)
    host, port, path = _pick_redirect_uri(client_type, cfg)

    auth_result: dict[str, str] = {}
    done_event = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs:
                auth_result["code"] = qs["code"][0]
                body = "<h2>Authorization complete! You may close this window.</h2>"
                status = 200
            elif "error" in qs:
                auth_result["error"] = qs["error"][0]
                body = f"<h2>Authorization failed: {html.escape(auth_result['error'])}</h2>"
                status = 400
            else:
                body = "<p>Waiting for Google OAuth callback...</p>"
                status = 200
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            if "code" in auth_result or "error" in auth_result:
                done_event.set()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = http.server.HTTPServer((host, port), _CallbackHandler)
    actual_port = server.server_address[1]
    clean_path = path if path.startswith("/") else f"/{path}"
    redirect_uri = f"http://{host}:{actual_port}{'' if clean_path == '/' else clean_path}"

    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": YOUTUBE_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
    print(f"Starting loopback OAuth listener on {redirect_uri}")
    if open_browser:
        webbrowser.open(auth_url)
    print(f"If browser did not open, visit:\n{auth_url}")

    serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
    serve_thread.start()
    try:
        if not done_event.wait(timeout=300):
            raise TimeoutError("Timed out waiting for OAuth callback after 300s.")
    finally:
        server.shutdown()
        server.server_close()

    if "error" in auth_result:
        raise RuntimeError(f"OAuth authorization error: {auth_result['error']}")

    token_resp = requests.post(
        cfg.get("token_uri", GOOGLE_TOKEN_URL),
        data={
            "code": auth_result["code"],
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    if not token_resp.ok:
        raise RuntimeError(f"Token exchange failed ({token_resp.status_code}): {token_resp.text[:300]}")

    tok_data = token_resp.json()
    tok_data["obtained_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    tok_data["scope"] = tok_data.get("scope") or YOUTUBE_SCOPES
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps(tok_data, indent=2) + "\n", encoding="utf-8")
    print(f"Saved OAuth token to {token_path}")
    return token_path


def _refresh_access_token(cfg: dict[str, Any], token_path: Path) -> str:
    tok_data = json.loads(token_path.read_text(encoding="utf-8"))
    refresh_tok = tok_data.get("refresh_token")
    if not refresh_tok:
        access_tok = tok_data.get("access_token") or tok_data.get("token")
        if access_tok:
            return access_tok
        raise RuntimeError("No refresh_token found in youtube_token.json; re-run --auth.")

    resp = requests.post(
        cfg.get("token_uri", GOOGLE_TOKEN_URL),
        data={
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "refresh_token": refresh_tok,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"Access token refresh failed ({resp.status_code}): {resp.text[:300]}")

    refreshed = resp.json()
    tok_data["access_token"] = refreshed["access_token"]
    if "expires_in" in refreshed:
        tok_data["expires_in"] = refreshed["expires_in"]
    tok_data["refreshed_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    token_path.write_text(json.dumps(tok_data, indent=2) + "\n", encoding="utf-8")
    return tok_data["access_token"]


def upload_short(
    video_path: Path | str,
    title: str,
    description: str,
    tags: list[str] | None = None,
    privacy_status: str | None = None,
    thumbnail_path: Path | str | None = None,
    publish_at: str | None = None,
    made_for_kids: bool = False,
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

    clean_title = title.strip()[:100]
    if "#shorts" not in description.lower():
        description = f"{description.rstrip()}\n\n#Shorts #KidsEducation"

    status_obj: dict[str, Any] = {
        "privacyStatus": "private" if publish_at else privacy,
        "selfDeclaredMadeForKids": made_for_kids,
    }
    if publish_at:
        # YouTube requires privacyStatus="private" alongside RFC3339 publishAt
        status_obj["publishAt"] = publish_at

    metadata = {
        "snippet": {
            "title": clean_title,
            "description": description,
            "tags": tags or ["KidsEducation", "IndianHistory", "LearningIsFun", "Shorts"],
            "categoryId": "27",  # Education
        },
        "status": status_obj,
    }

    file_size = vpath.stat().st_size
    init_resp = requests.post(
        YOUTUBE_RESUMABLE_UPLOAD_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        },
        json=metadata,
        timeout=30,
    )
    if not init_resp.ok:
        raise RuntimeError(f"YouTube upload init failed ({init_resp.status_code}): {init_resp.text[:400]}")

    upload_url = init_resp.headers.get("Location")
    if not upload_url:
        raise RuntimeError("YouTube resumable upload response missing Location header.")

    with open(vpath, "rb") as vf:
        put_resp = requests.put(
            upload_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Length": str(file_size),
                "Content-Type": "video/mp4",
            },
            data=vf,
            timeout=300,
        )
    if not put_resp.ok:
        raise RuntimeError(f"YouTube upload PUT failed ({put_resp.status_code}): {put_resp.text[:400]}")

    result = put_resp.json()
    video_id = result["id"]

    # Best-effort custom poster thumbnail upload (channel must have custom thumbnails enabled)
    if thumbnail_path and Path(thumbnail_path).exists():
        tpath = Path(thumbnail_path)
        mime = "image/png" if tpath.suffix.lower() == ".png" else "image/jpeg"
        try:
            with open(tpath, "rb") as tf:
                t_resp = requests.post(
                    f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}&uploadType=media",
                    headers={"Authorization": f"Bearer {access_token}", "Content-Type": mime},
                    data=tf,
                    timeout=60,
                )
            if t_resp.ok:
                get_logger("youtube_uploader").info("Set custom thumbnail for %s from %s", video_id, tpath.name)
            else:
                get_logger("youtube_uploader").warning("YouTube thumbnail set skipped (%s): %s", t_resp.status_code, t_resp.text[:200])
        except Exception as exc:
            get_logger("youtube_uploader").warning("YouTube thumbnail set failed: %s", exc)

    out: dict[str, str] = {
        "video_id": video_id,
        "url": f"https://www.youtube.com/shorts/{video_id}",
    }
    if publish_at:
        out["scheduled_at"] = publish_at
    log_event(
        "youtube.upload",
        status="ok",
        details={"video_id": video_id, "url": out["url"], "privacy": status_obj["privacyStatus"], "publish_at": publish_at},
    )
    get_logger("youtube_uploader").info(
        "Uploaded Short: %s (%s%s)",
        out["url"],
        status_obj["privacyStatus"],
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
