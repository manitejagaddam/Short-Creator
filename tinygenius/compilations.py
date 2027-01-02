"""Build YouTube editions from the published Shorts, with no generation calls."""

import json
import subprocess
import tempfile

from core.publishing.hashtags import tagged_title
from core.shared.youtube_core import clip_description
from pathlib import Path
from urllib.parse import urlsplit

import requests

from core import long_helpers as lh
from core.pipeline.upload_guard import guarded
from core.quota.youtube import COST_TABLE, READ_MARGIN_UNITS
from core.shared.util import atomic_write_json
from tinygenius.devotional_series import chapter
from tinygenius.story_library import morning, playlist

COST = COST_TABLE["upload"] + READ_MARGIN_UNITS + COST_TABLE["list"]


def editions(episodes):
    groups = {}
    for ep in episodes:
        item = chapter(ep)
        if not item or morning(ep) or not ep.get("youtube_url"):
            continue
        group = groups.setdefault(item["arc"], {})
        pos = item["position"]
        if pos in group:
            raise ValueError("Duplicate published chapter")
        group[pos] = ep
    for arc, group in groups.items():
        if len(group) < 7:
            continue
        info = chapter(next(iter(group.values())))
        length = info["length"]
        if length not in (7, 14, 21) or any(
            chapter(e)["length"] != length for e in group.values()
        ):
            raise ValueError("Inconsistent devotional arc length")
        label = {"krishna-leela": "Krishna Leela", "rama-1": "Ramayana"}.get(
            arc, f"{info['deity']} Stories {arc.split('-')[-1]}"
        )
        plans = []
        if length > 7:
            for n in range(1, length // 7 + 1):
                first = (n - 1) * 7 + 1
                if first not in group:
                    break
                opening = group[first]["topic_reference"]["title"]
                plans.append(
                    (f"part{n}", first, n * 7, f"{label} Part {n} | {opening}"[:95])
                )
        plans.append(("complete", 1, length, f"{label} | Complete Story in Telugu"))
        for name, start, end, title in plans:
            if not all(i in group for i in range(start, end + 1)):
                break
            sources = [group[i] for i in range(start, end + 1)]
            if len({s["youtube_url"] for s in sources}) != len(sources):
                raise ValueError("Each chapter needs a distinct YouTube receipt")
            yield f"{arc}-{name}", title, sources


def fetch_clip(ep, path, store):
    url = ep.get("series_cloudinary_url") or ep.get("storage_video_url") or ""
    # Older episodes can have an authenticated original without a public relay.
    if not url and chapter(ep) and ep.get("cloudinary_original"):
        from core.shared.private_media import download

        ref = ep["cloudinary_original"]
        if ref.get("resource_type") != "video" or ref.get("format") != "mp4":
            raise ValueError("Invalid chapter original")
        path.write_bytes(download("tiny_genius", ref))
        return
    parsed = urlsplit(url)
    headers = {}
    if parsed.scheme != "https":
        raise ValueError(f"Missing retained video for chapter {chapter(ep)['index']}")
    if parsed.hostname != "res.cloudinary.com":
        from core.shared.supabase_rest import auth_headers

        if (
            not store.can_write()
            or parsed.netloc != urlsplit(store.supabase_config.url).netloc
        ):
            raise ValueError("Unexpected video storage origin")
        headers, _ = auth_headers(store.supabase_config)
    with requests.get(
        url, headers=headers, stream=True, timeout=90, allow_redirects=False
    ) as response:
        if response.status_code != 200:
            raise RuntimeError(
                f"Chapter {chapter(ep)['index']} unavailable, HTTP {response.status_code}"
            )
        with path.open("wb") as out:
            for chunk in response.iter_content(1024 * 256):
                out.write(chunk)


def normalize(src, dest, backdrop=None):
    # Preserve the complete vertical frame and its burned-in subtitles.
    layout = (
        "[0:v]split=2[background][foreground];"
        "[background]scale=480:270:force_original_aspect_ratio=increase,crop=480:270,"
        "gblur=sigma=14,eq=brightness=-0.25,scale=1920:1080[bg];"
        "[foreground]scale=-2:1080[fg];"
        "[bg][fg]overlay=(W-w)/2:0,setsar=1,fps=30,format=yuv420p[out]"
    )
    inputs = []
    if backdrop:
        inputs = ["-i", str(backdrop)]
        layout = (
            "[1:v]scale=1920:1080,eq=brightness=-0.15[bg];"
            "[0:v]split=2[base][front];[base]scale=1920:1080,setsar=1[canvas];"
            "[canvas][bg]overlay=0:0[wide];"
            "[front]scale=-2:1080[fg];"
            "[wide][fg]overlay=(W-w)/2:0,setsar=1,fps=30,format=yuv420p[out]"
        )
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            *inputs,
            "-filter_complex",
            layout,
            "-map",
            "[out]",
            "-map",
            "0:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-maxrate",
            "3500k",
            "-bufsize",
            "4000k",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-b:a",
            "160k",
            str(dest),
        ],
        check=True,
    )
    return float(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(dest),
            ]
        )
    )


