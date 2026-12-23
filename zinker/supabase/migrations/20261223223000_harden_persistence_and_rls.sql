-- Zinker Persistence, Schema Parity & RLS Hardening Migration (Postgres 15+ / Supabase)
-- Project: ZINKER Supabase ONLY (never run in Tiny Genius's project!).
-- Properties: strictly additive, lock-light, idempotent, zero DROP TABLE / DROP COLUMN / TRUNCATE.
--
-- What this migration does:
--   1. Adds the 17 missing parity columns from init_zinker_schema.sql (safely creating
--      `story_override` as `jsonb` when absent, or converting existing `text` -> `jsonb` cleanly
--      when valid JSON / blank / plain text) + 11 new operational columns on `public.zinker_episodes`.
--   2. Updates `zinker_episodes_slot_check` to include `'bonus_2300'`.
--   3. Adds `duration_sec double precision` to `public.zinker_pipeline_runs` and `rev bigint`
--      to `public.zinker_config`.
--   4. Fixes CRITICAL RLS `user_metadata` vulnerability by placing the admin predicate in a
--      non-exposed `private.zinker_is_admin()` helper checking server-only `app_metadata`
--      (`email_verified = true` or `role in ('admin', 'owner')`) + non-anonymous JWT +
--      `public.zinker_config.admin_email`. Keeps a safe `public.zinker_is_admin()` wrapper
--      (`search_path = ''`, revoked from `PUBLIC, anon`) for backward compatibility.
--   5. Creates Phase 2 server-only tables (`upload_operations`, `ai_quota_events`,
--      `episode_analytics_history`) with RLS enabled and `service_role`-only access.
--   6. Drops redundant `idx_zinker_analytics_episode_id` and adds partial queue + event_type indexes.
--   7. Declares private storage buckets `pipeline-private` and `zinker-originals` (`public = false`).
--   8. Adds atomic `public.rpc_patch_config(p_id, p_patch, p_expected_rev)` (`SECURITY INVOKER`,
--      `search_path = ''`, granted ONLY to `service_role`).

-- ---------------------------------------------------------------------------
-- 1. Parity & operational columns on public.zinker_episodes
-- ---------------------------------------------------------------------------
alter table public.zinker_episodes
  -- 16 non-story_override parity columns from zinker/supabase/init_zinker_schema.sql
  add column if not exists youtube_title text not null default '',
  add column if not exists youtube_description text not null default '',
  add column if not exists youtube_tags jsonb not null default '[]'::jsonb,
  add column if not exists instagram_caption text not null default '',
  add column if not exists playlist_name text not null default '',
  add column if not exists hook text not null default '',
  add column if not exists hook_framework text not null default '',
  add column if not exists dynamic_insights_note text not null default '',
  add column if not exists critic_score numeric(5, 2),
  add column if not exists llm_source text,
  add column if not exists visual_source text,
  add column if not exists youtube_playlist_id text,
  add column if not exists youtube_scheduled_at timestamptz,
  add column if not exists instagram_schedule_note text,
  add column if not exists facebook_scheduled_at timestamptz,
  add column if not exists last_uploaded_at timestamptz,
  -- 11 additional operational columns for relational persistence parity
  add column if not exists made_for_kids boolean default false,
  add column if not exists ig_media_id text,
  add column if not exists upload_operations jsonb default '{}'::jsonb,
  add column if not exists attempts integer default 0,
  add column if not exists quarantined boolean default false,
  add column if not exists last_error text,
  add column if not exists postponed_reason text,
  add column if not exists creator jsonb,
  add column if not exists cloudinary_public_id text,
  add column if not exists relay_sha256 text,
  add column if not exists deleted_at timestamptz;

-- Handle `story_override`: create as jsonb when absent, or safely convert existing text -> jsonb.
do $$
declare
  v_data_type text;
  v_bad_count integer := 0;
  v_rec record;
  v_tmp jsonb;
begin
  select data_type into v_data_type
  from information_schema.columns
  where table_schema = 'public'
    and table_name = 'zinker_episodes'
    and column_name = 'story_override';

  if v_data_type is null then
    alter table public.zinker_episodes add column story_override jsonb;
  elsif v_data_type in ('text', 'character varying') then
    -- Validate any JSON-looking strings before attempting ALTER TYPE (PG15 has no pg_input_is_valid).
    for v_rec in
      select episode_id, story_override
      from public.zinker_episodes
      where story_override is not null
        and btrim(story_override) <> ''
        and left(btrim(story_override), 1) in ('{', '[')
    loop
      begin
        v_tmp := v_rec.story_override::jsonb;
      exception when others then
        v_bad_count := v_bad_count + 1;
        raise notice 'Skipping story_override text->jsonb cast: invalid JSON on episode_id=%', v_rec.episode_id;
      end;
    end loop;

    if v_bad_count = 0 then
      alter table public.zinker_episodes alter column story_override drop default;
      alter table public.zinker_episodes alter column story_override drop not null;
      alter table public.zinker_episodes
        alter column story_override type jsonb
        using (
          case
            when story_override is null or btrim(story_override) = '' then null
            when left(btrim(story_override), 1) in ('{', '[') then story_override::jsonb
            else to_jsonb(story_override)
          end
        );
    else
      raise notice 'story_override kept as % (% invalid JSON row(s) found); fix and re-run migration.', v_data_type, v_bad_count;
    end if;
  end if;
end $$;

-- Add duration_sec to zinker_pipeline_runs and optimistic-concurrency rev to zinker_config
alter table public.zinker_pipeline_runs
  add column if not exists duration_sec double precision;

alter table public.zinker_config
  add column if not exists rev bigint not null default 0;

-- Guard non-negative attempts and update zinker_episodes_slot_check to include 'bonus_2300'
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'chk_zinker_episodes_attempts_nonneg'
      and conrelid = 'public.zinker_episodes'::regclass
  ) then
    alter table public.zinker_episodes
      add constraint chk_zinker_episodes_attempts_nonneg
      check (attempts is null or attempts >= 0) not valid;
  end if;

  if not exists (
    select 1 from pg_constraint
    where conname = 'zinker_episodes_slot_check'
      and conrelid = 'public.zinker_episodes'::regclass
      and pg_get_constraintdef(oid) like '%afternoon_1430%'
      and pg_get_constraintdef(oid) like '%bonus_2300%'
  ) then
    alter table public.zinker_episodes drop constraint if exists zinker_episodes_slot_check;
    alter table public.zinker_episodes
      add constraint zinker_episodes_slot_check
      check (slot in ('morning_0900', 'afternoon_1430', 'evening_2000', 'bonus_2300')) not valid;
    alter table public.zinker_episodes validate constraint zinker_episodes_slot_check;
  end if;
