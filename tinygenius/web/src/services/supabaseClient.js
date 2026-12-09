import { createClient } from '@supabase/supabase-js';
import {
  DEFAULT_CONTENT_BRAIN,
  DEMO_PLAYLISTS,
  DEMO_STATUS_DATA,
} from '../data/defaults';

export const SUPABASE_URL = (
  import.meta.env.VITE_SUPABASE_URL || 'https://hpjicwtndgxrcqeytjnn.supabase.co'
).trim();

export const SUPABASE_PUBLISHABLE_KEY = (
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY ||
  'sb_publishable_r-bTULb4hV28JZEtUDv87Q_f41YFcIa'
).trim();

export const ALLOWED_CREATOR_EMAIL = (
  import.meta.env.VITE_SUPABASE_ADMIN_EMAIL || 'tiny.genius.tiny@gmail.com'
).trim().toLowerCase();

export const supabase = createClient(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, {
  auth: {
    persistSession: true,
    autoRefreshToken: true,
    detectSessionInUrl: true,
  },
});

export function isCreatorSession(session) {
  const email = session?.user?.email?.trim().toLowerCase();
  return Boolean(session?.user && email === ALLOWED_CREATOR_EMAIL && !session.user.is_anonymous);
}

export async function getSupabaseSession() {
  const { data, error } = await supabase.auth.getSession();
  if (error) return null;
  return data?.session || null;
}

export function onSupabaseAuthChange(callback) {
  const { data } = supabase.auth.onAuthStateChange((event, session) => {
    callback(event, session);
  });
  return () => data?.subscription?.unsubscribe();
}

export async function signInWithPassword(email, password) {
  const { data, error } = await supabase.auth.signInWithPassword({
    email: email.trim(),
    password,
  });
  if (error) throw new Error(error.message);
  return data.session;
}

export async function signUpCreator(email, password) {
  const cleanEmail = email.trim();
  if (cleanEmail.toLowerCase() !== ALLOWED_CREATOR_EMAIL) {
    throw new Error(`Studio registration is restricted to ${ALLOWED_CREATOR_EMAIL}.`);
  }
  const { data, error } = await supabase.auth.signUp({
    email: cleanEmail,
    password,
    options: {
      emailRedirectTo: typeof window !== 'undefined' ? window.location.origin + window.location.pathname : undefined,
    },
  });
  if (error) throw new Error(error.message);
  return {
    session: data.session,
    needsEmailConfirm: !data.session,
  };
}

export async function sendMagicLink(email) {
  const cleanEmail = email.trim();
  const { error } = await supabase.auth.signInWithOtp({
    email: cleanEmail,
    options: {
      emailRedirectTo: typeof window !== 'undefined' ? window.location.origin + window.location.pathname : undefined,
    },
  });
  if (error) throw new Error(error.message);
}

export async function signOutSupabase() {
  const { error } = await supabase.auth.signOut();
  if (error) throw new Error(error.message);
}

export async function fetchSupabaseStudioState() {
  const session = await getSupabaseSession();
  if (!isCreatorSession(session)) {
    throw new Error(`Sign in to Supabase Auth as ${ALLOWED_CREATOR_EMAIL} to load live cloud tables.`);
  }

  const [cfgRes, plRes, epRes, brRes, runsRes, analyticsRes] = await Promise.all([
    supabase.from('studio_config').select('config,updated_at').eq('id', 'default').maybeSingle(),
    supabase
      .from('playlists')
      .select('*')
      .order('publish_time_ist', { ascending: true })
      .order('playlist_volume', { ascending: true }),
    supabase
      .from('episodes')
      .select('*')
      .order('sequence_no', { ascending: true }),
    supabase.from('content_brain').select('*').eq('id', 'default').maybeSingle(),
    supabase
      .from('pipeline_runs')
      .select('*')
      .order('created_at', { ascending: false })
      .limit(25),
    supabase
      .from('episode_analytics')
      .select('episode_id,platform,views,likes,comments,avg_view_percentage,fetched_at')
      .order('fetched_at', { ascending: false }),
  ]);

  if (epRes.error) throw new Error(epRes.error.message);
  if (plRes.error) throw new Error(plRes.error.message);

  const cfgObj = cfgRes.data?.config || {};
  const episodes = epRes.data || [];
  const playlists = plRes.data || [];
  const analytics = !analyticsRes?.error && Array.isArray(analyticsRes?.data) ? analyticsRes.data : [];

  const statusData = {
    channel_name: cfgObj.channel_name || DEMO_STATUS_DATA.channel_name || 'Tiny Genius',
    launch_start_date: cfgObj.launch_start_date || '2026-12-07',
    timezone: cfgObj.timezone || 'Asia/Kolkata',
    daily_quota: cfgObj.daily_quota || 6,
    social_handles: cfgObj.social_handles || DEMO_STATUS_DATA.social_handles || {},
    notes: cfgObj.notes || '',
    episodes,
  };

  const playlistsData = {
    generated_at: new Date().toISOString(),
    playlists: playlists.length ? playlists : structuredClone(DEMO_PLAYLISTS.playlists),
  };

  const brainRow = brRes.data;
  const brainData = brainRow
    ? {
        version: brainRow.version || DEFAULT_CONTENT_BRAIN.version,
        updated_at: brainRow.updated_at || new Date().toISOString(),
        active_strategy: brainRow.active_strategy || DEFAULT_CONTENT_BRAIN.active_strategy,
        hook_frameworks: brainRow.hook_frameworks || DEFAULT_CONTENT_BRAIN.hook_frameworks,
        retention_rules: brainRow.retention_rules || DEFAULT_CONTENT_BRAIN.retention_rules,
        series_directives: brainRow.series_directives || DEFAULT_CONTENT_BRAIN.series_directives,
        banned_cliches: brainRow.banned_cliches || DEFAULT_CONTENT_BRAIN.banned_cliches,
        winning_patterns: brainRow.winning_patterns || DEFAULT_CONTENT_BRAIN.winning_patterns,
        critic_rubric: brainRow.critic_rubric || DEFAULT_CONTENT_BRAIN.critic_rubric,
      }
    : structuredClone(DEFAULT_CONTENT_BRAIN);

  const localJobs = (runsRes.data || []).map((r) => ({
    job_id: `sb-${r.id}`,
    action: r.event_type,
    episode_id: r.episode_id,
    slot: r.slot,
    status: r.status === 'ok' ? 'completed' : r.status === 'error' ? 'failed' : r.status,
    created_at: r.created_at,
    duration_sec: r.duration_sec,
    details: r.details,
  }));

  return {
    statusData,
    playlistsData,
    brainData,
    analytics,
    studioConfig: cfgObj,
    fileSha: null,
    brainSha: null,
    runs: [],
    localJobs,
    localOverview: null,
  };
}

