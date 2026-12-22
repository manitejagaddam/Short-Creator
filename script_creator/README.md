# Script Creator

The two [LangGraph state graphs](https://docs.langchain.com/oss/python/langgraph/graph-api) target four approved scripts per channel per IST day. Three are for publishing and one is for backup. GitHub Actions runs `create_scripts` at 05:45 IST for both channels. The 23:00 IST refill protects six backups per channel before considering an optional ranked bonus. See the [schedule and recovery rules](../README.md#github-actions). Normal live catch-up can resume the same day's work. Rendering and publishing remain in the existing channel workflows.

## Run from the repository root

Install the project's Python dependencies. Use either `tiny_genius` or `zinker` for the channel.

```sh
python -m script_creator.runner --channel tiny_genius --today --dry-run
python -m script_creator.runner --channel zinker --preview --ep 32
python -m script_creator.runner --channel tiny_genius --status
python -m script_creator.runner --channel tiny_genius --today --live
python -m unittest discover -s tests -p test_script_creator.py
```

- Dry run lists eligible IDs offline. It is the default.
- Preview returns the proposed story, prompts and supporting evidence, or an existing protected episode. It can consume provider calls. It does not persist changes or render images.
- Status reports the last daily journal, review outcomes and available rendering estimates.
- Live writes approved scripts through the channel's existing episode and script stores. It never initiates an upload. There is a ceiling of 48 editorial calls per channel per live day. The provider router may retry or fall back within a call. Vision runs separately during rendering.

## Editorial decisions

`script_creator` uses two linear [LangGraph `StateGraph`](https://docs.langchain.com/oss/python/langgraph/graph-api) chains with **no critic, rewrite, selection heap, or prompt-audit loops** (`LINEAR_MODE = True`, `MAX_SCRIPT_REWRITES = 0`, `MAX_PROMPT_REPAIRS = 0`):

- **`research_graph`**: `START -> research -> rank -> END`
- **`editorial_graph`**: `START --resume--> verify -> write -> direct -> END`

1. **Research & rank (`research -> rank`)**: Collect candidates from today and yesterday in IST using Google News and Trends, DDGS, Bing News RSS, Hacker News search via Algolia and, for Tiny Genius, NASA RSS. Remove duplicate titles and URLs. Score relevance, curiosity, story potential, visual potential, freshness, originality and available performance. Prefer 70/100 and above, filling gaps with the best remaining valid scored ideas in descending score order. Require distinct categories and title checks against Shorts, long episodes and held backups.
2. **Verify (`verify`)**: Look up supporting excerpts separately, including NASA and ISRO searches for space. Check exact quotes and require different hosts for claims marked disputed or consequential. This is snippet-based grounding. Try another qualifying angle or the verified evergreen backup in the same category. Defer if evidence is inadequate.
3. **Write (`write`)**: Generate a single-pass script and per-scene image prompts in the channel voice via `script_writer.write`, validate strictly via `validators/script.py`, and compute a deterministic quality score from `adapter.normalize(...)` (`assessment["score"]`, no LLM critic call).
   - **Tiny Genius**: exact `SCENE_COUNT = 7` scenes, `42–60` spoken Telugu words, Telugu script required in `narration`, Roman-script Tenglish (no Telugu characters) in `subtitle_tenglish` with word-count parity (`<= 2` delta), non-negative `pause_after_sec` clamped to `0.65`, plus `guess_prompt` and 3 `cheat_sheet` bullets (`4–38` chars).
   - **Zinker**: `8–10` scenes, `40–62` spoken English words, required v2 story fields (`title`, `hook`, `hook_framework`, `comment_cta`, `end_card_text`) and scene fields (`id`, `name`, `speaker`, `narration`, `on_screen_text` `<= 3` words, `delivery`, `camera_motion`, `transition`, `duration_hint` in `[1.8, 2.6]`, `pause_after_sec >= 0`, `image_prompt` `>= 22` words), at least two distinct speakers, and at least two short reaction lines (`2–5` words).
4. **Direct (`direct`)**: Single-pass visual assembly via `validators/visual.py`. Non-devotional episodes reuse the writer's scene prompts first (falling back to a single `visual_director.direct` call if invalid). Devotional episodes call `visual_director.direct` once for explicit deity keys from [the visual reference](knowledge/deity_bible.json). Prompts are fitted with `_fit_prompt()` (`TINY_PROMPT_MAX = 920`, `ZINKER_PROMPT_MAX = 1050`) so expanded deity anchors and the framing suffix remain intact below provider length caps.
5. **Render-time check**: Check the opening, reveal, ending and marked deity frames with available free-tier Gemini vision. Unavailable vision is recorded as unverified. A rejected frame requires positive verification after at most one correction, subject to the channel neuron ledger and reserve for other Shorts.

Legacy loop checkpoint stages (`critique`, `rewrite`, `select`, `audit`) resume cleanly onto the linear chain (`direct` when a draft exists, otherwise `write` or `verify`).

## State and recovery

See [shared AI quotas](../core/shared/AI_QUOTAS.md) for daily limits, the six-Short priority check, and the usage report. The 48-call editorial ceiling is separate from provider accounting.

When a search yields no usable excerpts, evergreen queries can use a pinned Wikipedia revision. Current events still require timely evidence. If a slot runs out of qualifying topics, the critic gets a second selection pass over [sourced evergreen material](knowledge/evergreen.json). Prefer existing categories when more cards are available, then try another unused category. Unassigned slots can use any remaining eligible category. The critic must score each replacement, and the fact checker must cite the supplied source. The same writing and visual checks apply. A reference used in the last 21 queue entries is excluded from the recovery pass.

Each run attempts one recovery pass, with at most two successful selection rounds per slot per IST day. Retry a deferred run through `create_scripts` or the next catch-up. Check `--status` for missing evidence, rejected premises, citation problems, exhausted alternatives and provider errors. Previously rejected indices are retained. For journals from the previous scoring policy, one previously rejected reference topic per unfilled slot can receive a new fact check and draft within the existing daily budget. Approved and manual work is skipped.

### Publication retries

The daily target is three Shorts per channel. The catch-up queue ranks playable primary slots for today first, then other playable work, then episodes still missing a script. Rendered media takes precedence within each group. The scheduler respects release times, platform receipts, upload spacing and the daily cap. Zinker also checks for missed slots at noon and 17:30 IST. A ready primary Short can proceed without waiting for another writing run. Verified evergreen work interrupted before selection can resume on the following day after the new primary slots.

Queued Actions jobs check out the current branch when they start. A stale journal cannot replace a concurrently committed selection or reserve. A workflow that exits successfully can still have deferred individual episodes. Check the episode tracker for YouTube URLs and the creator journal for approvals, deferred reasons and backup inventory.

Selection is checkpointed before artwork begins. A failed director or incorrect image plan leaves the chosen narration in the journal for the next run. Pending selections survive the daily reset, retain their original episode IDs and do not occupy tomorrow's slots. Render postponement for selected Shorts keeps them due for the next catch-up. Existing upload receipts, manual locks, pacing, hard failure quarantine, platform limits and provider quotas remain in force.

### Long episodes

Each channel targets one long release every two to three days after an initial three-day cycle. Preparation waits for all six primary Shorts to be ready, with three distinct confirmed YouTube uploads for the day also satisfying that channel's target. The nightly step prioritizes a due master, then unfinished prep, then a new script. Tiny Genius reserves eight AI images per batch by default and uses free assets for roughly a third of scenes. Zinker can stage up to fifteen images per batch. Daily budgets and the UTC batch guard still apply. Delays in Shorts, provider limits or missing media can extend the cycle.

### Backup scripts

After the daily slots are covered, remaining approvals toward the four-script target go into the channel's six-entry evergreen FIFO in `creator_daily.json`. The existing Actions commit paths persist this queue between days. Backups use the same review process and shared provider limits. They consume no media generation or upload quota until assigned. A full queue drops its oldest entry only after a new approval. With three fresh scripts per day, the reserve takes six successful days to fill.

If a generator times out, runs out of quota or exhausts reviewed alternatives, the runner assigns the oldest usable backup, preferring a category still missing today. The episode retains its own ID and schedule. The runner saves the episode before removing the backup and checks claimed IDs and duplicate titles on restart. An empty reserve leaves the slot deferred. A missing automatic script can also be restored from today's copy when the full episode fingerprint matches. Direct slot runs can recover scripts without calling a model. Dry runs and previews leave the reserve untouched.

Use `--status` to see reserve_count, full reserve_days at three scripts per day, stocked and stock_error. The approved record identifies each consumed reserve_id and its reason.

The channel data directory holds `creator_daily.json` with the current day's assignments, structured checkpoints, approvals and deferrals. Rerun live to resume an interrupted stage. Rejected alternatives and completed approvals are skipped. A pending episode with `creator_pending` stays out of catch-up until approved or manually edited. Check `--status` for the reason.

Only today's pending automatic slots can be replaced. Generated, scheduled, uploaded, quarantined and manually protected work stays in place. Automatic entries already in the queue are recognized by fingerprints from commit `1fdbb49` in the protected Supabase config row `legacy-script-fingerprints-v1`. New approved episodes carry their own creative fingerprint. Studio content edits and changed script overrides set `creator_locked`. Set that flag explicitly to preserve a hand-authored entry. Scheduling edits alone preserve slot ownership.

The existing analytics collectors store observations near 48 hours (±6 hours) and seven days (±12 hours) in `creator_metrics.json`. Category medians feed the topic critic. Missing samples are omitted and views alone do not determine scoring. The journal and episode metadata are kept separately for each channel.
