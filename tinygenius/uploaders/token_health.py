"""Proactive token expiry & free-tier quota health monitor for Tiny Genius.

Delegates probe helpers and monitoring to `core.telemetry.TokenHealthMonitor`
while preserving all public functions (`probe_meta_token`, `probe_youtube_oauth`,
`probe_cloudflare_neurons`, `probe_gemini_quota`, `build_health_summary`,
`redact_secrets`, `run_token_health_check`) and CLI flags (`--live`, `--offline`,
`--persist`, `--json`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelRegistry  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from core.telemetry import (  # noqa: E402
    EST_NEURONS_PER_SCENE,
    EST_SCENES_PER_EPISODE,
    TokenHealthMonitor,
    build_health_summary,
    probe_cloudflare_neurons as _core_probe_cloudflare_neurons,
    probe_gemini_quota,
    probe_meta_token,
    probe_youtube_oauth as _core_probe_youtube_oauth,
    redact_secrets as _core_redact_secrets,
)

CLOUDFLARE_DAILY_NEURON_LIMIT = 10000
DEFAULT_HEALTH_FILE = ROOT_DIR / "data" / "token_health.json"
DEFAULT_INSIGHTS_FILE = ROOT_DIR / "data" / "insights_history.json"
DEFAULT_LOG_PATHS = [
    ROOT_DIR / "logs" / "tiny_genius_events.jsonl",
    ROOT_DIR / "logs" / "pipeline_events.jsonl",
]


def get_ist_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Redact environment secrets, explicit secret values, and known token patterns."""
    candidates: list[str] = list(extra_secrets or [])
    for env_k, env_v in os.environ.items():
        if any(tag in env_k.upper() for tag in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CLOUDINARY_URL")):
            if env_v and len(env_v.strip()) >= 6:
                candidates.append(env_v.strip())
    return _core_redact_secrets(text, extra_secrets=candidates)


def probe_youtube_oauth(
    secrets_path: Path,
    token_path: Path,
    expected_channel_id: str = "",
    forbidden_channel_id: str = "",
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
    *,
    forbidden_channel_ids: list[str] | None = None,
    extra_secrets: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Verify YouTube OAuth client secrets, refresh_token health, scope, and quota logs."""
    forbidden: list[str] = list(forbidden_channel_ids or [])
    if forbidden_channel_id and forbidden_channel_id not in forbidden:
        forbidden.append(forbidden_channel_id)
    return _core_probe_youtube_oauth(
        secrets_path=secrets_path,
        token_path=token_path,
        expected_channel_id=expected_channel_id,
        forbidden_channel_ids=forbidden or None,
        log_paths=log_paths,
        verify_live=verify_live,
        extra_secrets=extra_secrets,
    )


def probe_cloudflare_neurons(
    account_id: str,
    api_token: str,
    image_model: str = "@cf/black-forest-labs/flux-1-schnell",
    log_paths: list[Path] | None = None,
    verify_live: bool = True,
    *,
    daily_limit: int = CLOUDFLARE_DAILY_NEURON_LIMIT,
    extra_secrets: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Check Cloudflare Workers AI 24h free-tier neuron usage & token status."""
    return _core_probe_cloudflare_neurons(
        account_id=account_id,
        api_token=api_token,
        image_model=image_model,
        daily_limit=daily_limit,
        log_paths=log_paths,
        verify_live=verify_live,
        extra_secrets=extra_secrets,
    )


def run_token_health_check(verify_live: bool = True, persist: bool = True) -> dict[str, Any]:
    """Run all 4 Tiny Genius token & free-tier quota checks cleanly via `TokenHealthMonitor`."""
    from tinygenius.daily_runner import load_env

    load_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = ChannelRegistry.load("tiny_genius", repo_root=REPO_ROOT)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    store = ChannelSupabaseStore(cfg)
    monitor = TokenHealthMonitor(cfg, lock, store)
    return monitor.check(verify_live=verify_live, persist=persist)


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


__all__ = [
    "CLOUDFLARE_DAILY_NEURON_LIMIT",
    "DEFAULT_HEALTH_FILE",
    "DEFAULT_INSIGHTS_FILE",
    "DEFAULT_LOG_PATHS",
    "EST_NEURONS_PER_SCENE",
    "EST_SCENES_PER_EPISODE",
    "build_health_summary",
    "get_ist_now",
    "main",
    "probe_cloudflare_neurons",
    "probe_gemini_quota",
    "probe_meta_token",
    "probe_youtube_oauth",
    "redact_secrets",
    "run_token_health_check",
]

if __name__ == "__main__":
    main()
