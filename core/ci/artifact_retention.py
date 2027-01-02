"""Keep short-lived CI copies only for videos without a publish receipt."""
from __future__ import annotations

from collections.abc import Iterator
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

def _load_channel_dirs() -> dict[str, str]:
    if not __package__:
        repo_root = str(Path(__file__).resolve().parents[2])
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
    from core.config import ChannelRegistry, REPO_ROOT

    return {
        cfg.slug: cfg.paths.root.relative_to(REPO_ROOT).as_posix()
        for cfg in ChannelRegistry.load_all()
    }


CHANNEL_DIRS: dict[str, str] = _load_channel_dirs()


def fingerprint(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def receipt_file() -> Path | None:
    tmp = os.environ.get("RUNNER_TEMP")
    run = os.environ.get("GITHUB_RUN_ID")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT")
    if os.environ.get("GITHUB_ACTIONS") != "true" or not tmp or not run or not attempt:
        return None
    if not run.isdecimal() or not attempt.isdecimal():
        return None
    return Path(tmp) / f"shorts-published-{run}-{attempt}.jsonl"


def record_published_video(video: Path) -> None:
    """Exclude exact bytes already delivered or retained on Cloudinary from redundant recovery."""
    receipt = receipt_file()
    if receipt is None or not video.is_file():
        return
    entry = [str(video.resolve()), fingerprint(video)]
    with receipt.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry) + "\n")


def unpublished_videos(root: Path, receipt: Path | None) -> Iterator[Path]:
    confirmed: set[tuple[str, str]] = set()
    if receipt is not None and receipt.is_file():
        for line in receipt.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
                if not isinstance(entry, list) or len(entry) != 2:
                    continue
                path, digest = entry
            except (ValueError, TypeError):
                continue
            if isinstance(path, str) and isinstance(digest, str):
                confirmed.add((path, digest))
    confirmed_paths = {path for path, _ in confirmed}
    root = root.resolve()
    for video in sorted(root.rglob("*.mp4")):
        if video.is_symlink() or not video.is_file():
            continue
        resolved = video.resolve()
        if not resolved.is_relative_to(root):
            continue
        key = str(resolved)
        if key in confirmed_paths and (key, fingerprint(video)) in confirmed:
            continue
        yield video


def stage_fallback_videos(root: Path, destination: Path, receipt: Path | None) -> int:
    root = root.resolve()
    count = 0
    for video in unpublished_videos(root, receipt):
        target = destination / video.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(video, target)
        except OSError:
            shutil.copy2(video, target)
        count += 1
    return count


def main() -> None:
    channel = CHANNEL_DIRS[sys.argv[1]]
    destination = Path(os.environ["RUNNER_TEMP"]) / "shorts-fallback-video"
    root = Path(channel) / "output"
    count = stage_fallback_videos(root, destination, receipt_file())
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as outputs:
            print(f"count={count}", file=outputs)
    print(f"Staged {count} video(s) without a confirmed publish receipt.")


if __name__ == "__main__":
    main()
