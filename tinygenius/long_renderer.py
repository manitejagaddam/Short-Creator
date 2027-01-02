"""Single-scene 1080p streaming renderer with native Chromium text shaping."""
from functools import lru_cache
import subprocess
from pathlib import Path

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

from core.monitoring.stages import episode_stage
from core.shared.video_effects import draw_living_motion_overlays
from tinygenius.editorial_defaults import resolve_mascot_path
from tinygenius.long_video.captions import _card, phrases as phrases
from tinygenius.poster_generator import generate_long_thumbnail

FPS = 24


def _prepare_overlay(rgba):
    """Precompute the constant part of alpha blending once per card."""
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255
    return 1 - alpha, rgba[:, :, :3] * alpha


def _overlay(frame, rgba, x, y):
    inverse, color = rgba
    h, w = color.shape[:2]
    x = max(0, min(x - w//2, 1920-w))
    y = max(0, min(y - h//2, 1080-h))
    roi = frame[y:y+h, x:x+w]
    roi[:] = roi * inverse + color


def _frames(path, count):
    if path.suffix == ".mp4":
        cap = cv2.VideoCapture(str(path))
        try:
            fps = cap.get(cv2.CAP_PROP_FPS) or FPS
            last = -1
            for i in range(count):
                target = int(i*fps/FPS)
                while last < target:
                    ok, frame = cap.read()
                    if not ok:
                        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ok, frame = cap.read()
                    if not ok:
                        raise ValueError(f"Unreadable clip {path.name}")
                    last += 1
                yield cv2.resize(frame, (1920, 1080))
        finally:
            cap.release()
    else:
        still = cv2.imread(str(path))
        if still is None:
            raise ValueError(f"Unreadable art {path.name}")
        h, w = still.shape[:2]
        # One subpixel transform per frame avoids stepwise jumps from integer crops.
        cover = max(1920 / w, 1080 / h)
        for i in range(count):
            p = i / max(count - 1, 1)
            ease = p * p * (3 - 2 * p)
            scale = cover * (1 + .045 * ease)
            transform = np.array([[scale, 0, 960 - w * scale / 2],
                                  [0, scale, 540 - h * scale / 2]], dtype=np.float32)
            yield cv2.warpAffine(still, transform, (1920, 1080), borderMode=cv2.BORDER_REPLICATE)


@episode_stage("long_render")
def render_long_episode(ep: dict, assets: dict[int, Path], audio: dict, output: Path, *, teaser=False):
    story = ep["story_override"]
    output.mkdir(parents=True, exist_ok=True)
    master = output / "deep_dive.mp4"
    thumb = output / "thumbnail.png"
    art = next(p for p in assets.values() if p.suffix == ".png")
    generate_long_thumbnail(ep, art, thumb)
    mascot = None
    if int(ep.get("long_series") or 0) >= 4 and ep.get("use_mascot", True) is not False:
        mascot_hint = ep.get("mascot_mood") or ep.get("series_key") or ep.get("series")
        mascot_path = resolve_mascot_path(str(mascot_hint) if mascot_hint else None)
        if mascot_path is None:
            print(f"::warning::long_mascot_missing series={ep.get('long_series')} key={ep.get('series_key')}")
        else:
            raw = cv2.imread(str(mascot_path), cv2.IMREAD_UNCHANGED)
            if raw is None or raw.ndim != 3 or raw.shape[2] != 4 or raw.shape[0] <= 0 or raw.shape[1] <= 0:
                print(f"::warning::long_mascot_unreadable path={mascot_path.name}")
            else:
                mascot = cv2.resize(raw, (round(240 * raw.shape[1] / raw.shape[0]), 240), interpolation=cv2.INTER_AREA)
                mascot = _prepare_overlay(mascot)
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt",
           "bgr24", "-s", "1920x1080", "-r", str(FPS), "-i", "-", "-i", audio["mixed_wav_path"],
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(master)]
    with sync_playwright() as pw, subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 600})
        page.set_content("""<style>body{margin:0}div{display:inline-block;white-space:pre;text-align:center;
            font: bold 58px/1.5 "Noto Sans Telugu",Gautami,"Nirmala UI",sans-serif;
            background:rgba(6,18,45,.9);border-radius:26px;padding:14px 34px}</style><div></div>""")
        @lru_cache(maxsize=4)
        def card(text, accent=False):
            return _prepare_overlay(_card(page, text, accent))

        prev = 0
        timing = audio["scenes_timing"]
        for sc, tm in zip(story["scenes"], timing, strict=True):
            sid, act = sc["id"], sc["act"]
            start = round(tm["start"]*FPS)
            count = round(tm["end"]*FPS) - start
            text = sc["subtitle_tenglish"] if ep.get("subtitle_style") == "tenglish" else sc["narration"]
            cards = [card(p) for p in phrases(text)]
            chapter = card(f"0{act}   {story['chapters'][act-1]}", True) if act != prev else None
            prev = act
            quiz = sid == story["quiz_scene_id"]
            summary = sid == len(story["scenes"])
            special = None
            if quiz or summary:
                label = story["quiz"] if quiz else "CHEAT SHEET\n" + "\n".join(story["cheat_sheet"])
                special = card(label, True)
            speech_frames = max(1, round(tm.get("speech_end", tm["end"])*FPS) - start)
            for i, frame in enumerate(_frames(assets[sid], count)):
                age = i/FPS
                frame = draw_living_motion_overlays(frame, (start+i)/FPS, scene_id=sid,
                    scene_age=age, series_key=ep["series_key"])
                if mascot is not None:
                    _overlay(frame, mascot, 1580, 750)
                if chapter is not None and age < 3:
                    _overlay(frame, chapter, 960, 150)
                if summary or (quiz and i >= speech_frames):
                    _overlay(frame, special, 960, 455)
                if i < speech_frames:
                    _overlay(frame, cards[i*len(cards)//speech_frames], 960, 930)
                proc.stdin.write(np.ascontiguousarray(frame))
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("Long master encoding failed")
        browser.close()
    if teaser:
        end = max((t["end"] for t in timing if t["end"] < 89), default=60)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(master), "-t", str(end),
            "-filter_complex", "split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,boxblur=24[bg];[b]scale=1080:-2[fg];[bg][fg]overlay=0:(H-h)/2",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(output/"teaser.mp4")], check=True)
    return master, thumb
