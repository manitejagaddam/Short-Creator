"""Channel-lock & credential isolation validator for Zinker.

Strictly reads ZINKER_* settings via `stickman.config.get_zinker_setting` and blocks
any live YouTube or Instagram upload if credentials collide with Tiny Genius or if the
authenticated YouTube channel does not match `ZINKER_YOUTUBE_CHANNEL_ID`.

Never prints API keys, OAuth tokens, refresh tokens, or client secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.config import (  # noqa: E402
    CREDENTIALS_DIR,
    STICKMAN_ROOT,
    get_zinker_setting,
    load_zinker_env,
)

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
GRAPH_API_BASE = "https://graph.facebook.com/v21.0"

DEFAULT_ZINKER_SECRETS_REL = "./stickman/credentials/youtube_client_secrets_zinker.json"
DEFAULT_ZINKER_TOKEN_REL = "./stickman/credentials/youtube_token_zinker.json"

ZINKER_ENV_KEYS = (
    "ZINKER_CHANNEL_NAME",
    "ZINKER_GROQ_API_KEY",
    "ZINKER_GEMINI_API_KEY",
    "ZINKER_YOUTUBE_CHANNEL_ID",
    "ZINKER_YOUTUBE_CLIENT_SECRETS_FILE",
    "ZINKER_YOUTUBE_TOKEN_FILE",
    "ZINKER_IG_USER_ID",
    "ZINKER_FB_PAGE_ID",
    "ZINKER_META_ACCESS_TOKEN",
    "ZINKER_CLOUDINARY_URL",
    "ZINKER_SUPABASE_URL",
    "ZINKER_SUPABASE_PUBLISHABLE_KEY",
    "ZINKER_SUPABASE_SECRET_KEY",
    "ZINKER_SUPABASE_ADMIN_EMAIL",
)

SECRET_KEY_NAMES = {
    "ZINKER_GROQ_API_KEY",
    "ZINKER_GEMINI_API_KEY",
    "ZINKER_META_ACCESS_TOKEN",
    "ZINKER_CLOUDINARY_URL",
    "ZINKER_SUPABASE_SECRET_KEY",
    "ZINKER_SUPABASE_ADMIN_PASSWORD",
}


def resolve_repo_path(raw: str, default_rel: str) -> Path:
    """Resolve a path relative to the repository root (or stickman root if needed)."""
    text = (raw or default_rel).strip() or default_rel
    p = Path(text)
    if p.is_absolute():
        return p
    return (REPO_ROOT / p).resolve()


def _read_tiny_genius_env_value(key: str) -> str:
    """Read a Tiny Genius env var solely for collision blocking (never for upload use)."""
    val = os.environ.get(key, "").strip()
    if val:
        return val
    root_env = REPO_ROOT / ".env"
    if root_env.is_file():
        for raw_line in root_env.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return ""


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


def _refresh_youtube_access_token(cfg: dict[str, Any], token_path: Path) -> str:
    tok_data = json.loads(token_path.read_text(encoding="utf-8"))
    refresh_tok = tok_data.get("refresh_token")
    if not refresh_tok:
        access_tok = tok_data.get("access_token") or tok_data.get("token")
        if access_tok:
            return str(access_tok)
        raise RuntimeError("Zinker YouTube token missing refresh_token; re-run --auth.")

    resp = requests.post(
        cfg.get("token_uri", GOOGLE_TOKEN_URL),
        data={
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "refresh_token": refresh_tok,
            "grant_type": "refresh_token",
        },
        timeout=25,
    )
    if not resp.ok:
        raise RuntimeError(f"Zinker OAuth token refresh failed ({resp.status_code}): {resp.text[:250]}")

    refreshed = resp.json()
    access_token = str(refreshed["access_token"])
    tok_data["access_token"] = access_token
    if "expires_in" in refreshed:
        tok_data["expires_in"] = refreshed["expires_in"]
    token_path.write_text(json.dumps(tok_data, indent=2) + "\n", encoding="utf-8")
    return access_token


def check_zinker_env_vars() -> dict[str, Any]:
    """Audit ZINKER_* configuration presence and isolation without exposing secrets."""
    load_zinker_env()
    status: dict[str, str] = {}
    collisions: list[str] = []

    for key in ZINKER_ENV_KEYS:
        val = get_zinker_setting(key, "")
        if not val:
            status[key] = "unset"
        elif key in SECRET_KEY_NAMES:
            status[key] = f"set (len={len(val)})"
        else:
            status[key] = val

    collision_pairs = (
        ("ZINKER_GROQ_API_KEY", "GROQ_API_KEY"),
        ("ZINKER_GEMINI_API_KEY", "GEMINI_API_KEY"),
        ("ZINKER_YOUTUBE_CHANNEL_ID", "YOUTUBE_CHANNEL_ID"),
        ("ZINKER_YOUTUBE_CHANNEL_ID", "TINY_GENIUS_YOUTUBE_CHANNEL_ID"),
        ("ZINKER_IG_USER_ID", "IG_USER_ID"),
        ("ZINKER_FB_PAGE_ID", "FB_PAGE_ID"),
        ("ZINKER_META_ACCESS_TOKEN", "META_ACCESS_TOKEN"),
        ("ZINKER_CLOUDINARY_URL", "CLOUDINARY_URL"),
        ("ZINKER_SUPABASE_URL", "SUPABASE_URL"),
    )
    for z_key, tg_key in collision_pairs:
        z_val = get_zinker_setting(z_key, "")
        tg_val = _read_tiny_genius_env_value(tg_key)
        if z_val and tg_val and z_val == tg_val:
            collisions.append(f"{z_key} matches Tiny Genius {tg_key}")

    return {
        "channel_name": get_zinker_setting("ZINKER_CHANNEL_NAME", "Zinker") or "Zinker",
        "vars": status,
        "isolation_collisions": collisions,
        "isolated": len(collisions) == 0,
    }


def verify_youtube_channel_lock(verify_live: bool = False) -> dict[str, Any]:
    """Validate Zinker YouTube OAuth files and enforce channel-lock != Tiny Genius."""
    load_zinker_env()

    expected_channel_id = get_zinker_setting("ZINKER_YOUTUBE_CHANNEL_ID", "")
    tg_channel_id = (
        _read_tiny_genius_env_value("TINY_GENIUS_YOUTUBE_CHANNEL_ID")
        or _read_tiny_genius_env_value("YOUTUBE_CHANNEL_ID")
    )
    secrets_raw = get_zinker_setting("ZINKER_YOUTUBE_CLIENT_SECRETS_FILE", DEFAULT_ZINKER_SECRETS_REL)
    token_raw = get_zinker_setting("ZINKER_YOUTUBE_TOKEN_FILE", DEFAULT_ZINKER_TOKEN_REL)
    secrets_path = resolve_repo_path(secrets_raw, DEFAULT_ZINKER_SECRETS_REL)
    token_path = resolve_repo_path(token_raw, DEFAULT_ZINKER_TOKEN_REL)

    tg_secrets = resolve_repo_path(
        _read_tiny_genius_env_value("YOUTUBE_CLIENT_SECRETS_FILE"),
        "./credentials/youtube_client_secrets.json",
    )
    tg_token = resolve_repo_path(
        _read_tiny_genius_env_value("YOUTUBE_TOKEN_FILE"),
        "./credentials/youtube_token.json",
    )

    report: dict[str, Any] = {
        "expected_channel_id": expected_channel_id or None,
        "secrets_file": str(secrets_path),
        "secrets_exists": secrets_path.exists(),
        "secrets_valid": False,
        "client_type": None,
        "token_file": str(token_path),
        "token_exists": token_path.exists(),
        "token_valid": False,
        "has_refresh_token": False,
        "has_playlist_scope": False,
        "live_checked": False,
        "actual_channel_id": None,
        "actual_channel_title": None,
        "channel_verified": False,
        "collision_blocked": False,
        "ready_to_upload": False,
        "errors": [],
    }

    if secrets_path == tg_secrets:
        report["collision_blocked"] = True
        report["errors"].append(
            "BLOCKED: ZINKER_YOUTUBE_CLIENT_SECRETS_FILE points to Tiny Genius client secrets."
        )
    if token_path == tg_token:
        report["collision_blocked"] = True
        report["errors"].append(
            "BLOCKED: ZINKER_YOUTUBE_TOKEN_FILE points to Tiny Genius OAuth token."
        )
    if expected_channel_id and tg_channel_id and expected_channel_id == tg_channel_id:
        report["collision_blocked"] = True
        report["errors"].append(
            "BLOCKED: ZINKER_YOUTUBE_CHANNEL_ID matches Tiny Genius channel ID."
        )

    if not expected_channel_id:
        report["errors"].append("Missing ZINKER_YOUTUBE_CHANNEL_ID (required to lock uploads to Zinker).")

    if not secrets_path.exists():
        report["errors"].append(f"Missing Zinker client secrets file: {secrets_path}")
    else:
        try:
            ctype, _ = _load_client_config(secrets_path)
            report["secrets_valid"] = True
            report["client_type"] = ctype
        except Exception as exc:
            report["errors"].append(f"Invalid Zinker client secrets: {exc}")

    if not token_path.exists():
        report["errors"].append(f"Missing Zinker OAuth token file: {token_path}")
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
                report["errors"].append("Zinker token JSON has neither refresh_token nor access_token.")
        except Exception as exc:
            report["errors"].append(f"Invalid Zinker token JSON: {exc}")

    if verify_live and report["secrets_valid"] and report["token_valid"] and not report["collision_blocked"]:
        try:
            _, cfg = _load_client_config(secrets_path)
            access_token = _refresh_youtube_access_token(cfg, token_path)
            resp = requests.get(
                YOUTUBE_CHANNELS_URL,
                params={"part": "snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=20,
            )
            if not resp.ok:
                report["errors"].append(
                    f"YouTube channels.list?mine=true failed ({resp.status_code}): {resp.text[:250]}"
                )
            else:
                report["live_checked"] = True
                items = resp.json().get("items", [])
                if not items:
                    report["errors"].append("YouTube channels.list?mine=true returned 0 channels for token.")
                else:
                    ch = items[0]
                    actual_id = str(ch.get("id", "")).strip()
                    actual_title = str(ch.get("snippet", {}).get("title", "")).strip()
                    report["actual_channel_id"] = actual_id
                    report["actual_channel_title"] = actual_title

                    if tg_channel_id and actual_id == tg_channel_id:
                        report["collision_blocked"] = True
                        report["errors"].append(
                            f"BLOCKED: Authenticated token belongs to Tiny Genius channel ({actual_id})."
                        )
                    elif actual_title.lower() == "tiny genius":
                        report["collision_blocked"] = True
                        report["errors"].append(
                            "BLOCKED: Authenticated channel title is 'Tiny Genius', not Zinker."
                        )
                    elif not expected_channel_id:
                        report["errors"].append(
                            f"Cannot verify channel lock: ZINKER_YOUTUBE_CHANNEL_ID is unset (token channel is {actual_id} '{actual_title}')."
                        )
                    elif actual_id != expected_channel_id:
                        report["collision_blocked"] = True
                        report["errors"].append(
                            f"BLOCKED: Token channel ({actual_id} '{actual_title}') != ZINKER_YOUTUBE_CHANNEL_ID ({expected_channel_id})."
                        )
                    else:
                        report["channel_verified"] = True
        except Exception as exc:
            report["errors"].append(f"Live YouTube channel check failed: {exc}")

    if verify_live:
        report["ready_to_upload"] = bool(
            report["secrets_valid"]
            and report["has_refresh_token"]
            and report["channel_verified"]
            and not report["collision_blocked"]
            and not report["errors"]
        )
    else:
        report["ready_to_upload"] = bool(
            report["secrets_valid"]
            and report["has_refresh_token"]
            and bool(expected_channel_id)
            and not report["collision_blocked"]
            and not report["errors"]
        )
    return report


def verify_instagram_lock(verify_live: bool = False) -> dict[str, Any]:
    """Validate Zinker Instagram Graph API & Cloudinary/URL hosting without leaking secrets."""
    load_zinker_env()
    ig_user_id = get_zinker_setting("ZINKER_IG_USER_ID", "")
    fb_page_id = get_zinker_setting("ZINKER_FB_PAGE_ID", "")
    meta_token = get_zinker_setting("ZINKER_META_ACCESS_TOKEN", "")
    cloudinary_url = get_zinker_setting("ZINKER_CLOUDINARY_URL", "")
    public_base = get_zinker_setting("ZINKER_PUBLIC_MEDIA_BASE_URL", "")

    tg_ig_id = _read_tiny_genius_env_value("IG_USER_ID")
    tg_fb_id = _read_tiny_genius_env_value("FB_PAGE_ID")

    errors: list[str] = []
    collision_blocked = False
    if ig_user_id and tg_ig_id and ig_user_id == tg_ig_id:
        collision_blocked = True
        errors.append("BLOCKED: ZINKER_IG_USER_ID matches Tiny Genius IG_USER_ID.")
    if fb_page_id and tg_fb_id and fb_page_id == tg_fb_id:
        collision_blocked = True
        errors.append("BLOCKED: ZINKER_FB_PAGE_ID matches Tiny Genius FB_PAGE_ID.")

    if not ig_user_id:
        errors.append("Missing ZINKER_IG_USER_ID")
    if not meta_token:
        errors.append("Missing ZINKER_META_ACCESS_TOKEN")

    hosting_mode = "cloudinary" if cloudinary_url else ("public_base_url" if public_base else "none")
    if hosting_mode == "none":
        errors.append("Missing ZINKER_CLOUDINARY_URL or ZINKER_PUBLIC_MEDIA_BASE_URL")

    ig_username = None
    if verify_live and ig_user_id and meta_token and not collision_blocked:
        try:
            resp = requests.get(
                f"{GRAPH_API_BASE}/{ig_user_id}",
                params={"fields": "id,username", "access_token": meta_token},
                timeout=20,
            )
            if resp.ok:
                ig_username = resp.json().get("username")
            else:
                errors.append(f"IG account lookup failed ({resp.status_code}): {resp.text[:200]}")
        except Exception as exc:
            errors.append(f"IG live check failed: {exc}")

    return {
        "has_ig_user_id": bool(ig_user_id),
        "has_fb_page_id": bool(fb_page_id),
        "has_meta_access_token": bool(meta_token),
        "hosting_mode": hosting_mode,
        "ig_username": ig_username,
        "collision_blocked": collision_blocked,
        "ready_to_upload": bool(
            ig_user_id
            and meta_token
            and hosting_mode != "none"
            and not collision_blocked
            and not errors
        ),
        "errors": errors,
    }


def run_auth_check(verify_live: bool = True) -> dict[str, Any]:
    """Run complete Zinker isolation + YouTube + Instagram auth validation."""
    env_rep = check_zinker_env_vars()
    yt_rep = verify_youtube_channel_lock(verify_live=verify_live)
    ig_rep = verify_instagram_lock(verify_live=verify_live)
    return {
        "channel_name": env_rep["channel_name"],
        "stickman_root": str(STICKMAN_ROOT),
        "credentials_dir": str(CREDENTIALS_DIR),
        "env": env_rep,
        "youtube": yt_rep,
        "instagram": ig_rep,
        "collision_detected": bool(
            not env_rep["isolated"]
            or yt_rep["collision_blocked"]
            or ig_rep["collision_blocked"]
        ),
        "ready_for_live_upload": bool(yt_rep["ready_to_upload"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate Zinker channel-lock & credential isolation.")
    parser.add_argument("--live", action="store_true", help="Verify live channel identity via YouTube/IG APIs")
    args = parser.parse_args()
    report = run_auth_check(verify_live=args.live)
    print(json.dumps(report, indent=2))
    if report["collision_detected"]:
        sys.exit(2)


if __name__ == "__main__":
    main()
