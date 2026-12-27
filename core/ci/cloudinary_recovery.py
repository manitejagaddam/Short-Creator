"""Archive an Actions runner's unpublished MP4s as authenticated Cloudinary assets."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import time
from collections.abc import Iterator
from urllib.parse import quote
import uuid

import requests

from core.monitoring.events import record
from core.ci.artifact_retention import CHANNEL_DIRS, fingerprint, receipt_file, unpublished_videos
from core.ci.migrate_legacy_artifacts import Hold, cloud_budget
from core.shared.cloudinary_client import cloudinary_sign, parse_cloudinary_url

CHUNK_SIZE = 20 * 1024 * 1024
DEFAULT_MAX_BYTES = 100_000_000
TRANSIENT = {408, 420, 425, 429, 500, 502, 503, 504}
DELIVERY_TYPE = "authenticated"


class RecoveryError(Exception):
    """Only raise messages safe to include in Actions logs."""


def request_json(session: requests.Session, method: str, url: str, **kwargs: object) -> dict:
    for attempt in range(3):
        if attempt:
            record("http_retries")
        try:
            response = session.request(
                method, url, timeout=(10, 60), allow_redirects=False, **kwargs,
            )
        except (requests.ConnectionError, requests.Timeout):
            record("http_failures")
            if attempt == 2:
                raise RecoveryError("Cloudinary connection failed after retries.") from None
        else:
            if 200 <= response.status_code < 300:
                try:
                    payload = response.json()
                except ValueError:
                    raise RecoveryError("Cloudinary returned an unreadable receipt.") from None
                if not isinstance(payload, dict):
                    raise RecoveryError("Cloudinary returned an unreadable receipt.")
                return payload
            if response.status_code == 409:
                return {"existing": True}
            record("http_failures")
            if response.status_code not in TRANSIENT or attempt == 2:
                detail = {
                    402: " Check the account's usage or billing quota.",
                    413: " The file exceeds the account's upload limit.",
                    420: " The account's API quota or rate limit may be exhausted.",
                    429: " The account's API rate limit was reached.",
                }.get(response.status_code, "")
                raise RecoveryError(f"Cloudinary rejected recovery (HTTP {response.status_code}).{detail}")
        time.sleep(2 ** (attempt + 1))
    raise AssertionError("unreachable")


def chunks(video: Path, size: int) -> Iterator[tuple[bytes, dict[str, str]]]:
    # Cloudinary's chunked uploads require all non-final chunks to be >=5 MB.
    upload_id = uuid.uuid4().hex
    offset = 0
    with video.open("rb") as stream:
        while (chunk := stream.read(CHUNK_SIZE)):
            end = offset + len(chunk)
            headers = {}
            if size > CHUNK_SIZE:
                headers = {
                    "X-Unique-Upload-Id": upload_id,
                    "Content-Range": f"bytes {offset}-{end - 1}/{size}",
                }
            yield chunk, headers
            offset = end


def archive_video(
    session: requests.Session, cfg: dict[str, str], channel: str, video: Path, digest: str,
) -> dict:
    public_id = f"shorts_recovery/{channel}/{digest}"
    size = video.stat().st_size
    if size <= 0:
        raise RecoveryError("The render is empty.")
    limit = os.getenv("SHORTS_RECOVERY_MAX_BYTES", "") or str(DEFAULT_MAX_BYTES)
    if not limit.isdecimal() or len(limit) > 10 or int(limit) <= 0:
        raise RecoveryError("SHORTS_RECOVERY_MAX_BYTES must be a positive byte count.")
    if size > int(limit):
        raise RecoveryError(f"The render is {size} bytes, over the configured {limit}-byte recovery limit.")
    api = f"https://api.cloudinary.com/v1_1/{quote(cfg['cloud_name'], safe='')}"
    params = {
        "context": f"sha256={digest}",
        "overwrite": "false",
        "public_id": public_id,
        "timestamp": str(int(time.time())),
        "type": DELIVERY_TYPE,
    }
    data = {
        **params,
        "api_key": cfg["api_key"],
        "signature": cloudinary_sign(params, cfg["api_secret"]),
    }
    result = {}
    for chunk, headers in chunks(video, size):
        result = request_json(
            session, "POST", f"{api}/video/upload", data=data, headers=headers,
            files={"file": ("recovery.mp4", chunk, "video/mp4")},
        )
        record("media_out", len(chunk))
        if result.get("existing"):
            break
    if result.get("done") is False:
        raise RecoveryError("Cloudinary did not finalize the chunked upload.")

    def verified(record: dict) -> bool:
        context = record.get("context")
        custom = context.get("custom") if isinstance(context, dict) else None
        return (
            record.get("public_id") == public_id
            and record.get("resource_type") == "video"
            and record.get("type") == DELIVERY_TYPE
            and record.get("bytes") == size
            and isinstance(record.get("asset_id"), str)
            and bool(record["asset_id"])
            and isinstance(custom, dict)
            and custom.get("sha256") == digest
        )

    # A no-overwrite retry can return an abbreviated "existing" response.
    # Verify that the actual stored original matches instead of trusting HTTP success.
    if not verified(result):
        result = request_json(
            session, "GET",
            f"{api}/resources/video/{DELIVERY_TYPE}/{quote(public_id, safe='')}",
            auth=(cfg["api_key"], cfg["api_secret"]), params={"context": "true"},
        )
    if not verified(result):
        raise RecoveryError("Stored recovery metadata did not match the expected private original.")
    return {"asset_id": result["asset_id"], "public_id": public_id, "bytes": size, "sha256": digest}


def verify_download(session, cfg, channel, video, digest):
    params = dict(public_id=f"shorts_recovery/{channel}/{digest}", format="mp4",
                  type=DELIVERY_TYPE, timestamp=int(time.time()), expires_at=int(time.time()) + 600)
    params.update(signature=cloudinary_sign(params, cfg["api_secret"]), api_key=cfg["api_key"])
    url = f"https://api.cloudinary.com/v1_1/{quote(cfg['cloud_name'], safe='')}/video/download"
    checksum = hashlib.sha256()
    size = video.stat().st_size
    original_size = size
    with session.get(url, params=params, stream=True, timeout=(10, 60), allow_redirects=False) as copy:
        if copy.status_code != 200:
            raise RecoveryError("Private download unavailable.")
        for chunk in copy.iter_content(1024 * 1024):
            size -= len(chunk)
            if size < 0:
                raise RecoveryError("Oversized private download.")
            checksum.update(chunk)
    record("media_in", original_size - size)
    if size or checksum.hexdigest() != digest:
        raise RecoveryError("Private copy differs from the render.")


def archive_pending(
    output: Path, receipts: Path | None, manifest: Path, channel: str, cloudinary_url: str, *, pending=None,
) -> tuple[int, int]:
    if pending is None:
        pending = list(unpublished_videos(output, receipts))
    if not pending:
        return 0, 0
    verified = failed = 0
    archived_by_hash: dict[str, dict] = {}
    cfg = None
    try:
        cfg = parse_cloudinary_url(cloudinary_url)
    except ValueError:
        pass
    with requests.Session() as session, manifest.open("a", encoding="utf-8") as log:
        for video in pending:
            record = {"path": video.relative_to(output.resolve()).as_posix()}
            try:
                if cfg is None:
                    raise RecoveryError("The channel's Cloudinary credentials are missing or invalid.")
                digest = fingerprint(video)
                if digest not in archived_by_hash:
                    asset = archive_video(session, cfg, channel, video, digest)
                    verify_download(session, cfg, channel, video, digest)
                    archived_by_hash[digest] = asset
                record.update(status="verified", **archived_by_hash[digest])
                if receipts:
                    with receipts.open("a", encoding="utf8") as stream:
                        stream.write(json.dumps([str(video.resolve()), digest]) + "\n")
                verified += 1
            except (OSError, RecoveryError, requests.RequestException) as exc:
                # Never write raw API bodies, URLs or credential-bearing exceptions to logs.
                detail = str(exc) if isinstance(exc, RecoveryError) else "Could not read or upload this render."
                record.update(status="not_archived", error=detail)
                print(f"::warning::Recovery copy {verified + failed + 1} not saved: {detail}")
                failed += 1
            log.write(json.dumps(record) + "\n")
            log.flush()
    return verified, failed


def main() -> None:
    channel = sys.argv[1]
    root = Path(CHANNEL_DIRS[channel]) / "output"
    manifest = Path(os.environ["RUNNER_TEMP"]) / "shorts-recovery.jsonl"
    receipts = receipt_file()
    pending = list(unpublished_videos(root, receipts))
    if not pending:
        print("No unpublished videos to archive.")
        return
    raw = os.getenv("CLOUDINARY_URL", "")
    try:
        with requests.Session() as session:
            if sum(video.stat().st_size for video in pending) > cloud_budget(raw, session):
                raise Hold("Insufficient private recovery headroom")
    except (Hold, ValueError, TypeError, AttributeError, requests.RequestException):
        print("::warning::Private storage quota unavailable or insufficient. Cloudinary recovery still required.")
        raise SystemExit(1) from None
    saved, failed = archive_pending(root, receipts, manifest, channel, raw, pending=pending)
    print(f"Private Cloudinary recovery: {saved} confirmed, {failed} failed.")
    if failed:
        print("::warning::Some renders could not be verified on Cloudinary.")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
