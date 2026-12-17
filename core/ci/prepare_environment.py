"""Reconstruct isolated credentials for live channel jobs."""

import os
from pathlib import Path


def main():

    prefix = os.environ.get("CFG_ENV_PREFIX", "")
    creds_dir = Path(os.environ.get("CFG_CREDS_DIR", "credentials"))
    creds_dir.mkdir(parents=True, exist_ok=True)
    yt_sec_name = os.environ.get("CFG_YT_SECRETS_NAME", "youtube_client_secrets.json")
    yt_tok_name = os.environ.get("CFG_YT_TOKEN_NAME", "youtube_token.json")
    yt_sec_rel = f"./{creds_dir.as_posix().strip('./')}/{yt_sec_name}"
    yt_tok_rel = f"./{creds_dir.as_posix().strip('./')}/{yt_tok_name}"

    def k(name: str) -> str:
        return f"{prefix}{name}"

    env_lines: list[str] = []
    if os.environ.get("CFG_CHANNEL_NAME"):
        env_lines.append(f"{k('CHANNEL_NAME')}={os.environ['CFG_CHANNEL_NAME']}")

    env_lines += [
        f"{k('FREE_TIER_ONLY')}={os.environ.get('FREE_TIER_ONLY') or 'true'}",
        f"{k('DRY_RUN')}=false",
        f"{k('TIMEZONE')}=Asia/Kolkata",
        f"{k('GEMINI_API_KEY')}={os.environ.get('GEMINI_API_KEY', '')}",
        f"{k('GROQ_API_KEY')}={os.environ.get('GROQ_API_KEY', '')}",
        f"{k('GROQ_MODEL')}=openai/gpt-oss-120b",
        f"{k('GROQ_TEXT_MODEL')}=openai/gpt-oss-120b",
        f"{k('CLOUDFLARE_ACCOUNT_ID')}={os.environ.get('CLOUDFLARE_ACCOUNT_ID', '')}",
        f"{k('CLOUDFLARE_API_TOKEN')}={os.environ.get('CLOUDFLARE_API_TOKEN', '')}",
        f"{k('CLOUDFLARE_IMAGE_MODEL')}={os.environ.get('CLOUDFLARE_IMAGE_MODEL') or '@cf/black-forest-labs/flux-1-schnell'}",
        f"{k('GEMINI_TEXT_MODEL')}=gemini-3.5-flash-lite",
        f"{k('GEMINI_TTS_MODEL')}=gemini-3.8-flash-tts",
    ]
    if (os.environ.get("FREE_TIER_ONLY") or "true").strip().lower() == "false":
        env_lines.append(f"{k('GEMINI_IMAGE_MODEL')}=gemini-2.5-flash-image")
    env_lines += [
        f"{k('GEMINI_TTS_VOICE')}={'Charon' if prefix else 'Sulafat'}",
        f"{k('TTS_PROVIDER')}={os.environ.get('CFG_TTS_PROVIDER') or 'auto'}",
        f"{k('EDGE_TTS_VOICE')}={os.environ.get('CFG_EDGE_VOICE') or 'en-IN-NeerjaNeural'}",
        f"{k('YOUTUBE_CHANNEL_ID')}={os.environ.get('YOUTUBE_CHANNEL_ID', '')}",
        f"{k('YOUTUBE_CLIENT_SECRETS_FILE')}={yt_sec_rel}",
        f"{k('YOUTUBE_TOKEN_FILE')}={yt_tok_rel}",
        f"{k('YOUTUBE_DEFAULT_PRIVACY')}={os.environ.get('YOUTUBE_DEFAULT_PRIVACY') or 'public'}",
        f"{k('IG_USER_ID')}={os.environ.get('IG_USER_ID', '')}",
        f"{k('FB_PAGE_ID')}={os.environ.get('FB_PAGE_ID', '')}",
        f"{k('META_ACCESS_TOKEN')}={os.environ.get('META_ACCESS_TOKEN', '')}",
        f"{k('CLOUDINARY_URL')}={os.environ.get('CLOUDINARY_URL', '')}",
        f"{k('LAUNCH_START_DATE')}={os.environ.get('LAUNCH_START_DATE') or os.environ.get('CFG_LAUNCH_DATE') or '2026-12-07'}",
        f"{k('SUPABASE_URL')}={os.environ.get('SUPABASE_URL') or os.environ.get('CFG_SUPA_URL', '')}",
        f"{k('SUPABASE_PUBLISHABLE_KEY')}={os.environ.get('SUPABASE_PUBLISHABLE_KEY') or os.environ.get('CFG_SUPA_PUB', '')}",
        f"{k('SUPABASE_ADMIN_EMAIL')}={os.environ.get('SUPABASE_ADMIN_EMAIL') or os.environ.get('CFG_SUPA_EMAIL', '')}",
        f"{k('SUPABASE_SECRET_KEY')}={os.environ.get('SUPABASE_SECRET_KEY', '')}",
        f"{k('SUPABASE_ADMIN_PASSWORD')}={os.environ.get('SUPABASE_ADMIN_PASSWORD', '')}",
    ]

    if os.environ.get("CFG_EDGE_LANG"):
        env_lines.append(f"{k('EDGE_TTS_LANG')}={os.environ['CFG_EDGE_LANG']}")
    if os.environ.get("CFG_VISUAL_PROVIDER"):
        env_lines.append(f"{k('VISUAL_PROVIDER')}={os.environ['CFG_VISUAL_PROVIDER']}")
    if os.environ.get("PEXELS_API_KEY"):
        env_lines.append(f"{k('PEXELS_API_KEY')}={os.environ['PEXELS_API_KEY']}")
    if os.environ.get("PIXABAY_API_KEY"):
        env_lines.append(f"{k('PIXABAY_API_KEY')}={os.environ['PIXABAY_API_KEY']}")
    if os.environ.get("HF_TOKEN"):
        env_lines.append(f"{k('HF_TOKEN')}={os.environ['HF_TOKEN']}")

    env_path = Path(os.environ.get("CFG_ENV_FILE", ".env"))
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    yt_sec = os.environ.get("YOUTUBE_CLIENT_SECRETS_JSON", "").strip()
    yt_tok = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
    if yt_sec:
        (creds_dir / yt_sec_name).write_text(yt_sec, encoding="utf-8")
    if yt_tok:
        (creds_dir / yt_tok_name).write_text(yt_tok, encoding="utf-8")


if __name__ == "__main__":
    os.umask(0o077)
    main()
