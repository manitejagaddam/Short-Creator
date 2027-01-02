"""Private media manifests for restart and unpublished-video recovery."""

import hashlib
import os
import json
import re
from core.ci.artifact_retention import receipt_file, unpublished_videos
from core.ci.scene_recovery import AUDIO_FILE, needs_assets, snapshot
from core.ci.cloud_state import BUCKET
from core.shared.private_media import archive, download

SCENES = "scenes-v1"


def media(mode, db, root, temp):
    if mode == "recover":
        manifest = temp / "shorts-recovery.jsonl"
        if manifest.exists():
            store(db, "receipts", manifest.read_bytes())
        from core.ci.short_retention import reconcile

        try:
            reconcile(db, manifest)
        except Exception as exc:
            print(f"::warning::Recovery cleanup deferred ({type(exc).__name__})")
        output = root / db.folder / "output"
        unverified = next(unpublished_videos(output, receipt_file()), None) is not None
        # Keep generated posters, thumbnails and finished scene art, including on
        # successful uploads. Manga originals have their own private bucket.
        base = root / db.folder
        frames = list(output.rglob("*"))
        frames.extend(
            (base / "episodes").glob("ep_*/scenes/*")
            if db.channel == "tiny_genius"
            else (base / "cache").glob("ep_*/*")
        )
        head = temp / "artwork-head.json"
        existing = (
            json.loads(head.read_text()).get("files", {}) if head.exists() else {}
        )
        known = {
            info["sha256"]: info for info in existing.values() if info.get("public_id")
        }
        entries = {}
        failed = 0
        for path in frames:
            if (
                path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp")
                or path.is_symlink()
                or not path.is_file()
            ):
                continue
            if (
                not path.resolve().is_relative_to(base.resolve())
                or "manga" in path.relative_to(base).parts
            ):
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            try:
                if digest not in known:
                    known[digest] = archive(db.channel, path)
                entries[path.relative_to(base).as_posix()] = known[digest]
            except Exception:
                failed += 1
        if entries:
            key = (
                "artwork/"
                + os.getenv("GITHUB_RUN_ID", "local")
                + "/"
                + os.getenv("GITHUB_RUN_ATTEMPT", "1")
                + ".json"
            )
            db.object(key, json.dumps(entries).encode())
        if unverified:
            raise RuntimeError(
                "Unverified Cloudinary render. Check the private recovery receipts."
            )
        if failed:
            raise RuntimeError(f"Cloudinary did not verify {failed} image(s)")
        return

    cache = temp / "short-scenes"
    marker = temp / "artwork-head.json"
    if mode == "scenes-restore":
        head = db.read(SCENES, True) or {}
        rows = json.loads(
            (root / db.folder / "data" / db.tracker).read_text(encoding="utf8")
        )["episodes"]
        pending = {
            str(int(row["episode_id"]))
            for row in rows
            if needs_assets(row)
        }
        for name, info in head.get("files", {}).items():
            if not re.fullmatch(
                rf"[0-9]+/(?:manifest[.]json|{AUDIO_FILE.pattern}|[a-zA-Z0-9_-]+[.](?:png|mp4))", name
            ):
                raise ValueError("Invalid scene name")
            if name.split("/", 1)[0] not in pending:
                continue
            path = cache / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(
                download(db.channel, info) if info.get("public_id") else db.blob(info)
            )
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
            if path.suffix in (".json", ".bin")
            else archive(db.channel, path)
        )
    if current == old:
        return
    rev = db.set(SCENES, {"files": current}, head.get("rev"))
    if not rev:
        raise RuntimeError("Concurrent artwork update")
    marker.write_text(json.dumps({"rev": rev, "files": current}))
    kept = {k for info in current.values() for k in info.get("keys", [])}
    stale = {
        k
        for info in old.values()
        for k in info.get("keys", [])
        if k.startswith("scenes/")
    } - kept
    if stale:
        db.request(
            "DELETE", "/storage/v1/object/" + BUCKET, json={"prefixes": sorted(stale)}
        )


def store(db, kind, data):
    return db.put_blob(kind + "/" + hashlib.sha256(data).hexdigest(), data)
