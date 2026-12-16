"""Multi-channel token health, closed-loop analytics, and dynamic slot optimization.

Strictly credential-isolated: reads configuration, secrets, and storage targets
only from injected `ChannelConfig`, `ChannelLockValidator`, `CreativePlugin`, and
`BaseSupabaseStore` instances — never reading `os.environ` directly or hardcoding
per-channel slot/credential dicts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import requests

from core.auth import ChannelLockValidator
from core.config import ChannelConfig, ChannelRegistry
from core.storage import BaseSupabaseStore, ChannelSupabaseStore
from core.plugins.base import CreativePlugin
from core.shared.util import (
    GRAPH_API_BASE,
    IST_TZ,
    SECRET_PATTERNS_WITH_PARAMS as _SECRET_PATTERNS,
    channel_now as _channel_now,
    parse_iso_dt as _parse_iso_dt,
    resolve_plugin_class as _util_resolve_plugin_class,
)
from core.shared.youtube_core import (
    YT_API_BASE,
    load_client_config,
    refresh_access_token,
    token_has_analytics_scope,
    token_has_comment_scope,
)

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_CHANNELS_URL = f"{YT_API_BASE}/channels"
YT_ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
CLOUDFLARE_GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"
CLOUDFLARE_VERIFY_URL = "https://api.cloudflare.com/client/v4/user/tokens/verify"

EST_NEURONS_PER_SCENE = 200
EST_SCENES_PER_EPISODE = 10

US_ET_TZ = dt.timezone(dt.timedelta(hours=-5))
US_PT_TZ = dt.timezone(dt.timedelta(hours=-8))

_CHANNEL_YT_AUTH_COMMANDS: dict[str, str] = {
    "tiny_genius": "python tinygenius/uploaders/youtube_uploader.py --auth",
    "zinker": "python -m zinker.uploaders.youtube_stickman --auth",
}


def _youtube_reauth_command(channel: str | ChannelConfig | None) -> str:
    """Return the exact per-channel `--auth` CLI command for re-granting YouTube OAuth scopes."""
    slug = channel.slug if isinstance(channel, ChannelConfig) else str(channel or "").strip().lower()
    return _CHANNEL_YT_AUTH_COMMANDS.get(
        slug,
        "python tinygenius/uploaders/youtube_uploader.py --auth",
    )

def _load_json_safe(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json_atomic(path: Path, payload: Any) -> None:
    from core.shared.util import atomic_write_json

    atomic_write_json(path, payload, indent=2, ensure_ascii=False)


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Redact explicit secret values and known API token patterns."""
    out = str(text or "")
    for secret in extra_secrets or []:
        s = str(secret or "").strip()
        if len(s) >= 6:
            out = out.replace(s, "[REDACTED]")
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _redact_obj(val: Any, extra_secrets: list[str] | None = None) -> Any:
    if isinstance(val, str):
        return redact_secrets(val, extra_secrets)
    if isinstance(val, dict):
        cleaned: dict[str, Any] = {}
        for k, v in val.items():
            kl = str(k).lower()
            if not isinstance(v, (bool, int, float)) and any(
                s in kl
                for s in ("secret", "access_token", "refresh_token", "password", "api_key", "cloudinary_url")
            ):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = _redact_obj(v, extra_secrets)
        return cleaned
    if isinstance(val, list):
        return [_redact_obj(item, extra_secrets) for item in val]
    return val


