# Script Creator

The two [LangGraph state graphs](https://docs.langchain.com/oss/python/langgraph/graph-api) prepare up to three daily Shorts per channel. GitHub Actions runs `create_scripts` at 05:45 IST for Tiny Genius and 06:15 IST for Zinker. The Cloudflare cron definitions mirror those times once deployed. Normal live catch-up can resume the same day's work. Rendering and publishing remain in the existing channel workflows.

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

1. Collect dated Indian news and trend candidates from today and yesterday in IST. Score relevance, curiosity, story potential, visual potential, freshness, originality and available performance. Require 80/100, distinct categories and title checks against Shorts and long episodes.
2. Look up supporting excerpts separately, including NASA and ISRO searches for space. Check exact quotes and require different hosts for claims marked disputed or consequential. This is snippet-based grounding. It cannot establish every claim independently. Try another qualifying angle or the verified evergreen backup in the same category. Defer if evidence is inadequate.
3. Write in the channel voice and run the existing channel checks and an independent editorial review. Require 90/100. Allow two revisions, starting over below 80 and targeting specific issues otherwise.
4. Direct each scene against shared continuity and audit every prompt at 90/100 with one repair. Tiny Genius uses explicit deity forms in [the visual reference](knowledge/deity_bible.json). Review iconography against [The Met educator guide](https://resources.metmuseum.org/resources/metpublications/pdf/The_Art_of_South_and_Southeast_Asia_A_Resource_for_Educators.pdf#page=37) and [TTD's Venkateswara guide](https://ebooks.tirumala.org/downloads/sanctorum_of_lord_venkateswara.pdf#page=74) when extending the reference.
5. At render time, check the opening, reveal, ending and marked deity frames with available free-tier Gemini vision. Unavailable vision is recorded as unverified. A rejected frame requires positive verification after at most one correction, subject to the channel neuron ledger and reserve for other Shorts.

## State and recovery

See [shared AI quotas](../core/shared/AI_QUOTAS.md) for daily limits, the six-Short priority check, and the usage report. The 48-call editorial ceiling is separate from provider accounting.

When a search yields no usable excerpts, evergreen queries can use a pinned Wikipedia revision. Current events still require timely evidence. If a slot runs out of qualifying topics, the critic gets a second selection pass over [sourced evergreen material](knowledge/evergreen.json). Existing category choices stay fixed. Unassigned slots can use any remaining eligible category. The critic must score each replacement, and the fact checker must cite the supplied source. The same writing and visual checks apply. A reference used in the last 21 queue entries is excluded from the recovery pass.

Each run attempts one recovery pass, with at most two successful selection rounds per slot per IST day. Retry a deferred run through `create_scripts` or the next catch-up. Check `--status` for missing evidence, rejected premises, citation problems, exhausted alternatives and provider errors. Previously rejected indices are retained. Approved and manual work is skipped.

The channel data directory holds `creator_daily.json` with the current day's assignments, structured checkpoints, approvals and deferrals. Rerun live to resume an interrupted stage. Rejected alternatives and completed approvals are skipped. A pending episode with `creator_pending` stays out of catch-up until approved or manually edited. Check `--status` for the reason.

Only today's pending automatic slots can be replaced. Generated, scheduled, uploaded, quarantined and manually protected work stays in place. Automatic entries already in the queue are recognized by fingerprints from commit `1fdbb49` in `knowledge/legacy_auto.json`. New approved episodes carry their own creative fingerprint. Studio content edits and changed script overrides set `creator_locked`. Set that flag explicitly to preserve a hand-authored entry. Scheduling edits alone preserve slot ownership.

The existing analytics collectors store observations near 48 hours (±6 hours) and seven days (±12 hours) in `creator_metrics.json`. Category medians feed the topic critic. Missing samples are omitted and views alone do not determine scoring. The journal and episode metadata are kept separately for each channel.
