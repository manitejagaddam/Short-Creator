"""Fresh 9:16 AI scene illustration generator for Zinker V2.

Generates 1 vertical 1080x1920 RGB PNG illustration per beat in ``story["scenes"]``:
  1. Primary: Cloudflare Workers AI (``ZINKER_CLOUDFLARE_ACCOUNT_ID``,
     ``ZINKER_CLOUDFLARE_API_TOKEN``, ``ZINKER_CLOUDFLARE_IMAGE_MODEL``).
  2. Fallback: Gemini image generation via ``ZINKER_GEMINI_API_KEY``.
  3. No static fallback gradients and NO reuse of another scene's / a stale image: raises
     ``ZinkerVisualPostponeError`` if AI image generation fails so the runner postpones instead of
     posting unfinished shorts.

Scene 1 is generated first (it is the character/style reference for the rest); the remaining scenes are
generated 2-3 at a time (``ZINKER_IMAGE_CONCURRENCY``, default 2) with bounded retry/backoff in
``core.shared.cloudflare_flux``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import requests
from PIL import Image, ImageFilter

from core.shared.cloudflare_flux import DEFAULT_FLUX2_MODEL, call_cloudflare_flux_image
from zinker.config import (
    HEIGHT,
    V2_CACHE_DIR,
    WIDTH,
    ensure_v2_dirs,
    get_zinker_setting,
    load_zinker_env,
)


class ZinkerVisualPostponeError(RuntimeError):
    """Raised when AI stickman image generation fails so the episode is postponed cleanly."""

DEFAULT_CF_IMAGE_MODEL = DEFAULT_FLUX2_MODEL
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
    "premium hand-drawn comedy animation quality, crisp, highly detailed, consistent character design"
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
    "sneak": "smirking stickman with a purple headband and round goggles",
}
# Story role ids (set per scene by `story_engine`) -> the compact anchors above
_ROLE_TO_CAST = {
    "maindoodle": "doodle",
    "calmfriend": "prof",
    "hyperfriend": "zip",
    "chillfriend": "deadpan",
    "inventorfriend": "sneak",
}


def _scene_cast_keys(scene: dict[str, Any], ep: dict[str, Any] | None = None) -> list[str]:
    """Resolve CAST keys for a scene from `scene["characters"]` (role ids or legacy keys).

    Older saved stories have no per-scene `characters`; fall back to detecting them from the scene prompt
    and then to the episode cast so the character anchors always reach the image prompt.
    """
    raw = scene.get("characters")
    keys: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        low = str(item).strip().lower()
        key = _ROLE_TO_CAST.get(low, low)
        if key in CAST and key not in keys:
            keys.append(key)
    if not keys:
        try:
            from zinker.story_engine import _detect_scene_characters

            detected = _detect_scene_characters(
                str(scene.get("image_prompt") or ""),
                str(scene.get("narration") or ""),
                str(scene.get("speaker") or ""),
                [str(c) for c in ((ep or {}).get("characters") or [])],
            )
            for role in detected:
                key = _ROLE_TO_CAST.get(str(role).strip().lower())
                if key and key not in keys:
                    keys.append(key)
        except Exception:
            keys = []
    return keys[:3] or ["doodle"]


def _cast_text(scene: dict[str, Any], ep: dict[str, Any] | None = None) -> str:
    return "; ".join(CAST[k] for k in _scene_cast_keys(scene, ep))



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

    # Character anchors + style lock go into the ACTUAL image prompt (the cast sits right after the scene action
    # so truncation to the T5 context never drops it); `style_lock` also feeds the cache key.
    full_prompt = f"{scene_desc}. Cast: {_cast_text(scene, ep)}. Background: {world_style}. {STYLE_COMPACT}"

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


def _extend_vertical(fg: Image.Image, top_pad: int, bot_pad: int) -> Image.Image:
    """Pad `fg` above/below with a mirrored, progressively blurred continuation of itself (no dead blur band)."""
    arr = np.asarray(fg.convert("RGB"), dtype=np.uint8)
    fh = arr.shape[0]
    padded = np.pad(arr, ((top_pad, bot_pad), (0, 0), (0, 0)), mode="reflect")
    total_h = padded.shape[0]
    blurred = np.asarray(
        Image.fromarray(padded, mode="RGB").filter(ImageFilter.GaussianBlur(radius=22)), dtype=np.float32
    )
    rows = np.arange(total_h, dtype=np.float32)
    dist = np.maximum(0.0, np.maximum(top_pad - rows, rows - (top_pad + fh - 1)))
    m = np.clip(dist / 140.0, 0.0, 1.0)[:, None, None]
    out = padded.astype(np.float32) * (1.0 - m) + blurred * m
    out *= 1.0 - 0.14 * m  # gentle darkening so the extension reads as soft ground / sky
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGB")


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
        # Case 2: Square (1024x1024 from flux-1-schnell / Gemini) or wider. Scale the art up so it fills most of the
        # frame (cropping a little off the sides) and extend the remaining top/bottom bands with a blurred,
        # mirrored continuation of the art instead of a flat blurred copy, so there is no dead band under the scene.
        target_fh = 1380 if aspect <= 1.15 else 1200
        fg_scale = max(WIDTH / iw, target_fh / ih)
        fw = int(round(iw * fg_scale))
        fh_full = int(round(ih * fg_scale))
        fg_resized = im.resize((fw, fh_full), Image.Resampling.LANCZOS)
        fx0 = max(0, (fw - WIDTH) // 2)
        fh = min(fh_full, target_fh)
        fy0 = max(0, (fh_full - fh) // 2)
        fg = fg_resized.crop((fx0, fy0, fx0 + WIDTH, fy0 + fh))

        top_y = max(150, min(300, (HEIGHT - fh) // 3))
        bot_pad = max(0, HEIGHT - (top_y + fh))
        canvas = _extend_vertical(fg, top_y, bot_pad)

    dst_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dst_png, format="PNG")
    return _is_valid_scene_png(dst_png)


def _generate_cloudflare_flux(
    prompt: str,
    seed: int,
    dst_png: Path,
    ref_image_path: Path | None = None,
) -> bool:
    """Call Cloudflare Workers AI FLUX (native 9:16 FLUX.2 Klein multipart -> FLUX.1 fallback)."""
    load_zinker_env()
    acc_id = get_zinker_setting("ZINKER_CLOUDFLARE_ACCOUNT_ID")
    token = get_zinker_setting("ZINKER_CLOUDFLARE_API_TOKEN")
    if not acc_id or not token:
        return False

    model = get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL") or DEFAULT_CF_IMAGE_MODEL
    raw_bytes = call_cloudflare_flux_image(
        account_id=acc_id,
        api_token=token,
        prompt=prompt,
        model=model,
        width=768,
        height=1344,
        steps=4,
        seed=seed,
        ref_image_path=ref_image_path,
        timeout=60,
        max_retries=3,
        max_total_sec=150.0,
    )
    if raw_bytes and _compose_vertical_9x16(raw_bytes, dst_png):
        return True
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


def _image_concurrency() -> int:
    raw = get_zinker_setting("ZINKER_IMAGE_CONCURRENCY") or "2"
    try:
        return max(1, min(3, int(raw)))
    except (TypeError, ValueError):
        return 2


def _generate_one_scene(
    task: dict[str, Any],
    ref_image_path: Path | None,
    abort: threading.Event,
) -> str:
    """Generate one scene into its cache path. Returns the provider name, or '' when every provider failed."""
    if abort.is_set():
        return ""
    cached_png: Path = task["cached_png"]
    if _generate_cloudflare_flux(task["prompt"], task["seed"], cached_png, ref_image_path=ref_image_path):
        if _is_valid_scene_png(cached_png) and _has_illustration_detail(cached_png):
            return "cloudflare_flux"
        cached_png.unlink(missing_ok=True)
    if abort.is_set():
        return ""
    if _generate_gemini_image(task["prompt"], cached_png):
        if _is_valid_scene_png(cached_png) and _has_illustration_detail(cached_png):
            return "gemini_image"
        cached_png.unlink(missing_ok=True)
    return ""


def generate_scene_images(
    ep: dict[str, Any],
    story: dict[str, Any],
    work_dir: Path | str,
) -> list[Path]:
    """Generate 1 fresh 1080x1920 vertical AI illustration per beat in ``story['scenes']``.

    Caches valid results under ``zinker/cache/ep_<id>/`` keyed by exact prompt, style lock, model, dimensions and
    episode seed so script edits always regenerate. Scene 1 is generated first (character/style reference), the
    rest 2-3 at a time. A scene that cannot be generated is an ERROR (``ZinkerVisualPostponeError``): we never
    substitute another scene's or a stale image.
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

    tasks: list[dict[str, Any]] = []
    for idx, scene in enumerate(scenes, start=1):
        sid = int(scene.get("id") or idx)
        scene_seed = (base_seed + sid * 1009) & 0x7FFFFFFF
        prompt, style_lock = _scene_prompt_text(ep, story, scene)
        cache_key = _prompt_cache_key(prompt, style_lock, model, scene_seed)
        safe_tag = re.sub(r"[^a-z0-9]+", "_", str(scene.get("name") or f"scene_{sid}").lower()).strip("_")[:24]
        tasks.append(
            {
                "idx": idx,
                "sid": sid,
                "seed": scene_seed,
                "prompt": prompt,
                "cached_png": ep_cache_dir / f"s{sid:02d}_{safe_tag}_{cache_key}.png",
                "work_png": work_path / f"scene_{sid:02d}.png",
                "source": "",
            }
        )

    def _finish(task: dict[str, Any], source: str) -> None:
        shutil.copyfile(task["cached_png"], task["work_png"])
        task["source"] = source

    # Pass 1: exact cache hits
    for task in tasks:
        if _is_valid_scene_png(task["cached_png"]) and _has_illustration_detail(task["cached_png"]):
            _finish(task, "cached_exact")

    def _fail(task: dict[str, Any]) -> ZinkerVisualPostponeError:
        return ZinkerVisualPostponeError(
            f"image_generation_failed: AI image generation unavailable for scene {task['sid']}/{len(scenes)} "
            "(Cloudflare FLUX & Gemini Image failed or exhausted); not reusing another scene's image."
        )

    abort = threading.Event()

    # Pass 2: scene 1 first (reference for the others), serially
    first = tasks[0]
    if not first["source"]:
        src = _generate_one_scene(first, None, abort)
        if not src:
            raise _fail(first)
        _finish(first, src)
    first_ref: Path = first["work_png"]

    # Pass 3: remaining scenes with bounded concurrency
    pending = [t for t in tasks[1:] if not t["source"]]
    if pending:
        workers = min(_image_concurrency(), len(pending))
        failed: dict[str, Any] | None = None
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="zinker-img") as pool:
            futures = {pool.submit(_generate_one_scene, t, first_ref, abort): t for t in pending}
            for fut in as_completed(futures):
                task = futures[fut]
                try:
                    src = fut.result()
                except Exception:
                    src = ""
                if not src:
                    if failed is None:
                        failed = task
                    abort.set()  # stop spending quota on an episode that will be postponed anyway
                    continue
                _finish(task, src)
        if failed is not None:
            raise _fail(failed)

    provenance = [
        {"scene_id": t["sid"], "source": t["source"], "file": t["cached_png"].name} for t in tasks
    ]
    (ep_cache_dir / "visual_provenance.json").write_text(
        json.dumps({"episode_id": ep_id, "scenes": provenance}, indent=2) + "\n",
        encoding="utf-8",
    )
    return [t["work_png"] for t in tasks]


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
            bad = [
                s.get("scene_id")
                for s in prov.get("scenes", [])
                if s.get("source") in {"atmospheric_fallback", "cached_reuse"}
            ]
            if bad:
                return False, f"Scenes {bad} used a stale/blank fallback image (atmospheric_fallback or cached_reuse)."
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
