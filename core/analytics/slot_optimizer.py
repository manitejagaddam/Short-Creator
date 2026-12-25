from __future__ import annotations

import datetime as dt
from typing import Any

from core.analytics.collector import (
    _clamp_avg_view_pct,
    _extract_yt_id,
)
from core.analytics.common import (
    US_ET_TZ,
    US_PT_TZ,
    _load_json_safe,
    _save_json_atomic,
)
from core.config import ChannelConfig
from core.shared.supabase_rest import paginated_get
from core.shared.util import IST_TZ
from core.shared.util import channel_now as _channel_now
from core.shared.util import parse_iso_dt as _parse_iso_dt
from core.storage import ChannelSupabaseStore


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
            rows = paginated_get(
                f"{store.supabase_config.url}/rest/v1/{table}",
                headers=headers,
                params={"select": "episode_id,platform,views,likes,comments,avg_view_percentage,fetched_at"},
                timeout=12,
            )
            return rows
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
            reach_or_plays = max(
                int(m.get("views") or 0),
                int(m.get("plays") or 0),
                int(m.get("reach") or 0),
            )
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
        # Cloudflare schedules one primary and one retry for each fixed slot.
        # Keep the recommendations, but changing only the row would miss both.
        if cfg.extra.get("daily_topics"):
            return {
                "channel": cfg.slug, "applied": False, "dry_run": dry_run,
                "skipped_reason": "fixed_dispatch_schedule",
                "shifted_slots": [], "updated_episode_ids": [],
            }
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
