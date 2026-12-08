"""YouTube Data API v3 Shorts uploader & playlist manager for the Zinker channel.

Strictly isolated from Tiny Genius:
  - Uses ZINKER_YOUTUBE_CLIENT_SECRETS_FILE & ZINKER_YOUTUBE_TOKEN_FILE
  - Enforces channel-lock via `auth_check.verify_youtube_channel_lock(verify_live=True)`
    before every upload or playlist mutation.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import http.server
import json
import re
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.config import DATA_DIR, get_zinker_setting, load_zinker_env  # noqa: E402
from stickman.uploaders.auth_check import (  # noqa: E402
    DEFAULT_ZINKER_SECRETS_REL,
    DEFAULT_ZINKER_TOKEN_REL,
    _load_client_config,
    _refresh_youtube_access_token,
    resolve_repo_path,
    verify_youtube_channel_lock,
)

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_PLAYLIST_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
YOUTUBE_SCOPES = f"{YOUTUBE_UPLOAD_SCOPE} {YOUTUBE_PLAYLIST_SCOPE}"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_RESUMABLE_UPLOAD_URL = (
    "https://www.googleapis.com/upload/youtube/v3/videos"
    "?uploadType=resumable&part=snippet,status"
)
YT_API_BASE = "https://www.googleapis.com/youtube/v3"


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


def _pick_redirect_uri(client_type: str, cfg: dict[str, Any]) -> tuple[str, int, str]:
    for uri in cfg.get("redirect_uris", []):
        parsed = urllib.parse.urlparse(uri)
        if parsed.hostname in {"localhost", "127.0.0.1"} and parsed.port:
            return parsed.hostname, parsed.port, parsed.path or "/"
    return "localhost", (8080 if client_type == "web" else 0), "/"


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
                body = "<h2>Zinker YouTube authorization complete! You may close this window.</h2>"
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
        "prompt": "consent select_account",
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
    print("IMPORTANT: In Google's channel selector, pick ONLY the 'Zinker' Brand Channel (NOT Tiny Genius)!")
    print(f"Starting loopback OAuth listener on {redirect_uri}")
    if open_browser:
        webbrowser.open(auth_url)
    print(f"If browser did not open, visit:\n{auth_url}")

    serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
    serve_thread.start()
    try:
        if not done_event.wait(timeout=300):
            raise TimeoutError("Timed out waiting for Zinker OAuth callback after 300s.")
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
    print(f"Saved Zinker OAuth token to {token_path}")
    return token_path


def _assert_channel_lock_and_get_token() -> str:
    lock = verify_youtube_channel_lock(verify_live=True)
    if lock["collision_blocked"] or not lock["channel_verified"] or not lock["ready_to_upload"]:
        raise RuntimeError(
            "YouTube upload blocked by Zinker channel-lock: "
            + ("; ".join(lock["errors"]) or "channel unverified")
        )
    _, cfg = _load_client_config(get_zinker_secrets_path())
    return _refresh_youtube_access_token(cfg, get_zinker_token_path())


def upload_zinker_short(
    video_path: Path | str,
    title: str,
    description: str,
    tags: list[str] | None = None,
    privacy_status: str | None = None,
    publish_at: str | None = None,
    made_for_kids: bool = False,
) -> dict[str, str]:
    """Upload a vertical stickman story MP4 as a Short on the verified Zinker channel."""
    load_zinker_env()
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    access_token = _assert_channel_lock_and_get_token()
    privacy = (privacy_status or get_zinker_setting("ZINKER_YOUTUBE_DEFAULT_PRIVACY", "public") or "public").strip()

    clean_title = title.strip()[:100]
    if "#shorts" not in description.lower():
        description = f"{description.rstrip()}\n\n#Shorts #Zinker #StickmanStories"

    status_obj: dict[str, Any] = {
        "privacyStatus": "private" if publish_at else privacy,
        "selfDeclaredMadeForKids": made_for_kids,
    }
    if publish_at:
        status_obj["publishAt"] = publish_at

    metadata = {
        "snippet": {
            "title": clean_title,
            "description": description,
            "tags": tags or ["Zinker", "StickmanStories", "KidsStories", "Shorts"],
            "categoryId": "24",  # Entertainment / Family Storytime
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
        raise RuntimeError(f"Zinker YouTube init failed ({init_resp.status_code}): {init_resp.text[:400]}")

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
        raise RuntimeError(f"Zinker YouTube PUT failed ({put_resp.status_code}): {put_resp.text[:400]}")

    video_id = str(put_resp.json()["id"])
    out: dict[str, str] = {
        "video_id": video_id,
        "url": f"https://www.youtube.com/shorts/{video_id}",
    }
    if publish_at:
        out["scheduled_at"] = publish_at
    return out


def extract_video_id(youtube_url: str | None) -> str | None:
    if not youtube_url:
        return None
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", str(youtube_url))
    return m.group(1) if m else None


def _list_my_playlists(access_token: str) -> dict[str, str]:
    title_to_id: dict[str, str] = {}
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {"part": "snippet", "mine": "true", "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        resp = requests.get(
            f"{YT_API_BASE}/playlists",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
        if not resp.ok:
            raise RuntimeError(f"YouTube playlists.list failed ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        for item in data.get("items", []):
            title = item.get("snippet", {}).get("title", "").strip()
            if title:
                title_to_id[title] = str(item["id"])
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return title_to_id


def list_zinker_youtube_playlists() -> list[dict[str, str]]:
    """Fetch existing playlists on the verified Zinker YouTube channel."""
    access_token = _assert_channel_lock_and_get_token()
    items: list[dict[str, str]] = []
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {
            "part": "snippet,status,contentDetails",
            "mine": "true",
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token
        resp = requests.get(
            f"{YT_API_BASE}/playlists",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
        if not resp.ok:
            raise RuntimeError(f"YouTube playlists.list failed ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        for item in data.get("items", []):
            sn = item.get("snippet", {})
            st = item.get("status", {})
            cd = item.get("contentDetails", {})
            pid = str(item.get("id") or "")
            if pid:
                items.append(
                    {
                        "id": pid,
                        "title": str(sn.get("title") or "").strip(),
                        "description": str(sn.get("description") or "").strip(),
                        "privacy": str(st.get("privacyStatus") or "public"),
                        "item_count": str(cd.get("itemCount", 0)),
                        "url": f"https://www.youtube.com/playlist?list={pid}",
                    }
                )
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return items


def _create_playlist(access_token: str, title: str, description: str, privacy: str = "public") -> str:
    resp = requests.post(
        f"{YT_API_BASE}/playlists",
        params={"part": "snippet,status"},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json={
            "snippet": {"title": title[:150], "description": description[:5000]},
            "status": {"privacyStatus": privacy},
        },
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"YouTube playlists.insert failed ({resp.status_code}): {resp.text[:300]}")
    return str(resp.json()["id"])


def _list_playlist_video_ids(access_token: str, playlist_id: str) -> set[str]:
    vids: set[str] = set()
    page_token: str | None = None
    while True:
        params: dict[str, Any] = {"part": "snippet", "playlistId": playlist_id, "maxResults": 50}
        if page_token:
            params["pageToken"] = page_token
        resp = requests.get(
            f"{YT_API_BASE}/playlistItems",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
        if not resp.ok:
            raise RuntimeError(f"YouTube playlistItems.list failed ({resp.status_code}): {resp.text[:300]}")
        data = resp.json()
        for item in data.get("items", []):
            vid = item.get("snippet", {}).get("resourceId", {}).get("videoId")
            if vid:
                vids.add(str(vid))
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return vids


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
        ins_resp = requests.post(
            f"{YT_API_BASE}/playlistItems",
            params={"part": "snippet"},
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json={
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {"kind": "youtube#video", "videoId": video_id},
                }
            },
            timeout=20,
        )
        if not ins_resp.ok:
            raise RuntimeError(f"YouTube playlistItems.insert failed ({ins_resp.status_code}): {ins_resp.text[:300]}")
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
