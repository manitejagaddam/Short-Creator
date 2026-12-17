"""Track only observed windows; never extrapolate from lifetime totals."""

import datetime as dt
import json
from statistics import median
from core.shared.util import atomic_write_json, parse_iso_dt


def observe(cfg, episodes, payload):
    path = cfg.paths.data_dir / "creator_metrics.json"
    data = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    by_id = {ep["episode_id"]: ep for ep in episodes}
    now = parse_iso_dt(payload.get("updated_at"))
    if not now:
        return
    for platform, field in (
        ("youtube", "videos"),
        ("instagram", "media"),
        ("facebook", "videos"),
    ):
        for item in (payload.get(platform) or {}).get(field, []):
            ep = by_id.get(item.get("episode_id"))
            if not ep:
                continue
            pub = parse_iso_dt(
                item.get("published_at")
                or item.get("timestamp")
                or item.get("created_time")
            )
            if not pub:
                continue
            age = (
                now.astimezone(dt.timezone.utc) - pub.astimezone(dt.timezone.utc)
            ).total_seconds() / 3600
            for target, tolerance in ((48, 6), (168, 12)):
                delta = abs(target - age)
                key = f"{platform}:{ep['episode_id']}:{target}"
                if delta > tolerance or delta >= data.get(key, {}).get("delta", 999):
                    continue
                values = {
                    k: item[k]
                    for k in (
                        "views",
                        "avg_view_percentage",
                        "avg_watch_ms",
                        "average_view_duration",
                        "shares",
                        "saved",
                        "subscribers_gained",
                    )
                    if item.get(k) is not None
                }
                if values.get("views", 0) > 0 and isinstance(
                    values.get("subscribers_gained"), (float, int)
                ):
                    values["subscriptions_per_view"] = (
                        values["subscribers_gained"] / values["views"]
                    )
                if not values:
                    continue
                data[key] = dict(
                    category=ep.get("creator", {}).get("category"),
                    platform=platform,
                    age=round(age, 2),
                    target=target,
                    delta=delta,
                    observed=now.isoformat(),
                    values=values,
                )
    if data:
        atomic_write_json(path, data)


def summary(cfg):
    path = cfg.paths.data_dir / "creator_metrics.json"
    if not path.exists():
        return {}
    groups = {}
    for row in json.loads(path.read_text(encoding="utf8")).values():
        category = row["category"]
        if not category:
            continue
        for key, value in row["values"].items():
            if key != "views" and isinstance(value, (int, float)):
                tag = f"{row['platform']}_{row['target']}h_{key}"
                groups.setdefault(category, {}).setdefault(tag, []).append(value)
    return {
        c: {k: median(v) for k, v in metrics.items()} for c, metrics in groups.items()
    }
