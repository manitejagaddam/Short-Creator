"""Best-time-to-post cron slot optimizer & playlist end-link readiness auditor.

Reads `core/channels/*/channel.yaml` dynamically via `ChannelRegistry.load_all()` and
delegates analysis & persistence to `core.telemetry.SlotOptimizer`.
Preserves all existing CLI flags (`--recommend`, `--channel`, `--persist`, `--json`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.config import ChannelConfig, ChannelRegistry  # noqa: E402
from core.telemetry import (  # noqa: E402
    IST_TZ,
    US_ET_TZ,
    US_PT_TZ,
    SlotOptimizer as CoreSlotOptimizer,
    _ist_to_us_label,
)


def _slots_dict_from_cfg(cfg: ChannelConfig) -> dict[str, dict[str, Any]]:
    return {
        skey: {
            "publish_time_ist": sdef.time_ist,
            "current_cron_utc": sdef.cron_utc,
            "recommended_cron_utc": sdef.cron_utc,
            "audience_window": sdef.audience_window,
            "prior_weight": float(sdef.prior_weight),
        }
        for skey, sdef in cfg.slots.items()
    }


def _enrich_window_tz(win: dict[str, Any]) -> dict[str, Any]:
    if win.get("us_et") and win.get("us_pt"):
        return win
    raw_ist = str(win.get("ist") or "12:00").replace("IST", "").strip()
    try:
        hh, mm = (int(x) for x in raw_ist.split(":", 1))
    except Exception:
        hh, mm = 12, 0
    base_ist = dt.datetime(2026, 12, 9, hh, mm, tzinfo=IST_TZ)
    et = base_ist.astimezone(US_ET_TZ).strftime("%H:%M EST")
    pt = base_ist.astimezone(US_PT_TZ).strftime("%H:%M PST")
    enriched = dict(win)
    enriched.setdefault("us_et", et)
    enriched.setdefault("us_pt", pt)
    return enriched


def analyze_all_slots(channel: str = "both") -> dict[str, Any]:
    """Analyze registered channel slots via `ChannelRegistry.load_all()` & `core.telemetry.SlotOptimizer`."""
    configs = ChannelRegistry.load_all(repo_root=ROOT_DIR)
    optimizer = CoreSlotOptimizer(configs)
    target_slug = "all" if channel in ("both", "all", "") else channel
    report = optimizer.recommend(channel_slug=target_slug, persist=False)

    for ch_data in (report.get("channels") or {}).values():
        wins = ch_data.get("recommended_ist_us_windows") or []
        ch_data["recommended_ist_us_windows"] = [_enrich_window_tz(w) for w in wins]
    return report


def persist_slot_recommendations(report: dict[str, Any]) -> dict[str, Any]:
    """Persist slot recommendations per isolated channel via `core.telemetry.SlotOptimizer`."""
    configs = ChannelRegistry.load_all(repo_root=ROOT_DIR)
    optimizer = CoreSlotOptimizer(configs)
    return optimizer.persist(report)


def _print_recommendations(report: dict[str, Any]) -> None:
    print(f"Slot & Peak IST/US Window Optimizer ({report['generated_at']})")
    for ch_key, ch_data in (report.get("channels") or {}).items():
        display = ch_data.get("display_name") or ch_key
        quota = ch_data.get("daily_quota") or len(ch_data.get("slot_rankings") or [])
        print(
            f"\n=== {display} ({quota}x/day) | samples={ch_data['sample_count']} "
            f"| confidence={ch_data['confidence']} ==="
        )
        print("Ranked Slots:")
        for idx, s in enumerate(ch_data.get("slot_rankings") or [], start=1):
            w_label = s.get("window_label") or _ist_to_us_label(str(s.get("publish_time_ist") or "12:00"))
            print(
                f"  {idx}. {s['slot']:15s} | {w_label} | idx={s['composite_index']:5.1f} "
                f"| n={s['samples']:2d} | avg_views={s['avg_views']:6.1f} | cron='{s['recommended_cron_utc']}'"
            )
        peaks = ch_data.get("observed_hourly_peaks") or []
        if peaks:
            print("Observed Upload Hour Peaks (IST -> US):")
            for pk in peaks[:3]:
                print(
                    f"  - {pk['window_label']} | n={pk['samples']} | avg_views={pk['avg_views']} "
                    f"| avg_score={pk['avg_score']} | alt_cron='{pk['suggested_cron_utc']}'"
                )
        print("Recommended Peak IST/US Windows:")
        for win in ch_data.get("recommended_ist_us_windows") or []:
            w_enr = _enrich_window_tz(win)
            print(
                f"  * {w_enr['window']}: {w_enr['ist']} ({w_enr['us_et']} / {w_enr['us_pt']}) "
                f"-> slots={w_enr['recommended_slots']} cron={w_enr['cron_utc']}"
            )
        pl = ch_data.get("playlist_end_linking_readiness") or {}
        print(
            f"Playlist End-Linking Readiness: {pl.get('playlists_with_youtube_id')}/{pl.get('playlists_count')} "
            f"YT playlists active, {pl.get('uploaded_with_playlist_id')}/{pl.get('uploaded_episodes')} "
            f"uploaded eps mapped ({pl.get('playlist_coverage_pct')}%), "
            f"{pl.get('sequential_next_links_ready')} sequential Next-Part chains ready"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-channel cron slot optimizer via ChannelRegistry")
    parser.add_argument("--recommend", action="store_true", help="Analyze insights & recommend peak IST/US upload windows")
    parser.add_argument(
        "--channel",
        type=str,
        default="both",
        help="Target channel slug, 'tiny_genius', 'zinker', or 'both'/'all' (default: both)",
    )
    parser.add_argument("--persist", action="store_true", help="Persist non-secret recommendations JSON/Supabase")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    args = parser.parse_args()

    if not args.recommend and not args.json and not args.persist:
        parser.print_help()
        return

    report = analyze_all_slots(channel=args.channel)
    if args.persist:
        report["persisted"] = persist_slot_recommendations(report)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _print_recommendations(report)


__all__ = [
    "IST_TZ",
    "US_ET_TZ",
    "US_PT_TZ",
    "_slots_dict_from_cfg",
    "analyze_all_slots",
    "main",
    "persist_slot_recommendations",
]

if __name__ == "__main__":
    main()