def assemble(parts, dest):
    listing = dest.with_suffix(".txt")
    listing.write_text(
        "".join(f"file '{part.name}'\n" for part in parts), encoding="utf8"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            str(listing),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(dest),
        ],
        check=True,
    )


def publish_ready(runner, folder):
    episodes = runner.load_episodes()["episodes"]
    path = runner.cfg.paths.data_dir / "compilations.json"
    state = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}

    def save():
        atomic_write_json(path, state)

    clips = {}
    for key, title, sources in editions(episodes):
        if state.get(key, {}).get("youtube_url"):
            continue
        if not runner.cfg.has_target("yt") or not lh.regular_shorts_complete(
            runner, episodes
        ):
            print("Compilation deferred for daily Shorts")
            return
        # Keep one normal long upload in reserve even when it was deferred.
        if not runner.quota.can_upload() or not runner.quota.can_spend(
            COST, reserve=COST + COST_TABLE["thumbnail"]
        ):
            print("Compilation deferred for regular long video quota")
            return
        entry = state.setdefault(
            key, dict(episode_id="compilation-" + key, title=title)
        )
        parts, lines, duration = [], [], 0.0
        for ep in sources:
            idx = chapter(ep)["index"]
            if idx not in clips:
                src, part = folder / f"src{idx}.mp4", folder / f"part{idx}.mp4"
                fetch_clip(ep, src, runner.store)
                clips[idx] = (part, normalize(src, part))
            part, seconds = clips[idx]
            parts.append(part)
            minutes, sec = divmod(int(duration), 60)
            lines.append(f"{minutes:02d}:{sec:02d} {ep['title']}")
            duration += seconds
        master = folder / f"{key}.mp4"
        assemble(parts, master)
        ok, reason = lh.verify_16x9_video(
            master,
            duration_range=(duration - 2, duration + 2),
            allowed_resolutions=((1920, 1080),),
        )
        if not ok:
            raise ValueError(reason)
        entry.update(
            source_ids=[e["episode_id"] for e in sources],
            duration_sec=duration,
            dedicated_playlist=playlist(chapter(sources[0]), compiled=True),
        )
        receipt = guarded(
            runner, entry, "youtube", save, runner.yt.upload_long_video, long=True
        )(
            video_path=master,
            title=tagged_title(title, "#TeluguDevotional"),
            description=clip_description(title + "\n\n" + "\n".join(lines),
                suffix="#TinyGeniusTelugu #TeluguDevotional #TeluguStories #BhaktiStories #IndianMythology #TeluguKids #TeluguVideos #DevotionalStories"),
            tags=["Telugu stories", chapter(sources[0])["deity"]],
            made_for_kids=runner.cfg.made_for_kids,
            auto_comment=False,
            hashtag_suffix="",
        )
        entry.update(
            youtube_url=receipt.get("url")
            or "https://www.youtube.com/watch?v=" + receipt["video_id"],
            uploaded_at=runner.now().isoformat(),
        )
        save()
        print("Published", key, entry["youtube_url"])


def main():
    from tinygenius.daily_runner import get_tg_runner

    runner = get_tg_runner()
    try:
        with tempfile.TemporaryDirectory() as folder:
            from tinygenius.weekly import run_library, sync_playlists

            try:
                run_library(runner, Path(folder))
            finally:
                try:
                    publish_ready(runner, Path(folder))
                finally:
                    sync_playlists(runner)
    finally:
        runner.close()


if __name__ == "__main__":
    main()
