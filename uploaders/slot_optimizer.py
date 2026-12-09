"""Best-time-to-post cron slot optimizer & playlist end-link readiness auditor.

Supports Priority 4.1 (Peak IST + US window correlation for Tiny Genius 6x/day
and Zinker 3x/day) and Priority 4.2 (playlist coverage & sequential next-part
readiness) while keeping Tiny Genius and Zinker data strictly isolated.

Usage:
    python uploaders/slot_optimizer.py --recommend
    python uploaders/slot_optimizer.py --recommend --channel tiny_genius --json
    python uploaders/slot_optimizer.py --recommend --persist
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

IST_TZ = dt.timezone(dt.timedelta(hours=5, minutes=30))
US_ET_TZ = dt.timezone(dt.timedelta(hours=-5))
US_PT_TZ = dt.timezone(dt.timedelta(hours=-8))

TINY_GENIUS_SLOTS: dict[str, dict[str, Any]] = {
    "slot_1_0730": {
        "publish_time_ist": "07:30",
        "current_cron_utc": "4 2 * * *",
        "recommended_cron_utc": "4 2 * * *",
        "audience_window": "India early-morning school prep + US evening family (21:00 EST / 18:00 PST)",
        "prior_weight": 0.85,
    },
    "slot_2_1030": {
        "publish_time_ist": "10:30",
        "current_cron_utc": "4 5 * * *",
        "recommended_cron_utc": "4 5 * * *",
        "audience_window": "India mid-morning parents/preschool + US late evening (00:00 EST / 21:00 PST)",
        "prior_weight": 0.72,
    },
    "slot_3_1330": {
        "publish_time_ist": "13:30",
        "current_cron_utc": "4 8 * * *",
        "recommended_cron_utc": "4 8 * * *",
        "audience_window": "India afternoon post-school transition (13:30 IST / 03:00 EST)",
        "prior_weight": 0.65,
    },
    "slot_4_1630": {
        "publish_time_ist": "16:30",
        "current_cron_utc": "4 11 * * *",
        "recommended_cron_utc": "14 11 * * *",
        "audience_window": "India after-school snack/screen peak + US East early morning (06:00 EST)",
        "prior_weight": 0.88,
    },
    "slot_5_1900": {
        "publish_time_ist": "19:00",
        "current_cron_utc": "34 13 * * *",
        "recommended_cron_utc": "34 13 * * *",
        "audience_window": "India prime family evening + US East morning wakeup (08:30 EST / 05:30 PST)",
        "prior_weight": 0.96,
    },
    "slot_6_2100": {
        "publish_time_ist": "21:00",
        "current_cron_utc": "34 15 * * *",
        "recommended_cron_utc": "34 15 * * *",
        "audience_window": "India bedtime curiosity storytime + US morning peak (10:30 EST / 07:30 PST)",
        "prior_weight": 0.94,
    },
}

ZINKER_SLOTS: dict[str, dict[str, Any]] = {
    "morning_0900": {
        "publish_time_ist": "09:00",
        "current_cron_utc": "17 3 * * *",
        "recommended_cron_utc": "17 3 * * *",
        "audience_window": "India morning commute + US prime evening (22:30 EST / 19:30 PST)",
        "prior_weight": 0.86,
    },
    "afternoon_1430": {
        "publish_time_ist": "14:30",
        "current_cron_utc": "47 8 * * *",
        "recommended_cron_utc": "17 11 * * *",
        "audience_window": "India afternoon break / post-class scroll (16:45 IST alt vs 14:30 IST)",
        "prior_weight": 0.80,
    },
    "evening_2000": {
        "publish_time_ist": "20:00",
        "current_cron_utc": "47 14 * * *",
        "recommended_cron_utc": "47 14 * * *",
        "audience_window": "India peak evening comedy + US morning (09:30 EST / 06:30 PST)",
        "prior_weight": 0.95,
    },
}


def _load_json_safe(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _parse_iso_dt(raw: str | None) -> dt.datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        norm = text.replace("Z", "+00:00")
        if re.search(r"[+-]\d{4}$", norm):
            norm = f"{norm[:-2]}:{norm[-2:]}"
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed
    except Exception:
        return None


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
    """Convert an IST hour:minute into a staggered GitHub Actions UTC cron expression."""
    # Avoid :00 and :30 queue congestion by nudging minute to :04/:17/:34/:47
    safe_min = minute_ist if minute_ist not in (0, 30) else minute_ist + 4
    sample_ist = dt.datetime(2026, 12, 9, hour_ist % 24, safe_min % 60, tzinfo=IST_TZ)
    utc_dt = sample_ist.astimezone(dt.timezone.utc)
    return f"{utc_dt.minute} {utc_dt.hour} * * *"


def _normalize_tg_slot(ep: dict[str, Any]) -> str:
    slot = str(ep.get("slot") or "").strip()
    if slot in TINY_GENIUS_SLOTS:
        return slot
    pub_ist = str(ep.get("publish_time_ist") or "").strip()
    by_time = {
        "07:30": "slot_1_0730",
        "10:30": "slot_2_1030",
        "13:30": "slot_3_1330",
        "16:30": "slot_4_1630",
        "19:00": "slot_5_1900",
        "21:00": "slot_6_2100",
    }
    if pub_ist in by_time:
        return by_time[pub_ist]
    if slot == "morning":
        return "slot_1_0730"
    if slot == "afternoon":
        return "slot_2_1030"
    return "slot_1_0730"


def _fetch_tg_episode_analytics() -> list[dict[str, Any]]:
    """Fetch Tiny Genius `public.episode_analytics` rows if Supabase is configured (non-fatal)."""
    try:
        from uploaders.supabase_store import DEFAULT_TIMEOUT, _auth_headers, _cfg

        headers, _ = _auth_headers()
        c = _cfg()
        if not c["url"]:
            return []
        if headers is None:
            key = c["pub_key"] or c["secret_key"]
            if not key:
                return []
            headers = {"apikey": key, "Authorization": f"Bearer {key}"}
        resp = requests.get(
            f"{c['url']}/rest/v1/episode_analytics",
            params={"select": "episode_id,platform,views,likes,comments,avg_view_percentage,fetched_at"},
            headers=headers,
            timeout=DEFAULT_TIMEOUT,
        )
        if resp.ok and isinstance(resp.json(), list):
            return resp.json()
    except Exception:
        pass
    return []


def _extract_yt_id(url: str | None) -> str:
    raw = str(url or "").strip()
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else ""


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


def _score_metric(views: int, likes: int, comments: int, shares: int = 0, saved: int = 0, avg_view_pct: float | None = None) -> float:
    base = float(views) + 8.0 * float(likes) + 20.0 * float(comments) + 25.0 * float(shares + saved)
    if avg_view_pct is not None and avg_view_pct > 0:
        base += float(avg_view_pct) * 2.0
    return round(base, 2)


def _analyze_channel(
    channel_name: str,
    slot_defs: dict[str, dict[str, Any]],
    episodes: list[dict[str, Any]],
    playlists_doc: dict[str, Any],
    insights_doc: dict[str, Any],
    analytics_rows: list[dict[str, Any]],
    slot_normalizer,
) -> dict[str, Any]:
    ep_by_id: dict[int, dict[str, Any]] = {}
    ep_by_yt: dict[str, dict[str, Any]] = {}
    for ep in episodes:
        if ep.get("episode_id") is not None:
            ep_by_id[int(ep["episode_id"])] = ep
        yid = _extract_yt_id(ep.get("youtube_url"))
        if yid:
            ep_by_yt[yid] = ep

    slot_buckets: dict[str, dict[str, Any]] = {
        slot_key: {
            "slot": slot_key,
            "publish_time_ist": cfg["publish_time_ist"],
            "window_label": _ist_to_us_label(cfg["publish_time_ist"]),
            "current_cron_utc": cfg["current_cron_utc"],
            "audience_window": cfg["audience_window"],
            "prior_weight": cfg["prior_weight"],
            "samples": 0,
            "views": 0,
            "likes": 0,
            "comments": 0,
            "avg_view_percentages": [],
            "total_score": 0.0,
        }
        for slot_key, cfg in slot_defs.items()
    }
    hour_buckets: dict[int, dict[str, Any]] = {}
    seen_records: set[tuple[str, str]] = set()

    def _record_observation(
        source_key: str,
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
            s_key = slot_normalizer(ep)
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

    # 1. Supabase episode_analytics (Tiny Genius)
    for row in analytics_rows:
        ep_id = row.get("episode_id")
        platform = str(row.get("platform") or "youtube")
        ep = ep_by_id.get(int(ep_id)) if ep_id is not None else None
        pub_dt = None
        if ep and ep.get("publish_time_ist"):
            try:
                d_str = str(ep.get("scheduled_date") or "2026-12-07")
                pub_dt = dt.datetime.fromisoformat(f"{d_str}T{ep['publish_time_ist']}:00+05:30")
            except Exception:
                pub_dt = None
        _record_observation(
            (platform, f"ep_{ep_id}_{platform}"),
            ep,
            pub_dt,
            int(row.get("views") or 0),
            int(row.get("likes") or 0),
            int(row.get("comments") or 0),
            avg_view_pct=float(row["avg_view_percentage"]) if row.get("avg_view_percentage") is not None else None,
        )

    # 2. Local insights_history.json (YouTube + IG + FB)
    for v in (insights_doc.get("youtube") or {}).get("videos") or []:
        vid = str(v.get("video_id") or "")
        ep_id = v.get("episode_id")
        ep = ep_by_id.get(int(ep_id)) if ep_id is not None else ep_by_yt.get(vid)
        pub_dt = _parse_iso_dt(v.get("published_at"))
        _record_observation(
            ("youtube", vid or f"ep_{ep_id}"),
            ep,
            pub_dt,
            int(v.get("views") or 0),
            int(v.get("likes") or 0),
            int(v.get("comments") or 0),
        )

    for m in (insights_doc.get("instagram") or {}).get("media") or []:
        mid = str(m.get("media_id") or "")
        ep_id = m.get("episode_id")
        ep = ep_by_id.get(int(ep_id)) if ep_id is not None else None
        pub_dt = _parse_iso_dt(m.get("timestamp"))
        reach_or_plays = max(int(m.get("reach") or 0), int(m.get("plays") or 0))
        _record_observation(
            ("instagram", mid or f"ep_{ep_id}"),
            ep,
            pub_dt,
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
        _record_observation(
            ("facebook", fvid or f"ep_{ep_id}"),
            ep,
            None,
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

    # Blend observed performance (weight scales with sample size) with IST/US audience priors
    obs_blend_weight = min(0.75, total_samples / 24.0) if total_samples > 0 else 0.0
    slot_rankings: list[dict[str, Any]] = []
    for slot_key, b in slot_buckets.items():
        norm_obs = (b["avg_score"] / max_obs_avg) if max_obs_avg > 0 else 0.0
        combined = round((obs_blend_weight * norm_obs + (1.0 - obs_blend_weight) * b["prior_weight"]) * 100.0, 1)
        b["composite_index"] = combined
        b["recommended_cron_utc"] = slot_defs[slot_key]["recommended_cron_utc"]
        slot_rankings.append(b)

    slot_rankings.sort(key=lambda item: (item["composite_index"], item["avg_score"]), reverse=True)

    hourly_peaks: list[dict[str, Any]] = []
    for hb in hour_buckets.values():
        hb["avg_score"] = round(hb["total_score"] / hb["samples"], 2) if hb["samples"] > 0 else 0.0
        hb["avg_views"] = round(hb["views"] / hb["samples"], 1) if hb["samples"] > 0 else 0.0
        hb["suggested_cron_utc"] = _ist_hour_to_cron_utc(hb["hour_ist"], minute_ist=34)
        hourly_peaks.append(hb)
    hourly_peaks.sort(key=lambda item: (item["avg_score"], item["views"]), reverse=True)

    if channel_name == "tiny_genius":
        peak_windows = [
            {
                "window": "India Prime Evening + US East Morning",
                "ist": "19:00–21:15 IST",
                "us_et": "08:30–10:45 EST",
                "us_pt": "05:30–07:45 PST",
                "recommended_slots": ["slot_5_1900", "slot_6_2100"],
                "cron_utc": ["34 13 * * *", "34 15 * * *"],
            },
            {
                "window": "India After-School Peak + US East Early Morning",
                "ist": "16:30–17:30 IST",
                "us_et": "06:00–07:00 EST",
                "us_pt": "03:00–04:00 PST",
                "recommended_slots": ["slot_4_1630"],
                "cron_utc": ["14 11 * * *"],
            },
            {
                "window": "India Morning Prep + US Evening Family",
                "ist": "07:30–08:30 IST",
                "us_et": "21:00–22:00 EST",
                "us_pt": "18:00–19:00 PST",
                "recommended_slots": ["slot_1_0730"],
                "cron_utc": ["4 2 * * *"],
            },
        ]
    else:
        peak_windows = [
            {
                "window": "India Prime Evening Comedy + US Morning",
                "ist": "19:45–21:00 IST",
                "us_et": "09:15–10:30 EST",
                "us_pt": "06:15–07:30 PST",
                "recommended_slots": ["evening_2000"],
                "cron_utc": ["47 14 * * *"],
            },
            {
                "window": "India Morning Commute + US Prime Evening",
                "ist": "08:45–09:30 IST",
                "us_et": "22:15–23:00 EST",
                "us_pt": "19:15–20:00 PST",
                "recommended_slots": ["morning_0900"],
                "cron_utc": ["17 3 * * *"],
            },
            {
                "window": "India Post-Class Break / Afternoon Scroll",
                "ist": "14:15–17:00 IST",
                "us_et": "03:45–06:30 EST",
                "us_pt": "00:45–03:30 PST",
                "recommended_slots": ["afternoon_1430"],
                "cron_utc": ["47 8 * * *", "17 11 * * *"],
            },
        ]

    return {
        "channel": channel_name,
        "daily_quota": len(slot_defs),
        "sample_count": total_samples,
        "confidence": confidence,
        "insights_updated_at": insights_doc.get("updated_at"),
        "slot_rankings": slot_rankings,
        "observed_hourly_peaks": hourly_peaks[:5],
        "recommended_ist_us_windows": peak_windows,
        "playlist_end_linking_readiness": _compute_playlist_readiness(episodes, playlists_doc),
    }


def analyze_all_slots(channel: str = "both") -> dict[str, Any]:
    """Analyze Tiny Genius (6x/day) and/or Zinker (3x/day) slots without cross-contamination."""
    report: dict[str, Any] = {
        "generated_at": dt.datetime.now(IST_TZ).isoformat(timespec="seconds"),
        "channels": {},
    }

    if channel in ("both", "tiny_genius"):
        from daily_runner import load_env

        load_env()
        tg_eps = _load_json_safe(ROOT_DIR / "data" / "episodes_status.json", {}).get("episodes") or []
        tg_pls = _load_json_safe(ROOT_DIR / "data" / "playlists.json", {})
        tg_ins = _load_json_safe(ROOT_DIR / "data" / "insights_history.json", {})
        tg_analytics = _fetch_tg_episode_analytics()
        report["channels"]["tiny_genius"] = _analyze_channel(
            channel_name="tiny_genius",
            slot_defs=TINY_GENIUS_SLOTS,
            episodes=tg_eps,
            playlists_doc=tg_pls,
            insights_doc=tg_ins,
            analytics_rows=tg_analytics,
            slot_normalizer=_normalize_tg_slot,
        )

    if channel in ("both", "zinker"):
        z_eps = _load_json_safe(ROOT_DIR / "stickman" / "data" / "stickman_episodes.json", {}).get("episodes") or []
        z_pls = _load_json_safe(ROOT_DIR / "stickman" / "data" / "playlists.json", {})
        z_ins = _load_json_safe(ROOT_DIR / "stickman" / "data" / "insights_history.json", {})
        report["channels"]["zinker"] = _analyze_channel(
            channel_name="zinker",
            slot_defs=ZINKER_SLOTS,
            episodes=z_eps,
            playlists_doc=z_pls,
            insights_doc=z_ins,
            analytics_rows=[],
            slot_normalizer=lambda ep: str(ep.get("slot") or "morning_0900"),
        )

    return report


def persist_slot_recommendations(report: dict[str, Any]) -> dict[str, bool]:
    """Persist slot recommendations cleanly per isolated channel."""
    out = {"tiny_genius_json": False, "zinker_json": False, "tiny_genius_supabase": False}
    channels = report.get("channels") or {}
    if "tiny_genius" in channels:
        tg_payload = {"generated_at": report["generated_at"], **channels["tiny_genius"]}
        try:
            _save_json_atomic(ROOT_DIR / "data" / "slot_recommendations.json", tg_payload)
            out["tiny_genius_json"] = True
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
                existing_cfg["slot_recommendations"] = {
                    "generated_at": report["generated_at"],
                    "confidence": tg_payload.get("confidence"),
                    "sample_count": tg_payload.get("sample_count"),
                    "top_slots": [
                        {
                            "slot": s["slot"],
                            "publish_time_ist": s["publish_time_ist"],
                            "composite_index": s["composite_index"],
                            "avg_views": s["avg_views"],
                            "recommended_cron_utc": s["recommended_cron_utc"],
                        }
                        for s in (tg_payload.get("slot_rankings") or [])[:6]
                    ],
                }
                r_post = requests.post(
                    f"{c['url']}/rest/v1/studio_config",
                    params={"on_conflict": "id"},
                    headers=headers,
                    json=[{"id": "default", "config": existing_cfg}],
                    timeout=DEFAULT_TIMEOUT,
                )
                out["tiny_genius_supabase"] = bool(r_post.ok)
        except Exception:
            pass

    if "zinker" in channels:
        z_payload = {"generated_at": report["generated_at"], **channels["zinker"]}
        try:
            _save_json_atomic(ROOT_DIR / "stickman" / "data" / "slot_recommendations.json", z_payload)
            out["zinker_json"] = True
        except Exception:
            pass

    return out


def _print_recommendations(report: dict[str, Any]) -> None:
    print(f"Slot & Peak IST/US Window Optimizer ({report['generated_at']})")
    for ch_key, ch_data in (report.get("channels") or {}).items():
        title = "Tiny Genius (6x/day)" if ch_key == "tiny_genius" else "Zinker (3x/day)"
        print(f"\n=== {title} | samples={ch_data['sample_count']} | confidence={ch_data['confidence']} ===")
        print("Ranked Slots:")
        for idx, s in enumerate(ch_data.get("slot_rankings") or [], start=1):
            print(
                f"  {idx}. {s['slot']:15s} | {s['window_label']} | idx={s['composite_index']:5.1f} "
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
            print(
                f"  * {win['window']}: {win['ist']} ({win['us_et']} / {win['us_pt']}) "
                f"-> slots={win['recommended_slots']} cron={win['cron_utc']}"
            )
        pl = ch_data.get("playlist_end_linking_readiness") or {}
        print(
            f"Playlist End-Linking Readiness: {pl.get('playlists_with_youtube_id')}/{pl.get('playlists_count')} "
            f"YT playlists active, {pl.get('uploaded_with_playlist_id')}/{pl.get('uploaded_episodes')} "
            f"uploaded eps mapped ({pl.get('playlist_coverage_pct')}%), "
            f"{pl.get('sequential_next_links_ready')} sequential Next-Part chains ready"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Cron slot optimizer for Tiny Genius (6x/day) & Zinker (3x/day)")
    parser.add_argument("--recommend", action="store_true", help="Analyze insights & recommend peak IST/US upload windows")
    parser.add_argument(
        "--channel",
        choices=["both", "tiny_genius", "zinker"],
        default="both",
        help="Target channel to analyze (default: both)",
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


if __name__ == "__main__":
    main()
