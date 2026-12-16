"""N-way channel-lock & credential isolation validator.

Validates YouTube OAuth, Meta Graph API, and channel environment isolation across
all registered channels in `ChannelRegistry`. Never prints or exposes secret values.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import requests

from core.config import REPO_ROOT, ChannelConfig
from core.shared.cloudinary_client import parse_cloudinary_url, probe_meta_fb, probe_meta_ig
from core.shared.youtube_core import (
    YT_API_BASE,
    load_client_config,
    refresh_access_token,
    token_has_analytics_scope,
    token_has_comment_scope,
)

AUDITED_KEYS: tuple[str, ...] = (
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "YOUTUBE_CHANNEL_ID",
    "YOUTUBE_CLIENT_SECRETS_FILE",
    "YOUTUBE_TOKEN_FILE",
    "IG_USER_ID",
    "FB_PAGE_ID",
    "META_ACCESS_TOKEN",
    "CLOUDINARY_URL",
    "SUPABASE_URL",
    "SUPABASE_PUBLISHABLE_KEY",
    "SUPABASE_SECRET_KEY",
    "SUPABASE_ADMIN_EMAIL",
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "PEXELS_API_KEY",
    "PIXABAY_API_KEY",
    "HF_TOKEN",
)

COLLISION_KEYS: tuple[str, ...] = (
    "GROQ_API_KEY",
    "GEMINI_API_KEY",
    "YOUTUBE_CHANNEL_ID",
    "IG_USER_ID",
    "FB_PAGE_ID",
    "META_ACCESS_TOKEN",
    "CLOUDINARY_URL",
    "SUPABASE_URL",
    "SUPABASE_PUBLISHABLE_KEY",
    "SUPABASE_SECRET_KEY",
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "PEXELS_API_KEY",
    "PIXABAY_API_KEY",
    "HF_TOKEN",
)

SECRET_KEY_NAMES: frozenset[str] = frozenset(
    {
        "GROQ_API_KEY",
        "GEMINI_API_KEY",
        "META_ACCESS_TOKEN",
        "CLOUDINARY_URL",
        "SUPABASE_SECRET_KEY",
        "SUPABASE_ADMIN_PASSWORD",
        "CLOUDFLARE_API_TOKEN",
        "PEXELS_API_KEY",
        "PIXABAY_API_KEY",
        "HF_TOKEN",
    }
)


class ChannelLockValidator:
    """Enforces N-way credential isolation and live channel locks across channels."""

    def __init__(
        self,
        cfg: ChannelConfig,
        registry: list[ChannelConfig] | None = None,
        *,
        repo_root: Path = REPO_ROOT,
    ) -> None:
        self.cfg = cfg
        self.registry = list(registry) if registry is not None else [cfg]
        self.repo_root = Path(repo_root)

    def _other_channels(self) -> list[ChannelConfig]:
        return [other for other in self.registry if other.slug != self.cfg.slug]

    def _channel_value(self, ch: ChannelConfig, key: str) -> str:
        if key == "YOUTUBE_CHANNEL_ID":
            return ch.resolved_youtube_channel_id
        return ch.setting(key, "")

    def check_env_collisions(self) -> dict[str, Any]:
        """Audit channel env presence and detect N-way key/ID collisions across `registry`."""
        status: dict[str, str] = {}
        for key in AUDITED_KEYS:
            val = self._channel_value(self.cfg, key)
            if not val:
                status[key] = "unset"
            elif key in SECRET_KEY_NAMES:
                status[key] = f"set (len={len(val)})"
            else:
                status[key] = val

        collisions: list[str] = []
        my_secrets = self.cfg.resolve_youtube_secrets_path(self.repo_root)
        my_token = self.cfg.resolve_youtube_token_path(self.repo_root)

        for other in self._other_channels():
            for key in COLLISION_KEYS:
                my_val = self._channel_value(self.cfg, key)
                other_val = self._channel_value(other, key)
                if my_val and other_val and my_val == other_val:
                    collisions.append(f"{key} collides with channel '{other.slug}'")

            if my_secrets == other.resolve_youtube_secrets_path(self.repo_root):
                collisions.append(
                    f"YOUTUBE_CLIENT_SECRETS_FILE collides with channel '{other.slug}'"
                )
            if my_token == other.resolve_youtube_token_path(self.repo_root):
                collisions.append(
                    f"YOUTUBE_TOKEN_FILE collides with channel '{other.slug}'"
                )

        return {
            "channel": self.cfg.slug,
            "display_name": self.cfg.display_name,
            "vars": status,
            "isolation_collisions": collisions,
            "isolated": len(collisions) == 0,
        }

    def verify_youtube_lock(self, verify_live: bool = False) -> dict[str, Any]:
        """Validate YouTube OAuth files and enforce N-way channel isolation."""
        expected_channel_id = self.cfg.resolved_youtube_channel_id
        require_channel_id = bool(
            self.cfg.extra.get("require_youtube_channel_id", bool(self.cfg.env_prefix))
        )
        secrets_path = self.cfg.resolve_youtube_secrets_path(self.repo_root)
        token_path = self.cfg.resolve_youtube_token_path(self.repo_root)

        report: dict[str, Any] = {
            "channel": self.cfg.slug,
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
            "has_analytics_scope": False,
            "live_checked": False,
            "actual_channel_id": None,
            "actual_channel_title": None,
            "channel_verified": False,
            "collision_blocked": False,
            "ready_to_upload": False,
            "errors": [],
        }

        for other in self._other_channels():
            if secrets_path == other.resolve_youtube_secrets_path(self.repo_root):
                report["collision_blocked"] = True
                report["errors"].append(
                    f"BLOCKED: YOUTUBE_CLIENT_SECRETS_FILE collides with '{other.slug}'."
                )
            if token_path == other.resolve_youtube_token_path(self.repo_root):
                report["collision_blocked"] = True
                report["errors"].append(
                    f"BLOCKED: YOUTUBE_TOKEN_FILE collides with '{other.slug}'."
                )
            other_cid = other.resolved_youtube_channel_id
            if expected_channel_id and other_cid and expected_channel_id == other_cid:
                report["collision_blocked"] = True
                report["errors"].append(
                    f"BLOCKED: YOUTUBE_CHANNEL_ID matches channel '{other.slug}'."
                )

        if require_channel_id and not expected_channel_id:
            report["errors"].append(
                f"Missing YOUTUBE_CHANNEL_ID for channel '{self.cfg.slug}'."
            )

        if not secrets_path.exists():
            report["errors"].append(f"Missing YouTube client secrets file: {secrets_path}")
        else:
            try:
                ctype, _ = load_client_config(secrets_path)
                report["secrets_valid"] = True
                report["client_type"] = ctype
            except Exception as exc:
                report["errors"].append(f"Invalid YouTube client secrets: {exc}")

        if not token_path.exists():
            report["errors"].append(f"Missing YouTube OAuth token file: {token_path}")
        else:
            try:
                tok = json.loads(token_path.read_text(encoding="utf-8"))
                has_refresh = bool(tok.get("refresh_token"))
                has_access = bool(tok.get("access_token") or tok.get("token"))
                report["has_refresh_token"] = has_refresh
                report["has_playlist_scope"] = token_has_comment_scope(token_path)
                report["has_analytics_scope"] = token_has_analytics_scope(token_path)
                report["token_valid"] = has_refresh or has_access
                if not report["token_valid"]:
                    report["errors"].append(
                        "YouTube token JSON has neither refresh_token nor access_token."
                    )
            except Exception as exc:
                report["errors"].append(f"Invalid YouTube token JSON: {exc}")

        if (
            verify_live
            and report["secrets_valid"]
            and report["token_valid"]
            and not report["collision_blocked"]
        ):
            try:
                _, client_cfg = load_client_config(secrets_path)
                access_token = refresh_access_token(client_cfg, token_path)
                resp = requests.get(
                    f"{YT_API_BASE}/channels",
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
                        report["errors"].append(
                            "YouTube channels.list?mine=true returned 0 channels for token."
                        )
                    else:
                        ch = items[0]
                        actual_id = str(ch.get("id", "")).strip()
                        actual_title = str(ch.get("snippet", {}).get("title", "")).strip()
                        report["actual_channel_id"] = actual_id
                        report["actual_channel_title"] = actual_title

                        collided_other = False
                        for other in self._other_channels():
                            other_cid = other.resolved_youtube_channel_id
                            if other_cid and actual_id == other_cid:
                                report["collision_blocked"] = True
                                report["errors"].append(
                                    f"BLOCKED: Authenticated token belongs to '{other.slug}' ({actual_id})."
                                )
                                collided_other = True
                            elif actual_title and actual_title.lower() == other.display_name.lower():
                                report["collision_blocked"] = True
                                report["errors"].append(
                                    f"BLOCKED: Authenticated channel title '{actual_title}' belongs to '{other.slug}'."
                                )
                                collided_other = True

                        if not collided_other:
                            if expected_channel_id and actual_id != expected_channel_id:
                                report["collision_blocked"] = True
                                report["errors"].append(
                                    f"BLOCKED: Token channel ({actual_id} '{actual_title}') != expected ({expected_channel_id})."
                                )
                            elif not expected_channel_id and require_channel_id:
                                report["errors"].append(
                                    f"Cannot verify channel lock: YOUTUBE_CHANNEL_ID unset (token channel is {actual_id})."
                                )
                            else:
                                report["channel_verified"] = bool(actual_id)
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
                and (bool(expected_channel_id) or not require_channel_id)
                and not report["collision_blocked"]
                and not report["errors"]
            )
        return report

    def verify_meta_lock(self, verify_live: bool = False) -> dict[str, Any]:
        """Validate Meta (Instagram + Facebook) & Cloudinary isolation without leaking secrets."""
        ig_user_id = self.cfg.setting("IG_USER_ID", "")
        fb_page_id = self.cfg.setting("FB_PAGE_ID", "")
        meta_token = self.cfg.setting("META_ACCESS_TOKEN", "")
        cloudinary_url = self.cfg.setting("CLOUDINARY_URL", "")
        public_base = self.cfg.setting("PUBLIC_MEDIA_BASE_URL", "")

        errors: list[str] = []
        ig_errors: list[str] = []
        fb_errors: list[str] = []
        collision_blocked = False

        for other in self._other_channels():
            if ig_user_id and ig_user_id == other.setting("IG_USER_ID", ""):
                collision_blocked = True
                msg = f"BLOCKED: IG_USER_ID matches channel '{other.slug}'."
                errors.append(msg)
                ig_errors.append(msg)
            if fb_page_id and fb_page_id == other.setting("FB_PAGE_ID", ""):
                collision_blocked = True
                msg = f"BLOCKED: FB_PAGE_ID matches channel '{other.slug}'."
                errors.append(msg)
                fb_errors.append(msg)
            if meta_token and meta_token == other.setting("META_ACCESS_TOKEN", ""):
                collision_blocked = True
                msg = f"BLOCKED: META_ACCESS_TOKEN matches channel '{other.slug}'."
                errors.append(msg)
                ig_errors.append(msg)
                fb_errors.append(msg)
            if cloudinary_url and cloudinary_url == other.setting("CLOUDINARY_URL", ""):
                collision_blocked = True
                msg = f"BLOCKED: CLOUDINARY_URL matches channel '{other.slug}'."
                errors.append(msg)
                ig_errors.append(msg)

        cloudinary_valid = False
        if cloudinary_url:
            try:
                parse_cloudinary_url(cloudinary_url)
                cloudinary_valid = True
            except Exception as exc:
                msg = str(exc)
                errors.append(msg)
                ig_errors.append(msg)

        hosting_mode = (
            "cloudinary"
            if cloudinary_valid
            else ("public_base_url" if public_base else "none")
        )

        if not meta_token:
            msg = "Missing META_ACCESS_TOKEN"
            errors.append(msg)
            ig_errors.append(msg)
            fb_errors.append(msg)
        if not ig_user_id:
            msg = "Missing IG_USER_ID"
            errors.append(msg)
            ig_errors.append(msg)
        if hosting_mode == "none":
            msg = "Missing CLOUDINARY_URL or PUBLIC_MEDIA_BASE_URL"
            errors.append(msg)
            ig_errors.append(msg)
        if not fb_page_id:
            msg = "Missing FB_PAGE_ID"
            errors.append(msg)
            fb_errors.append(msg)

        ig_username: str | None = None
        fb_page_name: str | None = None
        has_page_token = False
        has_pages_manage_posts = False
        ig_live_ok = True
        fb_live_ok = True

        if verify_live and meta_token and not collision_blocked:
            if ig_user_id and hosting_mode != "none":
                ig_data, ig_err = probe_meta_ig(ig_user_id, meta_token, timeout=20)
                if ig_err:
                    ig_live_ok = False
                    errors.append(ig_err)
                    ig_errors.append(ig_err)
                else:
                    ig_username = ig_data.get("username")

            if fb_page_id:
                fb_probe = probe_meta_fb(
                    fb_page_id,
                    meta_token,
                    check_permissions=True,
                    timeout=20,
                )
                fb_page_name = fb_probe["page_name"]
                has_page_token = bool(fb_probe["has_page_access_token"])
                has_pages_manage_posts = bool(fb_probe["has_pages_manage_posts"])
                if fb_probe["errors"]:
                    fb_live_ok = False
                    errors.extend(fb_probe["errors"])
                    fb_errors.extend(fb_probe["errors"])

        ig_ready = bool(
            ig_user_id
            and meta_token
            and hosting_mode != "none"
            and not collision_blocked
            and ig_live_ok
            and not ig_errors
        )
        fb_ready = bool(
            fb_page_id
            and meta_token
            and not collision_blocked
            and (not verify_live or (has_page_token and has_pages_manage_posts and fb_live_ok))
            and not fb_errors
        )

        return {
            "channel": self.cfg.slug,
            "has_ig_user_id": bool(ig_user_id),
            "has_fb_page_id": bool(fb_page_id),
            "fb_page_id": fb_page_id or None,
            "has_meta_access_token": bool(meta_token),
            "has_cloudinary": cloudinary_valid,
            "has_public_media_base_url": bool(public_base),
            "hosting_mode": hosting_mode,
            "ig_username": ig_username,
            "fb_page_name": fb_page_name,
            "has_page_access_token": has_page_token,
            "has_pages_manage_posts": has_pages_manage_posts,
            "collision_blocked": collision_blocked,
            "ig_ready": ig_ready,
            "fb_ready": fb_ready,
            "ready_to_upload": ig_ready,
            "errors": errors,
            "ig_errors": ig_errors,
            "fb_errors": fb_errors,
        }

    def run_auth_check(self, verify_live: bool = True) -> dict[str, Any]:
        """Run complete N-way env isolation + YouTube + Meta validation."""
        env_rep = self.check_env_collisions()
        yt_rep = self.verify_youtube_lock(verify_live=verify_live)
        meta_rep = self.verify_meta_lock(verify_live=verify_live)
        collision_detected = bool(
            not env_rep["isolated"]
            or yt_rep["collision_blocked"]
            or meta_rep["collision_blocked"]
        )
        ig_needed = self.cfg.has_target("ig")
        fb_needed = self.cfg.has_target("fb") and self.cfg.fb_upload_mode not in {"off", "disabled", "ig_crosspost"}
        meta_ready = bool(
            (not ig_needed or meta_rep.get("ig_ready"))
            and (not fb_needed or meta_rep.get("fb_ready"))
        )
        yt_needed = self.cfg.has_target("yt")
        yt_ready = (not yt_needed) or bool(yt_rep["ready_to_upload"])
        return {
            "channel": self.cfg.slug,
            "display_name": self.cfg.display_name,
            "credentials_dir": str(self.cfg.paths.credentials_dir),
            "env": env_rep,
            "youtube": yt_rep,
            "meta": meta_rep,
            "meta_ready": meta_ready,
            "collision_detected": collision_detected,
            "ready_for_live_upload": bool(yt_ready and meta_ready and not collision_detected),
        }


__all__ = [
    "AUDITED_KEYS",
    "COLLISION_KEYS",
    "ChannelLockValidator",
    "SECRET_KEY_NAMES",
]
