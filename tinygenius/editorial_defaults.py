"""Default story categories, critic presets and editorial rules."""

import copy
from pathlib import Path
from typing import Any

# --- Single source of truth for Tiny Genius transparent mascot assets (Series 4-6 ONLY) ---
MASCOT_DIR = Path(__file__).resolve().parent / "assets" / "mascot"
MASCOT_FILES: tuple[str, ...] = (
    "content_creator.png",
    "eureka.png",
    "explaining.png",
    "magnifying.png",
    "shocked.png",
    "thinking.png",
    "thumbs_up.png",
    "waving.png",
)
MASCOT_MOOD_ALIASES: dict[str, str] = {
    "content_creator": "content_creator.png",
    "creator": "content_creator.png",
    "filming": "content_creator.png",
    "waving": "waving.png",
    "wave": "waving.png",
    "intro": "waving.png",
    "hello": "waving.png",
    "explaining": "explaining.png",
    "explain": "explaining.png",
    "default": "explaining.png",
    "space": "explaining.png",
    "space_cosmos": "explaining.png",
    "eureka": "eureka.png",
    "aha": "eureka.png",
    "discovery": "eureka.png",
    "science": "eureka.png",
    "science_mysteries": "eureka.png",
    "math": "eureka.png",
    "magical_math": "eureka.png",
    "ganitam": "eureka.png",
    "magnifying": "magnifying.png",
    "investigate": "magnifying.png",
    "curious": "magnifying.png",
    "clue": "magnifying.png",
    "shocked": "shocked.png",
    "surprised": "shocked.png",
    "wow": "shocked.png",
    "thinking": "thinking.png",
    "quiz": "thinking.png",
    "guess": "thinking.png",
    "question": "thinking.png",
    "thumbs_up": "thumbs_up.png",
    "success": "thumbs_up.png",
    "done": "thumbs_up.png",
    "outro": "thumbs_up.png",
    "summary": "thumbs_up.png",
}
_DEFAULT_MASCOT_FALLBACKS: tuple[str, ...] = (
    "explaining.png",
    "eureka.png",
    "waving.png",
)


def resolve_mascot_path(
    mood_or_name: str | None = None,
    *,
    mascot_dir: Path | None = None,
) -> Path | None:
    """Resolve a mood, series key, or filename safely inside `MASCOT_DIR` (or None if missing)."""
    base_dir = (Path(mascot_dir) if mascot_dir is not None else MASCOT_DIR).resolve()
    if not base_dir.is_dir():
        return None
    raw = str(mood_or_name or "").strip().lower()
    candidates: list[str] = []
    if raw:
        normalized = raw.replace("\\", "/")
        if "/" not in normalized and ".." not in normalized:
            stem = normalized[:-4] if normalized.endswith(".png") else normalized
            if normalized in MASCOT_FILES:
                candidates.append(normalized)
            elif stem in MASCOT_MOOD_ALIASES:
                candidates.append(MASCOT_MOOD_ALIASES[stem])
        if not candidates:
            if any(tok in raw for tok in ("math", "science", "ganitam", "eureka")):
                candidates.extend(("eureka.png", "explaining.png", "waving.png"))
            elif any(tok in raw for tok in ("space", "cosmos", "rocket", "isro")):
                candidates.extend(("explaining.png", "waving.png", "eureka.png"))
            elif any(tok in raw for tok in ("quiz", "guess", "think")):
                candidates.append("thinking.png")
            elif any(tok in raw for tok in ("shock", "wow", "surpris")):
                candidates.append("shocked.png")
            elif any(tok in raw for tok in ("clue", "search", "magnif", "curio")):
                candidates.append("magnifying.png")
            elif any(tok in raw for tok in ("thumb", "outro", "summary", "done")):
                candidates.append("thumbs_up.png")
            elif any(tok in raw for tok in ("creat", "film", "camera")):
                candidates.append("content_creator.png")
    for fname in _DEFAULT_MASCOT_FALLBACKS:
        if fname not in candidates:
            candidates.append(fname)
    for fname in candidates:
        cand = (base_dir / fname).resolve()
        if cand.parent == base_dir and cand.is_file():
            return cand
    return None


