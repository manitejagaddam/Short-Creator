"""The serial advances in order. Its private progress and receipts remain authoritative."""

import re
from contextlib import contextmanager
from datetime import datetime, timezone


def checkpoint(vault, key, stage, *, error=None):
    if not re.fullmatch(r"e[0-9]{3}", key):
        return
    try:
        vault.put(
            "recovery.json",
            {
                "episode": key,
                "stage": stage,
                "pending": stage != "completed",
                "failure": type(error).__name__ if error else None,
                "updated": datetime.now(timezone.utc).isoformat(),
            },
            replace=True,
        )
    except Exception:
        # A journal outage must not invalidate an already persisted platform receipt.
        print("::warning::manga_checkpoint_unavailable", flush=True)


@contextmanager
def stage(vault, key, name):
    try:
        yield
    except Exception as exc:
        checkpoint(vault, key, name, error=exc)
        print(f"manga_stage_failed {name} {type(exc).__name__}", flush=True)
        raise
