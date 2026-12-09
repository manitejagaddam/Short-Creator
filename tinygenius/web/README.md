# Tiny Genius Studio (`web/`)

Enterprise-grade **React 18 + Vite + Tailwind CSS** creator studio console for managing the 6x/day Tiny Genius Shorts & Reels production catalog, AI Content Brain, and GitHub Actions cloud pipeline.

## Local Development

```bash
cd web
npm install
npm run dev
```

Build production bundle (`web/dist/` with `base: './'`):

```bash
cd web
npm run build
```

## Connection Modes

1. **GitHub Cloud API Mode:** Enter your repository (`owner/repo/branch`) and a scoped GitHub Fine-Grained PAT (`Contents: Read & Write`, `Actions: Read & Write`). Stored strictly in browser `localStorage`.
2. **Local Studio API Mode:** Connects to `python dashboard/server.py --port 8787` for live episode/brain edits and local FFmpeg/uploader job execution.
3. **Offline Preview Mode:** Instant bundled preview of the 6-track catalog, weekly velocity charts, and Content Brain directives with zero credentials.

## Deployment

- **GitHub Pages:** Automated via `.github/workflows/deploy_web.yml` (builds `web/dist` and deploys Pages artifact).
- **Cloudflare Pages / Vercel:** Root directory `web`, build command `npm run build`, output directory `dist`.
