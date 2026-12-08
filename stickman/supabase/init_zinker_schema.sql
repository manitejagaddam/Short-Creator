-- Zinker Stickman Story Series Schema (Separate Supabase Project, Postgres 15+)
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
  slot text not null check (slot in ('morning_0900', 'evening_2000')),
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
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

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

drop trigger if exists trg_zinker_config_updated_at on public.zinker_config;
create trigger trg_zinker_config_updated_at before update on public.zinker_config for each row execute function public.tg_zinker_set_updated_at();

drop trigger if exists trg_zinker_playlists_updated_at on public.zinker_playlists;
create trigger trg_zinker_playlists_updated_at before update on public.zinker_playlists for each row execute function public.tg_zinker_set_updated_at();

drop trigger if exists trg_zinker_episodes_updated_at on public.zinker_episodes;
create trigger trg_zinker_episodes_updated_at before update on public.zinker_episodes for each row execute function public.tg_zinker_set_updated_at();

grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on public.zinker_config, public.zinker_playlists, public.zinker_episodes, public.zinker_pipeline_runs to authenticated;
grant all on public.zinker_config, public.zinker_playlists, public.zinker_episodes, public.zinker_pipeline_runs to service_role;
grant usage, select on all sequences in schema public to authenticated, service_role;

alter table public.zinker_config enable row level security;
alter table public.zinker_playlists enable row level security;
alter table public.zinker_episodes enable row level security;
alter table public.zinker_pipeline_runs enable row level security;

-- Authenticated non-anonymous creator access (set admin_email in zinker_config to pin strictly to one email)
create policy "zinker_config_admin" on public.zinker_config
  for all to authenticated
  using (coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "zinker_playlists_admin" on public.zinker_playlists
  for all to authenticated
  using (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      not exists (select 1 from public.zinker_config c where c.id = 'default' and c.admin_email is not null and c.admin_email <> '')
      or ((select auth.jwt()) ->> 'email') = (select c.admin_email from public.zinker_config c where c.id = 'default')
    )
  )
  with check (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      not exists (select 1 from public.zinker_config c where c.id = 'default' and c.admin_email is not null and c.admin_email <> '')
      or ((select auth.jwt()) ->> 'email') = (select c.admin_email from public.zinker_config c where c.id = 'default')
    )
  );

create policy "zinker_episodes_admin" on public.zinker_episodes
  for all to authenticated
  using (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      not exists (select 1 from public.zinker_config c where c.id = 'default' and c.admin_email is not null and c.admin_email <> '')
      or ((select auth.jwt()) ->> 'email') = (select c.admin_email from public.zinker_config c where c.id = 'default')
    )
  )
  with check (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      not exists (select 1 from public.zinker_config c where c.id = 'default' and c.admin_email is not null and c.admin_email <> '')
      or ((select auth.jwt()) ->> 'email') = (select c.admin_email from public.zinker_config c where c.id = 'default')
    )
  );

create policy "zinker_runs_admin" on public.zinker_pipeline_runs
  for all to authenticated
  using (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      not exists (select 1 from public.zinker_config c where c.id = 'default' and c.admin_email is not null and c.admin_email <> '')
      or ((select auth.jwt()) ->> 'email') = (select c.admin_email from public.zinker_config c where c.id = 'default')
    )
  )
  with check (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and (
      not exists (select 1 from public.zinker_config c where c.id = 'default' and c.admin_email is not null and c.admin_email <> '')
      or ((select auth.jwt()) ->> 'email') = (select c.admin_email from public.zinker_config c where c.id = 'default')
    )
  );

-- Dedicated public-read storage bucket for Zinker MP4s
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('zinker-media', 'zinker-media', true, 52428800, array['video/mp4', 'image/png', 'image/jpeg', 'image/webp'])
on conflict (id) do update set public = excluded.public, file_size_limit = excluded.file_size_limit, allowed_mime_types = excluded.allowed_mime_types;

create policy "zinker_media_public_read" on storage.objects
  for select to public
  using (bucket_id = 'zinker-media');

create policy "zinker_media_admin_insert" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'zinker-media' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "zinker_media_admin_update" on storage.objects
  for update to authenticated
  using (bucket_id = 'zinker-media' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (bucket_id = 'zinker-media' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "zinker_media_admin_delete" on storage.objects
  for delete to authenticated
  using (bucket_id = 'zinker-media' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);
