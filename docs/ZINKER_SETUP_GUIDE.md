# Zinker Stickman Story Series — Beginner Setup Guide

Zinker (`stickman/`) is a completely isolated 2nd channel pipeline for **2x/day Stickman Story Shorts & Reels** (`09:00` and `20:00` IST). It uses its own `stickman/.env`, its own YouTube Brand Channel, its own GCP OAuth project (dedicated 10,000 units/day quota), its own LLM keys, and its own Instagram/Facebook/Supabase project — so it **never** shares API credits, quotas, or upload targets with **Tiny Genius**.

---

## 1. Create the 2nd YouTube Brand Channel (`Zinker`)

1. Sign into YouTube with your Google account.
2. Open **YouTube Settings** -> **Add or manage your channel(s)** -> **Create a channel**.
3. Name the Brand Channel **`Zinker`** (handle e.g. `@ZinkerStories`).
4. **Verify your channel by phone** at `youtube.com/verify` so daily Shorts uploads and custom playlists work smoothly.
5. Copy the new channel's `UC...` Channel ID:
   - Go to **YouTube Studio** (switched to **Zinker**) -> **Settings** -> **Channel** -> **Advanced settings** -> **Manage YouTube account** -> **View advanced settings** -> copy **Channel ID** (`UC...`).
   - Put this into `ZINKER_YOUTUBE_CHANNEL_ID` in `stickman/.env`.

---

## 2. Create a Separate Free GCP Project & OAuth Secrets

> **Why a separate GCP project?** Tiny Genius's 6x/day schedule uses ~9,600 of its 10,000 YouTube Data API v3 units/day. Creating a 2nd free GCP project gives Zinker its own fresh **10,000 units/day** quota.

