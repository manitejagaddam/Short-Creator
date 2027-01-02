"""Channel-specific episode column mapping and legacy slot conversion."""

from __future__ import annotations

import datetime as dt
from typing import Any

from core.shared.util import slugify as _slugify


_VALID_STATUSES = frozenset({"pending", "generated", "scheduled", "uploaded"})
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

class EpisodeRowsMixin:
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
        return ("morning_0900", "09:00") if self._is_zinker_schema() else ("slot_1_0730", "09:30")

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

    def _retry_legacy_slots(self, resp, batch):
        if (
            self._is_zinker_schema()
            and resp.status_code == 400
            and "23514" in (resp.text or "")
            and "slot" in (resp.text or "")
        ):
            return [self._compat_legacy_slot(row) for row in batch]
        return None
