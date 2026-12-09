"""Channel-lock & credential isolation validator for Zinker.

Delegates N-way credential isolation and live YouTube/Meta channel locks to
`core.auth.ChannelLockValidator` and `core.config.ChannelRegistry`, preserving
all `zinker.uploaders.auth_check` exports and CLI flags.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelConfig, ChannelRegistry, parse_dotenv  # noqa: E402
from core.config import resolve_repo_path as _core_resolve_repo_path  # noqa: E402
from core.shared.youtube_core import load_client_config, refresh_access_token  # noqa: E402
from zinker.config import CREDENTIALS_DIR, ZINKER_ROOT, load_zinker_env  # noqa: E402

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
GRAPH_API_BASE = "https://graph.facebook.com/v21.0"

DEFAULT_ZINKER_SECRETS_REL = "./zinker/credentials/youtube_client_secrets_zinker.json"
DEFAULT_ZINKER_TOKEN_REL = "./zinker/credentials/youtube_token_zinker.json"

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


def _get_zinker_lock() -> tuple[ChannelConfig, ChannelLockValidator]:
    load_zinker_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = next((c for c in registry if c.slug == "zinker"), None) or ChannelRegistry.load(
        "zinker", repo_root=REPO_ROOT
    )
    if all(c.slug != cfg.slug for c in registry):
        registry.append(cfg)
    return cfg, ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)


def resolve_repo_path(raw: str, default_rel: str) -> Path:
    """Resolve a path relative to the repository root."""
    return _core_resolve_repo_path(raw, default_rel, repo_root=REPO_ROOT)


def _read_tiny_genius_env_value(key: str) -> str:
    """Read a Tiny Genius env var solely for collision blocking (never for upload use)."""
    val = os.environ.get(key, "").strip()
    if val:
        return val
    root_env = parse_dotenv(REPO_ROOT / ".env")
    return str(root_env.get(key) or "").strip()


def _load_client_config(secrets_path: Path) -> tuple[str, dict[str, Any]]:
    return load_client_config(secrets_path)


def _refresh_youtube_access_token(cfg: dict[str, Any], token_path: Path) -> str:
    return refresh_access_token(
        cfg,
        token_path,
        record_refreshed_at=False,
        missing_refresh_msg="Zinker YouTube token missing refresh_token; re-run --auth.",
    )


def check_zinker_env_vars() -> dict[str, Any]:
    """Audit ZINKER_* configuration presence and N-way isolation without exposing secrets."""
    cfg, lock = _get_zinker_lock()
    rep = lock.check_env_collisions()
    raw_vars = rep.get("vars") or {}

    mapped_vars: dict[str, str] = {}
    for z_key in ZINKER_ENV_KEYS:
        if z_key == "ZINKER_CHANNEL_NAME":
            val = cfg.setting("CHANNEL_NAME", cfg.display_name) or cfg.display_name
            mapped_vars[z_key] = val
            continue
        base_key = z_key[len("ZINKER_") :] if z_key.startswith("ZINKER_") else z_key
        if base_key in raw_vars:
            mapped_vars[z_key] = raw_vars[base_key]
        else:
            val = cfg.setting(z_key, "")
            if not val:
                mapped_vars[z_key] = "unset"
            elif z_key in SECRET_KEY_NAMES:
                mapped_vars[z_key] = f"set (len={len(val)})"
            else:
                mapped_vars[z_key] = val

    return {
        "channel_name": rep.get("display_name") or cfg.display_name,
        "vars": mapped_vars,
        "isolation_collisions": list(rep.get("isolation_collisions") or []),
        "isolated": bool(rep.get("isolated")),
    }


def verify_youtube_channel_lock(verify_live: bool = False) -> dict[str, Any]:
    """Validate Zinker YouTube OAuth files and enforce N-way channel lock."""
    _, lock = _get_zinker_lock()
    return lock.verify_youtube_lock(verify_live=verify_live)


def verify_instagram_lock(verify_live: bool = False) -> dict[str, Any]:
    """Validate Zinker Instagram Graph API & Cloudinary/URL hosting without leaking secrets."""
    _, lock = _get_zinker_lock()
    rep = lock.verify_meta_lock(verify_live=verify_live)
    return {
        "has_ig_user_id": rep["has_ig_user_id"],
        "has_fb_page_id": rep["has_fb_page_id"],
        "has_meta_access_token": rep["has_meta_access_token"],
        "hosting_mode": rep["hosting_mode"],
        "ig_username": rep["ig_username"],
        "collision_blocked": rep["collision_blocked"],
        "ready_to_upload": rep["ig_ready"],
        "errors": rep["ig_errors"],
    }


def run_auth_check(verify_live: bool = True) -> dict[str, Any]:
    """Run complete Zinker N-way isolation + YouTube + Instagram auth validation."""
    env_rep = check_zinker_env_vars()
    yt_rep = verify_youtube_channel_lock(verify_live=verify_live)
    ig_rep = verify_instagram_lock(verify_live=verify_live)
    return {
        "channel_name": env_rep["channel_name"],
        "zinker_root": str(ZINKER_ROOT),
        "stickman_root": str(ZINKER_ROOT),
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
