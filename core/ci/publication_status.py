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


def report(channel, day, root=Path(".")):
    tiny = channel == "tiny_genius"
    folder = root / ("tinygenius" if tiny else "zinker") / "data"

    def read(name):
        path = folder / (name + ".json")
        return json.loads(path.read_text(encoding="utf8")) if path.exists() else {}

    shorts = read("episodes_status" if tiny else "stickman_episodes")["episodes"]
    longs = read("long_episodes").get("episodes", [])
    journal = read("creator_daily")
    today = day.isoformat()
    pending = [
        e
        for e in shorts
        if e.get("scheduled_date") == today and not e.get("youtube_url")
    ]
    blocked = [str(int(e["episode_id"])) for e in pending if e.get("creator_pending")]
    regular = [e for e in shorts if e.get("slot") != "bonus_2300"]
    bonus = [e for e in shorts if e.get("slot") == "bonus_2300"]
    scores = sorted((r.get("data", {}).get("meta", {}).get("score", 0)
                     for r in journal.get("fifo", [])), reverse=True)
    unresolved = [
        f"{kind} #{int(ep['episode_id'])} {platform}"
        for kind, rows in (("Short", shorts), ("Long", longs)) for ep in rows
        for platform, op in ep.get("upload_operations", {}).items()
        if platform in ("youtube", "instagram", "facebook") and not ep.get(platform + "_url")
        and op.get("status") in ("pending", "confirmed")
    ]
    entries = [
        f"### {channel} delivery for {today} IST",
        f"- YouTube Shorts receipts today {receipts_today(regular, day)}/3",
        f"- Uploads needing reconciliation {', '.join(unresolved) or 'none'}",
        f"- Bonus YouTube receipts {receipts_today(bonus, day)}",
        f"- Ranked backup scores {scores}",
        f"- Today's generated Shorts awaiting YouTube {sum(e.get('status') == 'generated' for e in pending)}",
        f"- Awaiting script or artwork review {', '.join(blocked) or 'none'}",
        f"- Stored backup scripts {len(journal.get('fifo', []))}/6",
        f"- Long video receipts today {receipts_today(longs, day)}",
        f"- Active long videos {sum(e.get('status') != 'uploaded' and not e.get('quarantined') for e in longs)}",
    ]
    return "\n".join(entries)


if __name__ == "__main__":
    message = report(os.environ["INPUT_CHANNEL"], dt.datetime.now(IST).date())
    print(message)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as out:
        print(message, file=out)
