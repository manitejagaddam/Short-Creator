"""Long episode persistence for both channels using their configured REST session."""

from __future__ import annotations

import logging
import os
from typing import Any

import requests

from core.ci.publication_status import resolve_target_date
from core.long_helpers import STATUS_DRAFTING, STATUS_SCRIPT_READY, normalize_long_status
from core.shared.storage_logging import log_http_failure
from core.shared.supabase_rest import uniform_chunk
from core.shared.util import channel_now

logger = logging.getLogger("core.storage")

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


class LongEpisodeStoreMixin:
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

    def _default_scheduled_date(self) -> str:
        raw_target = (os.environ.get("TARGET_DATE") or os.environ.get("INPUT_DATE") or "").strip()
        if raw_target:
            try:
                return resolve_target_date(raw_target).isoformat()
            except ValueError:
                pass
        tz_name = str(getattr(self.cfg, "timezone", "") or "Asia/Kolkata")
        return channel_now(tz_name).date().isoformat()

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
            sched_date = self._default_scheduled_date()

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
                raw_status = str(val or "").strip().lower()
                norm_st = normalize_long_status(val)
                has_story = isinstance(story_obj, dict) and bool(story_obj.get("scenes"))
                has_draft_markers = any(
                    ep.get(k)
                    for k in ("draft_created_at", "draft_story_bible", "draft_acts", "acts", "outline")
                )
                if raw_status == STATUS_DRAFTING or (
                    norm_st == STATUS_SCRIPT_READY and not has_story and has_draft_markers
                ):
                    row[col] = STATUS_DRAFTING
                else:
                    row[col] = norm_st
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
