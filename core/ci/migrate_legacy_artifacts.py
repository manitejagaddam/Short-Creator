"""Opt-in migration of selected, legacy Shorts archives. Never run on push."""
import argparse
import hashlib
import io
import json
import math
import os
import re
import stat
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

REPO = "manitejagaddam/tiny-genius-shorts"
API = f"https://api.github.com/repos/{REPO}/actions/artifacts"
NAMESPACE = re.compile(r"(tiny-genius|zinker)-run-[1-9][0-9]*\Z")
MIB = 1024 * 1024
MAX_ARCHIVE = 95 * MIB
MAX_TOTAL = 150 * MIB
MAX_MEMBER = 90 * MIB
MAX_MEMBERS = 400

class Hold(Exception):
    """An unsafe or unclear archive; preserve it unmodified."""

def select(info, artifact_id, now):
    match = NAMESPACE.fullmatch(info.get("name", ""))
    created = datetime.fromisoformat(info["created_at"].replace("Z", "+00:00"))
    if (not match or info.get("id") != artifact_id or info.get("expired")
            or created > now - timedelta(hours=48)):
        raise Hold("not an eligible legacy archive")
    if not 0 < int(info["size_in_bytes"]) <= MAX_ARCHIVE:
        raise Hold("archive exceeds the bounded batch limit")
    return match.group(1)

def candidates(archive):
    """Map legacy ZIP members without extracting paths supplied by the ZIP."""
    records = archive.infolist()
    if len(records) > MAX_MEMBERS or sum(i.file_size for i in records) > MAX_TOTAL:
        raise Hold("archive exceeds limits")
    videos = []
    seen = set()
    for i in records:
        parts = i.filename.rstrip("/").split("/")
        norm = "/".join(parts).casefold()
        mode = stat.S_IFMT(i.external_attr >> 16)
        if (not all(part and part not in (".", "..") for part in parts)
                or "\\" in i.filename or ":" in i.filename or norm in seen
                or i.flag_bits & 1 or mode not in (0, stat.S_IFREG, stat.S_IFDIR)
                or mode == stat.S_IFDIR and not i.is_dir()
                or mode == stat.S_IFREG and i.is_dir()):
            raise Hold("unsafe ZIP member")
        seen.add(norm)
        if i.is_dir():
            continue
        suffix = PurePosixPath(i.filename).suffix.lower()
        if suffix == ".mp4":
            if not 0 < i.file_size <= MAX_MEMBER:
                raise Hold("video exceeds upload bound")
            videos.append(i)
        elif not (suffix in {".log", ".txt", ".json", ".jsonl", ".md", ".csv"}
                  and ("logs" in parts[:-1] or suffix == ".log")):
            raise Hold("unknown non-video member")
    return videos

def digest_stream(chunks, limit):
    digest = hashlib.sha256()
    count = 0
    for chunk in chunks:
        count += len(chunk)
        if count > limit:
            raise Hold("response exceeds expected size")
        digest.update(chunk)
    return digest.hexdigest(), count

def migrate(data, channel, artifact_id, uploader, delete, remaining, approved=frozenset()):
    """When an upload is uncertain, leave the original ZIP intact."""
    with ZipFile(io.BytesIO(data)) as archive:
        members = candidates(archive)
        if not members:
            return "kept log-only archive", 0
        total = sum(member.file_size for member in members)
        if total > remaining:
            raise Hold("remaining video budget too small")
        # Check the complete ZIP's hash set before the first write. Paths are
        # JSON-escaped and prefixed so they cannot become workflow commands.
        indexed = []
        for member in members:
            sha = hashlib.sha256(archive.read(member)).hexdigest()
            indexed.append((member, sha))
            if uploader is None:
                print(f"{artifact_id}: candidate " + json.dumps(
                    {"path": member.filename, "sha256": sha, "bytes": member.file_size},
                    ensure_ascii=True), flush=True)
        if uploader is not None and not {sha for _, sha in indexed} <= approved:
            raise Hold("not every video hash in this ZIP was approved")
        unique = set()
        for member, sha in indexed:
            if sha in unique:
                continue
            public_id = f"shorts-recovery/legacy/{channel}/{sha}"
            if uploader is not None and not uploader(public_id, archive.read(member), sha):
                raise Hold("private copy could not be verified")
            unique.add(sha)
            if uploader is not None:
                print(f"{artifact_id}: verified {public_id} ({member.file_size} bytes)", flush=True)
        if uploader is not None:
            delete(artifact_id)
            return "deleted migrated mixed archive", total
        return "would copy videos; source unchanged", total

