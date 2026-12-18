"""Keep unfinished Short scenes across ephemeral GitHub runners."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys


def snapshot(channel, root, temp, restore):
    tiny = channel == "tiny_genius"
    base = root / ("tinygenius" if tiny else "zinker")
    state = base / "data" / ("episodes_status.json" if tiny else "stickman_episodes.json")
    cache = temp / "short-scenes"
    previous = temp / "previous-scenes"
    if restore and cache.exists():
        cache.rename(previous)
    changed = False
    for ep in json.loads(state.read_text(encoding="utf8"))["episodes"]:
        if ep.get("status") != "pending" or not ep.get("creator"):
            continue
        eid = int(ep["episode_id"])
        work = (base / "episodes" / f"ep_{eid}" / "scenes" if tiny
                else base / "cache" / f"ep_{eid:02d}")
        old = previous / str(eid)
        source, dest = (old, work) if restore else (work, cache / str(eid))
        for path in source.glob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            if path.name != "manifest.json" and path.suffix not in (".png", ".mp4"):
                continue
            target = dest / path.name
            if restore and target.exists():
                continue
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            if not restore and not changed:
                prior = old / path.name
                changed = not prior.exists() or fingerprint(prior) != fingerprint(path)
    return changed


def fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


if __name__ == "__main__":
    changed = snapshot(os.environ["AI_CHANNEL"], Path.cwd(), Path(os.environ["RUNNER_TEMP"]),
                       sys.argv[1] == "restore")
    if changed:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("changed=true", file=output)
