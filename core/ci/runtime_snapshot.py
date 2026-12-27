"""Incremental private snapshots compatible with the original gzip JSON reader."""

import gzip
import hashlib
import json
import uuid


def pack(value):
    return gzip.compress(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode(),
        mtime=0,
    )


def unpack(data):
    return json.loads(gzip.decompress(data))


def _members(values, tracker):
    # Each gzip member is a fragment of ONE JSON object. Concatenating all
    # members still decodes with gzip.decompress + json.loads on old runners.
    groups = {"tracker": {}, "runtime": {}, "archive": {}}
    for name, value in values.items():
        if name == tracker:
            group = "tracker"
        elif name in (
            "series_scripts.json",
            "scripts.json",
            "krishna_leela.md",
        ) or name.endswith("_history.json"):
            group = "archive"
        else:
            group = "runtime"
        groups[group][name] = value
    parts = [(name, group) for name, group in groups.items() if group]
    for index, (name, group) in enumerate(parts):
        raw = json.dumps(
            group, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
        if index:
            raw = b"," + raw[1:]
        if index < len(parts) - 1:
            raw = raw[:-1]
        yield name, gzip.compress(raw, mtime=0)


def _validated_parts(info):
    parts = info.get("parts", {})
    if parts:
        if "tracker" not in parts or set(parts) - {"tracker", "runtime", "archive"}:
            raise RuntimeError("Unexpected snapshot parts")
        keys = [
            key
            for name in ("tracker", "runtime", "archive")
            if name in parts
            for key in parts[name]["keys"]
        ]
        if keys != info["keys"] or len(set(keys)) != len(keys):
            raise RuntimeError("Inconsistent runtime snapshot keys")
    return parts


def stage_snapshot(db, values, tracker, current):
    """Reuse only current immutable objects, never unprotected older generations."""
    # Avoid extra storage round trips for small catalogs. Convert existing
    # single-object heads only when the underlying files actually change.
    small = sum(map(len, values.values())) < 65536
    if small or not current.get("parts"):
        data = pack(values)
        if hashlib.sha256(data).hexdigest() == current.get("sha256"):
            return current
        if small:
            return db.put_blob("state/" + uuid.uuid4().hex, data)
    members = list(_members(values, tracker))
    digest = hashlib.sha256()
    for _, data in members:
        digest.update(data)
    prior = _validated_parts(current)
    if digest.hexdigest() == current.get("sha256"):
        return current
    parts = {}
    for name, data in members:
        old = prior.get(name, {})
        if old.get("sha256") == hashlib.sha256(data).hexdigest():
            parts[name] = old
        else:
            parts[name] = db.put_blob("state/" + uuid.uuid4().hex, data)
    if len(parts) == 1:
        return next(iter(parts.values()))
    return {
        "parts": parts,
        "sha256": digest.hexdigest(),
        "keys": [key for part in parts.values() for key in part["keys"]],
    }


def tracker_files(db, info):
    """Fetch only the checksummed first member when available."""
    tracker = _validated_parts(info).get("tracker")
    if tracker is None:
        return unpack(db.blob(info))
    raw = gzip.decompress(db.blob(tracker))
    values = json.loads(raw + b"}")
    if list(values) != [db.tracker]:
        raise RuntimeError("Unexpected runtime tracker")
    return values
