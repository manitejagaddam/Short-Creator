# Database Persistence, Schema Parity & RLS Upgrade Runbook

> **Strict Project Isolation:** Tiny Genius and Zinker use **two separate Supabase projects**. Never run a Tiny Genius SQL file in Zinker's SQL Editor or vice versa.

## 1. Apply Order

Both new migrations are **additive, idempotent, lock-light** (zero `DROP TABLE`, `DROP COLUMN`, or `TRUNCATE`).

### A. Tiny Genius Supabase SQL Editor
Run in order (only apply earlier files if not already applied — `20261223223000` is safe either way):
1. *(Already live)* `tinygenius/supabase/migrations/20261207160500_init_tiny_genius_schema.sql`
2. *(Already live)* `tinygenius/supabase/migrations/20261216220000_add_long_episodes.sql`
3. **Skip** `20261216210000_harden_tiny_genius_security_and_schema.sql` — it contains the vulnerable `user_metadata` RLS check, and all 7 of its columns + `chk_episodes_mascot_policy` are included safely in step 4.
4. **Apply now:** [`tinygenius/supabase/migrations/20261223223000_harden_persistence_and_rls.sql`](../tinygenius/supabase/migrations/20261223223000_harden_persistence_and_rls.sql)

### B. Zinker Supabase SQL Editor
Run in order (only apply earlier files if not already applied):
1. *(Already live)* Base Zinker schema + `zinker/supabase/migrations/20261216000000_add_zinker_analytics.sql` + `zinker/supabase/migrations/20261216220000_add_zinker_long_episodes.sql`
2. **Skip re-running** `zinker/supabase/init_zinker_schema.sql` — it re-introduces the `user_metadata` RLS check and creates `story_override` as `text`.
3. **Apply now:** [`zinker/supabase/migrations/20261223223000_harden_persistence_and_rls.sql`](../zinker/supabase/migrations/20261223223000_harden_persistence_and_rls.sql)

> [!IMPORTANT]
> **RLS `user_metadata` → `app_metadata` change:** Users can edit their own `user_metadata` in Supabase Auth, so all RLS policies now require server-only `app_metadata` (`{"email_verified": true}` or `{"role": "admin"}`; TG also accepts `"studio_creator"` / `"owner"`) plus non-anonymous JWT and verified admin email.
> - **CI / Python (`service_role`):** Unaffected — `service_role` bypasses RLS.
> - **Browser Studio UI (if used):** Set `app_metadata` via Supabase Dashboard (**Auth → Users → Raw App Meta Data**) or Admin API. Never rely on `user_metadata`.
> - **New Phase 2 tables** (`upload_operations`, `ai_quota_events`, `episode_analytics_history`) and private buckets (`pipeline-private`, `zinker-originals`) have **no `anon`/`authenticated` policies** — `service_role` only.
> - **Config revision fields:** The new SQL column `rev bigint` on `studio_config` / `zinker_config` is separate from the existing JSON field `config->>'rev'` used by `core/ci/cloud_state.py`.

---

## 2. Post-Apply Verification Queries

### Tiny Genius SQL Editor
```sql
-- 1. Row counts (expect existing rows untouched; new tables start at 0)
select 'episodes' as tbl, count(*) from public.episodes
union all select 'long_episodes', count(*) from public.long_episodes
union all select 'playlists', count(*) from public.playlists
union all select 'content_brain', count(*) from public.content_brain
union all select 'pipeline_runs', count(*) from public.pipeline_runs
union all select 'episode_analytics', count(*) from public.episode_analytics
union all select 'studio_config', count(*) from public.studio_config
union all select 'upload_operations', count(*) from public.upload_operations
union all select 'ai_quota_events', count(*) from public.ai_quota_events
union all select 'episode_analytics_history', count(*) from public.episode_analytics_history;

-- 2. Verify 7 parity + 11 operational columns exist on public.episodes
select column_name, data_type, is_nullable, column_default
from information_schema.columns
where table_schema = 'public' and table_name = 'episodes'
  and column_name in (
    'made_for_kids','script_override','tts_lang','tts_voice',
    'hook_framework','dynamic_insights_note','sunday_target_hook',
    'last_uploaded_at','ig_media_id','upload_operations','attempts',
    'quarantined','last_error','postponed_reason','creator',
    'cloudinary_public_id','relay_sha256','deleted_at'
  )
order by column_name;

-- 3. Verify zero policies still reference user_metadata
select schemaname, tablename, policyname, qual, with_check
from pg_policies
where schemaname in ('public', 'storage')
  and (coalesce(qual, '') ilike '%user_metadata%' or coalesce(with_check, '') ilike '%user_metadata%');

-- 4. Inspect live-only RPCs (confirm legacy is_studio_creator does not trust user_metadata)
select n.nspname, p.proname, pg_get_function_identity_arguments(p.oid) as args,
       p.prosecdef, p.proconfig, pg_get_functiondef(p.oid) as def
from pg_proc p
join pg_namespace n on n.oid = p.pronamespace
where (n.nspname = 'public' and p.proname in ('rpc_patch_config', 'is_studio_creator'));

-- 5. Verify rpc_patch_config is executable ONLY by service_role
select grantee, privilege_type
from information_schema.routine_privileges
where routine_schema = 'public' and routine_name = 'rpc_patch_config';

-- 6. Verify private bucket & dropped redundant index
select id, public, file_size_limit from storage.buckets where id in ('studio-media', 'pipeline-private');
select indexname from pg_indexes
where schemaname = 'public' and indexname in (
  'idx_episode_analytics_episode_id',
  'idx_episodes_active_queue',
  'idx_pipeline_runs_event_type_created_at'
);
```

