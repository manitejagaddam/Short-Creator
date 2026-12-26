"""Publish only channel data, without resetting the checkout or its index."""

import json
import os
import random
import subprocess
import tempfile
import time
from pathlib import Path

from core.ci.merge_state import merge


def git(*args, data=None, index=None):
    env = os.environ.copy()
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    return subprocess.run(
        ["git", *args], env=env, input=data, stdout=subprocess.PIPE, check=True
    ).stdout


def blob(ref, path):
    posix_path = Path(path).as_posix()
    if not git("ls-tree", ref, "--", posix_path):
        return None
    return git("show", f"{ref}:{posix_path}")


def _creator_item_key(item):
    if isinstance(item, dict) and isinstance(item.get("id"), str):
        return ("id", item["id"])
    return ("json", json.dumps(item, sort_keys=True))


def _merge_creator_dict(other, local, base_doc, key):
    local_map = local.get(key)
    if not isinstance(local_map, dict) or not local_map:
        return
    base_map = base_doc.get(key) if isinstance(base_doc.get(key), dict) else {}
    other_map = other.get(key)
    merged = dict(other_map) if isinstance(other_map, dict) else {}
    changed = False
    for k, v in local_map.items():
        if k not in merged and k not in base_map:
            merged[k] = v
            changed = True
        elif (
            k in merged
            and k in base_map
            and merged[k] == base_map[k]
            and v != base_map[k]
        ):
            merged[k] = v
            changed = True
    if changed:
        other[key] = merged


def _merge_creator_list(other, local, base_doc, key):
    local_list = local.get(key)
    if not isinstance(local_list, list) or not local_list:
        return
    base_list = base_doc.get(key) if isinstance(base_doc.get(key), list) else []
    base_keys = {_creator_item_key(item) for item in base_list}
    other_list = other.get(key)
    merged = list(other_list) if isinstance(other_list, list) else []
    seen = {_creator_item_key(item) for item in merged}
    changed = False
    for item in local_list:
        item_key = _creator_item_key(item)
        if item_key not in seen and item_key not in base_keys:
            merged.append(item)
            seen.add(item_key)
            changed = True
    if changed:
        other[key] = merged


def reconcile(path, base, ours, remote, work):
    if Path(path).name in {"quota_ledger.json", "cloudflare_ledger.json"}:
        from core.shared.spend import reconcile_ledger
        try:
            return reconcile_ledger(base, ours, remote)
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            if os.getenv("RUNNER_TEMP"):
                import hashlib
                report = {key: hashlib.sha256(raw or b"").hexdigest()
                          for key, raw in (("base", base), ("local", ours), ("remote", remote))}
                report["ledger"] = Path(path).name
                # Include only numeric balances and opaque operation IDs, never labels or raw documents.
                import re
                for label, raw in (("base", base), ("local", ours), ("remote", remote)):
                    try:
                        report[label + "_balances"] = {
                            day: {"used": int(row["used"]), "images": int(row.get("images", 0)),
                                  "operations": {key: [int(v[0]), int(v[2]), int(v[3])]
                                                 for key, v in row.get("operations", {}).items()
                                                 if re.fullmatch("[0-9a-f]{32}", key)}}
                            for day, row in json.loads(raw or b"{}").get("days", {}).items()
                            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
                        }
                    except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                        pass
                (Path(os.environ["RUNNER_TEMP"]) / "quota-conflict.json").write_text(json.dumps(report))
            raise RuntimeError("Quota ledger needs reconciliation") from exc
    if remote is None or remote == base or remote == ours:
        return ours
    if Path(path).name == "series_scripts.json":
        # Concurrent runs may add different chapters. A committed script wins ties.
        combined = {**json.loads(ours), **json.loads(remote)}
        return (json.dumps(combined, indent=2, ensure_ascii=False) + "\n").encode()
    if Path(path).name == "creator_daily.json":
        # Preserve committed journal state on conflicts while merging genuinely
        # new local drafts/claims/calls added since base.
        local, other = json.loads(ours), json.loads(remote)
        if local["date"] != other["date"]:
            return ours if local["date"] > other["date"] else remote
        raw_base = json.loads(base) if base is not None else {}
        base_same_day = raw_base if raw_base.get("date") == local["date"] else {}
        previous_calls = base_same_day.get("calls", 0)
        other["calls"] = other.get("calls", 0) + max(0, local.get("calls", 0) - previous_calls)
        for key in (
            "selected",
            "approved",
            "progress",
            "assignments",
            "copies",
            "errors",
            "slot_ids",
            "carry",
        ):
            _merge_creator_dict(other, local, base_same_day, key)
        _merge_creator_list(other, local, base_same_day, "rejected")
        # Reserve queues carry across days, so diff against raw_base even across midnight.
        for key in ("fifo", "alternates"):
            _merge_creator_list(other, local, raw_base, key)
        print("::warning::Concurrent Script Creator update, merging new local entries onto committed journal")
        return (json.dumps(other, indent=2, ensure_ascii=False) + "\n").encode()
    # Preserve non-overlapping edits, including updates to different channels' reports.
    files = [work / label for label in ("ours", "base", "remote")]
    for file, content in zip(files, (ours, base or b"", remote)):
        file.write_bytes(content)
    result = subprocess.run(
        ["git", "merge-file", "-p", *files], env=os.environ.copy(), stdout=subprocess.PIPE, check=False
    )
    if result.returncode == 0:
        if path.endswith(".json"):
            json.loads(result.stdout)
        return result.stdout
    if not 1 <= result.returncode <= 127:
        raise RuntimeError(f"Could not merge {path}")
    if path.endswith(".json"):
        local, other = json.loads(ours), json.loads(remote)
        if all(
            isinstance(doc, dict) and isinstance(doc.get("episodes"), list)
            for doc in (local, other)
        ):
            combined = merge(local, other, Path(path).name == "long_episodes.json")
            return (json.dumps(combined, indent=2, ensure_ascii=False) + "\n").encode()
    # Match the existing workflow policy for conflicting generated reports and ledgers.
    return ours


