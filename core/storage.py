"""Per-channel isolated Supabase REST & Storage persistence.

Each channel points to its own separate Supabase project (`cfg.supabase` +
`cfg.env`), never reading `os.environ` or cross-channel credentials.
"""

from __future__ import annotations

import datetime as dt
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import requests

from core.config import ChannelConfig
from core.long_helpers import normalize_long_status
from core.shared.util import SECRET_PATTERNS, apply_secret_patterns, slugify as _slugify  # noqa: F401
from core.shared.supabase_rest import (
    DEFAULT_TIMEOUT,
    SupabaseConfig,
    auth_headers,
    check_supabase_rest_health,
    uniform_chunk,
)

logger = logging.getLogger("core.storage")


def log_http_failure(what: str, resp: Any) -> None:
    """Log a failed Supabase HTTP call with status + truncated (redacted) body."""
    try:
        body = apply_secret_patterns(str(getattr(resp, "text", "") or "")[:300], SECRET_PATTERNS)
        logger.warning("%s failed: HTTP %s %s", what, getattr(resp, "status_code", "?"), body)
    except Exception:  # pragma: no cover - logging must never raise
        pass


_VALID_STATUSES = frozenset({"pending", "generated", "scheduled", "uploaded"})
_VALID_ANALYTICS_PLATFORMS = frozenset({"youtube", "instagram", "facebook"})
_LEGACY_ZINKER_SLOTS = frozenset({"morning_0900", "evening_2000"})

TG_EPISODE_COLUMNS: tuple[str, ...] = (
    "episode_id",
    "sequence_no",
    "playlist_key",
    "day",
    "week",
    "week_label",
    "scheduled_date",
    "slot",
    "publish_time_ist",
    "series",
    "series_key",
    "playlist_name",
    "playlist_volume",
    "playlist_order",
    "visual_mode",
    "use_mascot",
    "title",
    "hook",
    "takeaway",
    "visual_idea",
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "instagram_caption",
    "status",
    "video_path",
    "poster_path",
    "storage_video_url",
    "storage_poster_url",
    "youtube_url",
    "youtube_playlist_id",
    "youtube_scheduled_at",
    "instagram_url",
    "instagram_schedule_note",
    "facebook_url",
    "facebook_scheduled_at",
    "critic_score",
    "llm_source",
    "visual_source",
)

TG_PLAYLIST_COLUMNS: tuple[str, ...] = (
    "key",
    "series_key",
    "series",
    "playlist_name",
    "playlist_volume",
    "slot",
    "publish_time_ist",
    "visual_mode",
    "use_mascot",
    "description",
    "privacy",
    "youtube_playlist_id",
    "youtube_playlist_url",
)

TG_LONG_EPISODE_COLUMNS: tuple[str, ...] = (
    "episode_id",
    "episode_code",
    "channel",
    "is_long_episode",
    "runtime_mode",
    "series_key",
    "series",
    "topic_category",
    "topic_source",
    "playlist_key",
    "playlist_name",
    "use_mascot",
    "tts_lang",
    "subtitle_style",
    "scheduled_date",
    "publish_time_ist",
    "title",
    "hook",
    "hook_framework",
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "instagram_caption",
    "status",
    "aspect",
    "prep_days_needed",
    "prep_day_index",
    "max_images_per_day",
    "scenes_total",
    "scenes_done",
    "rendered_scene_ids",
    "broll_scenes",
    "batches",
    "last_prep_utc_date",
    "staged_scenes_urls",
    "chapters",
    "scenes_timing",
    "media_attributions",
    "script_override",
    "duration_sec",
    "video_16x9_path",
    "video_9x16_path",
    "thumbnail_path",
    "storage_video_url",
    "youtube_url",
    "youtube_playlist_id",
    "youtube_scheduled_at",
    "instagram_url",
    "facebook_url",
    "last_uploaded_at",
    "critic_score",
    "llm_source",
    "visual_source",
    "quota_blocked_until",
    "attempts",
    "quarantined",
    "last_error",
    "postponed_reason",
)

ZINKER_LONG_EPISODE_COLUMNS: tuple[str, ...] = (
    "episode_id",
    "episode_code",
    "channel",
    "is_long_episode",
    "runtime_mode",
    "topic_source",
    "topic_score",
    "trend_angle",
    "playlist_key",
    "playlist_name",
    "scheduled_date",
    "publish_time_ist",
    "title",
    "hook",
    "hook_framework",
    "act1_setup",
    "act2_chaos",
    "act3_twist",
    "setting_hint",
    "characters",
    "youtube_title",
    "youtube_description",
    "youtube_tags",
    "instagram_caption",
    "status",
    "aspect",
    "prep_days_needed",
    "prep_day_index",
    "max_images_per_day",
    "scenes_total",
    "scenes_done",
    "rendered_scene_ids",
    "batches",
    "last_prep_utc_date",
    "staged_scenes_urls",
    "scenes_timing",
    "story_override",
    "duration_sec",
    "video_16x9_path",
    "video_9x16_path",
    "thumbnail_path",
    "storage_video_url",
    "cloudinary_public_id",
    "youtube_url",
    "youtube_playlist_id",
    "youtube_scheduled_at",
    "instagram_url",
    "facebook_url",
    "last_uploaded_at",
    "critic_score",
    "llm_source",
    "visual_source",
    "quota_blocked_until",
    "attempts",
    "quarantined",
    "last_error",
    "postponed_reason",
)