def _cfg_secret_values(cfg: ChannelConfig) -> list[str]:
    vals: list[str] = []
    for k, v in cfg.env.items():
        if any(tag in k.upper() for tag in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CLOUDINARY_URL")):
            s = str(v or "").strip()
            if len(s) >= 6:
                vals.append(s)
    return vals


def _iter_recent_jsonl_events(log_paths: list[Path] | None, hours: int = 24) -> list[dict[str, Any]]:
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    events: list[dict[str, Any]] = []
    for path in log_paths or []:
        if not path.is_file():
            continue
        try:
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                ts = _parse_iso_dt(obj.get("timestamp"))
                if ts is None or ts.astimezone(dt.timezone.utc) >= cutoff:
                    events.append(obj)
        except Exception:
            continue
    return events


def probe_meta_token(
    meta_token: str,
    ig_user_id: str = "",
    fb_page_id: str = "",
    app_id: str = "",
    app_secret: str = "",
    expires_at_hint: str = "",
    insights_file: Path | None = None,
    verify_live: bool = True,
    extra_secrets: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check Meta Graph API token validity, permissions, usage headers, and expiry."""
    secrets = list(extra_secrets or []) + [meta_token, app_secret]
    alerts: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "status": "unconfigured",
        "configured": bool(meta_token),
        "token_valid": False,
        "expires_at": None,
        "days_remaining": None,
        "expiry_source": "unknown",
        "ig_connected": None,
        "fb_permissions_ok": None,
        "usage_headers": {},
        "recent_insights_errors": 0,
        "detail": "META_ACCESS_TOKEN not set",
    }
    if not meta_token:
        return report, alerts

    report["status"] = "ok"
    report["token_valid"] = True
    report["detail"] = "Token present (offline check)"

    now_utc = dt.datetime.now(dt.timezone.utc)
    if expires_at_hint:
        hint_dt = _parse_iso_dt(expires_at_hint)
        if hint_dt:
            report["expires_at"] = hint_dt.astimezone(dt.timezone.utc).isoformat()
            report["days_remaining"] = int((hint_dt.astimezone(dt.timezone.utc) - now_utc).total_seconds() // 86400)
            report["expiry_source"] = "env_hint"

    if verify_live:
        dbg_access_token = f"{app_id}|{app_secret}" if (app_id and app_secret) else meta_token
        try:
            dbg = requests.get(
                f"{GRAPH_API_BASE}/debug_token",
                params={"input_token": meta_token, "access_token": dbg_access_token},
                timeout=12,
            )
            if dbg.ok:
                d = dbg.json().get("data") or {}
                is_valid = bool(d.get("is_valid", True))
                report["token_valid"] = is_valid
                exp_epoch = int(d.get("expires_at") or 0)
                if exp_epoch == 0 and is_valid:
                    report["expiry_source"] = "debug_token_never_expires"
                    report["expires_at"] = None
                    report["days_remaining"] = None
                elif exp_epoch > 0:
                    exp_dt = dt.datetime.fromtimestamp(exp_epoch, tz=dt.timezone.utc)
                    report["expires_at"] = exp_dt.isoformat()
                    report["days_remaining"] = int((exp_dt - now_utc).total_seconds() // 86400)
                    report["expiry_source"] = "debug_token"
                if not is_valid:
                    report["status"] = "critical"
                    alerts.append(
                        {
                            "service": "meta",
                            "severity": "critical",
                            "code": "meta_token_invalid",
                            "message": "Meta Graph debug_token reports token is invalid or expired.",
                            "action": "Generate a fresh long-lived Meta Graph token.",
                        }
                    )
        except Exception as exc:
            report["detail"] = redact_secrets(f"debug_token lookup skipped: {exc}", secrets)

        try:
            perm_resp = requests.get(
                f"{GRAPH_API_BASE}/me/permissions",
                params={"access_token": meta_token},
                timeout=12,
            )
            for hdr in ("x-app-usage", "x-business-use-case-usage"):
                raw_hdr = perm_resp.headers.get(hdr)
                if raw_hdr:
                    try:
                        report["usage_headers"][hdr] = json.loads(raw_hdr)
                    except Exception:
                        report["usage_headers"][hdr] = raw_hdr[:120]

            if perm_resp.ok:
                perms = {
                    str(item.get("permission")): str(item.get("status"))
                    for item in (perm_resp.json().get("data") or [])
                    if isinstance(item, dict) and item.get("permission")
                }
                report["granted_permissions"] = sorted(
                    k for k, v in perms.items() if v == "granted"
                )
                if fb_page_id:
                    report["fb_permissions_ok"] = perms.get("pages_manage_posts") == "granted"
                    if not report["fb_permissions_ok"]:
                        report["status"] = "warning"
                        alerts.append(
                            {
                                "service": "meta",
                                "severity": "warning",
                                "code": "meta_missing_pages_manage_posts",
                                "message": "Meta token lacks granted pages_manage_posts permission for FB Reels.",
                                "action": "Re-grant pages_manage_posts in Meta Graph Explorer.",
                            }
                        )
            else:
                err_obj: dict[str, Any] = {}
                try:
                    err_obj = perm_resp.json().get("error") or {}
                except Exception:
                    pass
                code = err_obj.get("code")
                msg = redact_secrets(str(err_obj.get("message") or perm_resp.text[:160]), secrets)
                if code == 190:
                    report["token_valid"] = False
                    report["status"] = "critical"
                    alerts.append(
                        {
                            "service": "meta",
                            "severity": "critical",
                            "code": "meta_token_expired",
                            "message": f"Meta OAuth token invalid/expired (code 190): {msg}",
                            "action": "Refresh long-lived META_ACCESS_TOKEN immediately.",
                        }
                    )
                else:
                    report["status"] = "warning"
                    alerts.append(
                        {
                            "service": "meta",
                            "severity": "warning",
                            "code": "meta_permissions_warning",
                            "message": f"Meta /me/permissions HTTP {perm_resp.status_code}: {msg}",
                            "action": "Check Meta app permissions and token scopes.",
                        }
                    )
        except Exception as exc:
            report["status"] = "warning"
            alerts.append(
                {
                    "service": "meta",
                    "severity": "warning",
                    "code": "meta_probe_network_error",
                    "message": redact_secrets(f"Meta Graph API check error: {exc}", secrets),
                    "action": "Verify connectivity to graph.facebook.com.",
                }
            )

        if ig_user_id:
            try:
                ig_resp = requests.get(
                    f"{GRAPH_API_BASE}/{ig_user_id}",
                    params={"fields": "id,username", "access_token": meta_token},
                    timeout=12,
                )
                report["ig_connected"] = ig_resp.ok
                if not ig_resp.ok:
                    err_msg = redact_secrets(ig_resp.text[:160], secrets)
                    if report["status"] == "ok":
                        report["status"] = "warning"
                    alerts.append(
                        {
                            "service": "meta",
                            "severity": "warning",
                            "code": "meta_ig_lookup_failed",
                            "message": f"IG profile check HTTP {ig_resp.status_code}: {err_msg}",
                            "action": "Verify IG_USER_ID and Instagram Graph permissions.",
                        }
                    )
            except Exception as exc:
                report["ig_connected"] = False
                if report["status"] == "ok":
                    report["status"] = "warning"
                alerts.append(
                    {
                        "service": "meta",
                        "severity": "warning",
                        "code": "meta_ig_network_error",
                        "message": redact_secrets(f"IG profile check error: {exc}", secrets),
                        "action": "Retry Meta Graph check.",
                    }
                )

    app_usage = report["usage_headers"].get("x-app-usage")
    if isinstance(app_usage, dict):
        max_pct = max(
            int(app_usage.get("call_count") or 0),
            int(app_usage.get("total_cputime") or 0),
            int(app_usage.get("total_time") or 0),
        )
        if max_pct >= 85:
            if report["status"] == "ok":
                report["status"] = "warning"
            alerts.append(
                {
                    "service": "meta",
                    "severity": "warning",
                    "code": "meta_rate_limit_high",
                    "message": f"Meta Graph API x-app-usage at {max_pct}%.",
                    "action": "Reduce Graph polling frequency.",
                }
            )

    if insights_file and insights_file.is_file():
        ins = _load_json_safe(insights_file, {})
        m_errs = ins.get("meta_errors") or []
        if isinstance(m_errs, list) and m_errs:
            report["recent_insights_errors"] = len(m_errs)
            if report["status"] == "ok":
                report["status"] = "warning"
            alerts.append(
                {
                    "service": "meta",
                    "severity": "warning",
                    "code": "meta_insights_api_errors",
                    "message": redact_secrets(
                        f"Latest insights sync reported {len(m_errs)} Meta API error(s): {str(m_errs[0])[:120]}",
                        secrets,
                    ),
                    "action": "Verify Meta Insights permissions.",
                }
            )

    days_rem = report.get("days_remaining")
    if isinstance(days_rem, int):
        if days_rem <= 0:
            report["status"] = "critical"
            alerts.append(
                {
                    "service": "meta",
                    "severity": "critical",
                    "code": "meta_token_expired_date",
                    "message": "Meta access token expiry date has passed.",
                    "action": "Rotate META_ACCESS_TOKEN now.",
                }
            )
        elif days_rem <= 14:
            if report["status"] == "ok":
                report["status"] = "warning"
            alerts.append(
                {
                    "service": "meta",
                    "severity": "warning",
                    "code": "meta_token_expiring_soon",
                    "message": f"Meta access token expires in {days_rem} day(s).",
                    "action": "Refresh long-lived Meta token before expiry.",
                }
            )

    if not alerts:
        exp_note = (
            f"expires in {days_rem}d"
            if isinstance(days_rem, int)
            else ("never-expiring" if report["expiry_source"] == "debug_token_never_expires" else "valid")
        )
        report["detail"] = f"Meta token {exp_note}; IG={'ok' if report['ig_connected'] else 'n/a'}, FB_perms={'ok' if report['fb_permissions_ok'] else 'n/a'}"
    else:
        report["detail"] = "; ".join(a["message"] for a in alerts[:2])

    return _redact_obj(report, secrets), _redact_obj(alerts, secrets)


def probe_youtube_oauth(
    secrets_path: Path,
    token_path: Path,
    expected_channel_id: str = "",
    forbidden_channel_ids: list[str] | None = None,
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
    extra_secrets: list[str] | None = None,
    channel_slug: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Verify YouTube OAuth client secrets, refresh_token health, scope, and quota logs."""
    alerts: list[dict[str, Any]] = []
    secrets_to_redact: list[str] = list(extra_secrets or [])
    forbidden_set = {str(cid).strip() for cid in (forbidden_channel_ids or []) if str(cid).strip()}
    resolved_slug = channel_slug or ("zinker" if "zinker" in str(token_path).lower() else "tiny_genius")
    reauth_cmd = _youtube_reauth_command(resolved_slug)
    report: dict[str, Any] = {
        "status": "unconfigured",
        "configured": bool(secrets_path.is_file() and token_path.is_file()),
        "secrets_valid": False,
        "token_valid": False,
        "has_refresh_token": False,
        "has_playlist_scope": False,
        "has_analytics_scope": False,
        "yt_analytics_scope_ok": False,
        "refresh_ok": None,
        "channel_id": None,
        "channel_title": None,
        "recent_quota_errors_24h": 0,
        "detail": "",
    }

    cfg: dict[str, Any] = {}
    if not secrets_path.is_file():
        report["status"] = "critical"
        alerts.append(
            {
                "service": "youtube",
                "severity": "critical",
                "code": "youtube_secrets_missing",
                "message": f"Missing YouTube client secrets file: {secrets_path.name}",
                "action": "Restore YouTube OAuth client secrets JSON.",
            }
        )
    else:
        try:
            _, cfg = load_client_config(secrets_path)
            if cfg.get("client_secret"):
                secrets_to_redact.append(str(cfg["client_secret"]))
            report["secrets_valid"] = True
        except Exception as exc:
            report["status"] = "critical"
            alerts.append(
                {
                    "service": "youtube",
                    "severity": "critical",
                    "code": "youtube_secrets_invalid",
                    "message": redact_secrets(f"Invalid YouTube client secrets JSON: {exc}", secrets_to_redact),
                    "action": "Verify YouTube OAuth client secrets structure.",
                }
            )

    tok_data: dict[str, Any] = {}
    if not token_path.is_file():
        report["status"] = "critical"
        alerts.append(
            {
                "service": "youtube",
                "severity": "critical",
                "code": "youtube_token_missing",
                "message": f"Missing YouTube OAuth token file: {token_path.name}",
                "action": "Run OAuth authorization to generate refresh_token.",
            }
        )
    else:
        try:
            tok_data = json.loads(token_path.read_text(encoding="utf-8"))
            for tk in ("refresh_token", "access_token", "token"):
                if tok_data.get(tk):
                    secrets_to_redact.append(str(tok_data[tk]))
            report["has_refresh_token"] = bool(tok_data.get("refresh_token"))
            report["has_playlist_scope"] = token_has_comment_scope(token_path)
            report["has_analytics_scope"] = token_has_analytics_scope(token_path)
            report["yt_analytics_scope_ok"] = report["has_analytics_scope"]
            report["token_valid"] = bool(report["has_refresh_token"] or tok_data.get("access_token") or tok_data.get("token"))
            if not report["has_refresh_token"]:
                if report["status"] != "critical":
                    report["status"] = "warning"
                alerts.append(
                    {
                        "service": "youtube",
                        "severity": "warning",
                        "code": "youtube_no_refresh_token",
                        "message": "YouTube OAuth token lacks refresh_token; unattended runs may expire.",
                        "action": f"Re-authenticate YouTube OAuth with offline access: `{reauth_cmd}`.",
                    }
                )
            if not report["has_playlist_scope"]:
                if report["status"] != "critical":
                    report["status"] = "warning"
                alerts.append(
                    {
                        "service": "youtube",
                        "severity": "warning",
                        "code": "youtube_missing_playlist_scope",
                        "message": "YouTube OAuth token lacks youtube.force-ssl scope.",
                        "action": f"Re-run YouTube OAuth to grant youtube.force-ssl: `{reauth_cmd}`.",
                    }
                )
            if not report["has_analytics_scope"]:
                if report["status"] != "critical":
                    report["status"] = "warning"
                alerts.append(
                    {
                        "service": "youtube",
                        "severity": "warning",
                        "code": "youtube_missing_analytics_scope",
                        "message": "YouTube OAuth token lacks yt-analytics.readonly scope (averageViewPercentage limited).",
                        "action": f"Re-run YouTube OAuth consent flow to grant yt-analytics.readonly: `{reauth_cmd}`.",
                    }
                )
            ref_exp_sec = int(tok_data.get("refresh_token_expires_in") or 0)
            obtained_dt = _parse_iso_dt(tok_data.get("obtained_at"))
            if ref_exp_sec > 0 and ref_exp_sec <= 604800:
                report["testing_mode_refresh_ttl_sec"] = ref_exp_sec
                days_left: int | None = None
                if obtained_dt is not None:
                    exp_at = obtained_dt.astimezone(dt.timezone.utc) + dt.timedelta(seconds=ref_exp_sec)
                    days_left = max(0, int((exp_at - dt.datetime.now(dt.timezone.utc)).total_seconds() // 86400))
                    report["refresh_token_expires_at"] = exp_at.isoformat()
                    report["refresh_days_remaining"] = days_left
                if report["status"] != "critical":
                    report["status"] = "warning"
                rem_txt = f" (~{days_left}d remaining)" if days_left is not None else ""
                alerts.append(
                    {
                        "service": "youtube",
                        "severity": "warning",
                        "code": "youtube_testing_mode_refresh_expiry",
                        "message": f"YouTube OAuth refresh token has 7-day Testing-mode expiry{rem_txt}.",
                        "action": "Publish GCP OAuth consent screen to Production or re-auth before expiry.",
                    }
                )
        except Exception as exc:
            report["status"] = "critical"
            alerts.append(
                {
                    "service": "youtube",
                    "severity": "critical",
                    "code": "youtube_token_invalid",
                    "message": redact_secrets(f"Invalid YouTube token JSON: {exc}", secrets_to_redact),
                    "action": "Re-run YouTube OAuth.",
                }
            )

    if verify_live and report["secrets_valid"] and report["has_refresh_token"]:
        try:
            r_tok = requests.post(
                cfg.get("token_uri", GOOGLE_TOKEN_URL),
                data={
                    "client_id": cfg["client_id"],
                    "client_secret": cfg["client_secret"],
                    "refresh_token": tok_data["refresh_token"],
                    "grant_type": "refresh_token",
                },
                timeout=15,
            )
            if r_tok.ok:
                refreshed = r_tok.json()
                access_token = str(refreshed.get("access_token") or "")
                if access_token:
                    secrets_to_redact.append(access_token)
                    report["refresh_ok"] = True
                    ch_resp = requests.get(
                        YOUTUBE_CHANNELS_URL,
                        params={"part": "id,snippet", "mine": "true"},
                        headers={"Authorization": f"Bearer {access_token}"},
                        timeout=15,
                    )
                    if ch_resp.ok:
                        items = ch_resp.json().get("items") or []
                        if items:
                            ch = items[0]
                            ch_id = str(ch.get("id") or "")
                            ch_title = str((ch.get("snippet") or {}).get("title") or "")
                            report["channel_id"] = ch_id
                            report["channel_title"] = ch_title
                            if ch_id in forbidden_set:
                                report["status"] = "critical"
                                alerts.append(
                                    {
                                        "service": "youtube",
                                        "severity": "critical",
                                        "code": "youtube_channel_collision",
                                        "message": f"Channel isolation violation: token authenticated to another channel ({ch_id}).",
                                        "action": "Re-authenticate using dedicated channel credentials.",
                                    }
                                )
                            elif expected_channel_id and ch_id != expected_channel_id:
                                report["status"] = "critical"
                                alerts.append(
                                    {
                                        "service": "youtube",
                                        "severity": "critical",
                                        "code": "youtube_channel_mismatch",
                                        "message": f"Authenticated channel {ch_id} != expected {expected_channel_id}.",
                                        "action": "Switch YouTube OAuth token to expected brand channel.",
                                    }
                                )
                    elif ch_resp.status_code in (401, 403):
                        report["status"] = "warning"
                        alerts.append(
                            {
                                "service": "youtube",
                                "severity": "warning",
                                "code": "youtube_channels_lookup_warning",
                                "message": f"YouTube channels.list returned HTTP {ch_resp.status_code}.",
                                "action": "Check YouTube Data API v3 daily quota and scopes.",
                            }
                        )
            else:
                report["refresh_ok"] = False
                report["status"] = "critical"
                err_txt = redact_secrets(r_tok.text[:180], secrets_to_redact)
                alerts.append(
                    {
                        "service": "youtube",
                        "severity": "critical",
                        "code": "youtube_oauth_refresh_failed",
                        "message": f"YouTube OAuth refresh failed (HTTP {r_tok.status_code}): {err_txt}",
                        "action": "Re-authenticate YouTube OAuth and update secrets.",
                    }
                )
        except Exception as exc:
            report["refresh_ok"] = False
            if report["status"] != "critical":
                report["status"] = "warning"
            alerts.append(
                {
                    "service": "youtube",
                    "severity": "warning",
                    "code": "youtube_refresh_network_error",
                    "message": redact_secrets(f"YouTube OAuth probe error: {exc}", secrets_to_redact),
                    "action": "Verify connectivity to oauth2.googleapis.com.",
                }
            )

    events = _iter_recent_jsonl_events(log_paths, hours=24)
    yt_quota_hits = 0
    for ev in events:
        etype = str(ev.get("event_type") or "").lower()
        if "youtube" in etype and str(ev.get("status") or "").lower() == "error":
            err_blob = json.dumps(ev.get("details") or {}, ensure_ascii=False).lower()
            if re.search(r"quota\s*exceeded|youtubesignuprequired|invalid_grant", err_blob):
                yt_quota_hits += 1
    report["recent_quota_errors_24h"] = yt_quota_hits
    if yt_quota_hits > 0:
        if report["status"] != "critical":
            report["status"] = "warning"
        alerts.append(
            {
                "service": "youtube",
                "severity": "warning",
                "code": "youtube_recent_quota_or_auth_errors",
                "message": f"Detected {yt_quota_hits} YouTube quota/auth error(s) in last 24h logs.",
                "action": "Check YouTube Data API v3 daily quota.",
            }
        )

    if not alerts and report["configured"]:
        report["status"] = "ok"
        report["detail"] = (
            f"OAuth refresh={'ok' if report['refresh_ok'] else 'offline_ok'}, "
            f"force-ssl={report['has_playlist_scope']}, "
            f"analytics_scope={report['yt_analytics_scope_ok']}, "
            f"channel={report['channel_id'] or 'verified_offline'}"
        )
    elif alerts:
        report["detail"] = "; ".join(a["message"] for a in alerts[:2])

    return _redact_obj(report, secrets_to_redact), _redact_obj(alerts, secrets_to_redact)


def probe_cloudflare_neurons(
    account_id: str,
    api_token: str,
    image_model: str = "@cf/black-forest-labs/flux-1-schnell",
    daily_limit: int = 10000,
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
    extra_secrets: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check Cloudflare Workers AI 24h free-tier neuron usage & token status."""
    secrets = list(extra_secrets or []) + [api_token]
    alerts: list[dict[str, Any]] = []
    limit = max(1, int(daily_limit or 10000))
    report: dict[str, Any] = {
        "status": "unconfigured",
        "configured": bool(account_id and api_token),
        "image_model": image_model or "@cf/black-forest-labs/flux-1-schnell",
        "daily_neuron_limit": limit,
        "estimated_neurons_24h": 0,
        "live_neurons_24h": None,
        "utilization_pct": 0.0,
        "quota_429_24h": 0,
        "token_verified": None,
        "detail": "Cloudflare AI credentials not set",
    }
    if not (account_id and api_token):
        return report, alerts

    report["status"] = "ok"
    events = _iter_recent_jsonl_events(log_paths, hours=24)
    cf_episodes_24h = 0
    cf_429_24h = 0
    for ev in events:
        blob = json.dumps(ev, ensure_ascii=False).lower()
        etype = str(ev.get("event_type") or "").lower()
        details = ev.get("details") if isinstance(ev.get("details"), dict) else {}
        if "10,000 neurons" in blob or "daily free allocation" in blob or ("cloudflare" in blob and "429" in blob):
            cf_429_24h += 1
        if "visual" in etype and (
            "cloudflare" in str(details.get("visual_provider", "")).lower()
            or "flux" in str(details.get("visual_provider", "")).lower()
        ):
            scenes = int(details.get("scene_count") or EST_SCENES_PER_EPISODE)
            cf_episodes_24h += max(1, scenes) * EST_NEURONS_PER_SCENE

    report["estimated_neurons_24h"] = cf_episodes_24h
    report["quota_429_24h"] = cf_429_24h

    if verify_live:
        try:
            v_resp = requests.get(
                CLOUDFLARE_VERIFY_URL,
                headers={"Authorization": f"Bearer {api_token}"},
                timeout=8,
            )
            if v_resp.ok:
                res_obj = v_resp.json().get("result") or {}
                report["token_verified"] = str(res_obj.get("status") or "").lower() == "active"
            elif v_resp.status_code == 401:
                report["token_verified"] = False
                report["status"] = "critical"
                alerts.append(
                    {
                        "service": "cloudflare",
                        "severity": "critical",
                        "code": "cloudflare_token_invalid",
                        "message": "Cloudflare API token rejected (HTTP 401).",
                        "action": "Rotate CLOUDFLARE_API_TOKEN with Workers AI Run permission.",
                    }
                )
        except Exception:
            pass

        try:
            since_iso = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
            gql_query = (
                "query ($acc: String!, $since: Time!) { "
                "viewer { accounts(filter: {accountTag: $acc}) { "
                "workersAiAdaptiveGroups(limit: 50, filter: {datetime_geq: $since}) { "
                "sum { totalNeurons } } } } }"
            )
            g_resp = requests.post(
                CLOUDFLARE_GRAPHQL_URL,
                headers={"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"},
                json={"query": gql_query, "variables": {"acc": account_id, "since": since_iso}},
                timeout=8,
            )
            if g_resp.ok:
                g_data = g_resp.json()
                if not g_data.get("errors"):
                    accounts = (((g_data.get("data") or {}).get("viewer") or {}).get("accounts")) or []
                    groups = (accounts[0].get("workersAiAdaptiveGroups") if accounts else []) or []
                    report["live_neurons_24h"] = sum(
                        int(((g.get("sum") or {}).get("totalNeurons")) or 0) for g in groups
                    )
        except Exception:
            pass

    neurons_used = report["live_neurons_24h"] if report["live_neurons_24h"] is not None else report["estimated_neurons_24h"]
    util_pct = round((neurons_used / float(limit)) * 100.0, 1)
    report["utilization_pct"] = util_pct

    if cf_429_24h > 0 or util_pct >= 95.0:
        if report["status"] == "ok":
            report["status"] = "warning"
        alerts.append(
            {
                "service": "cloudflare",
                "severity": "warning",
                "code": "cloudflare_neurons_exhausted",
                "message": f"Cloudflare 24h neurons near/at {limit} limit (used={neurons_used}, 429s={cf_429_24h}).",
                "action": "Fallback visual providers will protect renders until UTC reset.",
            }
        )
    elif util_pct >= 75.0:
        if report["status"] == "ok":
            report["status"] = "warning"
        alerts.append(
            {
                "service": "cloudflare",
                "severity": "warning",
                "code": "cloudflare_neurons_high",
                "message": f"Cloudflare 24h neuron usage at {util_pct}% ({neurons_used}/{limit}).",
                "action": "Pace manual force re-renders until daily neuron bucket resets.",
            }
        )

    if not alerts:
        src = "live_graphql" if report["live_neurons_24h"] is not None else "24h_log_estimate"
        report["detail"] = f"{neurons_used}/{limit} neurons ({util_pct}%, {src}), model={report['image_model']}"
    else:
        report["detail"] = "; ".join(a["message"] for a in alerts[:2])

    return _redact_obj(report, secrets), _redact_obj(alerts, secrets)


def probe_gemini_quota(
    api_key: str,
    free_tier_only: bool = True,
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
    extra_secrets: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check Gemini API key validity, free-tier quota 429s, and TTS fallback spikes."""
    secrets = list(extra_secrets or []) + [api_key]
    alerts: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "status": "unconfigured",
        "configured": bool(api_key),
        "free_tier_only": bool(free_tier_only),
        "live_ok": None,
        "quota_429_24h": 0,
        "tts_fallback_24h": 0,
        "detail": "GEMINI_API_KEY not set",
    }
    if not api_key:
        return report, alerts

    report["status"] = "ok"
    events = _iter_recent_jsonl_events(log_paths, hours=24)
    q429 = 0
    tts_fb = 0
    for ev in events:
        blob = json.dumps(ev, ensure_ascii=False).lower()
        etype = str(ev.get("event_type") or "").lower()
        if "gemini" in blob and any(t in blob for t in ("429", "resource_exhausted", "quota exceeded")):
            q429 += 1
        if "tts" in etype and "edge_tts (fallback)" in blob:
            tts_fb += 1
    report["quota_429_24h"] = q429
    report["tts_fallback_24h"] = tts_fb

    if verify_live:
        try:
            resp = requests.get(
                GEMINI_MODELS_URL,
                params={"pageSize": 5},
                headers={"x-goog-api-key": api_key},
                timeout=12,
            )
            if resp.ok:
                report["live_ok"] = True
            elif resp.status_code == 429:
                report["live_ok"] = False
                report["status"] = "warning"
                alerts.append(
                    {
                        "service": "gemini",
                        "severity": "warning",
                        "code": "gemini_quota_429",
                        "message": "Gemini API returned HTTP 429 (free-tier quota/RPM limit).",
                        "action": "Groq LLM + Edge-TTS fallbacks will carry pipeline safely.",
                    }
                )
            else:
                report["live_ok"] = False
                report["status"] = "critical"
                err_msg = redact_secrets(resp.text[:160], secrets)
                alerts.append(
                    {
                        "service": "gemini",
                        "severity": "critical",
                        "code": "gemini_key_error",
                        "message": f"Gemini API check HTTP {resp.status_code}: {err_msg}",
                        "action": "Verify GEMINI_API_KEY in channel .env / secrets.",
                    }
                )
        except Exception as exc:
            report["live_ok"] = False
            report["status"] = "warning"
            alerts.append(
                {
                    "service": "gemini",
                    "severity": "warning",
                    "code": "gemini_network_error",
                    "message": redact_secrets(f"Gemini API check error: {exc}", secrets),
                    "action": "Verify connectivity to generativelanguage.googleapis.com.",
                }
            )

    if q429 > 0:
        if report["status"] == "ok":
            report["status"] = "warning"
        alerts.append(
            {
                "service": "gemini",
                "severity": "warning",
                "code": "gemini_24h_quota_warnings",
                "message": f"Observed {q429} Gemini quota/429 warning(s) in last 24h logs.",
                "action": "Monitor Gemini RPD; Groq + Edge-TTS fallback remains active.",
            }
        )
    elif tts_fb >= 3:
        if report["status"] == "ok":
            report["status"] = "warning"
        alerts.append(
            {
                "service": "gemini",
                "severity": "warning",
                "code": "gemini_tts_fallback_spike",
                "message": f"Gemini TTS fell back to edge-tts {tts_fb} time(s) in last 24h.",
                "action": "Check Gemini TTS RPD quota.",
            }
        )

    if not alerts:
        report["detail"] = f"live={'ok' if report['live_ok'] else 'offline_ok'}, free_tier={free_tier_only}, 24h_429s={q429}, tts_fallbacks={tts_fb}"
    else:
        report["detail"] = "; ".join(a["message"] for a in alerts[:2])

    return _redact_obj(report, secrets), _redact_obj(alerts, secrets)


def build_health_summary(
    channel: str,
    probes: dict[str, Any],
    extra_alerts: list[dict[str, Any]] | None = None,
    probe_alerts: list[dict[str, Any]] | None = None,
    *,
    timezone_name: str = "Asia/Kolkata",
    extra_secrets: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble final non-secret token & quota health summary."""
    all_alerts = list(extra_alerts or []) + list(probe_alerts or [])
    severities = {str(a.get("severity") or "") for a in all_alerts}
    if "critical" in severities:
        overall = "critical"
    elif "warning" in severities:
        overall = "warning"
    else:
        overall = "ok"

    return _redact_obj(
        {
            "channel": channel,
            "checked_at": _channel_now(timezone_name).isoformat(timespec="seconds"),
            "overall_status": overall,
            "alert_count": len(all_alerts),
            "alerts": all_alerts,
            "probes": probes,
        },
        extra_secrets,
    )


class TokenHealthMonitor:
    """Per-channel isolated token expiry & free-tier quota health monitor."""

    def __init__(
        self,
        cfg: ChannelConfig,
        lock: ChannelLockValidator,
        store: BaseSupabaseStore | None = None,
    ) -> None:
        self.cfg = cfg
        self.lock = lock
        self.store = store if store is not None else ChannelSupabaseStore(cfg)

    def _log_paths(self) -> list[Path]:
        logs_dir = self.cfg.paths.logs_dir
        candidates: list[Path] = [
            logs_dir / f"{self.cfg.slug}_events.jsonl",
            logs_dir / "pipeline_events.jsonl",
            logs_dir / "zinker_events.jsonl",
            logs_dir / "zinker_v2_events.jsonl",
        ]
        seen: set[Path] = set()
        unique: list[Path] = []
        for p in candidates:
            if p not in seen:
                seen.add(p)
                unique.append(p)
        return unique

    def _persist(self, report: dict[str, Any]) -> dict[str, bool]:
        persisted = {"local_json": False, "pipeline_log": False, "supabase_runs": False, "supabase_config": False}
        secrets = _cfg_secret_values(self.cfg)
        try:
            _save_json_atomic(self.cfg.paths.token_health_file, report)
            persisted["local_json"] = True
        except Exception:
            pass

        probes = report.get("probes") or {}
        meta_p = probes.get("meta") or {}
        yt_p = probes.get("youtube") or {}
        cf_p = probes.get("cloudflare") or {}
        gem_p = probes.get("gemini") or {}
        summary_payload = _redact_obj(
            {
                "channel": self.cfg.slug,
                "overall_status": report.get("overall_status"),
                "alert_count": report.get("alert_count", 0),
                "alerts": (report.get("alerts") or [])[:8],
                "meta": {
                    "status": meta_p.get("status"),
                    "days_remaining": meta_p.get("days_remaining"),
                    "expires_at": meta_p.get("expires_at"),
                    "message": meta_p.get("detail"),
                },
                "youtube": {
                    "status": yt_p.get("status"),
                    "token_valid": yt_p.get("token_valid"),
                    "has_playlist_scope": yt_p.get("has_playlist_scope"),
                    "has_analytics_scope": bool(yt_p.get("has_analytics_scope")),
                    "yt_analytics_scope_ok": bool(
                        yt_p.get("yt_analytics_scope_ok", yt_p.get("has_analytics_scope"))
                    ),
                    "message": yt_p.get("detail"),
                },
                "cloudflare": {
                    "status": cf_p.get("status"),
                    "neurons_pct": cf_p.get("utilization_pct"),
                    "message": cf_p.get("detail"),
                },
                "gemini": {
                    "status": gem_p.get("status"),
                    "message": gem_p.get("detail"),
                },
                "checked_at": report.get("checked_at"),
            },
            secrets,
        )

        ev_status = "ok" if report.get("overall_status") == "ok" else "warning"
        try:
            self.cfg.paths.logs_dir.mkdir(parents=True, exist_ok=True)
            ev_file = self.cfg.paths.logs_dir / f"{self.cfg.slug}_events.jsonl"
            line = redact_secrets(
                json.dumps(
                    {
                        "timestamp": _channel_now(self.cfg.timezone).isoformat(timespec="seconds"),
                        "channel": self.cfg.slug,
                        "event_type": "token_health.check",
                        "episode_id": None,
                        "slot": None,
                        "status": ev_status,
                        "details": summary_payload,
                    },
                    ensure_ascii=False,
                ),
                secrets,
            )
            with open(ev_file, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            persisted["pipeline_log"] = True
        except Exception:
            pass

        if self.store is not None:
            try:
                if self.store.can_write():
                    persisted["supabase_runs"] = bool(
                        self.store.record_run(
                            "token_health.check",
                            episode_id=None,
                            slot=None,
                            status=ev_status,
                            details=summary_payload,
                        )
                    )
                    persisted["supabase_config"] = bool(
                        self.store.upsert_config({"token_health": summary_payload})
                    )
            except Exception:
                pass

        return persisted

    def check(self, *, verify_live: bool = True, persist: bool = True) -> dict[str, Any]:
        """Run isolated Meta, YouTube, Cloudflare, and Gemini probes for `self.cfg`."""
        secrets = _cfg_secret_values(self.cfg)
        env_rep = self.lock.check_env_collisions()
        extra_alerts: list[dict[str, Any]] = []
        if not env_rep.get("isolated", True):
            for col in env_rep.get("isolation_collisions") or []:
                extra_alerts.append(
                    {
                        "service": "isolation",
                        "severity": "critical",
                        "code": "channel_credential_collision",
                        "message": f"Channel isolation collision: {col}",
                        "action": f"Assign dedicated credentials in {self.cfg.paths.env_file.name}.",
                    }
                )

        forbidden_cids = [
            other.resolved_youtube_channel_id
            for other in self.lock.registry
            if other.slug != self.cfg.slug and other.resolved_youtube_channel_id
        ]
        log_paths = self._log_paths()

        meta_probe, meta_alerts = probe_meta_token(
            meta_token=self.cfg.setting("META_ACCESS_TOKEN", ""),
            ig_user_id=self.cfg.setting("IG_USER_ID", ""),
            fb_page_id=self.cfg.setting("FB_PAGE_ID", ""),
            app_id=self.cfg.setting("META_APP_ID", ""),
            app_secret=self.cfg.setting("META_APP_SECRET", ""),
            expires_at_hint=self.cfg.setting("META_TOKEN_EXPIRES_AT", ""),
            insights_file=self.cfg.paths.insights_history_file,
            verify_live=verify_live,
            extra_secrets=secrets,
        )
        yt_probe, yt_alerts = probe_youtube_oauth(
            secrets_path=self.cfg.resolve_youtube_secrets_path(),
            token_path=self.cfg.resolve_youtube_token_path(),
            expected_channel_id=self.cfg.resolved_youtube_channel_id,
            forbidden_channel_ids=forbidden_cids,
            log_paths=log_paths,
            verify_live=verify_live,
            extra_secrets=secrets,
            channel_slug=self.cfg.slug,
        )
        cf_probe, cf_alerts = probe_cloudflare_neurons(
            account_id=self.cfg.setting("CLOUDFLARE_ACCOUNT_ID", ""),
            api_token=self.cfg.setting("CLOUDFLARE_API_TOKEN", ""),
            image_model=self.cfg.setting("CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell"),
            daily_limit=self.cfg.quotas.cloudflare_neurons_day,
            log_paths=log_paths,
            verify_live=verify_live,
            extra_secrets=secrets,
        )
        free_tier_only = self.cfg.setting("FREE_TIER_ONLY", "true").lower() in {"1", "true", "yes"}
        gem_probe, gem_alerts = probe_gemini_quota(
            api_key=self.cfg.setting("GEMINI_API_KEY", ""),
            free_tier_only=free_tier_only,
            log_paths=log_paths,
            verify_live=verify_live,
            extra_secrets=secrets,
        )

        report = build_health_summary(
            channel=self.cfg.slug,
            probes={
                "meta": meta_probe,
                "youtube": yt_probe,
                "cloudflare": cf_probe,
                "gemini": gem_probe,
            },
            extra_alerts=extra_alerts,
            probe_alerts=meta_alerts + yt_alerts + cf_alerts + gem_alerts,
            timezone_name=self.cfg.timezone,
            extra_secrets=secrets,
        )
        report["isolated"] = bool(env_rep.get("isolated", True))
        report["yt_analytics_scope_ok"] = bool(
            yt_probe.get("yt_analytics_scope_ok", yt_probe.get("has_analytics_scope"))
        )
        if persist:
            report["persisted"] = self._persist(report)
        return report

    run_health_check = check


def _extract_yt_id(url_or_id: str | None) -> str:
    raw = str(url_or_id or "").strip()
    if not raw:
        return ""
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else (raw if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", raw) else "")


def _normalize_title_key(title: str | None) -> str:
    cleaned = re.sub(r"\s*#shorts\b", "", str(title or ""), flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()


def _clamp_avg_view_pct(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = round(float(val), 2)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(999.99, num))


class BaseAnalyticsCollector:
    """Isolated YouTube + Meta analytics collector & plugin classifier."""

    def __init__(
        self,
        cfg: ChannelConfig,
        plugin: CreativePlugin,
        store: BaseSupabaseStore | None = None,
    ) -> None:
        self.cfg = cfg
        self.plugin = plugin
        self.store = store if store is not None else ChannelSupabaseStore(cfg)

    def _fetch_youtube_retention_map(
        self,
        access_token: str,
        video_ids: list[str],
        lookback_days: int = 90,
    ) -> tuple[dict[str, float], str | None]:
        if not video_ids:
            return {}, None
        end_d = _channel_now(self.cfg.timezone).date()
        start_d = end_d - dt.timedelta(days=max(7, lookback_days))
        try:
            resp = requests.get(
                YT_ANALYTICS_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                params={
                    "ids": "channel==MINE",
                    "startDate": start_d.isoformat(),
                    "endDate": end_d.isoformat(),
                    "metrics": "views,likes,comments,averageViewPercentage",
                    "dimensions": "video",
                    "filters": f"video=={','.join(video_ids[:50])}",
                    "maxResults": 50,
                },
                timeout=15,
            )
            if resp.status_code in (401, 403):
                return {}, "yt_analytics_scope_unavailable"
            if not resp.ok:
                return {}, f"yt_analytics_http_{resp.status_code}"

            data = resp.json()
            col_names = [str(c.get("name") or "") for c in (data.get("columnHeaders") or [])]
            if "video" not in col_names or "averageViewPercentage" not in col_names:
                return {}, None
            vid_idx = col_names.index("video")
            ret_idx = col_names.index("averageViewPercentage")
            out: dict[str, float] = {}
            for row in data.get("rows") or []:
                if isinstance(row, list) and len(row) > max(vid_idx, ret_idx):
                    pct = _clamp_avg_view_pct(row[ret_idx])
                    if pct is not None:
                        out[str(row[vid_idx])] = pct
            return out, None
        except Exception as exc:
            return {}, redact_secrets(str(exc), _cfg_secret_values(self.cfg))[:160]

    def collect_youtube_stats(
        self,
        max_videos: int = 30,
        max_comment_videos: int = 12,
        include_yt_analytics: bool = True,
    ) -> dict[str, Any]:
        """Fetch YouTube Shorts stats & comments using `self.cfg` OAuth files."""
        secrets = _cfg_secret_values(self.cfg)
        out: dict[str, Any] = {
            "ok": False,
            "channel": {},
            "videos": [],
            "comments": [],
            "errors": [],
            "notes": [],
            "yt_analytics_scope_ok": False,
        }
        reauth_cmd = _youtube_reauth_command(self.cfg)
        try:
            sec_path = self.cfg.resolve_youtube_secrets_path()
            tok_path = self.cfg.resolve_youtube_token_path()
            if not sec_path.is_file() or not tok_path.is_file():
                out["errors"].append(f"Missing YouTube OAuth credentials for '{self.cfg.slug}'.")
                return out

            cached_scope_ok = token_has_analytics_scope(tok_path)
            out["yt_analytics_scope_ok"] = cached_scope_ok
            _, client_cfg = load_client_config(sec_path)
            token = refresh_access_token(
                client_cfg,
                tok_path,
                record_refreshed_at=not bool(self.cfg.env_prefix),
            )
            headers = {"Authorization": f"Bearer {token}"}

            ch_resp = requests.get(
                f"{YT_API_BASE}/channels",
                headers=headers,
                params={"part": "snippet,statistics,contentDetails", "mine": "true"},
                timeout=20,
            )
            if not ch_resp.ok:
                out["errors"].append(f"YouTube channels.list HTTP {ch_resp.status_code}")
                return out

            items = ch_resp.json().get("items") or []
            if not items:
                out["errors"].append("No YouTube channel found for token.")
                return out

            ch = items[0]
            stats = ch.get("statistics") or {}
            out["channel"] = {
                "id": ch.get("id"),
                "title": (ch.get("snippet") or {}).get("title"),
                "views": int(stats.get("viewCount") or 0),
                "subscribers": int(stats.get("subscriberCount") or 0),
                "videos": int(stats.get("videoCount") or 0),
            }

            uploads_id = ((ch.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
            if not uploads_id:
                out["ok"] = True
                return out

            capped = max(1, min(50, int(max_videos)))
            pi_resp = requests.get(
                f"{YT_API_BASE}/playlistItems",
                headers=headers,
                params={"part": "contentDetails", "playlistId": uploads_id, "maxResults": capped},
                timeout=20,
            )
            if not pi_resp.ok:
                out["errors"].append(f"YouTube playlistItems.list HTTP {pi_resp.status_code}")
                return out

            vid_ids = [
                str(it["contentDetails"]["videoId"])
                for it in (pi_resp.json().get("items") or [])
                if (it.get("contentDetails") or {}).get("videoId")
            ]
            if not vid_ids:
                out["ok"] = True
                return out

            retention_map: dict[str, float] = {}
            if include_yt_analytics:
                retention_map, ret_note = self._fetch_youtube_retention_map(token, vid_ids)
                if ret_note == "yt_analytics_scope_unavailable":
                    out["yt_analytics_scope_ok"] = False
                    out["notes"].append(ret_note)
                    remediation = (
                        f"YouTube Analytics scope (yt-analytics.readonly) unavailable for '{self.cfg.slug}'. "
                        f"Re-run `{reauth_cmd}`."
                    )
                    out["yt_analytics_remediation"] = remediation
                    out["notes"].append(f"remediation: {reauth_cmd}")
                elif ret_note:
                    out["notes"].append(ret_note)
                else:
                    out["yt_analytics_scope_ok"] = True

            v_resp = requests.get(
                f"{YT_API_BASE}/videos",
                headers=headers,
                params={"part": "snippet,statistics", "id": ",".join(vid_ids[:50])},
                timeout=20,
            )
            if not v_resp.ok:
                out["errors"].append(f"YouTube videos.list HTTP {v_resp.status_code}")
                return out

            comment_fetches = 0
            for v in v_resp.json().get("items") or []:
                vid = str(v.get("id") or "")
                sn = v.get("snippet") or {}
                st = v.get("statistics") or {}
                c_cnt = int(st.get("commentCount") or 0)
                out["videos"].append(
                    {
                        "platform": "youtube",
                        "video_id": vid,
                        "url": f"https://www.youtube.com/shorts/{vid}",
                        "title": str(sn.get("title") or "").strip(),
                        "published_at": str(sn.get("publishedAt") or ""),
                        "views": int(st.get("viewCount") or 0),
                        "likes": int(st.get("likeCount") or 0),
                        "comments": c_cnt,
                        "avg_view_percentage": retention_map.get(vid),
                    }
                )
                if c_cnt > 0 and comment_fetches < max_comment_videos:
                    comment_fetches += 1
                    try:
                        ct_resp = requests.get(
                            f"{YT_API_BASE}/commentThreads",
                            headers=headers,
                            params={"part": "snippet", "videoId": vid, "maxResults": 10, "order": "relevance"},
                            timeout=15,
                        )
                        if ct_resp.ok:
                            for thr in ct_resp.json().get("items") or []:
                                top = ((thr.get("snippet") or {}).get("topLevelComment") or {}).get("snippet") or {}
                                txt = str(top.get("textDisplay") or top.get("textOriginal") or "").strip()
                                if txt:
                                    out["comments"].append(
                                        {
                                            "platform": "youtube",
                                            "video_id": vid,
                                            "title": str(sn.get("title") or "").strip(),
                                            "text": re.sub(r"<[^>]+>", " ", txt).strip()[:280],
                                            "likes": int(top.get("likeCount") or 0),
                                        }
                                    )
                    except Exception:
                        pass
            out["ok"] = True
            if not out["yt_analytics_scope_ok"] and "yt_analytics_remediation" not in out:
                out["yt_analytics_remediation"] = (
                    f"YouTube OAuth token lacks yt-analytics.readonly scope for '{self.cfg.slug}'. "
                    f"Re-run `{reauth_cmd}`."
                )
        except Exception as exc:
            out["errors"].append(redact_secrets(str(exc), secrets)[:220])
        return out

    def collect_meta_stats(
        self,
        max_media: int = 20,
        max_comment_media: int = 10,
    ) -> dict[str, Any]:
        """Fetch Instagram Reels & Facebook Page Reels insights using `self.cfg` credentials."""
        secrets = _cfg_secret_values(self.cfg)
        out: dict[str, Any] = {
            "ok": False,
            "ig_ok": False,
            "fb_ok": False,
            "ig_media": [],
            "ig_account_insights": {},
            "fb_videos": [],
            "fb_page_insights": {},
            "comments": [],
            "errors": [],
        }
        ig_id = self.cfg.setting("IG_USER_ID", "")
        fb_id = self.cfg.setting("FB_PAGE_ID", "")
        token = self.cfg.setting("META_ACCESS_TOKEN", "")
        if not token:
            out["errors"].append("Missing META_ACCESS_TOKEN")
            return out

        if ig_id:
            try:
                resp = requests.get(
                    f"{GRAPH_API_BASE}/{ig_id}/media",
                    params={
                        "fields": "id,caption,media_type,like_count,comments_count,timestamp,permalink",
                        "limit": max(1, min(25, int(max_media))),
                        "access_token": token,
                    },
                    timeout=20,
                )
                if resp.ok:
                    acct_metrics: dict[str, Any] = {}
                    for m_name, extra in (
                        ("reach", {"period": "day"}),
                        ("views", {"period": "day", "metric_type": "total_value"}),
                        ("accounts_engaged", {"period": "day", "metric_type": "total_value"}),
                        ("profile_views", {"period": "day", "metric_type": "total_value"}),
                        ("online_followers", {"period": "lifetime"}),
                    ):
                        try:
                            ai_r = requests.get(
                                f"{GRAPH_API_BASE}/{ig_id}/insights",
                                params={"metric": m_name, **extra, "access_token": token},
                                timeout=10,
                            )
                            if ai_r.ok:
                                rows_a = ai_r.json().get("data") or []
                                if rows_a and isinstance(rows_a[0], dict):
                                    row_a = rows_a[0]
                                    if isinstance(row_a.get("total_value"), dict):
                                        acct_metrics[m_name] = row_a["total_value"].get("value", 0)
                                    elif row_a.get("values"):
                                        acct_metrics[m_name] = (row_a["values"][-1] or {}).get("value", 0)
                        except Exception:
                            pass
                    out["ig_account_insights"] = acct_metrics

                    comment_fetches = 0
                    for m in resp.json().get("data") or []:
                        mid = str(m.get("id") or "")
                        reach = views_cnt = shares = saved = total_int = avg_watch_ms = total_watch_ms = 0
                        for metric_set in (
                            "views,reach,shares,saved,total_interactions,ig_reels_avg_watch_time,ig_reels_video_view_total_time",
                            "reach,shares,saved,total_interactions",
                            "reach,shares,saved",
                        ):
                            try:
                                ins_resp = requests.get(
                                    f"{GRAPH_API_BASE}/{mid}/insights",
                                    params={"metric": metric_set, "access_token": token},
                                    timeout=12,
                                )
                                if ins_resp.ok:
                                    for row in ins_resp.json().get("data") or []:
                                        vals = row.get("values") or []
                                        raw_v = (vals[0] or {}).get("value") if vals and isinstance(vals[0], dict) else 0
                                        try:
                                            val = int(float(raw_v or 0))
                                        except (TypeError, ValueError):
                                            val = 0
                                        name = str(row.get("name") or "")
                                        if name == "reach":
                                            reach = val
                                        elif name in {"views", "plays"}:
                                            views_cnt = max(views_cnt, val)
                                        elif name == "shares":
                                            shares = val
                                        elif name == "saved":
                                            saved = val
                                        elif name == "total_interactions":
                                            total_int = val
                                        elif name == "ig_reels_avg_watch_time":
                                            avg_watch_ms = val
                                        elif name == "ig_reels_video_view_total_time":
                                            total_watch_ms = val
                                    break
                            except Exception:
                                continue

                        c_cnt = int(m.get("comments_count") or 0)
                        out["ig_media"].append(
                            {
                                "platform": "instagram",
                                "media_id": mid,
                                "permalink": str(m.get("permalink") or ""),
                                "caption": str(m.get("caption") or "")[:180],
                                "timestamp": str(m.get("timestamp") or ""),
                                "reach": reach,
                                "views": views_cnt,
                                "plays": views_cnt,
                                "likes": int(m.get("like_count") or 0),
                                "comments": c_cnt,
                                "shares": shares,
                                "saved": saved,
                                "total_interactions": total_int,
                                "avg_watch_ms": avg_watch_ms,
                                "total_watch_ms": total_watch_ms,
                            }
                        )
                        if c_cnt > 0 and comment_fetches < max_comment_media:
                            comment_fetches += 1
                            try:
                                c_resp = requests.get(
                                    f"{GRAPH_API_BASE}/{mid}/comments",
                                    params={"fields": "text,like_count,timestamp", "limit": 10, "access_token": token},
                                    timeout=12,
                                )
                                if c_resp.ok:
                                    for c in c_resp.json().get("data") or []:
                                        txt = str(c.get("text") or "").strip()
                                        if txt:
                                            out["comments"].append(
                                                {
                                                    "platform": "instagram",
                                                    "media_id": mid,
                                                    "permalink": str(m.get("permalink") or ""),
                                                    "text": txt[:280],
                                                    "likes": int(c.get("like_count") or 0),
                                                }
                                            )
                            except Exception:
                                pass
                    out["ig_ok"] = True
                else:
                    out["errors"].append(f"IG media HTTP {resp.status_code}: {redact_secrets(resp.text[:220], secrets)}")
            except Exception as exc:
                out["errors"].append(f"IG insights error: {redact_secrets(str(exc), secrets)[:180]}")

        if fb_id:
            try:
                page_tok = token
                pt_resp = requests.get(
                    f"{GRAPH_API_BASE}/{fb_id}",
                    params={"fields": "access_token", "access_token": token},
                    timeout=12,
                )
                if pt_resp.ok and pt_resp.json().get("access_token"):
                    page_tok = str(pt_resp.json()["access_token"])

                fb_resp = requests.get(
                    f"{GRAPH_API_BASE}/{fb_id}/videos",
                    params={
                        "fields": "id,title,description,created_time,views,likes.summary(true),comments.summary(true)",
                        "limit": max(1, min(25, int(max_media))),
                        "access_token": page_tok,
                    },
                    timeout=20,
                )
                if fb_resp.ok:
                    fb_comment_fetches = 0
                    for v in fb_resp.json().get("data") or []:
                        vid_str = str(v.get("id") or "")
                        likes_s = ((v.get("likes") or {}).get("summary") or {}).get("total_count") or 0
                        comm_s = ((v.get("comments") or {}).get("summary") or {}).get("total_count") or 0
                        out["fb_videos"].append(
                            {
                                "platform": "facebook",
                                "video_id": vid_str,
                                "url": f"https://www.facebook.com/reel/{vid_str}",
                                "description": str(v.get("description") or v.get("title") or "")[:160],
                                "created_time": str(v.get("created_time") or ""),
                                "views": int(v.get("views") or 0),
                                "likes": int(likes_s),
                                "comments": int(comm_s),
                            }
                        )
                        if int(comm_s) > 0 and vid_str and fb_comment_fetches < max_comment_media:
                            fb_comment_fetches += 1
                            try:
                                fc_resp = requests.get(
                                    f"{GRAPH_API_BASE}/{vid_str}/comments",
                                    params={"fields": "message,like_count,created_time", "limit": 10, "access_token": page_tok},
                                    timeout=12,
                                )
                                if fc_resp.ok:
                                    for c in fc_resp.json().get("data") or []:
                                        txt = str(c.get("message") or "").strip()
                                        if txt:
                                            out["comments"].append(
                                                {
                                                    "platform": "facebook",
                                                    "video_id": vid_str,
                                                    "url": f"https://www.facebook.com/reel/{vid_str}",
                                                    "text": txt[:280],
                                                    "likes": int(c.get("like_count") or 0),
                                                }
                                            )
                            except Exception:
                                pass

                    try:
                        from core.shared.cloudinary_client import fetch_fb_page_insights

                        fb_ins = fetch_fb_page_insights(fb_id, token, period="days_28")
                        if fb_ins.get("ok"):
                            out["fb_page_insights"] = dict(fb_ins.get("metrics") or {})
                    except Exception:
                        pass
                    out["fb_ok"] = True
                else:
                    out["errors"].append(f"FB videos HTTP {fb_resp.status_code}: {redact_secrets(fb_resp.text[:220], secrets)}")
            except Exception as exc:
                out["errors"].append(f"FB insights error: {redact_secrets(str(exc), secrets)[:180]}")

        out["ok"] = bool(out["ig_ok"] or out["fb_ok"])
        return out

    def match_and_aggregate(
        self,
        episodes: list[dict[str, Any]],
        yt_data: dict[str, Any],
        meta_data: dict[str, Any],
        fetched_at: str | None = None,
    ) -> dict[str, Any]:
        """Match YT/IG/FB stats to episodes and classify via `plugin.classify_episode_analytics`."""
        ts = fetched_at or _channel_now(self.cfg.timezone).isoformat(timespec="seconds")
        by_yt: dict[str, dict[str, Any]] = {}
        by_ig: dict[str, dict[str, Any]] = {}
        by_fb: dict[str, dict[str, Any]] = {}
        by_title: dict[str, dict[str, Any]] = {}

        def _norm_ig_permalink(raw_url: Any) -> str:
            text = str(raw_url or "").strip()
            if not text:
                return ""
            from urllib.parse import urlparse

            parsed = urlparse(text)
            path_part = parsed.path.strip("/").lower()
            return path_part or text.rstrip("/").lower()

        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            yid = _extract_yt_id(ep.get("youtube_url"))
            if yid:
                by_yt[yid] = ep
            if ep.get("instagram_url"):
                ig_key = _norm_ig_permalink(ep["instagram_url"])
                if ig_key:
                    by_ig[ig_key] = ep
            if ep.get("ig_media_id"):
                by_ig[str(ep["ig_media_id"]).strip()] = ep
            if ep.get("facebook_url"):
                m_fb = re.search(r"(\d+)$", str(ep["facebook_url"]).rstrip("/"))
                if m_fb:
                    by_fb[m_fb.group(1)] = ep
            for t_field in ("title", "youtube_title"):
                t_clean = _normalize_title_key(ep.get(t_field))
                if t_clean:
                    by_title[t_clean] = ep

        track_stats: dict[str, dict[str, Any]] = {}
        hook_stats: dict[str, dict[str, Any]] = {}
        agg: dict[tuple[int, str], dict[str, Any]] = {}

        def _acc(
            ep: dict[str, Any] | None,
            platform: str,
            views: int,
            likes: int,
            comments: int,
            shares: int = 0,
            saved: int = 0,
            avg_view_pct: float | None = None,
        ) -> None:
            score = float(views) + 6.0 * float(likes) + 18.0 * float(comments) + 25.0 * float(shares + saved)
            if ep is not None:
                track_key, hook_key = self.plugin.classify_episode_analytics(ep)
                for bucket_map, key_val in ((track_stats, track_key), (hook_stats, hook_key)):
                    b = bucket_map.setdefault(
                        key_val,
                        {
                            "key": key_val,
                            "videos": 0,
                            "views": 0,
                            "likes": 0,
                            "comments": 0,
                            "shares": 0,
                            "saved": 0,
                            "score": 0.0,
                            "avg_score": 0.0,
                        },
                    )
                    b["videos"] += 1
                    b["views"] += views
                    b["likes"] += likes
                    b["comments"] += comments
                    b["shares"] += shares
                    b["saved"] += saved
                    b["score"] += score

            if not ep or ep.get("episode_id") is None:
                return
            ep_id = int(ep["episode_id"])
            k = (ep_id, platform)
            cur = agg.get(k)
            if cur is None:
                agg[k] = {
                    "episode_id": ep_id,
                    "platform": platform,
                    "views": max(0, int(views)),
                    "likes": max(0, int(likes)),
                    "comments": max(0, int(comments)),
                    "_ret_vals": [avg_view_pct] if avg_view_pct is not None else [],
                    "fetched_at": ts,
                }
            else:
                cur["views"] += max(0, int(views))
                cur["likes"] += max(0, int(likes))
                cur["comments"] += max(0, int(comments))
                if avg_view_pct is not None:
                    cur["_ret_vals"].append(avg_view_pct)

        for v in yt_data.get("videos") or []:
            matched = by_yt.get(str(v.get("video_id") or "")) or by_title.get(_normalize_title_key(v.get("title")))
            v["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
            _acc(
                matched,
                "youtube",
                int(v.get("views") or 0),
                int(v.get("likes") or 0),
                int(v.get("comments") or 0),
                avg_view_pct=_clamp_avg_view_pct(v.get("avg_view_percentage")),
            )

        for m in meta_data.get("ig_media") or []:
            matched = by_ig.get(_norm_ig_permalink(m.get("permalink"))) or by_ig.get(str(m.get("media_id") or "").strip())
            m["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
            views_val = max(int(m.get("views") or 0), int(m.get("plays") or 0), int(m.get("reach") or 0))
            avg_watch_ms = int(m.get("avg_watch_ms") or 0)
            est_ret = None
            if avg_watch_ms > 0 and matched:
                raw_dur = matched.get("duration_sec") or matched.get("actual_duration_sec")
                try:
                    dur_s = float(raw_dur) if raw_dur is not None else 0.0
                except (TypeError, ValueError):
                    dur_s = 0.0
                if dur_s > 0:
                    est_ret = min(150.0, round((avg_watch_ms / 1000.0) / dur_s * 100.0, 2))
            _acc(
                matched,
                "instagram",
                views_val,
                int(m.get("likes") or 0),
                int(m.get("comments") or 0),
                shares=int(m.get("shares") or 0),
                saved=int(m.get("saved") or 0),
                avg_view_pct=est_ret,
            )

        for fv in meta_data.get("fb_videos") or []:
            matched = by_fb.get(str(fv.get("video_id") or ""))
            fv["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
            _acc(
                matched,
                "facebook",
                int(fv.get("views") or 0),
                int(fv.get("likes") or 0),
                int(fv.get("comments") or 0),
            )

        for b in list(track_stats.values()) + list(hook_stats.values()):
            b["avg_score"] = round(b["score"] / b["videos"], 2) if b["videos"] > 0 else 0.0

        rows: list[dict[str, Any]] = []
        for (ep_id, platform), item in sorted(agg.items()):
            rets = item.pop("_ret_vals", [])
            avg_ret = round(sum(rets) / len(rets), 2) if rets else None
            rows.append(
                {
                    "episode_id": ep_id,
                    "platform": platform,
                    "views": item["views"],
                    "likes": item["likes"],
                    "comments": item["comments"],
                    "avg_view_percentage": _clamp_avg_view_pct(avg_ret),
                    "fetched_at": ts,
                }
            )

        track_ranking = sorted(track_stats.values(), key=lambda item: (item["avg_score"], item["views"]), reverse=True)
        hook_ranking = sorted(hook_stats.values(), key=lambda item: (item["avg_score"], item["views"]), reverse=True)
        return {
            "rows": rows,
            "track_performance": track_stats,
            "hook_performance": hook_stats,
            "track_ranking": track_ranking,
            "hook_ranking": hook_ranking,
        }

    def collect(
        self,
        *,
        dry_run: bool = False,
        sync_supabase: bool = True,
        max_videos: int = 30,
    ) -> dict[str, Any]:
        """Collect YT/IG/FB stats, classify via plugin, and persist to local JSON & Supabase."""
        now_iso = _channel_now(self.cfg.timezone).isoformat(timespec="seconds")
        yt_data = self.collect_youtube_stats(max_videos=max_videos)
        meta_data = self.collect_meta_stats(max_media=min(25, max_videos))

        ep_state = _load_json_safe(self.cfg.paths.episodes_file, {"episodes": []})
        episodes: list[dict[str, Any]] = ep_state.get("episodes") or []
        matched = self.match_and_aggregate(episodes, yt_data, meta_data, fetched_at=now_iso)

        all_comments = (yt_data.get("comments") or []) + (meta_data.get("comments") or [])
        all_comments.sort(key=lambda c: int(c.get("likes") or 0), reverse=True)

        supa_res: dict[str, Any] = {"ok": False, "skipped": True, "reason": "dry_run", "upserted": 0}
        if not dry_run and sync_supabase and self.store is not None:
            supa_res = self.store.upsert_analytics(matched["rows"])

        top_track = matched["track_ranking"][0]["key"] if matched["track_ranking"] else None
        top_hook = matched["hook_ranking"][0]["key"] if matched["hook_ranking"] else None

        insights_payload = {
            "channel": self.cfg.slug,
            "updated_at": now_iso,
            "youtube": {
                "ok": yt_data["ok"],
                "channel": yt_data.get("channel", {}),
                "videos_count": len(yt_data.get("videos") or []),
                "videos": yt_data.get("videos") or [],
                "errors": yt_data.get("errors") or [],
                "notes": yt_data.get("notes") or [],
                "yt_analytics_scope_ok": bool(yt_data.get("yt_analytics_scope_ok")),
                **(
                    {"yt_analytics_remediation": yt_data["yt_analytics_remediation"]}
                    if yt_data.get("yt_analytics_remediation")
                    else {}
                ),
            },
            "instagram": {
                "ok": meta_data["ig_ok"],
                "media_count": len(meta_data.get("ig_media") or []),
                "media": meta_data.get("ig_media") or [],
                "account_insights": meta_data.get("ig_account_insights") or {},
            },
            "facebook": {
                "ok": meta_data["fb_ok"],
                "videos_count": len(meta_data.get("fb_videos") or []),
                "videos": meta_data.get("fb_videos") or [],
                "page_insights": meta_data.get("fb_page_insights") or {},
            },
            "recent_comments": all_comments[:40],
            "track_performance": matched["track_performance"],
            "hook_performance": matched["hook_performance"],
            "track_ranking": matched["track_ranking"],
            "hook_ranking": matched["hook_ranking"],
            "top_performing_track": top_track,
            "top_performing_hook": top_hook,
            "meta_errors": meta_data.get("errors") or [],
            "supabase_sync": supa_res,
        }

        if not dry_run:
            _save_json_atomic(self.cfg.paths.insights_history_file, insights_payload)
            if self.store is not None and self.store.can_write():
                self.store.record_run(
                    "analytics.collect",
                    episode_id=None,
                    slot=None,
                    status="ok" if yt_data["ok"] or meta_data["ok"] else "partial",
                    details={
                        "rows": len(matched["rows"]),
                        "supabase_upserted": supa_res.get("upserted", 0),
                        "top_track": top_track,
                        "top_hook": top_hook,
                    },
                )

        return {
            "channel": self.cfg.slug,
            "updated_at": now_iso,
            "dry_run": dry_run,
            "matched_rows": len(matched["rows"]),
            "youtube_videos": len(yt_data.get("videos") or []),
            "yt_analytics_scope_ok": bool(yt_data.get("yt_analytics_scope_ok")),
            **(
                {"yt_analytics_remediation": yt_data["yt_analytics_remediation"]}
                if yt_data.get("yt_analytics_remediation")
                else {}
            ),
            "notes": yt_data.get("notes") or [],
            "ig_media": len(meta_data.get("ig_media") or []),
            "fb_videos": len(meta_data.get("fb_videos") or []),
            "top_performing_track": top_track,
            "top_performing_hook": top_hook,
            "supabase_sync": supa_res,
            "errors": (yt_data.get("errors") or []) + (meta_data.get("errors") or []),
        }

    collect_and_sync = collect


def _ist_to_us_label(hhmm_ist: str) -> str:
    try:
        hh, mm = (int(x) for x in hhmm_ist.split(":", 1))
    except Exception:
        hh, mm = 12, 0
    base_ist = dt.datetime(2026, 12, 9, hh, mm, tzinfo=IST_TZ)
    et = base_ist.astimezone(US_ET_TZ)
    pt = base_ist.astimezone(US_PT_TZ)
    return f"{hhmm_ist} IST ({et.strftime('%H:%M')} EST / {pt.strftime('%H:%M')} PST)"


def _ist_hour_to_cron_utc(hour_ist: int, minute_ist: int = 34) -> str:
    safe_min = minute_ist if minute_ist not in (0, 30) else minute_ist + 4
    sample_ist = dt.datetime(2026, 12, 9, hour_ist % 24, safe_min % 60, tzinfo=IST_TZ)
    utc_dt = sample_ist.astimezone(dt.timezone.utc)
    return f"{utc_dt.minute} {utc_dt.hour} * * *"


def _hhmm_to_minutes(hhmm: str) -> int | None:
    try:
        hh_s, mm_s = str(hhmm or "").strip().split(":", 1)
        hh, mm = int(hh_s), int(mm_s)
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh * 60 + mm
    except Exception:
        pass
    return None


def _minutes_to_hhmm(total_min: int) -> str:
    clamped = max(6 * 60, min(22 * 60 + 30, int(total_min)))
    return f"{clamped // 60:02d}:{clamped % 60:02d}"


def _score_metric(
    views: int,
    likes: int,
    comments: int,
    shares: int = 0,
    saved: int = 0,
    avg_view_pct: float | None = None,
) -> float:
    base = float(views) + 8.0 * float(likes) + 20.0 * float(comments) + 25.0 * float(shares + saved)
    if avg_view_pct is not None and avg_view_pct > 0:
        base += float(avg_view_pct) * 2.0
    return round(base, 2)


def _compute_playlist_readiness(episodes: list[dict[str, Any]], playlists_doc: dict[str, Any]) -> dict[str, Any]:
    playlists = playlists_doc.get("playlists") if isinstance(playlists_doc.get("playlists"), list) else []
    uploaded_eps = [ep for ep in episodes if ep.get("status") == "uploaded" or ep.get("youtube_url")]
    with_playlist = [ep for ep in uploaded_eps if ep.get("youtube_playlist_id")]
    chain_ready = 0
    by_pl: dict[str, list[dict[str, Any]]] = {}
    for ep in episodes:
        pk = str(ep.get("playlist_key") or ep.get("series_key") or "default")
        by_pl.setdefault(pk, []).append(ep)
    for pk_eps in by_pl.values():
        pk_eps.sort(key=lambda e: int(e.get("playlist_order") or e.get("rank") or e.get("episode_id") or 0))
        for idx in range(len(pk_eps) - 1):
            if pk_eps[idx].get("youtube_url") and pk_eps[idx + 1].get("youtube_url"):
                chain_ready += 1

    return {
        "playlists_count": len(playlists),
        "playlists_with_youtube_id": sum(1 for p in playlists if p.get("youtube_playlist_id")),
        "uploaded_episodes": len(uploaded_eps),
        "uploaded_with_playlist_id": len(with_playlist),
        "playlist_coverage_pct": round((len(with_playlist) / len(uploaded_eps)) * 100.0, 1) if uploaded_eps else 0.0,
        "sequential_next_links_ready": chain_ready,
    }


class SlotOptimizer:
    """Dynamic N-channel cron slot & peak IST/US window optimizer driven by `ChannelConfig`."""

    def __init__(self, configs: list[ChannelConfig]) -> None:
        self.configs = list(configs)
        self._by_slug = {cfg.slug: cfg for cfg in self.configs}

    @staticmethod
    def _normalize_episode_slot(ep: dict[str, Any], cfg: ChannelConfig) -> str:
        slot = str(ep.get("slot") or "").strip()
        if slot in cfg.slots:
            return slot
        pub_ist = str(ep.get("publish_time_ist") or "").strip()
        if pub_ist:
            for skey, sdef in cfg.slots.items():
                if sdef.time_ist == pub_ist:
                    return skey
        slot_keys = list(cfg.slots.keys())
        if not slot_keys:
            return slot or "default"
        if slot == "morning":
            return slot_keys[0]
        if slot == "afternoon" and len(slot_keys) > 1:
            return slot_keys[1]
        return slot_keys[0]

    @staticmethod
    def _fetch_channel_analytics(cfg: ChannelConfig) -> list[dict[str, Any]]:
        table = (cfg.supabase.analytics_table or "").strip()
        if not table:
            return []
        try:
            store = ChannelSupabaseStore(cfg)
            if not store.configured:
                return []
            headers, _ = store.auth_headers()
            if headers is None:
                key = store.supabase_config.pub_key or store.supabase_config.secret_key
                if not key:
                    return []
                headers = {"apikey": key, "Authorization": f"Bearer {key}"}
            resp = requests.get(
                f"{store.supabase_config.url}/rest/v1/{table}",
                params={"select": "episode_id,platform,views,likes,comments,avg_view_percentage,fetched_at"},
                headers=headers,
                timeout=12,
            )
            if resp.ok and isinstance(resp.json(), list):
                return resp.json()
        except Exception:
            pass
        return []

    def analyze_channel(self, cfg: ChannelConfig) -> dict[str, Any]:
        """Analyze slot performance and priors dynamically from `cfg`."""
        ep_doc = _load_json_safe(cfg.paths.episodes_file, {})
        episodes: list[dict[str, Any]] = ep_doc.get("episodes") if isinstance(ep_doc.get("episodes"), list) else []
        playlists_doc = _load_json_safe(cfg.paths.playlists_file, {})
        insights_doc = _load_json_safe(cfg.paths.insights_history_file, {})
        analytics_rows = self._fetch_channel_analytics(cfg)

        ep_by_id: dict[int, dict[str, Any]] = {}
        ep_by_yt: dict[str, dict[str, Any]] = {}
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            if ep.get("episode_id") is not None:
                ep_by_id[int(ep["episode_id"])] = ep
            yid = _extract_yt_id(ep.get("youtube_url"))
            if yid:
                ep_by_yt[yid] = ep

        slot_buckets: dict[str, dict[str, Any]] = {
            skey: {
                "slot": skey,
                "publish_time_ist": sdef.time_ist,
                "recommended_publish_time_ist": sdef.time_ist,
                "slot_time_shift_minutes": 0,
                "window_label": _ist_to_us_label(sdef.time_ist),
                "current_cron_utc": sdef.cron_utc,
                "recommended_cron_utc": sdef.cron_utc,
                "audience_window": sdef.audience_window,
                "prior_weight": float(sdef.prior_weight),
                "samples": 0,
                "views": 0,
                "likes": 0,
                "comments": 0,
                "avg_view_percentages": [],
                "total_score": 0.0,
            }
            for skey, sdef in cfg.slots.items()
        }
        hour_buckets: dict[int, dict[str, Any]] = {}
        seen_records: set[tuple[str, str]] = set()

        def _record(
            source_key: tuple[str, str],
            ep: dict[str, Any] | None,
            published_dt: dt.datetime | None,
            views: int,
            likes: int,
            comments: int,
            shares: int = 0,
            saved: int = 0,
            avg_view_pct: float | None = None,
        ) -> None:
            if source_key in seen_records:
                return
            seen_records.add(source_key)
            score = _score_metric(views, likes, comments, shares, saved, avg_view_pct)

            if ep is not None:
                s_key = self._normalize_episode_slot(ep, cfg)
                if s_key in slot_buckets:
                    b = slot_buckets[s_key]
                    b["samples"] += 1
                    b["views"] += views
                    b["likes"] += likes
                    b["comments"] += comments
                    if avg_view_pct is not None:
                        b["avg_view_percentages"].append(float(avg_view_pct))
                    b["total_score"] += score

            if published_dt is not None:
                ist_dt = published_dt.astimezone(IST_TZ)
                hr = ist_dt.hour
                hb = hour_buckets.setdefault(
                    hr,
                    {
                        "hour_ist": hr,
                        "window_label": _ist_to_us_label(f"{hr:02d}:00"),
                        "samples": 0,
                        "views": 0,
                        "likes": 0,
                        "comments": 0,
                        "total_score": 0.0,
                    },
                )
                hb["samples"] += 1
                hb["views"] += views
                hb["likes"] += likes
                hb["comments"] += comments
                hb["total_score"] += score

        def _ep_publish_dt(ep: dict[str, Any] | None) -> dt.datetime | None:
            if not ep or not ep.get("publish_time_ist"):
                return None
            try:
                d_str = str(ep.get("scheduled_date") or cfg.launch_start_date)
                d_val = dt.date.fromisoformat(d_str[:10])
                t_parts = str(ep["publish_time_ist"]).strip().split(":")
                hh, mm = int(t_parts[0]), int(t_parts[1][:2])
                tz = _channel_now(cfg.timezone).tzinfo or IST_TZ
                return dt.datetime(d_val.year, d_val.month, d_val.day, hh, mm, 0, tzinfo=tz)
            except Exception:
                return None

        def _canon_seen_key(platform: str, ep: dict[str, Any] | None, ep_id: Any, media_id: str) -> tuple[str, str]:
            resolved_id = ep.get("episode_id") if ep and ep.get("episode_id") is not None else ep_id
            if resolved_id is not None:
                try:
                    return (platform, f"ep_{int(resolved_id)}")
                except (TypeError, ValueError):
                    pass
            return (platform, media_id or "unknown")

        for row in analytics_rows:
            ep_id = row.get("episode_id")
            platform = str(row.get("platform") or "youtube")
            ep = ep_by_id.get(int(ep_id)) if ep_id is not None else None
            _record(
                _canon_seen_key(platform, ep, ep_id, f"row_{ep_id}"),
                ep,
                _ep_publish_dt(ep),
                int(row.get("views") or 0),
                int(row.get("likes") or 0),
                int(row.get("comments") or 0),
                avg_view_pct=float(row["avg_view_percentage"]) if row.get("avg_view_percentage") is not None else None,
            )

        for v in (insights_doc.get("youtube") or {}).get("videos") or []:
            vid = str(v.get("video_id") or "")
            ep_id = v.get("episode_id")
            ep = ep_by_id.get(int(ep_id)) if ep_id is not None else ep_by_yt.get(vid)
            _record(
                _canon_seen_key("youtube", ep, ep_id, vid),
                ep,
                _parse_iso_dt(v.get("published_at")),
                int(v.get("views") or 0),
                int(v.get("likes") or 0),
                int(v.get("comments") or 0),
                avg_view_pct=_clamp_avg_view_pct(v.get("avg_view_percentage")),
            )

        for m in (insights_doc.get("instagram") or {}).get("media") or []:
            mid = str(m.get("media_id") or "")
            ep_id = m.get("episode_id")
            ep = ep_by_id.get(int(ep_id)) if ep_id is not None else None
            reach_or_plays = max(int(m.get("reach") or 0), int(m.get("plays") or 0))
            _record(
                _canon_seen_key("instagram", ep, ep_id, mid),
                ep,
                _parse_iso_dt(m.get("timestamp")),
                reach_or_plays,
                int(m.get("likes") or 0),
                int(m.get("comments") or 0),
                shares=int(m.get("shares") or 0),
                saved=int(m.get("saved") or 0),
            )

        for fv in (insights_doc.get("facebook") or {}).get("videos") or []:
            fvid = str(fv.get("video_id") or "")
            ep_id = fv.get("episode_id")
            ep = ep_by_id.get(int(ep_id)) if ep_id is not None else None
            fb_dt = _parse_iso_dt(fv.get("created_time") or fv.get("updated_time")) or _ep_publish_dt(ep)
            _record(
                _canon_seen_key("facebook", ep, ep_id, fvid),
                ep,
                fb_dt,
                int(fv.get("views") or 0),
                int(fv.get("likes") or 0),
                int(fv.get("comments") or 0),
            )

        total_samples = sum(b["samples"] for b in slot_buckets.values())
        confidence = "high" if total_samples >= 30 else ("medium" if total_samples >= 12 else "low")

        max_obs_avg = 0.0
        for b in slot_buckets.values():
            b["avg_score"] = round(b["total_score"] / b["samples"], 2) if b["samples"] > 0 else 0.0
            b["avg_views"] = round(b["views"] / b["samples"], 1) if b["samples"] > 0 else 0.0
            avgs = b.pop("avg_view_percentages")
            b["avg_view_percentage"] = round(sum(avgs) / len(avgs), 2) if avgs else None
            if b["avg_score"] > max_obs_avg:
                max_obs_avg = b["avg_score"]

        obs_blend_weight = min(0.75, total_samples / 24.0) if total_samples > 0 else 0.0
        slot_rankings: list[dict[str, Any]] = []
        for b in slot_buckets.values():
            norm_obs = (b["avg_score"] / max_obs_avg) if max_obs_avg > 0 else 0.0
            b["composite_index"] = round(
                (obs_blend_weight * norm_obs + (1.0 - obs_blend_weight) * b["prior_weight"]) * 100.0,
                1,
            )
            slot_rankings.append(b)
        slot_rankings.sort(key=lambda item: (item["composite_index"], item["avg_score"]), reverse=True)

        hourly_peaks: list[dict[str, Any]] = []
        for hb in hour_buckets.values():
            hb["avg_score"] = round(hb["total_score"] / hb["samples"], 2) if hb["samples"] > 0 else 0.0
            hb["avg_views"] = round(hb["views"] / hb["samples"], 1) if hb["samples"] > 0 else 0.0
            hb["suggested_cron_utc"] = _ist_hour_to_cron_utc(hb["hour_ist"], minute_ist=34)
            hourly_peaks.append(hb)
        hourly_peaks.sort(key=lambda item: (item["avg_score"], item["views"]), reverse=True)

        slot_shift_candidates: list[dict[str, Any]] = []
        reliable_peaks = [h for h in hourly_peaks if int(h.get("samples") or 0) >= 3] or hourly_peaks
        if total_samples >= 12 and reliable_peaks and len(slot_rankings) >= 2:
            min_gap = max(60, int(cfg.min_gap_minutes or 60))
            occupied_mins = [
                _hhmm_to_minutes(s["publish_time_ist"])
                for s in slot_rankings
                if _hhmm_to_minutes(s["publish_time_ist"]) is not None
            ]
            top_peak_hr = int(reliable_peaks[0]["hour_ist"])
            top_peak_score = float(reliable_peaks[0]["avg_score"])
            # Consider shifting the weakest bottom slots (those with samples) up to +-2h toward winning peak hour
            for s in reversed(slot_rankings):
                if len(slot_shift_candidates) >= 2:
                    break
                cur_min = _hhmm_to_minutes(s["publish_time_ist"])
                if cur_min is None or s["samples"] <= 0:
                    continue
                if top_peak_score < max(1.0, float(s["avg_score"]) * 1.15):
                    continue
                cur_mm = cur_min % 60
                peak_target_min = max(6 * 60, min(22 * 60 + 30, top_peak_hr * 60 + cur_mm))
                delta = peak_target_min - cur_min
                if abs(delta) < 45:
                    continue
                max_shift_min = 120
                step_delta = max(-max_shift_min, min(max_shift_min, delta))
                cand_min = max(6 * 60, min(22 * 60 + 30, cur_min + step_delta))
                # Ensure proposed time stays spaced >= min_gap away from other slots
                other_mins = [m for m in occupied_mins if m != cur_min]
                if any(abs(cand_min - om) < min_gap for om in other_mins):
                    # Try +/- 60m step toward peak if 120m collided
                    half_step = 60 if step_delta > 0 else -60
                    alt_min = max(6 * 60, min(22 * 60 + 30, cur_min + half_step))
                    if abs(alt_min - cur_min) >= 30 and not any(abs(alt_min - om) < min_gap for om in other_mins):
                        cand_min = alt_min
                    else:
                        continue
                new_hhmm = _minutes_to_hhmm(cand_min)
                if new_hhmm == s["publish_time_ist"]:
                    continue
                occupied_mins = [cand_min if m == cur_min else m for m in occupied_mins]
                new_h, new_m = (int(x) for x in new_hhmm.split(":"))
                s["recommended_publish_time_ist"] = new_hhmm
                s["slot_time_shift_minutes"] = cand_min - cur_min
                s["recommended_cron_utc"] = _ist_hour_to_cron_utc(new_h, minute_ist=new_m)
                slot_shift_candidates.append(
                    {
                        "slot": s["slot"],
                        "from_ist": s["publish_time_ist"],
                        "to_ist": new_hhmm,
                        "shift_minutes": cand_min - cur_min,
                        "reason": f"Shift toward peak {top_peak_hr:02d}:00 IST window (avg_score {s['avg_score']} vs peak {top_peak_score})",
                    }
                )

        recommended_windows = [
            {
                "window": s.get("audience_window") or s["window_label"],
                "ist": f"{s['recommended_publish_time_ist']} IST",
                "recommended_slots": [s["slot"]],
                "cron_utc": [s["recommended_cron_utc"]] if s["recommended_cron_utc"] else [],
                "composite_index": s["composite_index"],
            }
            for s in slot_rankings[:3]
        ]

        return {
            "channel": cfg.slug,
            "display_name": cfg.display_name,
            "daily_quota": len(cfg.slots) or cfg.daily_quota,
            "sample_count": total_samples,
            "confidence": confidence,
            "insights_updated_at": insights_doc.get("updated_at"),
            "slot_rankings": slot_rankings,
            "slot_shift_candidates": slot_shift_candidates,
            "observed_hourly_peaks": hourly_peaks[:5],
            "recommended_ist_us_windows": recommended_windows,
            "playlist_end_linking_readiness": _compute_playlist_readiness(episodes, playlists_doc),
        }

    def apply_slot_adjustments(
        self,
        cfg: ChannelConfig,
        slot_channel: dict[str, Any],
        *,
        episodes: list[dict[str, Any]] | None = None,
        dry_run: bool = False,
        min_samples: int = 12,
        max_shift_hours: int = 2,
    ) -> dict[str, Any]:
        """Apply bounded SlotOptimizer upload-time shifts to upcoming pending episodes only."""
        sample_count = int(slot_channel.get("sample_count") or 0)
        if sample_count < min_samples:
            return {
                "channel": cfg.slug,
                "applied": False,
                "dry_run": dry_run,
                "skipped_reason": f"insufficient_samples ({sample_count} < {min_samples})",
                "shifted_slots": [],
                "updated_episode_ids": [],
            }

        rankings = slot_channel.get("slot_rankings") or []
        target_by_slot: dict[str, dict[str, Any]] = {}
        max_delta_min = max(60, int(max_shift_hours) * 60)
        for s in rankings:
            if not isinstance(s, dict):
                continue
            skey = str(s.get("slot") or "").strip()
            cur_hhmm = str(s.get("publish_time_ist") or "").strip()
            rec_hhmm = str(s.get("recommended_publish_time_ist") or cur_hhmm).strip()
            cur_m = _hhmm_to_minutes(cur_hhmm)
            rec_m = _hhmm_to_minutes(rec_hhmm)
            if not skey or cur_m is None or rec_m is None or rec_hhmm == cur_hhmm:
                continue
            if abs(rec_m - cur_m) > max_delta_min:
                continue
            target_by_slot[skey] = {
                "slot": skey,
                "from_ist": cur_hhmm,
                "to_ist": rec_hhmm,
                "shift_minutes": rec_m - cur_m,
            }

        if not target_by_slot:
            return {
                "channel": cfg.slug,
                "applied": False,
                "dry_run": dry_run,
                "skipped_reason": "no_slot_shifts_needed",
                "shifted_slots": [],
                "updated_episode_ids": [],
            }

        loaded_doc: dict[str, Any] | None = None
        ep_list = episodes
        if ep_list is None:
            loaded_doc = _load_json_safe(cfg.paths.episodes_file, {"episodes": []})
            ep_list = loaded_doc.get("episodes") if isinstance(loaded_doc.get("episodes"), list) else []

        now_iso = _channel_now(cfg.timezone).isoformat(timespec="seconds")
        today_iso = _channel_now(cfg.timezone).date().isoformat()
        updated_ids: list[int] = []
        used_slots: dict[str, dict[str, Any]] = {}

        for ep in ep_list:
            if not isinstance(ep, dict):
                continue
            if str(ep.get("status") or "pending").strip().lower() != "pending":
                continue
            sched_date = str(ep.get("scheduled_date") or "").strip()
            if sched_date and sched_date < today_iso:
                continue
            skey = self._normalize_episode_slot(ep, cfg)
            shift_info = target_by_slot.get(skey)
            if not shift_info:
                continue
            cur_ep_time = str(ep.get("publish_time_ist") or shift_info["from_ist"]).strip()
            if cur_ep_time == shift_info["to_ist"]:
                continue
            used_slots[skey] = shift_info
            eid = int(ep.get("episode_id") or 0)
            updated_ids.append(eid)
            if not dry_run:
                if not ep.get("slot_time_adjusted_from"):
                    ep["slot_time_adjusted_from"] = cur_ep_time
                ep["publish_time_ist"] = shift_info["to_ist"]
                ep["slot_time_adjusted_at"] = now_iso
                ep["slot_time_adjusted_reason"] = (
                    f"Sunday SlotOptimizer shifted {skey} {cur_ep_time} -> {shift_info['to_ist']} IST"
                )
                ep["updated_at"] = now_iso

        if not dry_run and updated_ids and loaded_doc is not None:
            _save_json_atomic(cfg.paths.episodes_file, loaded_doc)

        return {
            "channel": cfg.slug,
            "applied": bool(updated_ids) and not dry_run,
            "dry_run": dry_run,
            "skipped_reason": None if updated_ids else "no_matching_pending_episodes",
            "shifted_slots": list(used_slots.values()),
            "updated_episode_ids": updated_ids,
        }

    def recommend(self, channel_slug: str | None = None, *, persist: bool = False) -> dict[str, Any]:
        """Generate slot recommendations for one or all configured channels."""
        if channel_slug and channel_slug != "all":
            if channel_slug not in self._by_slug:
                raise KeyError(f"Unknown channel slug: {channel_slug}")
            targets = [self._by_slug[channel_slug]]
        else:
            targets = list(self.configs)

        report: dict[str, Any] = {
            "generated_at": _channel_now("Asia/Kolkata").isoformat(timespec="seconds"),
            "channels": {cfg.slug: self.analyze_channel(cfg) for cfg in targets},
        }
        if persist:
            report["persisted"] = self.persist(report)
        return report

    def persist(self, report: dict[str, Any]) -> dict[str, dict[str, bool]]:
        """Persist slot recommendations strictly to each channel's own JSON & Supabase."""
        out: dict[str, dict[str, bool]] = {}
        for slug, ch_data in (report.get("channels") or {}).items():
            cfg = self._by_slug.get(slug)
            if cfg is None:
                continue
            status = {"local_json": False, "supabase": False}
            payload = {"generated_at": report.get("generated_at"), **ch_data}
            try:
                _save_json_atomic(cfg.paths.slot_recommendations_file, payload)
                status["local_json"] = True
            except Exception:
                pass
            try:
                store = ChannelSupabaseStore(cfg)
                if store.can_write():
                    summary = {
                        "slot_recommendations": {
                            "generated_at": report.get("generated_at"),
                            "confidence": ch_data.get("confidence"),
                            "sample_count": ch_data.get("sample_count"),
                            "top_slots": [
                                {
                                    "slot": s["slot"],
                                    "publish_time_ist": s["publish_time_ist"],
                                    "composite_index": s["composite_index"],
                                    "avg_views": s["avg_views"],
                                    "recommended_cron_utc": s["recommended_cron_utc"],
                                }
                                for s in (ch_data.get("slot_rankings") or [])[:6]
                            ],
                        }
                    }
                    status["supabase"] = bool(store.upsert_config(summary))
            except Exception:
                pass
            out[slug] = status
        return out


def emit_github_step_summary(
    markdown_text: str,
    *,
    summary_path: str | Path | None = None,
    extra_secrets: list[str] | None = None,
) -> bool:
    """Append redacted markdown to `$GITHUB_STEP_SUMMARY` when running in GitHub Actions CI."""
    # GITHUB_STEP_SUMMARY is a CI runner output file path (not a channel credential/config).
    raw_target = str(summary_path if summary_path is not None else os.environ.get("GITHUB_STEP_SUMMARY", "")).strip()
    if not raw_target:
        return False
    target = Path(raw_target)
    cleaned = redact_secrets(str(markdown_text or ""), extra_secrets).strip()
    if not cleaned:
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(cleaned + "\n\n")
        return True
    except Exception:
        return False


def _save_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class SundayAnalyticsReporter:
    """Build redacted weekly YT/IG/FB performance reports & action priorities for one channel."""

    def __init__(
        self,
        cfg: ChannelConfig,
        plugin: CreativePlugin,
        store: BaseSupabaseStore | None = None,
        *,
        lock: ChannelLockValidator | None = None,
        repo_root: Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.plugin = plugin
        self.store = store if store is not None else ChannelSupabaseStore(cfg)
        self.lock = lock
        self.repo_root = repo_root

    @property
    def report_json_path(self) -> Path:
        return self.cfg.paths.data_dir / "weekly_report.json"

    @property
    def report_md_path(self) -> Path:
        return self.cfg.paths.data_dir / "weekly_report.md"

    @staticmethod
    def _rank_items(items: list[dict[str, Any]], *, limit: int = 3) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        normalized: list[dict[str, Any]] = []
        for item in items or []:
            if not isinstance(item, dict) or not item.get("key"):
                continue
            normalized.append(
                {
                    "key": str(item["key"]),
                    "videos": int(item.get("videos") or 0),
                    "views": int(item.get("views") if item.get("views") is not None else (item.get("reach_views") or 0)),
                    "likes": int(item.get("likes") or 0),
                    "comments": int(item.get("comments") or 0),
                    "shares": int(item.get("shares") or 0),
                    "saved": int(item.get("saved") or 0),
                    "avg_score": round(float(item.get("avg_score") or 0.0), 2),
                }
            )
        ranked_desc = sorted(normalized, key=lambda x: (x["avg_score"], x["views"], x["likes"]), reverse=True)
        top = ranked_desc[:limit]
        active = [x for x in ranked_desc if x["videos"] > 0]
        pool = active if len(active) >= 2 else ranked_desc
        top_keys = {x["key"] for x in top}
        weak_candidates = [x for x in reversed(pool) if x["key"] not in top_keys]
        if not weak_candidates and len(pool) > 1:
            weak_candidates = list(reversed(pool))[:limit]
        return top, weak_candidates[:limit]

    @staticmethod
    def _summarize_ig_watch_ms(media_list: list[dict[str, Any]]) -> tuple[float | None, float | None]:
        weighted_sum = 0.0
        weight_total = 0
        raw_vals: list[float] = []
        for m in media_list:
            avg_ms = float(m.get("avg_watch_ms") or m.get("ig_reels_avg_watch_time") or 0.0)
            if avg_ms <= 0:
                continue
            raw_vals.append(avg_ms)
            plays = max(0, int(m.get("views") or m.get("plays") or m.get("reach") or 0))
            if plays > 0:
                weighted_sum += avg_ms * plays
                weight_total += plays
        if weight_total > 0:
            ms = round(weighted_sum / weight_total, 1)
            return ms, round(ms / 1000.0, 2)
        if raw_vals:
            ms = round(sum(raw_vals) / len(raw_vals), 1)
            return ms, round(ms / 1000.0, 2)
        return None, None

    def _summarize_platforms(
        self,
        episodes: list[dict[str, Any]],
        insights: dict[str, Any],
        engagement: dict[str, Any],
        cutoff_utc: dt.datetime,
    ) -> dict[str, Any]:
        ep_by_id = {
            int(ep["episode_id"]): ep
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_id") is not None
        }

        def _is_recent(ts_raw: str | None, ep: dict[str, Any] | None = None) -> bool:
            parsed = _parse_iso_dt(ts_raw)
            if parsed is None and ep is not None:
                parsed = _parse_iso_dt(
                    ep.get("last_uploaded_at") or ep.get("scheduled_date") or ep.get("updated_at")
                )
            if parsed is None:
                return False
            return parsed.astimezone(dt.timezone.utc) >= cutoff_utc

        yt_block = insights.get("youtube") or {}
        yt_notes = [str(n) for n in (yt_block.get("notes") or [])]
        yt_videos = yt_block.get("videos") or []
        yt_recent = [v for v in yt_videos if isinstance(v, dict) and _is_recent(v.get("published_at"), ep_by_id.get(v.get("episode_id")))]
        yt_ret_all = [float(v["avg_view_percentage"]) for v in yt_videos if isinstance(v, dict) and v.get("avg_view_percentage") is not None]
        yt_ret_recent = [float(v["avg_view_percentage"]) for v in yt_recent if v.get("avg_view_percentage") is not None]
        yt_scope_unavailable = any("yt_analytics_scope_unavailable" in n for n in yt_notes)
        if isinstance(yt_block.get("yt_analytics_scope_ok"), bool):
            yt_analytics_scope_ok = bool(yt_block["yt_analytics_scope_ok"])
        elif yt_scope_unavailable:
            yt_analytics_scope_ok = False
        elif yt_ret_all:
            yt_analytics_scope_ok = True
        else:
            yt_analytics_scope_ok = token_has_analytics_scope(self.cfg.resolve_youtube_token_path())

        ig_media = (insights.get("instagram") or {}).get("media") or []
        ig_recent = [m for m in ig_media if isinstance(m, dict) and _is_recent(m.get("timestamp"), ep_by_id.get(m.get("episode_id")))]
        ig_watch_ms_7d, ig_watch_sec_7d = self._summarize_ig_watch_ms(ig_recent)
        ig_watch_ms_all, ig_watch_sec_all = self._summarize_ig_watch_ms([m for m in ig_media if isinstance(m, dict)])

        fb_videos = (insights.get("facebook") or {}).get("videos") or []
        fb_recent = [
            fv for fv in fb_videos
            if isinstance(fv, dict) and _is_recent(fv.get("created_time") or fv.get("updated_time"), ep_by_id.get(fv.get("episode_id")))
        ]

        def _ig_views(m: dict[str, Any]) -> int:
            return max(int(m.get("views") or 0), int(m.get("plays") or 0), int(m.get("reach") or 0))

        yt_summary = {
            "channel_views_total": int(((insights.get("youtube") or {}).get("channel") or {}).get("views") or 0),
            "subscribers": int(((insights.get("youtube") or {}).get("channel") or {}).get("subscribers") or 0),
            "videos_7d": len(yt_recent),
            "views_7d": sum(int(v.get("views") or 0) for v in yt_recent),
            "likes_7d": sum(int(v.get("likes") or 0) for v in yt_recent),
            "comments_7d": sum(int(v.get("comments") or 0) for v in yt_recent),
            "avg_view_percentage_7d": round(sum(yt_ret_recent) / len(yt_ret_recent), 2) if yt_ret_recent else None,
            "videos_tracked": len(yt_videos),
            "views_tracked": sum(int(v.get("views") or 0) for v in yt_videos if isinstance(v, dict)),
            "likes_tracked": sum(int(v.get("likes") or 0) for v in yt_videos if isinstance(v, dict)),
            "comments_tracked": sum(int(v.get("comments") or 0) for v in yt_videos if isinstance(v, dict)),
            "avg_view_percentage_tracked": round(sum(yt_ret_all) / len(yt_ret_all), 2) if yt_ret_all else None,
            "yt_analytics_scope_ok": yt_analytics_scope_ok,
            **(
                {
                    "yt_analytics_remediation": (
                        f"YouTube Analytics scope (yt-analytics.readonly) unavailable for '{self.cfg.slug}'. "
                        f"Re-run `{_youtube_reauth_command(self.cfg)}`."
                    )
                }
                if not yt_analytics_scope_ok
                else {}
            ),
        }
        ig_summary = {
            "reels_7d": len(ig_recent),
            "views_7d": sum(_ig_views(m) for m in ig_recent),
            "reach_7d": sum(int(m.get("reach") or 0) for m in ig_recent),
            "likes_7d": sum(int(m.get("likes") or 0) for m in ig_recent),
            "comments_7d": sum(int(m.get("comments") or 0) for m in ig_recent),
            "shares_7d": sum(int(m.get("shares") or 0) for m in ig_recent),
            "saved_7d": sum(int(m.get("saved") or 0) for m in ig_recent),
            "ig_reels_avg_watch_time_ms_7d": ig_watch_ms_7d,
            "ig_reels_avg_watch_time_sec_7d": ig_watch_sec_7d,
            "reels_tracked": len(ig_media),
            "views_tracked": sum(_ig_views(m) for m in ig_media if isinstance(m, dict)),
            "likes_tracked": sum(int(m.get("likes") or 0) for m in ig_media if isinstance(m, dict)),
            "comments_tracked": sum(int(m.get("comments") or 0) for m in ig_media if isinstance(m, dict)),
            "shares_tracked": sum(int(m.get("shares") or 0) for m in ig_media if isinstance(m, dict)),
            "saved_tracked": sum(int(m.get("saved") or 0) for m in ig_media if isinstance(m, dict)),
            "ig_reels_avg_watch_time_ms": ig_watch_ms_all,
            "ig_reels_avg_watch_time_sec": ig_watch_sec_all,
            "account_insights": (insights.get("instagram") or {}).get("account_insights") or {},
        }
        fb_summary = {
            "videos_7d": len(fb_recent),
            "views_7d": sum(int(fv.get("views") or 0) for fv in fb_recent),
            "likes_7d": sum(int(fv.get("likes") or 0) for fv in fb_recent),
            "comments_7d": sum(int(fv.get("comments") or 0) for fv in fb_recent),
            "videos_tracked": len(fb_videos),
            "views_tracked": sum(int(fv.get("views") or 0) for fv in fb_videos if isinstance(fv, dict)),
            "likes_tracked": sum(int(fv.get("likes") or 0) for fv in fb_videos if isinstance(fv, dict)),
            "comments_tracked": sum(int(fv.get("comments") or 0) for fv in fb_videos if isinstance(fv, dict)),
            "page_insights": (
                (insights.get("facebook") or {}).get("page_insights")
                or engagement.get("facebook_page_insights")
                or {}
            ),
        }

        status_counts: dict[str, int] = {"pending": 0, "generated": 0, "scheduled": 0, "uploaded": 0}
        curated_pending = 0
        published_7d = 0
        for ep in episodes:
            if not isinstance(ep, dict):
                continue
            st = str(ep.get("status") or "pending").strip().lower()
            status_counts[st] = status_counts.get(st, 0) + 1
            if st == "pending" and (ep.get("script_override") or ep.get("story_override")):
                curated_pending += 1
            if st == "uploaded" and _is_recent(ep.get("last_uploaded_at") or ep.get("scheduled_date") or ep.get("updated_at")):
                published_7d += 1

        return {
            "youtube": yt_summary,
            "instagram": ig_summary,
            "facebook": fb_summary,
            "totals_7d": {
                "views": yt_summary["views_7d"] + ig_summary["views_7d"] + fb_summary["views_7d"],
                "likes": yt_summary["likes_7d"] + ig_summary["likes_7d"] + fb_summary["likes_7d"],
                "comments": yt_summary["comments_7d"] + ig_summary["comments_7d"] + fb_summary["comments_7d"],
                "shares": ig_summary["shares_7d"],
                "saved": ig_summary["saved_7d"],
                "published_episodes": published_7d,
            },
            "totals_tracked": {
                "views": yt_summary["views_tracked"] + ig_summary["views_tracked"] + fb_summary["views_tracked"],
                "likes": yt_summary["likes_tracked"] + ig_summary["likes_tracked"] + fb_summary["likes_tracked"],
                "comments": yt_summary["comments_tracked"] + ig_summary["comments_tracked"] + fb_summary["comments_tracked"],
                "shares": ig_summary["shares_tracked"],
                "saved": ig_summary["saved_tracked"],
            },
            "catalog": {
                "total_episodes": len(episodes),
                "status_counts": status_counts,
                "curated_pending_scripts": curated_pending,
            },
        }

    def _build_pause_simplicity_guidance(self, platforms: dict[str, Any]) -> dict[str, Any]:
        ig = platforms["instagram"]
        yt = platforms["youtube"]
        watch_sec = ig.get("ig_reels_avg_watch_time_sec_7d")
        if watch_sec is None:
            watch_sec = ig.get("ig_reels_avg_watch_time_sec")
        yt_ret = yt.get("avg_view_percentage_7d")
        if yt_ret is None:
            yt_ret = yt.get("avg_view_percentage_tracked")

        batch_size = int(self.cfg.extra.get("script_batch_size", 2) or 2)
        cadence_days = int(self.cfg.extra.get("batch_cadence_days", 2) or 2)

        if watch_sec is not None and watch_sec < 4.5:
            watch_diag = (
                f"Early swipe-away signal (IG avg watch {watch_sec:.2f}s < 4.5s): "
                "tighten first-2s hook, clamp all scene/beat pauses <= 0.22s, and eliminate long dead air."
            )
        elif watch_sec is not None:
            watch_diag = (
                f"Healthy IG retention signal (avg watch {watch_sec:.2f}s): "
                "keep crisp <= 0.22s beat pauses and zero filler setup."
            )
        else:
            watch_diag = "IG avg watch time unavailable yet; keep all TTS/beat pauses <= 0.22s to protect 3s hold rate."

        is_zinker = (
            self.cfg.slug == "zinker"
            or str(self.cfg.creative_plugin or "").strip().lower() == "zinker"
        )
        if is_zinker:
            simplicity_note = (
                "Voice & tone rule: punchy, spoken Indian teen/college English with crisp Hinglish flavor where natural — "
                "keep dialogue snappy, relatable, and strictly nameless."
            )
            readability_level = "Snappy spoken Indian teen/college comedy (everyday English)"
        else:
            simplicity_note = (
                "Simplicity rule: Grade-5/6 everyday conversational words only — "
                "replace multi-syllable jargon with short, spoken words kids and parents grasp on first listen."
            )
            readability_level = "Grade 5-6 everyday conversational English"

        notes = [
            watch_diag,
            simplicity_note,
            f"Alternating cadence: keep at most {batch_size} upcoming pending scripts prepared every {cadence_days} days so weekly hook winners steer new scripts immediately.",
        ]
        if yt_ret is not None and yt_ret < 70.0:
            notes.append(f"YouTube retention at {yt_ret:.1f}% (<70%): trim exposition and deliver visual twist faster.")
        return {
            "ig_reels_avg_watch_time_sec": watch_sec,
            "yt_avg_view_percentage": yt_ret,
            "target_max_pause_sec": 0.22,
            "readability_level": readability_level,
            "script_batch_size": batch_size,
            "batch_cadence_days": cadence_days,
            "notes": notes,
        }

    def _build_action_priorities(
        self,
        platforms: dict[str, Any],
        tracks: tuple[list[dict[str, Any]], list[dict[str, Any]]],
        hooks: tuple[list[dict[str, Any]], list[dict[str, Any]]],
        slot_channel: dict[str, Any],
        engagement: dict[str, Any],
        insights: dict[str, Any],
    ) -> list[str]:
        top_tracks, weak_tracks = tracks
        top_hooks, weak_hooks = hooks
        priorities: list[str] = []

        if top_tracks or top_hooks:
            t_lbl = top_tracks[0]["key"] if top_tracks else "core"
            h_lbl = top_hooks[0]["key"] if top_hooks else "curiosity"
            priorities.append(
                f"Double down on winning formula: pair track '{t_lbl}' + hook '{h_lbl}' in the next {int(self.cfg.extra.get('script_batch_size', 2) or 2)}-episode script batch."
            )
        is_zinker = (
            self.cfg.slug == "zinker"
            or str(self.cfg.creative_plugin or "").strip().lower() == "zinker"
        )
        if weak_tracks or weak_hooks:
            wt = weak_tracks[0]["key"] if weak_tracks else "none"
            wh = weak_hooks[0]["key"] if weak_hooks else "none"
            if is_zinker:
                priorities.append(
                    f"Fix underperformers: rewrite weak track '{wt}' / hook '{wh}' openings with an immediate visual gag or relatable teen/college hook, punchy spoken comedy, and <= 0.22s pauses."
                )
            else:
                priorities.append(
                    f"Fix underperformers: rewrite weak track '{wt}' / hook '{wh}' openings with an immediate '?' hook, Grade-5/6 simple words, and <= 0.22s pauses."
                )

        ig_watch = platforms["instagram"].get("ig_reels_avg_watch_time_sec_7d") or platforms["instagram"].get("ig_reels_avg_watch_time_sec")
        shares_saves = platforms["totals_7d"]["shares"] + platforms["totals_7d"]["saved"]
        if ig_watch is not None and ig_watch < 5.0:
            priorities.append(
                f"Boost IG watch time ({ig_watch:.2f}s -> 6s+) and shares/saves ({shares_saves} last 7d): open with a visual payoff in frame 1 and end with a save/tag CTA."
            )
        else:
            priorities.append(
                f"Lift shares & saves ({shares_saves} last 7d): run `--refresh-low-views` on 48h+ low-view YT Shorts and test save-worthy twist endings."
            )

        slot_recs = slot_channel.get("slot_rankings") or []
        if slot_recs:
            best = slot_recs[0]
            priorities.append(
                f"Prioritize top SlotOptimizer window '{best['slot']}' ({best.get('publish_time_ist')} IST / index {best.get('composite_index')}, confidence={slot_channel.get('confidence', 'low')})."
            )

        pl_ready = slot_channel.get("playlist_end_linking_readiness") or {}
        cov = float(pl_ready.get("playlist_coverage_pct") or 0.0)
        yt_c = int(engagement.get("youtube_comments_count") or 0)
        meta_errs = insights.get("meta_errors") or []
        yt_scope_ok = platforms["youtube"].get("yt_analytics_scope_ok")
        yt_notes = [str(n) for n in ((insights.get("youtube") or {}).get("notes") or [])]
        yt_scope_missing = (yt_scope_ok is False) or any(
            "yt_analytics_scope_unavailable" in n for n in yt_notes
        )
        if yt_scope_missing:
            reauth_cmd = _youtube_reauth_command(self.cfg)
            priorities.append(
                f"Restore YouTube retention metrics (avgViewPercentage): run `{reauth_cmd}` to grant yt-analytics.readonly."
            )
        if meta_errs:
            priorities.append(f"Resolve Meta/API insight warnings ({len(meta_errs)} reported) via `--health` check.")
        elif cov < 100.0 and pl_ready.get("uploaded_episodes", 0) > 0:
            priorities.append(f"Run `--sync-playlists` to raise YouTube playlist coverage from {cov:.1f}% to 100%.")
        elif not yt_scope_missing:
            priorities.append(f"Reply to recent audience comments ({yt_c} YT comments polled) and keep alternate-day script batching active.")

        return priorities[:5]

    def build_report(
        self,
        *,
        insights: dict[str, Any] | None = None,
        engagement: dict[str, Any] | None = None,
        slot_report: dict[str, Any] | None = None,
        sunday_actions: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], str]:
        """Assemble redacted `(report_dict, markdown_text)` without mutating episode state."""
        secrets = _cfg_secret_values(self.cfg)
        now_dt = _channel_now(self.cfg.timezone)
        cutoff_utc = now_dt.astimezone(dt.timezone.utc) - dt.timedelta(days=7)

        ep_doc = _load_json_safe(self.cfg.paths.episodes_file, {"episodes": []})
        episodes: list[dict[str, Any]] = ep_doc.get("episodes") if isinstance(ep_doc.get("episodes"), list) else []
        insights_doc = insights if isinstance(insights, dict) and ("youtube" in insights or "instagram" in insights) else _load_json_safe(self.cfg.paths.insights_history_file, {})
        eng_doc = engagement if isinstance(engagement, dict) and engagement else _load_json_safe(self.cfg.paths.data_dir / "engagement_inbox.json", {})

        slot_channel: dict[str, Any] = {}
        if isinstance(slot_report, dict):
            if self.cfg.slug in (slot_report.get("channels") or {}):
                slot_channel = slot_report["channels"][self.cfg.slug]
            elif "slot_rankings" in slot_report:
                slot_channel = slot_report
        if not slot_channel:
            cached_slot = _load_json_safe(self.cfg.paths.slot_recommendations_file, {})
            if isinstance(cached_slot, dict) and "slot_rankings" in cached_slot:
                slot_channel = cached_slot
            else:
                slot_channel = SlotOptimizer([self.cfg]).analyze_channel(self.cfg)

        raw_tracks = insights_doc.get("track_ranking") or insights_doc.get("ranked_tracks") or []
        raw_hooks = insights_doc.get("hook_ranking") or insights_doc.get("ranked_hooks") or []
        if not raw_tracks and not raw_hooks and (insights_doc.get("youtube") or insights_doc.get("instagram") or insights_doc.get("facebook")):
            collector = BaseAnalyticsCollector(self.cfg, self.plugin, self.store)
            matched = collector.match_and_aggregate(
                episodes,
                insights_doc.get("youtube") or {},
                {
                    "ig_media": (insights_doc.get("instagram") or {}).get("media") or [],
                    "fb_videos": (insights_doc.get("facebook") or {}).get("videos") or [],
                },
            )
            raw_tracks = matched.get("track_ranking") or []
            raw_hooks = matched.get("hook_ranking") or []

        top_tracks, weak_tracks = self._rank_items(raw_tracks, limit=3)
        top_hooks, weak_hooks = self._rank_items(raw_hooks, limit=3)

        platforms = self._summarize_platforms(episodes, insights_doc, eng_doc, cutoff_utc)
        pause_simplicity = self._build_pause_simplicity_guidance(platforms)
        priorities = self._build_action_priorities(
            platforms,
            (top_tracks, weak_tracks),
            (top_hooks, weak_hooks),
            slot_channel,
            eng_doc,
            insights_doc,
        )

        top_videos: list[dict[str, Any]] = []
        for v in (insights_doc.get("youtube") or {}).get("videos") or []:
            if isinstance(v, dict):
                top_videos.append(
                    {
                        "platform": "youtube",
                        "episode_id": v.get("episode_id"),
                        "title": str(v.get("title") or "")[:90],
                        "views": int(v.get("views") or 0),
                        "likes": int(v.get("likes") or 0),
                    }
                )
        for m in (insights_doc.get("instagram") or {}).get("media") or []:
            if isinstance(m, dict):
                top_videos.append(
                    {
                        "platform": "instagram",
                        "episode_id": m.get("episode_id"),
                        "title": (str(m.get("caption") or "").splitlines() or [""])[0][:90],
                        "views": max(int(m.get("views") or 0), int(m.get("plays") or 0), int(m.get("reach") or 0)),
                        "likes": int(m.get("likes") or 0),
                        "shares": int(m.get("shares") or 0),
                        "saved": int(m.get("saved") or 0),
                        "avg_watch_ms": int(m.get("avg_watch_ms") or 0),
                    }
                )
        top_videos.sort(key=lambda x: (x["views"], x["likes"]), reverse=True)

        report_dict: dict[str, Any] = _redact_obj(
            {
                "channel": self.cfg.slug,
                "display_name": self.cfg.display_name,
                "generated_at": now_dt.isoformat(timespec="seconds"),
                "window_days": 7,
                "window_start": cutoff_utc.date().isoformat(),
                "window_end": now_dt.date().isoformat(),
                "yt_analytics_scope_ok": platforms["youtube"]["yt_analytics_scope_ok"],
                "platforms": platforms,
                "hooks_and_tracks": {
                    "top_tracks": top_tracks,
                    "weak_tracks": weak_tracks,
                    "top_hooks": top_hooks,
                    "weak_hooks": weak_hooks,
                    "top_videos": top_videos[:5],
                    "dynamic_guidance": insights_doc.get("dynamic_guidance") or "",
                    "suggested_future_hooks": (insights_doc.get("suggested_future_hooks") or [])[:5],
                },
                "slot_recommendations": {
                    "confidence": slot_channel.get("confidence"),
                    "sample_count": slot_channel.get("sample_count", 0),
                    "slot_rankings": (slot_channel.get("slot_rankings") or [])[:6],
                    "recommended_ist_us_windows": (slot_channel.get("recommended_ist_us_windows") or [])[:3],
                    "playlist_end_linking_readiness": slot_channel.get("playlist_end_linking_readiness") or {},
                },
                "pause_and_simplicity_guidance": pause_simplicity,
                "next_week_action_priorities": priorities,
                "sunday_actions": sunday_actions or {},
            },
            secrets,
        )

        md = self._format_markdown(report_dict)
        return report_dict, redact_secrets(md, secrets)

    def _format_markdown(self, rep: dict[str, Any]) -> str:
        p = rep["platforms"]
        yt = p["youtube"]
        ig = p["instagram"]
        fb = p["facebook"]
        tot7 = p["totals_7d"]
        tot_all = p["totals_tracked"]
        cat = p["catalog"]
        ht = rep["hooks_and_tracks"]
        slots = rep["slot_recommendations"]
        ps = rep["pause_and_simplicity_guidance"]

        ig_wt_7d = f"{ig['ig_reels_avg_watch_time_sec_7d']}s" if ig.get("ig_reels_avg_watch_time_sec_7d") is not None else "n/a"
        ig_wt_all = f"{ig['ig_reels_avg_watch_time_sec']}s" if ig.get("ig_reels_avg_watch_time_sec") is not None else "n/a"
        yt_ret_7d = f"{yt['avg_view_percentage_7d']}%" if yt.get("avg_view_percentage_7d") is not None else "n/a"

        lines: list[str] = [
            f"# Weekly Sunday Analytics — {rep['display_name']} (`{rep['channel']}`)",
            f"- Generated: `{rep['generated_at']}` | Window: `{rep['window_start']}` to `{rep['window_end']}` (7d)",
            f"- Catalog: `{cat['total_episodes']}` total | `{cat['status_counts']}` | Curated pending scripts: `{cat['curated_pending_scripts']}`",
            "",
            "## 1. Last 7 Days & Tracked Performance",
            "| Platform | 7d Views | 7d Likes | 7d Comments | 7d Shares | 7d Saves | Avg Watch / Retention | Tracked Views (All) |",
            "|---|---:|---:|---:|---:|---:|---|---:|",
            f"| YouTube Shorts | {yt['views_7d']} | {yt['likes_7d']} | {yt['comments_7d']} | — | — | {yt_ret_7d} | {yt['views_tracked']} (channel={yt['channel_views_total']}) |",
            f"| Instagram Reels | {ig['views_7d']} | {ig['likes_7d']} | {ig['comments_7d']} | {ig['shares_7d']} | {ig['saved_7d']} | {ig_wt_7d} (all={ig_wt_all}) | {ig['views_tracked']} |",
            f"| Facebook Reels | {fb['views_7d']} | {fb['likes_7d']} | {fb['comments_7d']} | — | — | — | {fb['views_tracked']} |",
            f"| **Total** | **{tot7['views']}** | **{tot7['likes']}** | **{tot7['comments']}** | **{tot7['shares']}** | **{tot7['saved']}** | **7d published: {tot7['published_episodes']}** | **{tot_all['views']}** |",
            *(
                [
                    f"> Note: YouTube Analytics scope (`yt-analytics.readonly`) unavailable (`avgViewPercentage` omitted). Re-run `{_youtube_reauth_command(self.cfg)}`."
                ]
                if yt.get("yt_analytics_scope_ok") is False
                else []
            ),
            "",
            "## 2. Top vs Weak Hooks & Tracks",
        ]

        def _fmt_bucket(items: list[dict[str, Any]], empty_msg: str) -> str:
            if not items:
                return f"- {empty_msg}"
            return "\n".join(
                f"- `{it['key']}`: avg_score={it['avg_score']} | videos={it['videos']} | views={it['views']} | likes={it['likes']} | shares+saves={it['shares'] + it['saved']}"
                for it in items
            )

        lines.extend([
            "**Top Tracks:**",
            _fmt_bucket(ht.get("top_tracks") or [], "No ranked tracks yet."),
            "**Weak Tracks:**",
            _fmt_bucket(ht.get("weak_tracks") or [], "None flagged."),
            "**Top Hooks:**",
            _fmt_bucket(ht.get("top_hooks") or [], "No ranked hooks yet."),
            "**Weak Hooks:**",
            _fmt_bucket(ht.get("weak_hooks") or [], "None flagged."),
            "",
            "## 3. SlotOptimizer Recommendations",
            f"- Confidence: `{slots.get('confidence', 'low')}` ({slots.get('sample_count', 0)} samples)",
            "| Slot | IST Window | Samples | Avg Views | Composite Index | Recommended Cron (UTC) |",
            "|---|---|---:|---:|---:|---|",
        ])
        for s in slots.get("slot_rankings") or []:
            lines.append(
                f"| `{s.get('slot')}` | {s.get('window_label') or s.get('publish_time_ist')} | {s.get('samples', 0)} | {s.get('avg_views', 0)} | {s.get('composite_index', 0)} | `{s.get('recommended_cron_utc', '')}` |"
            )

        lines.extend([
            "",
            "## 4. Pause & Simplicity Guidance",
            f"- Target max pause: `{ps['target_max_pause_sec']}s` | Readability: `{ps['readability_level']}` | Batch: `{ps['script_batch_size']}` scripts / `{ps['batch_cadence_days']}`d",
        ])
        for note in ps.get("notes") or []:
            lines.append(f"- {note}")

        lines.extend(["", "## 5. Next Week's Action Priorities"])
        for idx, pri in enumerate(rep.get("next_week_action_priorities") or [], start=1):
            lines.append(f"{idx}. {pri}")

        actions = rep.get("sunday_actions") or {}
        if actions:
            slot_adj = actions.get("slot_adjustments") or {}
            content_dec = actions.get("content_decisions") or {}
            low_res = actions.get("low_view_refreshes") or {}
            lines.extend(["", "## 6. Automated Sunday Actions Applied"])
            if slot_adj.get("shifted_slots"):
                shifts_txt = ", ".join(
                    f"`{s['slot']}` {s['from_ist']}→{s['to_ist']} IST"
                    for s in slot_adj["shifted_slots"]
                )
                lines.append(
                    f"- **Upload Time Shifts:** {shifts_txt} (`{len(slot_adj.get('updated_episode_ids') or [])}` pending episodes updated)"
                )
            else:
                lines.append(
                    f"- **Upload Time Shifts:** none ({slot_adj.get('skipped_reason') or 'no change'})"
                )
            lines.append(
                f"- **Pending Queue Decisions:** annotated `{len(content_dec.get('annotated_episode_ids') or [])}`, "
                f"hook-upgraded `{len(content_dec.get('rewritten_hook_ids') or [])}` upcoming pending episodes"
            )
            lines.append(
                f"- **Low-View Title Rescue:** refreshed `{int(low_res.get('updated_count') or 0)}` "
                f"(candidates={len(low_res.get('candidates') or [])})"
            )

        return "\n".join(lines).strip() + "\n"

    def generate(
        self,
        *,
        insights: dict[str, Any] | None = None,
        engagement: dict[str, Any] | None = None,
        slot_report: dict[str, Any] | None = None,
        sunday_actions: dict[str, Any] | None = None,
        dry_run: bool = False,
        emit_step_summary: bool = True,
        summary_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Build weekly report, optionally persist JSON/MD + Supabase config, and emit CI summary."""
        secrets = _cfg_secret_values(self.cfg)
        report_dict, md_text = self.build_report(
            insights=insights,
            engagement=engagement,
            slot_report=slot_report,
            sunday_actions=sunday_actions,
        )

        persisted = {
            "weekly_report_json": False,
            "weekly_report_md": False,
            "supabase_config": False,
            "supabase_runs": False,
            "github_step_summary": False,
        }

        if not dry_run:
            try:
                _save_json_atomic(self.report_json_path, report_dict)
                persisted["weekly_report_json"] = True
            except Exception:
                pass
            try:
                _save_text_atomic(self.report_md_path, md_text)
                persisted["weekly_report_md"] = True
            except Exception:
                pass

            compact_summary = _redact_obj(
                {
                    "generated_at": report_dict["generated_at"],
                    "yt_analytics_scope_ok": report_dict.get("yt_analytics_scope_ok"),
                    "totals_7d": report_dict["platforms"]["totals_7d"],
                    "ig_reels_avg_watch_time_sec_7d": report_dict["platforms"]["instagram"]["ig_reels_avg_watch_time_sec_7d"],
                    "top_track": (report_dict["hooks_and_tracks"]["top_tracks"] or [{}])[0].get("key"),
                    "top_hook": (report_dict["hooks_and_tracks"]["top_hooks"] or [{}])[0].get("key"),
                    "next_week_action_priorities": report_dict["next_week_action_priorities"],
                    "sunday_actions": report_dict.get("sunday_actions") or {},
                },
                secrets,
            )
            if self.store is not None:
                try:
                    if self.store.can_write():
                        persisted["supabase_config"] = bool(
                            self.store.upsert_config({"weekly_report": compact_summary})
                        )
                        persisted["supabase_runs"] = bool(
                            self.store.record_run(
                                "analytics.sunday_report",
                                episode_id=None,
                                slot=None,
                                status="ok",
                                details=compact_summary,
                            )
                        )
                except Exception:
                    pass

        if emit_step_summary:
            persisted["github_step_summary"] = emit_github_step_summary(
                md_text,
                summary_path=summary_path,
                extra_secrets=secrets,
            )

        report_dict["dry_run"] = dry_run
        report_dict["persisted"] = persisted
        report_dict["report_json_path"] = str(self.report_json_path)
        report_dict["report_md_path"] = str(self.report_md_path)
        return report_dict


def _resolve_plugin_class(plugin_name: str) -> type[CreativePlugin]:
    return _util_resolve_plugin_class(plugin_name)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for token health, analytics collection, and slot optimization."""
    parser = argparse.ArgumentParser(description="Multi-channel telemetry, analytics, and slot optimizer")
    parser.add_argument("--channel", type=str, default="all", help="Channel slug or 'all'")
    parser.add_argument("--recommend", action="store_true", help="Recommend optimal slots from ChannelConfig")
    parser.add_argument("--persist", action="store_true", help="Persist results to channel JSON & Supabase")
    parser.add_argument("--health", action="store_true", help="Run TokenHealthMonitor check")
    parser.add_argument("--offline", action="store_true", help="Offline mode for --health")
    parser.add_argument("--collect-analytics", action="store_true", help="Run BaseAnalyticsCollector")
    parser.add_argument("--dry-run", action="store_true", help="Dry run without mutating files/Supabase")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args(argv)

    registry = ChannelRegistry.load_all()
    if args.recommend:
        opt = SlotOptimizer(registry)
        report = opt.recommend(channel_slug=args.channel, persist=args.persist)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    if not args.channel or args.channel == "all":
        targets = registry
    else:
        targets = [ChannelRegistry.load(args.channel)]

    if args.health:
        out: dict[str, Any] = {}
        for cfg in targets:
            lock = ChannelLockValidator(cfg, registry)
            mon = TokenHealthMonitor(cfg, lock)
            out[cfg.slug] = mon.check(verify_live=not args.offline, persist=args.persist)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.collect_analytics:
        out_an: dict[str, Any] = {}
        for cfg in targets:
            plugin_cls = _resolve_plugin_class(cfg.creative_plugin)
            collector = BaseAnalyticsCollector(cfg, plugin_cls(cfg))
            out_an[cfg.slug] = collector.collect(dry_run=args.dry_run)
        print(json.dumps(out_an, indent=2, ensure_ascii=False))
        return 0

    parser.print_help()
    return 0


__all__ = [
    "BaseAnalyticsCollector",
    "SlotOptimizer",
    "SundayAnalyticsReporter",
    "TokenHealthMonitor",
    "build_health_summary",
    "emit_github_step_summary",
    "probe_cloudflare_neurons",
    "probe_gemini_quota",
    "probe_meta_token",
    "probe_youtube_oauth",
    "redact_secrets",
]

if __name__ == "__main__":
    sys.exit(main())