1. Go to [Google Cloud Console](https://console.cloud.google.com/) -> click the project dropdown -> **New Project** -> name it **`Zinker-Shorts-Uploader`**.
2. Go to **APIs & Services** -> **Library** -> search **YouTube Data API v3** -> click **Enable**.
3. Go to **APIs & Services** -> **OAuth consent screen**:
   - Choose **External** -> **Create**.
   - App name: `Zinker Uploader`, add your email as support/developer email.
   - Under **Test users**, add the Google account email that owns the `Zinker` Brand Channel.
4. Go to **APIs & Services** -> **Credentials** -> **Create Credentials** -> **OAuth client ID**:
   - Application type: **Desktop app** (Name: `Zinker CLI`).
   - Download the JSON file and save it as:
     ```text
     stickman/credentials/youtube_client_secrets_zinker.json
     ```

---

## 3. Set Up Separate Free AI & Media Keys

Copy the template first:
```bash
cp stickman/.env.example stickman/.env
```
(On Windows PowerShell: `Copy-Item stickman\.env.example stickman\.env`)

Fill in separate keys in `stickman/.env`:
1. **Groq Free Tier (`ZINKER_GROQ_API_KEY`)**: Create a separate Groq API key at `console.groq.com` (keeps Zinker's token-per-day budget isolated from Tiny Genius).
2. **Gemini Free Tier (`ZINKER_GEMINI_API_KEY`)**: Create a separate API key in **Google AI Studio** tied to your new `Zinker-Shorts-Uploader` GCP project.
3. **Voiceover (`$0 Default`)**: `ZINKER_TTS_PROVIDER=edge_tts` with `ZINKER_EDGE_TTS_VOICE=en-US-AnaNeural` works at **$0** out of the box with zero API keys!
4. **Optional AI Painted Storybook Backgrounds (Cloudflare Workers AI)**: Built-in illustrated SVG storybook backdrops run at **$0** with no keys. If you want optional AI-painted backdrop plates, create a separate Cloudflare Workers AI token (never reuse Tiny Genius credentials) and set in `stickman/.env`:
   - `ZINKER_CLOUDFLARE_ACCOUNT_ID`
   - `ZINKER_CLOUDFLARE_API_TOKEN`
   - `ZINKER_CLOUDFLARE_IMAGE_MODEL=@cf/black-forest-labs/flux-1-schnell`

---

## 4. Set Up the 2nd Instagram Account (+ Optional Facebook Page)

1. Create a dedicated Instagram account (e.g. `@zinker.stories`) and switch it to a **Professional -> Creator** account.
2. Link it to a dedicated Facebook Page (`Zinker Stories`) inside your Meta Business Portfolio.
3. Generate a separate Meta User/System User token with `instagram_basic`, `instagram_content_publish`, and `pages_manage_posts`.
4. Create a separate free **Cloudinary** account (or folder/cloud) for temporary Reel MP4 hosting and copy its `CLOUDINARY_URL` into `ZINKER_CLOUDINARY_URL`.
5. Set in `stickman/.env`:
   - `ZINKER_IG_USER_ID`
   - `ZINKER_FB_PAGE_ID`
   - `ZINKER_META_ACCESS_TOKEN`
   - `ZINKER_CLOUDINARY_URL`

---

## 5. Set Up a Separate Zinker Supabase Project (Optional Cloud Sync)

1. Go to [Supabase](https://supabase.com/) -> **New Project** -> name it **`zinker-studio`**.
2. Open **SQL Editor** -> paste and run the entire contents of `stickman/supabase/init_zinker_schema.sql`.
3. Create your admin user in **Authentication -> Users** (matching `ZINKER_SUPABASE_ADMIN_EMAIL`).
4. Copy Project URL + Publishable Key + Secret Key into `stickman/.env`:
   - `ZINKER_SUPABASE_URL`
   - `ZINKER_SUPABASE_PUBLISHABLE_KEY`
   - `ZINKER_SUPABASE_SECRET_KEY`
   - `ZINKER_SUPABASE_ADMIN_EMAIL`
   - `ZINKER_SUPABASE_ADMIN_PASSWORD`

---

## 6. Authenticate & Verify the Channel-Lock Guardrail

1. Run the Zinker YouTube OAuth flow:
   ```bash
   python -m stickman.uploaders.youtube_stickman --auth
   ```
   **IMPORTANT:** When Google asks *"Choose an account or channel"*, select **`Zinker`** (NOT Tiny Genius). This saves `stickman/credentials/youtube_token_zinker.json`.

2. Verify strict isolation and live channel identity (`channels.list?mine=true`):
   ```bash
   python -m zinker_v2.runner --auth-check
   ```
   Confirm `"channel_verified": true` and `"collision_detected": false`. If your token ever points to Tiny Genius, `auth_check.py` automatically blocks live uploads.

3. Test local pipeline health and render Episode 1:
   ```bash
   python -m zinker_v2.runner --preflight
   python -m zinker_v2.runner --dry-run
   python -m zinker_v2.runner --ep 1 --render-only
   ```

---

## 7. GitHub Actions Secrets (2x/Day Automated Schedule)

`.github/workflows/zinker_pipeline.yml` runs at **08:47 IST** and **20:17 IST** daily. Add these repository secrets in **GitHub -> Settings -> Secrets and variables -> Actions**:

- `ZINKER_GROQ_API_KEY`
- `ZINKER_GEMINI_API_KEY`
- `ZINKER_YOUTUBE_CHANNEL_ID`
- `ZINKER_YOUTUBE_CLIENT_SECRETS_JSON` (full JSON contents of `youtube_client_secrets_zinker.json`)
- `ZINKER_YOUTUBE_TOKEN_JSON` (full JSON contents of `youtube_token_zinker.json`)
- `ZINKER_IG_USER_ID`
- `ZINKER_FB_PAGE_ID`
- `ZINKER_META_ACCESS_TOKEN`
- `ZINKER_CLOUDINARY_URL`
- `ZINKER_SUPABASE_URL`, `ZINKER_SUPABASE_PUBLISHABLE_KEY`, `ZINKER_SUPABASE_SECRET_KEY`, `ZINKER_SUPABASE_ADMIN_EMAIL`, `ZINKER_SUPABASE_ADMIN_PASSWORD`
- *(Optional AI Painted Backdrops)* `ZINKER_CLOUDFLARE_ACCOUNT_ID`, `ZINKER_CLOUDFLARE_API_TOKEN`, `ZINKER_CLOUDFLARE_IMAGE_MODEL`
