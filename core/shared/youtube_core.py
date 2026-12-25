"""Shared YouTube Data API v3 OAuth, upload, comment, and playlist helpers.

Strictly credential-isolated: callers pass explicit `secrets_path`, `token_path`,
and `access_token` arguments. Never reads `.env` or `os.environ`.
"""

from __future__ import annotations

import datetime as dt
import hmac
import html
import http.server
import json
import re
import secrets
import threading
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import requests

from core.shared.util import atomic_write_json, parse_iso_dt

_TOKEN_FILE_LOCK = threading.Lock()

YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_PLAYLIST_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
YOUTUBE_ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
YOUTUBE_SCOPES = f"{YOUTUBE_UPLOAD_SCOPE} {YOUTUBE_PLAYLIST_SCOPE} {YOUTUBE_ANALYTICS_SCOPE}"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YT_API_BASE = "https://www.googleapis.com/youtube/v3"
YOUTUBE_RESUMABLE_UPLOAD_URL = (
    "https://www.googleapis.com/upload/youtube/v3/videos"
    "?uploadType=resumable&part=snippet,status"
)
YOUTUBE_COMMENT_THREADS_URL = f"{YT_API_BASE}/commentThreads?part=snippet"


YT_TITLE_MAX_CHARS = 100
YT_TAGS_MAX_TOTAL_CHARS = 500
YT_TAG_MAX_CHARS = 100
YT_DESCRIPTION_MAX_BYTES = 5000


def clip_title(title: str, max_chars: int = YT_TITLE_MAX_CHARS) -> str:
    """Clip a YouTube title to `max_chars` at a word boundary (also drops `<`/`>`, which YouTube rejects)."""
    text = re.sub(r"[<>]", "", " ".join(str(title or "").split()))
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    if text[max_chars] != " ":
        sp = cut.rfind(" ")
        # Only snap back to a word boundary when it does not discard most of the title.
        if sp >= max_chars // 2:
            cut = cut[:sp]
    return cut.rstrip(" ,;:-\u2013\u2014")


def clip_tags(tags: list[str] | None, max_total: int = YT_TAGS_MAX_TOTAL_CHARS) -> list[str]:
    """Dedupe tags and keep as many as fit YouTube's ~500-char total (quotes for spaced tags + commas)."""
    out: list[str] = []
    seen: set[str] = set()
    total = 0
    for raw in tags or []:
        tag = re.sub(r"[<>,]", "", str(raw or "").strip().lstrip("#"))[:YT_TAG_MAX_CHARS].strip()
        key = tag.lower()
        if not tag or key in seen:
            continue
        cost = len(tag) + (2 if " " in tag else 0) + (1 if out else 0)
        if total + cost > max_total:
            continue
        out.append(tag)
        seen.add(key)
        total += cost
    return out


def clip_description(text: str, max_bytes: int = YT_DESCRIPTION_MAX_BYTES, *, suffix: str = "") -> str:
    """Clip description (+ optional protected `suffix`) to `max_bytes` UTF-8 bytes; drops `<`/`>`."""
    body = re.sub(r"[<>]", "", str(text or "")).rstrip()
    tail = f"\n\n{suffix}" if suffix else ""
    budget = max_bytes - len(tail.encode("utf-8"))
    raw = body.encode("utf-8")
    if len(raw) > budget:
        body = raw[: max(0, budget)].decode("utf-8", errors="ignore")
        nl = body.rfind("\n")
        sp = body.rfind(" ")
        boundary = max(nl, sp)
        if boundary >= len(body) // 2:
            body = body[:boundary]
        body = body.rstrip()
    return f"{body}{tail}"


def pick_redirect_uri(client_type: str, cfg: dict[str, Any]) -> tuple[str, int, str]:
    """Choose loopback `(host, port, path)` compatible with `installed` or `web` OAuth clients."""
    for uri in cfg.get("redirect_uris", []):
        parsed = urllib.parse.urlparse(uri)
        if parsed.hostname in {"localhost", "127.0.0.1"} and parsed.port:
            return parsed.hostname, parsed.port, parsed.path or "/"
    port = 8080 if client_type == "web" else 0
    return "localhost", port, "/"