### Zinker SQL Editor
```sql
-- 1. Row counts
select 'zinker_episodes' as tbl, count(*) from public.zinker_episodes
union all select 'zinker_long_episodes', count(*) from public.zinker_long_episodes
union all select 'zinker_playlists', count(*) from public.zinker_playlists
union all select 'zinker_pipeline_runs', count(*) from public.zinker_pipeline_runs
union all select 'zinker_analytics', count(*) from public.zinker_analytics
union all select 'zinker_config', count(*) from public.zinker_config
union all select 'upload_operations', count(*) from public.upload_operations
union all select 'ai_quota_events', count(*) from public.ai_quota_events
union all select 'episode_analytics_history', count(*) from public.episode_analytics_history;

-- 2. Verify parity/operational columns, story_override = jsonb, duration_sec, slot CHECK
select column_name, data_type
from information_schema.columns
where table_schema = 'public' and table_name = 'zinker_episodes'
  and column_name in (
    'youtube_title','story_override','last_uploaded_at','made_for_kids',
    'ig_media_id','upload_operations','attempts','quarantined',
    'last_error','postponed_reason','creator','cloudinary_public_id',
    'relay_sha256','deleted_at'
  )
order by column_name;

select column_name, data_type
from information_schema.columns
where table_schema = 'public' and table_name = 'zinker_pipeline_runs' and column_name = 'duration_sec';

select conname, pg_get_constraintdef(oid)
from pg_constraint
where conrelid = 'public.zinker_episodes'::regclass and conname = 'zinker_episodes_slot_check';

-- 3. Verify zero policies still reference user_metadata + inspect helper functions
select schemaname, tablename, policyname
from pg_policies
where schemaname in ('public', 'storage')
  and (coalesce(qual, '') ilike '%user_metadata%' or coalesce(with_check, '') ilike '%user_metadata%');

select n.nspname, p.proname, p.prosecdef, p.proconfig
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where p.proname in ('zinker_is_admin', 'rpc_patch_config')
order by n.nspname, p.proname;

select grantee, privilege_type
from information_schema.routine_privileges
where routine_schema = 'public' and routine_name = 'rpc_patch_config';

-- 4. Verify private buckets & indexes
select id, public, file_size_limit from storage.buckets
where id in ('zinker-media', 'pipeline-private', 'zinker-originals');
select indexname from pg_indexes
where schemaname = 'public' and indexname in (
  'idx_zinker_analytics_episode_id',
  'idx_zinker_episodes_active_queue',
  'idx_zinker_pipeline_runs_event_type_created_at'
);
```

Expected results:
- Zero rows from the `user_metadata` policy query in both projects.
- `rpc_patch_config` shows `service_role` (plus owner `postgres`), **no** `PUBLIC`, `anon`, or `authenticated`.
- `pipeline-private` (both projects) and `zinker-originals` (Zinker) have `public = false`.
- Redundant `idx_episode_analytics_episode_id` / `idx_zinker_analytics_episode_id` are absent; partial queue and `event_type` indexes are present.
- In Zinker, `story_override` is `jsonb` (check the SQL Editor **Messages** tab for any `NOTICE` if an older `text` row had malformed JSON), `duration_sec` is `double precision`, and `zinker_episodes_slot_check` includes `'bonus_2300'`.

