-- Idempotent migration: add public.zinker_analytics to the dedicated Zinker Supabase project.
-- Safe to re-run without taking unnecessary heavy locks.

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

grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on public.zinker_analytics to authenticated;
grant all on public.zinker_analytics to service_role;
grant usage, select on all sequences in schema public to authenticated, service_role;

do $$
begin
  if not (select relrowsecurity from pg_class where oid = 'public.zinker_analytics'::regclass) then
    alter table public.zinker_analytics enable row level security;
  end if;
end $$;

drop policy if exists "zinker_analytics_admin" on public.zinker_analytics;
create policy "zinker_analytics_admin" on public.zinker_analytics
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
