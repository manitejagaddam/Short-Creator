"""Run with PYTHONPATH=. python tests/long_render_smoke.py [tiny|zinker] in a clean offline environment."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np


def check(path, size, limit):
    probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
        "-show_format", "-of", "json", str(path)]))
    v, a = probe["streams"][:2]
    duration = float(probe["format"]["duration"])
    assert (v["width"], v["height"]) == size and v["codec_name"] == "h264" and a["codec_name"] == "aac"
    assert 0 < duration < limit
    print(path.name, size, duration, "H.264 AAC")


def smoke(root, tiny):
    n = 21 if tiny else 24
    frame = np.zeros((756, 1344, 3), dtype=np.uint8)
    frame[:] = (104, 42, 17)
    cv2.circle(frame, (840, 380), 190, (90, 170, 250), -1)
    paths, scenes, timing = {}, [], []
    for i in range(n):
        sid = i+1
        paths[sid] = root/f"scene_{sid:02}.png"
        cv2.imwrite(str(paths[sid]), frame)
        scenes.append(dict(id=sid, act=1+i*3//n, title="Moon",
            narration="చంద్రుడు మనకు ఎందుకు కనిపిస్తాడు?" if tiny else "What a surprise!",
            subtitle_tenglish="Chandrudu manaku enduku kanipistadu?", dialogue="What a surprise!"))
        timing.append(dict(id=sid, start=i*.5, end=sid*.5, speech_end=sid*.5-(.25 if sid==11 else 0)))
    wav = root/"sound.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={n*.5}",
                    "-ac", "2", str(wav)], check=True)
    audio = dict(mixed_wav_path=str(wav), total_duration=n*.5, scenes_timing=timing)
    ep = dict(episode_id=1, title="చంద్రుడి రహస్యం" if tiny else "Surprise Exam")
    story = dict(scenes=scenes, chapters=["The Moon", "Light", "Recap"], quiz_scene_id=11,
                 quiz="Moonlight?", cheat_sheet=["Reflects light", "Orbits Earth"])
    if tiny:
        from tinygenius.long_renderer import render_long_episode
        from tinygenius.long_episode import series_fields
        ep.update(series_fields(3), story_override=story, media_attributions=[dict(source="NASA")])
        clip = root/"nasa.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=640x360:rate=18:duration=1", str(clip)], check=True)
        paths[4] = paths[14] = clip
        master, thumb = render_long_episode(ep, paths, audio, root, teaser=True)
        assert cv2.imread(str(thumb)).shape[:2] == (720, 1280)
        check(master, (1920, 1080), 11)
        check(root/"teaser.mp4", (1080, 1920), 90)
        cap = cv2.VideoCapture(str(master))
        ok, sample = cap.read()
        cap.release()
        assert ok and np.count_nonzero(sample[880:990].min(axis=2) > 230) > 100
        # Verify long_series >= 4 renders cleanly WITH the real transparent mascot overlay.
        ep4 = dict(ep)
        ep4.update(series_fields(4), story_override=story, media_attributions=[dict(source="NASA")])
        assert ep4["use_mascot"] is True
        master4, _ = render_long_episode(ep4, paths, audio, root / "series4", teaser=False)
        check(master4, (1920, 1080), 11)
        cap4 = cv2.VideoCapture(str(master4))
        ok4, sample4 = cap4.read()
        cap4.release()
        assert ok4 and np.mean(np.abs(sample4[630:870, 1460:1700].astype(np.float32) - sample[630:870, 1460:1700].astype(np.float32))) > 1.0
        if len(sys.argv) > 2:
            cv2.imwrite(sys.argv[2], cv2.resize(sample, (960,540)))
    else:
        from zinker.long_renderer import render_long_dual_aspect
        render_long_dual_aspect(ep=ep, story=story, audio_info=audio, scene_images=list(paths.values()),
            out_16x9_mp4=root/"z.mp4", out_9x16_mp4=root/"zr.mp4", thumb_png=root/"z.png",
            cutdown_scene_ids=[1,2,3,23,24])
        check(root/"z.mp4", (1920, 1080), 13)
        check(root/"zr.mp4", (1080, 1920), 175)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        smoke(Path(tmp), sys.argv[1] == "tiny")