def validate_mascot_assets(
    mascot_dir: Path | None = None,
) -> tuple[list[str], list[str]]:
    """Verify all 8 canonical mascot PNGs exist, decode as RGBA, and contain transparent pixels."""
    from PIL import Image

    base_dir = (Path(mascot_dir) if mascot_dir is not None else MASCOT_DIR).resolve()
    ok: list[str] = []
    errors: list[str] = []
    for fname in MASCOT_FILES:
        cand = (base_dir / fname).resolve()
        if cand.parent != base_dir or not cand.is_file():
            errors.append(f"missing {fname}")
            continue
        try:
            with Image.open(cand) as im:
                if im.mode != "RGBA":
                    errors.append(f"{fname} mode={im.mode} (expected RGBA)")
                    continue
                if im.width <= 0 or im.height <= 0:
                    errors.append(f"{fname} empty size={im.size}")
                    continue
                alpha_extrema = im.getchannel("A").getextrema()
                if not alpha_extrema or alpha_extrema[0] >= 255:
                    errors.append(f"{fname} has no transparent pixels (alpha min={alpha_extrema})")
                    continue
            ok.append(fname)
        except Exception as exc:
            errors.append(f"{fname} unreadable ({type(exc).__name__}: {exc})")
    return ok, errors

# --- Single source of truth for script pacing (generator prompt, critic prompt, micro-critic targets) ---
SCRIPT_SPEC: dict[str, Any] = {
    "scenes": 10,
    "min_scenes": 7,
    "max_scenes": 12,
    "target_scenes": (10, 12),
    "duration_sec": (25, 36),
    "total_words": (48, 82),
    "words_per_scene": (4, 9),
    "beat_seconds": (2.2, 3.2),
}


STORYTELLING_SERIES_KEYS = (
    "devotional_stories",
    "indian_history_wonders",
    "animals_inventions",
)
EXPLAINER_SERIES_KEYS = (
    "science_mysteries",
    "space_cosmos",
    "magical_math",
)
ALL_SERIES_KEYS = STORYTELLING_SERIES_KEYS + EXPLAINER_SERIES_KEYS
REQUIRED_HOOK_FRAMEWORKS = (
    "curiosity_gap",
    "impossible_number",
    "story_reversal",
    "myth_buster",
)
REQUIRED_RETENTION_RULES = (
    "zero_sec_hook",
    "caption_pacing",
    "visual_cut_rhythm",
    "open_curiosity_loop",
)
REQUIRED_WEIGHT_KEYS = (
    "hook_strength",
    "clarity_for_ages_5_11",
    "visual_specificity",
    "retention_pacing",
)
REQUIRED_MICRO_CRITICS = (
    "zero_sec_hook_punch",
    "caption_pop_rhythm",
    "age_4_10_clarity",
    "simple_words",
    "visual_mascot_framing",
    "open_curiosity_loop",
    "seo_title_tag_hygiene",
)
VALID_CRITIC_SEVERITIES = ("critical", "high", "medium", "low")

