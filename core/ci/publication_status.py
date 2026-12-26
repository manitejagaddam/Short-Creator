"""Show delivery outcomes separately from the GitHub job exit code."""

import datetime as dt
import json
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ALLOWED_PLATFORMS = ("youtube", "instagram", "facebook")
DEFAULT_REQUIRED_PLATFORMS = ("youtube", "instagram")
MAX_SCHEDULE_LAG_MINUTES = 180
_CRON_PART_RE = re.compile(r"^\d+(?:,\d+)*$")


def parse_cron_last_fire(cron_expr, *, now=None, skew_seconds=120):
    """Return `(fire_utc_dt, fire_ist_date, lag_minutes)` for the latest cron fire <= now.

    Supports standard 5-field UTC crons (`min hour * * dow`) with integer or
    comma-separated minute/hour lists and `*` or single/list `dow` (`0-7`,
    normalizing `7 -> 0` for Sunday). Returns `None` if empty or unsupported.

    `skew_seconds` is clamped to `[0, 120]` so only fires within +/-2m of a
    scheduled mark snap forward to that mark. Note: for paired retry crons
    (e.g. `30 13,14 * * *`, `17 0,2 * * *`), the retry mark (`14:30 UTC` /
    `02:17 UTC`) is itself a valid scheduled fire, so normal retry invocations
    (e.g. `14:31 UTC` -> `lag=1m`) pass while stalled invocations (e.g.
    `17:31 UTC` -> `lag=181m`) exceed `MAX_SCHEDULE_LAG_MINUTES`. A primary
    fire delayed past `next_mark - 2m` cannot be distinguished from the retry
    fire using `(cron_expr, now)` alone; pass an explicit `TARGET_DATE` /
    `INPUT_DATE` when exact fire identity is required.
    """
    text = str(cron_expr or "").strip()
    if not text:
        return None
    fields = text.split()
    if len(fields) != 5:
        return None
    min_field, hour_field, dom, month, dow = fields
    if dom != "*" or month != "*":
        return None
    if not _CRON_PART_RE.fullmatch(min_field) or not _CRON_PART_RE.fullmatch(hour_field):
        return None
    minutes = sorted({int(part) for part in min_field.split(",")})
    hours = sorted({int(part) for part in hour_field.split(",")})
    if any(m < 0 or m > 59 for m in minutes) or any(h < 0 or h > 23 for h in hours):
        return None
    allowed_dows = None
    if dow != "*":
        if not _CRON_PART_RE.fullmatch(dow):
            return None
        parsed_dows = [int(part) for part in dow.split(",")]
        if any(d < 0 or d > 7 for d in parsed_dows):
            return None
        allowed_dows = {0 if d == 7 else d for d in parsed_dows}

    current = now if now is not None else dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None:
        now_utc = current.replace(tzinfo=IST).astimezone(dt.timezone.utc)
    else:
        now_utc = current.astimezone(dt.timezone.utc)
    # Paired retry crons (30 13,14 * * *, 17 0,2 * * *) treat the retry mark as a valid fire;
    # keep skew bounded to [0, 120]s so 14:31 UTC reports lag=1m without false-skipping.
    bounded_skew = min(max(0, int(skew_seconds)), 120)
    horizon = now_utc + dt.timedelta(seconds=bounded_skew)

    latest = None
    day_offsets = range(-7, 1) if allowed_dows is not None else (-2, -1, 0)
    for day_offset in day_offsets:
        day = now_utc.date() + dt.timedelta(days=day_offset)
        if allowed_dows is not None and (day.weekday() + 1) % 7 not in allowed_dows:
            continue
        for hour in hours:
            for minute in minutes:
                candidate = dt.datetime(
                    day.year, day.month, day.day, hour, minute, tzinfo=dt.timezone.utc
                )
                if candidate <= horizon and (latest is None or candidate > latest):
                    latest = candidate
    if latest is None:
        return None
    lag_minutes = max(0, int((now_utc - latest).total_seconds() // 60))
    return latest, latest.astimezone(IST).date(), lag_minutes


def resolve_target_date(raw=None, *, now=None, schedule=None):
    """Resolve and validate the logical IST target date (YYYY-MM-DD).

    Precedence: explicit `raw` -> `TARGET_DATE` -> `INPUT_DATE` -> cron `schedule`
    (`INPUT_SCHEDULE`) -> current IST date.
    """
    if raw is None:
        raw = os.getenv("TARGET_DATE") or os.getenv("INPUT_DATE") or ""
    if isinstance(raw, dt.datetime):
        return raw.astimezone(IST).date() if raw.tzinfo else raw.date()
    if isinstance(raw, dt.date):
        return raw
    text = str(raw).strip()
    if not text:
        cron = schedule if schedule is not None else os.getenv("INPUT_SCHEDULE", "")
        derived = parse_cron_last_fire(cron, now=now)
        if derived is not None:
            return derived[1]
        current = now if now is not None else dt.datetime.now(IST)
        if current.tzinfo is not None:
            return current.astimezone(IST).date()
        return current.date()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("Invalid target_date: expected YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise ValueError("Invalid target_date: expected YYYY-MM-DD") from None


def normalize_required_platforms(raw=None):
    """Normalize allowlisted receipt platform names."""
    if raw is None:
        return DEFAULT_REQUIRED_PLATFORMS
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    result = []
    for item in items:
        name = str(item or "").strip().lower()
        if not name:
            continue
        if name not in ALLOWED_PLATFORMS:
            raise ValueError("Unsupported platform in required_platforms")
        if name not in result:
            result.append(name)
    return tuple(result) if result else DEFAULT_REQUIRED_PLATFORMS


def _safe_episode_id(value):
    text = str(value if value is not None else "").strip()
    return text if text.isascii() and text.isdecimal() else "none"


def _safe_slot(value):
    text = str(value or "").strip()
    return text if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", text) else "unknown"


def _stamp_on_date(stamp, target):
    if not stamp:
        return False
    try:
        value = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return False
    return bool(value.tzinfo and value.astimezone(IST).date() == target)


def receipts_today(episodes, day):
    target = resolve_target_date(day)
    urls = set()
    for ep in episodes:
        if not ep.get("youtube_url"):
            continue
        stamp = (
            ep.get("youtube_scheduled_at")
            or ep.get("youtube_uploaded_at")
            or ep.get("last_uploaded_at")
        )
        if _stamp_on_date(stamp, target):
            urls.add(ep["youtube_url"])
    return len(urls)


def receipt_status(ep, day, required_platforms=DEFAULT_REQUIRED_PLATFORMS):
    """Return strictly boolean/metadata delivery status for one episode on day."""
    target = resolve_target_date(day)
    required = normalize_required_platforms(required_platforms)
    has_yt_url = bool(str(ep.get("youtube_url") or "").strip())
    has_ig = bool(ep.get("instagram_url") or ep.get("ig_media_id"))
    on_target_date = str(ep.get("scheduled_date") or "")[:10] == target.isoformat()
    yt_on_target = bool(receipts_today([ep], target))
    # Keep receipts_today() strictly date-scoped for daily quota reporting while
    # accepting cross-day / duplicate-guarded YouTube receipts for this episode.
    yt_ok = yt_on_target or (
        has_yt_url and (on_target_date or _stamp_on_date(ep.get("last_uploaded_at"), target))
    )
    ig_stamp = (
        ep.get("ig_uploaded_at")
        or ep.get("instagram_uploaded_at")
        or ep.get("instagram_scheduled_at")
        or ep.get("last_uploaded_at")
    )
    if ig_stamp:
        ig_ok = has_ig and (on_target_date or _stamp_on_date(ig_stamp, target))
    else:
        ig_ok = has_ig and (
            on_target_date or (not ep.get("scheduled_date") and yt_on_target)
        )
    flags = {
        "youtube": yt_ok,
        "instagram": ig_ok,
        "facebook": bool(
            ep.get("facebook_url") or ep.get("fb_video_id") or ep.get("fb_post_id")
        ),
    }
    status_ok = ep.get("status") in ("uploaded", "scheduled")
    missing = [name for name in required if not flags[name]]
    return {
        "youtube": flags["youtube"],
        "instagram": flags["instagram"],
        "facebook": flags["facebook"],
        "status_ok": status_ok,
        "required": required,
        "missing": missing,
        "delivered": status_ok and not missing,
    }


def fully_delivered(ep, day):
    return receipt_status(ep, day, DEFAULT_REQUIRED_PLATFORMS)["delivered"]


def row_matches_delivery_scope(row, day, slot="all", episode_id="", *, match_unscoped=False):
    """Return True if `row` is eligible to satisfy `(day, slot, episode_id)`.

    Prevents empty `episode_id` lookups from matching unrelated historical or
    prior-day same-slot rows (unless `match_unscoped=True`). A prior-day row
    whose YouTube receipt was actually uploaded/scheduled on `day` remains in
    scope so all delivery gates agree identically.
    """
    target = resolve_target_date(day)
    target_iso = target.isoformat()
    if episode_id:
        if str(row.get("episode_id")) != str(episode_id):
            return False
        return slot == "all" or row.get("slot") == slot
    if slot != "all" and row.get("slot") != slot:
        return False
    if match_unscoped:
        return True
    sched_iso = str(row.get("scheduled_date") or "")[:10]
    if sched_iso == target_iso:
        return True
    return bool(receipts_today([row], target))


def _format_receipt_flags(status, required):
    parts = [f"{name}={status[name]}" for name in required]
    parts.append(f"status_ok={status['status_ok']}")
    return ", ".join(parts)


def find_delivered_row(
    rows,
    day,
    slot,
    episode_id="",
    *,
    required_platforms=DEFAULT_REQUIRED_PLATFORMS,
    match_unscoped=False,
):
    target = resolve_target_date(day)
    required = normalize_required_platforms(required_platforms)
    for row in rows:
        if not row_matches_delivery_scope(
            row, target, slot, episode_id, match_unscoped=match_unscoped
        ):
            continue
        status = receipt_status(row, target, required)
        if status["delivered"]:
            return row, status
    return None, None


def slot_already_delivered(
    rows,
    day,
    slot,
    episode_id="",
    *,
    required_platforms=DEFAULT_REQUIRED_PLATFORMS,
):
    """Shared slot-level delivery predicate used across gate, scheduler, and verifier."""
    row, _ = find_delivered_row(
        rows, day, slot, episode_id, required_platforms=required_platforms
    )
    return row is not None


def _normalize_selected_ids(selected_ids):
    result = []
    for item in selected_ids or ():
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            val = item
        elif isinstance(item, str) and item.isascii() and item.isdecimal():
            val = int(item)
        else:
            continue
        if val > 0 and val not in result:
            result.append(val)
    return result


def _prior_delivery_date(row, target):
    sched_raw = str(row.get("scheduled_date") or "").strip()[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", sched_raw):
        try:
            sched_date = dt.date.fromisoformat(sched_raw)
            if sched_date < target:
                return sched_date
        except ValueError:
            pass
    for field in ("youtube_scheduled_at", "youtube_uploaded_at"):
        stamp = row.get(field)
        if not stamp:
            continue
        try:
            parsed = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo:
            candidate = parsed.astimezone(IST).date()
            if candidate < target:
                return candidate
    return None


def _raise_for_status(row, status, target, slot, required, *, episode_label=None):
    safe_slot = _safe_slot(slot)
    target_iso = target.isoformat()
    safe_ep = _safe_episode_id(
        row.get("episode_id") if episode_label is None else episode_label
    )
    flags = _format_receipt_flags(status, required)
    if status["missing"]:
        missing_str = ", ".join(status["missing"])
        raise RuntimeError(
            f"Missing platform receipt(s): {missing_str} "
            f"(outcome=receipt_missing, episode_id={safe_ep}, slot={safe_slot}, "
            f"target_date={target_iso}, {flags}). "
            "Check private channel diagnostics."
        )
    raise RuntimeError(
        "Incomplete delivery status "
        f"(outcome=receipt_missing, episode_id={safe_ep}, slot={safe_slot}, "
        f"target_date={target_iso}, {flags}). "
        "Check private channel diagnostics."
    )


def require_delivery(
    rows,
    day,
    slot,
    episode_id="",
    *,
    required_platforms=DEFAULT_REQUIRED_PLATFORMS,
    selected_ids=None,
    skipped_reason="",
    channel=None,
    daily_quota=None,
    allow_prior_date_for_ep=False,
):
    target = resolve_target_date(day)
    required = normalize_required_platforms(required_platforms)
    safe_slot = _safe_slot(slot)
    exact_ids = _normalize_selected_ids(selected_ids)
    ep_str = str(episode_id or "").strip()
    if ep_str and ep_str.isascii() and ep_str.isdecimal() and exact_ids:
        ep_int = int(ep_str)
        if ep_int > 0 and ep_int not in exact_ids:
            exact_ids.append(ep_int)

    if not exact_ids and str(skipped_reason or "").strip() == "daily_quota_reached":
        quota = (
            int(daily_quota)
            if daily_quota is not None
            else (_channel_daily_quota(channel) if channel else 0)
        )
        regular = [r for r in rows if r.get("slot") != "bonus_2300"]
        uploads = receipts_today(regular, target)
        if quota > 0 and uploads >= quota:
            return {
                "outcome": "quota_exhausted_race",
                "uploads_today": uploads,
                "daily_quota": quota,
                "episode_ids": [],
            }

    if exact_ids:
        verified_ids = []
        prior_date_used = None
        last_status = None
        for eid in exact_ids:
            matched_rows = [
                row
                for row in rows
                if str(row.get("episode_id")) == str(eid)
                and (slot == "all" or row.get("slot") == slot)
            ]
            if not matched_rows:
                missing_str = ", ".join(required)
                flags = ", ".join(f"{name}=False" for name in required)
                raise RuntimeError(
                    f"Missing platform receipt(s): {missing_str} "
                    f"(outcome=receipt_missing, episode_id={_safe_episode_id(eid)}, "
                    f"slot={safe_slot}, target_date={target.isoformat()}, {flags}, matched=False). "
                    "Check private channel diagnostics."
                )
            row = matched_rows[0]
            status = receipt_status(row, target, required)
            if status["delivered"]:
                verified_ids.append(eid)
                last_status = status
                continue
            if allow_prior_date_for_ep and ep_str and str(eid) == ep_str:
                prior_date = _prior_delivery_date(row, target)
                if prior_date is not None:
                    prior_status = receipt_status(row, prior_date, required)
                    if prior_status["delivered"]:
                        verified_ids.append(eid)
                        prior_date_used = prior_date
                        last_status = prior_status
                        continue
                    _raise_for_status(
                        row, prior_status, prior_date, slot, required, episode_label=eid
                    )
            _raise_for_status(row, status, target, slot, required, episode_label=eid)
        if prior_date_used is not None:
            return {
                "outcome": "already_delivered_prior_date",
                "episode_ids": verified_ids,
                "delivered_date": prior_date_used.isoformat(),
                "status": last_status,
            }
        return {
            "outcome": "executed",
            "episode_ids": verified_ids,
            "status": last_status,
        }

    if allow_prior_date_for_ep and ep_str:
        matched_rows = [
            row
            for row in rows
            if str(row.get("episode_id")) == ep_str
            and (slot == "all" or row.get("slot") == slot)
        ]
        if matched_rows:
            row = matched_rows[0]
            status = receipt_status(row, target, required)
            if status["delivered"]:
                return {
                    "outcome": "executed",
                    "episode_ids": _normalize_selected_ids([ep_str]),
                    "status": status,
                }
            prior_date = _prior_delivery_date(row, target)
            if prior_date is not None:
                prior_status = receipt_status(row, prior_date, required)
                if prior_status["delivered"]:
                    return {
                        "outcome": "already_delivered_prior_date",
                        "episode_ids": _normalize_selected_ids([ep_str]),
                        "delivered_date": prior_date.isoformat(),
                        "status": prior_status,
                    }
                _raise_for_status(
                    row, prior_status, prior_date, slot, required, episode_label=ep_str
                )

    candidates = []
    for row in rows:
        if not row_matches_delivery_scope(row, target, slot, episode_id):
            continue
        status = receipt_status(row, target, required)
        if status["delivered"]:
            return {
                "outcome": "executed",
                "episode_ids": _normalize_selected_ids([row.get("episode_id")]),
                "status": status,
            }
        candidates.append((row, status))

    if not candidates:
        safe_ep = _safe_episode_id(episode_id)
        missing_str = ", ".join(required)
        flags = ", ".join(f"{name}=False" for name in required)
        raise RuntimeError(
            f"Missing platform receipt(s): {missing_str} "
            f"(outcome=receipt_missing, episode_id={safe_ep}, slot={safe_slot}, "
            f"target_date={target.isoformat()}, {flags}, matched=False). "
            "Check private channel diagnostics."
        )

    target_iso = target.isoformat()

    def _rank(item):
        row, status = item
        on_date = str(row.get("scheduled_date") or "")[:10] == target_iso
        any_receipt = any(status[name] for name in required)
        return (on_date, status["youtube"], any_receipt, status["status_ok"])

    best_row, best_status = max(candidates, key=_rank)
    _raise_for_status(
        best_row,
        best_status,
        target,
        slot,
        required,
        episode_label=best_row.get("episode_id") if episode_id == "" else episode_id,
    )


def _channel_daily_quota(channel, root=Path(".")):
    try:
        from core.config import ChannelRegistry

        manifest = root / "core" / "channels" / channel / "channel.yaml"
        if manifest.is_file():
            return int(ChannelRegistry.load(channel, repo_root=root).daily_quota)
        return int(ChannelRegistry.load(channel).daily_quota)
    except Exception:
        from core.shared.publication_slots import REGULAR_SLOTS

        return len(REGULAR_SLOTS.get(channel, ()))


def report(channel, day, root=Path(".")):
    target = resolve_target_date(day)
    tiny = channel == "tiny_genius"
    folder = root / ("tinygenius" if tiny else "zinker") / "data"

    def read(name):
        path = folder / (name + ".json")
        return json.loads(path.read_text(encoding="utf8")) if path.exists() else {}

    shorts = read("episodes_status" if tiny else "stickman_episodes")["episodes"]
    longs = read("long_episodes").get("episodes", [])
    today = target.isoformat()
    daily_quota = _channel_daily_quota(channel, root)
    pending = [
        e
        for e in shorts
        if str(e.get("scheduled_date") or "")[:10] == today and not e.get("youtube_url")
    ]
    blocked = [str(int(e["episode_id"])) for e in pending if e.get("status") == "pending" and not (e.get("script_override") or e.get("story_override"))]
    regular = [e for e in shorts if e.get("slot") != "bonus_2300"]
    unresolved = [
        f"{kind} #{int(ep['episode_id'])} {platform}"
        for kind, rows in (("Short", shorts), ("Long", longs)) for ep in rows
        for platform, op in ep.get("upload_operations", {}).items()
        if platform in ALLOWED_PLATFORMS and not ep.get(platform + "_url")
        and op.get("status") in ("pending", "confirmed")
    ]
    incomplete = []
    for ep in shorts:
        if str(ep.get("scheduled_date") or "")[:10] != today:
            continue
        status = receipt_status(ep, target, DEFAULT_REQUIRED_PLATFORMS)
        if not status["delivered"] and (status["youtube"] or status["instagram"]):
            missing = ",".join(status["missing"]) or "status"
            incomplete.append(f"#{_safe_episode_id(ep.get('episode_id'))} missing {missing}")
    entries = [
        f"### {channel} delivery for {today} IST",
        f"- YouTube Shorts receipts today {receipts_today(regular, target)}/{daily_quota}",
        f"- Uploads needing reconciliation {', '.join(unresolved) or 'none'}",
        f"- Partial platform receipts {', '.join(incomplete) or 'none'}",
        f"- Today's generated Shorts awaiting YouTube {sum(e.get('status') == 'generated' for e in pending)}",
        f"- Missing prepared story {', '.join(blocked) or 'none'}",
        f"- Long video receipts today {receipts_today(longs, target)}",
        f"- Active long videos {sum(e.get('status') != 'uploaded' and not e.get('quarantined') for e in longs)}",
    ]
    return "\n".join(entries)


if __name__ == "__main__":
    message = report(os.environ["INPUT_CHANNEL"], resolve_target_date())
    print(message)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as out:
            print(message, file=out)
