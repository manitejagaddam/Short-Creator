-- Tiny Genius Security & Schema Hardening Migration (idempotent, lock-light)

-- 1. Add missing episode columns conditionally without unconditional table rewrites
do $$
begin
  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'episodes' and column_name = 'made_for_kids'
  ) then
    alter table public.episodes add column made_for_kids boolean not null default false;
  end if;

  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'episodes' and column_name = 'script_override'
  ) then
    alter table public.episodes add column script_override jsonb;
  end if;

  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'episodes' and column_name = 'tts_lang'
  ) then
    alter table public.episodes add column tts_lang text;
  end if;

  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'episodes' and column_name = 'tts_voice'
  ) then
    alter table public.episodes add column tts_voice text;
  end if;

  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'episodes' and column_name = 'hook_framework'
  ) then
    alter table public.episodes add column hook_framework text;
  end if;

  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'episodes' and column_name = 'dynamic_insights_note'
  ) then
    alter table public.episodes add column dynamic_insights_note text;
  end if;

  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'episodes' and column_name = 'sunday_target_hook'
  ) then
    alter table public.episodes add column sunday_target_hook text;
  end if;

  -- Enforce Series 1-3 Mascot OFF / Series 4-6 Mascot ON on new/updated rows (NOT VALID avoids full table scan lock)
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

-- 2. Harden RLS policies across all public tables to require verified creator email + non-anonymous session
drop policy if exists "creator_studio_config_all" on public.studio_config;
create policy "creator_studio_config_all" on public.studio_config
  for all to authenticated
  using (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  )
  with check (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "creator_playlists_all" on public.playlists;
create policy "creator_playlists_all" on public.playlists
  for all to authenticated
  using (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  )
  with check (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "creator_episodes_all" on public.episodes;
create policy "creator_episodes_all" on public.episodes
  for all to authenticated
  using (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  )
  with check (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "creator_content_brain_all" on public.content_brain;
create policy "creator_content_brain_all" on public.content_brain
  for all to authenticated
  using (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  )
  with check (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "creator_pipeline_runs_all" on public.pipeline_runs;
create policy "creator_pipeline_runs_all" on public.pipeline_runs
  for all to authenticated
  using (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  )
  with check (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "creator_episode_analytics_all" on public.episode_analytics;
create policy "creator_episode_analytics_all" on public.episode_analytics
  for all to authenticated
  using (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  )
  with check (
    ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

-- 3. Remove public bucket object listing (`to public`) while keeping bucket media URLs functional
-- and scoping storage.objects read/write/delete to verified authenticated creator only.
drop policy if exists "studio_media_public_read" on storage.objects;
drop policy if exists "studio_media_creator_read" on storage.objects;
create policy "studio_media_creator_read" on storage.objects
  for select to authenticated
  using (
    bucket_id = 'studio-media'
    and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "studio_media_creator_insert" on storage.objects;
create policy "studio_media_creator_insert" on storage.objects
  for insert to authenticated
  with check (
    bucket_id = 'studio-media'
    and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "studio_media_creator_update" on storage.objects;
create policy "studio_media_creator_update" on storage.objects
  for update to authenticated
  using (
    bucket_id = 'studio-media'
    and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  )
  with check (
    bucket_id = 'studio-media'
    and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );

drop policy if exists "studio_media_creator_delete" on storage.objects;
create policy "studio_media_creator_delete" on storage.objects
  for delete to authenticated
  using (
    bucket_id = 'studio-media'
    and ((select auth.jwt()) ->> 'email') = 'tiny.genius.tiny@gmail.com'
    and coalesce((((select auth.jwt()) ->> 'is_anonymous'))::boolean, false) = false
    and coalesce((((select auth.jwt()) -> 'user_metadata' ->> 'email_verified'))::boolean, false) = true
  );