DEFAULT_MICRO_CRITICS: dict[str, Any] = {
    "zero_sec_hook_punch": {
        "label": "0.0s Hook Punch",
        "dimension": "hook_strength",
        "enabled": True,
        "severity": "critical",
        "weight": 0.22,
        "max_words": 18,
        "rule": "Open Scene 1 at 0.0s in warm spoken Telugu (`తెలుగు` + Tenglish `subtitle_tenglish`) with a punchy curiosity question ending with '?' in <= 18 words. Zero greetings or slow intros.",
        "checks": [
            "Scene 1 opens with a direct curiosity question ending with '?'",
            "Scene 1 hook <= 18 words",
            "Zero greeting or banned Telugu/Tenglish/English slow opener",
        ],
    },
    "caption_pop_rhythm": {
        "label": "Storytelling Rhythm & Pop Captions",
        "dimension": "retention_pacing",
        "enabled": True,
        "severity": "high",
        "weight": 0.18,
        "target_scene_words": list(SCRIPT_SPEC["words_per_scene"]),
        "target_total_words": list(SCRIPT_SPEC["total_words"]),
        "target_scenes": list(SCRIPT_SPEC["target_scenes"]),
        "min_scenes": int(SCRIPT_SPEC["min_scenes"]),
        "rule": (
            "Mix short 3-5 word tension/punch lines with 6-9 word Telugu story beats "
            "(48-82 words total across 10-12 rapid visual scenes, ~2.2-3.2s per beat; min 7 scenes legacy) "
            "paired with clean Tenglish `subtitle_tenglish` — never dry textbook definitions."
        ),
        "checks": [
            "Rhythmic sentence contrast (includes >=1 short punch line <=5 words)",
            "48-82 total script words across 10-12 rapid visual scenes (min 7 legacy)",
            "Active Telugu daily-life storytelling with matching Tenglish subtitles",
        ],
    },
    "age_4_10_clarity": {
        "label": "Age 4-10 Clarity",
        "dimension": "clarity_for_ages_5_11",
        "enabled": True,
        "severity": "high",
        "weight": 0.18,
        "max_avg_word_len": 5.6,
        "rule": "Use Telugu daily-life kid scale anchors (Amma kitchen idli/dosa, school bus, gully cricket field, auto rickshaw) and natural spoken Telugu + clear Tenglish subtitles ages 4-10 understand immediately.",
        "checks": [
            "Clear age 4-10 spoken Telugu/Tenglish vocabulary",
            "Non-empty `subtitle_tenglish` provided for every Telugu script scene",
            "Kid-friendly & Telugu family-safe tone",
        ],
    },
    "simple_words": {
        "label": "Simple Everyday Words",
        "dimension": "clarity_for_ages_5_11",
        "enabled": True,
        "severity": "high",
        "weight": 0.16,
        "min_word_chars": 12,
        "rule": "Use natural everyday spoken Telugu (`తెలుగు`) and Tenglish words kids and parents hear at home in AP/Telangana. NEVER use stiff bookish Sanskritized prose or dense English textbook jargon.",
        "checks": [
            "Zero stiff textbook or heavy academic jargon words",
            "Natural spoken Telugu + easy-to-read Tenglish subtitles",
            "Everyday AP/Telangana home and school vocabulary",
        ],
    },
    "visual_mascot_framing": {
        "label": "Visual & Lady Mascot Framing",
        "dimension": "visual_specificity",
        "enabled": True,
        "severity": "critical",
        "weight": 0.18,
        "safe_zone": "x=120..1176, y=280..1140",
        "rule": "Enforce Lady Mascot OFF on storytelling tracks (Series 1-3) and Mascot ON + diagram safe zone (x=120..1176, y=280..1140) on explainers (Series 4-6) across 10-12 rapid distinct visual cuts.",
        "checks": [
            "Series mascot policy strictly enforced",
            "Explainers keep diagrams inside safe zone",
            "Zero cluttered baked-in text on storybook art",
        ],
    },
    "open_curiosity_loop": {
        "label": "Open Curiosity Loop",
        "dimension": "retention_pacing",
        "enabled": True,
        "severity": "medium",
        "weight": 0.12,
        "rule": "Close the final scene (Scene 10-12, or Scene 7 in legacy scripts) with a memorable Telugu takeaway plus an open curiosity question ('?') that sparks comments and rewatches.",
        "checks": [
            "Final scene ends with an open '?' question",
            "Memorable takeaway included before signoff",
            "No dead-end 'like and subscribe' filler",
        ],
    },
    "seo_title_tag_hygiene": {
        "label": "SEO Title & Tag Hygiene",
        "dimension": "hook_strength",
        "enabled": True,
        "severity": "high",
        "weight": 0.12,
        "max_title_chars": 75,
        "max_tags_bytes": 460,
        "min_tags_count": 4,
        "rule": "Keep youtube_title <= 75 chars ending in #shorts, and maintain >= 4 clean youtube_tags with joined length <= 460 bytes.",
        "checks": [
            "youtube_title <= 75 characters",
            "youtube_title ends with #shorts",
            "youtube_tags >= 4 items and <= 460 bytes",
        ],
    },
}

