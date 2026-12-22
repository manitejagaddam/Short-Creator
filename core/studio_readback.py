"""Best-effort read-back of Studio (web) episode edits from Supabase into local pipeline state.

Studio saves edits to Supabase only, while the pipeline loads episodes from the git JSON and
upserts them over Supabase -- so, without this module, web edits to pending episodes were
silently overwritten. At the start of a run the runner calls `readback_studio_edits(...)`:

* only episodes whose local status is `pending` / `generated` (never `uploaded`/`scheduled`)
  are considered, and only fields that are (a) Studio-editable (`BASE_READBACK_FIELDS` plus
  `plugin.extra_editable_fields()`), and (b) actual columns of this channel's Supabase table
  (so local-only fields such as `script_override`, `comment_cta`, ... are never touched);
* status, platform URLs/ids, media paths and scheduling state are never overwritten;
* a field is merged only when the Supabase value differs from what the pipeline would push for the
  local episode (`store.sanitize_episode`) AND the Supabase row is not older than the local
  record (`updated_at`; a DB trigger bumps it on every write, so equal values never conflict);
* any problem (no config, HTTP error, bad row) is logged and skipped -- never raised.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any, Callable

from core.shared.util import parse_iso_dt

READBACK_STATUSES: tuple[str, ...] = ("pending", "generated")

# Studio-editable episode fields (superset across channels; filtered by table columns at runtime).
BASE_READBACK_FIELDS: frozenset[str] = frozenset(
    {
        "title",
        "hook",
        "hook_line",
        "takeaway",
        "visual_idea",
        "youtube_title",
        "youtube_description",
        "youtube_tags",
        "instagram_caption",
        "playlist_name",
        "scheduled_date",
        "slot",
        "publish_time_ist",
    }
)

# Never merged, even if a plugin lists them as editable.
NEVER_MERGE_FIELDS: frozenset[str] = frozenset(
    {
        "episode_id",
        "status",
        "video_path",
        "poster_path",
        "storage_video_url",
        "storage_poster_url",
        "youtube_url",
        "instagram_url",
        "facebook_url",
        "youtube_playlist_id",
        "youtube_scheduled_at",
        "facebook_scheduled_at",
        "instagram_schedule_note",
        "last_uploaded_at",
        "updated_at",
        "created_at",
    }
)

LogFn = Callable[[str, str], None]


def _norm(field: str, value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    if isinstance(value, bool):
        return value
    text = str(value).strip()
    if field == "scheduled_date":
        return text[:10]
    if field == "publish_time_ist" and re.match(r"^\d{2}:\d{2}", text):
        return text[:5]
    return text


def editable_readback_fields(plugin: Any, columns: set[str]) -> list[str]:
    """Fields eligible for read-back: (base + plugin extras) - never-merge, limited to DB columns."""
    extra: set[str] = set()
    try:
        extra = {str(f) for f in (plugin.extra_editable_fields() or set())}
    except Exception:
        extra = set()
    allowed = (set(BASE_READBACK_FIELDS) | extra) - set(NEVER_MERGE_FIELDS)
    return sorted(allowed & set(columns))


def readback_studio_edits(
    store: Any,
    plugin: Any,
    state: dict[str, Any],
    *,
    now: dt.datetime | None = None,
    launch_start: dt.date | None = None,
    slots: dict[str, Any] | None = None,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """Merge newer Studio edits from Supabase into `state['episodes']` in place.

    Returns a summary: `{"ok", "skipped", "reason", "merged": {episode_id: [fields]}}`.
    Never raises.
    """

    def _log(level: str, msg: str) -> None:
        if log is not None:
            try:
                log(level, msg)
            except Exception:
                pass

    summary: dict[str, Any] = {"ok": True, "skipped": False, "reason": "", "merged": {}}
    try:
        if store is None or not getattr(store, "configured", False):
            summary.update(skipped=True, reason="supabase_not_configured")
            _log("info", "Studio read-back skipped: Supabase not configured for this channel.")
            return summary
        if not store.can_write():
            summary.update(skipped=True, reason="supabase_no_auth")
            _log("info", "Studio read-back skipped: no usable Supabase credentials.")
            return summary

        episodes = [ep for ep in (state.get("episodes") or []) if isinstance(ep, dict)]
        candidates = [
            ep
            for ep in episodes
            if ep.get("episode_id") is not None
            and str(ep.get("status") or "pending").strip().lower() in READBACK_STATUSES
        ]
        if not candidates:
            summary.update(skipped=True, reason="no_editable_episodes")
            return summary

        # Which columns exist in this channel's table = keys the pipeline itself pushes.
        probe_row = store.sanitize_episode(candidates[0])
        fields = editable_readback_fields(plugin, set(probe_row.keys()))
        if not fields:
            summary.update(skipped=True, reason="no_editable_columns")
            return summary

        rows = store.fetch_episode_rows(fields, statuses=READBACK_STATUSES)
        if rows is None:
            summary.update(ok=False, reason="fetch_failed")
            _log("warning", "Studio read-back: could not fetch Supabase episodes; continuing with local state.")
            return summary
        by_id: dict[int, dict[str, Any]] = {}
        for row in rows:
            try:
                by_id[int(row["episode_id"])] = row
            except Exception:
                continue

        stamp = (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds")
        for ep in candidates:
            try:
                eid = int(ep["episode_id"])
                row = by_id.get(eid)
                if row is None:
                    continue
                if str(row.get("status") or "").strip().lower() == "uploaded":
                    _log("warning", f"Studio read-back: Ep {eid} is 'uploaded' in Supabase but local is not; skipped.")
                    continue
                expected = store.sanitize_episode(ep)
                accepted = [expected]
                compat = getattr(store, "_compat_legacy_slot", None)
                if callable(compat):
                    try:
                        accepted.append(compat(expected))
                    except Exception:
                        pass

                diffs: dict[str, Any] = {}
                for field in fields:
                    if field not in row or field not in expected:
                        continue
                    sb_val = _norm(field, row.get(field))
                    if any(sb_val == _norm(field, acc.get(field)) for acc in accepted):
                        continue
                    diffs[field] = row.get(field)
                if not diffs:
                    continue

                sb_ts = parse_iso_dt(row.get("updated_at"))
                local_ts = parse_iso_dt(ep.get("updated_at"))
                if sb_ts is None and local_ts is not None:
                    continue
                if sb_ts is not None and local_ts is not None and sb_ts <= local_ts:
                    continue  # local record is at least as new -> pipeline/git wins

                for field, value in diffs.items():
                    if value is None:
                        ep[field] = "" if field not in ("youtube_tags",) else []
                    else:
                        ep[field] = value
                if "slot" in diffs or "publish_time_ist" in diffs:
                    for key in ("slot_time_adjusted_from", "slot_time_adjusted_at", "slot_time_adjusted_reason"):
                        ep.pop(key, None)
                if "slot" in diffs and "publish_time_ist" not in diffs and slots:
                    slot_def = slots.get(str(diffs["slot"] or "").strip())
                    slot_time = getattr(slot_def, "time_ist", None) if slot_def is not None else None
                    if slot_time:
                        ep["publish_time_ist"] = slot_time
                if "scheduled_date" in diffs and launch_start is not None:
                    try:
                        sched = dt.date.fromisoformat(str(diffs["scheduled_date"])[:10])
                        day_num = max(1, (sched - launch_start).days + 1)
                        ep["day"] = day_num
                        ep["week"] = (day_num - 1) // 7 + 1
                        ep.pop("postponed_reason", None)
                    except Exception:
                        pass
                if set(diffs) - {"slot", "scheduled_date", "publish_time_ist"}:
                    ep["creator_locked"] = True
                ep["updated_at"] = stamp
                summary["merged"][eid] = sorted(diffs)
                _log("info", f"Studio read-back: merged Ep {eid} fields {sorted(diffs)} from Supabase.")
            except Exception as exc:  # one bad row never blocks the rest
                _log("warning", f"Studio read-back: Ep {ep.get('episode_id')} skipped: {exc}")
        return summary
    except Exception as exc:
        summary.update(ok=False, reason=f"error: {exc}")
        _log("warning", f"Studio read-back failed (continuing with local state): {exc}")
        return summary


__all__ = [
    "BASE_READBACK_FIELDS",
    "NEVER_MERGE_FIELDS",
    "READBACK_STATUSES",
    "editable_readback_fields",
    "readback_studio_edits",
]
