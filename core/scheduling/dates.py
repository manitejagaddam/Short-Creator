"""Map explicit target dates and UTC cron fires to the logical IST publication day."""
import datetime as dt
import os
import re
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_CRON_PART_RE = re.compile(r"^\d+(?:,\d+)*$")


def parse_cron_last_fire(cron_expr, *, now=None, skew_seconds=120):
    """Return `(fire_utc_dt, fire_ist_date, lag_minutes)` for the latest cron fire <= now.

    Supports standard 5-field UTC crons (`min hour * * dow`) with integer or
    comma-separated minute/hour lists and `*` or single/list `dow` (`0-7`,
    normalizing `7 -> 0` for Sunday). Returns `None` if empty or unsupported.

    `skew_seconds` is clamped to `[0, 120]` so only fires within +/-2m of a
    scheduled mark snap forward to that mark. Note: for paired crons (e.g.
    `30 13,14 * * *`), a primary `13:30 UTC` fire delayed past `14:28 UTC`
    cannot be distinguished from the `14:30 UTC` fire using `(cron_expr, now)`
    alone; pass an explicit `TARGET_DATE` / `INPUT_DATE` when exact fire identity
    is required.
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