def checked_status(response, status, what):
    if response.status_code != status:
        raise Hold(f"{what} HTTP {response.status_code}")

def cloud_credentials(raw):
    p = urlsplit(raw)
    if (p.scheme != "cloudinary" or not p.username or not p.password or not p.hostname
            or not re.fullmatch(r"[a-z0-9_-]+", p.hostname) or p.port is not None
            or p.path not in ("", "/") or p.query or p.fragment):
        raise Hold("selected Cloudinary account is not configured")
    return {"cloud_name": p.hostname, "api_key": unquote(p.username),
            "api_secret": unquote(p.password)}

def usage_budget(report):
    """Conservative budget from Cloudinary's shared credit figures, in bytes."""
    credits = report.get("credits") or {}
    usage, limit = credits.get("usage"), credits.get("limit")
    if (type(usage) not in (int, float) or type(limit) not in (int, float)
            or not math.isfinite(usage) or not math.isfinite(limit)
            or usage < 0 or limit <= 0):
        raise Hold("shared Cloudinary credit figures unavailable")
    reserve = max(1, limit * 0.05)
    # 1 GB storage plus up to 3 GB downloaded for every 1 GB migrated,
    # with decimal GB and a reserve because usage reporting is not real-time.
    return int(max(0, limit - usage - reserve) * 1_000_000_000 / 4), usage, limit

def cloud_budget(raw, http):
    cfg = cloud_credentials(raw)
    endpoint = f"https://api.cloudinary.com/v1_1/{cfg['cloud_name']}/usage"
    with http.get(endpoint, auth=(cfg["api_key"], cfg["api_secret"]), timeout=30,
                  allow_redirects=False) as result:
        checked_status(result, 200, "Cloudinary quota check")
        budget, used, limit = usage_budget(result.json())
    print(f"Cloudinary shared credits: {used:g} used of {limit:g}; "
          f"conservative batch allowance {min(MAX_TOTAL, budget)} bytes", flush=True)
    return min(MAX_TOTAL, budget)

def cloud_uploader(raw, http):
    import cloudinary.uploader
    import cloudinary.utils

    cfg = cloud_credentials(raw)

    def verified(public_id, data, sha):
        for attempt in range(3):
            try:
                response = cloudinary.uploader.upload(
                    io.BytesIO(data), public_id=public_id, resource_type="video",
                    type="authenticated", overwrite=False, timeout=120, **cfg,
                )
                if (response.get("public_id") != public_id
                        or response.get("type") != "authenticated"
                        or response.get("resource_type") != "video"
                        or int(response.get("bytes", -1)) != len(data)):
                    raise Hold("Cloudinary did not return expected private object")
                url = cloudinary.utils.private_download_url(
                    public_id, "mp4", resource_type="video", type="authenticated",
                    expires_at=int(time.time()) + 600, **cfg,
                )
                p = urlsplit(url)
                if p.scheme != "https" or p.hostname != "api.cloudinary.com":
                    raise Hold("unexpected private verification endpoint")
                # The SDK-generated URL authenticates the private original. Never log it.
                with http.get(url, stream=True, timeout=(15, 90)) as copy:
                    checked_status(copy, 200, "Cloudinary verification")
                    if digest_stream(copy.iter_content(MIB), len(data)) == (sha, len(data)):
                        return True
            except Exception:
                # SDK/HTTP exceptions may include signed URLs or vendor response data.
                pass
            if attempt < 2:
                time.sleep(2 ** attempt)
        return False

    return verified

