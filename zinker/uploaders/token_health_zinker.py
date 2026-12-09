"""Isolated token expiry & free-tier quota health monitor for Zinker.

Delegates all Meta, YouTube, Cloudflare, Gemini, and N-way isolation probes
and persistence to `core.telemetry.TokenHealthMonitor` while preserving
`run_zinker_token_health_check` and all CLI flags (`--live`, `--offline`,
`--persist`, `--json`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.auth import ChannelLockValidator  # noqa: E402
from core.config import ChannelRegistry  # noqa: E402
from core.storage import ChannelSupabaseStore  # noqa: E402
from core.telemetry import TokenHealthMonitor  # noqa: E402
from zinker.config import DATA_DIR, load_zinker_env  # noqa: E402

ZINKER_HEALTH_FILE = DATA_DIR / "token_health.json"
ZINKER_INSIGHTS_FILE = DATA_DIR / "insights_history.json"
ZINKER_LOG_PATHS = [
    REPO_ROOT / "zinker" / "logs" / "zinker_v2_events.jsonl",
    REPO_ROOT / "zinker" / "logs" / "zinker_events.jsonl",
]


def run_zinker_token_health_check(verify_live: bool = True, persist: bool = True) -> dict[str, Any]:
    """Run isolated Zinker token expiry & free-tier quota checks without printing secrets."""
    load_zinker_env()
    registry = ChannelRegistry.load_all(repo_root=REPO_ROOT)
    cfg = next((c for c in registry if c.slug == "zinker"), None) or ChannelRegistry.load(
        "zinker", repo_root=REPO_ROOT
    )
    if all(c.slug != cfg.slug for c in registry):
        registry.append(cfg)
    lock = ChannelLockValidator(cfg, registry, repo_root=REPO_ROOT)
    store = ChannelSupabaseStore(cfg)
    monitor = TokenHealthMonitor(cfg, lock, store=store)
    return monitor.check(verify_live=verify_live, persist=persist)


def main() -> None:
    parser = argparse.ArgumentParser(description="Zinker isolated token expiry & free-tier quota health monitor")
    parser.add_argument("--live", action="store_true", help="Run live API checks using ZINKER_* credentials")
    parser.add_argument("--offline", action="store_true", help="Check local files & 24h logs only")
    parser.add_argument(
        "--persist",
        action="store_true",
        help="Persist non-secret summary to zinker/data/token_health.json & Zinker Supabase",
    )
    parser.add_argument("--json", action="store_true", help="Print full redacted JSON report")
    args = parser.parse_args()

    verify_live = not args.offline
    report = run_zinker_token_health_check(verify_live=verify_live, persist=args.persist)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    print(
        f"Zinker Token & Quota Health ({report['checked_at']}): "
        f"{report['overall_status'].upper()} (isolated={report['isolated']})"
    )
    for svc in ("meta", "youtube", "cloudflare", "gemini"):
        p = report["probes"][svc]
        print(f"  - {svc:10s} [{p['status'].upper():12s}] {p['detail']}")
    if report["alerts"]:
        print(f"Alerts ({len(report['alerts'])}):")
        for alert in report["alerts"]:
            print(f"  * [{alert['severity'].upper()}] {alert['service']}: {alert['message']}")


if __name__ == "__main__":
    main()