---

## 3. Cloud GC & Sync Reconciliation (`core.ci.cloud_gc`)

Always run **dry-run first** (default), inspect the plan, then pass `--apply` only after confirming:

```bash
# Tiny Genius: inspect sync drift + orphaned blobs (read-only)
python -m core.ci.cloud_gc --channel tiny_genius --check-sync

# Zinker: inspect sync drift + orphaned blobs (read-only)
python -m core.ci.cloud_gc --channel zinker --check-sync

# After reviewing dry-run output, execute pruning:
python -m core.ci.cloud_gc --channel tiny_genius --apply
python -m core.ci.cloud_gc --channel zinker --apply
```

*(If CLI flags evolve when `core/ci/cloud_gc.py` lands, check `python -m core.ci.cloud_gc --help` before adding `--apply`.)*

Safety rules before pruning live data:
- **Never delete** Tiny Genius episodes `9`, `69`, `98` (live IG+FB posts despite pending/generated status) or `173` (active generated episode), or Zinker `ep=51..54`.
- **Never delete** active `pipeline-private/state/` blobs referenced by `current` or `previous`, or `delivery.json`.
- **Zinker `zinker-media`:** Hold `episodes/ep_{01,03,22}` until `storage_video_url` is migrated to Cloudinary or cleared.

---

## 4. Optional Rollback Archive Decisions

These 2026-12-22 migration artifacts are safe to prune once Cloudinary rollback is no longer needed, or keep temporarily as cold rollback archives:

| Project | Location | Size / Scope | Decision |
|---|---|---|---|
| Tiny Genius | `pipeline-private/legacy/*`, `legacy-scenes/*`, `legacy-index/*`, `retention/*`, `media-migration/*` | ~30 MB (94 objs) | Delete after confirming no rollback needed |
| Tiny Genius | `studio-media/long_staging/long_ep_01/*`, `posters/*`, unreferenced `ep_30`/`ep_44` MP4s | ~73 MB (33 objs) | Safe to prune (`SP01` uploaded, `ep_30`/`ep_44` unreferenced) |
| Tiny Genius | `studio_config` rows `revoice-168-*`, `legacy-script-fingerprints-v1` | ~5 KB | Delete after verifying no recovery script reads them |
| Zinker | `pipeline-private/legacy/*`, `legacy-index/*`, `retention/*`, `media-migration/*` | ~78.5 MB (84 objs) | Delete after confirming no rollback needed |
| Zinker | `zinker-media/long_staging/long_ep_01/*`, unreferenced `ep_{02,23,24}` MP4s | ~69 MB (31 objs) | Safe to prune (`SP01` uploaded, URLs nulled) |
| Zinker | `zinker-originals/*` | ~33.9 MB (44 objs) | **Keep** — active private manga vault (0 orphaned drafts) |

---

## 5. Next Step: Flipping Relational DB to Primary Source of Truth (Phase 2)

Once both migrations are applied and `cloud_gc --check-sync` is clean:
1. **Sync Python writers to the new columns:** add the 7 parity + operational columns to `TG_EPISODE_COLUMNS` (`core/storage/episode_rows.py`) and the 17 parity + operational columns to `_sanitize_zinker_episode()` (write `story_override` as dict/list JSON, not double-encoded string).
2. **Switch config writes to `rpc_patch_config`:** replace read-modify-write `upsert_config()` in `core/storage/store.py` with `rpc_patch_config(row_id, patch, expected_rev)` to eliminate lost updates.
3. **Move hot blobs out of `studio_config`:** migrate `upload_guard.py` receipts to `public.upload_operations` and `ai_quota.py` events to `public.ai_quota_events` (with 48 h retention prune), plus weekly snapshots into `public.episode_analytics_history`.
4. **Isolate channels completely:** move `ready-v1-zinker` into Zinker's own Supabase project and retire cross-channel writes into Tiny Genius `studio_config`.
5. **Flip read path:** treat relational `episodes` / `long_episodes` / `playlists` as authoritative (using `deleted_at` soft-deletes instead of silent snapshot drops), shrink `pipeline-runtime-v1` to non-relational files only (`reserve_library.json`, `series_scripts.json`, `creator_daily.json`, `krishna_leela.md`), and stop duplicating uploaded episodes inside `scripts.json`.
