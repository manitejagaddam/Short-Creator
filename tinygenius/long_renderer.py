"""Single-scene 1080p streaming renderer with native Chromium text shaping."""
import math
import subprocess
from pathlib import Path

import cv2
import numpy as np
from playwright.sync_api import sync_playwright

from core.shared.video_effects import draw_living_motion_overlays
from tinygenius.poster_generator import _find_mascot_asset, generate_long_thumbnail

FPS = 24


def phrases(text):
    words = text.split()
    count = max(1, math.ceil(len(words) / 5))
    return [" ".join(words[i*len(words)//count:(i+1)*len(words)//count]) for i in range(count)]


def _card(page, text, accent=False):
    page.evaluate("""([text,accent]) => {
        const el = document.querySelector('div');
        el.textContent=text;
        el.style.color=accent?'#ffdf69':'white';
        for(let n=58;n>=24;n-=2){
          el.style.fontSize=n+'px';
          if(el.offsetWidth<=1500 && el.offsetHeight<390) break;
        }
    }""", [text, accent])
    data = page.locator("div").screenshot(omit_background=True, animations="disabled")
    return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)


def _overlay(frame, rgba, x, y):
    h, w = rgba.shape[:2]
    x = max(0, min(x - w//2, 1920-w))
    y = max(0, min(y - h//2, 1080-h))
    roi = frame[y:y+h, x:x+w]
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255
    roi[:] = roi * (1-alpha) + rgba[:, :, :3] * alpha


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
        for i in range(count):
            z = .035 * i / max(count-1, 1)
            dx, dy = int(w*z), int(h*z)
            yield cv2.resize(still[dy:h-dy, dx:w-dx], (1920, 1080))


def render_long_episode(ep: dict, assets: dict[int, Path], audio: dict, output: Path, *, teaser=False):
    story = ep["story_override"]
    output.mkdir(parents=True, exist_ok=True)
    master = output / "deep_dive.mp4"
    thumb = output / "thumbnail.png"
    art = next(p for p in assets.values() if p.suffix == ".png")
    generate_long_thumbnail(ep, art, thumb)
    mascot = None
    if ep["long_series"] >= 4:
        raw = cv2.imread(str(_find_mascot_asset(ep)), cv2.IMREAD_UNCHANGED)
        if raw is None or raw.shape[-1] != 4:
            raise ValueError("Missing transparent mascot")
        mascot = cv2.resize(raw, (round(240*raw.shape[1]/raw.shape[0]), 240), interpolation=cv2.INTER_AREA)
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
        prev = 0
        timing = audio["scenes_timing"]
        for sc, tm in zip(story["scenes"], timing, strict=True):
            sid, act = sc["id"], sc["act"]
            start = round(tm["start"]*FPS)
            count = round(tm["end"]*FPS) - start
            text = sc["subtitle_tenglish"] if ep.get("subtitle_style") == "tenglish" else sc["narration"]
            cards = [_card(page, p) for p in phrases(text)]
            chapter = _card(page, f"0{act}   {story['chapters'][act-1]}", True) if act != prev else None
            prev = act
            quiz = sid == story["quiz_scene_id"]
            summary = sid == len(story["scenes"])
            special = None
            if quiz or summary:
                label = story["quiz"] if quiz else "CHEAT SHEET\n" + "\n".join(story["cheat_sheet"])
                special = _card(page, label, True)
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
                proc.stdin.write(frame.tobytes())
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
