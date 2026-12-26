"""Offline image sampling, overlays and final FFmpeg encode for Tiny Genius."""

import json
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from core.shared.stage_timing import timed
from core.shared.short_frames import FrameWriter, TransitionPreview, short_encoder, PreparedOverlay
from core.shared.media_qa import ease_in_out
from tinygenius.content_brain import (
    EXPLAINER_SERIES_KEYS,
    parse_strict_bool,
    resolve_series_key,
)
from tinygenius.render_video import (
    CHEAT_SHEET_SAFE_BOX,
    FPS,
    GUESS_PROMPT_SAFE_BOX,
    OUT_H,
    OUT_W,
    TRANSITION_SEC,
    SparkleField,
    apply_opening_hook_burst,
    draw_living_motion_overlays,
    load_mascot,
    resize_mascot,
    mascot_position,
    load_watermark,
    overlay_rgba_card,
    overlay_subtitle,
    render_cheat_sheet_card_rgba,
    render_guess_prompt_rgba,
    sample_ken_burns,
)


def _load_broll_frames(broll_mp4: Path, max_frames: int = 120) -> list[np.ndarray]:
    """Load vertical 1080x1920 NASA/Pexels B-roll frames with baked bottom caption readability scrim."""
    if not broll_mp4.is_file() or broll_mp4.stat().st_size < 20_000:
        return []
    cap = cv2.VideoCapture(str(broll_mp4))
    frames: list[np.ndarray] = []
    scrim = np.linspace(0.0, 0.78, 720, dtype=np.float32)[:, None, None]
    try:
        while len(frames) < max_frames:
            ok, f = cap.read()
            if not ok or f is None:
                break
            if f.shape[1] != OUT_W or f.shape[0] != OUT_H:
                f = cv2.resize(f, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)
            f[-720:] = (f[-720:].astype(np.float32) * (1.0 - scrim)).astype(np.uint8)
            frames.append(f)
    finally:
        cap.release()
    return frames


def _load_scene_visual_tracks(
    scenes_dir: Path, scenes: list[dict[str, Any]]
) -> dict[int, list[np.ndarray]]:
    """Load real video B-roll (NASA/Pexels) or animated keyframe sequences across 7-12 scenes, else still PNG."""
    out: dict[int, list[np.ndarray]] = {}
    for idx, sc in enumerate(scenes, start=1):
        sid = int(sc.get("id") or idx)
        broll_frames = _load_broll_frames(scenes_dir / f"scene_{sid}_broll.mp4")
        if len(broll_frames) >= 12:
            out[sid] = broll_frames
            continue
        kfs = sorted(scenes_dir.glob(f"scene_{sid}_f*.jpg"))
        if kfs:
            loaded = [cv2.imread(str(p), cv2.IMREAD_COLOR) for p in kfs]
            loaded = [im for im in loaded if im is not None]
            if loaded:
                out[sid] = loaded
                continue
        still = cv2.imread(str(scenes_dir / f"scene_{sid}.png"), cv2.IMREAD_COLOR)
        if still is None:
            raise FileNotFoundError(f"Missing scene visual for scene_{sid}")
        out[sid] = [still]
    return out


def _sample_scene_frame(
    frames: list[np.ndarray], scene_id: int, progress: float
) -> np.ndarray:
    p = max(0.0, min(1.0, progress))
    if len(frames) <= 1:
        kb_id = ((max(1, int(scene_id)) - 1) % 7) + 1
        return sample_ken_burns(frames[0], kb_id, p)
    pos = p * (len(frames) - 1)
    i0 = int(pos)
    i1 = min(len(frames) - 1, i0 + 1)
    frac = pos - i0
    if i0 == i1 or frac < 0.01:
        base = frames[i0]
    else:
        base = cv2.addWeighted(frames[i0], 1.0 - frac, frames[i1], frac, 0)
    if base.shape[1] != OUT_W or base.shape[0] != OUT_H:
        return cv2.resize(base, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)
    return base.copy()