end $$;

-- ---------------------------------------------------------------------------
-- 2. Shared updated_at trigger helper (fixed search_path, SECURITY INVOKER)
-- ---------------------------------------------------------------------------
create or replace function public.tg_zinker_set_updated_at()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

-- ---------------------------------------------------------------------------
-- 3. Phase 2 persistent tables (RLS enabled, service_role ONLY)
--    Not added to supabase_realtime to avoid unnecessary WAL overhead.
-- ---------------------------------------------------------------------------
create table if not exists public.upload_operations (
  channel text not null check (btrim(channel) <> ''),
  kind text not null check (btrim(kind) <> ''),
  episode_id integer not null check (episode_id >= 1),
  platform text not null check (platform in ('youtube', 'instagram', 'facebook')),
  status text not null default 'pending' check (btrim(status) <> ''),
  receipt_url text,
  external_id text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (channel, kind, episode_id, platform)
);

create index if not exists idx_upload_operations_pending_updated_at
  on public.upload_operations (updated_at desc)
  where status = 'pending';

do $$
begin
  if not exists (
    select 1 from pg_trigger
    where tgname = 'trg_upload_operations_updated_at'
      and tgrelid = 'public.upload_operations'::regclass
      and not tgisinternal
  ) then
    create trigger trg_upload_operations_updated_at
      before update on public.upload_operations
      for each row execute function public.tg_zinker_set_updated_at();
  end if;
end $$;

create table if not exists public.ai_quota_events (
  id text primary key,
  pool text not null check (btrim(pool) <> ''),
  channel text not null check (btrim(channel) <> ''),
  work text not null check (btrim(work) <> ''),
  provider text not null check (btrim(provider) <> ''),
  model text not null check (btrim(model) <> ''),
  units integer not null default 0 check (units >= 0),
  calls integer not null default 1 check (calls >= 0),
  estimated boolean not null default true,
  blocked_until timestamptz,
  created_at timestamptz not null default now()
);

create index if not exists idx_ai_quota_events_pool_created_at
  on public.ai_quota_events (pool, created_at desc);

create index if not exists idx_ai_quota_events_created_at
  on public.ai_quota_events (created_at);

create table if not exists public.episode_analytics_history (
  episode_id integer not null references public.zinker_episodes(episode_id) on delete restrict,
  platform text not null check (platform in ('youtube', 'instagram', 'facebook')),
  captured_date date not null default current_date,
  views bigint not null default 0,
  likes bigint not null default 0,
  comments bigint not null default 0,
  avg_view_percentage numeric(5, 2),
  fetched_at timestamptz not null default now(),
  primary key (episode_id, platform, captured_date)
);

create index if not exists idx_episode_analytics_history_captured_date
  on public.episode_analytics_history (captured_date desc);

-- Lock down Phase 2 tables strictly to service_role (no anon/authenticated policies = default-deny)
do $$
declare
  t text;
