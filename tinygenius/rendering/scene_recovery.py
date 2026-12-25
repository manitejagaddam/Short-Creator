"""Recover a small gap on retry using a detail shot from this episode only."""

import re

import cv2


def subjects(scene):
    words = re.findall(r"[a-z]{3,}", (scene.get("image_prompt") or scene.get("visual_prompt") or "").lower())
    return set(words).difference(
        "the and for from this that with above below near over into through under thin "
        "bright scene image background foreground illustration shows large small "
        "colorful animated style shot angle wide close cinematic vertical".split()
    )


def recover_details(scenes, failed, sources, directory, readable):
    if not failed or len(failed) * 4 > len(scenes):
        return {}
    originals = {int(s["id"]): subjects(s) for s in scenes if int(s["id"]) in sources}
    recovered = {}
    for scene in scenes:
        sid = int(scene["id"])
        if sid not in failed:
            continue
        words = subjects(scene)
        choices = [(len(words & tags), -abs(sid - other), other)
                   for other, tags in originals.items() if other not in recovered.values()]
        if not choices:
            continue
        score, _, donor = max(choices)
        if score < 3:
            continue
        frame = cv2.imread(str(directory / f"scene_{donor}.png"))
        if frame is None:
            continue
        h, w = frame.shape[:2]
        x, y = max(1, w // 10), max(1, h // 10)
        crop = cv2.resize(frame[y:h-y, x:w-x], (w, h), interpolation=cv2.INTER_CUBIC)
        dest = directory / f"scene_{sid}.png"
        if cv2.imwrite(str(dest), crop) and readable(dest):
            recovered[sid] = donor
    return recovered
