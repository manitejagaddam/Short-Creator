# Tiny Genius Cloud Control Panel (`web/`)

A pure static HTML/CSS/JS control panel that manages your **60-episode Tiny Genius schedule** and triggers **GitHub Actions** directly from any browser via the GitHub REST API—with zero backend server required.

> **Why Cloudflare Pages or Vercel instead of GitHub Pages?**  
> GitHub Pages Free only hosts **public** repositories. Both **Cloudflare Pages** and **Vercel** deploy from **private** GitHub repositories for **$0/month**, keeping your repo private while giving you an HTTPS control panel anywhere.

---

## 4-Step Free (`$0`) Deployment Guide

### Step 1 — Push Your Private GitHub Repository
Push this workspace to your private repository (`manitejagaddam/tiny-genius-shorts`, branch `main`), making sure `.env`, `credentials/`, `logs/`, and `output/*.mp4` remain excluded by `.gitignore`.

### Step 2 — Deploy `web/` to Cloudflare Pages or Vercel (`$0`)
- **Option A — Cloudflare Pages:**
  1. Log into Cloudflare Dashboard -> **Workers & Pages** -> **Create** -> **Pages** -> **Connect to Git**.
  2. Select `manitejagaddam/tiny-genius-shorts` (`main`).
  3. Set **Build command** to *(empty)* and **Build output directory** to `web`. Click **Save and Deploy**.
- **Option B — Vercel:**
  1. Log into Vercel -> **Add New Project** -> import `manitejagaddam/tiny-genius-shorts`.
  2. Set **Root Directory** to `web` and **Framework Preset** to **Other** (no build command). Click **Deploy**.

### Step 3 — Create a Scoped GitHub Fine-Grained PAT
1. Open GitHub -> **Settings** -> **Developer settings** -> **Personal access tokens** -> **Fine-grained tokens** -> **Generate new token**.
2. Restrict repository access **Only select repositories** -> `tiny-genius-shorts`.
3. Grant strictly these Repository Permissions:
   - **Contents:** Read and write *(reads & commits `data/episodes_status.json`)*
   - **Actions:** Read and write *(triggers `tiny_genius_pipeline.yml` and lists runs/artifacts)*
   - **Metadata:** Read-only *(auto-selected)*

### Step 4 — Connect in the Browser
Open your deployed URL (or serve `web/` locally with `python -m http.server 8080 --directory web`), paste your PAT into the **GitHub Fine-Grained PAT** box, and click **Connect & Sync**. Your PAT is stored only in your browser's `localStorage` and can be cleared anytime via **Forget Token**.
