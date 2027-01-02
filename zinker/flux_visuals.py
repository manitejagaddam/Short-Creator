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
from contextvars import copy_context
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import requests
from core.monitoring.stages import timed
from core.monitoring.events import record as measure
from core.shared import ai_quota
from core.shared.scene_prompt import compact, scene_prompt
from PIL import Image, ImageFilter

from core.shared.cloudflare_flux import DEFAULT_FLUX2_MODEL, call_cloudflare_flux_image
from core.story_prompts import FLUX_STYLE_ZINKER as STYLE_COMPACT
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


CAST = {
    "doodle": "lead stickman with a white round head and a fluttering orange scarf",
    "prof": "tall stickman with an oval head, tiny round glasses and a blue notebook",
    "zip": "small bouncy stickman with a green paper crown",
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


def _scene_prompt_text(ep, story, scene, *, landscape=False):
    """Render the action once. Older stories already contain expanded cast and style prose."""
    from zinker.story_engine import WORLD_STYLE, WORLD_STYLE_SPACE

    action = _clean_flux_prompt(str(
        scene.get("image_prompt") or scene.get("visual_prompt") or scene.get("narration")
        or ep.get("title") or "expressive stickman comedy moment"
    ))
    # Strip only boilerplate appended by older versions of _sanitize_image_prompt.
    action = re.split(
        r", Featuring (?:round white-headed|tall slim white|short bouncy white|chubby round|energetic white)"
        r"|, no realistic humans, no human skin|, no text, no letters, no speech bubbles",
        action, maxsplit=1, flags=re.I,
    )[0]
    action = action.removeprefix(
        "2D hand-drawn stickman doodle animation still, bold black ink outlines on white circular stick heads, "
    )
    world = str(story.get("world_style") or "").strip()
    if world == WORLD_STYLE_SPACE:
        world = "Space setting, matching bubble helmets"
    elif world.startswith(WORLD_STYLE.split("vertical 9:16")[0]):
        world = ""

    keys = _scene_cast_keys(scene, ep)
    prop_only = re.search(r"\b(?:prop only|object only|no people|no characters|still life|empty room)\b", action, re.I)
    if re.search(r"\b(?:overhead view|close[- ]up) of (?:a single|the lone)\b", action, re.I):
        prop_only = not re.search(
            r"\b(?:stickman|stick figure|person|student|boy|girl|friend|face|hand|eye|child|man|woman|teacher)\b",
            action, re.I,
        )
    if prop_only:
        if story.get("world_style") == WORLD_STYLE_SPACE:
            world = "Space setting"
        style = (
            "Watercolor still life on warm ivory paper, bold black ink, muted washes, "
            "soft directional light. Keep the focal object above the quiet lower quarter. Objects only"
        )
    else:
        # Only supplement missing design details. Older drafts often defaulted
        # to every member of the cast even on a single-character close-up.
        cues = {"doodle": "scarf", "prof": "glasses", "zip": "crown",
                "deadpan": "umbrella", "sneak": "goggles|headband"}
        visible = {k for k, word in cues.items() if re.search(rf"\b(?:{word})\b", action, re.I)}
        multiple = re.search(
            r"\b(?:two|both|friends|crowd|group|classmates|family|together|beside him|beside her)\b",
            action, re.I,
        )
        if visible:
            # A two-person shot may describe only one costume. Complete the
            # other explicit role without importing the whole episode cast.
            missing = [key for key in keys if key not in visible]
            keys = missing[:1] if multiple and len(visible) == 1 and scene.get("characters") and visible.intersection(keys) else []
        elif len(keys) > 1:
            keys = keys[:2] if multiple else keys[:1]
        cast = "; ".join(CAST[k] for k in keys)
        base = STYLE_COMPACT.rstrip(" .")
        style = base + (". " + cast if cast else "")
    if world:
        style = style.rstrip(" .") + ". " + compact(_clean_flux_prompt(world), 90)
    prompt = scene_prompt(action, style, landscape=landscape)
    return prompt, "zinker-scene-v2"


def _prompt_cache_key(
    prompt: str,
    style_lock: str,
    model: str,
    seed: int,
    target_w: int = WIDTH,
    target_h: int = HEIGHT,
) -> str:
    payload = f"{prompt}|{style_lock}|{model}|{target_w}x{target_h}|{seed}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _is_valid_scene_png(path: Path, target_w: int = WIDTH, target_h: int = HEIGHT) -> bool:
    """Verify file exists, matches `(target_w, target_h)` RGB, and has non-blank visual variance."""
    if not path.exists() or path.stat().st_size < 4096:
        return False
    try:
        with Image.open(path) as im:
            if im.size != (target_w, target_h):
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


def _compose_scene_image(
    raw_bytes: bytes,
    dst_png: Path,
    *,
    target_w: int = WIDTH,
    target_h: int = HEIGHT,
) -> bool:
    """Convert raw AI image bytes into a crisp `(target_w, target_h)` RGB PNG with zero black bars."""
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

    # Landscape 16:9 target (e.g. 1344x768 or 1920x1080)
    if target_w > target_h:
        if aspect >= 1.25:
            scale = max(target_w / iw, target_h / ih)
            nw = max(target_w, int(round(iw * scale)))
            nh = max(target_h, int(round(ih * scale)))
            resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
            x0 = max(0, (nw - target_w) // 2)
            y0 = max(0, int((nh - target_h) * 0.42))
            canvas = resized.crop((x0, y0, x0 + target_w, y0 + target_h))
        else:
            # Square/portrait fallback image -> blurred landscape backdrop + centered crisp art
            bg_scale = max(target_w / iw, target_h / ih)
            bg = im.resize((int(round(iw * bg_scale)), int(round(ih * bg_scale))), Image.Resampling.LANCZOS)
            bx0 = max(0, (bg.width - target_w) // 2)
            by0 = max(0, (bg.height - target_h) // 2)
            bg_crop = bg.crop((bx0, by0, bx0 + target_w, by0 + target_h)).filter(ImageFilter.GaussianBlur(radius=24))
            bg_arr = (np.asarray(bg_crop, dtype=np.float32) * 0.72).astype(np.uint8)
            canvas = Image.fromarray(bg_arr, mode="RGB")
            fg_scale = min((target_w * 0.84) / iw, target_h / ih)
            fg = im.resize((max(1, int(round(iw * fg_scale))), max(1, int(round(ih * fg_scale)))), Image.Resampling.LANCZOS)
            canvas.paste(fg, ((target_w - fg.width) // 2, (target_h - fg.height) // 2))
    elif aspect <= 0.80:
        # Case 1: Native portrait image (e.g. 768x1344 or 9:16) -> full-bleed LANCZOS cover-crop
        scale = max(target_w / iw, target_h / ih)
        nw = max(target_w, int(round(iw * scale)))
        nh = max(target_h, int(round(ih * scale)))
        resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
        x0 = max(0, (nw - target_w) // 2)
        # Slightly upper-biased vertical crop so character heads have breathing room
        y0 = max(0, int((nh - target_h) * 0.40))
        canvas = resized.crop((x0, y0, x0 + target_w, y0 + target_h))
    else:
        # Case 2: Square (1024x1024 from flux-1-schnell / Gemini) or wider -> mirrored blurred vertical continuation.
        target_fh = int(round(target_h * (1380 / 1920.0 if aspect <= 1.15 else 1200 / 1920.0)))
        fg_scale = max(target_w / iw, target_fh / ih)
        fw = int(round(iw * fg_scale))
        fh_full = int(round(ih * fg_scale))
        fg_resized = im.resize((fw, fh_full), Image.Resampling.LANCZOS)
        fx0 = max(0, (fw - target_w) // 2)
        fh = min(fh_full, target_fh)
        fy0 = max(0, (fh_full - fh) // 2)
        fg = fg_resized.crop((fx0, fy0, fx0 + target_w, fy0 + fh))

        top_y = max(int(round(target_h * 0.08)), min(int(round(target_h * 0.16)), (target_h - fh) // 3))
        bot_pad = max(0, target_h - (top_y + fh))
        canvas = _extend_vertical(fg, top_y, bot_pad)

    dst_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dst_png, format="PNG")
    return _is_valid_scene_png(dst_png, target_w=target_w, target_h=target_h)


def _compose_vertical_9x16(raw_bytes: bytes, dst_png: Path) -> bool:
    return _compose_scene_image(raw_bytes, dst_png, target_w=WIDTH, target_h=HEIGHT)


def _generate_cloudflare_flux(
    prompt: str,
    seed: int,
    dst_png: Path,
    ref_image_path: Path | None = None,
    *,
    cf_width: int = 768,
    cf_height: int = 1344,
    target_w: int = WIDTH,
    target_h: int = HEIGHT,
    cf_ledger: Any = None,
    model: str | None = None,
) -> bool:
    """Call Cloudflare Workers AI FLUX (native 9:16 or 16:9 FLUX.2 Klein multipart -> FLUX.1 fallback)."""
    load_zinker_env()
    acc_id = get_zinker_setting("ZINKER_CLOUDFLARE_ACCOUNT_ID")
    token = get_zinker_setting("ZINKER_CLOUDFLARE_API_TOKEN")
    if not acc_id or not token:
        return False

    reserved = False
    if cf_ledger is not None:
        if hasattr(cf_ledger, "reserve_image"):
            reserved = bool(cf_ledger.reserve_image(1, label="flux_scene"))
            if not reserved:
                return False
        elif not cf_ledger.can_spend_images(1):
            return False

    exhausted = False

    def _on_exhausted() -> None:
        nonlocal exhausted
        exhausted = True
        if cf_ledger is not None:
            cf_ledger.mark_exhausted("cf_429")

    resolved_model = (model or get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL") or DEFAULT_CF_IMAGE_MODEL).strip()
    ok = False
    try:
        raw_bytes = call_cloudflare_flux_image(
            account_id=acc_id,
            api_token=token,
            prompt=prompt,
            model=resolved_model,
            width=cf_width,
            height=cf_height,
            steps=4,
            seed=seed,
            ref_image_path=ref_image_path,
            timeout=60,
            max_retries=3,
            max_total_sec=150.0,
            on_quota_exhausted=_on_exhausted if cf_ledger is not None else None,
        )
        if raw_bytes and _compose_scene_image(raw_bytes, dst_png, target_w=target_w, target_h=target_h):
            if not reserved and cf_ledger is not None:
                cf_ledger.record_image("flux_scene")
            ok = True
            return True
        return False
    finally:
        if not ok and reserved and cf_ledger is not None and not exhausted:
            if hasattr(cf_ledger, "refund_image"):
                cf_ledger.refund_image(1, label="flux_scene")


def _generate_gemini_image(
    prompt: str,
    dst_png: Path,
    *,
    target_w: int = WIDTH,
    target_h: int = HEIGHT,
) -> bool:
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
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]},
        }
        try:
            resp = ai_quota.post(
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
                        if _compose_scene_image(raw_bytes, dst_png, target_w=target_w, target_h=target_h):
                            return True
        except Exception:
            continue
    return False


def _has_illustration_detail(path: Path) -> bool:
    """Return True if PNG has crisp line-art / scene detail rather than a smooth blank gradient."""
    try:
        with Image.open(path) as im:
            gray = np.asarray(im.convert("L"), dtype=np.int16)
        h, w = gray.shape[:2]
        y0, y1 = int(h * 0.10), int(h * 0.85)
        x0, x1 = int(w * 0.04), int(w * 0.96)
        roi = gray[y0:y1, x0:x1]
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
    *,
    cf_width: int = 768,
    cf_height: int = 1344,
    target_w: int = WIDTH,
    target_h: int = HEIGHT,
    cf_ledger: Any = None,
    model: str | None = None,
    channel_cfg: Any = None,
) -> str:
    """Generate one scene into its cache path. Returns the provider name, or '' when every provider failed."""
    if abort.is_set():
        return ""
    cached_png: Path = task["cached_png"]
    cutaway_query = str(task.get("cutaway_query") or "").strip()
    if cutaway_query:
        cut_res = fetch_pixabay_cutaway(
            query=cutaway_query,
            dst_png=cached_png,
            target_w=target_w,
            target_h=target_h,
            orientation="horizontal" if target_w >= target_h else "vertical",
            channel_cfg=channel_cfg,
        )
        if cut_res and cut_res.get("ok"):
            task["attribution"] = cut_res
            return "pixabay_cutaway"

    if _generate_cloudflare_flux(
        task["prompt"],
        task["seed"],
        cached_png,
        ref_image_path=ref_image_path,
        cf_width=cf_width,
        cf_height=cf_height,
        target_w=target_w,
        target_h=target_h,
        cf_ledger=cf_ledger,
        model=model,
    ):
        if _is_valid_scene_png(cached_png, target_w=target_w, target_h=target_h) and _has_illustration_detail(cached_png):
            return "cloudflare_flux"
        cached_png.unlink(missing_ok=True)
    if abort.is_set():
        return ""
    if _generate_gemini_image(task["prompt"], cached_png, target_w=target_w, target_h=target_h):
        if _is_valid_scene_png(cached_png, target_w=target_w, target_h=target_h) and _has_illustration_detail(cached_png):
            return "gemini_image"
        cached_png.unlink(missing_ok=True)
    return ""


_SCENE_NUM_RE = re.compile(r"(?:scene_|keyframe_|^s)(\d+)\b", re.IGNORECASE)


def extract_scene_number(path: Path | str) -> int | None:
    """Extract numeric scene id from filenames like `scene_02.png`, `s10_tag.png`, or `keyframe_12.png`."""
    stem = Path(path).stem
    m = _SCENE_NUM_RE.search(stem)
    if m:
        return int(m.group(1))
    m_any = re.search(r"(\d+)", stem)
    return int(m_any.group(1)) if m_any else None


def sort_scene_images_natural(scene_images: list[Path | str]) -> list[Path]:
    """Return `scene_images` sorted by natural numeric scene order (`1, 2, ..., 10`)."""
    paths = [Path(p) for p in scene_images]
    return sorted(
        paths,
        key=lambda p: (
            extract_scene_number(p) if extract_scene_number(p) is not None else 10**9,
            p.name.lower(),
        ),
    )


def _resolve_zinker_pixabay_key(
    api_key: str | None = None,
    channel_cfg: Any = None,
) -> str:
    """Read Pixabay key strictly from explicit param, prefixed channel_cfg, or ZINKER_PIXABAY_API_KEY."""
    if api_key and str(api_key).strip():
        return str(api_key).strip()
    if channel_cfg is not None and hasattr(channel_cfg, "setting"):
        prefix = str(getattr(channel_cfg, "env_prefix", "") or "").strip()
        val = str(channel_cfg.setting("ZINKER_PIXABAY_API_KEY", "") or "").strip()
        if not val and prefix:
            val = str(channel_cfg.setting("PIXABAY_API_KEY", "") or "").strip()
        if val:
            return val
    return get_zinker_setting("ZINKER_PIXABAY_API_KEY")


def fetch_pixabay_cutaway(
    query: str = "",
    dst_png: Path | str | None = None,
    *,
    scene: dict[str, Any] | None = None,
    api_key: str | None = None,
    channel_cfg: Any = None,
    target_w: int = 1344,
    target_h: int = 768,
    orientation: str = "horizontal",
    timeout: int = 15,
    used_urls: set[str] | None = None,
) -> dict[str, Any] | None:
    """Optional Pixabay cutaway helper for explicit Space/scenic B-roll scenes (never overrides default stickmen)."""
    resolved_query = str(
        query
        or (scene or {}).get("pixabay_cutaway_query")
        or (scene or {}).get("cutaway_query")
        or ""
    ).strip()
    if not resolved_query:
        return None
    key = _resolve_zinker_pixabay_key(api_key=api_key, channel_cfg=channel_cfg)
    if not key:
        return None
    if dst_png is None:
        return None
    dst_path = Path(dst_png)
    seen = used_urls if used_urls is not None else set()

    try:
        resp = requests.get(
            "https://pixabay.com/api/",
            params={
                "key": key,
                "q": resolved_query,
                "safesearch": "true",
                "orientation": orientation if orientation in {"horizontal", "vertical", "all"} else "horizontal",
                "image_type": "all",
                "per_page": 6,
            },
            headers={"User-Agent": "ZinkerStudio/2.0"},
            timeout=timeout,
        )
        if not resp.ok:
            return None
        hits = (resp.json() or {}).get("hits") or []
    except Exception:
        return None

    for hit in hits:
        if not isinstance(hit, dict):
            continue
        url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
        if not url or url in seen:
            continue
        try:
            img_resp = requests.get(url, headers={"User-Agent": "ZinkerStudio/2.0"}, timeout=timeout)
            if not img_resp.ok or len(img_resp.content) < 4096:
                continue
            if not _compose_scene_image(img_resp.content, dst_path, target_w=target_w, target_h=target_h):
                dst_path.unlink(missing_ok=True)
                continue
            if not _has_illustration_detail(dst_path):
                dst_path.unlink(missing_ok=True)
                continue
            seen.add(url)
            credit = str(hit.get("user") or "Pixabay").strip() or "Pixabay"
            return {
                "ok": True,
                "path": dst_path,
                "source": "pixabay_cutaway",
                "url": url,
                "credit": credit,
                "license": "Pixabay License",
                "attribution": f"Visual cutaway: Pixabay / {credit}",
                "query": resolved_query,
            }
        except Exception:
            dst_path.unlink(missing_ok=True)
            continue
    return None


@timed("images")
def generate_scene_images(
    ep: dict[str, Any],
    story: dict[str, Any],
    work_dir: Path | str,
    *,
    target_w: int = WIDTH,
    target_h: int = HEIGHT,
    cf_width: int | None = None,
    cf_height: int | None = None,
    cache_subdir: str | None = None,
    max_new_images: int | None = None,
    cf_ledger: Any = None,
    model: str | None = None,
    channel_cfg: Any = None,
    on_scene_done: Any = None,
    rendered_scene_ids: set[int] | list[int] | None = None,
    target_scene_ids: set[int] | list[int] | None = None,
) -> list[Path]:
    """Generate fresh AI illustrations per beat in ``story['scenes']``.

    Supports both vertical 9:16 Shorts (`1080x1920`, default) and horizontal 16:9 long episodes
    (`1344x768` / `1920x1080`), plus partial staged generation via `max_new_images`.
    """
    load_zinker_env()
    ensure_v2_dirs()

    work_path = Path(work_dir)
    work_path.mkdir(parents=True, exist_ok=True)

    scenes = list(story.get("scenes") or [])
    if not scenes:
        raise ValueError("Story contains no scenes for visual generation.")

    ep_id = int(ep.get("episode_id") or ep.get("id") or 0)
    ep_cache_dir = V2_CACHE_DIR / (cache_subdir or f"ep_{ep_id:02d}")
    ep_cache_dir.mkdir(parents=True, exist_ok=True)

    resolved_cf_w = int(cf_width or (1344 if target_w > target_h else 768))
    resolved_cf_h = int(cf_height or (768 if target_w > target_h else 1344))

    resolved_model = (model or get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL") or DEFAULT_CF_IMAGE_MODEL).strip()
    base_seed = _episode_seed(ep, story)

    tasks: list[dict[str, Any]] = []
    for idx, scene in enumerate(scenes, start=1):
        sid = int(scene.get("id") or idx)
        scene_seed = (base_seed + sid * 1009) & 0x7FFFFFFF
        prompt, style_lock = _scene_prompt_text(ep, story, scene, landscape=target_w > target_h)
        if scene.get("visual_version"):
            style_lock += " | " + scene["visual_version"]
        cache_key = "ai_" + _prompt_cache_key(prompt, style_lock, resolved_model, scene_seed, target_w=target_w, target_h=target_h)
        safe_tag = re.sub(r"[^a-z0-9]+", "_", str(scene.get("name") or f"scene_{sid}").lower()).strip("_")[:24]
        # Intentionally disabled in f154a50d to enforce AI-only scene art (matches "ai_" cache key prefix).
        explicit_cutaway = ""
        tasks.append(
            {
                "idx": idx,
                "sid": sid,
                "seed": scene_seed,
                "prompt": prompt,
                "cutaway_query": explicit_cutaway,
                "cached_png": ep_cache_dir / f"s{sid:02d}_{safe_tag}_{cache_key}.png",
                "work_png": work_path / f"scene_{sid:02d}.png",
                "source": "",
            }
        )

    def _finish(task: dict[str, Any], source: str) -> None:
        shutil.copyfile(task["cached_png"], task["work_png"])
        task["source"] = source
        if source in ("cached_exact", "cached_rendered"):
            measure("image_cache_hits")
        if on_scene_done is not None:
            try:
                on_scene_done(task["sid"], source, task["cached_png"])
            except Exception:
                pass

    rendered_ids: set[int] = set()
    for raw_sid in rendered_scene_ids or ():
        try:
            rendered_ids.add(int(raw_sid))
        except (TypeError, ValueError):
            pass
    target_ids: set[int] | None = None
    if target_scene_ids is not None:
        target_ids = set()
        for raw_sid in target_scene_ids:
            try:
                target_ids.add(int(raw_sid))
            except (TypeError, ValueError):
                pass

    # Pass 1: exact cache hits, then already-rendered staged scenes matching s{sid:02d}_*.png
    for task in tasks:
        if _is_valid_scene_png(task["cached_png"], target_w=target_w, target_h=target_h) and _has_illustration_detail(task["cached_png"]):
            _finish(task, "cached_exact")
            continue
        if task["sid"] in rendered_ids:
            candidates = sorted(
                ep_cache_dir.glob(f"s{task['sid']:02d}_*.png"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for cand in candidates:
                if _is_valid_scene_png(cand, target_w=target_w, target_h=target_h) and _has_illustration_detail(cand):
                    task["cached_png"] = cand
                    _finish(task, "cached_rendered")
                    break

    def _fail(task: dict[str, Any]) -> ZinkerVisualPostponeError:
        return ZinkerVisualPostponeError(
            f"image_generation_failed: AI image generation unavailable for scene {task['sid']}/{len(scenes)} "
            "(Cloudflare FLUX & Gemini Image failed or exhausted); not reusing another scene's image."
        )

    abort = threading.Event()
    budget = max_new_images if max_new_images is not None else len(tasks)
    generated_now = 0

    # Pass 2: scene 1 first (reference for the others), serially
    first = tasks[0]
    if not first["source"] and budget > 0 and (target_ids is None or first["sid"] in target_ids):
        src = _generate_one_scene(
            first,
            None,
            abort,
            cf_width=resolved_cf_w,
            cf_height=resolved_cf_h,
            target_w=target_w,
            target_h=target_h,
            cf_ledger=cf_ledger,
            model=resolved_model,
            channel_cfg=channel_cfg,
        )
        if not src:
            raise _fail(first)
        _finish(first, src)
        generated_now += 1
    first_ref: Path | None = first["work_png"] if first["work_png"].is_file() else None

    # Pass 3: remaining scenes with bounded concurrency (honouring `max_new_images` for staged prep)
    remaining_budget = max(0, budget - generated_now)
    pending = [
        t
        for t in tasks[1:]
        if not t["source"] and (target_ids is None or t["sid"] in target_ids)
    ][:remaining_budget]
    if pending:
        workers = min(_image_concurrency(), len(pending))
        failed: dict[str, Any] | None = None
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="zinker-img") as pool:
            futures = {
                pool.submit(
                    copy_context().run, _generate_one_scene,
                    t,
                    first_ref,
                    abort,
                    cf_width=resolved_cf_w,
                    cf_height=resolved_cf_h,
                    target_w=target_w,
                    target_h=target_h,
                    cf_ledger=cf_ledger,
                    model=resolved_model,
                    channel_cfg=channel_cfg,
                ): t
                for t in pending
            }
            for fut in as_completed(futures):
                task = futures[fut]
                try:
                    src = fut.result()
                except Exception:
                    src = ""
                if not src:
                    if failed is None:
                        failed = task
                    abort.set()
                    continue
                _finish(task, src)
        if failed is not None:
            raise _fail(failed)

    provenance = [
        {"scene_id": t["sid"], "source": t["source"] or "pending", "file": t["cached_png"].name}
        for t in tasks
    ]
    (ep_cache_dir / "visual_provenance.json").write_text(
        json.dumps({"episode_id": ep_id, "scenes": provenance}, indent=2) + "\n",
        encoding="utf-8",
    )
    return [t["work_png"] for t in tasks if t["work_png"].is_file()]


def verify_episode_visuals(
    ep_id: int,
    expected_scenes: int,
    snapshot_dir: Path | None = None,
) -> tuple[bool, str]:
    """Ensure rendered episode scenes contain real stickman/scene artwork, never blank gradients."""
    prov_path = V2_CACHE_DIR / f"ep_{ep_id:02d}" / "visual_provenance.json"
    if not prov_path.is_file():
        return False, f"Missing visual_provenance.json at {prov_path}."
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

    if snapshot_dir is None or not snapshot_dir.is_dir():
        return False, f"Missing keyframe snapshot directory for ep {ep_id}."

    def _kf_sort_key(path: Path) -> tuple[int, str]:
        m = re.search(r"keyframe_(\d+)", path.stem)
        return (int(m.group(1)) if m else 10**9, path.name)

    kfs = sorted(snapshot_dir.glob("keyframe_*.png"), key=_kf_sort_key)
    if len(kfs) < max(1, expected_scenes):
        return False, f"Expected {expected_scenes} keyframes, found {len(kfs)} in {snapshot_dir}."
    blank_kfs = [kf.name for kf in kfs if not _has_illustration_detail(kf)]
    if blank_kfs:
        return False, f"Keyframes lack illustration line-art detail: {blank_kfs}."
    return True, "Real stickman/scene artwork verified across all keyframes."


_BAD_PROVENANCE_SOURCES = frozenset({"atmospheric_fallback", "cached_reuse", "blank_gradient", "pending"})


def verify_long_visuals(
    story: dict[str, Any],
    scene_images: list[Path | str],
    provenance_path: Path | str | None = None,
    *,
    ep_id: int | str | None = None,
    min_width: int = 64,
    min_height: int = 64,
) -> tuple[bool, str]:
    """Verify all Zinker Long scene artworks, reject missing/blank gradients, enforce natural numeric order,
    and write `visual_provenance.json` inside `long_ep_{id}` (or explicit `provenance_path`).
    """
    scenes = list(story.get("scenes") or [])
    if not scenes:
        return False, "Story contains no scenes to verify."

    paths = [Path(p) for p in (scene_images or [])]
    if len(paths) < len(scenes):
        return False, f"Expected {len(scenes)} scene images, got {len(paths)}."

    # Resolve episode id & provenance destination
    resolved_ep_id: int = 0
    for cand in (ep_id, story.get("episode_id"), story.get("id")):
        if cand is not None:
            try:
                resolved_ep_id = int(cand)
                break
            except (TypeError, ValueError):
                pass
    if resolved_ep_id <= 0 and paths:
        m_ep = re.search(r"long_ep_(\d+)", str(paths[0].parent.name))
        if m_ep:
            resolved_ep_id = int(m_ep.group(1))

    if provenance_path is not None:
        p_raw = Path(provenance_path)
        prov_out = p_raw / "visual_provenance.json" if (p_raw.is_dir() or p_raw.suffix.lower() != ".json") else p_raw
    else:
        ep_dir = V2_CACHE_DIR / f"long_ep_{resolved_ep_id:02d}"
        prov_out = ep_dir / "visual_provenance.json"

    # Enforce natural numeric scene ordering when filenames carry scene numbers
    checked_paths = paths[: len(scenes)]
    extracted_nums = [extract_scene_number(p) for p in checked_paths]
    numeric_present = [n for n in extracted_nums if n is not None]
    if len(numeric_present) == len(checked_paths):
        if len(set(numeric_present)) != len(numeric_present) or numeric_present != sorted(numeric_present):
            return False, f"Scene images are not in natural numeric scene order: {numeric_present}"

    # Inspect any existing provenance file for forbidden fallback/pending tags
    existing_sources: dict[int, str] = {}
    if prov_out.is_file():
        try:
            old_prov = json.loads(prov_out.read_text(encoding="utf-8"))
            for item in old_prov.get("scenes") or []:
                if not isinstance(item, dict):
                    continue
                sid_old = item.get("scene_id")
                src_old = str(item.get("source") or "").strip()
                if sid_old is not None and src_old:
                    existing_sources[int(sid_old)] = src_old
            bad_old = [
                sid
                for sid, src in existing_sources.items()
                if src in _BAD_PROVENANCE_SOURCES and sid <= len(scenes)
            ]
            if bad_old:
                return False, f"Existing provenance contains invalid/fallback sources for scenes {sorted(bad_old)}."
        except Exception as exc:
            return False, f"Could not parse existing visual_provenance.json: {exc}"

    verified_entries: list[dict[str, Any]] = []
    for idx, (sc, img_path) in enumerate(zip(scenes, checked_paths), start=1):
        sid = int(sc.get("id") or idx)
        if not img_path.is_file() or img_path.stat().st_size < 4096:
            return False, f"Missing or tiny scene image for scene {sid}: {img_path}"
        try:
            with Image.open(img_path) as im:
                w, h = im.size
                if w < min_width or h < min_height:
                    return False, f"Scene {sid} image dimensions {w}x{h} below {min_width}x{min_height}."
                arr = np.asarray(im.convert("RGB"), dtype=np.uint8)
            std_val = float(np.std(arr))
        except Exception as exc:
            return False, f"Unreadable image for scene {sid} ({img_path.name}): {exc}"

        if std_val < 4.0 or not _has_illustration_detail(img_path):
            return False, f"Scene {sid} ({img_path.name}) failed detail check (blank or fallback gradient)."

        verified_entries.append(
            {
                "scene_id": sid,
                "file": img_path.name,
                "source": existing_sources.get(sid, "verified_artwork"),
                "width": int(w),
                "height": int(h),
                "detail_ok": True,
            }
        )

    verified_entries.sort(key=lambda item: int(item["scene_id"]))
    prov_out.parent.mkdir(parents=True, exist_ok=True)
    prov_out.write_text(
        json.dumps(
            {
                "episode_id": resolved_ep_id,
                "format": "long_16x9",
                "scene_count": len(verified_entries),
                "scenes": verified_entries,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return True, f"Verified {len(verified_entries)} long scene artworks in natural numeric order ({prov_out})."


__all__ = [
    "ZinkerVisualPostponeError",
    "extract_scene_number",
    "fetch_pixabay_cutaway",
    "generate_scene_images",
    "sort_scene_images_natural",
    "verify_episode_visuals",
    "verify_long_visuals",
]