@timed("render")
def render_short(
    *,
    ep,
    scenes_dir,
    timeline_scenes,
    sub_cards,
    total_dur,
    work_dir,
    norm_wav,
    out_mp4,
):
    # One 120-frame B-roll track can occupy 712 MiB. Evict the previous scene
    # before loading the next transition so at most two tracks are resident.
    tracks = {}

    def track(sid):
        if sid not in tracks:
            tracks.update(_load_scene_visual_tracks(scenes_dir, [{"id": sid}]))
        return tracks[sid]

    guess_prompt_text = ep["guess_prompt"]
    cheat_sheet_data = ep["cheat_sheet"]
    sparkles = SparkleField()
    watermark = load_watermark()
    logo = PreparedOverlay(watermark, bgra=True, opacity=0.88) if watermark is not None else None
    last_card = caption = None
    skey = resolve_series_key(ep)
    mascot_enabled = (skey in EXPLAINER_SERIES_KEYS) and parse_strict_bool(
        ep.get("use_mascot"), default=False
    )
    mascot_bgra = load_mascot({**ep, "series_key": skey}) if mascot_enabled else None
    resized = resize_mascot(mascot_bgra) if mascot_bgra is not None else None
    mascot = PreparedOverlay(resized, bgra=True) if resized is not None else None
    guess_card = render_guess_prompt_rgba(guess_prompt_text, width=820)
    cheat_card = render_cheat_sheet_card_rgba(cheat_sheet_data, width=820)
    guess_tile = PreparedOverlay(guess_card) if guess_card is not None else None
    cheat_tile = PreparedOverlay(cheat_card)
    gp_x = GUESS_PROMPT_SAFE_BOX[0] + max(
        0,
        (GUESS_PROMPT_SAFE_BOX[2] - GUESS_PROMPT_SAFE_BOX[0] - guess_card.shape[1])
        // 2,
    )
    gp_y = GUESS_PROMPT_SAFE_BOX[1] + max(
        0,
        (GUESS_PROMPT_SAFE_BOX[3] - GUESS_PROMPT_SAFE_BOX[1] - guess_card.shape[0])
        // 2,
    )
    cs_x = CHEAT_SHEET_SAFE_BOX[0] + max(
        0,
        (CHEAT_SHEET_SAFE_BOX[2] - CHEAT_SHEET_SAFE_BOX[0] - cheat_card.shape[1]) // 2,
    )
    cs_y = CHEAT_SHEET_SAFE_BOX[1] + max(
        0,
        (CHEAT_SHEET_SAFE_BOX[3] - CHEAT_SHEET_SAFE_BOX[1] - cheat_card.shape[0]) // 2,
    )
    guess_idx = min(4, max(0, len(timeline_scenes) - 2))
    gp_sc = timeline_scenes[guess_idx]
    gp_start = float(gp_sc["start"])
    gp_end = min(float(gp_sc["end"]), max(gp_start + 0.4, total_dur - 1.6))
    gp_fade = min(0.15, max(0.05, (gp_end - gp_start) * 0.35))
    cs_start = max(0.0, total_dur - 1.5)
    cs_fade_in = 0.18
    total_frames = int(round(total_dur * FPS))
    ffmpeg_log = work_dir / "ffmpeg.log"

    preview = TransitionPreview()
    cmd = short_encoder(OUT_W, OUT_H, FPS, norm_wav, out_mp4)

    with (
        open(ffmpeg_log, "w", encoding="utf-8") as log_f,
        subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f
        ) as proc,
    ):
        assert proc.stdin is not None
        writer = FrameWriter(proc.stdin)
        previous = None
        cur_idx = 0
        for f_idx in range(total_frames):
            t = f_idx / FPS
            while cur_idx + 1 < len(timeline_scenes) and t >= timeline_scenes[cur_idx]["end"]:
                cur_idx += 1
            sc = timeline_scenes[cur_idx]
            if cur_idx != previous:
                tracks = {sc["id"]: tracks[sc["id"]]} if sc["id"] in tracks else {}
                previous = cur_idx
            frame = _sample_scene_frame(
                track(sc["id"]),
                sc["id"],
                (t - sc["start"]) / max(0.001, sc["duration"]),
            )
            if cur_idx < len(timeline_scenes) - 1:
                time_to_end = sc["end"] - t
                if 0.0 <= time_to_end < TRANSITION_SEC:
                    nxt = timeline_scenes[cur_idx + 1]
                    progress = max(0.0, (t - nxt["start"]) / max(0.001, nxt["duration"]))
                    nxt_frame = preview.sample(
                        cur_idx + 1, progress, _sample_scene_frame, track(nxt["id"]), nxt["id"], progress
                    )
                    frame = cv2.addWeighted(
                        nxt_frame,
                        1.0 - (time_to_end / TRANSITION_SEC),
                        frame,
                        time_to_end / TRANSITION_SEC,
                        0,
                    )
            frame = apply_opening_hook_burst(frame, t, burst_sec=0.30)
            frame = draw_living_motion_overlays(
                frame,
                t,
                scene_id=int(sc["id"]),
                scene_age=max(0.0, t - sc["start"]),
                series_key=str(ep.get("series_key") or ep.get("series") or ""),
                style="tiny_genius", in_place=True,
            )
            sparkles.draw(frame, t)
            if logo is not None:
                logo.draw(frame, 48, 72)
            if mascot is not None:
                mascot.draw(frame, *mascot_position(resized, t))
            if gp_start <= t <= gp_end:
                gp_in = (t - gp_start) / gp_fade
                gp_out = (gp_end - t) / gp_fade
                gp_alpha = ease_in_out(min(1.0, gp_in, gp_out))
                if gp_alpha == 1.0 and guess_tile is not None:
                    guess_tile.draw(frame, gp_x, gp_y)
                else:
                    overlay_rgba_card(frame, guess_card, gp_x, gp_y, opacity=gp_alpha)
            if t >= cs_start:
                cs_alpha = ease_in_out(min(1.0, (t - cs_start) / cs_fade_in))
                if cs_alpha == 1.0 and cheat_tile is not None:
                    cheat_tile.draw(frame, cs_x, cs_y)
                else:
                    overlay_rgba_card(frame, cheat_card, cs_x, cs_y, opacity=cs_alpha)
            for s_start, s_end, card in sub_cards:
                if s_start <= t <= s_end:
                    if t - s_start < 0.11:
                        overlay_subtitle(frame, card, t - s_start)
                    else:
                        if last_card is not card:
                            last_card, caption = card, PreparedOverlay(card)
                        caption.draw(frame, (OUT_W - card.shape[1]) // 2, 1325 - card.shape[0] // 2)
                    break
            writer.write(frame)
        with timed("encoder_wait", prior=writer.seconds):
            proc.stdin.close()
            ret = proc.wait()
    if ret != 0:
        raise RuntimeError(
            f"FFmpeg failed ({ret}): {ffmpeg_log.read_text(encoding='utf-8', errors='replace')[:500]}"
        )

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration,size:stream=codec_type,width,height",
            "-of",
            "json",
            str(out_mp4),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    p_info = json.loads(probe.stdout)
    return p_info
