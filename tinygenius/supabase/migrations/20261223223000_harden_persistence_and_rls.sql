-- Tiny Genius Persistence, Schema Parity & RLS Hardening Migration (Postgres 15+ / Supabase)
-- Project: TINY GENIUS Supabase ONLY (never run in Zinker's project!).
-- Properties: strictly additive, lock-light, idempotent, zero DROP TABLE / DROP COLUMN / TRUNCATE.
--
-- What this migration does:
--   1. Adds the 7 missing parity columns from 20261216210000 + 11 operational columns to public.episodes,
--      plus chk_episodes_mascot_policy (NOT VALID).
--   2. Adds integer optimistic-concurrency `rev` column to public.studio_config.
--   3. Fixes CRITICAL RLS `user_metadata` vulnerability on all existing TG tables and `studio-media`
--      storage policies by checking server-only `app_metadata` (`email_verified = true` or
--      `role in ('admin', 'studio_creator', 'owner')`) + verified creator email + non-anonymous JWT.
--      (`service_role` always bypasses RLS for CI / backend writes.)
--   4. Creates Phase 2 server-only tables (`upload_operations`, `ai_quota_events`,
--      `episode_analytics_history`) with RLS enabled and `service_role`-only access.
--   5. Drops redundant `idx_episode_analytics_episode_id` and adds partial queue + event_type indexes.
--   6. Declares private storage bucket `pipeline-private` (`public = false`) idempotently.
--   7. Adds atomic `public.rpc_patch_config(p_id, p_patch, p_expected_rev)` (`SECURITY INVOKER`,
--      `search_path = ''`, granted ONLY to `service_role`).

-- ---------------------------------------------------------------------------
-- 1. Parity & operational columns on public.episodes (additive, instant in PG11+)
-- ---------------------------------------------------------------------------
alter table public.episodes
  -- 7 parity columns from 20261216210000_harden_tiny_genius_security_and_schema.sql
  add column if not exists made_for_kids boolean not null default false,
  add column if not exists script_override jsonb,
  add column if not exists tts_lang text,
  add column if not exists tts_voice text,
  add column if not exists hook_framework text,
  add column if not exists dynamic_insights_note text,
  add column if not exists sunday_target_hook text,
  -- 11 operational columns for relational persistence parity
  add column if not exists last_uploaded_at timestamptz,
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

-- Optimistic concurrency revision counter for atomic rpc_patch_config merges
alter table public.studio_config
  add column if not exists rev bigint not null default 0;

-- Guard non-negative attempts and mascot policy (NOT VALID avoids full table scan lock)
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'chk_episodes_attempts_nonneg'
      and conrelid = 'public.episodes'::regclass
  ) then
    alter table public.episodes
      add constraint chk_episodes_attempts_nonneg
      check (attempts is null or attempts >= 0) not valid;
  end if;

  if not exists (
    select 1 from pg_constraint
    where conname = 'chk_episodes_mascot_policy'
      and conrelid = 'public.episodes'::regclass
  ) then
    alter table public.episodes
      add constraint chk_episodes_mascot_policy check (
        (series_key in ('devotional_stories', 'indian_history_wonders', 'animals_inventions') and use_mascot = false)
        or (series_key in ('science_mysteries', 'space_cosmos', 'magical_math') and use_mascot = true)
      ) not valid;
  end if;
end $$;

-- ---------------------------------------------------------------------------
-- 2. Shared updated_at trigger helper (fixed search_path, SECURITY INVOKER)
-- ---------------------------------------------------------------------------
create or replace function public.tg_set_updated_at()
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
      for each row execute function public.tg_set_updated_at();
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
  episode_id integer not null references public.episodes(episode_id) on delete restrict,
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
-- 4. Fix CRITICAL RLS `user_metadata` vulnerability across existing TG tables
--    `user_metadata` is user-editable in Supabase Auth. Switch to server-only
--    `app_metadata` (`email_verified = true` OR `role in ('admin','studio_creator','owner')`)
--    plus non-anonymous session and verified creator email, wrapped in (select auth.jwt())
--    for per-query initPlan caching.
-- ---------------------------------------------------------------------------
do $$
declare
  t text;
  pol_name text;