def load_client_config(secrets_path: Path) -> tuple[str, dict[str, Any]]:
    """Load and validate an OAuth `installed` or `web` client secrets JSON file."""
    data = json.loads(Path(secrets_path).read_text(encoding="utf-8"))
    for key in ("installed", "web"):
        if key in data and isinstance(data[key], dict):
            cfg = data[key]
            for req in ("client_id", "client_secret"):
                if not cfg.get(req):
                    raise ValueError(f"Client secrets '{key}' section missing '{req}'.")
            return key, cfg
    raise ValueError("Client secrets JSON must contain an 'installed' or 'web' object.")


def _extract_token_scopes(tok: Any) -> list[str]:
    """Extract OAuth scope strings from either `scopes` list or space-separated `scope` string."""
    if not isinstance(tok, dict):
        return []
    out: list[str] = []
    raw_scopes = tok.get("scopes")
    if isinstance(raw_scopes, (list, tuple, set)):
        out.extend(str(s).strip() for s in raw_scopes if str(s).strip())
    elif isinstance(raw_scopes, str):
        out.extend(raw_scopes.split())
    raw_scope = tok.get("scope")
    if isinstance(raw_scope, str):
        out.extend(raw_scope.split())
    elif isinstance(raw_scope, (list, tuple, set)):
        out.extend(str(s).strip() for s in raw_scope if str(s).strip())
    return out


def token_has_comment_scope(token_path: Path | str) -> bool:
    """Return True if the saved OAuth token includes `youtube.force-ssl` or full `youtube` scope."""
    if not token_path:
        return False
    try:
        p = Path(token_path)
        if not p.is_file():
            return False
        tok = json.loads(p.read_text(encoding="utf-8"))
        scopes = _extract_token_scopes(tok)
        return any(
            s == YOUTUBE_PLAYLIST_SCOPE
            or s.endswith("/youtube.force-ssl")
            or s == "youtube.force-ssl"
            or s == "https://www.googleapis.com/auth/youtube"
            for s in scopes
        )
    except Exception:
        return False


def token_has_analytics_scope(token_path: Path | str) -> bool:
    """Return True if cached OAuth token JSON includes `YOUTUBE_ANALYTICS_SCOPE` (`yt-analytics.readonly`)."""
    if not token_path:
        return False
    try:
        p = Path(token_path)
        if not p.is_file():
            return False
        tok = json.loads(p.read_text(encoding="utf-8"))
        scopes = _extract_token_scopes(tok)
        return any(
            s == YOUTUBE_ANALYTICS_SCOPE
            or s.endswith("/yt-analytics.readonly")
            or s == "yt-analytics.readonly"
            for s in scopes
        )
    except Exception:
        return False


def authenticate_oauth(
    secrets_path: Path,
    token_path: Path,
    *,
    scopes: str = YOUTUBE_SCOPES,
    open_browser: bool = True,
    prompt: str = "consent",
    success_message: str = "Authorization complete! You may close this window.",
    pre_auth_notice: str | None = None,
) -> Path:
    """Run local loopback OAuth flow and persist tokens to `token_path`."""
    spath = Path(secrets_path)
    tpath = Path(token_path)
    if not spath.exists():
        raise FileNotFoundError(f"Client secrets not found: {spath}")

    client_type, cfg = load_client_config(spath)
    host, port, path = pick_redirect_uri(client_type, cfg)

    auth_result: dict[str, str] = {}
    done_event = threading.Event()
    oauth_state = secrets.token_urlsafe(24)

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if "code" in qs or "error" in qs:
                got_state = (qs.get("state") or [""])[0]
                if not got_state or not hmac.compare_digest(got_state, oauth_state):
                    auth_result["error"] = "invalid_oauth_state"
                    body = "<h2>Authorization failed: invalid OAuth state.</h2>"
                    self.send_response(403)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(body.encode("utf-8"))
                    done_event.set()
                    return
            if "code" in qs:
                auth_result["code"] = qs["code"][0]
                body = f"<h2>{html.escape(success_message)}</h2>"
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
        "scope": scopes,
        "access_type": "offline",
        "prompt": prompt,
        "state": oauth_state,
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
    if pre_auth_notice:
        print(pre_auth_notice)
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
    tok_data["scope"] = tok_data.get("scope") or scopes
    with _TOKEN_FILE_LOCK:
        atomic_write_json(tpath, tok_data, indent=2, ensure_ascii=True)
    print(f"Saved OAuth token to {tpath}")
    return tpath


