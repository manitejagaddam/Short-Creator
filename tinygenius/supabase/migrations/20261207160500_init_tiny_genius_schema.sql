-- Tiny Genius Studio Schema (Postgres 15+, Supabase Auth + RLS + Storage + Realtime)

create table if not exists public.studio_config (
  id text primary key default 'default',
  config jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.playlists (
  key text primary key,
  series_key text not null,
  series text not null,
  playlist_name text not null,
  playlist_volume integer not null default 1,
  slot text not null,
  publish_time_ist text not null default '07:30',
  visual_mode text not null default 'storybook_ai',
  use_mascot boolean not null default false,
  description text not null default '',
  privacy text not null default 'public',
  youtube_playlist_id text,
  youtube_playlist_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.episodes (
  episode_id integer primary key,
  sequence_no integer not null,
  playlist_key text not null references public.playlists(key) on update cascade on delete restrict,
  day integer not null check (day >= 1),
  week integer not null check (week >= 1),
  week_label text not null,
  scheduled_date date not null,
  slot text not null,
  publish_time_ist text not null default '07:30',
  series text not null,
  series_key text not null,
  playlist_name text not null,
  playlist_volume integer not null default 1,
  playlist_order integer not null default 1,
  visual_mode text not null default 'storybook_ai',
  use_mascot boolean not null default false,
  title text not null,
  hook text not null default '',
  takeaway text not null default '',
  visual_idea text not null default '',
  youtube_title text not null default '',
  youtube_description text not null default '',
  youtube_tags jsonb not null default '[]'::jsonb,
  instagram_caption text not null default '',
  status text not null default 'pending' check (status in ('pending', 'generated', 'scheduled', 'uploaded')),
  video_path text,
  poster_path text,
  storage_video_url text,
  storage_poster_url text,
  youtube_url text,
  youtube_playlist_id text,
  youtube_scheduled_at timestamptz,
  instagram_url text,
  instagram_schedule_note text,
  facebook_url text,
  facebook_scheduled_at timestamptz,
  critic_score numeric(5, 2),
  llm_source text,
  visual_source text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_episodes_playlist_key on public.episodes (playlist_key);
create index if not exists idx_episodes_day_time on public.episodes (day, publish_time_ist, episode_id);
create index if not exists idx_episodes_status_date on public.episodes (status, scheduled_date);
create index if not exists idx_episodes_series_key on public.episodes (series_key);

create table if not exists public.content_brain (
  id text primary key default 'default',
  version text not null default '1.0.0',
  active_strategy text not null default 'groq:openai/gpt-oss-120b',
  hook_frameworks jsonb not null default '{}'::jsonb,
  retention_rules jsonb not null default '{}'::jsonb,
  series_directives jsonb not null default '{}'::jsonb,
  banned_cliches jsonb not null default '[]'::jsonb,
  winning_patterns jsonb not null default '[]'::jsonb,
  critic_rubric jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create table if not exists public.pipeline_runs (
  id bigint generated always as identity primary key,
  event_type text not null,
  episode_id integer references public.episodes(episode_id) on delete set null,
  slot text,
  status text not null,
  duration_sec numeric(8, 3),
  details jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_pipeline_runs_episode_id on public.pipeline_runs (episode_id);
create index if not exists idx_pipeline_runs_created_at on public.pipeline_runs (created_at desc);

create table if not exists public.episode_analytics (
  id bigint generated always as identity primary key,
  episode_id integer not null references public.episodes(episode_id) on delete cascade,
  platform text not null check (platform in ('youtube', 'instagram', 'facebook')),
  views bigint not null default 0,
  likes bigint not null default 0,
  comments bigint not null default 0,
  avg_view_percentage numeric(5, 2),
  fetched_at timestamptz not null default now(),
  unique (episode_id, platform)
);

create index if not exists idx_episode_analytics_episode_id on public.episode_analytics (episode_id);

-- Fixed search_path trigger for updated_at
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

drop trigger if exists trg_studio_config_updated_at on public.studio_config;
create trigger trg_studio_config_updated_at before update on public.studio_config for each row execute function public.tg_set_updated_at();

drop trigger if exists trg_playlists_updated_at on public.playlists;
create trigger trg_playlists_updated_at before update on public.playlists for each row execute function public.tg_set_updated_at();

drop trigger if exists trg_episodes_updated_at on public.episodes;
create trigger trg_episodes_updated_at before update on public.episodes for each row execute function public.tg_set_updated_at();

drop trigger if exists trg_content_brain_updated_at on public.content_brain;
create trigger trg_content_brain_updated_at before update on public.content_brain for each row execute function public.tg_set_updated_at();

-- Explicit grants (required since Postgres automatic public grants disabled)
grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on public.studio_config, public.playlists, public.episodes, public.content_brain, public.pipeline_runs, public.episode_analytics to authenticated;
grant all on public.studio_config, public.playlists, public.episodes, public.content_brain, public.pipeline_runs, public.episode_analytics to service_role;
grant usage, select on all sequences in schema public to authenticated, service_role;

-- Strict RLS scoped strictly to verified creator email (never anon, never anonymous auth)
alter table public.studio_config enable row level security;
alter table public.playlists enable row level security;
alter table public.episodes enable row level security;
alter table public.content_brain enable row level security;
alter table public.pipeline_runs enable row level security;
alter table public.episode_analytics enable row level security;

create policy "creator_studio_config_all" on public.studio_config
  for all to authenticated
  using (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "creator_playlists_all" on public.playlists
  for all to authenticated
  using (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "creator_episodes_all" on public.episodes
  for all to authenticated
  using (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "creator_content_brain_all" on public.content_brain
  for all to authenticated
  using (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "creator_pipeline_runs_all" on public.pipeline_runs
  for all to authenticated
  using (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "creator_episode_analytics_all" on public.episode_analytics
  for all to authenticated
  using (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

-- Storage bucket for generated Shorts MP4s & cover posters
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('studio-media', 'studio-media', true, 52428800, array['video/mp4', 'image/png', 'image/jpeg', 'image/webp'])
on conflict (id) do update set public = excluded.public, file_size_limit = excluded.file_size_limit, allowed_mime_types = excluded.allowed_mime_types;

create policy "studio_media_public_read" on storage.objects
  for select to public
  using (bucket_id = 'studio-media');

create policy "studio_media_creator_insert" on storage.objects
  for insert to authenticated
  with check (bucket_id = 'studio-media' and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "studio_media_creator_update" on storage.objects
  for update to authenticated
  using (bucket_id = 'studio-media' and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false)
  with check (bucket_id = 'studio-media' and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

create policy "studio_media_creator_delete" on storage.objects
  for delete to authenticated
  using (bucket_id = 'studio-media' and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com' and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false);

-- Realtime publication for live React Studio telemetry
do $$
begin
  if not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'playlists') then
    alter publication supabase_realtime add table public.playlists;
  end if;
  if not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'episodes') then
    alter publication supabase_realtime add table public.episodes;
  end if;
  if not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'content_brain') then
    alter publication supabase_realtime add table public.content_brain;
  end if;
  if not exists (select 1 from pg_publication_tables where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'pipeline_runs') then
    alter publication supabase_realtime add table public.pipeline_runs;
  end if;
end $$;
