"""Only retire private Tiny Genius recovery copies with matching upload receipts."""

import base64
import hashlib
import json
import re
import time

import requests

from core.ci.cloud_state import STATE, unpack
from core.shared.private_media import credentials, signed

INDEX = "short-recovery-v1"
ORDINARY = {
    "indian_history_wonders",
    "animals_inventions",
    "science_mysteries",
    "space_cosmos",
    "magical_math",
}


def delivered(ep):
    """A playlist or a matching title alone cannot identify a published render."""
    if ep.get("status") != "uploaded" or ep.get("series_key") not in ORDINARY:
        return None
    if (ep.get("topic_reference") or {}).get("chapter") or any(
        ep.get(k)
        for k in (
            "series_cloudinary_url",
            "series_total",
            "dedicated_playlist",
            "compilation",
            "long_series",
            "video_16x9_path",
            "youtube_scheduled_at",
        )
    ):
        return None
    operations = ep.get("upload_operations") or {}
    digests = {}
    for platform, pattern in (
        ("youtube", r"https://(?:www\.)?youtube\.com/(?:shorts/|watch\?v=)[\w-]{11}/?"),
        ("instagram", r"https://(?:www\.)?instagram\.com/(?:reel|p|tv)/[\w-]+/?"),
    ):
        op = operations.get(platform) or {}
        url = ep.get(platform + "_url") or ""
        receipt = op.get("receipt") or {}
        matched_url = re.fullmatch(pattern, url) and receipt.get("url") == url
        matched_id = (
            platform == "instagram"
            and ep.get("ig_media_id")
            and ep["ig_media_id"] == receipt.get("media_id")
        )
        if op.get("status") != "confirmed" or not (matched_url or matched_id):
            return None
        prefix = f"tiny_genius:short:{int(ep['episode_id'])}:{platform}:"
        key = op.get("key") or ""
        if not re.fullmatch(prefix + "[a-f0-9]{64}", key):
            return None
        digests[platform] = key[len(prefix) :]
    if digests["youtube"] == digests["instagram"]:
        return digests["youtube"]
    # An Instagram-only retry can use the unchanged versioned relay URL.
    url = ep.get("storage_video_url") or ""
    if (
        re.search(r"/video/upload/v[0-9]+/tiny_genius/episodes/ep_[0-9]+\.mp4$", url)
        and digests["instagram"] == hashlib.sha256(url.encode()).hexdigest()
        and ep.get("relay_sha256") == digests["youtube"]
    ):
        return digests["youtube"]
    return None


def ordinary_relay(ep):
    from urllib.parse import urlsplit

    pid = f"tiny_genius/episodes/ep_{ep.get('episode_id')}"
    digest = delivered(ep)
    if (
        ep.get("cloudinary_public_id") != pid
        or not digest
        or ep.get("relay_sha256") != digest
    ):
        return False
    url = urlsplit(ep.get("storage_video_url") or "")
    return url.hostname == "res.cloudinary.com" and url.path.endswith(
        "/" + pid + ".mp4"
    )


def destroy_recovery(digest):
    cfg = credentials("tiny_genius")
    params = signed(
        cfg,
        dict(
            timestamp=int(time.time()),
            type="authenticated",
            public_id="shorts_recovery/tiny_genius/" + digest,
        ),
    )
    result = requests.post(
        f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/video/destroy",
        data=params,
        timeout=12,
    )
    return result.ok and result.json().get("result") in ("ok", "not found")


def reconcile(db, manifest):
    """Retry on the next normal media run. Only read the committed Supabase snapshot."""
    if db.channel != "tiny_genius":
        return
    index = db.read(INDEX, True) or {}
    pending = dict(index.get("pending", {}))
    if manifest.exists():
        for line in manifest.read_bytes().splitlines():
            row = json.loads(line)
            digest = row.get("sha256", "")
            if (
                row.get("status") == "verified"
                and re.fullmatch(
                    r"ep_[0-9]+_.+\.mp4", row.get("path", "").split("/")[-1]
                )
                and re.fullmatch("[a-f0-9]{64}", digest)
                and row.get("public_id") == "shorts_recovery/tiny_genius/" + digest
            ):
                pending[digest] = row["path"]
    if not pending:
        return
    rev = index.get("rev")
    if pending != index.get("pending"):
        rev = db.set(INDEX, {"pending": pending}, rev)
        if not rev:
            raise RuntimeError("Concurrent recovery update")
    values = unpack(db.blob(db.read(STATE)["current"]))
    episodes = json.loads(base64.b64decode(values[db.tracker]))["episodes"]
    other_files = [base64.b64decode(v) for k, v in values.items() if k != db.tracker]
    removed = 0
    for ep in episodes:
        digest = delivered(ep)
        if not digest or digest not in pending:
            continue
        name = pending[digest].split("/")[-1]
        if not re.fullmatch(rf"ep_0*{int(ep['episode_id'])}_.+\.mp4", name):
            continue
        if any(digest.encode() in data for data in other_files):
            continue
        if any(
            digest in json.dumps(other)
            or any(
                ep.get(k) and other.get(k) == ep.get(k)
                for k in ("youtube_url", "instagram_url")
            )
            for other in episodes
            if other is not ep
        ):
            continue
        if digest in str(ep.get("storage_video_url")) or digest in str(
            ep.get("cloudinary_public_id")
        ):
            continue
        if destroy_recovery(digest):
            del pending[digest]
            removed += 1
        else:
            print("::warning::Private Short recovery cleanup deferred")
    if removed:
        if not db.set(INDEX, {"pending": pending}, rev):
            raise RuntimeError("Concurrent recovery cleanup")
        print(f"Retired {removed} delivered Short recovery copies")
