-- Idempotent migration: add public.zinker_long_episodes to the dedicated Zinker Supabase project.
-- Isolated from public.zinker_episodes (Shorts) so Shorts slot/status constraints never collide with multi-day Long episodes.

create table if not exists public.zinker_long_episodes (
  episode_id integer primary key,
  episode_code text not null default '',
  channel text not null default 'zinker',
  is_long_episode boolean not null default true,
  runtime_mode text not null default 'long_special',
  topic_source text not null default 'college_life',
  topic_score numeric(6, 2),
  trend_angle text not null default '',
  playlist_key text not null default 'zinker_comedy_specials',
  playlist_name text not null default 'Zinker Comedy Specials',
  scheduled_date date not null,
  publish_time_ist text not null default '17:30',
  title text not null,
  hook text not null default '',
  hook_framework text not null default '',
  act1_setup text not null default '',
  act2_chaos jsonb not null default '[]'::jsonb,
  act3_twist text not null default '',
  setting_hint text not null default '',
  characters jsonb not null default '[]'::jsonb,
  youtube_title text not null default '',
  youtube_description text not null default '',
  youtube_tags jsonb not null default '[]'::jsonb,
  instagram_caption text not null default '',
  status text not null default 'script_ready' check (
    status in ('script_ready', 'video_ready', 'uploaded')
    or status ~ '^rendering_day_[1-9][0-9]*$'
  ),
  aspect text not null default '16:9',
  prep_days_needed integer not null default 2 check (prep_days_needed >= 0),
  prep_day_index integer not null default 0 check (prep_day_index >= 0),
  max_images_per_day integer not null default 12 check (max_images_per_day >= 1),
  scenes_total integer not null default 0 check (scenes_total >= 0),
  scenes_done integer not null default 0 check (scenes_done >= 0),
  rendered_scene_ids jsonb not null default '[]'::jsonb,
  batches jsonb not null default '[]'::jsonb,
  last_prep_utc_date text,
  staged_scenes_urls jsonb not null default '{}'::jsonb,
  scenes_timing jsonb not null default '[]'::jsonb,
  story_override jsonb,
  duration_sec numeric(8, 2),
  video_16x9_path text,
  video_9x16_path text,
  thumbnail_path text,
  storage_video_url text,
  cloudinary_public_id text,
  youtube_url text,
  youtube_playlist_id text,
  youtube_scheduled_at timestamptz,
  instagram_url text,
  facebook_url text,
  last_uploaded_at timestamptz,
  critic_score numeric(5, 2),
  llm_source text,
  visual_source text,
  quota_blocked_until timestamptz,
  attempts integer not null default 0 check (attempts >= 0),
  quarantined boolean not null default false,
  last_error text,
  postponed_reason text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_zinker_long_episodes_status_date on public.zinker_long_episodes (status, scheduled_date);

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
begin
  if not exists (
    select 1 from pg_trigger
    where tgname = 'trg_zinker_long_episodes_updated_at'
      and tgrelid = 'public.zinker_long_episodes'::regclass
      and not tgisinternal
  ) then
    create trigger trg_zinker_long_episodes_updated_at
      before update on public.zinker_long_episodes
      for each row execute function public.tg_zinker_set_updated_at();
  end if;
end $$;

grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on public.zinker_long_episodes to authenticated;
grant all on public.zinker_long_episodes to service_role;

do $$
begin
  if not (select relrowsecurity from pg_class where oid = 'public.zinker_long_episodes'::regclass) then
    alter table public.zinker_long_episodes enable row level security;
  end if;
end $$;

drop policy if exists "zinker_long_episodes_admin" on public.zinker_long_episodes;
create policy "zinker_long_episodes_admin" on public.zinker_long_episodes
  for all to authenticated
  using (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce(
      (((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean,
      (((select auth.jwt()) ->> 'email_verified'))::boolean,
      false
    ) = true
    and exists (
      select 1 from public.zinker_config c
      where c.id = 'default'
        and nullif(btrim(c.admin_email), '') is not null
        and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = lower(btrim(c.admin_email))
    )
  )
  with check (
    coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce(
      (((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean,
      (((select auth.jwt()) ->> 'email_verified'))::boolean,
      false
    ) = true
    and exists (
      select 1 from public.zinker_config c
      where c.id = 'default'
        and nullif(btrim(c.admin_email), '') is not null
        and lower(btrim(coalesce(((select auth.jwt()) ->> 'email'), ''))) = lower(btrim(c.admin_email))
    )
  );

do $$
begin
  if exists (select 1 from pg_publication where pubname = 'supabase_realtime')
     and not exists (
       select 1 from pg_publication_tables
       where pubname = 'supabase_realtime'
         and schemaname = 'public'
         and tablename = 'zinker_long_episodes'
     ) then
    alter publication supabase_realtime add table public.zinker_long_episodes;
  end if;
end $$;
