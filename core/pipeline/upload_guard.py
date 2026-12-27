"""Persist upload intent and minimal receipts across runner restarts."""

from datetime import datetime
import hashlib
import os
from pathlib import Path
from typing import Callable, TypedDict
from uuid import uuid4

from core.shared.quota_ledger import COST_TABLE, READ_MARGIN_UNITS
from core.shared.quota_store import transaction
from core.shared.cloudinary_client import InstagramNotPublished


class Receipt(TypedDict, total=False):
    url: str
    video_id: str
    media_id: str
    thumbnail_attempted: str
    captions_attempted: str
    caption_id: str
    comment_id: str
    operation_id: str
    quota_day: str


_META_KEYS = ("thumbnail_attempted", "captions_attempted", "caption_id", "comment_id")


class UnresolvedUpload(RuntimeError):
    pass


def guarded(
    runner, ep, platform, save: Callable[[], None], upload, *, long=False, force=False
):
    def invoke(**kwargs) -> Receipt:
        path = kwargs.get("video_path")
        if path and Path(path).is_file():
            with open(path, "rb") as f:
                version = hashlib.file_digest(f, "sha256").hexdigest()
        else:
            version = hashlib.sha256(
                str(kwargs.get("video_url") or "").encode()
            ).hexdigest()
        scope = f"{runner.cfg.slug}:{'long' if long else 'short'}:{ep['episode_id']}:{platform}"
        journal = ep.setdefault("upload_operations", {})
        attempt = uuid4().hex
        title = str(kwargs.get("title") or "").strip()
        new = dict(
            title_hash=hashlib.sha256(title.encode()).hexdigest(),
            key=f"{scope}:{version}",
            attempt=attempt,
            status="pending",
            day=str(runner.quota.date_key()),
            started=str(runner.now().isoformat()),
        )
        shared = os.getenv("AI_QUOTA_STORE") in ("github", "supabase")

        def claim(state):
            records = state.setdefault("publications", {})
            previous = records.get(scope) or journal.get(platform)
            safe_retry = platform == "instagram" and previous and previous.get("status") == "not_published"
            if previous and not safe_retry and not (force and previous.get("status") == "confirmed"):
                return previous, False
            records[scope] = new
            return new, True

        op = transaction(claim) if shared else claim({})[0]
        journal[platform] = op
        if op["status"] != "confirmed":
            if op["attempt"] == attempt:
                save()
                try:
                    result = upload(**kwargs)
                except InstagramNotPublished:
                    if platform != "instagram":
                        raise

                    def release(state):
                        current = state["publications"][scope]
                        if current.get("attempt") != attempt or current.get("status") != "pending":
                            raise UnresolvedUpload("Upload ownership changed")
                        current["status"] = "not_published"
                        return None, True

                    if shared:
                        transaction(release)
                    op["status"] = "not_published"
                    save()
                    raise
            else:
                found = None
                if (
                    platform == "youtube"
                    and title
                    and op["key"] == new["key"]
                    and op.get("title_hash") == new["title_hash"]
                ):
                    found = runner._find_existing_youtube_upload(ep, title)
                if (
                    not found
                    or not found.get("video_id")
                    or not found.get("published_at")
                ):
                    raise UnresolvedUpload(
                        f"{scope} pending. Verify platform identity before retry."
                    )
                published = datetime.fromisoformat(
                    found["published_at"].replace("Z", "+00:00")
                )
                started = datetime.fromisoformat(op["started"])
                if (
                    not published.tzinfo
                    or not started.tzinfo
                    or published < started.replace(microsecond=0)
                ):
                    raise UnresolvedUpload(
                        "Candidate predates upload intent or has no timezone"
                    )
                result = dict(
                    video_id=found["video_id"],
                    url="https://www.youtube.com/watch?v=" + found["video_id"],
                )
            receipt = {
                k: result[k] for k in ("video_id", "media_id", "url") if result.get(k)
            }
            if not receipt:
                raise UnresolvedUpload(
                    "Upload returned no receipt. Reconcile before retry."
                )
            meta = {k: result[k] for k in _META_KEYS if result.get(k)}
            op.update(status="confirmed", receipt=receipt)
            if meta:
                op["meta"] = meta
            if shared:

                def confirm(state):
                    current = state["publications"][scope]
                    if current["attempt"] != op["attempt"] or (
                        current.get("receipt") and current["receipt"] != receipt
                    ):
                        raise UnresolvedUpload("Upload ownership changed")
                    state["publications"][scope] = op
                    return None, True

                transaction(confirm)
            # The durable receipt precedes optional metadata and quota writes.
            save()
            result = {**receipt, **meta}
        else:
            result = {**op["receipt"], **{k: v for k, v in (op.get("meta") or {}).items() if k in _META_KEYS and v}}
            if platform == "youtube" and not result.get("url"):
                result["url"] = "https://www.youtube.com/watch?v=" + result["video_id"]
            save()
        if platform == "youtube":
            runner.quota.record(
                COST_TABLE["upload"] + READ_MARGIN_UNITS,
                "upload",
                operation_id=op["attempt"],
                day=op["day"],
            )
        result["operation_id"] = op["attempt"]
        result["quota_day"] = op["day"]
        return result

    return invoke
