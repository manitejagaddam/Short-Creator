"""Proactive token expiry & free-tier quota health monitor for Tiny Genius.

Checks:
  1. Meta Graph API token status & expiration (IG_USER_ID / FB_PAGE_ID / META_ACCESS_TOKEN)
  2. YouTube OAuth refresh token & channel/scope health
  3. Cloudflare Workers AI 24h free neuron utilization (10,000 neurons/day limit)
  4. Google Gemini free-tier quota & TTS fallback health

Strictly redacts all keys, tokens, and secrets before printing or persisting.
Never reads or falls back to ZINKER_* credentials.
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

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
CLOUDFLARE_GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"
CLOUDFLARE_VERIFY_URL = "https://api.cloudflare.com/client/v4/user/tokens/verify"

CLOUDFLARE_DAILY_NEURON_LIMIT = 10000
EST_NEURONS_PER_SCENE = 240
EST_SCENES_PER_EPISODE = 7

DEFAULT_HEALTH_FILE = ROOT_DIR / "data" / "token_health.json"
DEFAULT_INSIGHTS_FILE = ROOT_DIR / "data" / "insights_history.json"
DEFAULT_LOG_PATHS = [ROOT_DIR / "logs" / "pipeline_events.jsonl"]

_SECRET_PATTERNS = (
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z_\-]{16,}"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"sb_secret_[0-9A-Za-z_\-]{12,}"), "[REDACTED_SUPABASE_SECRET]"),
    (re.compile(r"hf_[0-9A-Za-z]{16,}"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"EAA[0-9A-Za-z]{12,}"), "[REDACTED_META_TOKEN]"),
    (re.compile(r"cloudinary://[^\s\"']+"), "cloudinary://[REDACTED]"),
    (re.compile(r"(?i)(Bearer\s+)[0-9A-Za-z\._\-]{12,}"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)(access_token=|refresh_token=|client_secret=|api_key=|key=)[^\s&\"']+"),
        r"\1[REDACTED]",
    ),
)


def get_ist_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Redact environment secrets, explicit secret values, and known token patterns."""
    out = str(text or "")
    candidates: list[str] = list(extra_secrets or [])
    for env_k, env_v in os.environ.items():
        if any(tag in env_k.upper() for tag in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CLOUDINARY_URL")):
            if env_v and len(env_v.strip()) >= 6:
                candidates.append(env_v.strip())
    for secret in candidates:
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
                s in kl for s in ("secret", "access_token", "refresh_token", "password", "api_key", "cloudinary_url")
            ):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = _redact_obj(v, extra_secrets)
        return cleaned
    if isinstance(val, list):
        return [_redact_obj(item, extra_secrets) for item in val]
    return val


