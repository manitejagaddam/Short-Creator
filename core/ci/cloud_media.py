"""Private media manifests for restart and unpublished-video recovery."""

import hashlib
import json
import re
from core.ci.artifact_retention import receipt_file, unpublished_videos
from core.ci.scene_recovery import snapshot
from core.ci.cloud_state import BUCKET

SCENES = "scenes-v1"


def media(mode, db, root, temp):
    if mode == "recover":
        manifest = temp / "shorts-recovery.jsonl"
        if manifest.exists():
            store(db, "receipts", manifest.read_bytes())
        for path in unpublished_videos(root / db.folder / "output", receipt_file()):
            info = store(db, "renders", path.read_bytes())
            db.object(
                "renders/" + info["sha256"] + "/manifest.json",
                json.dumps(dict(info, name=path.name)).encode(),
            )
        return

    cache = temp / "short-scenes"
    marker = temp / "artwork-head.json"
    if mode == "scenes-restore":
        head = db.read(SCENES, True) or {}
        for name, info in head.get("files", {}).items():
            if not re.fullmatch(
                r"[0-9]+/(?:manifest[.]json|[a-zA-Z0-9_-]+[.](?:png|mp4))", name
            ):
                raise ValueError("Invalid scene name")
            path = cache / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(db.blob(info))
        snapshot(db.channel, root, temp, True)
        marker.write_text(json.dumps(head))
        return

    head = json.loads(marker.read_text())
    old = head.get("files", {})
    snapshot(db.channel, root, temp, False)
    current = {}
    for path in cache.glob("*/*"):
        name = path.relative_to(cache).as_posix()
        data = path.read_bytes()
        prior = old.get(name, {})
        current[name] = (
            prior
            if prior.get("sha256") == hashlib.sha256(data).hexdigest()
            else store(db, "scenes", data)
        )
    if current == old:
        return
    if not db.set(SCENES, {"files": current}, head.get("rev")):
        raise RuntimeError("Concurrent artwork update")
    kept = {k for info in current.values() for k in info["keys"]}
    stale = {
        k for info in old.values() for k in info["keys"] if k.startswith("scenes/")
    } - kept
    if stale:
        db.request(
            "DELETE", "/storage/v1/object/" + BUCKET, json={"prefixes": sorted(stale)}
        )


def store(db, kind, data):
    return db.put_blob(kind + "/" + hashlib.sha256(data).hexdigest(), data)