begin
  foreach t in array array['upload_operations', 'ai_quota_events', 'episode_analytics_history'] loop
    if not (select relrowsecurity from pg_class where oid = ('public.' || t)::regclass) then
      execute format('alter table public.%I enable row level security', t);
    end if;
    execute format('revoke all on table public.%I from public, anon, authenticated', t);
    execute format('grant all on table public.%I to service_role', t);
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- 4. Fix CRITICAL RLS `user_metadata` vulnerability via non-exposed `private` schema
--    `user_metadata` is user-editable in Supabase Auth. Move core admin predicate
--    into `private.zinker_is_admin()` checking server-only `app_metadata`
--    (`email_verified = true` OR `role in ('admin', 'owner')`) + non-anonymous JWT +
--    non-empty `public.zinker_config.admin_email`. Keep a hardened `public` wrapper
--    for backward compatibility (`search_path = ''`, revoked from `PUBLIC, anon`).
-- ---------------------------------------------------------------------------
create schema if not exists private;
revoke all on schema private from public, anon;
grant usage on schema private to authenticated, service_role;

create or replace function private.zinker_is_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
      or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'owner')
    )
    and exists (
      select 1
      from public.zinker_config c
      where c.id = 'default'
        and nullif(btrim(c.admin_email), '') is not null
        and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = lower(btrim(c.admin_email))
    );
$$;

revoke all on function private.zinker_is_admin() from public, anon;
grant execute on function private.zinker_is_admin() to authenticated, service_role;

create or replace function public.zinker_is_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select private.zinker_is_admin();
$$;

revoke all on function public.zinker_is_admin() from public, anon;
grant execute on function public.zinker_is_admin() to authenticated, service_role;

-- Harden RLS policies across all existing Zinker tables (wrapped in SELECT for initPlan caching)
do $$
declare
  cfg_tbl text;
begin
  if to_regclass('public.zinker_config') is not null then
    if not (select relrowsecurity from pg_class where oid = 'public.zinker_config'::regclass) then
      alter table public.zinker_config enable row level security;
    end if;
    revoke all on table public.zinker_config from anon;
    grant all on table public.zinker_config to service_role;

    drop policy if exists "zinker_config_admin" on public.zinker_config;
    create policy "zinker_config_admin" on public.zinker_config
      for all to authenticated
      using ((select private.zinker_is_admin()))
      with check (
        (select private.zinker_is_admin())
        and (
          id <> 'default'
          or lower(btrim(coalesce(admin_email, ''))) = lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), '')))
        )
      );
  end if;

  foreach cfg_tbl in array array[
    'zinker_playlists',
    'zinker_episodes',
    'zinker_pipeline_runs',
    'zinker_analytics',
    'zinker_long_episodes'
  ] loop
    if to_regclass('public.' || cfg_tbl) is null then
      continue;
    end if;

    if not (select relrowsecurity from pg_class where oid = ('public.' || cfg_tbl)::regclass) then
      execute format('alter table public.%I enable row level security', cfg_tbl);
    end if;
    execute format('revoke all on table public.%I from anon', cfg_tbl);
    execute format('grant all on table public.%I to service_role', cfg_tbl);
  end loop;
end $$;

do $$
begin
  if to_regclass('public.zinker_playlists') is not null then
    drop policy if exists "zinker_playlists_admin" on public.zinker_playlists;
    create policy "zinker_playlists_admin" on public.zinker_playlists
      for all to authenticated
      using ((select private.zinker_is_admin()))
      with check ((select private.zinker_is_admin()));
  end if;

  if to_regclass('public.zinker_episodes') is not null then
    drop policy if exists "zinker_episodes_admin" on public.zinker_episodes;
    create policy "zinker_episodes_admin" on public.zinker_episodes
      for all to authenticated
      using ((select private.zinker_is_admin()))
      with check ((select private.zinker_is_admin()));
  end if;

  if to_regclass('public.zinker_pipeline_runs') is not null then
    drop policy if exists "zinker_runs_admin" on public.zinker_pipeline_runs;
    create policy "zinker_runs_admin" on public.zinker_pipeline_runs
      for all to authenticated
      using ((select private.zinker_is_admin()))
      with check ((select private.zinker_is_admin()));
  end if;

  if to_regclass('public.zinker_analytics') is not null then
    drop policy if exists "zinker_analytics_admin" on public.zinker_analytics;
    create policy "zinker_analytics_admin" on public.zinker_analytics
      for all to authenticated
      using ((select private.zinker_is_admin()))
      with check ((select private.zinker_is_admin()));
  end if;

  if to_regclass('public.zinker_long_episodes') is not null then
    drop policy if exists "zinker_long_episodes_admin" on public.zinker_long_episodes;
    create policy "zinker_long_episodes_admin" on public.zinker_long_episodes
      for all to authenticated
      using ((select private.zinker_is_admin()))
      with check ((select private.zinker_is_admin()));
  end if;
