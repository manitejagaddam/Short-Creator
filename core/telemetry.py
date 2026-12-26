"""Multi-channel token health, closed-loop analytics, and dynamic slot optimization.

Strictly credential-isolated: reads configuration, secrets, and storage targets
only from injected `ChannelConfig`, `ChannelLockValidator`, `CreativePlugin`, and
`BaseSupabaseStore` instances — never reading `os.environ` directly or hardcoding
per-channel slot/credential dicts.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from core.analytics.collector import BaseAnalyticsCollector as BaseAnalyticsCollector
from core.analytics.collector import _clamp_avg_view_pct as _clamp_avg_view_pct
from core.analytics.collector import _extract_yt_id as _extract_yt_id
from core.analytics.collector import _normalize_title_key as _normalize_title_key
from core.analytics.common import _CHANNEL_YT_AUTH_COMMANDS as _CHANNEL_YT_AUTH_COMMANDS
from core.analytics.common import CLOUDFLARE_GRAPHQL_URL as CLOUDFLARE_GRAPHQL_URL
from core.analytics.common import CLOUDFLARE_VERIFY_URL as CLOUDFLARE_VERIFY_URL
from core.analytics.common import EST_NEURONS_PER_SCENE as EST_NEURONS_PER_SCENE
from core.analytics.common import EST_SCENES_PER_EPISODE as EST_SCENES_PER_EPISODE
from core.analytics.common import GEMINI_MODELS_URL as GEMINI_MODELS_URL
from core.analytics.common import GOOGLE_TOKEN_URL as GOOGLE_TOKEN_URL
from core.analytics.common import US_ET_TZ as US_ET_TZ
from core.analytics.common import US_PT_TZ as US_PT_TZ
from core.analytics.common import YOUTUBE_CHANNELS_URL as YOUTUBE_CHANNELS_URL
from core.analytics.common import YT_ANALYTICS_URL as YT_ANALYTICS_URL
from core.analytics.common import _cfg_secret_values as _cfg_secret_values
from core.analytics.common import _iter_recent_jsonl_events as _iter_recent_jsonl_events
from core.analytics.common import _load_json_safe as _load_json_safe
from core.analytics.common import _redact_obj as _redact_obj
from core.analytics.common import _save_json_atomic as _save_json_atomic
from core.analytics.common import _youtube_reauth_command as _youtube_reauth_command
from core.analytics.common import redact_secrets as redact_secrets
from core.analytics.slot_optimizer import SlotOptimizer as SlotOptimizer
from core.analytics.slot_optimizer import (
    _compute_playlist_readiness as _compute_playlist_readiness,
)
from core.analytics.slot_optimizer import _hhmm_to_minutes as _hhmm_to_minutes
from core.analytics.slot_optimizer import _ist_hour_to_cron_utc as _ist_hour_to_cron_utc
from core.analytics.slot_optimizer import _ist_to_us_label as _ist_to_us_label
from core.analytics.slot_optimizer import _minutes_to_hhmm as _minutes_to_hhmm
from core.analytics.slot_optimizer import _score_metric as _score_metric
from core.analytics.token_health import TokenHealthMonitor as TokenHealthMonitor
from core.analytics.token_health import build_health_summary as build_health_summary
from core.analytics.token_health import (
    probe_cloudflare_neurons as probe_cloudflare_neurons,
)
from core.analytics.token_health import probe_gemini_quota as probe_gemini_quota
from core.analytics.token_health import probe_meta_token as probe_meta_token
from core.analytics.token_health import probe_youtube_oauth as probe_youtube_oauth
from core.analytics.weekly_report import (
    SundayAnalyticsReporter as SundayAnalyticsReporter,
)
from core.analytics.weekly_report import _save_text_atomic as _save_text_atomic
from core.analytics.weekly_report import (
    emit_github_step_summary as emit_github_step_summary,
)
from core.auth import ChannelLockValidator
from core.config import ChannelRegistry
from core.plugins.base import CreativePlugin
from core.shared.util import GRAPH_API_BASE as GRAPH_API_BASE
from core.shared.util import IST_TZ as IST_TZ
from core.shared.util import channel_now as _channel_now  # noqa: F401  # re-exported for core.engagement
from core.shared.util import resolve_plugin_class as _util_resolve_plugin_class
from core.shared.youtube_core import (
    YT_API_BASE as YT_API_BASE,
)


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
