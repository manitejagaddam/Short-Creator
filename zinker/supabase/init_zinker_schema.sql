-- Zinker Stickman Story Series Schema (Separate Supabase Project, Postgres 15+)
-- Safe to re-run: heavy locks are only taken when something actually has to change.
-- (Table policies are dropped/recreated; storage.objects policies are created only if missing -
--  to change one of those, run `drop policy "<name>" on storage.objects;` first.)
-- Run this inside the dedicated Zinker Supabase SQL Editor (never in Tiny Genius's project).

create table if not exists public.zinker_config (
  id text primary key default 'default',
  channel_name text not null default 'Zinker',
  admin_email text,
  config jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.zinker_playlists (
  key text primary key,
  playlist_name text not null,
  description text not null default '',
  privacy text not null default 'public',
  youtube_playlist_id text,
  youtube_playlist_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.zinker_episodes (
  episode_id integer primary key,
  rank integer not null,
  day integer not null check (day >= 1),
  scheduled_date date not null,
  slot text not null check (slot in ('morning_0900', 'afternoon_1430', 'evening_2000')),
  publish_time_ist text not null default '09:00',
  genre text not null default '',
  title text not null,
  hook_line text not null default '',
  problem text not null default '',
  escalation jsonb not null default '[]'::jsonb,
  twist text not null default '',
  lesson text not null default '',
  next_tease text not null default '',
  characters jsonb not null default '[]'::jsonb,
  props_used jsonb not null default '[]'::jsonb,
  status text not null default 'pending' check (status in ('pending', 'generated', 'scheduled', 'uploaded')),
  video_path text,
  storage_video_url text,
  youtube_url text,
  instagram_url text,
  facebook_url text,
  youtube_title text not null default '',
  youtube_description text not null default '',
  youtube_tags jsonb not null default '[]'::jsonb,
  instagram_caption text not null default '',
  playlist_name text not null default '',
  hook text not null default '',
  hook_framework text not null default '',
  story_override text not null default '',
  dynamic_insights_note text not null default '',
  critic_score numeric(5, 2),
  llm_source text,
  visual_source text,
  youtube_playlist_id text,
  youtube_scheduled_at timestamptz,
  instagram_schedule_note text,
  facebook_scheduled_at timestamptz,
  last_uploaded_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- Idempotent, lock-light parity column additions for existing Zinker projects.
do $$
declare
  col_def record;
begin
  for col_def in
    select * from (values
      ('youtube_title', 'text not null default '''''),
      ('youtube_description', 'text not null default '''''),
      ('youtube_tags', 'jsonb not null default ''[]''::jsonb'),
      ('instagram_caption', 'text not null default '''''),
      ('playlist_name', 'text not null default '''''),
      ('hook', 'text not null default '''''),
      ('hook_framework', 'text not null default '''''),
      ('story_override', 'text not null default '''''),
      ('dynamic_insights_note', 'text not null default '''''),
      ('critic_score', 'numeric(5, 2)'),
      ('llm_source', 'text'),
      ('visual_source', 'text'),
      ('youtube_playlist_id', 'text'),
      ('youtube_scheduled_at', 'timestamptz'),
      ('instagram_schedule_note', 'text'),
      ('facebook_scheduled_at', 'timestamptz'),
      ('last_uploaded_at', 'timestamptz')
    ) as t(col_name, col_type)
  loop
    if not exists (
      select 1 from information_schema.columns
      where table_schema = 'public'
        and table_name = 'zinker_episodes'
        and column_name = col_def.col_name
    ) then
      execute format('alter table public.zinker_episodes add column %I %s', col_def.col_name, col_def.col_type);
    end if;
  end loop;
end $$;

-- Idempotent migration for projects created before the 3-slot schedule: allow the afternoon slot.
-- (Only takes the heavy table lock when the constraint is missing or outdated, so re-runs cannot deadlock
--  with Supabase's background Advisor queries.)
do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'zinker_episodes_slot_check'
      and conrelid = 'public.zinker_episodes'::regclass
      and pg_get_constraintdef(oid) like '%afternoon_1430%'
  ) then
    alter table public.zinker_episodes drop constraint if exists zinker_episodes_slot_check;
    alter table public.zinker_episodes add constraint zinker_episodes_slot_check
      check (slot in ('morning_0900', 'afternoon_1430', 'evening_2000'));
  end if;
end $$;

create index if not exists idx_zinker_episodes_day_slot on public.zinker_episodes (day, slot, episode_id);
create index if not exists idx_zinker_episodes_status_date on public.zinker_episodes (status, scheduled_date);

create table if not exists public.zinker_pipeline_runs (
  id bigint generated always as identity primary key,
  event_type text not null,
  episode_id integer references public.zinker_episodes(episode_id) on delete set null,
  slot text,
  status text not null,
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_zinker_runs_episode_id on public.zinker_pipeline_runs (episode_id);
create index if not exists idx_zinker_runs_created_at on public.zinker_pipeline_runs (created_at desc);

create table if not exists public.zinker_analytics (
  id bigint generated always as identity primary key,
  episode_id integer not null references public.zinker_episodes(episode_id) on delete cascade,
  platform text not null check (platform in ('youtube', 'instagram', 'facebook')),
  views bigint not null default 0,
  likes bigint not null default 0,
  comments bigint not null default 0,
  avg_view_percentage numeric(5, 2),
  fetched_at timestamptz not null default now(),
  unique (episode_id, platform)
);

create index if not exists idx_zinker_analytics_episode_id on public.zinker_analytics (episode_id);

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

do $$
declare t text;
begin
  foreach t in array array['config', 'playlists', 'episodes'] loop
    if not exists (
      select 1 from pg_trigger
      where tgname = 'trg_zinker_' || t || '_updated_at'
        and tgrelid = ('public.zinker_' || t)::regclass
        and not tgisinternal
    ) then
      execute format(
        'create trigger trg_zinker_%1$s_updated_at before update on public.zinker_%1$s for each row execute function public.tg_zinker_set_updated_at()',
        t
      );
    end if;
  end loop;
end $$;

grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on public.zinker_config, public.zinker_playlists, public.zinker_episodes, public.zinker_pipeline_runs, public.zinker_analytics to authenticated;
grant all on public.zinker_config, public.zinker_playlists, public.zinker_episodes, public.zinker_pipeline_runs, public.zinker_analytics to service_role;
grant usage, select on all sequences in schema public to authenticated, service_role;

do $$
declare t text;
begin
  foreach t in array array['zinker_config', 'zinker_playlists', 'zinker_episodes', 'zinker_pipeline_runs', 'zinker_analytics'] loop
    if not (select relrowsecurity from pg_class where oid = ('public.' || t)::regclass) then
      execute format('alter table public.%I enable row level security', t);
    end if;
  end loop;
end $$;

-- Fail-closed admin predicate: requires non-anonymous, email-verified JWT matching non-empty zinker_config.admin_email.
create or replace function public.zinker_is_admin()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce(
      (((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean,
      (((select auth.jwt()) ->> 'email_verified'))::boolean,
      false
    ) = true
    and exists (
      select 1
      from public.zinker_config c
      where c.id = 'default'
        and nullif(btrim(c.admin_email), '') is not null
        and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = lower(btrim(c.admin_email))
    );
$$;

revoke all on function public.zinker_is_admin() from public;
grant execute on function public.zinker_is_admin() to authenticated, service_role;

-- Authenticated verified creator access (fails closed if zinker_config.admin_email is null/empty)
drop policy if exists "zinker_config_admin" on public.zinker_config;
create policy "zinker_config_admin" on public.zinker_config
  for all to authenticated
  using (public.zinker_is_admin())
  with check (
    public.zinker_is_admin()
    and lower(btrim(coalesce(admin_email, ''))) = lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), '')))
  );

drop policy if exists "zinker_playlists_admin" on public.zinker_playlists;
create policy "zinker_playlists_admin" on public.zinker_playlists
  for all to authenticated
  using (public.zinker_is_admin())
  with check (public.zinker_is_admin());

drop policy if exists "zinker_episodes_admin" on public.zinker_episodes;
create policy "zinker_episodes_admin" on public.zinker_episodes
  for all to authenticated
  using (public.zinker_is_admin())
  with check (public.zinker_is_admin());

drop policy if exists "zinker_runs_admin" on public.zinker_pipeline_runs;
create policy "zinker_runs_admin" on public.zinker_pipeline_runs
  for all to authenticated
  using (public.zinker_is_admin())
  with check (public.zinker_is_admin());

drop policy if exists "zinker_analytics_admin" on public.zinker_analytics;
create policy "zinker_analytics_admin" on public.zinker_analytics
  for all to authenticated
  using (public.zinker_is_admin())
  with check (public.zinker_is_admin());

-- Dedicated public-read storage bucket for Zinker MP4s
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('zinker-media', 'zinker-media', true, 52428800, array['video/mp4', 'image/png', 'image/jpeg', 'image/webp'])
on conflict (id) do update set public = excluded.public, file_size_limit = excluded.file_size_limit, allowed_mime_types = excluded.allowed_mime_types;

do $$
begin
  if not exists (select 1 from pg_policies where schemaname = 'storage' and tablename = 'objects' and policyname = 'zinker_media_public_read') then
    execute $p$
      create policy "zinker_media_public_read" on storage.objects
  for select to public
  using (bucket_id = 'zinker-media')
    $p$;
  end if;
end $$;

do $$
begin
  if not exists (
    select 1 from pg_policies
    where schemaname = 'storage'
      and tablename = 'objects'
      and policyname = 'zinker_media_admin_insert'
      and coalesce(with_check, '') like '%zinker_is_admin%'
  ) then
    execute 'drop policy if exists "zinker_media_admin_insert" on storage.objects';
    execute $p$
      create policy "zinker_media_admin_insert" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'zinker-media' and public.zinker_is_admin())
    $p$;
  end if;
end $$;

do $$
begin
  if not exists (
    select 1 from pg_policies
    where schemaname = 'storage'
      and tablename = 'objects'
      and policyname = 'zinker_media_admin_update'
      and coalesce(qual, '') like '%zinker_is_admin%'
      and coalesce(with_check, '') like '%zinker_is_admin%'
  ) then
    execute 'drop policy if exists "zinker_media_admin_update" on storage.objects';
    execute $p$
      create policy "zinker_media_admin_update" on storage.objects
  for update to authenticated
  using (bucket_id = 'zinker-media' and public.zinker_is_admin())
  with check (bucket_id = 'zinker-media' and public.zinker_is_admin())
    $p$;
  end if;
end $$;

do $$
begin
  if not exists (
    select 1 from pg_policies
    where schemaname = 'storage'
      and tablename = 'objects'
      and policyname = 'zinker_media_admin_delete'
      and coalesce(qual, '') like '%zinker_is_admin%'
  ) then
    execute 'drop policy if exists "zinker_media_admin_delete" on storage.objects';
    execute $p$
      create policy "zinker_media_admin_delete" on storage.objects
  for delete to authenticated
  using (bucket_id = 'zinker-media' and public.zinker_is_admin())
    $p$;
  end if;
end $$;
