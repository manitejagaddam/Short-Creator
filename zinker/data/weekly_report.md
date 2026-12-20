# Weekly Sunday Analytics — Zinker (`zinker`)
- Generated: `2026-12-21T00:59:13+05:30` | Window: `2026-12-13` to `2026-12-21` (7d)
- Catalog: `54` total | `{'pending': 13, 'generated': 0, 'scheduled': 0, 'uploaded': 41}` | Curated pending scripts: `0`

## 1. Last 7 Days & Tracked Performance
| Platform | 7d Views | 7d Likes | 7d Comments | 7d Shares | 7d Saves | Avg Watch / Retention | Tracked Views (All) |
|---|---:|---:|---:|---:|---:|---|---:|
| YouTube Shorts | 168 | 2 | 20 | — | — | n/a | 11445 (channel=11443) |
| Instagram Reels | 2502 | 6 | 9 | 0 | 0 | 7.45s (all=7.45s) | 2502 |
| Facebook Reels | 0 | 0 | 9 | — | — | — | 0 |
| **Total** | **2670** | **8** | **38** | **0** | **0** | **7d published: 20** | **13947** |
> Note: YouTube Analytics scope (`yt-analytics.readonly`) unavailable (`avgViewPercentage` omitted). Re-run `python -m zinker.uploaders.youtube_stickman --auth`.

## 2. Top vs Weak Hooks & Tracks
**Top Tracks:**
- `daily_short`: avg_score=109.96 | videos=28 | views=5459 | likes=28 | shares+saves=0
- `cringe_tease`: avg_score=85.22 | videos=24 | views=4158 | likes=25 | shares+saves=0
- `comedy_long`: avg_score=81.84 | videos=25 | views=4330 | likes=32 | shares+saves=0
**Weak Tracks:**
- `comedy_long`: avg_score=81.84 | videos=25 | views=4330 | likes=32 | shares+saves=0
- `cringe_tease`: avg_score=85.22 | videos=24 | views=4158 | likes=25 | shares+saves=0
- `daily_short`: avg_score=109.96 | videos=28 | views=5459 | likes=28 | shares+saves=0
**Top Hooks:**
- `daily_relatable_snap`: avg_score=186.22 | videos=9 | views=4128 | likes=23 | shares+saves=0
- `contradiction`: avg_score=112.74 | videos=9 | views=676 | likes=2 | shares+saves=0
- `rule_of_three_twist`: avg_score=104.12 | videos=18 | views=4174 | likes=30 | shares+saves=0
**Weak Hooks:**
- `dialogue_open`: avg_score=20.67 | videos=3 | views=24 | likes=0 | shares+saves=0
- `contrast_gag`: avg_score=27.47 | videos=4 | views=132 | likes=2 | shares+saves=0
- `statement_snap`: avg_score=36.11 | videos=8 | views=426 | likes=1 | shares+saves=0

## 3. SlotOptimizer Recommendations
- Confidence: `high` (87 samples)
| Slot | IST Window | Samples | Avg Views | Composite Index | Recommended Cron (UTC) |
|---|---|---:|---:|---:|---|
| `morning_0900` | 09:00 IST (22:30 EST / 19:30 PST) | 29 | 191.3 | 96.5 | `34 5 * * *` |
| `evening_2000` | 20:00 IST (09:30 EST / 06:30 PST) | 28 | 169.9 | 91.3 | `47 14 * * *` |
| `afternoon_1430` | 14:30 IST (04:00 EST / 01:00 PST) | 30 | 166.0 | 87.3 | `4 11 * * *` |

## 4. Pause & Simplicity Guidance
- Target max pause: `0.22s` | Readability: `Snappy spoken Indian teen/college comedy (everyday English)` | Batch: `6` scripts / `2`d
- Healthy IG retention signal (avg watch 7.45s): keep crisp <= 0.22s beat pauses and zero filler setup.
- Voice & tone rule: punchy, spoken Indian teen/college English with crisp Hinglish flavor where natural — keep dialogue snappy, relatable, and strictly nameless.
- Alternating cadence: keep at most 6 upcoming pending scripts prepared every 2 days so weekly hook winners steer new scripts immediately.

## 5. Next Week's Action Priorities
1. Double down on winning formula: pair track 'daily_short' + hook 'daily_relatable_snap' in the next 6-episode script batch.
2. Fix underperformers: rewrite weak track 'comedy_long' / hook 'dialogue_open' openings with an immediate visual gag or relatable teen/college hook, punchy spoken comedy, and <= 0.22s pauses.
3. Lift shares & saves (0 last 7d): run `--refresh-low-views` on 48h+ low-view YT Shorts and test save-worthy twist endings.
4. Prioritize top SlotOptimizer window 'morning_0900' (09:00 IST / index 96.5, confidence=high).
5. Restore YouTube retention metrics (avgViewPercentage): run `python -m zinker.uploaders.youtube_stickman --auth` to grant yt-analytics.readonly.

## 6. Automated Sunday Actions Applied
- **Upload Time Shifts:** `morning_0900` 09:00→11:00 IST, `afternoon_1430` 14:30→16:30 IST (`8` pending episodes updated)
- **Pending Queue Decisions:** annotated `10`, hook-upgraded `0` upcoming pending episodes
- **Low-View Title Rescue:** refreshed `3` (candidates=3)
