"""Live analytics & comment insights engine for Zinker V2 dynamic content adaptation.

Strictly isolated from Tiny Genius:
  - Reads YouTube metrics & `commentThreads` using ZINKER_YOUTUBE_* OAuth tokens.
  - Reads Instagram Reels reach/likes/comments & Facebook Page views/comments using
    ZINKER_IG_USER_ID, ZINKER_FB_PAGE_ID, and ZINKER_META_ACCESS_TOKEN.
  - Updates `stickman/data/insights_history.json`, `stickman/data/content_brain.json`,
    and dynamically enriches future pending episodes in `stickman_episodes.json`
    toward high-reach themes and viewer comment requests.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

import requests

from zinker_v2.config import DATA_DIR, EPISODES_FILE, get_ist_now, get_zinker_setting, load_zinker_env

BRAIN_FILE = DATA_DIR / "content_brain.json"
INSIGHTS_FILE = DATA_DIR / "insights_history.json"
GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
YT_API_BASE = "https://www.googleapis.com/youtube/v3"
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"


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


def _extract_yt_id(url_or_id: str | None) -> str:
    raw = str(url_or_id or "").strip()
    if not raw:
        return ""
    m = re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", raw)
    return m.group(1) if m else (raw if re.fullmatch(r"[A-Za-z0-9_-]{6,20}", raw) else "")


def _collect_youtube_insights() -> dict[str, Any]:
    """Fetch Zinker YouTube channel stats, video performance, and recent viewer comments."""
    out: dict[str, Any] = {"ok": False, "channel": {}, "videos": [], "comments": [], "errors": []}
    try:
        from stickman.uploaders.auth_check import (
            DEFAULT_ZINKER_SECRETS_REL,
            DEFAULT_ZINKER_TOKEN_REL,
            _load_client_config,
            _refresh_youtube_access_token,
            resolve_repo_path,
            verify_youtube_channel_lock,
        )

        lock = verify_youtube_channel_lock(verify_live=True)
        if not lock.get("ready_to_upload") and lock.get("collision_detected"):
            out["errors"].append("; ".join(lock.get("errors") or ["YouTube channel lock failed"]))
            return out

        sec_path = resolve_repo_path(
            get_zinker_setting("ZINKER_YOUTUBE_CLIENT_SECRETS_FILE", DEFAULT_ZINKER_SECRETS_REL),
            DEFAULT_ZINKER_SECRETS_REL,
        )
        tok_path = resolve_repo_path(
            get_zinker_setting("ZINKER_YOUTUBE_TOKEN_FILE", DEFAULT_ZINKER_TOKEN_REL),
            DEFAULT_ZINKER_TOKEN_REL,
        )
        if not sec_path.is_file() or not tok_path.is_file():
            out["errors"].append("Missing Zinker YouTube credentials.")
            return out

        _, cfg = _load_client_config(sec_path)
        token = _refresh_youtube_access_token(cfg, tok_path)
        headers = {"Authorization": f"Bearer {token}"}

        ch_resp = requests.get(
            f"{YT_API_BASE}/channels",
            headers=headers,
            params={"part": "snippet,statistics,contentDetails", "mine": "true"},
            timeout=20,
        )
        if not ch_resp.ok:
            out["errors"].append(f"channels.list HTTP {ch_resp.status_code}")
            return out

        items = ch_resp.json().get("items") or []
        if not items:
            out["errors"].append("No YouTube channel items found.")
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

        pi_resp = requests.get(
            f"{YT_API_BASE}/playlistItems",
            headers=headers,
            params={"part": "contentDetails", "playlistId": uploads_id, "maxResults": 25},
            timeout=20,
        )
        vid_ids = [
            str(it["contentDetails"]["videoId"])
            for it in (pi_resp.json().get("items") or [])
            if (it.get("contentDetails") or {}).get("videoId")
        ] if pi_resp.ok else []

        if vid_ids:
            v_resp = requests.get(
                f"{YT_API_BASE}/videos",
                headers=headers,
                params={"part": "snippet,statistics", "id": ",".join(vid_ids[:25])},
                timeout=20,
            )
            if v_resp.ok:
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
                        }
                    )
                    if c_cnt > 0 or len(out["comments"]) < 20:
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
        out["errors"].append(str(exc)[:220])
    return out


def _collect_meta_insights() -> dict[str, Any]:
    """Fetch Zinker Instagram Reels & Facebook Page video reach, plays, likes, and comments."""
    out: dict[str, Any] = {"ok": False, "ig_media": [], "fb_videos": [], "comments": [], "errors": []}
    ig_id = get_zinker_setting("ZINKER_IG_USER_ID", "").strip()
    fb_id = get_zinker_setting("ZINKER_FB_PAGE_ID", "").strip()
    token = get_zinker_setting("ZINKER_META_ACCESS_TOKEN", "").strip()
    if not token:
        out["errors"].append("Missing ZINKER_META_ACCESS_TOKEN.")
        return out

    try:
        from stickman.uploaders.auth_check import verify_instagram_lock

        ig_lock = verify_instagram_lock(verify_live=False)
        if ig_lock.get("collision_detected"):
            out["errors"].append("Blocked by IG collision guard.")
            return out
    except Exception:
        pass

    if ig_id:
        try:
            resp = requests.get(
                f"{GRAPH_API_BASE}/{ig_id}/media",
                params={
                    "fields": "id,caption,media_type,like_count,comments_count,timestamp,permalink",
                    "limit": 20,
                    "access_token": token,
                },
                timeout=20,
            )
            if resp.ok:
                for m in resp.json().get("data") or []:
                    mid = str(m.get("id") or "")
                    reach = 0
                    plays = 0
                    shares = 0
                    saved = 0
                    try:
                        ins_resp = requests.get(
                            f"{GRAPH_API_BASE}/{mid}/insights",
                            params={"metric": "reach,plays,shares,saved", "access_token": token},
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
                    except Exception:
                        pass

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
                            "comments": int(m.get("comments_count") or 0),
                            "shares": shares,
                            "saved": saved,
                        }
                    )

                    if int(m.get("comments_count") or 0) > 0:
                        try:
                            c_resp = requests.get(
                                f"{GRAPH_API_BASE}/{mid}/comments",
                                params={"fields": "text,like_count,timestamp", "limit": 15, "access_token": token},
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
                out["ok"] = True
        except Exception as exc:
            out["errors"].append(f"IG insights error: {str(exc)[:180]}")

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
                    "limit": 15,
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
                out["ok"] = True
        except Exception as exc:
            out["errors"].append(f"FB insights error: {str(exc)[:180]}")

    return out


def _llm_synthesize_insights(
    track_scores: dict[str, dict[str, Any]],
    comments: list[dict[str, Any]],
    upcoming_pending: list[dict[str, Any]],
) -> dict[str, Any] | None:
    api_key = get_zinker_setting("ZINKER_GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    model = get_zinker_setting("ZINKER_GROQ_MODEL", "openai/gpt-oss-120b") or "openai/gpt-oss-120b"
    prompt = (
        "You are Zinker's audience growth strategist. Analyze live channel metrics and viewer comments across YouTube Shorts, Instagram Reels, and Facebook Reels.\n"
        f"Track Performance: {json.dumps(track_scores, ensure_ascii=False)}\n"
        f"Recent Audience Comments: {json.dumps(comments[:25], ensure_ascii=False)}\n"
        f"Next Pending Episodes Sample: {json.dumps([{'episode_id': e['episode_id'], 'genre': e.get('genre'), 'title': e.get('title')} for e in upcoming_pending[:6]], ensure_ascii=False)}\n\n"
        "Return ONLY JSON:\n"
        "{\n"
        '  "top_performing_track": "cringe_tease|daily_short|comedy_long",\n'
        '  "comment_themes": ["short clear viewer pattern or request 1", "..."],\n'
        '  "dynamic_guidance": "2 concise sentences guiding script writers on what hooks, pacing, and relatable Indian topics drive maximum reach & friend-tag comments.",\n'
        '  "suggested_future_hooks": ["short relatable hook idea 1", "short hook idea 2"]\n'
        "}"
    )
    try:
        resp = requests.post(
            GROQ_API_URL,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": "Return strict JSON only. Zero markdown. Keep all suggestions 100% fluent English, zero character names, relatable Indian everyday/friend comedy.",
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.4,
                "max_tokens": 900,
            },
            timeout=35,
        )
        if resp.ok:
            txt = str((resp.json().get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I | re.M).strip()
            obj = json.loads(txt)
            if isinstance(obj, dict):
                return obj
    except Exception:
        pass
    return None


def sync_zinker_insights(apply_to_queue: bool = True, dry_run: bool = False) -> dict[str, Any]:
    """Collect live YT/IG/FB analytics + comments and dynamically adapt Content Brain & upcoming queue."""
    load_zinker_env()
    now_iso = get_ist_now().isoformat(timespec="seconds")
    yt_data = _collect_youtube_insights()
    meta_data = _collect_meta_insights()

    ep_state = _load_json_safe(EPISODES_FILE, {"episodes": []})
    episodes: list[dict[str, Any]] = ep_state.get("episodes") or []

    # Index episodes by remote IDs / URLs / normalized titles
    by_yt: dict[str, dict[str, Any]] = {}
    by_ig: dict[str, dict[str, Any]] = {}
    by_fb: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for ep in episodes:
        yid = _extract_yt_id(ep.get("youtube_url"))
        if yid:
            by_yt[yid] = ep
        if ep.get("instagram_url"):
            by_ig[str(ep["instagram_url"]).rstrip("/")] = ep
        if ep.get("facebook_url"):
            m_fb = re.search(r"(\d+)$", str(ep["facebook_url"]).rstrip("/"))
            if m_fb:
                by_fb[m_fb.group(1)] = ep
        t_clean = re.sub(r"[^a-z0-9]+", " ", str(ep.get("title") or "").lower()).strip()
        if t_clean:
            by_title[t_clean] = ep

    track_stats: dict[str, dict[str, Any]] = {
        "daily_short": {"videos": 0, "reach_views": 0, "likes": 0, "comments": 0, "shares": 0, "score": 0.0},
        "cringe_tease": {"videos": 0, "reach_views": 0, "likes": 0, "comments": 0, "shares": 0, "score": 0.0},
        "comedy_long": {"videos": 0, "reach_views": 0, "likes": 0, "comments": 0, "shares": 0, "score": 0.0},
    }

    def _mode_for_ep(ep: dict[str, Any] | None) -> str:
        if not ep:
            return "comedy_long"
        rm = str(ep.get("runtime_mode") or "").lower()
        if rm in track_stats:
            return rm
        slot = str(ep.get("slot") or "")
        if slot == "morning_0900":
            return "daily_short"
        if slot == "afternoon_1430":
            return "cringe_tease"
        return "comedy_long"

    def _add_metric(ep: dict[str, Any] | None, views: int, likes: int, comments: int, shares: int = 0) -> None:
        m = _mode_for_ep(ep)
        bucket = track_stats[m]
        bucket["videos"] += 1
        bucket["reach_views"] += views
        bucket["likes"] += likes
        bucket["comments"] += comments
        bucket["shares"] += shares
        bucket["score"] += views + 6 * likes + 18 * comments + 25 * shares

    for v in yt_data.get("videos") or []:
        matched = by_yt.get(v["video_id"])
        if not matched:
            norm_t = re.sub(r"\s*#shorts\b", "", v["title"], flags=re.I)
            matched = by_title.get(re.sub(r"[^a-z0-9]+", " ", norm_t.lower()).strip())
        v["episode_id"] = matched.get("episode_id") if matched else None
        _add_metric(matched, v["views"], v["likes"], v["comments"])

    for m in meta_data.get("ig_media") or []:
        matched = by_ig.get(str(m.get("permalink") or "").rstrip("/"))
        m["episode_id"] = matched.get("episode_id") if matched else None
        reach_or_plays = max(int(m.get("reach") or 0), int(m.get("plays") or 0))
        _add_metric(matched, reach_or_plays, m["likes"], m["comments"], m.get("shares", 0))

    for fv in meta_data.get("fb_videos") or []:
        matched = by_fb.get(fv["video_id"])
        fv["episode_id"] = matched.get("episode_id") if matched else None
        _add_metric(matched, fv["views"], fv["likes"], fv["comments"])

    for bucket in track_stats.values():
        if bucket["videos"] > 0:
            bucket["avg_score"] = round(bucket["score"] / bucket["videos"], 2)
        else:
            bucket["avg_score"] = 0.0

    all_comments = (yt_data.get("comments") or []) + (meta_data.get("comments") or [])
    all_comments.sort(key=lambda c: int(c.get("likes") or 0), reverse=True)

    # Sort tracks dynamically cleanly
    ranked_tracks = sorted(track_stats.items(), key=lambda kv: (kv[1]["avg_score"], kv[1]["comments"]), reverse=True)
    best_track = ranked_tracks[0][0] if ranked_tracks and ranked_tracks[0][1]["score"] > 0 else "cringe_tease"

    pending_future = [ep for ep in episodes if ep.get("status") == "pending" and int(ep.get("day") or 1) >= 2]
    llm_syn = _llm_synthesize_insights(track_stats, all_comments, pending_future)

    comment_themes = (llm_syn or {}).get("comment_themes") or [
        "Friend-tagging CTAs drive highest reply engagement on college, signal-traffic, and exam-score relatable moments.",
        "Keep everyday setups crisp and recognizable so viewers tag their closest friend within the last beat.",
    ]
    dynamic_guidance = str(
        (llm_syn or {}).get("dynamic_guidance")
        or (
            f"Prioritize fluent conversational comedy in '{best_track}' pacing, punchy relatable hooks in Scene 1, "
            "and a natural friend-tag payoff that turns viewer recognition into Instagram and YouTube comments."
        )
    ).strip()

    insights_payload = {
        "updated_at": now_iso,
        "youtube": {
            "ok": yt_data["ok"],
            "channel": yt_data.get("channel", {}),
            "videos_count": len(yt_data.get("videos") or []),
            "videos": yt_data.get("videos") or [],
            "errors": yt_data.get("errors") or [],
        },
        "instagram": {
            "ok": meta_data["ok"],
            "media_count": len(meta_data.get("ig_media") or []),
            "media": meta_data.get("ig_media") or [],
        },
        "facebook": {
            "videos_count": len(meta_data.get("fb_videos") or []),
            "videos": meta_data.get("fb_videos") or [],
        },
        "recent_comments": all_comments[:40],
        "track_performance": track_stats,
        "top_performing_track": (llm_syn or {}).get("top_performing_track") or best_track,
        "comment_themes": comment_themes,
        "dynamic_guidance": dynamic_guidance,
        "suggested_future_hooks": (llm_syn or {}).get("suggested_future_hooks") or [],
        "meta_errors": meta_data.get("errors") or [],
    }

    if not dry_run:
        _save_json_atomic(INSIGHTS_FILE, insights_payload)

        brain = _load_json_safe(BRAIN_FILE, {})
        brain["updated_at"] = now_iso
        brain["insights_summary"] = {
            "last_synced_at": now_iso,
            "total_remote_videos": (
                len(yt_data.get("videos") or [])
                + len(meta_data.get("ig_media") or [])
                + len(meta_data.get("fb_videos") or [])
            ),
            "total_comments_collected": len(all_comments),
            "top_performing_track": insights_payload["top_performing_track"],
            "track_performance": track_stats,
            "comment_themes": comment_themes[:5],
            "dynamic_guidance": dynamic_guidance,
            "suggested_future_hooks": insights_payload["suggested_future_hooks"][:5],
        }
        _save_json_atomic(BRAIN_FILE, brain)

        # Dynamically annotate un-generated future pending episodes (Day >= 2) with audience signals
        if apply_to_queue and episodes:
            changed_ep = False
            for ep in pending_future[:6]:
                note = dynamic_guidance[:240]
                if ep.get("dynamic_insights_note") != note:
                    ep["dynamic_insights_note"] = note
                    changed_ep = True
            if changed_ep:
                ep_state["episodes"] = episodes
                _save_json_atomic(EPISODES_FILE, ep_state)

    return insights_payload


__all__ = ["BRAIN_FILE", "INSIGHTS_FILE", "sync_zinker_insights"]