def _parse_iso_dt(raw: str | None) -> dt.datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if len(text) == 10 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return dt.datetime.fromisoformat(f"{text}T00:00:00+00:00")
        norm = text.replace("Z", "+00:00")
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except Exception:
        return None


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


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def probe_meta_token(
    meta_token: str,
    ig_user_id: str = "",
    fb_page_id: str = "",
    app_id: str = "",
    app_secret: str = "",
    expires_at_hint: str = "",
    insights_file: Path | None = None,
    verify_live: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check Meta Graph API token validity, permissions, usage headers, and expiry."""
    secrets = [meta_token, app_secret]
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
        if app_id and app_secret:
            try:
                dbg = requests.get(
                    f"{GRAPH_API_BASE}/debug_token",
                    params={"input_token": meta_token, "access_token": f"{app_id}|{app_secret}"},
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
                                "action": "Generate a fresh long-lived Meta Graph token and update secrets.",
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
                err_obj = {}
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
                    "action": "Verify network connectivity to graph.facebook.com.",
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

    # Check app usage percentage headers if present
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
                    "action": "Reduce Graph polling frequency to avoid throttling.",
                }
            )

    # Surface recent insights_history meta_errors if present
    if insights_file and insights_file.is_file():
        try:
            ins = json.loads(insights_file.read_text(encoding="utf-8"))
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
                        "action": "Verify Meta Insights permissions / App Review status if insights fail.",
                    }
                )
        except Exception:
            pass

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
    forbidden_channel_id: str = "",
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Verify YouTube OAuth client secrets, refresh_token health, scope, and quota logs."""
    alerts: list[dict[str, Any]] = []
    secrets_to_redact: list[str] = []
    report: dict[str, Any] = {
        "status": "unconfigured",
        "configured": bool(secrets_path.is_file() and token_path.is_file()),
        "secrets_valid": False,
        "token_valid": False,
        "has_refresh_token": False,
        "has_playlist_scope": False,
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
            raw_sec = json.loads(secrets_path.read_text(encoding="utf-8"))
            for section in ("installed", "web"):
                if isinstance(raw_sec.get(section), dict):
                    cfg = raw_sec[section]
                    break
            if cfg.get("client_id") and cfg.get("client_secret"):
                secrets_to_redact.append(str(cfg["client_secret"]))
                report["secrets_valid"] = True
            else:
                raise ValueError("Missing client_id or client_secret")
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
                "action": "Run OAuth --auth to generate refresh_token.",
            }
        )
    else:
        try:
            tok_data = json.loads(token_path.read_text(encoding="utf-8"))
            for tk in ("refresh_token", "access_token", "token"):
                if tok_data.get(tk):
                    secrets_to_redact.append(str(tok_data[tk]))
            report["has_refresh_token"] = bool(tok_data.get("refresh_token"))
            scope_str = str(tok_data.get("scope") or "")
            report["has_playlist_scope"] = (
                "youtube.force-ssl" in scope_str
                or "https://www.googleapis.com/auth/youtube" in scope_str.split()
            )
            report["token_valid"] = bool(report["has_refresh_token"] or tok_data.get("access_token") or tok_data.get("token"))
            if not report["has_refresh_token"]:
                report["status"] = "warning"
                alerts.append(
                    {
                        "service": "youtube",
                        "severity": "warning",
                        "code": "youtube_no_refresh_token",
                        "message": "YouTube OAuth token lacks refresh_token; unattended runs may expire.",
                        "action": "Re-authenticate YouTube OAuth with offline access.",
                    }
                )
            if not report["has_playlist_scope"]:
                report["status"] = "warning"
                alerts.append(
                    {
                        "service": "youtube",
                        "severity": "warning",
                        "code": "youtube_missing_playlist_scope",
                        "message": "YouTube OAuth token lacks youtube.force-ssl scope (playlist/pinned comment disabled).",
                        "action": "Re-run YouTube --auth to grant youtube.force-ssl.",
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
                    "action": "Re-run YouTube OAuth --auth.",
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
                    # Update cached access_token cleanly without disturbing refresh_token
                    tok_data["access_token"] = access_token
                    if "expires_in" in refreshed:
                        tok_data["expires_in"] = refreshed["expires_in"]
                    try:
                        token_path.write_text(json.dumps(tok_data, indent=2) + "\n", encoding="utf-8")
                    except Exception:
                        pass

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
                            if forbidden_channel_id and ch_id == forbidden_channel_id:
                                report["status"] = "critical"
                                alerts.append(
                                    {
                                        "service": "youtube",
                                        "severity": "critical",
                                        "code": "youtube_channel_collision",
                                        "message": f"Channel isolation violation: token authenticated to forbidden channel {ch_id}.",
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
                                "action": "Check YouTube Data API v3 quota and OAuth scopes.",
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
                        "action": "Re-authenticate YouTube OAuth (--auth) and update CI secret.",
                    }
                )
        except Exception as exc:
            report["refresh_ok"] = False
            if report["status"] not in ("critical",):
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

    # Scan recent 24h logs for YouTube API quota/auth errors
    events = _iter_recent_jsonl_events(log_paths, hours=24)
    yt_quota_hits = 0
    for ev in events:
        etype = str(ev.get("event_type") or "").lower()
        if "youtube" in etype and str(ev.get("status") or "").lower() == "error":
            err_blob = json.dumps(ev.get("details") or {}, ensure_ascii=False).lower()
            if any(term in err_blob for term in ("quotaexceeded", "youtubesignuprequired", "invalid_grant")):
                yt_quota_hits += 1
    report["recent_quota_errors_24h"] = yt_quota_hits
    if yt_quota_hits > 0:
        if report["status"] not in ("critical",):
            report["status"] = "warning"
        alerts.append(
            {
                "service": "youtube",
                "severity": "warning",
                "code": "youtube_recent_quota_or_auth_errors",
                "message": f"Detected {yt_quota_hits} YouTube quota/auth error(s) in last 24h logs.",
                "action": "Check Google Cloud YouTube Data API v3 daily quota (10,000 units/day).",
            }
        )

    if not alerts and report["configured"]:
        report["status"] = "ok"
        report["detail"] = (
            f"OAuth refresh={'ok' if report['refresh_ok'] else 'offline_ok'}, "
            f"force-ssl={report['has_playlist_scope']}, channel={report['channel_id'] or 'verified_offline'}"
        )
    elif alerts:
        report["detail"] = "; ".join(a["message"] for a in alerts[:2])

    return _redact_obj(report, secrets_to_redact), _redact_obj(alerts, secrets_to_redact)


def probe_cloudflare_neurons(
    account_id: str,
    api_token: str,
    image_model: str = "@cf/black-forest-labs/flux-1-schnell",
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check Cloudflare Workers AI 24h free-tier neuron usage (10,000/day) & token status."""
    secrets = [api_token]
    alerts: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "status": "unconfigured",
        "configured": bool(account_id and api_token),
        "image_model": image_model or "@cf/black-forest-labs/flux-1-schnell",
        "daily_neuron_limit": CLOUDFLARE_DAILY_NEURON_LIMIT,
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
        if ("10,000 neurons" in blob or "daily free allocation" in blob or ("cloudflare" in blob and "429" in blob)):
            cf_429_24h += 1
        if "visual" in etype and ("cloudflare" in str(details.get("visual_provider", "")).lower() or "flux" in str(details.get("visual_provider", "")).lower()):
            scenes = int(details.get("scene_count") or EST_SCENES_PER_EPISODE)
            cf_episodes_24h += max(1, scenes) * EST_NEURONS_PER_SCENE

    report["estimated_neurons_24h"] = cf_episodes_24h
    report["quota_429_24h"] = cf_429_24h

    if verify_live:
        # Optional lightweight token verify (non-fatal if token lacks verify permission)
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

        # Optional 24h GraphQL analytics query (works if token has Account Analytics:Read)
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
                    total_neurons = sum(int(((g.get("sum") or {}).get("totalNeurons")) or 0) for g in groups)
                    report["live_neurons_24h"] = total_neurons
        except Exception:
            pass

    neurons_used = report["live_neurons_24h"] if report["live_neurons_24h"] is not None else report["estimated_neurons_24h"]
    util_pct = round((neurons_used / float(CLOUDFLARE_DAILY_NEURON_LIMIT)) * 100.0, 1)
    report["utilization_pct"] = util_pct

    if cf_429_24h > 0 or util_pct >= 95.0:
        if report["status"] == "ok":
            report["status"] = "warning"
        alerts.append(
            {
                "service": "cloudflare",
                "severity": "warning",
                "code": "cloudflare_neurons_exhausted",
                "message": f"Cloudflare 24h neurons near/at 10,000 free limit (used={neurons_used}, 429s={cf_429_24h}).",
                "action": "Fallback visual providers (Gemini/Playwright/local) will protect renders until UTC reset.",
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
                "message": f"Cloudflare 24h neuron usage at {util_pct}% ({neurons_used}/{CLOUDFLARE_DAILY_NEURON_LIMIT}).",
                "action": "Pace manual force re-renders until daily neuron bucket resets.",
            }
        )

    if not alerts:
        src = "live_graphql" if report["live_neurons_24h"] is not None else "24h_log_estimate"
        report["detail"] = f"{neurons_used}/{CLOUDFLARE_DAILY_NEURON_LIMIT} neurons ({util_pct}%, {src}), model={report['image_model']}"
    else:
        report["detail"] = "; ".join(a["message"] for a in alerts[:2])

    return _redact_obj(report, secrets), _redact_obj(alerts, secrets)


def probe_gemini_quota(
    api_key: str,
    free_tier_only: bool = True,
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check Gemini API key validity, free-tier quota 429s, and TTS fallback spikes."""
    secrets = [api_key]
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
                        "action": "Groq LLM + Edge-TTS $0 fallbacks will carry pipeline safely.",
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
                        "action": "Verify GEMINI_API_KEY in .env / GitHub Secrets.",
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
                "action": "Check Gemini TTS RPD quota or latency.",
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
            "checked_at": get_ist_now().isoformat(timespec="seconds"),
            "overall_status": overall,
            "alert_count": len(all_alerts),
            "alerts": all_alerts,
            "probes": probes,
        }
    )


def _persist_tiny_genius_health(report: dict[str, Any]) -> dict[str, bool]:
    """Persist non-secret Tiny Genius alert summary locally, in logs, and in Supabase."""
    persisted = {"local_json": False, "pipeline_log": False, "studio_config": False}
    try:
        _save_json_atomic(DEFAULT_HEALTH_FILE, report)
        persisted["local_json"] = True
    except Exception:
        pass

    probes = report.get("probes") or {}
    meta_p = probes.get("meta") or {}
    yt_p = probes.get("youtube") or {}
    cf_p = probes.get("cloudflare") or {}
    gem_p = probes.get("gemini") or {}
    summary_payload = {
        "channel": "tiny_genius",
        "overall_status": report.get("overall_status"),
        "alert_count": report.get("alert_count", 0),
        "alerts": report.get("alerts", [])[:8],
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
    }

    try:
        from demo_short.pipeline_logger import log_event

        log_status = "ok" if report.get("overall_status") == "ok" else "warning"
        log_event("token_health.check", status=log_status, details=summary_payload)
        persisted["pipeline_log"] = True
    except Exception:
        pass

    try:
        from uploaders.supabase_store import DEFAULT_TIMEOUT, _auth_headers, _cfg

        headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
        if headers is not None:
            c = _cfg()
            existing_cfg: dict[str, Any] = {}
            r_get = requests.get(
                f"{c['url']}/rest/v1/studio_config",
                params={"id": "eq.default", "select": "config"},
                headers=headers,
                timeout=DEFAULT_TIMEOUT,
            )
            if r_get.ok and r_get.json():
                cfg_val = r_get.json()[0].get("config")
                if isinstance(cfg_val, dict):
                    existing_cfg = dict(cfg_val)
            existing_cfg["token_health"] = summary_payload
            r_post = requests.post(
                f"{c['url']}/rest/v1/studio_config",
                params={"on_conflict": "id"},
                headers=headers,
                json=[{"id": "default", "config": existing_cfg}],
                timeout=DEFAULT_TIMEOUT,
            )
            persisted["studio_config"] = bool(r_post.ok)
    except Exception:
        pass

    return persisted


def run_token_health_check(verify_live: bool = True, persist: bool = True) -> dict[str, Any]:
    """Run all 4 Tiny Genius token & free-tier quota checks cleanly without printing secrets."""
    from daily_runner import load_env
    from demo_short.tts_providers import is_free_tier_only
    from uploaders.youtube_uploader import get_secrets_path, get_token_path

    load_env()

    meta_probe, meta_alerts = probe_meta_token(
        meta_token=os.getenv("META_ACCESS_TOKEN", "").strip(),
        ig_user_id=os.getenv("IG_USER_ID", "").strip(),
        fb_page_id=os.getenv("FB_PAGE_ID", "").strip(),
        app_id=os.getenv("META_APP_ID", "").strip(),
        app_secret=os.getenv("META_APP_SECRET", "").strip(),
        expires_at_hint=os.getenv("META_TOKEN_EXPIRES_AT", "").strip(),
        insights_file=DEFAULT_INSIGHTS_FILE,
        verify_live=verify_live,
    )
    yt_probe, yt_alerts = probe_youtube_oauth(
        secrets_path=get_secrets_path(),
        token_path=get_token_path(),
        expected_channel_id=os.getenv("YOUTUBE_CHANNEL_ID", "").strip(),
        log_paths=DEFAULT_LOG_PATHS,
        verify_live=verify_live,
    )
    cf_probe, cf_alerts = probe_cloudflare_neurons(
        account_id=os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip(),
        api_token=os.getenv("CLOUDFLARE_API_TOKEN", "").strip(),
        image_model=os.getenv("CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell").strip(),
        log_paths=DEFAULT_LOG_PATHS,
        verify_live=verify_live,
    )
    gem_probe, gem_alerts = probe_gemini_quota(
        api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        free_tier_only=is_free_tier_only(),
        log_paths=DEFAULT_LOG_PATHS,
        verify_live=verify_live,
    )

    report = build_health_summary(
        channel="tiny_genius",
        probes={
            "meta": meta_probe,
            "youtube": yt_probe,
            "cloudflare": cf_probe,
            "gemini": gem_probe,
        },
        probe_alerts=meta_alerts + yt_alerts + cf_alerts + gem_alerts,
    )
    if persist:
        report["persisted"] = _persist_tiny_genius_health(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius token expiry & free-tier quota health monitor")
    parser.add_argument("--live", action="store_true", help="Run live API checks against Meta, YouTube, Cloudflare, Gemini")
    parser.add_argument("--offline", action="store_true", help="Check local files & 24h logs only (no network calls)")
    parser.add_argument("--persist", action="store_true", help="Persist non-secret summary to data/token_health.json & Supabase")
    parser.add_argument("--json", action="store_true", help="Print full redacted JSON report")
    args = parser.parse_args()

    verify_live = not args.offline
    report = run_token_health_check(verify_live=verify_live, persist=args.persist)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    print(f"Tiny Genius Token & Quota Health ({report['checked_at']}): {report['overall_status'].upper()}")
    for svc in ("meta", "youtube", "cloudflare", "gemini"):
        p = report["probes"][svc]
        print(f"  - {svc:10s} [{p['status'].upper():12s}] {p['detail']}")
    if report["alerts"]:
        print(f"Alerts ({len(report['alerts'])}):")
        for alert in report["alerts"]:
            print(f"  * [{alert['severity'].upper()}] {alert['service']}: {alert['message']}")


if __name__ == "__main__":
    main()