def refresh_access_token(
    cfg: dict[str, Any],
    token_path: Path,
    *,
    record_refreshed_at: bool = True,
    missing_refresh_msg: str = "No refresh_token found in token JSON; re-run --auth.",
) -> str:
    """Refresh an OAuth access token using `token_path` and persist the updated JSON."""
    tpath = Path(token_path)
    with _TOKEN_FILE_LOCK:
        tok_data = json.loads(tpath.read_text(encoding="utf-8"))
        refresh_tok = tok_data.get("refresh_token")
        if not refresh_tok:
            access_tok = tok_data.get("access_token") or tok_data.get("token")
            if access_tok:
                issued_at = parse_iso_dt(tok_data.get("refreshed_at") or tok_data.get("obtained_at"))
                expires_in = int(tok_data.get("expires_in") or 0)
                if issued_at is not None and expires_in > 0:
                    if dt.datetime.now(dt.timezone.utc) < issued_at + dt.timedelta(seconds=max(0, expires_in - 60)):
                        return str(access_tok)
            raise RuntimeError(missing_refresh_msg)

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
        access_token = str(refreshed["access_token"])
        tok_data["access_token"] = access_token
        if "expires_in" in refreshed:
            tok_data["expires_in"] = refreshed["expires_in"]
        if record_refreshed_at:
            tok_data["refreshed_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        atomic_write_json(tpath, tok_data, indent=2, ensure_ascii=True)
        return access_token


def post_top_comment(
    video_id: str,
    comment_text: str,
    access_token: str,
    *,
    token_path: Path | None = None,
    logger: Any = None,
) -> dict[str, str] | None:
    """Post a top-level creator comment on a video (non-fatal on scope or HTTP errors)."""
    text = (comment_text or "").strip()
    if not video_id or not text:
        return None

    try:
        if token_path is not None and Path(token_path).exists() and not token_has_comment_scope(token_path):
            msg = f"Skipping auto-comment for {video_id}: token lacks youtube.force-ssl scope (re-run --auth)."
            if logger is not None:
                logger.warning(msg)
            else:
                print(f"  [youtube-comment] {msg}")
            return None

        resp = requests.post(
            YOUTUBE_COMMENT_THREADS_URL,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            json={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {
                        "snippet": {"textOriginal": text[:10000]},
                    },
                }
            },
            timeout=20,
        )
        if not resp.ok:
            if logger is not None:
                logger.warning("Auto-comment skipped for %s (HTTP %s): %s", video_id, resp.status_code, resp.text[:200])
            else:
                print(f"  [youtube-comment] Skipped for {video_id} (HTTP {resp.status_code}): {resp.text[:180]}")
            return None

        data = resp.json()
        comment_id = str(
            data.get("snippet", {}).get("topLevelComment", {}).get("id")
            or data.get("id")
            or ""
        )
        return {
            "comment_id": comment_id,
            "comment_url": f"https://www.youtube.com/watch?v={video_id}&lc={comment_id}" if comment_id else "",
        }
    except Exception as exc:
        if logger is not None:
            logger.warning("Auto-comment failed non-fatally for %s: %s", video_id, exc)
        else:
            print(f"  [youtube-comment] Non-fatal error for {video_id}: {exc}")
        return None


