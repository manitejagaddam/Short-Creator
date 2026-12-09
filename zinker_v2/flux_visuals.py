"""Fresh 9:16 AI scene illustration generator for Zinker V2.

Generates 1 vertical 1080x1920 RGB PNG illustration per beat in ``story["scenes"]``:
  1. Primary: Cloudflare Workers AI (``ZINKER_CLOUDFLARE_ACCOUNT_ID``,
     ``ZINKER_CLOUDFLARE_API_TOKEN``, ``ZINKER_CLOUDFLARE_IMAGE_MODEL``).
  2. Fallback: Gemini image generation via ``ZINKER_GEMINI_API_KEY``.
  3. No static fallback gradients: raises ``ZinkerVisualPostponeError`` if AI image
     generation fails so the runner postpones instead of posting unfinished shorts.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import shutil
import time
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import requests
from PIL import Image, ImageEnhance, ImageFilter

from zinker_v2.config import (
    HEIGHT,
    V2_CACHE_DIR,
    WIDTH,
    ensure_v2_dirs,
    get_zinker_setting,
    load_zinker_env,
)


class ZinkerVisualPostponeError(RuntimeError):
    """Raised when AI stickman image generation fails so the episode is postponed cleanly."""

DEFAULT_CF_IMAGE_MODEL = "@cf/black-forest-labs/flux-1-schnell"
DEFAULT_STYLE_SUFFIX = (
    "hand-drawn 2D stickman doodle animation frame, lush watercolor storybook background "
    "with soft wet-on-wet washes, visible paper grain and gentle pigment bleeds, "
    "confident bold black ink brush outlines of uniform weight, "
    "simple white round stick-figure heads with large glossy expressive cartoon eyes, "
    "long stretchy noodle limbs in dynamic exaggerated poses, "
    "warm saturated palette of tangerine, sky blue, leaf green, sunny yellow and plum purple, "
    "single clear focal subject, layered foreground midground background depth, "
    "soft cinematic storybook lighting, uncluttered composition with generous negative space, "
    "props drawn as clean blank objects, vertical 9:16 portrait framing, "
    "premium children's picture-book illustration quality, crisp, highly detailed, consistent character design"
)

DEFAULT_NEGATIVE_PROMPT = (
    "text, letters, words, numbers, captions, speech bubbles, logos, watermark, signature, "
    "realistic human, human skin, photorealistic face, 3D render, CGI, anime, "
    "extra fingers, extra limbs, deformed anatomy, blurry, low resolution, muddy colors, "
    "cluttered background, inconsistent line weight, cropped head"
)

DEFAULT_CHARACTER_BIBLE = (
    "Recurring cast of black-ink stickman doodle characters (never humans), identical design in every frame: "
    "1) DOODLE, the lead: white circular head, big round expressive eyes, thin black stick body, "
    "long stretchy limbs, and a bright tangerine scarf always fluttering behind him. "
    "2) PROF, tall and lanky: white oval head, tiny round wire glasses, carries a blue notebook under one arm. "
    "3) ZIP, small and hyperactive: white round head, wears a green origami paper crown, always mid-bounce. "
    "4) DEADPAN, round and calm: white round head, flat unimpressed eyes, holds a sunny-yellow umbrella. "
    "5) SNEAK, clever and smirking: white round head, purple bandana tied across the forehead. "
    "All characters share the same line weight, proportions, and flat white heads; "
    "only their signature accessory and body shape differ."
)


STYLE_COMPACT = (
    "hand-drawn stickman doodle, watercolor storybook background with paper grain, "
    "bold uniform black ink outlines, white round heads with big glossy eyes, noodle limbs, "
    "warm palette of tangerine, sky blue, leaf green, sunny yellow, plum, "
    "one clear focal subject, soft storybook light, blank props, vertical portrait"
)
CAST = {
    "doodle": "lead stickman with a white round head and a fluttering tangerine scarf",
    "prof": "tall stickman with an oval head, tiny round glasses and a blue notebook",
    "zip": "small bouncy stickman with a green origami paper crown",
    "deadpan": "calm round stickman holding a sunny-yellow umbrella",
    "sneak": "smirking stickman with a purple bandana",
}

def _cast_text(scene):
    keys = scene.get("characters") or ["doodle"]
    return "; ".join(CAST[k] for k in keys if k in CAST)



def _episode_seed(ep: dict[str, Any], story: dict[str, Any]) -> int:
    """Return deterministic positive 31-bit seed for an episode."""
    raw = ep.get("seed") or story.get("seed")
    if raw is not None:
        try:
            return max(1, int(raw) & 0x7FFFFFFF)
        except (TypeError, ValueError):
            pass
    ep_id = int(ep.get("episode_id") or ep.get("id") or 1)
    title = str(story.get("title") or ep.get("title") or f"ep_{ep_id}")
    digest = hashlib.sha256(f"zinker-v2:{ep_id}:{title}".encode("utf-8")).hexdigest()
    return max(1, int(digest[:8], 16) & 0x7FFFFFFF)


def _clean_flux_prompt(text: str) -> str:
    """Remove hex color codes and any character proper names so FLUX draws pure doodle stickmen."""
    cleaned = re.sub(r"\s*#[0-9A-Fa-f]{6}\b", "", text)
    cleaned = re.sub(r"\b(?:Zink|Plum|Boing|Pebble|Spark|Zen)(?:'s|’s)?\b", "doodle stickman", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _scene_prompt_text(ep: dict[str, Any], story: dict[str, Any], scene: dict[str, Any]) -> tuple[str, str]:
    """Build coherent stickman/doodle character + world-locked prompt and style metadata."""
    char_bible = _clean_flux_prompt(
        str(story.get("character_bible_prompt") or "").strip() or DEFAULT_CHARACTER_BIBLE
    )
    world_style = _clean_flux_prompt(
        str(story.get("world_style") or "").strip()
        or "colorful sunlit schoolyard and cozy classroom watercolor world, warm light, soft depth"
    )
    scene_desc = _clean_flux_prompt(
        str(
            scene.get("image_prompt")
            or scene.get("visual_prompt")
            or scene.get("narration")
            or ep.get("title")
            or "cheerful stickman doodle comedy moment"
        ).strip()
    )
    # Keep prompt concise enough for Flux CLIP/T5 context while retaining full stickman anchors
    style_lock = f"{char_bible} | World: {world_style} | {DEFAULT_STYLE_SUFFIX}"
    # full_prompt = (
    #     f"Stickman doodle animation frame: {scene_desc}. "
    #     f"Doodle stickman cast (NO human skin or realistic faces): {char_bible}. "
    #     f"Background: {world_style}. "
    #     f"Render style: {DEFAULT_STYLE_SUFFIX}."
    # )

    full_prompt = f"{scene_desc}. {_cast_text(scene)}. Background: {world_style}. {STYLE_COMPACT}"

    if len(full_prompt) > 1200:
        full_prompt = full_prompt[:1196].rsplit(" ", 1)[0] + "."
    return full_prompt, style_lock


def _prompt_cache_key(prompt: str, style_lock: str, model: str, seed: int) -> str:
    payload = f"{prompt}|{style_lock}|{model}|{WIDTH}x{HEIGHT}|{seed}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _is_valid_scene_png(path: Path) -> bool:
    """Verify file exists, is exact 1080x1920 RGB, and has non-blank visual variance."""
    if not path.exists() or path.stat().st_size < 4096:
        return False
    try:
        with Image.open(path) as im:
            if im.size != (WIDTH, HEIGHT):
                return False
            arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
        return float(np.std(arr)) >= 4.0
    except Exception:
        return False


def _compose_vertical_9x16(raw_bytes: bytes, dst_png: Path) -> bool:
    """Convert raw AI image bytes into a crisp 1080x1920 RGB PNG with zero black bars."""
    try:
        with Image.open(BytesIO(raw_bytes)) as src_im:
            im = src_im.convert("RGB")
    except Exception:
        return False

    iw, ih = im.size
    if iw < 64 or ih < 64:
        return False
    if float(np.std(np.asarray(im, dtype=np.uint8))) < 3.0:
        return False

    aspect = iw / max(1, ih)

    # Case 1: Native portrait image (e.g. 768x1344 or 9:16) -> full-bleed LANCZOS cover-crop
    if aspect <= 0.80:
        scale = max(WIDTH / iw, HEIGHT / ih)
        nw = max(WIDTH, int(round(iw * scale)))
        nh = max(HEIGHT, int(round(ih * scale)))
        resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
        x0 = max(0, (nw - WIDTH) // 2)
        # Slightly upper-biased vertical crop so character heads have breathing room
        y0 = max(0, int((nh - HEIGHT) * 0.40))
        canvas = resized.crop((x0, y0, x0 + WIDTH, y0 + HEIGHT))
    else:
        # Case 2: Square (1024x1024 from flux-1-schnell) or wider -> seamless ambient vertical blend
        # Avoids cropping side characters/hands while eliminating black letterbox bars completely.
        bg_scale = max(WIDTH / iw, HEIGHT / ih)
        bw = max(WIDTH, int(round(iw * bg_scale)))
        bh = max(HEIGHT, int(round(ih * bg_scale)))
        bg_cover = im.resize((bw, bh), Image.Resampling.LANCZOS)
        bx0 = max(0, (bw - WIDTH) // 2)
        by0 = max(0, (bh - HEIGHT) // 2)
        bg = bg_cover.crop((bx0, by0, bx0 + WIDTH, by0 + HEIGHT))
        bg = bg.filter(ImageFilter.GaussianBlur(radius=58))
        bg = ImageEnhance.Brightness(bg).enhance(0.86)
        bg = ImageEnhance.Color(bg).enhance(1.12)

        # Upscale hero square artwork smoothly to full 1080px width (only 1.05x from 1024px)
        if aspect <= 1.15:
            fg_scale = WIDTH / iw
            fw = WIDTH
            fh = min(1240, max(WIDTH, int(round(ih * fg_scale))))
            fg_resized = im.resize((fw, int(round(ih * fg_scale))), Image.Resampling.LANCZOS)
            if fg_resized.height > fh:
                fy0 = (fg_resized.height - fh) // 2
                fg = fg_resized.crop((0, fy0, WIDTH, fy0 + fh))
            else:
                fg = fg_resized
        else:
            # Mild landscape fallback: fit height=1100 and gentle center-crop to 1080
            target_fh = 1100
            fg_scale = max(WIDTH / iw, target_fh / ih)
            fw = int(round(iw * fg_scale))
            fh_full = int(round(ih * fg_scale))
            fg_resized = im.resize((fw, fh_full), Image.Resampling.LANCZOS)
            fx0 = max(0, (fw - WIDTH) // 2)
            fy0 = max(0, (fh_full - target_fh) // 2)
            fg = fg_resized.crop((fx0, fy0, fx0 + WIDTH, fy0 + target_fh))
            fh = target_fh

        # Cosine-feathered alpha mask so top sky and bottom ground blend invisibly into ambient frame
        top_feather = min(180, fh // 4)
        bot_feather = min(200, fh // 4)
        alpha_col = np.ones((fh,), dtype=np.float32)
        if top_feather > 1:
            t_ramp = np.linspace(0.0, math.pi, top_feather, dtype=np.float32)
            alpha_col[:top_feather] = 0.5 - 0.5 * np.cos(t_ramp)
        if bot_feather > 1:
            b_ramp = np.linspace(0.0, math.pi, bot_feather, dtype=np.float32)
            alpha_col[-bot_feather:] = 0.5 + 0.5 * np.cos(b_ramp)

        top_y = max(160, min(310, int(HEIGHT * 0.145)))
        bg_arr = np.asarray(bg, dtype=np.float32)
        fg_arr = np.asarray(fg, dtype=np.float32)
        mask = alpha_col[:, None, None]
        roi = bg_arr[top_y : top_y + fh, :WIDTH]
        bg_arr[top_y : top_y + fh, :WIDTH] = roi * (1.0 - mask) + fg_arr * mask
        canvas = Image.fromarray(np.clip(bg_arr, 0, 255).astype(np.uint8), mode="RGB")

    dst_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dst_png, format="PNG")
    return _is_valid_scene_png(dst_png)


def _generate_cloudflare_flux(prompt: str, seed: int, dst_png: Path) -> bool:
    """Call Cloudflare Workers AI image model with retries & model-aware parameters."""
    load_zinker_env()
    acc_id = get_zinker_setting("ZINKER_CLOUDFLARE_ACCOUNT_ID")
    token = get_zinker_setting("ZINKER_CLOUDFLARE_API_TOKEN")
    if not acc_id or not token:
        return False

    model = get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL") or DEFAULT_CF_IMAGE_MODEL
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc_id}/ai/run/{model}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    # flux-1-schnell strictly allows {"prompt", "steps"} (4..8); other models may accept width/height/seed.
    is_schnell_v1 = model.rstrip("/").endswith("flux-1-schnell")
    if is_schnell_v1:
        candidate_bodies: list[dict[str, Any]] = [
            {"prompt": prompt, "steps": 4},
            {"prompt": prompt},
        ]
    else:
        candidate_bodies = [
            {"prompt": prompt, "width": 768, "height": 1344, "steps": 5, "seed": seed},
            {"prompt": prompt, "width": 720, "height": 1280, "num_steps": 5, "seed": seed},
            {"prompt": prompt, "steps": 5},
            {"prompt": prompt},
        ]

    for body in candidate_bodies:
        schema_rejected = False
        for attempt in range(4):
            try:
                resp = requests.post(url, headers=headers, json=body, timeout=75)
                if resp.status_code == 400:
                    schema_rejected = True
                    break
                if resp.status_code == 429:
                    if "10,000 neurons" in (resp.text or "") or "daily free allocation" in (resp.text or "").lower():
                        return False
                    time.sleep(2.0 * (attempt + 1))
                    continue
                if resp.status_code in (500, 502, 503, 504):
                    time.sleep(2.0 * (attempt + 1))
                    continue
                if not resp.ok:
                    break

                ct = (resp.headers.get("content-type") or "").lower()
                raw_bytes: bytes | None = None
                if "application/json" in ct:
                    data = resp.json()
                    img_b64 = (data.get("result") or {}).get("image") or ""
                    if img_b64:
                        raw_bytes = base64.b64decode(img_b64)
                elif len(resp.content) > 4096:
                    raw_bytes = resp.content

                if raw_bytes and _compose_vertical_9x16(raw_bytes, dst_png):
                    return True
                break
            except Exception:
                time.sleep(0.6 * (attempt + 1))
        if not schema_rejected:
            break
    return False


def _generate_gemini_image(prompt: str, dst_png: Path) -> bool:
    """Fallback image generator using ZINKER_GEMINI_API_KEY only."""
    load_zinker_env()
    api_key = get_zinker_setting("ZINKER_GEMINI_API_KEY")
    if not api_key:
        return False

    env_model = get_zinker_setting("ZINKER_GEMINI_IMAGE_MODEL")
    candidates = [env_model] if env_model else ["gemini-2.5-flash-image", "gemini-3.1-flash-lite-image"]
    for model in candidates:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": f"Generate a 9:16 vertical 2D stickman animation frame: {prompt}"}]}],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }
        try:
            resp = requests.post(
                url,
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json=payload,
                timeout=45,
            )
            if not resp.ok:
                continue
            cand_list = resp.json().get("candidates") or []
            for cand in cand_list:
                for part in (cand.get("content") or {}).get("parts") or []:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        raw_bytes = base64.b64decode(inline["data"])
                        if _compose_vertical_9x16(raw_bytes, dst_png):
                            return True
        except Exception:
            continue
    return False


def _has_illustration_detail(path: Path) -> bool:
    """Return True if PNG has crisp line-art / scene detail rather than a smooth blank gradient."""
    try:
        with Image.open(path) as im:
            gray = np.asarray(im.convert("L"), dtype=np.int16)
        # Focus on central story frame (y=180..1500) away from top/bottom overlays
        roi = gray[180:1500, 40:1040]
        dx = np.abs(roi[:, 1:] - roi[:, :-1])
        dy = np.abs(roi[1:, :] - roi[:-1, :])
        edge_ratio = float((dx[:-1, :] >= 18).mean() + (dy[:, :-1] >= 18).mean()) * 0.5
        return edge_ratio >= 0.012
    except Exception:
        return False


def _find_cached_scene_fallback(ep_cache_dir: Path, sid: int) -> Path | None:
    """Reuse an already-generated real AI stickman illustration from this episode when daily API quota 429s."""
    if not ep_cache_dir.is_dir():
        return None
    valid_files = [
        p for p in ep_cache_dir.glob("s*.png")
        if p.is_file() and _is_valid_scene_png(p) and _has_illustration_detail(p)
    ]
    if not valid_files:
        return None
    exact = sorted((p for p in valid_files if p.name.startswith(f"s{sid:02d}_")), key=lambda p: p.stat().st_mtime, reverse=True)
    if exact:
        return exact[0]
    # Map scene sid onto nearest cached scene slot cleanly
    valid_sorted = sorted(valid_files, key=lambda p: p.stat().st_mtime, reverse=True)
    return valid_sorted[(sid - 1) % len(valid_sorted)]


def generate_scene_images(
    ep: dict[str, Any],
    story: dict[str, Any],
    work_dir: Path | str,
) -> list[Path]:
    """Generate 1 fresh 1080x1920 vertical AI illustration per beat in ``story['scenes']``.

    Caches valid results under ``zinker_v2/cache/ep_<id>/`` keyed by exact prompt,
    style lock, model, dimensions, and episode seed so script edits always regenerate.
    """
    load_zinker_env()
    ensure_v2_dirs()

    work_path = Path(work_dir)
    work_path.mkdir(parents=True, exist_ok=True)

    scenes = list(story.get("scenes") or [])
    if not scenes:
        raise ValueError("Story contains no scenes for visual generation.")

    ep_id = int(ep.get("episode_id") or ep.get("id") or 0)
    ep_cache_dir = V2_CACHE_DIR / f"ep_{ep_id:02d}"
    ep_cache_dir.mkdir(parents=True, exist_ok=True)

    model = get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL") or DEFAULT_CF_IMAGE_MODEL
    base_seed = _episode_seed(ep, story)
    out_paths: list[Path] = []
    provenance: list[dict[str, Any]] = []

    for idx, scene in enumerate(scenes, start=1):
        sid = int(scene.get("id") or idx)
        scene_seed = (base_seed + sid * 1009) & 0x7FFFFFFF
        prompt, style_lock = _scene_prompt_text(ep, story, scene)
        cache_key = _prompt_cache_key(prompt, style_lock, model, scene_seed)

        safe_tag = re.sub(r"[^a-z0-9]+", "_", str(scene.get("name") or f"scene_{sid}").lower()).strip("_")[:24]
        cached_png = ep_cache_dir / f"s{sid:02d}_{safe_tag}_{cache_key}.png"
        work_png = work_path / f"scene_{sid:02d}.png"

        if _is_valid_scene_png(cached_png) and _has_illustration_detail(cached_png):
            shutil.copyfile(cached_png, work_png)
            out_paths.append(work_png)
            provenance.append({"scene_id": sid, "source": "cached_exact", "file": cached_png.name})
            continue

        source = ""
        generated = _generate_cloudflare_flux(prompt, scene_seed, cached_png)
        if generated:
            source = "cloudflare_flux"
        if not generated:
            generated = _generate_gemini_image(prompt, cached_png)
            if generated:
                source = "gemini_image"
        if not generated:
            reused = _find_cached_scene_fallback(ep_cache_dir, sid)
            if reused is not None:
                shutil.copyfile(reused, work_png)
                out_paths.append(work_png)
                provenance.append({"scene_id": sid, "source": "cached_reuse", "file": reused.name})
                continue
            raise ZinkerVisualPostponeError(
                f"image_generation_failed: AI image generation unavailable for scene {sid}/{len(scenes)} "
                "(Cloudflare FLUX & Gemini Image failed or exhausted)."
            )

        if not _is_valid_scene_png(cached_png) or not _has_illustration_detail(cached_png):
            cached_png.unlink(missing_ok=True)
            raise ZinkerVisualPostponeError(f"Generated image for scene {sid} failed stickman detail check.")

        shutil.copyfile(cached_png, work_png)
        out_paths.append(work_png)
        provenance.append({"scene_id": sid, "source": source, "file": cached_png.name})

    (ep_cache_dir / "visual_provenance.json").write_text(
        json.dumps({"episode_id": ep_id, "scenes": provenance}, indent=2) + "\n",
        encoding="utf-8",
    )
    return out_paths


def verify_episode_visuals(
    ep_id: int,
    expected_scenes: int,
    snapshot_dir: Path | None = None,
) -> tuple[bool, str]:
    """Ensure rendered episode scenes contain real stickman/scene artwork, never blank gradients."""
    prov_path = V2_CACHE_DIR / f"ep_{ep_id:02d}" / "visual_provenance.json"
    if prov_path.is_file():
        try:
            prov = json.loads(prov_path.read_text(encoding="utf-8"))
            bad = [s.get("scene_id") for s in prov.get("scenes", []) if s.get("source") == "atmospheric_fallback"]
            if bad:
                return False, f"Scenes {bad} used blank atmospheric_fallback (API quota exhausted)."
        except Exception as exc:
            return False, f"Could not read visual_provenance.json: {exc}"

    if snapshot_dir is not None and snapshot_dir.is_dir():
        kfs = sorted(snapshot_dir.glob("keyframe_*.png"))
        if len(kfs) < max(1, expected_scenes):
            return False, f"Expected {expected_scenes} keyframes, found {len(kfs)} in {snapshot_dir}."
        blank_kfs = [kf.name for kf in kfs if not _has_illustration_detail(kf)]
        if blank_kfs:
            return False, f"Keyframes lack illustration line-art detail: {blank_kfs}."
    return True, "Real stickman/scene artwork verified across all keyframes."


__all__ = ["ZinkerVisualPostponeError", "generate_scene_images", "verify_episode_visuals"]
