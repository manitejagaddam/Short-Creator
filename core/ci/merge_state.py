import json

from core.shared.util import parse_iso_dt


def _compare_ts(our_ts, th_ts):
    """Compare timestamps as aware datetimes when parseable; return (equal, our_ge)."""
    our_dt = parse_iso_dt(our_ts)
    th_dt = parse_iso_dt(th_ts)
    if our_dt is not None and th_dt is not None:
        return our_dt == th_dt, our_dt >= th_dt
    if our_dt is not None:
        return False, True
    if th_dt is not None:
        return False, False
    return our_ts == th_ts, our_ts >= th_ts


def _long_status_rank(raw_status):
    s = str(raw_status or "").strip().lower()
    if s == "uploaded":
        return 100
    if s == "video_ready":
        return 90
    if s == "art_half_staged":
        return 50
    if s.startswith("rendering_day_"):
        try:
            return 10 + int(s.split("_")[-1])
        except ValueError:
            return 10
    if s == "script_ready":
        return 5
    if s == "drafting":
        return 2
    return 1


def _has_story_payload(ep):
    for k in ("story_override", "script_override"):
        obj = ep.get(k)
        if isinstance(obj, dict) and isinstance(obj.get("scenes"), list) and obj["scenes"]:
            return True
    return False


def _effective_long_rank(ep):
    s = str(ep.get("status") or "").strip().lower()
    if s == "script_ready" and not _has_story_payload(ep):
        return 1
    return _long_status_rank(s)


def merge(ours, theirs, is_long):
    by_id = {
        int(e["episode_id"]): dict(e)
        for e in theirs["episodes"]
        if isinstance(e, dict) and e.get("episode_id") is not None
    }
    for e in ours["episodes"]:
        if not isinstance(e, dict) or e.get("episode_id") is None:
            continue
        eid = int(e["episode_id"])
        cur = by_id.get(eid)
        if cur is None:
            by_id[eid] = dict(e)
            continue
        our_ts = str(e.get("updated_at") or "")
        th_ts = str(cur.get("updated_at") or "")
        ts_equal, ts_our_ge = _compare_ts(our_ts, th_ts)
        if is_long and ts_equal:
            our_key = (
                _effective_long_rank(e),
                int(e.get("prep_day_index") or 0),
                int(e.get("scenes_done") or 0),
            )
            th_key = (
                _effective_long_rank(cur),
                int(cur.get("prep_day_index") or 0),
                int(cur.get("scenes_done") or 0),
            )
            our_wins = our_key >= th_key
        else:
            our_wins = ts_our_ge
        winner = dict(e) if our_wins else dict(cur)
        loser = cur if our_wins else e
        for platform, operation in loser.get("upload_operations", {}).items():
            operations = winner.setdefault("upload_operations", {}).copy()
            current = operations.get(platform)
            if not current or (current.get("attempt") == operation.get("attempt") and operation.get("status") == "confirmed"):
                operations[platform] = operation
            winner["upload_operations"] = operations
        winner_was_uploaded = winner.get("status") == "uploaded"
        for url_k in (
            "youtube_url",
            "instagram_url",
            "ig_media_id",
            "facebook_url",
            "youtube_scheduled_at",
            "youtube_uploaded_at",
            "last_uploaded_at",
        ):
            if not winner.get(url_k) and loser.get(url_k):
                winner[url_k] = loser[url_k]
        if not winner_was_uploaded or winner.get("relay_cleanup_pending"):
            for relay_k in ("cloudinary_public_id", "relay_sha256", "storage_video_url"):
                if not winner.get(relay_k) and loser.get(relay_k):
                    winner[relay_k] = loser[relay_k]
        if not is_long and loser.get("status") == "uploaded" and not winner_was_uploaded:
            winner["status"] = "uploaded"
        if is_long:
            for path_k in ("video_16x9_path", "video_9x16_path"):
                if not winner.get(path_k) and loser.get(path_k):
                    winner[path_k] = loser[path_k]
            winner_st = str(winner.get("status") or "").strip().lower()
            loser_st = str(loser.get("status") or "").strip().lower()
            block_stale_script_ready = (
                winner_st == "drafting"
                and loser_st == "script_ready"
                and (not _has_story_payload(loser) or not ts_equal)
            )
            if (
                not block_stale_script_ready
                and _effective_long_rank(loser) > _effective_long_rank(winner)
            ):
                winner["status"] = loser["status"]
            seen_ids = {}
            for x in list(winner.get("rendered_scene_ids") or []) + list(
                loser.get("rendered_scene_ids") or []
            ):
                if x is not None:
                    seen_ids[str(x)] = x
            merged_ids = sorted(
                seen_ids.values(),
                key=lambda v: (0, int(v)) if str(v).isdigit() else (1, str(v)),
            )
            if (
                merged_ids
                or "rendered_scene_ids" in winner
                or "rendered_scene_ids" in loser
            ):
                winner["rendered_scene_ids"] = merged_ids
            winner["scenes_done"] = max(
                int(winner.get("scenes_done") or 0),
                int(loser.get("scenes_done") or 0),
                len(merged_ids),
            )
            winner["prep_day_index"] = max(
                int(winner.get("prep_day_index") or 0),
                int(loser.get("prep_day_index") or 0),
            )
            last_prep = max(
                str(winner.get("last_prep_utc_date") or ""),
                str(loser.get("last_prep_utc_date") or ""),
            )
            if last_prep:
                winner["last_prep_utc_date"] = last_prep
            w_staged = (
                winner.get("staged_scenes_urls")
                if isinstance(winner.get("staged_scenes_urls"), dict)
                else {}
            )
            l_staged = (
                loser.get("staged_scenes_urls")
                if isinstance(loser.get("staged_scenes_urls"), dict)
                else {}
            )
            if w_staged or l_staged:
                merged_staged = {k: v for k, v in l_staged.items() if v}
                for k, v in w_staged.items():
                    if v:
                        merged_staged[k] = v
                winner["staged_scenes_urls"] = merged_staged
            w_batches = (
                winner.get("batches") if isinstance(winner.get("batches"), list) else []
            )
            l_batches = (
                loser.get("batches") if isinstance(loser.get("batches"), list) else []
            )
            if w_batches or l_batches:
                batch_map = {}
                for b in l_batches + w_batches:
                    if isinstance(b, dict):
                        bkey = (
                            b.get("day_index"),
                            str(b.get("utc_date") or ""),
                            tuple(b.get("scene_ids") or []),
                        )
                        if bkey == (None, "", ()):
                            bkey = json.dumps(b, sort_keys=True)
                        batch_map[bkey] = dict(b)
                winner["batches"] = list(batch_map.values())
            max_ts = our_ts if ts_our_ge else th_ts
            if max_ts:
                winner["updated_at"] = max_ts
        by_id[eid] = winner
    merged = dict(theirs)
    merged.update({k: v for k, v in ours.items() if k != "episodes"})
    merged["episodes"] = [by_id[k] for k in sorted(by_id)]
    return merged
