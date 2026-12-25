from __future__ import annotations

import datetime as dt
import re
import unicodedata
from typing import Any

import requests

from core.analytics.common import (
    YT_ANALYTICS_URL,
    _cfg_secret_values,
    _load_json_safe,
    _save_json_atomic,
    _youtube_reauth_command,
    redact_secrets,
)
from core.config import ChannelConfig
from core.plugins.base import CreativePlugin
from core.shared.util import GRAPH_API_BASE
from core.shared.util import channel_now as _channel_now
from core.shared.youtube_core import (
    YT_API_BASE,
    load_client_config,
    refresh_access_token,
    token_has_analytics_scope,
)
from core.storage import BaseSupabaseStore, ChannelSupabaseStore


def _extract_yt_id(url_or_id: str | None) -> str:
    raw = str(url_or_id or "").strip()
    if not raw:
        return ""
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else (raw if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", raw) else "")


def _normalize_title_key(title: str | None) -> str:
    cleaned = re.sub(r"\s*#shorts\b", "", str(title or ""), flags=re.IGNORECASE)
    text = unicodedata.normalize("NFC", cleaned.casefold())
    return " ".join("".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split())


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
        extras: dict | None = None,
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
                    "metrics": "views,likes,comments,averageViewPercentage,averageViewDuration,subscribersGained,shares",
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
                    if extras is not None:
                        extras[str(row[vid_idx])] = {
                            dest: row[col_names.index(metric)]
                            for metric, dest in (("averageViewDuration", "average_view_duration"),
                                                 ("subscribersGained", "subscribers_gained"), ("shares", "shares"))
                            if metric in col_names and col_names.index(metric) < len(row)
                        }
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

            extras: dict = {}
            retention_map: dict[str, float] = {}
            if include_yt_analytics:
                retention_map, ret_note = self._fetch_youtube_retention_map(token, vid_ids, extras=extras)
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
                        **extras.get(vid, {}),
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
            page_tok = token
            fb_secrets = secrets
            try:
                pt_resp = requests.get(
                    f"{GRAPH_API_BASE}/{fb_id}",
                    params={"fields": "access_token", "access_token": token},
                    timeout=12,
                )
                if pt_resp.ok and pt_resp.json().get("access_token"):
                    page_tok = str(pt_resp.json()["access_token"])
                    if page_tok not in fb_secrets:
                        fb_secrets = [*secrets, page_tok]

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
                    fb_video_insights_allowed = True
                    for v in fb_resp.json().get("data") or []:
                        vid_str = str(v.get("id") or "")
                        likes_s = ((v.get("likes") or {}).get("summary") or {}).get("total_count") or 0
                        comm_s = ((v.get("comments") or {}).get("summary") or {}).get("total_count") or 0
                        fb_views = int(v.get("views") or 0)
                        if vid_str and fb_video_insights_allowed:
                            for metric_set in (
                                "total_video_views,fb_reels_total_plays",
                                "total_video_views",
                            ):
                                try:
                                    vi_resp = requests.get(
                                        f"{GRAPH_API_BASE}/{vid_str}/video_insights",
                                        params={"metric": metric_set, "access_token": page_tok},
                                        timeout=12,
                                    )
                                    if vi_resp.status_code in (401, 403):
                                        fb_video_insights_allowed = False
                                        break
                                    if vi_resp.ok:
                                        for row in vi_resp.json().get("data") or []:
                                            vals = row.get("values") or []
                                            raw_v = (vals[0] or {}).get("value") if vals and isinstance(vals[0], dict) else 0
                                            try:
                                                val = int(float(raw_v or 0))
                                            except (TypeError, ValueError):
                                                val = 0
                                            if str(row.get("name") or "") in {
                                                "total_video_views",
                                                "fb_reels_total_plays",
                                                "blue_reels_play_count",
                                            }:
                                                fb_views = max(fb_views, val)
                                        break
                                except Exception:
                                    break
                        out["fb_videos"].append(
                            {
                                "platform": "facebook",
                                "video_id": vid_str,
                                "url": f"https://www.facebook.com/reel/{vid_str}",
                                "description": str(v.get("description") or v.get("title") or "")[:160],
                                "created_time": str(v.get("created_time") or ""),
                                "views": fb_views,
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
                    out["errors"].append(f"FB videos HTTP {fb_resp.status_code}: {redact_secrets(fb_resp.text[:220], fb_secrets)}")
            except Exception as exc:
                out["errors"].append(f"FB insights error: {redact_secrets(str(exc), fb_secrets)[:180]}")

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
        by_title = {}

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
                by_yt.setdefault(yid, {})[ep["episode_id"]] = ep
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
                    by_title.setdefault(t_clean, {})[ep["episode_id"]] = ep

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
            vid = str(v.get("video_id") or "").strip()
            ids = by_yt.get(vid)
            candidates = ids or by_title.get(_normalize_title_key(v.get("title")), {})
            matched = next(iter(candidates.values())) if len(candidates) == 1 else None
            reason = "video_id" if ids else "title"
            if matched is None:
                reason = "ambiguous" if candidates else "unmatched"
            elif vid and not ids and _extract_yt_id(matched.get("youtube_url")):
                matched, reason = None, "conflicting_id"
            v["match_status"] = reason
            v["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
            _acc(
                matched,
                "youtube",
                int(v.get("views") or 0),
                int(v.get("likes") or 0),
                int(v.get("comments") or 0),
                avg_view_pct=_clamp_avg_view_pct(v.get("avg_view_percentage")),
            )

        from core.shared.util import parse_iso_dt as _parse_iso_dt

        matched_ig_entries: list[tuple[dict[str, Any], str, dt.datetime | None]] = []
        for m in meta_data.get("ig_media") or []:
            matched = by_ig.get(_norm_ig_permalink(m.get("permalink"))) or by_ig.get(str(m.get("media_id") or "").strip())
            m["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
            if matched is not None:
                ig_cap_norm = _normalize_title_key(m.get("caption"))
                if ig_cap_norm:
                    matched_ig_entries.append((matched, ig_cap_norm, _parse_iso_dt(m.get("timestamp"))))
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

        def _captions_match(fb_norm: str, ref_norm: str) -> bool:
            if not fb_norm or not ref_norm:
                return False
            if fb_norm == ref_norm:
                return True
            if len(fb_norm) >= 24 and len(ref_norm) >= 24:
                prefix_len = min(len(fb_norm), len(ref_norm), 100)
                return fb_norm[:prefix_len] == ref_norm[:prefix_len]
            return False

        def _within_crosspost_window(fv_dt: dt.datetime | None, ref_dt: dt.datetime | None) -> bool:
            if fv_dt is None or ref_dt is None:
                return False
            return abs((fv_dt.astimezone(dt.timezone.utc) - ref_dt.astimezone(dt.timezone.utc)).total_seconds()) <= 48 * 3600

        for fv in meta_data.get("fb_videos") or []:
            matched = by_fb.get(str(fv.get("video_id") or ""))
            match_status = "facebook_id" if matched is not None else "unmatched"
            if matched is None:
                fv_norm = _normalize_title_key(fv.get("description") or fv.get("title"))
                fv_dt = _parse_iso_dt(fv.get("created_time") or fv.get("updated_time"))
                if fv_norm and fv_dt is not None:
                    ig_hits: dict[Any, dict[str, Any]] = {}
                    for ig_ep, ig_cap_norm, ig_dt in matched_ig_entries:
                        if _captions_match(fv_norm, ig_cap_norm) and _within_crosspost_window(fv_dt, ig_dt):
                            ig_hits[ig_ep.get("episode_id")] = ig_ep
                    if len(ig_hits) == 1:
                        matched = next(iter(ig_hits.values()))
                        match_status = "ig_crosspost_caption"
                    elif len(ig_hits) > 1:
                        match_status = "ambiguous"
                    else:
                        ep_hits: dict[Any, dict[str, Any]] = {}
                        raw_desc = str(fv.get("description") or fv.get("title") or "").strip()
                        fv_first_line = _normalize_title_key(raw_desc.splitlines()[0]) if raw_desc else ""
                        for ep in episodes:
                            if not isinstance(ep, dict):
                                continue
                            ep_dt = _parse_iso_dt(
                                ep.get("last_uploaded_at")
                                or ep.get("youtube_uploaded_at")
                                or ep.get("youtube_scheduled_at")
                                or ep.get("scheduled_date")
                            )
                            if not _within_crosspost_window(fv_dt, ep_dt):
                                continue
                            cap_match = any(
                                _captions_match(fv_norm, _normalize_title_key(ep.get(cf)))
                                for cf in ("facebook_caption", "instagram_caption")
                            )
                            title_match = bool(
                                fv_first_line
                                and len(fv_first_line) >= 8
                                and any(
                                    _normalize_title_key(ep.get(tf)) == fv_first_line
                                    for tf in ("title", "youtube_title")
                                )
                            )
                            if cap_match or title_match:
                                ep_hits[ep.get("episode_id")] = ep
                        if len(ep_hits) == 1:
                            matched = next(iter(ep_hits.values()))
                            match_status = "episode_caption"
                        elif len(ep_hits) > 1:
                            match_status = "ambiguous"
            fv["match_status"] = match_status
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
            try:
                from script_creator.metrics import observe
                observe(self.cfg, episodes, insights_payload)
            except Exception as exc:
                import logging

                logging.getLogger("core.analytics").warning(
                    "script_creator.metrics.observe failed for %s: %s",
                    self.cfg.slug,
                    redact_secrets(str(exc), _cfg_secret_values(self.cfg))[:180],
                )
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
