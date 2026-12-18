"""Persist upload intent and minimal receipts across runner restarts."""

import hashlib
import os
from pathlib import Path
from typing import Callable, TypedDict
from uuid import uuid4

from core.shared.quota_ledger import COST_TABLE, READ_MARGIN_UNITS
from core.shared.quota_store import transaction


class Receipt(TypedDict, total=False):
    url: str
    video_id: str
    media_id: str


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
        new = dict(
            key=f"{scope}:{version}",
            attempt=attempt,
            status="pending",
            day=str(runner.quota.date_key()),
            started=str(runner.now().isoformat()),
        )
        shared = os.getenv("AI_QUOTA_STORE") == "github"

        def claim(state):
            records = state.setdefault("publications", {})
            previous = records.get(scope) or journal.get(platform)
            if previous and not (force and previous.get("status") == "confirmed"):
                return previous, False
            records[scope] = new
            return new, True

        op = transaction(claim) if shared else claim({})[0]
        journal[platform] = op
        if op["attempt"] == attempt:
            save()
            result = upload(**kwargs)
            receipt = {
                k: result[k] for k in ("video_id", "media_id", "url") if result.get(k)
            }
            if not receipt:
                raise UnresolvedUpload(
                    "Upload returned no receipt. Reconcile before retry."
                )
            op.update(status="confirmed", receipt=receipt)
            if shared:

                def confirm(state):
                    current = state["publications"][scope]
                    if current["attempt"] != attempt:
                        raise UnresolvedUpload("Upload ownership changed")
                    state["publications"][scope] = op
                    return None, True

                transaction(confirm)
            # The durable receipt precedes optional metadata and quota writes.
            save()
        elif op.get("status") == "confirmed":
            result = dict(op["receipt"])
            if platform == "youtube" and not result.get("url"):
                result["url"] = "https://www.youtube.com/watch?v=" + result["video_id"]
            save()
        else:
            raise UnresolvedUpload(
                f"{scope} has an unresolved upload. Verify the platform before retry."
            )
        if platform == "youtube":
            runner.quota.record(
                COST_TABLE["upload"] + READ_MARGIN_UNITS,
                "upload",
                operation_id=op["attempt"],
                day=op["day"],
            )
        return result

    return invoke
