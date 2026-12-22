"""Atomic, credential-free AI accounting shared across pipeline processes."""

import json
from datetime import datetime, timezone
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
REF = "refs/heads/ai-quota-state"
_lock = threading.Lock()


def _git(root, *args, data=None):
    return (
        subprocess.run(
            ["git", *args],
            cwd=root,
            env=os.environ.copy(),
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=True,
            timeout=25,
        )
        .stdout.strip()
        .decode()
    )


def _opening_balance(root):
    # Read committed files only. A renderer can already have a tentative
    # reservation in the working tree when the first shared request starts.
    day = datetime.now(timezone.utc).date().isoformat()
    total = 0
    for channel in ("tinygenius", "zinker"):
        path = f"{channel}/data/cloudflare_ledger.json"
        if (root / path).exists() and _git(root, "ls-tree", "HEAD", "--", path):
            ledger = json.loads(_git(root, "show", "HEAD:" + path))
            total += max(0, int(ledger["days"].get(day, {}).get("used", 0)))
    return {"utc_day": day, "neurons": total}


def _remote(root, change):
    # Dedicated one-file branch. Every writer must fast-forward from the state it read.
    # No working-tree changes or credentials in the ledger. Random reservation IDs
    # make two racers distinct, even if the calls are otherwise identical.
    for attempt in range(6):
        try:
            head = _git(root, "ls-remote", "--refs", "origin", REF)
            parent = head.split()[0] if head else ""
            if parent:
                _git(
                    root,
                    "fetch",
                    "--no-tags",
                    "--no-write-fetch-head",
                    "--depth=1",
                    "origin",
                    REF,
                )
                state = json.loads(_git(root, "show", parent + ":usage.json"))
            else:
                state = {"opening": _opening_balance(root)}
            result, dirty = change(state)
            if not dirty:
                return result
            blob = _git(
                root,
                "hash-object",
                "-w",
                "--stdin",
                data=json.dumps(state, separators=(",", ":")).encode(),
            )
            tree = _git(
                root, "mktree", data=f"100644 blob {blob}\tusage.json\n".encode()
            )
            commit = _git(
                root,
                "-c",
                "user.name=github-actions[bot]",
                "-c",
                "user.email=github-actions[bot]@users.noreply.github.com",
                "commit-tree",
                tree,
                *(["-p", parent] if parent else []),
                "-m",
                "Account AI usage [skip ci]",
            )
            _git(root, "push", "origin", commit + ":" + REF)
            return result
        except subprocess.CalledProcessError as exc:
            if attempt == 5 or exc.cmd[1] not in ("push", "show"):
                raise
            time.sleep(random.uniform(0.2, 1.2))
    raise RuntimeError("AI accounting conflict")


def transaction(change):
    with _lock:
        if os.getenv("AI_QUOTA_STORE") == "supabase":
            from core.ci.cloud_state import transact
            return transact(change)
        if os.getenv("AI_QUOTA_STORE") == "github":
            return _remote(ROOT, change)
        path = Path(os.environ.get("AI_QUOTA_DB") or ROOT / ".ai-quota.sqlite3")
        db = sqlite3.connect(path, timeout=20)
        try:
            with db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS ledger (id INTEGER PRIMARY KEY, body TEXT)"
                )
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT body FROM ledger WHERE id=1").fetchone()
                state = json.loads(row[0]) if row else {}
                result, dirty = change(state)
                if dirty:
                    db.execute(
                        "INSERT OR REPLACE INTO ledger VALUES(1,?)",
                        (json.dumps(state),),
                    )
                return result
        finally:
            db.close()
