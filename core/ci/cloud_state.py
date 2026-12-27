"""Private channel snapshots and compare-and-swap quota accounting on Supabase."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sys
import time
import uuid

import requests

if not __package__:
    _repo_root = str(Path(__file__).resolve().parents[2])
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

from core.ci.runtime_snapshot import pack as pack, stage_snapshot, tracker_files, unpack
from core.config import ChannelRegistry, REPO_ROOT
from core.monitoring.events import record as measure, transfer


def _load_channels():
    return {
        cfg.slug: (
            cfg.paths.root.relative_to(REPO_ROOT).as_posix(),
            cfg.supabase.config_table,
            cfg.paths.episodes_file.name,
        )
        for cfg in ChannelRegistry.load_all()
    }


CHANNELS = _load_channels()
BUCKET = "pipeline-private"
STATE = "pipeline-runtime-v1"
QUOTA = "shared-accounting-v1"


class Cloud:
    def __init__(self, channel, url, key):
        if not url or not url.startswith("https://") or not key:
            raise RuntimeError("Private Supabase endpoint and server key required")
        self.channel = channel
        self.folder, self.table, self.tracker = CHANNELS[channel]
        self.url = url.rstrip("/")
        self.http = requests.Session()
        self.http.headers.update({"apikey": key})
        if key.startswith("eyJ"):
            self.http.headers.update({"Authorization": "Bearer " + key})

    def request(self, method, path, **kwargs):
        for attempt in range(3):
            if attempt:
                measure("http_retries")
            try:
                r = self.http.request(
                    method,
                    self.url + path,
                    timeout=(10, 100),
                    allow_redirects=False,
                    **kwargs,
                )
                transfer(r, storage=path.startswith("/storage/"))
                if 200 <= r.status_code < 300:
                    return r
                if r.status_code not in (429, 500, 502, 503, 504) or method != "GET":
                    raise RuntimeError(
                        f"Cloud state {method} failed: HTTP {r.status_code}"
                    )
            except requests.RequestException:
                measure("http_failures")
                if method != "GET":
                    raise RuntimeError("Cloud write unconfirmed") from None
            time.sleep(1 + attempt)
        raise RuntimeError("Cloud read unavailable")

    def read(self, name, optional=False):
        rows = self.request(
            "GET",
            "/rest/v1/" + self.table,
            params={"select": "config", "id": "eq." + name},
        ).json()
        if not rows and optional:
            return None
        if len(rows) != 1:
            raise RuntimeError("Missing cloud state: " + name)
        return rows[0]["config"]

    def set(self, name, value, revision=None):
        payload = dict(value, rev=uuid.uuid4().hex)
        endpoint = "/rest/v1/" + self.table
        if revision is None:
            self.request("POST", endpoint, json={"id": name, "config": payload})
        else:
            rows = self.request(
                "PATCH",
                endpoint,
                params={
                    "id": "eq." + name,
                    "config->>rev": "eq." + revision,
                    "select": "id",
                },
                headers={"Prefer": "return=representation"},
                json={"config": payload},
            ).json()
            if not rows:
                return None
        return payload["rev"]

    def object(self, key, data=None):
        if not re.fullmatch(r"[a-zA-Z0-9_./-]+", key) or ".." in key:
            raise ValueError("Unsafe storage key")
        if data is None:
            return self.request(
                "GET",
                f"/storage/v1/object/authenticated/{BUCKET}/{key}",
                params={"v": uuid.uuid4().hex},
            ).content
        if len(data) > 49000000:
            raise ValueError("Use chunked cloud storage")
        self.request(
            "POST",
            f"/storage/v1/object/{BUCKET}/{key}",
            headers={
                "Content-Type": "application/octet-stream",
                "x-upsert": "true",
                "cache-control": "no-store",
            },
            data=data,
        )
        if self.object(key) != data:
            raise RuntimeError("Supabase readback mismatch")

    def put_blob(self, base, data):
        chunks = []
        for i in range(0, len(data), 40000000):
            block = data[i : i + 40000000]
            key = base + f"/{len(chunks):04}.bin"
            self.object(key, block)
            chunks.append(key)
        return {"keys": chunks, "sha256": hashlib.sha256(data).hexdigest()}

    def blob(self, info):
        data = b"".join(self.object(key) for key in info["keys"])
        if hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise RuntimeError("Corrupt cloud snapshot")
        return data

def connection(channel, shared=False):
    prefix = "QUOTA_" if shared else "STATE_"
    url = os.getenv(prefix + "SUPABASE_URL")
    key = os.getenv(prefix + "SUPABASE_SECRET_KEY")
    if not url and not os.getenv("GITHUB_ACTIONS"):
        cfg = ChannelRegistry.load(channel)
        url, key = cfg.setting("SUPABASE_URL"), cfg.setting("SUPABASE_SECRET_KEY")
    return Cloud(channel, url, key)


def transact(change, cloud=None):
    db = cloud or connection("tiny_genius", True)
    for attempt in range(12):
        record = db.read(QUOTA)
        state = record["state"]
        result, dirty = change(state)
        if not dirty or db.set(QUOTA, {"state": state}, record["rev"]):
            return result
        time.sleep(random.uniform(0.1, 0.4) * (attempt + 1))
    raise RuntimeError("Concurrent accounting updates, reservation deferred")


def _duplicate_slot_groups(rows):
    """Return mapping `{(scheduled_date[:10], slot): [episode_ids...]}` for duplicates."""
    groups = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        sched = str(row.get("scheduled_date") or "").strip()[:10]
        slot = str(row.get("slot") or "").strip()
        if not sched or not slot:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", sched):
            continue
        eid = str(row.get("episode_id"))
        groups.setdefault((sched, slot), []).append(eid)
    return {k: sorted(v) for k, v in groups.items() if len(v) > 1}


def validate_tracker(parsed, name, *, reject_duplicate_slots=False, existing_duplicate_slots=None):
    rows = parsed.get("episodes") if isinstance(parsed, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"Missing episode list in {name}")
    seen = set()
    for row in rows:
        eid = row.get("episode_id") if isinstance(row, dict) else None
        if (not isinstance(eid, (str, int)) or not str(eid).isascii()
                or not str(eid).isdecimal() or int(eid) <= 0 or int(eid) in seen):
            raise ValueError(f"Invalid or duplicate episode ID in {name}")
        seen.add(int(eid))
    dupes = _duplicate_slot_groups(rows)
    if not dupes:
        return {}
    allowed = {tuple(item) for item in (existing_duplicate_slots or ())}
    new_dupes = {k: v for k, v in sorted(dupes.items()) if k not in allowed}
    for (sched, slot), ids in sorted(dupes.items()):
        safe_slot = slot if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", slot) else "unknown"
        safe_ids = ",".join(i for i in ids if i.isascii() and i.isdecimal())
        print(
            f"::warning::duplicate_slot_row tracker={name} date={sched} "
            f"slot={safe_slot} ids={safe_ids}"
        )
    if reject_duplicate_slots and new_dupes:
        first_date, first_slot = next(iter(new_dupes))
        safe_slot = first_slot if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", first_slot) else "unknown"
        raise ValueError(
            f"Duplicate (scheduled_date, slot) in {name}: ({first_date}, {safe_slot})"
        )
    return dupes


def files(root, channel, *, reject_duplicate_slots=False, baseline_duplicates=None):
    base = root / CHANNELS[channel][0] / "data"
    result = {}
    for path in sorted(base.glob("*")):
        if (
            path.is_symlink()
            or path.suffix not in (".json", ".md")
            or not path.is_file()
        ):
            continue
        if not re.fullmatch(r"[a-z0-9_]+[.](json|md)", path.name):
            continue
        raw = path.read_bytes()
        if path.suffix == ".json":
            parsed = json.loads(raw)
            if path.name in (CHANNELS[channel][2], "long_episodes.json"):
                existing = (
                    baseline_duplicates.get(path.name, ())
                    if isinstance(baseline_duplicates, dict)
                    else None
                )
                validate_tracker(
                    parsed,
                    path.name,
                    reject_duplicate_slots=reject_duplicate_slots and baseline_duplicates is not None,
                    existing_duplicate_slots=existing,
                )
        result[path.name] = base64.b64encode(raw).decode()
    if channel == "tiny_genius":
        path = root / "docs/krishna_leela.md"
        if path.exists():
            result["krishna_leela.md"] = base64.b64encode(path.read_bytes()).decode()
    require_files(result, channel)
    return result


def require_files(result, channel):
    for name in (
        CHANNELS[channel][2],
        "scripts.json",
        "long_episodes.json",
        "playlists.json",
        "content_brain.json",
    ):
        if name not in result:
            raise RuntimeError("Incomplete snapshot: " + name)


def restore(db, root, temp):
    record = db.read(STATE)
    values = unpack(db.blob(record["current"]))
    staged = {}
    baseline_dupes = {}
    for name, encoded in values.items():
        if not re.fullmatch(r"[a-z0-9_]+[.](json|md)", name):
            raise ValueError("Invalid cloud filename")
        path = root / db.folder / "data" / name
        if name == "krishna_leela.md":
            path = root / "docs" / name
        raw = base64.b64decode(encoded, validate=True)
        if name.endswith(".json"):
            parsed = json.loads(raw)
            if name in (db.tracker, "long_episodes.json"):
                dupes = validate_tracker(parsed, name)
                baseline_dupes[name] = [list(k) for k in sorted(dupes)]
        staged[path] = raw
    require_files(values, db.channel)
    for path, raw in staged.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    if files(root, db.channel) != values:
        raise RuntimeError("Runtime directory differs from cloud snapshot")
    marker = dict(record)
    if baseline_dupes:
        marker["baseline_duplicate_slots"] = baseline_dupes
    (temp / "cloud-state.json").write_text(json.dumps(marker))
    print(f"Verified {len(values)} private runtime files for {db.channel}")


def publish_counter(db, root, target_date=None):
    from core.ci.publication_status import (
        receipts_today,
        resolve_target_date,
        slot_already_delivered,
    )
    from datetime import timedelta

    today = resolve_target_date(target_date)
    rows = json.loads(
        (root / db.folder / "data" / db.tracker).read_text(encoding="utf8")
    )["episodes"]
    days = [today, today - timedelta(days=1)]
    regular = [e for e in rows if e.get("slot") != "bonus_2300"]
    counter = {str(day): receipts_today(regular, day) for day in days}
    candidate_slots = sorted({row["slot"] for row in regular if row.get("slot")})
    delivered = {
        str(day): [
            slot
            for slot in candidate_slots
            if slot_already_delivered(regular, day, slot)
        ]
        for day in days
    }
    db.object("delivery.json", json.dumps(dict(counter, slots=delivered)).encode())
    from core.shared.ai_quota import _shorts_ready_on

    ledger = connection("tiny_genius", True)
    key = "ready-v1-" + db.channel
    ready = {str(day): _shorts_ready_on(str(day), db.channel) for day in days}
    payload = {"days": ready, "counts": counter, "published_slots": delivered}
    for attempt in range(5):
        prior = ledger.read(key, True) or {}
        if all(prior.get(k) == v for k, v in payload.items()):
            return
        try:
            if ledger.set(key, payload, prior.get("rev")):
                return
        except RuntimeError as exc:
            if "HTTP 409" not in str(exc):
                raise
        if attempt < 4:
            time.sleep(random.uniform(0.05, 0.25) * (attempt + 1))
    raise RuntimeError("Concurrent readiness update")


def _write_json_atomic(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload), encoding="utf8")
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _default_outcome_path(env=None):
    source = env if env is not None else os.environ
    explicit = (source.get("DISPATCH_OUTCOME_PATH") or "").strip()
    if explicit:
        return Path(explicit)
    runner_temp = (source.get("RUNNER_TEMP") or "").strip()
    if runner_temp:
        return Path(runner_temp) / "dispatch_outcome.json"
    return None


def _read_dispatch_outcome(outcome_path=None, *, channel="", target_date=None):
    path = Path(outcome_path) if outcome_path is not None else _default_outcome_path()
    if path is None or not path.is_file():
        return {"selected_ids": [], "skipped_reason": ""}
    try:
        payload = json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {"selected_ids": [], "skipped_reason": ""}
    if not isinstance(payload, dict):
        return {"selected_ids": [], "skipped_reason": ""}
    rec_channel = str(payload.get("channel") or "").strip()
    if rec_channel and channel and rec_channel != channel:
        return {"selected_ids": [], "skipped_reason": ""}
    rec_date = str(payload.get("target_date") or "").strip()
    if rec_date and target_date is not None and rec_date != target_date.isoformat():
        return {"selected_ids": [], "skipped_reason": ""}
    raw_ids = payload.get("selected_ids") if isinstance(payload.get("selected_ids"), list) else []
    selected_ids = []
    for item in raw_ids[:50]:
        if type(item) is int and item > 0 and item not in selected_ids:
            selected_ids.append(item)
    raw_reason = str(payload.get("skipped_reason") or "").strip()
    skipped_reason = raw_reason if re.fullmatch(r"[a-z0-9_:-]{1,64}", raw_reason) else ""
    return {"selected_ids": selected_ids, "skipped_reason": skipped_reason}


def save(db, root, previous, target_date=None, marker_path=None):
    baseline = previous.get("baseline_duplicate_slots") if isinstance(previous, dict) else None
    if baseline is not None:
        values = files(
            root,
            db.channel,
            reject_duplicate_slots=True,
            baseline_duplicates=baseline,
        )
    else:
        values = files(root, db.channel)
    updated_baseline = None
    if baseline is not None:
        updated_baseline = {}
        for tracker_name in (CHANNELS[db.channel][2], "long_episodes.json"):
            encoded = values.get(tracker_name)
            if encoded:
                rows = json.loads(base64.b64decode(encoded)).get("episodes") or []
                dupes = _duplicate_slot_groups(rows)
                updated_baseline[tracker_name] = [list(k) for k in sorted(dupes)]
            elif tracker_name in baseline:
                updated_baseline[tracker_name] = list(baseline[tracker_name])
    current = previous.get("current", {})
    committed = previous
    info = stage_snapshot(db, values, CHANNELS[db.channel][2], current)
    if info != current:
        from core.scheduling.active_days import attach_active_days

        info = attach_active_days(info, db.channel, values, CHANNELS[db.channel][2])
        rev = db.set(STATE, dict(current=info, previous=current), previous.get("rev"))
        if not rev:
            raise RuntimeError(
                "Snapshot conflict. Preserved candidate " + info["keys"][0]
            )
        committed = db.read(STATE)
        if committed["current"] != info:
            raise RuntimeError("Head verification failed")
        if updated_baseline is not None:
            committed = dict(committed, baseline_duplicate_slots=updated_baseline)
        # Persist the committed rev/baseline BEFORE stale cleanup or publish_counter()
        # so a transient HTTP 409/500 on ready-v1 never leaves cloud-state.json stale.
        if marker_path is not None:
            _write_json_atomic(marker_path, committed)
        # Remove only the superseded generation created by this code.
        protected = set(current.get("keys", [])) | set(info["keys"])
        stale = [
            k for k in previous.get("previous", {}).get("keys", [])
            if k not in protected and re.fullmatch(r"state/[0-9a-f]{32}/[0-9]{4}[.]bin", k)
        ]
        if stale:
            db.request(
                "DELETE", "/storage/v1/object/" + BUCKET, json={"prefixes": stale}
            )
    elif updated_baseline is not None:
        committed = dict(committed, baseline_duplicate_slots=updated_baseline)
        if marker_path is not None:
            _write_json_atomic(marker_path, committed)
    publish_counter(db, root, target_date=target_date)
    return committed


def _required_platforms_from_env(env=None):
    source = env if env is not None else os.environ
    explicit = (source.get("REQUIRED_PLATFORMS") or "").strip()
    if explicit:
        return explicit
    if (source.get("REQUIRE_FACEBOOK") or "").strip().lower() == "true":
        return ("youtube", "instagram", "facebook")
    return None


def _write_summary(line):
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf8") as out:
            print(line, file=out)


def verify_delivery(
    db,
    slot,
    episode_id="",
    target_date=None,
    required_platforms=None,
    persist_outcome=None,
    outcome_path=None,
    selected_ids=None,
    skipped_reason=None,
    action=None,
    day=None,
    date=None,
):
    from core.ci.publication_status import (
        find_delivered_row,
        normalize_required_platforms,
        require_delivery,
        resolve_target_date,
    )

    logical_date = resolve_target_date(target_date)
    outcome = persist_outcome if persist_outcome is not None else os.getenv("PERSIST_OUTCOME")
    if outcome is not None and str(outcome).strip() != "" and str(outcome).strip() != "success":
        safe_outcome = re.sub(r"[^A-Za-z0-9_-]", "", str(outcome).strip())[:32] or "unknown"
        msg = (
            f"State save did not succeed (outcome=state_save_failed, "
            f"persist_outcome={safe_outcome}, channel={db.channel}, "
            f"slot={slot}, target_date={logical_date.isoformat()})."
        )
        line = f"- verify-delivery — state_save_failed channel={db.channel} {msg}"
        print(line)
        _write_summary(line)
        raise RuntimeError(msg)
    required = normalize_required_platforms(
        required_platforms if required_platforms is not None else _required_platforms_from_env()
    )
    if selected_ids is None and skipped_reason is None:
        sidecar = _read_dispatch_outcome(
            outcome_path, channel=db.channel, target_date=logical_date
        )
        eff_selected_ids = sidecar["selected_ids"]
        eff_skipped_reason = sidecar["skipped_reason"]
    else:
        eff_selected_ids = list(selected_ids or ())
        eff_skipped_reason = str(skipped_reason or "").strip()

    eff_action = (action if action is not None else os.getenv("INPUT_ACTION", "")).strip()
    eff_day = (day if day is not None else os.getenv("INPUT_DAY", "")).strip()
    eff_date = (date if date is not None else os.getenv("INPUT_DATE", "")).strip()
    allow_prior_date_for_ep = bool(
        str(episode_id or "").strip()
        and eff_action == "run_slot"
        and not eff_day
        and not eff_date
    )

    values = tracker_files(db, db.read(STATE)["current"])
    rows = json.loads(base64.b64decode(values[db.tracker]))["episodes"]
    try:
        result = require_delivery(
            rows,
            logical_date,
            slot,
            episode_id,
            required_platforms=required,
            selected_ids=eff_selected_ids,
            skipped_reason=eff_skipped_reason,
            channel=db.channel,
            allow_prior_date_for_ep=allow_prior_date_for_ep,
        )
    except RuntimeError as exc:
        line = f"- verify-delivery — receipt_missing channel={db.channel} {exc}"
        print(line)
        _write_summary(line)
        raise

    if isinstance(result, dict) and result.get("outcome") == "quota_exhausted_race":
        message = (
            "Daily quota already fulfilled before this run "
            f"(outcome=quota_exhausted_race, channel={db.channel}, slot={slot}, "
            f"target_date={logical_date.isoformat()}, "
            f"uploads_today={result['uploads_today']}/{result['daily_quota']})."
        )
        print(f"::warning::verify-delivery quota_exhausted_race {message}")
        _write_summary(f"- verify-delivery — quota_exhausted_race {message}")
        return result

    if isinstance(result, dict) and result.get("outcome") == "already_delivered_prior_date":
        ids_label = ",".join(str(i) for i in (result.get("episode_ids") or ())) or (episode_id or "none")
        status = result.get("status") or {}
        flags = ", ".join(f"{name}={status.get(name, False)}" for name in required)
        message = (
            "Episode already delivered on an earlier date "
            f"(outcome=already_delivered_prior_date, channel={db.channel}, slot={slot}, "
            f"episode_id={ids_label}, target_date={logical_date.isoformat()}, "
            f"delivered_date={result.get('delivered_date')}, {flags})."
        )
        print(message)
        _write_summary(f"- verify-delivery — already_delivered_prior_date {message}")
        return result

    verified_ids = (result.get("episode_ids") if isinstance(result, dict) else None) or []
    if verified_ids:
        ep_label = ",".join(str(i) for i in verified_ids)
        status = result.get("status") or {}
    else:
        row, status = find_delivered_row(
            rows, logical_date, slot, episode_id, required_platforms=required
        )
        ep_label = str(row.get("episode_id")) if row and row.get("episode_id") is not None else (episode_id or "none")
    flags = ", ".join(f"{name}={status[name]}" for name in required)
    message = (
        "Platform receipts verified in private storage "
        f"(outcome=executed, channel={db.channel}, slot={slot}, "
        f"episode_id={ep_label}, target_date={logical_date.isoformat()}, {flags})."
    )
    print(message)
    _write_summary(f"- verify-delivery — executed {message}")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode",
        choices=[
            "restore",
            "verify-delivery",
            "save",
            "seed",
            "scenes-save",
            "scenes-restore",
            "recover",
        ],
    )
    parser.add_argument("channel", choices=CHANNELS)
    parser.add_argument(
        "--target-date",
        default=None,
        help="Optional logical IST date (YYYY-MM-DD); defaults to TARGET_DATE, INPUT_DATE, or IST today",
    )
    opts = parser.parse_args()
    root = Path.cwd()
    temp = Path(os.getenv("RUNNER_TEMP", ".venv"))
    db = connection(opts.channel)
    if opts.mode == "verify-delivery":
        verify_delivery(
            db,
            os.environ["INPUT_SLOT"],
            os.getenv("INPUT_EP", ""),
            target_date=opts.target_date,
            action=os.getenv("INPUT_ACTION", ""),
            day=os.getenv("INPUT_DAY", ""),
            date=os.getenv("INPUT_DATE", ""),
        )
    elif opts.mode == "seed":
        if db.read(STATE, True):
            raise RuntimeError("Already initialized")
        save(db, root, {})
    elif opts.mode == "restore":
        restore(db, root, temp)
    elif opts.mode == "save":
        marker = temp / "cloud-state.json"
        save(
            db,
            root,
            json.loads(marker.read_text()),
            target_date=opts.target_date,
            marker_path=marker,
        )
    else:
        from core.ci.cloud_media import media

        media(opts.mode, db, root, temp)


if __name__ == "__main__":
    main()