class BaseSupabaseStore(ABC):
    """Abstract Supabase REST/Storage store bound to one isolated `ChannelConfig`."""

    def __init__(self, cfg: ChannelConfig) -> None:
        self.cfg = cfg
        sup = cfg.supabase
        self.supabase_config = SupabaseConfig(
            url=cfg.setting("SUPABASE_URL") or sup.url,
            pub_key=(
                cfg.setting("SUPABASE_PUBLISHABLE_KEY")
                or cfg.setting("SUPABASE_ANON_KEY")
                or sup.publishable_key
            ),
            secret_key=cfg.setting("SUPABASE_SECRET_KEY") or sup.secret_key,
            email=cfg.setting("SUPABASE_ADMIN_EMAIL") or sup.admin_email,
            password=cfg.setting("SUPABASE_ADMIN_PASSWORD") or sup.admin_password,
            bucket=cfg.setting("SUPABASE_STORAGE_BUCKET") or sup.bucket or "studio-media",
            timeout=DEFAULT_TIMEOUT,
        )

    @property
    def configured(self) -> bool:
        return self.supabase_config.configured

    def auth_headers(
        self, extra: dict[str, str] | None = None
    ) -> tuple[dict[str, str] | None, str]:
        return auth_headers(self.supabase_config, extra=extra)

    def can_write(self) -> bool:
        headers, _ = self.auth_headers()
        return headers is not None

    def check_health(self) -> dict[str, Any]:
        """Inspect Supabase REST, auth, and storage bucket health for this channel."""
        probe_table = self.cfg.supabase.episodes_table or "episodes"
        return check_supabase_rest_health(
            self.supabase_config,
            probe_table=probe_table,
            missing_detail=f"Missing SUPABASE_URL or key for channel '{self.cfg.slug}'",
        )

    @abstractmethod
    def sanitize_episode(self, ep: dict[str, Any]) -> dict[str, Any]:
        """Adapt an episode dict to this channel's Supabase episode table schema."""

    def _post_episode_batch(
        self,
        url: str,
        headers: dict[str, str],
        table: str,
        batch: list[dict[str, Any]],
    ) -> bool:
        resp = requests.post(
            f"{url}/rest/v1/{table}",
            params={"on_conflict": "episode_id"},
            headers=headers,
            json=batch,
            timeout=20,
        )
        if not resp.ok:
            log_http_failure("Supabase episodes upsert", resp)
        return bool(resp.ok)

    def upsert_episodes(self, episodes: list[dict[str, Any]]) -> bool:
        """Upsert episodes into this channel's Supabase table with per-row fallback."""
        headers, _ = self.auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
        if headers is None or not episodes:
            return False
        table = self.cfg.supabase.episodes_table
        if not table:
            return False

        rows = [
            self.sanitize_episode(ep)
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_id") is not None
        ]
        if not rows:
            return False

        ok = True
        base_url = self.supabase_config.url
        for i in range(0, len(rows), 25):
            chunk = uniform_chunk(rows[i : i + 25])
            if self._post_episode_batch(base_url, headers, table, chunk):
                continue
            for row in chunk:
                if not self._post_episode_batch(base_url, headers, table, [row]):
                    ok = False
        return ok

    @abstractmethod
    def upsert_playlists(self, playlists: list[dict[str, Any]] | dict[str, Any]) -> bool:
        """Upsert playlist definitions into this channel's Supabase playlists table."""

    @abstractmethod
    def upsert_config(self, state: dict[str, Any]) -> bool:
        """Upsert channel runtime config into this channel's Supabase config table."""

    def record_run(
        self,
        event_type: str,
        episode_id: int | None = None,
        slot: str | None = None,
        status: str = "info",
        details: dict[str, Any] | None = None,
        duration_sec: float | None = None,
    ) -> bool:
        """Insert one pipeline telemetry event row into this channel's runs table."""
        table = self.cfg.supabase.runs_table
        headers, _ = self.auth_headers({"Prefer": "return=minimal"})
        if headers is None or not table:
            return False

        payload_details = dict(details or {})
        row: dict[str, Any] = {
            "event_type": str(event_type or "unknown"),
            "episode_id": episode_id,
            "slot": slot,
            "status": str(status or "info"),
            "details": payload_details,
        }
        if table == "pipeline_runs":
            row["duration_sec"] = duration_sec
        elif duration_sec is not None:
            payload_details.setdefault("duration_sec", duration_sec)

        try:
            resp = requests.post(
                f"{self.supabase_config.url}/rest/v1/{table}",
                headers=headers,
                json=[row],
                timeout=6,
            )
            if not resp.ok:
                log_http_failure("Supabase runs insert", resp)
            return bool(resp.ok)
        except Exception as exc:
            logger.warning("Supabase runs insert error: %s", exc)
            return False

    def record_runs_batch(self, events: list[dict[str, Any]], *, timeout: float = 10.0) -> bool:
        """Insert many telemetry events in ONE request (used by the runner's end-of-run flush).

        Each event dict may carry `event_type`, `episode_id`, `slot`, `status`, `details`,
        `duration_sec` (same meaning as `record_run`).
        """
        table = self.cfg.supabase.runs_table
        headers, _ = self.auth_headers({"Prefer": "return=minimal"})
        if headers is None or not table or not events:
            return False
        rows: list[dict[str, Any]] = []
        for ev in events:
            details = dict(ev.get("details") or {})
            row: dict[str, Any] = {
                "event_type": str(ev.get("event_type") or "unknown"),
                "episode_id": ev.get("episode_id"),
                "slot": ev.get("slot"),
                "status": str(ev.get("status") or "info"),
                "details": details,
            }
            duration = ev.get("duration_sec")
            if table == "pipeline_runs":
                row["duration_sec"] = duration
            elif duration is not None:
                details.setdefault("duration_sec", duration)
            rows.append(row)
        try:
            resp = requests.post(
                f"{self.supabase_config.url}/rest/v1/{table}",
                headers=headers,
                json=rows,
                timeout=timeout,
            )
            if not resp.ok:
                log_http_failure("Supabase runs batch insert", resp)
            return bool(resp.ok)
        except Exception as exc:
            logger.warning("Supabase runs batch insert error: %s", exc)
            return False

    def fetch_episode_rows(
        self,
        columns: list[str] | tuple[str, ...] | None = None,
        *,
        statuses: tuple[str, ...] | None = None,
        timeout: float = 15.0,
    ) -> list[dict[str, Any]] | None:
        """GET episode rows (selected columns + `episode_id`, `status`, `updated_at`) or None on failure."""
        table = self.cfg.supabase.episodes_table
        headers, _ = self.auth_headers()
        if headers is None or not table:
            return None
        wanted = ["episode_id", "status", "updated_at"]
        for col in columns or ():
            if col not in wanted:
                wanted.append(col)
        base_query: dict[str, str] = {"select": ",".join(wanted), "order": "episode_id.asc"}
        if statuses:
            base_query["status"] = f"in.({','.join(statuses)})"
        page_size = 1000
        offset = 0
        all_rows: list[dict[str, Any]] = []
        while True:
            query = {**base_query, "limit": str(page_size), "offset": str(offset)}
            try:
                resp = requests.get(
                    f"{self.supabase_config.url}/rest/v1/{table}",
                    params=query,
                    headers=headers,
                    timeout=timeout,
                )
            except Exception as exc:
                logger.warning("Supabase episodes fetch error: %s", exc)
                return None
            if not resp.ok:
                log_http_failure("Supabase episodes fetch", resp)
                return None
            data = resp.json()
            if not isinstance(data, list):
                return None
            all_rows.extend(data)
            if len(data) < page_size:
                break
            offset += page_size
        return all_rows

    def long_episodes_table(self, table: str | None = None) -> str:
        """Resolve the isolated Supabase table for this channel's multi-day long episodes."""
        explicit = str(table or "").strip()
        if explicit:
            return explicit
        cfg_table = str(getattr(self.cfg.supabase, "long_episodes_table", "") or "").strip()
        if cfg_table:
            return cfg_table
        extra_table = str((self.cfg.extra or {}).get("long_episodes_table") or "").strip()
        if extra_table:
            return extra_table
        if self.cfg.supabase.episodes_table == "zinker_episodes" or self.cfg.slug == "zinker":
            return "zinker_long_episodes"
        return "long_episodes"

    def sanitize_long_episode(
        self, ep: dict[str, Any], *, table: str | None = None
    ) -> dict[str, Any]:
        """Adapt a long-episode dict to `long_episodes` or `zinker_long_episodes` schema."""
        target_table = self.long_episodes_table(table)
        is_zinker = target_table == "zinker_long_episodes" or (
            self.cfg.supabase.episodes_table == "zinker_episodes" and table is None
        )
        columns = ZINKER_LONG_EPISODE_COLUMNS if is_zinker else TG_LONG_EPISODE_COLUMNS

        ep_id = int(ep["episode_id"])
        sched_date = str(ep.get("scheduled_date") or "").strip()[:10]
        if not sched_date:
            sched_date = dt.date.today().isoformat()

        rendered_ids: list[int] = []
        for raw_id in ep.get("rendered_scene_ids") or []:
            try:
                rendered_ids.append(int(raw_id))
            except (TypeError, ValueError):
                continue

        story_obj = ep.get("story_override") if is_zinker else ep.get("script_override")
        if not isinstance(story_obj, dict):
            story_obj = ep.get("story_override") or ep.get("script_override")
        story_scenes = story_obj.get("scenes") if isinstance(story_obj, dict) else None
        scenes_total = max(
            0,
            int(
                ep.get("scenes_total")
                or ep.get("scene_count")
                or (len(story_scenes) if isinstance(story_scenes, list) else 0)
            ),
        )
        scenes_done = max(0, int(ep.get("scenes_done") or len(rendered_ids)))

        def _opt_text(val: Any) -> str | None:
            cleaned = "" if val is None else str(val).strip()
            return cleaned or None

        def _opt_float(val: Any) -> float | None:
            if val is None or val == "":
                return None
            try:
                return float(val)
            except (TypeError, ValueError):
                return None

        nullable_cols = {
            "last_prep_utc_date",
            "video_16x9_path",
            "video_9x16_path",
            "thumbnail_path",
            "storage_video_url",
            "cloudinary_public_id",
            "youtube_url",
            "youtube_playlist_id",
            "youtube_scheduled_at",
            "instagram_url",
            "facebook_url",
            "last_uploaded_at",
            "llm_source",
            "visual_source",
            "quota_blocked_until",
            "last_error",
            "postponed_reason",
        }
        list_cols = {
            "youtube_tags",
            "broll_scenes",
            "batches",
            "chapters",
            "scenes_timing",
            "media_attributions",
            "act2_chaos",
            "characters",
        }
        float_cols = {"duration_sec", "critic_score", "topic_score"}

        row: dict[str, Any] = {}
        for col in columns:
            val = ep.get(col)
            if col == "episode_id":
                row[col] = ep_id
            elif col == "episode_code":
                row[col] = str(val or f"SP{ep_id:02d}")
            elif col == "channel":
                row[col] = str(val or self.cfg.slug or ("zinker" if is_zinker else "tiny_genius"))
            elif col in ("is_long_episode",):
                row[col] = bool(ep.get(col, True))
            elif col in ("use_mascot", "quarantined"):
                row[col] = bool(val)
            elif col == "runtime_mode":
                row[col] = str(val or "long_special")
            elif col == "scheduled_date":
                row[col] = sched_date
            elif col == "publish_time_ist":
                row[col] = str(val or ("17:30" if is_zinker else "21:30"))
            elif col == "title":
                row[col] = str(val or f"{self.cfg.display_name} Long {ep_id}")
            elif col == "status":
                row[col] = normalize_long_status(val)
            elif col == "aspect":
                row[col] = str(val or "16:9")
            elif col == "prep_days_needed":
                row[col] = max(0, int(val if val is not None else 2))
            elif col == "prep_day_index":
                row[col] = max(0, int(val or 0))
            elif col == "max_images_per_day":
                row[col] = max(1, int(val or 12))
            elif col == "scenes_total":
                row[col] = scenes_total
            elif col == "scenes_done":
                row[col] = scenes_done
            elif col == "attempts":
                row[col] = max(0, int(val or 0))
            elif col == "rendered_scene_ids":
                row[col] = rendered_ids
            elif col == "staged_scenes_urls":
                row[col] = dict(val) if isinstance(val, dict) else {}
            elif col in ("script_override", "story_override"):
                row[col] = story_obj if isinstance(story_obj, dict) else None
            elif col in list_cols:
                row[col] = list(val) if isinstance(val, list) else (list(val) if val else [])
            elif col in float_cols:
                row[col] = _opt_float(val)
            elif col in nullable_cols:
                row[col] = _opt_text(val)
            elif col == "playlist_key" and is_zinker:
                row[col] = str(val or "zinker_comedy_specials")
            elif col == "playlist_name" and is_zinker:
                row[col] = str(val or "Zinker Comedy Specials")
            elif col == "topic_source" and is_zinker:
                row[col] = str(val or "college_life")
            elif col == "tts_lang":
                row[col] = str(val or "te-IN")
            elif col == "subtitle_style":
                row[col] = str(val or "tenglish")
            else:
                row[col] = "" if val is None else str(val)
        return row

    def _post_on_conflict_batch(
        self,
        headers: dict[str, str],
        table: str,
        batch: list[dict[str, Any]],
        *,
        on_conflict: str = "episode_id",
        what: str = "Supabase upsert",
    ) -> bool:
        try:
            resp = requests.post(
                f"{self.supabase_config.url}/rest/v1/{table}",
                params={"on_conflict": on_conflict},
                headers=headers,
                json=batch,
                timeout=20,
            )
        except Exception as exc:
            logger.warning("%s error: %s", what, exc)
            return False
        if not resp.ok:
            log_http_failure(what, resp)
        return bool(resp.ok)

    def upsert_long_episodes(
        self, episodes: list[dict[str, Any]], table: str | None = None
    ) -> bool:
        """Upsert multi-day long episodes into the channel's dedicated long-episode table."""
        target_table = self.long_episodes_table(table)
        headers, _ = self.auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
        if headers is None or not episodes or not target_table:
            return False

        rows = [
            self.sanitize_long_episode(ep, table=target_table)
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_id") is not None
        ]
        if not rows:
            return False

        ok = True
        for i in range(0, len(rows), 25):
            chunk = uniform_chunk(rows[i : i + 25])
            if self._post_on_conflict_batch(
                headers, target_table, chunk, what=f"Supabase {target_table} upsert"
            ):
                continue
            for row in chunk:
                if not self._post_on_conflict_batch(
                    headers, target_table, [row], what=f"Supabase {target_table} upsert"
                ):
                    ok = False
        return ok

    def fetch_long_episodes(
        self,
        table: str | None = None,
        *,
        columns: list[str] | tuple[str, ...] | None = None,
        statuses: tuple[str, ...] | None = None,
        timeout: float = 15.0,
    ) -> list[dict[str, Any]] | None:
        """GET long-episode rows from the dedicated long-episode table, or None on failure."""
        target_table = self.long_episodes_table(table)
        headers, _ = self.auth_headers()
        if headers is None or not target_table:
            return None

        if columns:
            wanted = ["episode_id", "status", "updated_at"]
            for col in columns:
                if col not in wanted:
                    wanted.append(col)
            select_expr = ",".join(wanted)
        else:
            select_expr = "*"

        base_query: dict[str, str] = {"select": select_expr, "order": "episode_id.asc"}
        if statuses:
            base_query["status"] = f"in.({','.join(statuses)})"

        page_size = 1000
        offset = 0
        all_rows: list[dict[str, Any]] = []
        while True:
            query = {**base_query, "limit": str(page_size), "offset": str(offset)}
            try:
                resp = requests.get(
                    f"{self.supabase_config.url}/rest/v1/{target_table}",
                    params=query,
                    headers=headers,
                    timeout=timeout,
                )
            except Exception as exc:
                logger.warning("Supabase %s fetch error: %s", target_table, exc)
                return None
            if not resp.ok:
                log_http_failure(f"Supabase {target_table} fetch", resp)
                return None
            data = resp.json()
            if not isinstance(data, list):
                return None
            all_rows.extend(data)
            if len(data) < page_size:
                break
            offset += page_size
        return all_rows

    def storage_object_key(self, ep: dict[str, Any], kind: str = "video") -> str:
        """Compute object key inside this channel's Storage bucket."""
        ep_id = int(ep.get("episode_id") or 0)
        if kind == "poster":
            return f"posters/ep_{ep_id:02d}/ep_{ep_id:02d}_poster.png"
        video_name = str(ep.get("video_path") or "").strip()
        fname = Path(video_name).name if video_name else f"ep_{ep_id:02d}.mp4"
        return f"episodes/ep_{ep_id:02d}/{fname}"

    def sync_media(
        self,
        ep: dict[str, Any],
        video_path: Path | None = None,
        poster_path: Path | None = None,
    ) -> bool:
        """Keep Studio playback links in Supabase and the actual media in Cloudinary."""
        from core.shared.cloudinary_client import parse_cloudinary_url, upload_to_cloudinary
        from core.ci.artifact_retention import fingerprint
        changed=False
        for path,kind,field in ((video_path,"video","storage_video_url"),(poster_path,"image","storage_poster_url")):
            if path and Path(path).is_file():
                cfg=parse_cloudinary_url(self.cfg.setting("CLOUDINARY_URL"))
                url,_=upload_to_cloudinary(path,cfg,resource_type=kind,
                    public_id=f"studio/{self.cfg.slug}/{fingerprint(Path(path))}")
                if ep.get(field)!=url:
                    ep[field]=url
                    changed=True
        return changed

    def upsert_analytics(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Upsert deduplicated analytics rows into `cfg.supabase.analytics_table`."""
        table = (self.cfg.supabase.analytics_table or "").strip()
        if not table:
            return {
                "ok": True,
                "skipped": True,
                "reason": "analytics_table_not_configured",
                "upserted": 0,
            }

        cleaned: dict[tuple[int, str], dict[str, Any]] = {}
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        for row in rows or []:
            if row.get("episode_id") is None:
                continue
            platform = str(row.get("platform") or "").strip().lower()
            if platform not in _VALID_ANALYTICS_PLATFORMS:
                continue
            ep_id = int(row["episode_id"])
            raw_pct = row.get("avg_view_percentage")
            avg_pct: float | None
            if raw_pct is None or raw_pct == "":
                avg_pct = None
            else:
                try:
                    avg_pct = round(max(0.0, min(999.99, float(raw_pct))), 2)
                except (TypeError, ValueError):
                    avg_pct = None
            cleaned[(ep_id, platform)] = {
                "episode_id": ep_id,
                "platform": platform,
                "views": max(0, int(row.get("views") or 0)),
                "likes": max(0, int(row.get("likes") or 0)),
                "comments": max(0, int(row.get("comments") or 0)),
                "avg_view_percentage": avg_pct,
                "fetched_at": str(row.get("fetched_at") or now_iso),
            }

        payload = list(cleaned.values())
        if not payload:
            return {"ok": True, "skipped": True, "reason": "no_matched_rows", "upserted": 0}

        headers, mode = self.auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
        if headers is None:
            return {"ok": False, "skipped": True, "reason": mode, "upserted": 0}

        ok = True
        errors: list[str] = []
        upserted = 0
        for i in range(0, len(payload), 25):
            chunk = uniform_chunk(payload[i : i + 25])
            try:
                resp = requests.post(
                    f"{self.supabase_config.url}/rest/v1/{table}",
                    params={"on_conflict": "episode_id,platform"},
                    headers=headers,
                    json=chunk,
                    timeout=DEFAULT_TIMEOUT,
                )
                if resp.ok:
                    upserted += len(chunk)
                else:
                    ok = False
                    errors.append(f"HTTP {resp.status_code}: {resp.text[:180]}")
            except Exception as exc:
                ok = False
                errors.append(str(exc)[:180])

        return {
            "ok": ok,
            "skipped": False,
            "auth_mode": mode,
            "upserted": upserted,
            "errors": errors,
        }


class ChannelSupabaseStore(BaseSupabaseStore):
    """Schema-aware Supabase store supporting `episodes`, `zinker_episodes`, and new channels."""

    def _is_zinker_schema(self) -> bool:
        return self.cfg.supabase.episodes_table == "zinker_episodes"

    def _default_launch_date(self) -> dt.date:
        try:
            return dt.date.fromisoformat(self.cfg.launch_start_date)
        except Exception:
            return dt.date(2026, 12, 7)

    def _first_slot_key_and_time(self) -> tuple[str, str]:
        if self.cfg.slots:
            first = next(iter(self.cfg.slots.values()))
            return first.key, first.time_ist
        return ("morning_0900", "09:00") if self._is_zinker_schema() else ("slot_1_0730", "07:30")

    def sanitize_episode(self, ep: dict[str, Any]) -> dict[str, Any]:
        if self._is_zinker_schema():
            return self._sanitize_zinker_episode(ep)
        return self._sanitize_standard_episode(ep)

    def _sanitize_standard_episode(self, ep: dict[str, Any]) -> dict[str, Any]:
        ep_id = int(ep["episode_id"])
        day = max(1, int(ep.get("day") or 1))
        week = max(1, int(ep.get("week") or (((day - 1) // 7) + 1)))
        sched_date = str(ep.get("scheduled_date") or "").strip()
        if not sched_date:
            sched_date = (self._default_launch_date() + dt.timedelta(days=day - 1)).isoformat()

        skey = str(ep.get("series_key") or "").strip() or _slugify(
            str(ep.get("series") or ep.get("playlist_name") or ep.get("slot") or "general")
        )
        vol = int(ep.get("playlist_volume") or 1)
        default_slot, default_time = self._first_slot_key_and_time()

        non_null_text = {
            "week_label",
            "slot",
            "series",
            "title",
            "hook",
            "takeaway",
            "visual_idea",
            "youtube_title",
            "youtube_description",
            "instagram_caption",
        }
        row: dict[str, Any] = {}
        for col in TG_EPISODE_COLUMNS:
            val = ep.get(col)
            if col in ("youtube_scheduled_at", "facebook_scheduled_at") and val == "":
                val = None
            elif col == "day":
                val = day
            elif col == "week":
                val = week
            elif col == "scheduled_date":
                val = sched_date
            elif col == "sequence_no":
                val = int(val or ep_id)
            elif col in non_null_text:
                if col == "slot" and not val:
                    val = default_slot
                else:
                    val = "" if val is None else str(val)
            elif col == "youtube_tags":
                val = list(val) if isinstance(val, list) else (list(val) if val else [])
            elif col == "playlist_key":
                val = str(val or f"{skey}_v{vol}")
            elif col == "series_key":
                val = str(val or skey)
            elif col in ("playlist_volume", "playlist_order"):
                val = int(val or 1)
            elif col == "use_mascot":
                val = bool(val)
            elif col == "visual_mode":
                val = str(val or "storybook_ai")
            elif col == "publish_time_ist":
                val = str(val or default_time)
            elif col == "status":
                st = str(val or "pending").strip().lower()
                val = st if st in _VALID_STATUSES else "pending"
            row[col] = val
        return row

    def _sanitize_zinker_episode(self, ep: dict[str, Any]) -> dict[str, Any]:
        ep_id = int(ep["episode_id"])
        day = max(1, int(ep.get("day") or 1))
        sched_date = str(ep.get("scheduled_date") or "").strip()
        if not sched_date:
            sched_date = (self._default_launch_date() + dt.timedelta(days=day - 1)).isoformat()
        raw_status = str(ep.get("status") or "pending").strip().lower()
        status = raw_status if raw_status in _VALID_STATUSES else "pending"

        def _text(val: Any, default: str = "") -> str:
            return default if val is None else str(val)

        def _list(val: Any) -> list[Any]:
            return list(val) if isinstance(val, list) else (list(val) if val else [])

        def _opt_text(val: Any) -> str | None:
            cleaned = "" if val is None else str(val).strip()
            return cleaned or None

        return {
            "episode_id": ep_id,
            "rank": int(ep.get("rank") or ep_id),
            "day": day,
            "scheduled_date": sched_date,
            "slot": _text(ep.get("slot"), "morning_0900") or "morning_0900",
            "publish_time_ist": _text(ep.get("publish_time_ist"), "09:00") or "09:00",
            "genre": _text(ep.get("genre")),
            "title": _text(ep.get("title"), f"{self.cfg.display_name} Episode {ep_id}")
            or f"{self.cfg.display_name} Episode {ep_id}",
            "hook_line": _text(ep.get("hook_line")),
            "problem": _text(ep.get("problem")),
            "escalation": _list(ep.get("escalation")),
            "twist": _text(ep.get("twist")),
            "lesson": _text(ep.get("lesson")),
            "next_tease": _text(ep.get("next_tease")),
            "characters": _list(ep.get("characters")),
            "props_used": _list(ep.get("props_used")),
            "status": status,
            "video_path": _opt_text(ep.get("video_path")),
            "storage_video_url": _opt_text(ep.get("storage_video_url")),
            "youtube_url": _opt_text(ep.get("youtube_url")),
            "instagram_url": _opt_text(ep.get("instagram_url")),
            "facebook_url": _opt_text(ep.get("facebook_url")),
        }

    @staticmethod
    def _compat_legacy_slot(row: dict[str, Any]) -> dict[str, Any]:
        slot = str(row.get("slot") or "morning_0900")
        if slot in _LEGACY_ZINKER_SLOTS:
            return row
        time_str = str(row.get("publish_time_ist") or "14:30").strip()
        try:
            hour = int(time_str.split(":", 1)[0])
        except ValueError:
            hour = 14
        patched = dict(row)
        patched["slot"] = "morning_0900" if hour < 12 else "evening_2000"
        return patched

    def _post_episode_batch(
        self,
        url: str,
        headers: dict[str, str],
        table: str,
        batch: list[dict[str, Any]],
    ) -> bool:
        endpoint = f"{url}/rest/v1/{table}"
        params = {"on_conflict": "episode_id"}
        resp = requests.post(endpoint, params=params, headers=headers, json=batch, timeout=20)
        if resp.ok:
            return True
        if (
            self._is_zinker_schema()
            and resp.status_code == 400
            and "23514" in (resp.text or "")
            and ("zinker_episodes_slot_check" in (resp.text or "") or "slot" in (resp.text or ""))
        ):
            compat_batch = [self._compat_legacy_slot(r) for r in batch]
            r_compat = requests.post(
                endpoint, params=params, headers=headers, json=compat_batch, timeout=20
            )
            if not r_compat.ok:
                log_http_failure("Supabase zinker episodes upsert (compat slot)", r_compat)
            return bool(r_compat.ok)
        log_http_failure("Supabase zinker episodes upsert", resp)
        return False

    def upsert_playlists(self, playlists: list[dict[str, Any]] | dict[str, Any]) -> bool:
        """Upsert playlist rows into `cfg.supabase.playlists_table`."""
        table = self.cfg.supabase.playlists_table
        headers, _ = self.auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
        if headers is None or not table:
            return False

        if isinstance(playlists, list):
            entries = playlists
        elif isinstance(playlists, dict) and isinstance(playlists.get("playlists"), list):
            entries = playlists["playlists"]
        elif isinstance(playlists, dict):
            entries = [playlists]
        else:
            return False

        default_slot, default_time = self._first_slot_key_and_time()
        rows: list[dict[str, Any]] = []
        for pl in entries:
            if not isinstance(pl, dict):
                continue
            key = str(pl.get("key") or pl.get("playlist_key") or "").strip()
            if not key:
                continue
            if self._is_zinker_schema():
                rows.append(
                    {
                        "key": key,
                        "playlist_name": str(
                            pl.get("playlist_name") or pl.get("title") or key
                        ),
                        "description": str(pl.get("description") or ""),
                        "privacy": str(pl.get("privacy") or self.cfg.default_privacy),
                        "youtube_playlist_id": pl.get("youtube_playlist_id") or None,
                        "youtube_playlist_url": pl.get("youtube_playlist_url") or None,
                    }
                )
            else:
                item = {col: pl.get(col) for col in TG_PLAYLIST_COLUMNS}
                item["key"] = key
                item["series_key"] = str(item.get("series_key") or key)
                item["series"] = str(item.get("series") or item.get("playlist_name") or key)
                item["playlist_name"] = str(item.get("playlist_name") or item["series"])
                item["playlist_volume"] = int(item.get("playlist_volume") or 1)
                item["slot"] = str(item.get("slot") or default_slot)
                item["publish_time_ist"] = str(item.get("publish_time_ist") or default_time)
                item["visual_mode"] = str(item.get("visual_mode") or "storybook_ai")
                item["use_mascot"] = bool(item.get("use_mascot"))
                item["description"] = (
                    "" if item.get("description") is None else str(item["description"])
                )
                item["privacy"] = str(item.get("privacy") or self.cfg.default_privacy)
                rows.append(item)

        if not rows:
            return False

        resp = requests.post(
            f"{self.supabase_config.url}/rest/v1/{table}",
            params={"on_conflict": "key"},
            headers=headers,
            json=uniform_chunk(rows),
            timeout=DEFAULT_TIMEOUT,
        )
        if not resp.ok:
            log_http_failure("Supabase playlists upsert", resp)
        return bool(resp.ok)

    def upsert_config(self, state: dict[str, Any]) -> bool:
        """Merge and upsert runtime configuration into `cfg.supabase.config_table`."""
        table = self.cfg.supabase.config_table
        row_id = self.cfg.supabase.config_row_id or "default"
        headers, _ = self.auth_headers({"Prefer": "resolution=merge-duplicates,return=minimal"})
        if headers is None or not table:
            return False

        existing_cfg: dict[str, Any] = {}
        try:
            r_get = requests.get(
                f"{self.supabase_config.url}/rest/v1/{table}",
                params={"id": f"eq.{row_id}", "select": "config"},
                headers=headers,
                timeout=DEFAULT_TIMEOUT,
            )
            if not r_get.ok:
                log_http_failure("Supabase config fetch", r_get)
                return False
            records = r_get.json()
            if not isinstance(records, list) or len(records) > 1:
                return False
            if records:
                raw_cfg = records[0].get("config")
                if not isinstance(raw_cfg, dict):
                    return False
                existing_cfg = dict(raw_cfg)
        except Exception as exc:
            logger.warning("Supabase config read failed (%s), preserving existing settings", type(exc).__name__)
            return False

        merged_cfg: dict[str, Any] = {
            **existing_cfg,
            "channel_name": state.get(
                "channel_name", existing_cfg.get("channel_name", self.cfg.display_name)
            ),
            "launch_start_date": state.get(
                "launch_start_date",
                existing_cfg.get("launch_start_date", self.cfg.launch_start_date),
            ),
            "timezone": state.get("timezone", existing_cfg.get("timezone", self.cfg.timezone)),
            "daily_quota": int(
                self.cfg.daily_quota
                or state.get("daily_quota")
                or existing_cfg.get("daily_quota")
                or 3
            ),
        }
        if "slots" in state or self.cfg.slots or self._is_zinker_schema():
            merged_cfg["slots"] = list(
                state.get("slots") or list(self.cfg.slots.keys()) or existing_cfg.get("slots") or []
            )
        if not self._is_zinker_schema():
            merged_cfg["social_handles"] = state.get(
                "social_handles", existing_cfg.get("social_handles", {})
            )
            merged_cfg["notes"] = state.get("notes", existing_cfg.get("notes", ""))
        if "token_health" in state:
            merged_cfg["token_health"] = state["token_health"]
        if state.get("last_uploaded_at"):
            merged_cfg["last_uploaded_at"] = str(state["last_uploaded_at"])
        if state.get("last_uploaded_ep_id") is not None:
            merged_cfg["last_uploaded_ep_id"] = int(state["last_uploaded_ep_id"])

        payload: dict[str, Any] = {"id": row_id, "config": merged_cfg}
        if self._is_zinker_schema():
            payload["channel_name"] = str(merged_cfg["channel_name"])
            if self.supabase_config.email:
                payload["admin_email"] = self.supabase_config.email

        resp = requests.post(
            f"{self.supabase_config.url}/rest/v1/{table}",
            params={"on_conflict": "id"},
            # An empty read may also mean the current role cannot see the row.
            # Only the creator of a new row may initialize its config.
            headers=headers if records else {
                **headers, "Prefer": "resolution=ignore-duplicates,return=representation"
            },
            json=[payload],
            timeout=DEFAULT_TIMEOUT,
        )
        if not resp.ok:
            log_http_failure("Supabase config upsert", resp)
            return False
        return bool(records or resp.json())

    def prune_stale_pending_episodes(self, valid_ids: set[int]) -> int:
        """Delete orphaned `pending` Supabase rows whose `episode_id` is absent from `valid_ids`."""
        table = self.cfg.supabase.episodes_table
        headers, _ = self.auth_headers({"Prefer": "return=minimal"})
        if headers is None or not table or not valid_ids:
            return 0
        rows = self.fetch_episode_rows(columns=["status"])
        if rows is None:
            return 0
        stale_ids = sorted(
            int(r["episode_id"])
            for r in rows
            if r.get("episode_id") is not None
            and int(r["episode_id"]) not in valid_ids
            and str(r.get("status") or "").strip().lower() == "pending"
        )
        if not stale_ids:
            return 0
        deleted = 0
        for i in range(0, len(stale_ids), 25):
            chunk = stale_ids[i : i + 25]
            id_list = ",".join(str(x) for x in chunk)
            resp = requests.delete(
                f"{self.supabase_config.url}/rest/v1/{table}",
                params={"episode_id": f"in.({id_list})", "status": "eq.pending"},
                headers=headers,
                timeout=DEFAULT_TIMEOUT,
            )
            if resp.ok:
                deleted += len(chunk)
            else:
                log_http_failure("Supabase stale pending prune", resp)
        return deleted

    def storage_object_key(self, ep: dict[str, Any], kind: str = "video") -> str:
        """Compute channel-compatible Supabase Storage object key."""
        if not self._is_zinker_schema() and self.cfg.slug == "tiny_genius":
            try:
                from tinygenius.output_paths import storage_object_key as tg_storage_key

                return tg_storage_key(ep, kind=kind)
            except Exception as exc:
                logger.warning("tinygenius storage key helper unavailable, using default: %s", exc)
        return super().storage_object_key(ep, kind=kind)


__all__ = [
    "BaseSupabaseStore",
    "ChannelSupabaseStore",
    "TG_EPISODE_COLUMNS",
    "TG_LONG_EPISODE_COLUMNS",
    "TG_PLAYLIST_COLUMNS",
    "ZINKER_LONG_EPISODE_COLUMNS",
    "log_http_failure",
]
