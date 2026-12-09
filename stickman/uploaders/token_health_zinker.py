"""Isolated token expiry & free-tier quota health monitor for Zinker.

Strictly reads ZINKER_* settings via `stickman.config.get_zinker_setting` and
persists non-secret alert summaries to `stickman/data/token_health.json`,
`zinker_v2/logs/zinker_v2_events.jsonl`, `zinker_pipeline_runs`, and
`zinker_config` (never touching Tiny Genius databases or credentials).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stickman.config import DATA_DIR, get_ist_now, get_zinker_setting, load_zinker_env  # noqa: E402
from stickman.uploaders.auth_check import (  # noqa: E402
    DEFAULT_ZINKER_SECRETS_REL,
    DEFAULT_ZINKER_TOKEN_REL,
    _read_tiny_genius_env_value,
    check_zinker_env_vars,
    resolve_repo_path,
)
from uploaders.token_health import (  # noqa: E402
    build_health_summary,
    probe_cloudflare_neurons,
    probe_gemini_quota,
    probe_meta_token,
    probe_youtube_oauth,
    redact_secrets,
)

ZINKER_HEALTH_FILE = DATA_DIR / "token_health.json"
ZINKER_INSIGHTS_FILE = DATA_DIR / "insights_history.json"
ZINKER_LOG_PATHS = [REPO_ROOT / "zinker_v2" / "logs" / "zinker_v2_events.jsonl"]


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _persist_zinker_health(report: dict[str, Any]) -> dict[str, bool]:
    """Persist non-secret Zinker alert summary locally, in Zinker logs, and in Zinker Supabase."""
    persisted = {"local_json": False, "zinker_log": False, "zinker_runs": False, "zinker_config": False}
    try:
        _save_json_atomic(ZINKER_HEALTH_FILE, report)
        persisted["local_json"] = True
    except Exception:
        pass

    probes = report.get("probes") or {}
    meta_p = probes.get("meta") or {}
    yt_p = probes.get("youtube") or {}
    cf_p = probes.get("cloudflare") or {}
    gem_p = probes.get("gemini") or {}
    summary_payload = {
        "channel": "zinker",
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

    z_status = "ok" if report.get("overall_status") == "ok" else "warning"
    try:
        ev_file = ZINKER_LOG_PATHS[0]
        ev_file.parent.mkdir(parents=True, exist_ok=True)
        ev_line = redact_secrets(
            json.dumps(
                {
                    "timestamp": get_ist_now().isoformat(timespec="seconds"),
                    "event_type": "token_health.check",
                    "episode_id": None,
                    "slot": None,
                    "status": z_status,
                    "details": summary_payload,
                },
                ensure_ascii=False,
            )
        )
        with open(ev_file, "a", encoding="utf-8") as fh:
            fh.write(ev_line + "\n")
        persisted["zinker_log"] = True
    except Exception:
        pass

    try:
        from stickman.uploaders.supabase_zinker import DEFAULT_TIMEOUT, _auth_headers, _cfg, record_zinker_run

        record_zinker_run("token_health.check", None, None, z_status, summary_payload)
        persisted["zinker_runs"] = True

        headers, _ = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
        if headers is not None:
            c = _cfg()
            existing_cfg: dict[str, Any] = {}
            r_get = requests.get(
                f"{c['url']}/rest/v1/zinker_config",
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
                f"{c['url']}/rest/v1/zinker_config",
                params={"on_conflict": "id"},
                headers=headers,
                json=[{"id": "default", "channel_name": "Zinker", "config": existing_cfg}],
                timeout=DEFAULT_TIMEOUT,
            )
            persisted["zinker_config"] = bool(r_post.ok)
    except Exception:
        pass

    return persisted


def run_zinker_token_health_check(verify_live: bool = True, persist: bool = True) -> dict[str, Any]:
    """Run isolated Zinker token expiry & free-tier quota checks without printing secrets."""
    load_zinker_env()
    env_rep = check_zinker_env_vars()
    extra_alerts: list[dict[str, Any]] = []
    if not env_rep.get("isolated", True):
        for col in env_rep.get("isolation_collisions") or []:
            extra_alerts.append(
                {
                    "service": "isolation",
                    "severity": "critical",
                    "code": "zinker_credential_collision",
                    "message": f"Channel isolation collision: {col}",
                    "action": "Assign dedicated ZINKER_* credentials in stickman/.env.",
                }
            )

    sec_path = resolve_repo_path(
        get_zinker_setting("ZINKER_YOUTUBE_CLIENT_SECRETS_FILE", DEFAULT_ZINKER_SECRETS_REL),
        DEFAULT_ZINKER_SECRETS_REL,
    )
    tok_path = resolve_repo_path(
        get_zinker_setting("ZINKER_YOUTUBE_TOKEN_FILE", DEFAULT_ZINKER_TOKEN_REL),
        DEFAULT_ZINKER_TOKEN_REL,
    )
    tg_channel_id = (
        _read_tiny_genius_env_value("TINY_GENIUS_YOUTUBE_CHANNEL_ID")
        or _read_tiny_genius_env_value("YOUTUBE_CHANNEL_ID")
    )

    meta_probe, meta_alerts = probe_meta_token(
        meta_token=get_zinker_setting("ZINKER_META_ACCESS_TOKEN", ""),
        ig_user_id=get_zinker_setting("ZINKER_IG_USER_ID", ""),
        fb_page_id=get_zinker_setting("ZINKER_FB_PAGE_ID", ""),
        app_id=get_zinker_setting("ZINKER_META_APP_ID", ""),
        app_secret=get_zinker_setting("ZINKER_META_APP_SECRET", ""),
        expires_at_hint=get_zinker_setting("ZINKER_META_TOKEN_EXPIRES_AT", ""),
        insights_file=ZINKER_INSIGHTS_FILE,
        verify_live=verify_live,
    )
    yt_probe, yt_alerts = probe_youtube_oauth(
        secrets_path=sec_path,
        token_path=tok_path,
        expected_channel_id=get_zinker_setting("ZINKER_YOUTUBE_CHANNEL_ID", ""),
        forbidden_channel_id=tg_channel_id,
        log_paths=ZINKER_LOG_PATHS,
        verify_live=verify_live,
    )
    cf_probe, cf_alerts = probe_cloudflare_neurons(
        account_id=get_zinker_setting("ZINKER_CLOUDFLARE_ACCOUNT_ID", ""),
        api_token=get_zinker_setting("ZINKER_CLOUDFLARE_API_TOKEN", ""),
        image_model=get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell"),
        log_paths=ZINKER_LOG_PATHS,
        verify_live=verify_live,
    )
    free_tier_only = get_zinker_setting("ZINKER_FREE_TIER_ONLY", "true").lower() in {"1", "true", "yes"}
    gem_probe, gem_alerts = probe_gemini_quota(
        api_key=get_zinker_setting("ZINKER_GEMINI_API_KEY", ""),
        free_tier_only=free_tier_only,
        log_paths=ZINKER_LOG_PATHS,
        verify_live=verify_live,
    )

    report = build_health_summary(
        channel="zinker",
        probes={
            "meta": meta_probe,
            "youtube": yt_probe,
            "cloudflare": cf_probe,
            "gemini": gem_probe,
        },
        extra_alerts=extra_alerts,
        probe_alerts=meta_alerts + yt_alerts + cf_alerts + gem_alerts,
    )
    report["isolated"] = bool(env_rep.get("isolated", True))
    if persist:
        report["persisted"] = _persist_zinker_health(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker isolated token expiry & free-tier quota health monitor")
    parser.add_argument("--live", action="store_true", help="Run live API checks using ZINKER_* credentials")
    parser.add_argument("--offline", action="store_true", help="Check local files & 24h logs only")
    parser.add_argument("--persist", action="store_true", help="Persist non-secret summary to stickman/data/token_health.json & Zinker Supabase")
    parser.add_argument("--json", action="store_true", help="Print full redacted JSON report")
    args = parser.parse_args()

    verify_live = not args.offline
    report = run_zinker_token_health_check(verify_live=verify_live, persist=args.persist)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    print(f"Zinker Token & Quota Health ({report['checked_at']}): {report['overall_status'].upper()} (isolated={report['isolated']})")
    for svc in ("meta", "youtube", "cloudflare", "gemini"):
        p = report["probes"][svc]
        print(f"  - {svc:10s} [{p['status'].upper():12s}] {p['detail']}")
    if report["alerts"]:
        print(f"Alerts ({len(report['alerts'])}):")
        for alert in report["alerts"]:
            print(f"  * [{alert['severity'].upper()}] {alert['service']}: {alert['message']}")


if __name__ == "__main__":
    main()
