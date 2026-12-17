# Codex add-ons for Tiny Genius and Zinker

**Review queue · No changes to live publishing.** Check an item to select it for implementation. Start with R1, then run R2 and R3 on their respective channels. Use current publishing slots, the existing free-tier budget and human review. None of these experiments guarantees additional reach.

## What the saved data suggests

The December 16, 2026 snapshots in each channel's `data/insights_history.json` provide leads for testing. The rankings mix publication ages and may count the same episode on multiple platforms. These are aggregate observations, not unique audience counts.

| Channel | Recorded signal | Decision |
| --- | --- | --- |
| Tiny Genius | Devotional stories recorded 416 views across 15 entries, science mysteries 264 across 13 and space 40 across 10. | Test a stronger opening for space while keeping the series mix stable. |
| Tiny Genius | Curiosity gaps account for 51 ranked entries, compared with 9 myth busters. | Balance exposure before choosing a default hook. |
| Zinker | Daily relatable openings recorded 4,498 reach views across 12 entries. Three-beat twists recorded 4,268 across 15. | Compare these two openings within the same format and duration range. |
| Both | The reviewed ranked buckets report zero shares. | Check whether each platform supplied the metric before using it in rankings. |

## First implementation cycle

- [ ] **R1 · Compare equally aged videos** — Both channels, medium effort

  Extend the existing analytics collector and weekly report. Append observations keyed by channel, platform, platform video ID and age window at 24 hours, 48 hours and seven days. Record actual elapsed time and collection time. Use the nearest scheduled observation within 3, 6 and 12 hours respectively. Leave missed windows empty. Never backfill them from lifetime totals.

  Show median views, average percentage viewed where available, and sample counts by channel, platform, duration band, format and hook. Preserve missing metrics as null. Count a retry once. Test duplicate collection, a late first observation, and a real zero. Start read-only and leave the existing content scoring untouched.

- [ ] **R2 · Tiny Genius visual question experiment** — Small effort

  In the episode generator and opening critic, pair a visible clue with the first spoken question. Compare the usual curiosity hook against a one-sentence myth correction. For a Moon episode, show the lit and dark sides together. Try “Does the Moon make its own light?” versus “That moonlight started at the Sun.” Keep Telugu narration, verify the fact and deliver the answer within the episode.

  Alternate variants across comparable science or space episodes, holding length and slot steady. Review first-seconds retention when available, average percentage viewed and 48-hour views. Reject misleading first frames and subtitles that obscure the clue. Keep existing mascot rules.

- [ ] **R3 · Zinker cold-open experiment** — Small effort

  Add a script option to start directly on an awkward action. Compare an instantly recognizable situation with a three-beat twist in the same format. Example opening — “The group project is due in five minutes. Everyone just joined the chat.” Show the notification in frame one and let the reaction carry the payoff.

  Record the selected variant alongside the episode. Run the existing name scrubber on every public field. Compare median 48-hour views and completion for matched durations. Check the final joke still lands with sound muted.

- [ ] **R4 · Report where viewers leave** — Medium effort

  Join available audience-retention samples to scene timestamps. Mark the steepest sustained drop, its scene, preceding line and transition in the Sunday report. Show data coverage. If only average view percentage exists, label the curve unavailable. Start with the five most-viewed eligible videos per channel per week and cap requests against existing quota reserves.

  Test a known drop, sparse samples and missing authorization. Review one suggested edit per week, such as shortening setup or moving a demonstration earlier.

## Follow-up experiments

| Select | Add-on | Implementation and review criterion |
| --- | --- | --- |
| [ ] R5 | First-frame readability | Generate a phone-size contact sheet at 0, 0.5 and 1.5 seconds from local renders. Flag hidden text, blank frames and low contrast. Compare early retention after manual fixes. |
| [ ] R6 | Topic follow-ups | Use seven-day results to suggest one fresh question or comedy situation from a strong series. Check against recent scripts for duplicate premises. Review follow-up performance against that series' median. |
| [ ] R7 | Short to long discovery | Pair each existing vertical teaser with its published long episode. Suggest a related-video link in Studio where eligible, with a manual fallback. Verify destination and audience eligibility. Track attributable long-video traffic where reported. |
| [ ] R8 | Title and cover review | Produce two accurate title and thumbnail concepts from existing artwork. Use native platform experiments where available, otherwise test across matched future uploads. Review click-through alongside watch time. Avoid automated title churn. |
| [ ] R9 | Language accessibility | Validate Telugu subtitle shaping and timing, then offer a human-reviewed English subtitle track for selected science episodes. Compare watch time by language or geography only when aggregate data is available. |
| [ ] R10 | Slot heatmap | Build on the existing slot optimizer. Show 48-hour medians by weekday and IST slot, with sample counts. Rotate one comparable format across existing slots before recommending a schedule change. |
| [ ] R11 | Platform-specific packaging | Preview the same video inside each platform's safe area. Adapt the first caption line and cover crop, keeping the same facts and joke. Evaluate results separately per platform. |
| [ ] R12 | Weekly experiment dashboard | Add a Studio panel listing the hypothesis, variant, sample count, missing metrics and decision. Link each card to source episodes. Require explicit approval before changing defaults. |

## Review and rollout rules

1. Keep the current three-post daily quota per channel. Change one variable per experiment and use different original episodes. Never repost duplicates to create a test group.
2. Start with at least ten eligible posts per variant on the same platform. Treat this as a screening threshold. Repeat any apparent gain in a second comparable group before adopting it. Report inconclusive results when data is sparse.
3. Prefer an improvement in median 48-hour views with stable or better retention. Investigate gains driven by a single outlier, a different slot or unequal distribution. Do not pool Shorts with long videos.
4. Verify Tiny Genius audience classification for each upload. Respect restrictions on child-directed content. Avoid requests for personal information, engagement bait and features unavailable to the audience. Keep Zinker public metadata free of character names.
5. Default new features to off. Use offline fixtures first, then read-only reports. Preserve channel isolation, quota reserves and existing uploads. Roll back by disabling the experiment while retaining measurements.