export async function updateSupabaseEpisode(episodeId, patch) {
  const cleanPatch = { ...patch };
  if (cleanPatch.youtube_scheduled_at === '') cleanPatch.youtube_scheduled_at = null;
  if (cleanPatch.facebook_scheduled_at === '') cleanPatch.facebook_scheduled_at = null;

  const { data, error } = await supabase
    .from('episodes')
    .update(cleanPatch)
    .eq('episode_id', Number(episodeId))
    .select('*')
    .single();

  if (error) throw new Error(error.message);
  return data;
}

export async function updateSupabaseBrain(brainData) {
  const row = {
    id: 'default',
    version: String(brainData.version || '1.0.0'),
    active_strategy: String(brainData.active_strategy || 'groq:openai/gpt-oss-120b'),
    hook_frameworks: brainData.hook_frameworks || {},
    retention_rules: brainData.retention_rules || {},
    series_directives: brainData.series_directives || {},
    banned_cliches: brainData.banned_cliches || [],
    winning_patterns: brainData.winning_patterns || [],
    critic_rubric: brainData.critic_rubric || {},
  };

  const { data, error } = await supabase
    .from('content_brain')
    .upsert(row, { onConflict: 'id' })
    .select('*')
    .single();

  if (error) throw new Error(error.message);
  return data;
}

export function subscribeSupabaseRealtime(onDelta, onStatus) {
  const channel = supabase
    .channel('tiny-genius-studio-realtime')
    .on('postgres_changes', { event: '*', schema: 'public', table: 'episodes' }, (payload) =>
      onDelta('episodes', payload)
    )
    .on('postgres_changes', { event: '*', schema: 'public', table: 'playlists' }, (payload) =>
      onDelta('playlists', payload)
    )
    .on('postgres_changes', { event: '*', schema: 'public', table: 'content_brain' }, (payload) =>
      onDelta('content_brain', payload)
    )
    .on('postgres_changes', { event: 'INSERT', schema: 'public', table: 'pipeline_runs' }, (payload) =>
      onDelta('pipeline_runs', payload)
    )
    .on('postgres_changes', { event: '*', schema: 'public', table: 'episode_analytics' }, (payload) =>
      onDelta('episode_analytics', payload)
    )
    .on('postgres_changes', { event: '*', schema: 'public', table: 'studio_config' }, (payload) =>
      onDelta('studio_config', payload)
    )
    .subscribe((status) => {
      if (onStatus) onStatus(status);
    });

  return () => {
    supabase.removeChannel(channel);
  };
}

/**
 * Invoke the server-side `dispatch-github` Edge Function using the active
 * Supabase creator session JWT so no GitHub PAT is ever needed on client devices.
 */
export async function invokeDispatchEdge(body) {
  const session = await getSupabaseSession();
  if (!isCreatorSession(session)) {
    throw new Error(`Sign in as ${ALLOWED_CREATOR_EMAIL} to trigger cloud actions.`);
  }

  const { data, error } = await supabase.functions.invoke('dispatch-github', { body });
  if (error) {
    let detail = error.message || 'Edge Function invocation failed.';
    if (error.context && typeof error.context.json === 'function') {
      try {
        const errJson = await error.context.json();
        if (errJson?.error) detail = errJson.error;
      } catch {
        // Ignore JSON parse fallback errors
      }
    }
    throw new Error(detail);
  }
  if (data?.error) {
    throw new Error(data.error);
  }
  return data;
}
