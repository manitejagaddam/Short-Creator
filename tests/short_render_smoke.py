"""Exercise both Short compositors with local synthetic inputs."""

import os

if os.name != 'nt':
    import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

from long_render_smoke import check


def smoke(root, channel):
    start = time.monotonic()
    duration = 3
    scenes, paths, timing = [], [], []
    for i in range(duration):
        sid = i + 1
        path = root / f"scene_{sid}.png"
        image = np.full((960, 540, 3), (60, 70, 100), dtype=np.uint8)
        cv2.circle(image, (250, 420), 90 + i * 15, (200, 210, 230), -1)
        assert cv2.imwrite(str(path), image)
        scenes.append(dict(id=sid, title="Moon", dialogue="A bright moon!"))
        timing.append(dict(id=sid, start=i, end=sid, duration=1, speech_end=sid - 0.1))
        paths.append(path)
    wav = root / "audio.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-ac",
            "2",
            str(wav),
        ],
        check=True,
    )
    video = root / "short.mp4"
    ep = {
        "episode_id": 1,
        "title": "Moon",
        "guess_prompt": "Can you guess?",
        "cheat_sheet": {"title": "Moon", "bullets": ["Look up", "Find the moon"]},
    }
    if channel == "tiny":
        from tinygenius.rendering.shorts import render_short

        render_short(
            ep=ep,
            scenes_dir=root,
            timeline_scenes=timing,
            sub_cards=[],
            total_dur=duration,
            work_dir=root,
            norm_wav=wav,
            out_mp4=video,
        )
    else:
        from zinker.cinema_renderer import render_v2_cinema_episode

        audio = {
            "mixed_wav_path": str(wav),
            "total_duration": duration,
            "scenes_timing": timing,
        }
        render_v2_cinema_episode(ep, {"scenes": scenes}, paths, audio, video)
    check(video, (1080, 1920), duration + 0.2)
    if os.name == "nt":
        print(f"{channel} elapsed={time.monotonic() - start:.2f}s bytes={video.stat().st_size}")
        return
    stats = resource.getrusage(resource.RUSAGE_SELF)
    print(
        f"{channel} elapsed={time.monotonic() - start:.2f}s cpu={stats.ru_utime + stats.ru_stime:.2f}s peak_rss={stats.ru_maxrss}KiB bytes={video.stat().st_size}"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        smoke(Path(tmp), sys.argv[1])