def main():
    import requests

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ids", required=True, help="comma-separated numeric artifact IDs (1–10)")
    p.add_argument("--channel", required=True, choices=("tiny-genius", "zinker"))
    p.add_argument("--apply", action="store_true")
    p.add_argument("--approved-sha256", default="", help="comma-separated SHA-256 hashes from reviewed dry run")
    args = p.parse_args()
    if not re.fullmatch(r"[1-9][0-9]{0,17}(,[1-9][0-9]{0,17}){0,9}", args.ids):
        p.error("supply one to ten comma-separated artifact IDs")
    if args.apply and not re.fullmatch(r"[0-9a-f]{64}(,[0-9a-f]{64}){0,399}", args.approved_sha256):
        p.error("Apply requires reviewed lowercase SHA-256 values, comma-separated with no spaces")
    approved = frozenset(args.approved_sha256.split(",")) if args.approved_sha256 else frozenset()
    ids = list(dict.fromkeys(map(int, args.ids.split(","))))
    token = os.environ.get("GH_TOKEN")
    if not token or os.environ.get("GITHUB_REPOSITORY") != REPO:
        p.error("this job requires the designated repository and its GitHub token")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    session = requests.Session()
    session.trust_env = False
    # No GH auth headers on signed ZIP or Cloudinary downloads.
    clean = requests.Session()
    clean.trust_env = False
    raw = os.environ.get("RECOVERY_CLOUDINARY_URL", "")
    try:
        budget = cloud_budget(raw, clean)
        if not budget and args.apply:
            raise Hold("not enough quota after reserve")
    except Exception:
        if args.apply:
            print("Cloudinary quota is unavailable or too low; no archives touched", file=sys.stderr)
            return 1
        print("Could not establish Cloudinary headroom. Inspecting GitHub only.", file=sys.stderr)
        budget = MAX_TOTAL
    try:
        upload = cloud_uploader(raw, clean) if args.apply else None
    except Exception:
        print("Cloudinary configuration failed; no archives touched", file=sys.stderr)
        return 1

    def delete(artifact_id):
        # This callback is reached only after all selected MP4 bytes were verified.
        result = session.delete(f"{API}/{artifact_id}", headers=headers, timeout=30, allow_redirects=False)
        checked_status(result, 204, "GitHub delete")

    if not args.apply:
        budget = MAX_TOTAL  # show planned bytes even when quota would block apply
    compressed = MAX_TOTAL
    failures = 0
    for artifact_id in ids:
        try:
            result = session.get(f"{API}/{artifact_id}", headers=headers, timeout=30, allow_redirects=False)
            checked_status(result, 200, "GitHub metadata")
            info = result.json()
            channel = select(info, artifact_id, datetime.now(timezone.utc))
            if channel != args.channel:
                raise Hold("artifact belongs to a different channel")
            if info["size_in_bytes"] > compressed:
                raise Hold("remaining compressed byte budget too small")
            compressed -= info["size_in_bytes"]
            with session.get(f"{API}/{artifact_id}/zip", headers=headers, timeout=30,
                             allow_redirects=False, stream=True) as redirect:
                checked_status(redirect, 302, "GitHub archive")
                location = redirect.headers.get("Location", "")
            host = urlsplit(location)
            if host.scheme != "https" or not host.hostname or host.username or host.password:
                raise Hold("missing signed HTTPS archive location")
            buf = bytearray()
            with clean.get(location, stream=True, timeout=(15, 90), allow_redirects=False) as zipped:
                checked_status(zipped, 200, "GitHub archive download")
                for chunk in zipped.iter_content(MIB):
                    buf.extend(chunk)
                    if len(buf) > info["size_in_bytes"]:
                        raise Hold("download exceeded listed size")
            if len(buf) != info["size_in_bytes"]:
                raise Hold("download size differs from GitHub metadata")
            if info.get("digest") and info["digest"] != "sha256:" + hashlib.sha256(buf).hexdigest():
                raise Hold("download digest differs from GitHub metadata")
            # Charge the complete allowance up front even if a partial upload later fails.
            with ZipFile(io.BytesIO(buf)) as archive:
                size = sum(x.file_size for x in candidates(archive))
            if size > budget:
                raise Hold("remaining video budget too small")
            outcome, _ = migrate(buf, channel, artifact_id, upload, delete, budget, approved)
            budget -= size
            print(f"{artifact_id}: {outcome}", flush=True)
        except Exception as exc:
            # A partial upload can consume quota. Stop on the first failed artifact.
            reason = str(exc) if isinstance(exc, Hold) else exc.__class__.__name__
            print(f"{artifact_id}: stopped; archive not intentionally removed ({reason})", file=sys.stderr)
            failures += 1
            break
    return int(bool(failures))

if __name__ == "__main__":
    raise SystemExit(main())