DEFAULT_CRITIC_PRESETS: dict[str, Any] = {
    "viral_hook_focus": {
        "label": "Viral Hook Focus",
        "description": "Prioritizes 0.0s scroll-stopping hooks, tight pop captions, and high-retention loops.",
        "min_score": 85,
        "weights": {
            "hook_strength": 0.40,
            "clarity_for_ages_5_11": 0.20,
            "visual_specificity": 0.20,
            "retention_pacing": 0.20,
        },
        "micro_weights": {
            "zero_sec_hook_punch": 0.28,
            "caption_pop_rhythm": 0.18,
            "age_4_10_clarity": 0.08,
            "simple_words": 0.12,
            "visual_mascot_framing": 0.12,
            "open_curiosity_loop": 0.14,
            "seo_title_tag_hygiene": 0.08,
        },
    },
    "kid_safe_storyteller": {
        "label": "Kid-Safe Storyteller",
        "description": "Maximizes warm age 4-10 clarity, storybook framing, and strict Lady Mascot OFF safety on Series 1-3.",
        "min_score": 82,
        "weights": {
            "hook_strength": 0.25,
            "clarity_for_ages_5_11": 0.35,
            "visual_specificity": 0.25,
            "retention_pacing": 0.15,
        },
        "micro_weights": {
            "zero_sec_hook_punch": 0.16,
            "caption_pop_rhythm": 0.10,
            "age_4_10_clarity": 0.22,
            "simple_words": 0.16,
            "visual_mascot_framing": 0.20,
            "open_curiosity_loop": 0.08,
            "seo_title_tag_hygiene": 0.08,
        },
    },
    "stem_explainer": {
        "label": "STEM Explainer",
        "description": "Focuses on Lady Mascot + SVG diagram safe zones (x=120..1176, y=280..1140) and crystal-clear kid analogies.",
        "min_score": 84,
        "weights": {
            "hook_strength": 0.25,
            "clarity_for_ages_5_11": 0.25,
            "visual_specificity": 0.35,
            "retention_pacing": 0.15,
        },
        "micro_weights": {
            "zero_sec_hook_punch": 0.18,
            "caption_pop_rhythm": 0.12,
            "age_4_10_clarity": 0.18,
            "simple_words": 0.14,
            "visual_mascot_framing": 0.24,
            "open_curiosity_loop": 0.07,
            "seo_title_tag_hygiene": 0.07,
        },
    },
}

