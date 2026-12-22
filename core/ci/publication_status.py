"""Show delivery outcomes separately from the GitHub job exit code."""

import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def receipts_today(episodes, day):
    urls = set()
    for ep in episodes:
        if not ep.get("youtube_url"):
            continue
        stamp = (
            ep.get("youtube_scheduled_at")
            or ep.get("youtube_uploaded_at")
            or ep.get("last_uploaded_at")
        )
        if not stamp:
            continue
        try:
            value = dt.datetime.fromisoformat(str(stamp))
        except ValueError:
            continue
        if value.tzinfo and value.astimezone(IST).date() == day:
            urls.add(ep["youtube_url"])
    return len(urls)


def fully_delivered(ep, day):
    return bool(
        ep.get("status") in ("uploaded", "scheduled")
        and (ep.get("instagram_url") or ep.get("ig_media_id"))
        and receipts_today([ep], day)
    )


def require_delivery(rows, day, slot, episode_id=""):
    for row in rows:
        if episode_id and str(row.get("episode_id")) != episode_id:
            continue
        if slot != "all" and row.get("slot") != slot:
            continue
        if fully_delivered(row, day):
            return
    raise RuntimeError("Missing YouTube or Instagram receipt for the requested Short. Check private channel diagnostics.")


def report(channel, day, root=Path(".")):
    tiny = channel == "tiny_genius"
    folder = root / ("tinygenius" if tiny else "zinker") / "data"

    def read(name):
        path = folder / (name + ".json")
        return json.loads(path.read_text(encoding="utf8")) if path.exists() else {}

    shorts = read("episodes_status" if tiny else "stickman_episodes")["episodes"]
    longs = read("long_episodes").get("episodes", [])
    today = day.isoformat()
    pending = [
        e
        for e in shorts
        if e.get("scheduled_date") == today and not e.get("youtube_url")
    ]
    blocked = [str(int(e["episode_id"])) for e in pending if e.get("status") == "pending" and not (e.get("script_override") or e.get("story_override"))]
    regular = [e for e in shorts if e.get("slot") != "bonus_2300"]
    unresolved = [
        f"{kind} #{int(ep['episode_id'])} {platform}"
        for kind, rows in (("Short", shorts), ("Long", longs)) for ep in rows
        for platform, op in ep.get("upload_operations", {}).items()
        if platform in ("youtube", "instagram", "facebook") and not ep.get(platform + "_url")
        and op.get("status") in ("pending", "confirmed")
    ]
    entries = [
        f"### {channel} delivery for {today} IST",
        f"- YouTube Shorts receipts today {receipts_today(regular, day)}/{4 if tiny else 3}",
        f"- Uploads needing reconciliation {', '.join(unresolved) or 'none'}",
        f"- Today's generated Shorts awaiting YouTube {sum(e.get('status') == 'generated' for e in pending)}",
        f"- Missing prepared story {', '.join(blocked) or 'none'}",
        f"- Long video receipts today {receipts_today(longs, day)}",
        f"- Active long videos {sum(e.get('status') != 'uploaded' and not e.get('quarantined') for e in longs)}",
    ]
    return "\n".join(entries)


if __name__ == "__main__":
    message = report(os.environ["INPUT_CHANNEL"], dt.datetime.now(IST).date())
    print(message)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as out:
        print(message, file=out)
