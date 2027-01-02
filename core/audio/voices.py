"""Production narration policy. Choose the narrator once before synthesizing any act."""
from dataclasses import dataclass


@dataclass(frozen=True)
class VoicePair:
    locale: str
    male: str
    female: str
    default_gender: str

    def voice(self, role=None):
        return self.male if (gender(role) or self.default_gender) == "male" else self.female


TELUGU = VoicePair("te-IN", "te-IN-MohanNeural", "te-IN-ShrutiNeural", "female")
ENGLISH = VoicePair("en-IN", "en-IN-PrabhatNeural", "en-IN-NeerjaNeural", "male")
RATE = "+0%"
PITCH = "+0Hz"


def gender(role):
    value = str(role or "").strip().casefold().replace(" ", "_")
    if value in {"female", "woman", "girl", "female_alt", "secondary", "narrator_female",
                 "female_narrator", "calmfriend", "inventorfriend", "spark", "plum",
                 "shruti", "neerja", "sonia"}:
        return "female"
    if value in {"male", "man", "boy", "alternate", "male_narrator", "narrator_male",
                 "maindoodle", "hyperfriend", "chillfriend", "zink", "boing", "pebble",
                 "mohan", "prabhat", "christopher"}:
        return "male"
    if value.endswith(("shrutineural", "neerjaneural", "sonianeural", "jennyneural")):
        return "female"
    if value.endswith(("mohanneural", "prabhatneural", "christopherneural", "guyneural")):
        return "male"
    return None


def narrator_gender(ep):
    explicit = gender(ep.get("voice_gender")) or gender(ep.get("voice_role"))
    if explicit:
        return explicit
    if ep.get("tts_voice") != ep.get("_channel_default_voice"):
        return gender(ep.get("tts_voice"))
    return None


def speaker_gender(scene, narrator, *, long_form):
    """Only short-form cast roles may override the episode narrator."""
    if long_form:
        return narrator
    return gender(scene.get("voice_gender")) or gender(scene.get("speaker")) or narrator


def narration_readiness(cfg, models, pair):
    """Shared offline check for the actual writer and local speech dependency."""
    from importlib.util import find_spec

    free_only = cfg.setting("FREE_TIER_ONLY", "true").lower() in {"1", "true", "yes"}
    configured = bool(models.groq_api_key or models.gemini_api_key)
    installed = find_spec("edge_tts") is not None
    launch = cfg.setting("LAUNCH_START_DATE", cfg.launch_start_date)
    return (
        "Free tier, script model and narration",
        bool(free_only and configured and installed and launch),
        f"FREE_TIER_ONLY={free_only}, script model configured={configured}, "
        f"edge_tts installed={installed}, {pair.locale} {pair.female} / {pair.male}, "
        f"LAUNCH_START_DATE={launch}",
    )
