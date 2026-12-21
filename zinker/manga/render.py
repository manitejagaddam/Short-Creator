"""Render original portrait panels one scene at a time with timed type and a procedural score."""

import math
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 720, 1280, 24
INK = (35, 23, 16)
GOLD = (42, 198, 255)


def duration(path):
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
                str(path),
            ]
        )
    )


def score(path, seconds, starts):
    sr = 44100
    x = np.zeros(int(sr * seconds))
    rng = np.random.default_rng(51)

    def hit(start, freq, amp, decay):
        i = int(start * sr)
        tail = x[i : i + sr]
        t = np.arange(len(tail)) / sr
        osc = (
            np.sin(2 * np.pi * freq * t) + 0.32 * np.sin(4 * np.pi * freq * t)
            if freq
            else rng.normal(size=len(t))
        )
        tail += amp * osc * np.exp(-decay * t)

    for beat in range(int(seconds * 4)):
        t = beat * 0.25
        if starts[-1] - 1.2 < t < starts[-1] + 0.25:
            continue
        chord = (
            [146.83, 220, 293.66, 349.23],
            [130.81, 196, 261.63, 329.63],
            [116.54, 174.61, 233.08, 293.66],
            [110, 164.81, 220, 277.18],
        )[beat // 8 % 4]
        note = [0, None, 2, 3, None, 1, 2, None][beat % 8]
        if note is not None:
            hit(
                t,
                chord[note] * (2 if beat % 16 == 3 else 1),
                0.072 if note == 0 else 0.039,
                10,
            )
        if beat % 4 == 2:
            hit(t, 0, 0.024, 42)
    for t in starts[1:]:
        hit(t, 80, 0.11, 16)
        hit(t + 0.02, 0, 0.06, 40)
    for j, f in enumerate([523, 659, 784, 1046]):
        hit(starts[-1] + j * 0.115, f, 0.06, 8)
    x[-sr:] *= np.linspace(1, 0, sr)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, sr, 0, "NONE", "NONE"))
        out.writeframes((x * 32767).astype("<i2").tobytes())


def label(text, size, accent=False):
    fontfile = next(
        (
            str(p)
            for p in (
                Path("C:/Windows/Fonts/arialbd.ttf"),
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            )
            if p.exists()
        ),
        "DejaVuSans.ttf",
    )
    while True:
        font = ImageFont.truetype(fontfile, size)
        width = math.ceil(font.getlength(text))
        if width <= 570:
            break
        size -= 1
    tile = Image.new(
        "RGB", (width + 44, size + 29), INK[::-1] if not accent else GOLD[::-1]
    )
    d = ImageDraw.Draw(tile)
    d.text(
        (tile.width // 2, tile.height // 2 - 1),
        text,
        font=font,
        anchor="mm",
        fill="white" if not accent else INK[::-1],
    )
    d.rectangle((0, 0, 6, tile.height), fill=GOLD[::-1] if not accent else INK[::-1])
    return cv2.cvtColor(np.array(tile), cv2.COLOR_RGB2BGR)


def place(frame, tile, x, y):
    frame[y : y + tile.shape[0], x : x + tile.shape[1]] = tile


def render(number, lines, panels, voice, starts, dest):
    secs = duration(voice) + 0.7
    if not (
        8 <= secs < 90
        and len(starts) == len(lines) == len(panels) == 8
        and starts[0] == 0
        and all(a < b for a, b in zip(starts, starts[1:] + [secs]))
    ):
        raise ValueError("Invalid episode timing")
    music = dest.with_suffix(".wav")
    score(music, secs, starts)
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        "720x1280",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        "-i",
        str(voice),
        "-i",
        str(music),
        "-filter_complex",
        "[1:a]highpass=f=80,equalizer=f=3200:t=q:w=1:g=3,volume=1.65[v];[v][2:a]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=9[a]",
        "-map",
        "0:v",
        "-map",
        "[a]",
        "-vf",
        "scale=1080:1920:flags=lanczos,setsar=1",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "19",
        "-maxrate",
        "950k",
        "-bufsize",
        "1800k",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(dest),
    ]
    badge = label(f"ZINKER   /   LAST BENCH    {number:02}", 20, True)
    old = None
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as enc:
        for i, (line, path, start, end) in enumerate(
            zip(lines, panels, starts, starts[1:] + [secs], strict=True)
        ):
            image = cv2.imread(str(path))
            ih, iw = image.shape[:2]
            words = line.split()
            count = math.ceil(len(words) / 4)
            captions = [
                label(
                    " ".join(
                        words[
                            round(j * len(words) / count) : round(
                                (j + 1) * len(words) / count
                            )
                        ]
                    ),
                    40,
                    i == 7 and j == count - 1,
                )
                for j in range(count)
            ]
            first, last = round(start * FPS), round(end * FPS)
            for k in range(last - first):
                p = k / (last - first)
                ease = 0.5 - 0.5 * math.cos(p * math.pi)
                zoom = (
                    1.02
                    + 0.105 * (ease if i % 2 == 0 else 1 - ease)
                    + (0.105 if p > 0.55 and i in (1, 3, 6, 7) else 0)
                )
                scale = max(W / iw, H / ih) * zoom
                w, h = round(W / scale), round(H / scale)
                x = round((iw - w) * (0.3 + 0.4 * ease))
                y = round((ih - h) * (0.25 + 0.55 * ease))
                frame = cv2.resize(
                    image[y : y + h, x : x + w], (W, H), interpolation=cv2.INTER_CUBIC
                )
                if old is not None and k < 10:
                    edge = int(810 * (1 - k / 10))
                    pts = np.array(
                        [[0, 0], [edge, 0], [edge - 90, H], [0, H]], np.int32
                    )
                    mask = np.zeros((H, W), np.uint8)
                    cv2.fillConvexPoly(mask, pts, 255)
                    cv2.copyTo(old, mask, frame)
                    cv2.line(frame, (edge, 0), (edge - 90, H), INK, 15)
                    cv2.line(frame, (edge, 0), (edge - 90, H), GOLD, 4)
                if i in (5, 6, 7) and 10 <= k < 20:
                    for a in np.linspace(0, math.tau, 36, endpoint=False):
                        dx, dy = math.cos(a) * W, math.sin(a) * H
                        r = 0.38 + 0.013 * (k - 10) + 0.04 * math.sin(14 * a)
                        cv2.line(
                            frame,
                            (int(W / 2 + dx), int(H / 2 + dy)),
                            (int(W / 2 + r * dx), int(H / 2 + r * dy)),
                            (252, 248, 224),
                            3,
                            cv2.LINE_AA,
                        )
                if k == last - first - 1:
                    old = frame.copy()
                place(frame, badge, 36, 95)
                cap = captions[min(int(p * count), count - 1)]
                place(frame, cap, (W - cap.shape[1]) // 2, 925)
                cv2.rectangle(
                    frame, (36, 154), (36 + int(295 * (i + p) / 8), 158), GOLD, -1
                )
                enc.stdin.write(frame.tobytes())
        enc.stdin.close()
        if enc.wait() != 0:
            raise RuntimeError("Manga encode failed")
    if abs(duration(dest) - secs) > 0.5:
        raise ValueError("Video duration mismatch")
