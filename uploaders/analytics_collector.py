"""Tiny Genius closed-loop analytics collector (YouTube + Meta IG/FB -> Supabase + Content Brain).

Strictly isolated to Tiny Genius credentials and data files:
  - Reads YT OAuth via `uploaders.youtube_uploader` (`YOUTUBE_*`).
  - Reads Meta IG/FB via `IG_USER_ID`, `FB_PAGE_ID`, `META_ACCESS_TOKEN`.
  - Upserts `public.episode_analytics` in Tiny Genius Supabase via `uploaders.supabase_store`.
  - Saves `data/insights_history.json` and tunes `data/content_brain.json` via
    `demo_short.content_brain.tune_brain_from_analytics` (preserving Mascot OFF on Series 1-3
    and Mascot ON on Series 4-6).

Never reads `ZINKER_*` variables or prints raw secrets.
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

from daily_runner import load_env  # noqa: E402
from demo_short.content_brain import (  # noqa: E402
    BRAIN_PATH,
    EPISODES_PATH,
    classify_hook_framework,
    load_brain,
    resolve_series_key,
    tune_brain_from_analytics,
)
from demo_short.pipeline_logger import get_ist_now, log_event, redact_text  # noqa: E402
from uploaders.supabase_store import (  # noqa: E402
    DEFAULT_TIMEOUT,
    _auth_headers,
    _cfg as _supabase_cfg,
    _uniform_chunk,
    can_write,
    insert_pipeline_run,
)

INSIGHTS_HISTORY_PATH = ROOT_DIR / "data" / "insights_history.json"
YT_API_BASE = "https://www.googleapis.com/youtube/v3"
YT_ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
VALID_PLATFORMS = ("youtube", "instagram", "facebook")


def _load_json_safe(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def extract_youtube_video_id(url_or_id: str | None) -> str:
    """Extract YouTube video ID from a Shorts/watch URL or raw ID."""
    raw = str(url_or_id or "").strip()
    if not raw:
        return ""
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else (raw if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", raw) else "")


def _normalize_title_key(title: str | None) -> str:
    cleaned = re.sub(r"\s*#shorts\b", "", str(title or ""), flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()


def _clamp_avg_view_pct(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        num = round(float(val), 2)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(999.99, num))


def _fetch_youtube_retention_map(
    access_token: str,
    video_ids: list[str],
    lookback_days: int = 90,
) -> tuple[dict[str, float], str | None]:
    """Best-effort single-call fetch of `averageViewPercentage` from YouTube Analytics API."""
    if not video_ids:
        return {}, None
    end_d = get_ist_now().date()
    start_d = end_d - dt.timedelta(days=max(7, lookback_days))
    try:
        resp = requests.get(
            YT_ANALYTICS_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            params={
                "ids": "channel==MINE",
                "startDate": start_d.isoformat(),
                "endDate": end_d.isoformat(),
                "metrics": "views,likes,comments,averageViewPercentage",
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
                pct = _clamp_avg_view_pct(row[ret_idx])
                if pct is not None:
                    out[str(row[vid_idx])] = pct
        return out, None
    except Exception as exc:
        return {}, redact_text(str(exc))[:160]


def collect_youtube_stats(
    max_videos: int = 30,
    max_comment_videos: int = 12,
    include_yt_analytics: bool = True,
) -> dict[str, Any]:
    """Pull Tiny Genius YouTube Shorts stats & comments within free 10k/day quota."""
    out: dict[str, Any] = {
        "ok": False,
        "channel": {},
        "videos": [],
        "comments": [],
        "errors": [],
        "notes": [],
    }
    try:
        from uploaders.youtube_uploader import (
            _load_client_config,
            _refresh_access_token,
            get_secrets_path,
            get_token_path,
        )

        sec_path = get_secrets_path()
        tok_path = get_token_path()
        if not sec_path.is_file() or not tok_path.is_file():
            out["errors"].append("Missing Tiny Genius YouTube OAuth client secrets or token file.")
            return out

        _, cfg = _load_client_config(sec_path)
        token = _refresh_access_token(cfg, tok_path)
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
            out["errors"].append("No Tiny Genius YouTube channel found.")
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

        retention_map: dict[str, float] = {}
        if include_yt_analytics:
            retention_map, ret_note = _fetch_youtube_retention_map(token, vid_ids)
            if ret_note:
                out["notes"].append(ret_note)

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
    except Exception as exc:
        out["errors"].append(redact_text(str(exc))[:220])
    return out


def collect_meta_stats(
    max_media: int = 20,
    max_comment_media: int = 10,
) -> dict[str, Any]:
    """Pull Tiny Genius Instagram Reels & Facebook Page Reels insights within free Graph API quotas."""
    out: dict[str, Any] = {
        "ok": False,
        "ig_ok": False,
        "fb_ok": False,
        "ig_media": [],
        "fb_videos": [],
        "comments": [],
        "errors": [],
    }
    ig_id = os.getenv("IG_USER_ID", "").strip()
    fb_id = os.getenv("FB_PAGE_ID", "").strip()
    token = os.getenv("META_ACCESS_TOKEN", "").strip()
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
                comment_fetches = 0
                for m in resp.json().get("data") or []:
                    mid = str(m.get("id") or "")
                    reach = 0
                    plays = 0
                    shares = 0
                    saved = 0
                    for metric_set in ("reach,plays,shares,saved", "reach,shares,saved"):
                        try:
                            ins_resp = requests.get(
                                f"{GRAPH_API_BASE}/{mid}/insights",
                                params={"metric": metric_set, "access_token": token},
                                timeout=12,
                            )
                            if ins_resp.ok:
                                for row in ins_resp.json().get("data") or []:
                                    vals = row.get("values") or []
                                    val = int((vals[0] or {}).get("value") or 0) if vals else 0
                                    name = str(row.get("name") or "")
                                    if name == "reach":
                                        reach = val
                                    elif name == "plays":
                                        plays = val
                                    elif name == "shares":
                                        shares = val
                                    elif name == "saved":
                                        saved = val
                                break
                        except Exception:
                            break

                    c_cnt = int(m.get("comments_count") or 0)
                    out["ig_media"].append(
                        {
                            "platform": "instagram",
                            "media_id": mid,
                            "permalink": str(m.get("permalink") or ""),
                            "caption": str(m.get("caption") or "")[:180],
                            "timestamp": str(m.get("timestamp") or ""),
                            "reach": reach,
                            "plays": plays,
                            "likes": int(m.get("like_count") or 0),
                            "comments": c_cnt,
                            "shares": shares,
                            "saved": saved,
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
                out["errors"].append(f"IG media HTTP {resp.status_code}: {redact_text(resp.text[:220])}")
        except Exception as exc:
            out["errors"].append(f"IG insights error: {redact_text(str(exc))[:180]}")

    if fb_id:
        try:
            page_tok = token
            pt_resp = requests.get(
                f"{GRAPH_API_BASE}/{fb_id}",
                params={"fields": "access_token", "access_token": token},
                timeout=12,
            )
            if pt_resp.ok and pt_resp.json().get("access_token"):
                page_tok = str(pt_resp.json()["access_token"])

            fb_resp = requests.get(
                f"{GRAPH_API_BASE}/{fb_id}/videos",
                params={
                    "fields": "id,title,description,views,likes.summary(true),comments.summary(true)",
                    "limit": max(1, min(25, int(max_media))),
                    "access_token": page_tok,
                },
                timeout=20,
            )
            if fb_resp.ok:
                for v in fb_resp.json().get("data") or []:
                    likes_s = ((v.get("likes") or {}).get("summary") or {}).get("total_count") or 0
                    comm_s = ((v.get("comments") or {}).get("summary") or {}).get("total_count") or 0
                    out["fb_videos"].append(
                        {
                            "platform": "facebook",
                            "video_id": str(v.get("id") or ""),
                            "url": f"https://www.facebook.com/reel/{v.get('id')}",
                            "description": str(v.get("description") or v.get("title") or "")[:160],
                            "views": int(v.get("views") or 0),
                            "likes": int(likes_s),
                            "comments": int(comm_s),
                        }
                    )
                out["fb_ok"] = True
            else:
                out["errors"].append(f"FB videos HTTP {fb_resp.status_code}: {redact_text(fb_resp.text[:220])}")
        except Exception as exc:
            out["errors"].append(f"FB insights error: {redact_text(str(exc))[:180]}")

    out["ok"] = bool(out["ig_ok"] or out["fb_ok"])
    return out


def match_episodes_and_build_rows(
    episodes: list[dict[str, Any]],
    yt_data: dict[str, Any],
    meta_data: dict[str, Any],
    fetched_at: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Match remote YT/IG/FB items to local `episodes` and build deduplicated `episode_analytics` rows."""
    ts = fetched_at or get_ist_now().isoformat(timespec="seconds")

    by_yt: dict[str, dict[str, Any]] = {}
    by_ig: dict[str, dict[str, Any]] = {}
    by_fb: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for ep in episodes:
        yid = extract_youtube_video_id(ep.get("youtube_url"))
        if yid:
            by_yt[yid] = ep
        if ep.get("instagram_url"):
            by_ig[str(ep["instagram_url"]).rstrip("/")] = ep
        if ep.get("facebook_url"):
            m_fb = re.search(r"(\d+)$", str(ep["facebook_url"]).rstrip("/"))
            if m_fb:
                by_fb[m_fb.group(1)] = ep
        t_clean = _normalize_title_key(ep.get("title"))
        yt_t_clean = _normalize_title_key(ep.get("youtube_title"))
        if t_clean:
            by_title[t_clean] = ep
        if yt_t_clean:
            by_title[yt_t_clean] = ep

    brain = load_brain()
    series_stats: dict[str, dict[str, Any]] = {
        sk: {
            "videos": 0,
            "reach_views": 0,
            "likes": 0,
            "comments": 0,
            "shares": 0,
            "saved": 0,
            "score": 0.0,
            "avg_score": 0.0,
        }
        for sk in (brain.get("series_directives") or {}).keys()
    }

    agg: dict[tuple[int, str], dict[str, Any]] = {}

    def _accumulate(
        ep: dict[str, Any] | None,
        platform: str,
        views: int,
        likes: int,
        comments: int,
        shares: int = 0,
        saved: int = 0,
        avg_view_pct: float | None = None,
    ) -> None:
        skey = resolve_series_key(ep or {}, brain)
        if skey in series_stats:
            b = series_stats[skey]
            b["videos"] += 1
            b["reach_views"] += views
            b["likes"] += likes
            b["comments"] += comments
            b["shares"] += shares
            b["saved"] += saved
            b["score"] += views + 6 * likes + 18 * comments + 25 * shares

        if not ep or ep.get("episode_id") is None:
            return
        ep_id = int(ep["episode_id"])
        key = (ep_id, platform)
        cur = agg.get(key)
        if cur is None:
            agg[key] = {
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
        matched = by_yt.get(str(v.get("video_id") or ""))
        if not matched:
            matched = by_title.get(_normalize_title_key(v.get("title")))
        v["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
        _accumulate(
            matched,
            "youtube",
            int(v.get("views") or 0),
            int(v.get("likes") or 0),
            int(v.get("comments") or 0),
            avg_view_pct=_clamp_avg_view_pct(v.get("avg_view_percentage")),
        )

    for m in meta_data.get("ig_media") or []:
        matched = by_ig.get(str(m.get("permalink") or "").rstrip("/"))
        m["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
        views_val = max(int(m.get("reach") or 0), int(m.get("plays") or 0))
        _accumulate(
            matched,
            "instagram",
            views_val,
            int(m.get("likes") or 0),
            int(m.get("comments") or 0),
            shares=int(m.get("shares") or 0),
            saved=int(m.get("saved") or 0),
        )

    for fv in meta_data.get("fb_videos") or []:
        matched = by_fb.get(str(fv.get("video_id") or ""))
        fv["episode_id"] = int(matched["episode_id"]) if matched and matched.get("episode_id") is not None else None
        _accumulate(
            matched,
            "facebook",
            int(fv.get("views") or 0),
            int(fv.get("likes") or 0),
            int(fv.get("comments") or 0),
        )

    for b in series_stats.values():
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
    return rows, series_stats


def upsert_episode_analytics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Upsert deduplicated `episode_analytics` rows into Tiny Genius Supabase."""
    cleaned: dict[tuple[int, str], dict[str, Any]] = {}
    for row in rows or []:
        if row.get("episode_id") is None:
            continue
        platform = str(row.get("platform") or "").strip().lower()
        if platform not in VALID_PLATFORMS:
            continue
        ep_id = int(row["episode_id"])
        cleaned[(ep_id, platform)] = {
            "episode_id": ep_id,
            "platform": platform,
            "views": max(0, int(row.get("views") or 0)),
            "likes": max(0, int(row.get("likes") or 0)),
            "comments": max(0, int(row.get("comments") or 0)),
            "avg_view_percentage": _clamp_avg_view_pct(row.get("avg_view_percentage")),
            "fetched_at": str(row.get("fetched_at") or get_ist_now().isoformat(timespec="seconds")),
        }

    payload = list(cleaned.values())
    if not payload:
        return {"ok": True, "skipped": True, "reason": "no_matched_rows", "upserted": 0}

    headers, mode = _auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
    if headers is None:
        return {"ok": False, "skipped": True, "reason": mode, "upserted": 0}

    c = _supabase_cfg()
    ok = True
    errors: list[str] = []
    upserted = 0
    for i in range(0, len(payload), 25):
        chunk = _uniform_chunk(payload[i : i + 25])
        try:
            resp = requests.post(
                f"{c['url']}/rest/v1/episode_analytics",
                params={"on_conflict": "episode_id,platform"},
                headers=headers,
                json=chunk,
                timeout=DEFAULT_TIMEOUT,
            )
            if resp.ok:
                upserted += len(chunk)
            else:
                ok = False
                errors.append(f"HTTP {resp.status_code}: {redact_text(resp.text[:180])}")
        except Exception as exc:
            ok = False
            errors.append(redact_text(str(exc))[:180])

    return {
        "ok": ok,
        "skipped": False,
        "auth_mode": mode,
        "upserted": upserted,
        "errors": errors,
    }


def collect_and_sync_analytics(
    *,
    dry_run: bool = False,
    sync_supabase: bool = True,
    tune_brain: bool = True,
    max_videos: int = 30,
    episodes_path: Path = EPISODES_PATH,
    insights_path: Path = INSIGHTS_HISTORY_PATH,
    brain_path: Path = BRAIN_PATH,
) -> dict[str, Any]:
    """Run Tiny Genius closed-loop analytics collection, Supabase upsert, and Content Brain tuning."""
    load_env()
    now_iso = get_ist_now().isoformat(timespec="seconds")

    yt_data = collect_youtube_stats(max_videos=max_videos)
    meta_data = collect_meta_stats(max_media=min(25, max_videos))

    ep_state = _load_json_safe(episodes_path, {"episodes": []})
    episodes: list[dict[str, Any]] = ep_state.get("episodes") or []

    analytics_rows, series_stats = match_episodes_and_build_rows(
        episodes, yt_data, meta_data, fetched_at=now_iso
    )

    brain = load_brain(brain_path)
    ranked_series = sorted(
        series_stats.items(),
        key=lambda kv: (kv[1]["avg_score"], kv[1]["reach_views"], kv[1]["likes"]),
        reverse=True,
    )
    top_series = (
        ranked_series[0][0]
        if ranked_series and (ranked_series[0][1]["score"] > 0 or ranked_series[0][1]["videos"] > 0)
        else "space_cosmos"
    )

    all_comments = (yt_data.get("comments") or []) + (meta_data.get("comments") or [])
    all_comments.sort(key=lambda c: int(c.get("likes") or 0), reverse=True)

    prev_ins = _load_json_safe(insights_path, {})
    comment_themes = prev_ins.get("comment_themes") or [
        "Kids love bright visuals that show the story's wonder in the first 2 seconds.",
        "Parents appreciate clear, age-appropriate explanations that spark curiosity.",
        "Viewers engage most with quick trivia questions and loopable endings.",
    ]

    # Compute hook & series rankings deterministically
    ep_by_id = {int(e["episode_id"]): e for e in episodes if e.get("episode_id") is not None}
    enriched_rows = []
    for row in analytics_rows:
        ep = ep_by_id.get(row["episode_id"], {})
        enriched_rows.append(
            {
                **row,
                "series_key": resolve_series_key(ep, brain),
                "hook_framework": classify_hook_framework(ep, brain),
            }
        )

    tuned = tune_brain_from_analytics(
        enriched_rows,
        episodes=episodes,
        brain=brain,
        save=False,
        path=brain_path,
    )
    top_hook = tuned["hook_ranking"][0]["key"] if tuned["hook_ranking"] else "curiosity_gap"
    dynamic_guidance = (
        f"Lead with '{top_hook}' curiosity hooks on '{top_series}' and sister tracks; "
        "keep Series 1-3 strictly Mascot OFF storybook art and Series 4-6 Mascot ON explainers."
    )
    recommended_pattern = (
        tuned["promoted_patterns"][0]
        if tuned["promoted_patterns"]
        else str((brain.get("winning_patterns") or [""])[0])
    )

    insights_summary = {
        "last_synced_at": now_iso,
        "total_remote_videos": (
            len(yt_data.get("videos") or [])
            + len(meta_data.get("ig_media") or [])
            + len(meta_data.get("fb_videos") or [])
        ),
        "total_comments_collected": len(all_comments),
        "top_performing_series": top_series,
        "top_performing_hook": top_hook,
        "series_performance": series_stats,
        "hook_ranking": tuned["hook_ranking"],
        "comment_themes": comment_themes[:5],
        "dynamic_guidance": dynamic_guidance,
        "suggested_future_hooks": prev_ins.get("suggested_future_hooks") or [],
    }

    supa_res: dict[str, Any] = {"ok": False, "skipped": True, "reason": "dry_run", "upserted": 0}
    if not dry_run and sync_supabase:
        supa_res = upsert_episode_analytics(analytics_rows)

    brain_saved = False
    if not dry_run and tune_brain:
        tuned = tune_brain_from_analytics(
            enriched_rows,
            episodes=episodes,
            brain=brain,
            insights_summary=insights_summary,
            save=True,
            path=brain_path,
        )
        brain_saved = True

    insights_payload = {
        "updated_at": now_iso,
        "youtube": {
            "ok": yt_data["ok"],
            "channel": yt_data.get("channel", {}),
            "videos_count": len(yt_data.get("videos") or []),
            "videos": yt_data.get("videos") or [],
            "errors": yt_data.get("errors") or [],
            "notes": yt_data.get("notes") or [],
        },
        "instagram": {
            "ok": meta_data["ig_ok"],
            "media_count": len(meta_data.get("ig_media") or []),
            "media": meta_data.get("ig_media") or [],
        },
        "facebook": {
            "ok": meta_data["fb_ok"],
            "videos_count": len(meta_data.get("fb_videos") or []),
            "videos": meta_data.get("fb_videos") or [],
        },
        "recent_comments": all_comments[:40],
        "series_performance": series_stats,
        "hook_ranking": tuned["hook_ranking"],
        "series_ranking": tuned["series_ranking"],
        "top_performing_series": top_series,
        "top_performing_hook": top_hook,
        "comment_themes": comment_themes,
        "dynamic_guidance": dynamic_guidance,
        "suggested_future_hooks": prev_ins.get("suggested_future_hooks") or [],
        "recommended_winning_pattern": recommended_pattern,
        "meta_errors": meta_data.get("errors") or [],
        "supabase_sync": supa_res,
        "brain_tuned": brain_saved,
    }

    if not dry_run:
        _save_json_atomic(insights_path, insights_payload)
        log_event(
            "analytics.collect",
            status="ok" if yt_data["ok"] or meta_data["ok"] else "partial",
            details={
                "rows": len(analytics_rows),
                "supabase_upserted": supa_res.get("upserted", 0),
                "top_series": top_series,
                "top_hook": top_hook,
            },
        )
        if can_write():
            insert_pipeline_run(
                {
                    "event_type": "analytics.collect",
                    "status": "ok" if yt_data["ok"] or meta_data["ok"] else "partial",
                    "details": {
                        "rows": len(analytics_rows),
                        "supabase_upserted": supa_res.get("upserted", 0),
                        "top_series": top_series,
                        "top_hook": top_hook,
                    },
                }
            )

    return {
        "updated_at": now_iso,
        "dry_run": dry_run,
        "matched_rows": len(analytics_rows),
        "youtube_videos": len(yt_data.get("videos") or []),
        "ig_media": len(meta_data.get("ig_media") or []),
        "fb_videos": len(meta_data.get("fb_videos") or []),
        "top_performing_series": top_series,
        "top_performing_hook": top_hook,
        "promoted_patterns": tuned["promoted_patterns"],
        "supabase_sync": supa_res,
        "brain_tuned": brain_saved,
        "errors": (yt_data.get("errors") or []) + (meta_data.get("errors") or []),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius YouTube & Meta Analytics Collector")
    parser.add_argument("--collect", action="store_true", help="Collect YT/IG/FB stats, upsert Supabase, tune Content Brain")
    parser.add_argument("--dry-run", action="store_true", help="Run collection and ranking without writing files or Supabase")
    parser.add_argument("--skip-supabase", action="store_true", help="Skip Supabase episode_analytics upsert")
    parser.add_argument("--skip-brain", action="store_true", help="Skip updating data/content_brain.json")
    parser.add_argument("--max-videos", type=int, default=30, help="Max remote videos to fetch per platform (default: 30)")
    args = parser.parse_args()

    if not args.collect and not args.dry_run:
        args.collect = True

    res = collect_and_sync_analytics(
        dry_run=args.dry_run,
        sync_supabase=not args.skip_supabase,
        tune_brain=not args.skip_brain,
        max_videos=args.max_videos,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