def publish(branch, paths, message, channel):
    from core.config import ChannelRegistry, REPO_ROOT

    cfg = ChannelRegistry.load(channel)
    root = cfg.paths.root.relative_to(REPO_ROOT).as_posix()
    git("check-ref-format", "--branch", branch)
    changes = {}
    for raw_rel in paths:
        path = Path(raw_rel)
        rel = path.as_posix()
        if (
            path.parent != Path(root, "data")
            or path.suffix not in (".json", ".md")
            or path.is_symlink()
        ):
            raise ValueError(f"Invalid state path {path}")
        if path.is_file():
            base, ours = blob("HEAD", rel), path.read_bytes()
            if base != ours:
                changes[rel] = base, ours
    if not changes:
        print("No state changes to commit.")
        return
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        index = work / "index"
        ref = f"refs/heads/{branch}"
        for attempt in range(1, 6):
            try:
                git("fetch", "--quiet", "--no-tags", "origin", ref)
                parent = git("rev-parse", "FETCH_HEAD").decode().strip()
                git("read-tree", parent, index=index)
                for rel, (base, ours) in changes.items():
                    merged = reconcile(rel, base, ours, blob(parent, rel), work)
                    sha = (
                        git("hash-object", "-w", "--stdin", data=merged)
                        .decode()
                        .strip()
                    )
                    git(
                        "update-index",
                        "--add",
                        "--cacheinfo",
                        "100644",
                        sha,
                        rel,
                        index=index,
                    )
                tree = git("write-tree", index=index).strip()
                if tree == git("rev-parse", parent + "^{tree}").strip():
                    print("Remote state already current.")
                    return
                commit = (
                    git(
                        "-c",
                        "user.name=github-actions[bot]",
                        "-c",
                        "user.email=github-actions[bot]@users.noreply.github.com",
                        "commit-tree",
                        tree.decode(),
                        "-p",
                        parent,
                        "-m",
                        message,
                    )
                    .decode()
                    .strip()
                )
                git("push", "origin", f"{commit}:{ref}")
                return
            except subprocess.CalledProcessError as exc:
                if attempt == 5 or exc.cmd[1] not in {"fetch", "push"}:
                    raise
                print(
                    f"::warning::State {exc.cmd[1]} failed on attempt {attempt}/5. Retrying."
                )
                time.sleep(3 * attempt + random.randrange(4))


if __name__ == "__main__":
    publish(
        os.environ["BRANCH_NAME"],
        os.environ["COMMIT_PATHS"].split(),
        os.environ["COMMIT_MSG"],
        os.environ["INPUT_CHANNEL"],
    )
