"""Resolve an explicit poster scope before importing any rendering dependencies."""

import json
import os
from pathlib import Path


def select(episodes, env):
    filters = {}
    for key, field in (
        ("EP", "episode_id"),
        ("DAY", "day"),
        ("DATE", "scheduled_date"),
        ("SLOT", "slot"),
    ):
        value = env.get("INPUT_" + key, "").strip()
        if not value or (key == "SLOT" and value == "all"):
            continue
        filters[field] = str(int(value)) if key in {"EP", "DAY"} else value
    bulk = env.get("INPUT_ACTION") == "generate_all_posters"
    if not filters and not bulk:
        return []
    result = [
        ep for ep in episodes if all(str(ep.get(k)) == v for k, v in filters.items())
    ]
    if "episode_id" in filters and len(result) > 1:
        raise ValueError("Duplicate poster episode ID")
    return result


def main():
    data = json.loads(
        Path("tinygenius/data/episodes_status.json").read_text(encoding="utf8")
    )
    selected = select(data["episodes"], os.environ)
    print(
        "Poster targets",
        len(selected),
        [ep["episode_id"] for ep in selected],
        flush=True,
    )
    if not selected:
        raise SystemExit(
            "No poster targets. Supply matching filters or explicitly select generate_all_posters."
        )
    if os.getenv("INPUT_DRY_RUN") == "true":
        print("Preview only. Zero posters rendered.")
        return
    from tinygenius.poster_generator import ensure_episode_poster

    for ep in selected:
        print("Generated poster", ensure_episode_poster(ep, force=True))


if __name__ == "__main__":
    main()
