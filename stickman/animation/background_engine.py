"""Illustrated pastel 2D storybook background engine for Zinker Stickman Storytime.

Renders always-on lush layered SVG storybook scenery (sky gradient, sunrays,
drifting clouds, rolling hills, cozy trees, bushes, grass/wildflowers, and
contextual pond reeds or canyon rock cliffs) behind the 1080x1920 stage.

When optional Cloudflare Workers AI credentials are configured
(`ZINKER_CLOUDFLARE_ACCOUNT_ID` + `ZINKER_CLOUDFLARE_API_TOKEN`), an AI
watercolor pastel backdrop plate is generated once per theme, cached under
`stickman/assets/backgrounds/<theme>.png`, and softly blended beneath a warm
sky vignette and foreground SVG scenery.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from stickman.config import STICKMAN_ROOT, get_zinker_setting, load_zinker_env

ASSETS_BG_DIR = STICKMAN_ROOT / "assets" / "backgrounds"
BG_CATALOG_PATH = ASSETS_BG_DIR / "catalog.json"
DEFAULT_CLOUDFLARE_IMAGE_MODEL = "@cf/black-forest-labs/flux-1-schnell"

THEME_PROMPTS: dict[str, str] = {
    "pond": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "sunny rolling green meadow hills, soft blue morning sky with fluffy white clouds, "
        "cozy rounded trees, gentle sunlit pond edge with cattail reeds and tiny wildflowers, "
        "uncluttered open center stage, warm storybook style, no text, no characters, no animals"
    ),
    "canyon": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "sunny warm golden sky with fluffy clouds, gentle pastel sandstone canyon cliffs "
        "topped with green meadow grass and tiny shrubs, open misty valley gorge in center, "
        "uncluttered stage, warm storybook style, no text, no characters, no animals"
    ),
    "meadow": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "sunny rolling green meadow hills, soft blue sky with fluffy white clouds, "
        "cozy rounded storybook trees, lush grass tufts and tiny pastel wildflowers, "
        "uncluttered open center stage, warm storybook style, no text, no characters, no animals"
    ),
    "night": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "cozy twilight indigo sky with glowing crescent moon and soft twinkling stars, "
        "gentle moonlit rolling green hills, cozy trees, warm firefly glow, "
        "uncluttered open center stage, warm storybook style, no text, no characters, no animals"
    ),
    "sunset": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "warm peach coral and golden hour sky, soft glowing setting sun, "
        "rolling sage meadow hills and silhouetted cozy trees, "
        "uncluttered open center stage, warm storybook style, no text, no characters, no animals"
    ),
    "rain": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "soft misty blue-lavender sky with puffy rain clouds and gentle silver drizzle, "
        "lush rain-fresh emerald rolling hills, cozy storybook trees, "
        "uncluttered open center stage, warm storybook style, no text, no characters, no animals"
    ),
    "indoor": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "cozy warm cream storybook playroom interior, sunlit arched window showing blue sky, "
        "warm pastel wooden floor and wainscoting, uncluttered open center stage, "
        "warm storybook style, no text, no characters, no animals"
    ),
    "garden": (
        "watercolor pastel children's picture book background illustration, vertical 9:16, "
        "bright sunny spring sky, charming pastel garden meadow with blooming flower beds, "
        "low wooden garden fence in distance, cozy leafy hedges, "
        "uncluttered open center stage, warm storybook style, no text, no characters, no animals"
    ),
}


def normalize_bg_slug(raw: str | None) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")
    return cleaned[:64]


def _load_bg_catalog() -> dict[str, Any]:
    if BG_CATALOG_PATH.is_file():
        try:
            data = json.loads(BG_CATALOG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("backgrounds"), dict):
                return data
        except Exception:
            pass
    return {"version": 1, "backgrounds": {}}


def _record_bg_catalog(slug: str, theme: str, prompt: str, uses_ai_plate: bool) -> None:
    if not slug:
        return
    try:
        ASSETS_BG_DIR.mkdir(parents=True, exist_ok=True)
        catalog = _load_bg_catalog()
        bgs = catalog.setdefault("backgrounds", {})
        existing = bgs.get(slug) or {}
        if (
            existing.get("theme") == theme
            and existing.get("prompt") == prompt
            and bool(existing.get("uses_ai_plate")) == bool(uses_ai_plate)
        ):
            return
        bgs[slug] = {
            "slug": slug,
            "theme": theme,
            "prompt": prompt,
            "image_file": f"{slug}.png" if uses_ai_plate else None,
            "uses_ai_plate": bool(uses_ai_plate),
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        }
        BG_CATALOG_PATH.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass


def detect_background_theme(
    stage_setup: str | None = None,
    story: dict[str, Any] | None = None,
    ep: dict[str, Any] | None = None,
    bg_slug: str | None = None,
    bg_prompt: str | None = None,
) -> str:
    """Resolve visual environment theme (`meadow`, `pond`, `canyon`, `night`, `sunset`, `rain`, `indoor`, `garden`)."""

    def _match_theme(txt: str) -> str | None:
        if any(k in txt for k in ("canyon", "gap", "cliff", "mesa", "gorge")):
            return "canyon"
        if any(k in txt for k in ("puddle", "pond", "boat", "lily", "lake", "river")):
            return "pond"
        if any(k in txt for k in ("night", "moon", "star", "firefly", "bedtime", "midnight")):
            return "night"
        if any(k in txt for k in ("sunset", "dusk", "golden_hour", "golden hour")):
            return "sunset"
        if any(k in txt for k in ("rain", "drizzle", "storm", "shower")):
            return "rain"
        if any(k in txt for k in ("indoor", "room", "bedroom", "kitchen", "bakery", "house", "library", "workshop", "classroom", "school", "hallway", "desk", "dining", "closet")):
            return "indoor"
        if any(k in txt for k in ("garden", "flower", "park", "orchard", "greenhouse", "playground")):
            return "garden"
        if any(k in txt for k in ("meadow", "picnic", "cookie", "clover")):
            return "meadow"
        return None

    # Prioritize explicit bg_slug / stage_setup / bg_prompt before falling back to story/episode titles
    for candidate in (
        " ".join(str(x or "") for x in (bg_slug, stage_setup)),
        str(bg_prompt or ""),
        " ".join(str(x or "") for x in ((story or {}).get("bg_slug"), (story or {}).get("bg_prompt"))),
        " ".join(
            str(x or "")
            for x in (
                (story or {}).get("title"),
                (ep or {}).get("title"),
                (ep or {}).get("problem"),
            )
        ),
    ):
        txt = candidate.strip().lower()
        if txt:
            hit = _match_theme(txt)
            if hit:
                return hit

    return "meadow"


def _fetch_cloudflare_backdrop(theme_or_slug: str, cache_path: Path, prompt: str | None = None) -> bytes | None:
    """Optionally generate & cache a theme/custom backdrop via Cloudflare Workers AI."""
    load_zinker_env()
    account_id = get_zinker_setting("ZINKER_CLOUDFLARE_ACCOUNT_ID", "")
    api_token = get_zinker_setting("ZINKER_CLOUDFLARE_API_TOKEN", "")
    if not account_id or not api_token:
        return None

    model = (
        get_zinker_setting("ZINKER_CLOUDFLARE_IMAGE_MODEL", DEFAULT_CLOUDFLARE_IMAGE_MODEL)
        or DEFAULT_CLOUDFLARE_IMAGE_MODEL
    ).lstrip("/")
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    final_prompt = (prompt or "").strip() or THEME_PROMPTS.get(theme_or_slug, THEME_PROMPTS["meadow"])
    if "no text" not in final_prompt.lower():
        final_prompt += ", watercolor pastel children's book style, uncluttered center stage, no text, no characters"

    try:
        import requests

        headers = {
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        }
        payloads = [
            {"prompt": final_prompt, "steps": 4},
            {"prompt": final_prompt},
        ]
        resp = None
        for payload in payloads:
            resp = requests.post(url, headers=headers, json=payload, timeout=30)
            if resp.status_code == 200:
                break
            if resp.status_code != 400:
                return None

        if resp is None or resp.status_code != 200:
            return None

        content_type = (resp.headers.get("content-type") or "").lower()
        img_bytes: bytes | None = None
        if content_type.startswith("image/"):
            img_bytes = resp.content
        else:
            data = resp.json()
            b64_img = (data.get("result") or {}).get("image")
            if isinstance(b64_img, str) and b64_img.strip():
                img_bytes = base64.b64decode(b64_img.strip())

        if img_bytes and len(img_bytes) > 512:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(img_bytes)
            return img_bytes
    except Exception:
        return None
    return None


@lru_cache(maxsize=24)
def _load_backdrop_data_uri(cache_slug: str, theme: str = "meadow", prompt: str = "") -> str:
    """Load cached AI backdrop (or fetch via Cloudflare if keys exist), else ''."""
    safe_slug = normalize_bg_slug(cache_slug) or (theme if theme in THEME_PROMPTS else "meadow")
    cache_path = ASSETS_BG_DIR / f"{safe_slug}.png"
    raw: bytes | None = None

    if cache_path.is_file() and cache_path.stat().st_size > 512:
        try:
            raw = cache_path.read_bytes()
        except OSError:
            raw = None

    if raw is None and not os.environ.get("ZINKER_DISABLE_AI_BG"):
        raw = _fetch_cloudflare_backdrop(theme, cache_path, prompt=prompt)

    resolved_prompt = prompt or THEME_PROMPTS.get(theme, THEME_PROMPTS["meadow"])
    _record_bg_catalog(safe_slug, theme, resolved_prompt, uses_ai_plate=bool(raw))

    if not raw:
        return ""

    mime = "image/jpeg" if raw[:3] == b"\xff\xd8\xff" else "image/png"
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _cloud_svg(cx: float, cy: float, scale: float = 1.0, opacity: float = 0.92) -> str:
    return (
        f'<g transform="translate({cx:.1f}, {cy:.1f}) scale({scale:.3f})" opacity="{opacity:.2f}">'
        f'<ellipse cx="0" cy="14" rx="84" ry="26" fill="#E3F1FC"/>'
        f'<circle cx="-46" cy="4" r="28" fill="#FFFFFF"/>'
        f'<circle cx="-8" cy="-12" r="38" fill="#FFFFFF"/>'
        f'<circle cx="34" cy="-4" r="31" fill="#FFFFFF"/>'
        f'<circle cx="62" cy="10" r="22" fill="#FFFFFF"/>'
        f'<rect x="-56" y="4" width="122" height="24" rx="12" fill="#FFFFFF"/>'
        f'</g>'
    )


def _storybook_tree_svg(
    x: float,
    y: float,
    scale: float = 1.0,
    sway_deg: float = 0.0,
    leaf_main: str = "#8FD18B",
    leaf_hi: str = "#AFE5A8",
    leaf_shade: str = "#73BA72",
) -> str:
    return (
        f'<g transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f}) rotate({sway_deg:.2f})">'
        f'<path d="M -11 0 Q -7 -58 -4 -116 L 10 -116 Q 13 -58 17 0 Z" fill="#A98262"/>'
        f'<path d="M 2 -84 Q 24 -102 36 -118" stroke="#A98262" stroke-width="8" stroke-linecap="round" fill="none"/>'
        f'<circle cx="-36" cy="-138" r="44" fill="{leaf_shade}"/>'
        f'<circle cx="38" cy="-134" r="42" fill="{leaf_shade}"/>'
        f'<circle cx="0" cy="-174" r="54" fill="{leaf_main}"/>'
        f'<circle cx="-18" cy="-152" r="42" fill="{leaf_main}"/>'
        f'<circle cx="22" cy="-150" r="40" fill="{leaf_main}"/>'
        f'<circle cx="-10" cy="-190" r="30" fill="{leaf_hi}" opacity="0.72"/>'
        f'</g>'
    )


def _bush_svg(x: float, y: float, scale: float = 1.0, fill: str = "#85C982", hi: str = "#A5DF9F") -> str:
    return (
        f'<g transform="translate({x:.1f}, {y:.1f}) scale({scale:.3f})">'
        f'<circle cx="-34" cy="-14" r="26" fill="{fill}"/>'
        f'<circle cx="32" cy="-12" r="24" fill="{fill}"/>'
        f'<circle cx="0" cy="-26" r="34" fill="{fill}"/>'
        f'<circle cx="-8" cy="-34" r="18" fill="{hi}" opacity="0.65"/>'
        f'<rect x="-48" y="-12" width="96" height="16" rx="8" fill="{fill}"/>'
        f'</g>'
    )


def _flower_svg(x: float, y: float, petal_color: str = "#FFF2A6", scale: float = 1.0) -> str:
    return (
        f'<g transform="translate({x:.1f}, {y:.1f}) scale({scale:.2f})">'
        f'<line x1="0" y1="0" x2="0" y2="16" stroke="#5EA65B" stroke-width="3" stroke-linecap="round"/>'
        f'<circle cx="-6" cy="-2" r="5" fill="{petal_color}"/>'
        f'<circle cx="6" cy="-2" r="5" fill="{petal_color}"/>'
        f'<circle cx="0" cy="-7" r="5" fill="{petal_color}"/>'
        f'<circle cx="0" cy="4" r="5" fill="{petal_color}"/>'
        f'<circle cx="0" cy="-1.5" r="3.8" fill="#F4B942"/>'
        f'</g>'
    )


def _grass_tuft_svg(x: float, y: float, scale: float = 1.0, color: str = "#68AF63") -> str:
    return (
        f'<path d="M {x - 10 * scale:.1f} {y:.1f} Q {x - 14 * scale:.1f} {y - 20 * scale:.1f} {x - 19 * scale:.1f} {y - 24 * scale:.1f} '
        f'M {x:.1f} {y:.1f} Q {x + 1 * scale:.1f} {y - 24 * scale:.1f} {x + 3 * scale:.1f} {y - 30 * scale:.1f} '
        f'M {x + 9 * scale:.1f} {y:.1f} Q {x + 15 * scale:.1f} {y - 18 * scale:.1f} {x + 21 * scale:.1f} {y - 22 * scale:.1f}" '
        f'stroke="{color}" stroke-width="{3.8 * scale:.1f}" stroke-linecap="round" fill="none"/>'
    )


def _reeds_cluster_svg(x: float, y: float, sway: float = 0.0, flip: int = 1) -> str:
    return (
        f'<g transform="translate({x:.1f}, {y:.1f}) scale({flip}, 1)">'
        f'<path d="M 0 12 Q {-16 + sway:.1f} -48 {-28 + sway * 1.4:.1f} -96" '
        f'stroke="#65A663" stroke-width="6" stroke-linecap="round" fill="none"/>'
        f'<path d="M 10 12 Q {4 + sway * 0.8:.1f} -58 {8 + sway * 1.3:.1f} -118" '
        f'stroke="#559557" stroke-width="5.5" stroke-linecap="round" fill="none"/>'
        f'<path d="M 22 12 Q {28 + sway:.1f} -44 {42 + sway * 1.2:.1f} -86" '
        f'stroke="#73B56F" stroke-width="6" stroke-linecap="round" fill="none"/>'
        f'<rect x="{3 + sway * 1.25:.1f}" y="-114" width="11" height="32" rx="5.5" fill="#9A6B4A"/>'
        f'<rect x="{-32 + sway * 1.3:.1f}" y="-92" width="10" height="26" rx="5" fill="#A97957"/>'
        f'</g>'
    )


def build_storybook_background_svg(
    stage_setup: str | None = None,
    *,
    t: float = 0.0,
    ground_y: float = 1180.0,
    story: dict[str, Any] | None = None,
    ep: dict[str, Any] | None = None,
    bg_slug: str | None = None,
    bg_prompt: str | None = None,
) -> dict[str, Any]:
    """Build rich full-frame 1080x1920 pastel storybook scenery SVG.

    Supports story/scene-independent `bg_slug` + `bg_prompt` (AI cached + SVG palettes:
    `meadow`, `pond`, `canyon`, `night`, `sunset`, `rain`, `indoor`, `garden`).
    Returns dict `{ "theme": str, "bg_slug": str, "svg": str, "uses_ai_plate": bool }`.
    """
    eff_slug = normalize_bg_slug(bg_slug or (story or {}).get("bg_slug"))
    eff_prompt = str(bg_prompt or (story or {}).get("bg_prompt") or "").strip()
    theme = detect_background_theme(
        stage_setup,
        story=story,
        ep=ep,
        bg_slug=eff_slug,
        bg_prompt=eff_prompt,
    )
    cache_slug = eff_slug or theme
    resolved_prompt = eff_prompt or THEME_PROMPTS.get(theme, THEME_PROMPTS["meadow"])
    ai_uri = _load_backdrop_data_uri(cache_slug, theme=theme, prompt=resolved_prompt)

    tau = t * 0.85
    sway_a = math.sin(tau * 1.3) * 1.8
    sway_b = math.cos(tau * 1.1) * 1.6
    reed_sway = math.sin(tau * 1.7) * 5.0
    sun_pulse = 1.0 + 0.04 * math.sin(tau * 1.4)
    ray_rot = (t * 2.5) % 360.0

    # Cloud drift wraps cleanly across 1080px sky
    c1_x = 170.0 + ((t * 14.0) % 1260.0) - 90.0
    c2_x = 580.0 + ((t * 10.0) % 1260.0) - 120.0
    c3_x = 920.0 + ((t * 18.0) % 1260.0) - 180.0
    if c1_x > 1160.0:
        c1_x -= 1260.0
    if c2_x > 1160.0:
        c2_x -= 1260.0
    if c3_x > 1160.0:
        c3_x -= 1260.0

    if theme == "canyon":
        sky_top, sky_mid, sky_bot = "#BDE2FC", "#FCE4CC", "#FFF4DC"
    elif theme == "night":
        sky_top, sky_mid, sky_bot = "#26335E", "#43538A", "#7885B2"
    elif theme == "sunset":
        sky_top, sky_mid, sky_bot = "#FF9E80", "#FFCE99", "#FFF1C9"
    elif theme == "rain":
        sky_top, sky_mid, sky_bot = "#9EB7D0", "#C8DCEA", "#E6EFF7"
    elif theme == "indoor":
        sky_top, sky_mid, sky_bot = "#FFF5E2", "#FBEBD0", "#F6DFBA"
    else:
        sky_top, sky_mid, sky_bot = "#B9E3FD", "#E2F4FF", "#FFF6DF"

    if theme == "night":
        hill_far, hill_mid = "#5E8B7E", "#4B756A"
        fg_top, fg_mid, fg_bot = "#5C8F70", "#4A785D", "#3B614C"
        tree_main, tree_hi, tree_shade = "#5A9371", "#72AB88", "#47785B"
    elif theme == "sunset":
        hill_far, hill_mid = "#D8C5A0", "#B5BA89"
        fg_top, fg_mid, fg_bot = "#97BF78", "#7BA864", "#5F8C4E"
        tree_main, tree_hi, tree_shade = "#87B56C", "#A8CE8A", "#6D9854"
    elif theme == "rain":
        hill_far, hill_mid = "#A9C8BA", "#8AB49E"
        fg_top, fg_mid, fg_bot = "#81BA84", "#6AA671", "#548D5C"
        tree_main, tree_hi, tree_shade = "#6FB078", "#8EC895", "#589461"
    else:
        hill_far, hill_mid = "#CBE8CE", "#B2DFAB"
        fg_top, fg_mid, fg_bot = "#A7DC92", "#8CCB7A", "#6EB461"
        tree_main, tree_hi, tree_shade = "#8FD18B", "#AFE5A8", "#73BA72"

    parts: list[str] = [
        '<defs>',
        '<linearGradient id="sb-sky-grad" x1="0" y1="0" x2="0" y2="1">',
        f'<stop offset="0%" stop-color="{sky_top}"/>',
        f'<stop offset="58%" stop-color="{sky_mid}"/>',
        f'<stop offset="100%" stop-color="{sky_bot}"/>',
        '</linearGradient>',
        '<radialGradient id="sb-sun-glow" cx="50%" cy="50%" r="50%">',
        '<stop offset="0%" stop-color="#FFE680" stop-opacity="0.85"/>',
        '<stop offset="55%" stop-color="#FFE99E" stop-opacity="0.35"/>',
        '<stop offset="100%" stop-color="#FFF5CC" stop-opacity="0"/>',
        '</radialGradient>',
        '<linearGradient id="sb-meadow-grad" x1="0" y1="0" x2="0" y2="1">',
        f'<stop offset="0%" stop-color="{fg_top}"/>',
        f'<stop offset="35%" stop-color="{fg_mid}"/>',
        f'<stop offset="100%" stop-color="{fg_bot}"/>',
        '</linearGradient>',
        '<linearGradient id="sb-canyon-gorge" x1="0" y1="0" x2="0" y2="1">',
        '<stop offset="0%" stop-color="#FCE4C8"/>',
        '<stop offset="55%" stop-color="#F2C8A4"/>',
        '<stop offset="100%" stop-color="#DCA27D"/>',
        '</linearGradient>',
        '<linearGradient id="sb-cliff-grad" x1="0" y1="0" x2="0" y2="1">',
        '<stop offset="0%" stop-color="#E7BA98"/>',
        '<stop offset="45%" stop-color="#D7A17E"/>',
        '<stop offset="100%" stop-color="#BD8261"/>',
        '</linearGradient>',
        '<linearGradient id="sb-ai-vignette" x1="0" y1="0" x2="0" y2="1">',
        f'<stop offset="0%" stop-color="{sky_top}" stop-opacity="0.45"/>',
        '<stop offset="52%" stop-color="#FFF8E8" stop-opacity="0.22"/>',
        '<stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.10"/>',
        '</linearGradient>',
        '</defs>',
        f'<rect x="0" y="0" width="1080" height="1920" fill="url(#sb-sky-grad)"/>',
    ]

    if ai_uri:
        parts.append(
            f'<image href="{ai_uri}" x="0" y="0" width="1080" height="1920" '
            f'preserveAspectRatio="xMidYMid slice" opacity="0.56"/>'
        )
        parts.append('<rect x="0" y="0" width="1080" height="1920" fill="url(#sb-ai-vignette)"/>')

    if theme == "indoor":
        if not ai_uri:
            hint = f"{eff_slug} {eff_prompt} {stage_setup or ''}".lower()
            if any(k in hint for k in ("classroom", "school", "exam", "desk", "class")):
                # Pastel classroom chalkboard, wall clock & sunny side window
                clock_ang = (t * 24.0) % 360.0
                parts.append(
                    f'<g opacity="0.92">'
                    f'<rect x="190" y="340" width="520" height="260" rx="14" fill="#3F7856" stroke="#C89B6E" stroke-width="14"/>'
                    f'<line x1="230" y1="596" x2="670" y2="596" stroke="#E0BA8E" stroke-width="10" stroke-linecap="round"/>'
                    f'<text x="235" y="405" font-family="Trebuchet MS, Arial, sans-serif" font-weight="800" font-size="28" fill="#E8F5E9" opacity="0.8">A+ QUIZ!</text>'
                    f'<circle cx="855" cy="405" r="56" fill="#FFFFFF" stroke="#B68B60" stroke-width="10"/>'
                    f'<line x1="855" y1="405" x2="855" y2="372" stroke="#111318" stroke-width="5" stroke-linecap="round"/>'
                    f'<g transform="translate(855, 405) rotate({clock_ang:.1f})"><line x1="0" y1="0" x2="28" y2="0" stroke="#E74C3C" stroke-width="4" stroke-linecap="round"/></g>'
                    f'</g>'
                )
            elif any(k in hint for k in ("kitchen", "microwave", "dinner", "fry", "cookie", "jar")):
                # Cozy kitchen tile wainscot & warm cabinet/window silhouette
                parts.append(
                    f'<g opacity="0.90">'
                    f'<rect x="105" y="300" width="230" height="270" rx="18" fill="#BDE6FF" stroke="#E0B98E" stroke-width="12"/>'
                    f'<line x1="220" y1="300" x2="220" y2="570" stroke="#E0B98E" stroke-width="8"/>'
                    f'<line x1="105" y1="435" x2="335" y2="435" stroke="#E0B98E" stroke-width="8"/>'
                    f'<rect x="520" y="310" width="430" height="190" rx="16" fill="#F2D7B6" stroke="#D2A77A" stroke-width="8"/>'
                    f'<line x1="735" y1="310" x2="735" y2="500" stroke="#D2A77A" stroke-width="6"/>'
                    f'</g>'
                )
            else:
                # Cozy storybook bedroom/hallway with arched sunlit window & closet/door frame
                parts.append(
                    f'<g opacity="0.90">'
                    f'<rect x="110" y="290" width="240" height="310" rx="120" fill="#BDE6FF" stroke="#E0B98E" stroke-width="14"/>'
                    f'<ellipse cx="205" cy="400" rx="52" ry="18" fill="#FFFFFF" opacity="0.9"/>'
                    f'<line x1="230" y1="290" x2="230" y2="600" stroke="#E0B98E" stroke-width="10"/>'
                    f'<line x1="110" y1="455" x2="350" y2="455" stroke="#E0B98E" stroke-width="10"/>'
                    f'<rect x="740" y="420" width="210" height="{ground_y - 420:.1f}" rx="12" fill="#EBD0AC" stroke="#C99F72" stroke-width="10"/>'
                    f'<circle cx="775" cy="790" r="10" fill="#C99F72"/>'
                    f'</g>'
                )
        parts.append(f'<rect x="0" y="{ground_y - 12:.1f}" width="1080" height="{1920 - ground_y + 12:.1f}" fill="#E6C39B"/>')
        parts.append(f'<rect x="0" y="{ground_y - 18:.1f}" width="1080" height="16" fill="#D4AA7D"/>')
        for fy in (ground_y + 70, ground_y + 190, ground_y + 340, ground_y + 520):
            parts.append(f'<line x1="0" y1="{fy:.1f}" x2="1080" y2="{fy:.1f}" stroke="#CFA274" stroke-width="4" opacity="0.65"/>')
        return {
            "theme": theme,
            "bg_slug": cache_slug,
            "svg": "".join(parts),
            "uses_ai_plate": bool(ai_uri),
        }

    if theme == "night":
        # Crescent moon + soft twinkling stars
        parts.append(
            '<g transform="translate(945, 275)">'
            '<circle cx="0" cy="0" r="88" fill="#FFF2B2" opacity="0.22"/>'
            '<path d="M -18 -46 A 46 46 0 1 0 38 28 A 36 36 0 1 1 -18 -46 Z" fill="#FFF3B0"/>'
            '</g>'
        )
        for sx, sy, sr in ((180, 290, 5), (340, 360, 4), (490, 260, 5.5), (670, 320, 4), (805, 410, 4.5), (140, 470, 3.8)):
            tw = 0.55 + 0.4 * math.sin(tau * 2.0 + sx * 0.02)
            parts.append(f'<circle cx="{sx}" cy="{sy}" r="{sr}" fill="#FFF6C4" opacity="{tw:.2f}"/>')
    elif theme != "rain":
        # Warm Sun + gentle sunrays at top-right (or lower golden sun for sunset)
        sun_x = 955.0
        sun_y = 660.0 if theme == "sunset" else 268.0
        parts.append(
            f'<g transform="translate({sun_x:.1f}, {sun_y:.1f}) scale({sun_pulse:.3f})">'
            f'<circle cx="0" cy="0" r="145" fill="url(#sb-sun-glow)"/>'
        )
        parts.append(f'<g transform="rotate({ray_rot:.1f})" opacity="0.38">')
        for i in range(8):
            ang = i * 45.0
            parts.append(
                f'<polygon points="-10,-72 10,-72 18,-132 -18,-132" fill="#FFE380" transform="rotate({ang:.0f})"/>'
            )
        parts.append('</g>')
        parts.append('<circle cx="0" cy="0" r="54" fill="#FFE074" stroke="#FFF4BE" stroke-width="6"/>')
        parts.append('</g>')

    # Fluffy drifting clouds
    cloud_op = 0.45 if theme == "night" else 0.90
    parts.append(_cloud_svg(c1_x, 315.0, scale=0.95, opacity=cloud_op))
    parts.append(_cloud_svg(c2_x, 425.0, scale=0.78, opacity=cloud_op * 0.94))
    parts.append(_cloud_svg(c3_x, 290.0, scale=0.66, opacity=cloud_op * 0.90))

    if theme == "rain":
        rain_shift = (t * 220.0) % 120.0
        parts.append('<g stroke="#B8D4EE" stroke-width="3.5" stroke-linecap="round" opacity="0.55">')
        for rx in range(80, 1060, 95):
            for ry in range(340, 1140, 140):
                y_pos = ry + rain_shift
                parts.append(f'<line x1="{rx}" y1="{y_pos:.1f}" x2="{rx - 14}" y2="{y_pos + 36:.1f}"/>')
        parts.append('</g>')

    if theme == "canyon":
        # Distant pastel mesas
        parts.append(
            f'<path d="M 0 {ground_y - 110:.1f} L 0 {ground_y - 240:.1f} L 195 {ground_y - 240:.1f} '
            f'L 255 {ground_y - 165:.1f} L 460 {ground_y - 165:.1f} Q 610 {ground_y - 210:.1f} 780 {ground_y - 185:.1f} '
            f'L 840 {ground_y - 255:.1f} L 1080 {ground_y - 255:.1f} L 1080 {ground_y - 110:.1f} Z" '
            f'fill="#ECCEC0" opacity="0.82"/>'
        )
        # Mid warm sandstone ridge
        parts.append(
            f'<path d="M 0 {ground_y:.1f} Q 210 {ground_y - 130:.1f} 430 {ground_y - 65:.1f} '
            f'Q 600 {ground_y - 20:.1f} 780 {ground_y - 80:.1f} Q 940 {ground_y - 135:.1f} 1080 {ground_y - 75:.1f} '
            f'L 1080 {ground_y:.1f} Z" fill="#E6BC9F" opacity="0.88"/>'
        )
        # Cozy trees/shrubs flanking outside the central stage action
        parts.append(_storybook_tree_svg(72.0, ground_y + 4.0, scale=0.88, sway_deg=sway_a, leaf_main="#95CE8A", leaf_hi="#B5E3A8", leaf_shade="#7AB672"))
        parts.append(_bush_svg(152.0, ground_y + 2.0, scale=0.85, fill="#93CB89", hi="#B2E1A8"))
        parts.append(_storybook_tree_svg(1005.0, ground_y + 4.0, scale=0.92, sway_deg=sway_b, leaf_main="#95CE8A", leaf_hi="#B5E3A8", leaf_shade="#7AB672"))
        parts.append(_bush_svg(918.0, ground_y + 2.0, scale=0.82, fill="#8DC583", hi="#AEE0A4"))

        # Deep sunlit canyon gorge across full lower height (gap at x=445..735)
        parts.append(f'<rect x="0" y="{ground_y:.1f}" width="1080" height="{1920 - ground_y:.1f}" fill="url(#sb-canyon-gorge)"/>')
        # Distant hazy cliff silhouettes inside the gorge
        parts.append(
            f'<path d="M 430 {ground_y + 160:.1f} L 535 {ground_y + 210:.1f} L 635 {ground_y + 180:.1f} '
            f'L 750 {ground_y + 150:.1f} L 750 1920 L 430 1920 Z" fill="#E5B795" opacity="0.55"/>'
        )
        # Left canyon cliff mass (x=0..445 at top, sloping slightly inward like canyon_gap)
        parts.append(
            f'<path d="M 0 {ground_y:.1f} L 445 {ground_y:.1f} L 464 {ground_y + 52:.1f} '
            f'L 482 {ground_y + 122:.1f} L 470 1920 L 0 1920 Z" fill="url(#sb-cliff-grad)"/>'
        )
        # Right canyon cliff mass (x=735..1080 at top)
        parts.append(
            f'<path d="M 735 {ground_y:.1f} L 1080 {ground_y:.1f} L 1080 1920 L 705 1920 '
            f'L 698 {ground_y + 122:.1f} L 716 {ground_y + 52:.1f} Z" fill="url(#sb-cliff-grad)"/>'
        )
        # Sedimentary pastel strata bands on left & right cliffs
        parts.append(f'<path d="M 0 {ground_y + 115:.1f} Q 220 {ground_y + 95:.1f} 475 {ground_y + 130:.1f} L 473 {ground_y + 180:.1f} Q 220 {ground_y + 150:.1f} 0 {ground_y + 170:.1f} Z" fill="#C98E6D" opacity="0.45"/>')
        parts.append(f'<path d="M 702 {ground_y + 130:.1f} Q 890 {ground_y + 105:.1f} 1080 {ground_y + 120:.1f} L 1080 {ground_y + 175:.1f} Q 890 {ground_y + 160:.1f} 703 {ground_y + 185:.1f} Z" fill="#C98E6D" opacity="0.45"/>')
        parts.append(f'<path d="M 0 {ground_y + 420:.1f} Q 230 {ground_y + 390:.1f} 470 {ground_y + 435:.1f} L 470 1920 L 0 1920 Z" fill="#AE7355" opacity="0.32"/>')
        parts.append(f'<path d="M 706 {ground_y + 435:.1f} Q 890 {ground_y + 400:.1f} 1080 {ground_y + 425:.1f} L 1080 1920 L 705 1920 Z" fill="#AE7355" opacity="0.32"/>')
        # Sunny grassy turf rims along cliff tops
        parts.append(f'<rect x="0" y="{ground_y - 6:.1f}" width="446" height="22" rx="8" fill="#A5D98E"/>')
        parts.append(f'<rect x="734" y="{ground_y - 6:.1f}" width="346" height="22" rx="8" fill="#A5D98E"/>')
        parts.append(_grass_tuft_svg(95.0, ground_y + 4.0, 0.9))
        parts.append(_grass_tuft_svg(320.0, ground_y + 5.0, 0.8))
        parts.append(_grass_tuft_svg(820.0, ground_y + 5.0, 0.85))
        parts.append(_flower_svg(135.0, ground_y + 26.0, "#FFF2A6", 1.1))
        parts.append(_flower_svg(870.0, ground_y + 24.0, "#FFD1DC", 1.1))

    else:
        # Distant soft pastel meadow hills
        parts.append(
            f'<path d="M 0 {ground_y:.1f} L 0 {ground_y - 165:.1f} '
            f'Q 240 {ground_y - 265:.1f} 520 {ground_y - 175:.1f} '
            f'Q 810 {ground_y - 85:.1f} 1080 {ground_y - 195:.1f} L 1080 {ground_y:.1f} Z" '
            f'fill="{hill_far}" opacity="0.86"/>'
        )
        # Mid rolling sunlit meadow hill
        parts.append(
            f'<path d="M 0 {ground_y:.1f} L 0 {ground_y - 95:.1f} '
            f'Q 260 {ground_y - 155:.1f} 540 {ground_y - 92:.1f} '
            f'Q 820 {ground_y - 30:.1f} 1080 {ground_y - 115:.1f} L 1080 {ground_y:.1f} Z" '
            f'fill="{hill_mid}" opacity="0.92"/>'
        )
        # Cozy storybook trees & bushes framing the left/right edges
        parts.append(_storybook_tree_svg(74.0, ground_y + 4.0, scale=0.95, sway_deg=sway_a, leaf_main=tree_main, leaf_hi=tree_hi, leaf_shade=tree_shade))
        parts.append(_bush_svg(166.0, ground_y + 4.0, scale=0.88, fill=tree_main, hi=tree_hi))
        parts.append(_storybook_tree_svg(1004.0, ground_y + 4.0, scale=1.02, sway_deg=sway_b, leaf_main=tree_main, leaf_hi=tree_hi, leaf_shade=tree_shade))
        parts.append(_bush_svg(908.0, ground_y + 4.0, scale=0.90, fill=tree_main, hi=tree_hi))

        if theme == "garden":
            # Charming white picket garden fence across background
            parts.append(f'<rect x="200" y="{ground_y - 54:.1f}" width="680" height="8" rx="3" fill="#FFFDF7" opacity="0.82"/>')
            for fx_p in range(215, 875, 42):
                parts.append(f'<path d="M {fx_p} {ground_y:.1f} L {fx_p} {ground_y - 66:.1f} L {fx_p + 12} {ground_y - 80:.1f} L {fx_p + 24} {ground_y - 66:.1f} L {fx_p + 24} {ground_y:.1f} Z" fill="#FFFDF7" opacity="0.88"/>')

        # Lush foreground rolling meadow (y=ground_y..1920)
        parts.append(
            f'<path d="M 0 {ground_y - 8:.1f} Q 270 {ground_y - 28:.1f} 540 {ground_y - 10:.1f} '
            f'Q 810 {ground_y + 8:.1f} 1080 {ground_y - 14:.1f} L 1080 1920 L 0 1920 Z" '
            f'fill="url(#sb-meadow-grad)"/>'
        )
        # Soft rolling foreground contour wave in lower third
        parts.append(
            f'<path d="M 0 {ground_y + 165:.1f} Q 340 {ground_y + 115:.1f} 690 {ground_y + 175:.1f} '
            f'Q 900 {ground_y + 210:.1f} 1080 {ground_y + 160:.1f} L 1080 1920 L 0 1920 Z" '
            f'fill="{fg_bot}" opacity="0.55"/>'
        )

        # Contextual pond water sheen & swaying reeds/cattails
        if theme == "pond":
            parts.append(
                f'<ellipse cx="540" cy="{ground_y + 14:.1f}" rx="390" ry="52" '
                f'fill="#BCE6FA" opacity="0.52"/>'
            )
            parts.append(_reeds_cluster_svg(152.0, ground_y + 10.0, sway=reed_sway, flip=1))
            parts.append(_reeds_cluster_svg(928.0, ground_y + 10.0, sway=-reed_sway, flip=-1))

        # Grass tufts & scattered tiny pastel wildflowers
        for gx, gy, gs in (
            (92.0, ground_y + 38.0, 1.0),
            (235.0, ground_y + 72.0, 0.85),
            (845.0, ground_y + 68.0, 0.9),
            (980.0, ground_y + 44.0, 1.0),
            (180.0, 1740.0, 1.15),
            (540.0, 1790.0, 1.05),
            (890.0, 1720.0, 1.1),
        ):
            parts.append(_grass_tuft_svg(gx, gy, gs))

        flower_list = [
            (130.0, ground_y + 52.0, "#FFF4B2"),
            (290.0, ground_y + 92.0, "#FFD6E0"),
            (795.0, ground_y + 88.0, "#FFFFFF"),
            (945.0, ground_y + 58.0, "#FFF4B2"),
            (260.0, 1725.0, "#FFD6E0"),
            (465.0, 1815.0, "#FFFFFF"),
            (725.0, 1775.0, "#FFF4B2"),
            (930.0, 1755.0, "#FFD6E0"),
        ]
        if theme == "garden":
            flower_list.extend([
                (385.0, ground_y + 48.0, "#FFB3C6"),
                (540.0, ground_y + 55.0, "#FFF4B2"),
                (685.0, ground_y + 46.0, "#CDEAC0"),
            ])
        for fx, fy, fc in flower_list:
            parts.append(_flower_svg(fx, fy, fc, scale=1.15))

    return {
        "theme": theme,
        "bg_slug": cache_slug,
        "svg": "".join(parts),
        "uses_ai_plate": bool(ai_uri),
    }