def upload_short_video(
    *,
    video_path: Path | str,
    access_token: str,
    title: str,
    description: str,
    tags: list[str] | None = None,
    default_tags: list[str] | None = None,
    category_id: str = "27",
    privacy_status: str = "public",
    publish_at: str | None = None,
    made_for_kids: bool = False,
    thumbnail_path: Path | str | None = None,
    hashtag_suffix: str | None = None,
    default_language: str | None = None,
    default_audio_language: str | None = None,
    is_short: bool = True,
    logger: Any = None,
) -> dict[str, str]:
    """Perform a YouTube Data API v3 resumable upload + optional thumbnail (`is_short=True` -> `/shorts/`, `False` -> `/watch?v=`)."""
    vpath = Path(video_path)
    if not vpath.exists():
        raise FileNotFoundError(f"Video file not found: {vpath}")

    if hashtag_suffix is None:
        effective_suffix = "#Shorts #KidsEducation" if is_short else ""
    else:
        effective_suffix = str(hashtag_suffix)
    if not is_short and effective_suffix.strip().lower() == "#shorts #kidseducation":
        effective_suffix = ""

    clean_title = clip_title(title) or "Untitled"
    if "#shorts" not in description.lower() and effective_suffix:
        description = clip_description(description, suffix=effective_suffix)
    else:
        description = clip_description(description)

    fallback_tags = ["KidsEducation", "Shorts"] if is_short else []
    clean_tags = clip_tags(tags if tags is not None else (default_tags if default_tags is not None else fallback_tags))

    status_obj: dict[str, Any] = {
        "privacyStatus": "private" if publish_at else privacy_status,
        "selfDeclaredMadeForKids": made_for_kids,
    }
    if publish_at:
        status_obj["publishAt"] = publish_at

    snippet: dict[str, Any] = {
        "title": clean_title,
        "description": description,
        "tags": clean_tags,
        "categoryId": category_id,
    }
    if default_language and str(default_language).strip():
        snippet["defaultLanguage"] = str(default_language).strip()
    if default_audio_language and str(default_audio_language).strip():
        snippet["defaultAudioLanguage"] = str(default_audio_language).strip()

    metadata = {
        "snippet": snippet,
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

    video_id = str(put_resp.json()["id"])

    thumbnail_attempted = False
    if thumbnail_path and Path(thumbnail_path).exists():
        thumbnail_attempted = True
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
            if logger is not None:
                if t_resp.ok:
                    logger.info("Set custom thumbnail for %s from %s", video_id, tpath.name)
                else:
                    logger.warning("YouTube thumbnail set skipped (%s): %s", t_resp.status_code, t_resp.text[:200])
        except Exception as exc:
            if logger is not None:
                logger.warning("YouTube thumbnail set failed: %s", exc)

    video_url = (
        f"https://www.youtube.com/shorts/{video_id}"
        if is_short
        else f"https://www.youtube.com/watch?v={video_id}"
    )
    out: dict[str, str] = {
        "video_id": video_id,
        "url": video_url,
        "privacy_status": status_obj["privacyStatus"],
    }
    if thumbnail_attempted:
        # Lets callers charge the 50-unit thumbnails.set call to the quota ledger.
        out["thumbnail_attempted"] = "1"
    if publish_at:
        out["scheduled_at"] = publish_at
    return out


def upload_long_video(
    video_path: Path | str,
    access_token: str,
    title: str,
    description: str,
    *,
    tags: list[str] | None = None,
    default_tags: list[str] | None = None,
    category_id: str = "27",
    privacy_status: str = "public",
    publish_at: str | None = None,
    made_for_kids: bool = False,
    thumbnail_path: Path | str | None = None,
    hashtag_suffix: str = "",
    captions_srt_path: Path | str | None = None,
    captions_language: str = "en",
    captions_name: str = "English",
    default_language: str | None = None,
    default_audio_language: str | None = None,
    logger: Any = None,
) -> dict[str, str]:
    """Perform a YouTube Data API v3 resumable long-form upload (`watch?v=`, no `#Shorts`, optional `.srt` captions)."""
    out = upload_short_video(
        video_path=video_path,
        access_token=access_token,
        title=title,
        description=description,
        tags=tags,
        default_tags=default_tags,
        category_id=category_id,
        privacy_status=privacy_status,
        publish_at=publish_at,
        made_for_kids=made_for_kids,
        thumbnail_path=thumbnail_path,
        hashtag_suffix=hashtag_suffix,
        default_language=default_language,
        default_audio_language=default_audio_language,
        is_short=False,
        logger=logger,
    )
    if captions_srt_path and Path(captions_srt_path).is_file():
        out["captions_attempted"] = "1"
        cap_res = upload_video_caption(
            access_token,
            out["video_id"],
            captions_srt_path,
            language=captions_language,
            name=captions_name,
            logger=logger,
        )
        if cap_res and cap_res.get("caption_id"):
            out["caption_id"] = cap_res["caption_id"]
    return out


def extract_video_id(youtube_url: str | None) -> str | None:
    """Extract a YouTube video ID from a `/shorts/`, `v=`, or `youtu.be/` URL."""
    if not youtube_url:
        return None
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", str(youtube_url))
    return m.group(1) if m else None


def list_recent_uploads(
    access_token: str,
    channel_id: str,
    *,
    max_results: int = 25,
    timeout: int = 20,
) -> list[dict[str, str]]:
    """Return recent uploads (`video_id`, `title`, `published_at`) via the uploads playlist (1 quota unit).

    The uploads playlist id is the channel id with the `UC` prefix swapped for `UU`.
    """
    cid = str(channel_id or "").strip()
    if not access_token or not cid.startswith("UC"):
        return []
    resp = requests.get(
        f"{YT_API_BASE}/playlistItems",
        params={
            "part": "snippet,contentDetails",
            "playlistId": "UU" + cid[2:],
            "maxResults": max(1, min(50, int(max_results))),
        },
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=timeout,
    )
    if not resp.ok:
        raise RuntimeError(f"YouTube playlistItems.list (uploads) failed ({resp.status_code}): {resp.text[:200]}")
    out: list[dict[str, str]] = []
    for item in resp.json().get("items") or []:
        sn = item.get("snippet") or {}
        cd = item.get("contentDetails") or {}
        vid = str(cd.get("videoId") or (sn.get("resourceId") or {}).get("videoId") or "")
        if vid:
            out.append(
                {
                    "video_id": vid,
                    "title": str(sn.get("title") or ""),
                    "published_at": str(cd.get("videoPublishedAt") or sn.get("publishedAt") or ""),
                }
            )
    return out


def list_my_playlists(access_token: str) -> dict[str, str]:
    """Return `{playlist_title: playlist_id}` for the authenticated YouTube channel."""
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


def list_my_playlists_detailed(access_token: str) -> list[dict[str, str]]:
    """Return full playlist metadata dicts (`id`, `title`, `description`, `privacy`, `item_count`, `url`)."""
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


def create_playlist(
    access_token: str,
    title: str,
    description: str,
    privacy: str = "public",
) -> str:
    """Create a YouTube playlist and return its ID."""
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


def list_playlist_videos(access_token: str, playlist_id: str) -> dict[str, dict[str, Any]]:
    """Return `{video_id: {'item_id': ..., 'position': ...}}` for items in a playlist."""
    items_by_vid: dict[str, dict[str, Any]] = {}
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
            sn = item.get("snippet", {})
            vid = sn.get("resourceId", {}).get("videoId")
            if vid:
                items_by_vid[str(vid)] = {"item_id": item["id"], "position": sn.get("position", 0)}
        page_token = data.get("nextPageToken")
        if not page_token:
            break
    return items_by_vid


def add_video_to_playlist(
    access_token: str,
    playlist_id: str,
    video_id: str,
    position: int | None = None,
) -> None:
    """Insert `video_id` into `playlist_id` at an optional 0-based `position`."""
    snippet: dict[str, Any] = {
        "playlistId": playlist_id,
        "resourceId": {"kind": "youtube#video", "videoId": video_id},
    }
    if position is not None:
        snippet["position"] = max(0, int(position))
    resp = requests.post(
        f"{YT_API_BASE}/playlistItems",
        params={"part": "snippet"},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json={"snippet": snippet},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"YouTube playlistItems.insert failed ({resp.status_code}): {resp.text[:300]}")


def upload_video_caption(
    access_token: str,
    video_id: str,
    caption_path: Path | str,
    *,
    language: str = "en",
    name: str = "English",
    is_draft: bool = False,
    timeout: int = 60,
    logger: Any = None,
) -> dict[str, str] | None:
    """Upload a .srt/.vtt subtitle track to a YouTube video (`youtube.force-ssl`)."""
    cpath = Path(caption_path)
    if not video_id or not access_token or not cpath.is_file():
        return None
    snippet_meta = json.dumps(
        {
            "snippet": {
                "videoId": video_id,
                "language": language,
                "name": name,
                "isDraft": bool(is_draft),
            }
        }
    )
    boundary = "yt_shorts_caption_boundary_2026"
    caption_bytes = cpath.read_bytes()
    body = (
        f"--{boundary}\r\n"
        "Content-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{snippet_meta}\r\n"
        f"--{boundary}\r\n"
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + caption_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

    try:
        resp = requests.post(
            "https://www.googleapis.com/upload/youtube/v3/captions",
            params={"part": "snippet", "uploadType": "multipart"},
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
            data=body,
            timeout=timeout,
        )
        if resp.ok:
            cid = str(resp.json().get("id") or "")
            if logger is not None:
                logger.info("Uploaded %s captions (%s) for video %s", language, cid, video_id)
            return {"caption_id": cid, "language": language, "name": name}
        if logger is not None:
            logger.warning("YouTube captions.insert skipped (%s): %s", resp.status_code, resp.text[:220])
    except Exception as exc:
        if logger is not None:
            logger.warning("YouTube captions.insert error: %s", exc)
    return None


def update_video_metadata(
    access_token: str,
    video_id: str,
    *,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    category_id: str | None = None,
    timeout: int = 30,
) -> dict[str, Any]:
    """Update YouTube video snippet metadata (`title`, `description`, `tags`) cleanly."""
    get_resp = requests.get(
        f"{YT_API_BASE}/videos",
        params={"part": "snippet", "id": video_id},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=timeout,
    )
    if not get_resp.ok:
        raise RuntimeError(f"YouTube videos.list failed ({get_resp.status_code}): {get_resp.text[:260]}")
    items = get_resp.json().get("items") or []
    if not items:
        raise RuntimeError(f"YouTube video {video_id} not found for metadata update.")
    snippet = dict(items[0].get("snippet") or {})
    if title:
        snippet["title"] = clip_title(title)
    if description is not None:
        snippet["description"] = clip_description(str(description).strip())
    if tags is not None:
        snippet["tags"] = clip_tags(tags)
    if category_id:
        snippet["categoryId"] = str(category_id)
    put_resp = requests.put(
        f"{YT_API_BASE}/videos",
        params={"part": "snippet"},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json={"id": video_id, "snippet": snippet},
        timeout=timeout,
    )
    if not put_resp.ok:
        raise RuntimeError(f"YouTube videos.update failed ({put_resp.status_code}): {put_resp.text[:260]}")
    return put_resp.json()


def reply_to_yt_comment(
    access_token: str,
    parent_comment_id: str,
    text: str,
    *,
    timeout: int = 20,
) -> dict[str, str] | None:
    """Post a creator reply to an existing YouTube top-level comment (`youtube.force-ssl`)."""
    clean_text = (text or "").strip()[:10000]
    if not access_token or not parent_comment_id or not clean_text:
        return None
    resp = requests.post(
        f"{YT_API_BASE}/comments",
        params={"part": "snippet"},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
        json={"snippet": {"parentId": parent_comment_id, "textOriginal": clean_text}},
        timeout=timeout,
    )
    if resp.ok:
        return {"comment_id": str(resp.json().get("id") or ""), "parent_id": parent_comment_id}
    return None


def list_channel_comment_threads(
    access_token: str,
    channel_id: str,
    *,
    max_results: int = 25,
    timeout: int = 20,
) -> list[dict[str, Any]]:
    """Fetch recent comment threads across an entire YouTube channel (`allThreadsRelatedToChannelId`)."""
    if not access_token or not channel_id:
        return []
    resp = requests.get(
        f"{YT_API_BASE}/commentThreads",
        params={
            "part": "snippet",
            "allThreadsRelatedToChannelId": channel_id,
            "maxResults": max(1, min(100, int(max_results))),
            "order": "time",
        },
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=timeout,
    )
    if not resp.ok:
        return []
    out: list[dict[str, Any]] = []
    for th in resp.json().get("items") or []:
        top = ((th.get("snippet") or {}).get("topLevelComment") or {}).get("snippet") or {}
        top_id = str(((th.get("snippet") or {}).get("topLevelComment") or {}).get("id") or "")
        out.append(
            {
                "thread_id": str(th.get("id") or ""),
                "top_comment_id": top_id,
                "video_id": str((th.get("snippet") or {}).get("videoId") or top.get("videoId") or ""),
                "author": str(top.get("authorDisplayName") or ""),
                "text": str(top.get("textDisplay") or top.get("textOriginal") or "").strip()[:280],
                "likes": int(top.get("likeCount") or 0),
                "total_replies": int((th.get("snippet") or {}).get("totalReplyCount") or 0),
                "published_at": str(top.get("publishedAt") or ""),
            }
        )
    return out