begin
  foreach t in array array[
    'studio_config',
    'playlists',
    'episodes',
    'content_brain',
    'pipeline_runs',
    'episode_analytics',
    'long_episodes'
  ] loop
    if to_regclass('public.' || t) is null then
      continue;
    end if;

    if not (select relrowsecurity from pg_class where oid = ('public.' || t)::regclass) then
      execute format('alter table public.%I enable row level security', t);
    end if;

    -- Least privilege: ensure anon never has table grants
    execute format('revoke all on table public.%I from anon', t);
    execute format('grant all on table public.%I to service_role', t);

    pol_name := 'creator_' || t || '_all';
    execute format('drop policy if exists %I on public.%I', pol_name, t);
    execute format(
      $p$
      create policy %I on public.%I
        for all to authenticated
        using (
          lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = 'tiny.genius.tiny@gmail.com'
          and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
          and (
            coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
            or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'studio_creator', 'owner')
          )
        )
        with check (
          lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = 'tiny.genius.tiny@gmail.com'
          and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
          and (
            coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
            or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'studio_creator', 'owner')
          )
        )
      $p$,
      pol_name,
      t
    );
  end loop;
end $$;

-- ---------------------------------------------------------------------------
-- 5. Indexes & cleanup
--    Regular CREATE/DROP INDEX used so this migration stays transaction-safe
--    in Supabase CLI/SQL Editor (tables are small: < 2k rows).
-- ---------------------------------------------------------------------------
-- Redundant: duplicates leading column of unique (episode_id, platform)
drop index if exists public.idx_episode_analytics_episode_id;

-- Partial queue index for active (non-deleted) pending/generated Shorts
create index if not exists idx_episodes_active_queue
  on public.episodes (scheduled_date, publish_time_ist, episode_id)
  where status in ('pending', 'generated') and deleted_at is null;

-- Event-type telemetry filter index
create index if not exists idx_pipeline_runs_event_type_created_at
  on public.pipeline_runs (event_type, created_at desc);

-- ---------------------------------------------------------------------------
-- 6. Storage buckets & hardened studio-media object policies
--    `pipeline-private` is strictly private (no anon/authenticated policies;
--    service_role only). `studio-media` keeps public = true for direct media
--    URLs while replacing user_metadata object policies with app_metadata.
-- ---------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('pipeline-private', 'pipeline-private', false, 52428800, null)
on conflict (id) do update
  set public = false,
      file_size_limit = coalesce(excluded.file_size_limit, storage.buckets.file_size_limit);

drop policy if exists "studio_media_public_read" on storage.objects;

drop policy if exists "studio_media_creator_read" on storage.objects;
create policy "studio_media_creator_read" on storage.objects
  for select to authenticated
  using (
    bucket_id = 'studio-media'
    and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
      or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'studio_creator', 'owner')
    )
  );

drop policy if exists "studio_media_creator_insert" on storage.objects;
create policy "studio_media_creator_insert" on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'studio-media'
    and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
      or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'studio_creator', 'owner')
    )
  );

drop policy if exists "studio_media_creator_update" on storage.objects;
create policy "studio_media_creator_update" on storage.objects
  for update to authenticated
  using (
    bucket_id = 'studio-media'
    and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
      or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'studio_creator', 'owner')
    )
  )
  with check (
    bucket_id = 'studio-media'
    and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
      or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'studio_creator', 'owner')
    )
  );

drop policy if exists "studio_media_creator_delete" on storage.objects;
create policy "studio_media_creator_delete" on storage.objects
  for delete to authenticated
  using (
    bucket_id = 'studio-media'
    and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      coalesce((((select auth.jwt()) -> 'app_metadata' ->> 'email_verified'))::boolean, false) = true
      or lower(coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'role'), '')) in ('admin', 'studio_creator', 'owner')
    )
  );

-- ---------------------------------------------------------------------------
-- 7. Atomic JSONB config patch RPC (SECURITY INVOKER, service_role ONLY)
--    Eliminates read-modify-write lost updates on public.studio_config.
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
  v_row public.studio_config%rowtype;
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
    insert into public.studio_config (id, config, rev)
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
  from public.studio_config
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

  update public.studio_config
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