DEFAULT_BRAIN: dict[str, Any] = {
    "version": "1.0.0",
    "updated_at": "2026-12-07T22:20:00+05:30",
    "active_strategy": "groq:openai/gpt-oss-120b",
    "hook_frameworks": {
        "curiosity_gap": {
            "label": "Curiosity Gap",
            "formula": "Open an irresistible unanswered question or hidden paradox in the first 3 seconds without giving away the twist.",
            "example": "Why does a giant river from heaven land gently on Earth without flooding a single village?",
            "best_for": ["devotional_stories", "science_mysteries", "space_cosmos"],
            "enabled": True,
        },
        "impossible_number": {
            "label": "Impossible Number",
            "formula": "Lead with a jaw-dropping number, speed, or scale contrast kids can picture instantly.",
            "example": "A 10-year-old boy added every number from 1 to 100 in FIVE seconds—before his teacher even sat down!",
            "best_for": ["magical_math", "space_cosmos", "indian_history_wonders", "animals_inventions"],
            "enabled": True,
        },
        "story_reversal": {
            "label": "Story Reversal",
            "formula": "Start mid-action where the underdog or unexpected character flips everyone's assumption.",
            "example": "Kartikeya flew around the whole Earth in a flash—yet Little Ganesha won the race without leaving home!",
            "best_for": ["devotional_stories", "indian_history_wonders", "magical_math"],
            "enabled": True,
        },
        "myth_buster": {
            "label": "Myth Buster",
            "formula": "Challenge a common everyday assumption kids believe and reveal the hidden truth right away.",
            "example": "Cold things sink—so why doesn't a winter lake freeze solid from the bottom up and trap the fish?",
            "best_for": ["science_mysteries", "animals_inventions", "space_cosmos"],
            "enabled": True,
        },
    },
    "retention_rules": {
        "zero_sec_hook": {
            "label": "0.0s Question Hook Rule",
            "rule": "Start speaking immediately at 0.0s in natural Telugu with an engaging curiosity question ending with '?'. Zero greetings like 'Namaskaram' or 'Hello pillalu'.",
            "max_hook_words": 18,
            "enabled": True,
        },
        "caption_pacing": {
            "label": "1-2 Word Pop Caption Pacing",
            "rule": "Write crisp, rhythmic spoken Telugu beats (4-9 words/scene, 48-82 words total across 10-12 rapid scenes) paired with matching 1-2 word pop-ready Tenglish `subtitle_tenglish` so Shorts stay 25-36s.",
            "target_words_per_caption": "1-2",
            "target_scene_words": [4, 9],
            "target_total_words": [48, 82],
            "target_scenes": [10, 12],
            "min_scenes": 7,
            "enabled": True,
        },
        "visual_cut_rhythm": {
            "label": "Visual Cut Rhythm",
            "rule": "Build 10-12 rapid distinct visual beats (~2.2-3.2s each across 25-36s) in topic-authentic Telugu/Indian or cosmic settings with unique compositions per scene.",
            "scene_count": 10,
            "target_scenes": [10, 12],
            "min_scenes": 7,
            "beat_seconds_range": [2.2, 3.2],
            "enabled": True,
        },
        "open_curiosity_loop": {
            "label": "Open Curiosity Loop Ending",
            "rule": "Close the final scene (Scene 10-12) with a memorable Telugu takeaway plus an open curiosity question ('?') that sparks family comments and rewatches.",
            "enabled": True,
        },
        "simple_everyday_words": {
            "label": "Simple Everyday Spoken Telugu & Tenglish",
            "rule": "Write spoken `narration` in warm, conversational Telugu (`తెలుగు`) and `subtitle_tenglish` in clean everyday Tenglish that AP/Telangana kids ages 4-10 understand instantly; avoid stiff bookish jargon.",
            "enabled": True,
        },
    },
    "series_directives": {
        "devotional_stories": {
            "series": "Series 1: Sacred Devi Maa & Telugu Devotional Stories",
            "visual_mode": "storybook_ai",
            "use_mascot": False,
            "tone": "Warm, reverent, wondrous Ammamma-style Telugu devotional storytelling filled with courage, kindness, and AP/Telangana temple traditions.",
            "hook_preference": ["story_reversal", "curiosity_gap"],
            "visual_focus": "Full-bleed 2D Indian/Telugu storybook art with temple lamps, golden-hour lighting, sacred symbols, expressive emotion, and NO mascot or embedded text.",
            "narrative_arc": "0.0s vivid moment -> challenge or wonder -> divine wisdom/courage -> heartwarming moral -> gentle reflection question",
        },
        "indian_history_wonders": {
            "series": "Series 2: Telugu Heritage, Legends & Indian Wonders",
            "visual_mode": "storybook_ai",
            "use_mascot": False,
            "tone": "Cinematic, proud, awe-inspiring Telugu storytelling celebrating Tenali Ramakrishna, Sri Krishnadevaraya, Lepakshi, Charminar, Amaravati, and Indian legends.",
            "hook_preference": ["impossible_number", "story_reversal"],
            "visual_focus": "Rich 2D storybook scenes of Vijayanagara courts, Lepakshi pillars, ancient forts, and Telugu heroes with NO mascot or embedded text.",
            "narrative_arc": "0.0s astonishing feat -> historical puzzle -> ingenious craft/bravery -> enduring legacy -> wonder question",
        },
        "animals_inventions": {
            "series": "Series 3: Amazing Animals & Telugu/Indian Inventions",
            "visual_mode": "hybrid_story_explainer",
            "use_mascot": False,
            "tone": "Playful, energetic, wow-factor Telugu discovery connecting wildlife superpowers and ingenious inventions (Pingali Venkayya, Mokshagundam Visvesvaraya, everyday gadgets).",
            "hook_preference": ["myth_buster", "impossible_number"],
            "visual_focus": "Dynamic 2D wildlife or Indian inventor scenes showing clear action, close-up adaptations, or eureka moments with NO mascot or text.",
            "narrative_arc": "0.0s surprising superpower -> everyday obstacle -> clever twist or mechanism -> real-world impact -> curiosity prompt",
        },
        "science_mysteries": {
            "series": "Series 4: Science & Telugu Daily-Life Mysteries",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Curious, ultra-clear Telugu STEM storytelling rooted in Amma's kitchen, school bags, monsoon rain, pressure cookers, and gully cricket.",
            "hook_preference": ["myth_buster", "curiosity_gap"],
            "visual_focus": "Animated HTML5/SVG cross-section diagrams (arrows, thermal/pressure cues, bold callouts inside x=120..1176, y=280..1140) with Mascot ON.",
            "narrative_arc": "0.0s everyday Telugu home/school paradox -> intuitive wrong guess -> zoomed-in diagram mechanism -> aha reveal -> look-around challenge",
        },
        "space_cosmos": {
            "series": "Series 5: Space, Sriharikota ISRO & Cosmic Adventures",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Awe-struck, crystal-clear Telugu cosmic exploration spotlighting Sriharikota ISRO rockets, Chandrayaan, and starry village skies.",
            "hook_preference": ["impossible_number", "curiosity_gap"],
            "visual_focus": "Animated HTML5/SVG orbital diagrams, ISRO rocket cutaways, and kid-scale comparisons inside x=120..1176, y=280..1140 with Mascot ON.",
            "narrative_arc": "0.0s cosmic contrast -> zoom into space -> physical law in action -> kid-scale comparison -> stargazing question",
        },
        "magical_math": {
            "series": "Series 6: Magical Mathematics & Brain Tricks",
            "visual_mode": "explainer_mascot",
            "use_mascot": True,
            "tone": "Clever, playful Telugu math magic using cricket scores, mango counting, kirana shop change, and instant geometry tricks.",
            "hook_preference": ["impossible_number", "story_reversal"],
            "visual_focus": "Animated HTML5/SVG chunky number blocks, geometry folds, and bold callouts inside x=120..1176, y=280..1140 with Mascot ON.",
            "narrative_arc": "0.0s seemingly impossible math puzzle -> clever pattern reveal -> step-by-step visual proof -> instant trick -> try-it challenge",
        },
    },
    "banned_cliches": [
        "Did you know guys",
        "Hey guys welcome back",
        "Hello friends today",
        "In this video we will",
        "Before we start please subscribe",
        "Once upon a time long ago",
        "Wait until the end",
        "Stay tuned to find out",
        "Namaskaram pillalu",
        "Hello pillalu",
        "Ee roju manam",
        "Ee video lo",
        "నమస్కారం పిల్లలు",
        "హలో పిల్లలు",
        "ఈ రోజు మనం",
        "ఈ వీడియోలో",
    ],
    "winning_patterns": [
        "Start 0.0s immediately inside a Telugu daily-life kid moment (Amma kitchen, Ammamma katha, school bus, gully cricket, Sriharikota rocket) in spoken Telugu + crisp Tenglish subtitles.",
        "Use Telugu kid-relatable scale anchors (idli, cricket pitch, school bus, mango basket, auto rickshaw) to make big numbers click instantly.",
        "Vary camera framing across 10-12 rapid visual scenes: 0.0s hook close-up -> daily-life action -> Scene 5-8 interactive curiosity climax -> warm family payoff.",
        "Keep devotional and Telugu history frames respectful, luminous, and strictly free of mascot overlays (Series 1-3).",
        "In Science, Space, and Math explainers (Series 4-6), pair expressive 2D characters with bold diagram callouts inside safe zones.",
    ],
    "micro_critics": copy.deepcopy(DEFAULT_MICRO_CRITICS),
    "critic_rubric": {
        "min_score": 82,
        "active_preset": "balanced_studio",
        "weights": {
            "hook_strength": 0.30,
            "clarity_for_ages_5_11": 0.25,
            "visual_specificity": 0.25,
            "retention_pacing": 0.20,
        },
        "presets": copy.deepcopy(DEFAULT_CRITIC_PRESETS),
        "micro_critics": copy.deepcopy(DEFAULT_MICRO_CRITICS),
    },
}
