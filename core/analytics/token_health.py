from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

import requests

from core.analytics.common import (
    CLOUDFLARE_GRAPHQL_URL,
    CLOUDFLARE_VERIFY_URL,
    EST_NEURONS_PER_SCENE,
    EST_SCENES_PER_EPISODE,
    GEMINI_MODELS_URL,
    GOOGLE_TOKEN_URL,
    YOUTUBE_CHANNELS_URL,
    _cfg_secret_values,
    _iter_recent_jsonl_events,
    _load_json_safe,
    _redact_obj,
    _save_json_atomic,
    _youtube_reauth_command,
    redact_secrets,
)
from core.auth import ChannelLockValidator
from core.config import ChannelConfig
from core.shared.util import GRAPH_API_BASE
from core.shared.util import channel_now as _channel_now
from core.shared.util import parse_iso_dt as _parse_iso_dt
from core.shared.youtube_core import (
    load_client_config,
    token_has_analytics_scope,
    token_has_comment_scope,
)
from core.storage import BaseSupabaseStore, ChannelSupabaseStore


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