end $$;

-- ---------------------------------------------------------------------------
-- 5. Indexes & cleanup
--    Regular CREATE/DROP INDEX used so this migration stays transaction-safe
--    in Supabase CLI/SQL Editor (tables are small: < 500 rows).
-- ---------------------------------------------------------------------------
-- Redundant: duplicates leading column of unique (episode_id, platform)
drop index if exists public.idx_zinker_analytics_episode_id;

-- Partial queue index for active (non-deleted) pending/generated Shorts
create index if not exists idx_zinker_episodes_active_queue
  on public.zinker_episodes (scheduled_date, publish_time_ist, episode_id)
  where status in ('pending', 'generated') and deleted_at is null;

-- Event-type telemetry filter index
create index if not exists idx_zinker_pipeline_runs_event_type_created_at
  on public.zinker_pipeline_runs (event_type, created_at desc);

-- ---------------------------------------------------------------------------
-- 6. Storage buckets & hardened zinker-media write policies
--    `pipeline-private` and `zinker-originals` are strictly private
--    (no anon/authenticated policies; service_role only).
-- ---------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('pipeline-private', 'pipeline-private', false, 52428800, null)
on conflict (id) do update
  set public = false,
      file_size_limit = coalesce(excluded.file_size_limit, storage.buckets.file_size_limit);

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'zinker-originals',
  'zinker-originals',
  false,
  50000000,
  array['image/png', 'image/jpeg', 'application/json', 'video/mp4', 'audio/mpeg', 'text/plain']
)
on conflict (id) do update
  set public = false,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "zinker_media_admin_insert" on storage.objects;
create policy "zinker_media_admin_insert" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'zinker-media' and (select private.zinker_is_admin()));

drop policy if exists "zinker_media_admin_update" on storage.objects;
create policy "zinker_media_admin_update" on storage.objects
  for update to authenticated
  using (bucket_id = 'zinker-media' and (select private.zinker_is_admin()))
  with check (bucket_id = 'zinker-media' and (select private.zinker_is_admin()));

drop policy if exists "zinker_media_admin_delete" on storage.objects;
create policy "zinker_media_admin_delete" on storage.objects
  for delete to authenticated
  using (bucket_id = 'zinker-media' and (select private.zinker_is_admin()));

-- ---------------------------------------------------------------------------
-- 7. Atomic JSONB config patch RPC (SECURITY INVOKER, service_role ONLY)
--    Eliminates read-modify-write lost updates on public.zinker_config.
--    Returns: {ok, conflict, id, rev, config?, updated_at?}
-- ---------------------------------------------------------------------------
create or replace function public.rpc_patch_config(
  p_id text,
  p_patch jsonb,
  p_expected_rev bigint default null
)
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_row public.zinker_config%rowtype;
begin
  if p_id is null or btrim(p_id) = '' then
    raise exception 'p_id must not be empty' using errcode = '22023';
  end if;
  if p_patch is null or jsonb_typeof(p_patch) <> 'object' then
    raise exception 'p_patch must be a JSON object' using errcode = '22023';
  end if;
  if p_expected_rev is not null and p_expected_rev < 0 then
    raise exception 'p_expected_rev must be non-negative' using errcode = '22023';
  end if;

  if p_expected_rev is null or p_expected_rev = 0 then
    insert into public.zinker_config (id, config, rev)
    values (p_id, p_patch, 1)
    on conflict (id) do nothing
    returning * into v_row;

    if found then
      return jsonb_build_object(
        'ok', true,
        'conflict', false,
        'id', v_row.id,
        'rev', v_row.rev,
        'config', v_row.config,
        'updated_at', v_row.updated_at
      );
    end if;
  end if;

  select * into v_row
  from public.zinker_config
  where id = p_id
  for update;

  if not found then
    return jsonb_build_object(
      'ok', false,
      'conflict', true,
      'id', p_id,
      'rev', null
    );
  end if;

  if p_expected_rev is not null and v_row.rev <> p_expected_rev then
    return jsonb_build_object(
      'ok', false,
      'conflict', true,
      'id', v_row.id,
      'rev', v_row.rev
    );
  end if;

  update public.zinker_config
  set config = coalesce(config, '{}'::jsonb) || p_patch,
      rev = rev + 1
  where id = p_id
  returning * into v_row;

  return jsonb_build_object(
    'ok', true,
    'conflict', false,
    'id', v_row.id,
    'rev', v_row.rev,
    'config', v_row.config,
    'updated_at', v_row.updated_at
  );
end;
$$;

revoke all on function public.rpc_patch_config(text, jsonb, bigint) from public, anon, authenticated;
grant execute on function public.rpc_patch_config(text, jsonb, bigint) to service_role;
