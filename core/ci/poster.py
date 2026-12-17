def main():
    import json
    import os
    from pathlib import Path

    from tinygenius.poster_generator import ensure_episode_poster

    data = json.loads(
        Path("tinygenius/data/episodes_status.json").read_text(encoding="utf-8")
    )
    eps = data.get("episodes", [])
    day_s = os.environ.get("INPUT_DAY", "").strip()
    date_s = os.environ.get("INPUT_DATE", "").strip()
    slot_s = os.environ.get("INPUT_SLOT", "all").strip()
    selected = []
    for ep in eps:
        if day_s and int(ep.get("day", 0)) != int(day_s):
            continue
        if date_s and ep.get("scheduled_date") != date_s:
            continue
        if slot_s != "all" and ep.get("slot") != slot_s:
            continue
        selected.append(ep)
    if not selected and eps:
        selected = [eps[0]]
    for ep in selected:
        p = ensure_episode_poster(ep, force=True)
        print("Generated poster:", p)


if __name__ == "__main__":
    main()
