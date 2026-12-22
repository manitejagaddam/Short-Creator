"""One-time read-only GitHub archive migration. Never extracts ZIP paths."""

import hashlib
import io
import json
import os
from pathlib import Path
import zipfile
import requests
from core.ci.cloud_state import connection
from core.ci.migrate_legacy_artifacts import (
    cloud_uploader,
    cloud_credentials,
    usage_budget,
)


def artwork(key):
    db = connection("tiny_genius")
    base = Path(os.environ["RUNNER_TEMP"]) / "short-scenes"
    files = {}
    for path in base.glob("*/*"):
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(base)
        ):
            raise ValueError("unsafe cache")
        data = path.read_bytes()
        files[path.relative_to(base).as_posix()] = db.put_blob(
            "legacy-scenes/" + hashlib.sha256(data).hexdigest(), data
        )
    if not files:
        raise ValueError("empty cache")
    db.object("legacy-index/" + key + ".json", json.dumps(files).encode())
    print("Verified artwork files", len(files))


def migrate(channel):
    db = connection(channel)
    url = os.environ["CLOUDINARY_URL"]
    cfg = cloud_credentials(url)
    http = requests.Session()
    report = http.get(
        "https://api.cloudinary.com/v1_1/" + cfg["cloud_name"] + "/usage",
        auth=(cfg["api_key"], cfg["api_secret"]),
        timeout=30,
    )
    remaining = usage_budget(report.json())[0]
    upload = cloud_uploader(url, http)
    endpoint = (
        "https://api.github.com/repos/"
        + os.environ["GITHUB_REPOSITORY"]
        + "/actions/artifacts"
    )
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"]}
    items = http.get(endpoint + "?per_page=100", headers=headers, timeout=30).json()[
        "artifacts"
    ]
    checked = {}
    failed = 0
    for item in sorted(items, key=lambda it: -it["size_in_bytes"]):
        if (
            not item["name"].startswith(channel.replace("_", "-") + "-run-")
            or item["created_at"][:10] > "2026-12-21"
        ):
            continue
        key = str(item["id"])
        try:
            if item["size_in_bytes"] > 250000000:
                raise ValueError()
            r = http.get(endpoint + "/" + key + "/zip", headers=headers, timeout=90)
            if r.status_code == 404:
                continue
            if (
                r.status_code != 200
                or "sha256:" + hashlib.sha256(r.content).hexdigest() != item["digest"]
            ):
                raise ValueError("digest")
            proof = []
            with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
                if sum(x.file_size for x in archive.infolist()) > 350000000:
                    raise ValueError()
                for entry in archive.infolist():
                    if entry.is_dir() or (
                        entry.filename.endswith((".log", ".jsonl"))
                        and "logs/" in entry.filename
                    ):
                        continue
                    data = archive.read(entry)
                    sha = hashlib.sha256(data).hexdigest()
                    if sha not in checked:
                        if entry.filename.lower().endswith(".mp4"):
                            remaining -= len(data)
                            obj = f"shorts-recovery/legacy/{channel}/{sha}"
                            if remaining < 0 or not upload(obj, data, sha):
                                raise RuntimeError("verification")
                            checked[sha] = {"video": obj, "sha256": sha}
                        else:
                            checked[sha] = db.put_blob("legacy/" + sha, data)
                    proof.append([entry.filename, checked[sha]])
            db.object(
                "legacy-index/" + key + ".json",
                json.dumps([item["digest"], proof]).encode(),
            )
            print("Verified", key, len(proof), flush=True)
        except Exception as exc:
            print("Held", key, type(exc).__name__, flush=True)
            failed += 1
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    if os.getenv("ART"):
        artwork(os.environ["ART"])
    else:
        migrate(os.environ["AI_CHANNEL"])
