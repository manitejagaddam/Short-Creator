import {
  BRAIN_FILE_PATH,
  DEFAULT_CONTENT_BRAIN,
  DEMO_ANALYTICS,
  DEMO_INSIGHTS_HISTORY,
  DEMO_PLAYLISTS,
  DEMO_RUNS,
  DEMO_STATUS_DATA,
  DEMO_STUDIO_CONFIG,
  INSIGHTS_FILE_PATH,
  PLAYLISTS_FILE_PATH,
  STATUS_FILE_PATH,
  WORKFLOW_FILE,
} from '../data/defaults';
import { buildAnalyticsFromInsightsHistory } from '../utils/analyticsInsights';
import { decodeBase64Utf8, encodeBase64Utf8 } from '../utils/formatters';
import {
  fetchSupabaseStudioState,
  invokeDispatchEdge,
  updateSupabaseBrain,
  updateSupabaseEpisode,
} from './supabaseClient';

const STORAGE_CFG_V2 = 'tg_studio_cfg_v2';
const STORAGE_PAT_V2 = 'tg_studio_pat_v2';
const LEGACY_CFG_V1 = 'tg_cloud_cfg_v1';
const LEGACY_PAT_V1 = 'tg_cloud_pat_v1';

export function getDefaultConfig() {
  const isLocalHost =
    typeof window !== 'undefined' &&
    ['127.0.0.1', 'localhost'].includes(window.location.hostname) &&
    window.location.port === '8787';

  let cfg = {
    mode: isLocalHost ? 'local' : 'supabase',
    owner: 'manitejagaddam',
    repo: 'tiny-genius-shorts',
    branch: 'main',
    localUrl: isLocalHost ? window.location.origin : 'http://127.0.0.1:8787',
    pat: '',
  };

  try {
    const savedV2 = localStorage.getItem(STORAGE_CFG_V2);
    const savedPatV2 = localStorage.getItem(STORAGE_PAT_V2);
    if (savedV2) {
      cfg = { ...cfg, ...JSON.parse(savedV2) };
    } else {
      const legacyV1 = localStorage.getItem(LEGACY_CFG_V1);
      if (legacyV1) {
        cfg = { ...cfg, ...JSON.parse(legacyV1) };
      }
    }
    const pat = savedPatV2 ?? localStorage.getItem(LEGACY_PAT_V1) ?? '';
    cfg.pat = pat;
    if (pat && !savedV2) {
      cfg.mode = 'github';
    }
  } catch {
    // Ignore storage access errors in restricted environments
  }
  return cfg;
}

export function persistConfig(cfg) {
  try {
    localStorage.setItem(
      STORAGE_CFG_V2,
      JSON.stringify({
        mode: cfg.mode,
        owner: cfg.owner,
        repo: cfg.repo,
        branch: cfg.branch,
        localUrl: cfg.localUrl,
      })
    );
    const trimmedPat = String(cfg.pat || '').trim();
    if (trimmedPat) {
      localStorage.setItem(STORAGE_PAT_V2, trimmedPat);
    }
  } catch {
    // Ignore storage write errors
  }
}

export function clearStoredPat() {
  try {
    localStorage.removeItem(STORAGE_PAT_V2);
    localStorage.removeItem(LEGACY_PAT_V1);
  } catch {
    // Ignore storage errors
  }
}

export async function ghFetch(cfg, apiPath, options = {}) {
  const token = String(cfg.pat || '').trim();
  if (!token) {
    throw new Error('GitHub Fine-Grained PAT is required for GitHub Cloud API mode.');
  }
  const url = `https://api.github.com${apiPath}`;
  const headers = {
    Accept: 'application/vnd.github+json',
    Authorization: `Bearer ${token}`,
    'X-GitHub-Api-Version': '2022-11-28',
    ...(options.headers || {}),
  };
  const resp = await fetch(url, { ...options, headers });
  if (resp.status === 204) return null;
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { message: text };
  }
  if (!resp.ok) {
    const msg = (data && data.message) || `GitHub API HTTP ${resp.status}`;
    if (resp.status === 404 && apiPath.includes('/dispatches')) {
      throw new Error(
        `GitHub returned 404 for ${cfg.owner}/${cfg.repo}. On a private repo, your PAT must include this repo with Actions: Read & Write and Contents: Read & Write permissions.`
      );
    }
    throw new Error(`${msg} (${resp.status})`);
  }
  return data;
}

async function localFetch(cfg, apiPath, options = {}) {
  const base = (cfg.localUrl || 'http://127.0.0.1:8787').replace(/\/+$/, '');
  const resp = await fetch(`${base}${apiPath}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
  });
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { error: text };
  }
  if (!resp.ok) {
    throw new Error((data && data.error) || `Local Studio API HTTP ${resp.status}`);
  }
  return data;
}

export function normalizeBrain(raw) {
  const base = structuredClone(DEFAULT_CONTENT_BRAIN);
  if (!raw || typeof raw !== 'object' || Object.keys(raw).length === 0) return base;
  return {
    ...base,
    ...raw,
    hook_frameworks:
      raw.hook_frameworks && typeof raw.hook_frameworks === 'object' && !Array.isArray(raw.hook_frameworks)
        ? { ...base.hook_frameworks, ...raw.hook_frameworks }
        : base.hook_frameworks,
    retention_rules:
      raw.retention_rules && typeof raw.retention_rules === 'object' && !Array.isArray(raw.retention_rules)
        ? { ...base.retention_rules, ...raw.retention_rules }
        : base.retention_rules,
    series_directives: {
      ...base.series_directives,
      ...(raw.series_directives || {}),
    },
    banned_cliches: Array.isArray(raw.banned_cliches) ? raw.banned_cliches : base.banned_cliches,
    winning_patterns: Array.isArray(raw.winning_patterns) ? raw.winning_patterns : base.winning_patterns,
    critic_rubric: {
      ...base.critic_rubric,
      ...(raw.critic_rubric || {}),
      weights: {
        ...base.critic_rubric.weights,
        ...((raw.critic_rubric && raw.critic_rubric.weights) || {}),
      },
    },
  };
}

export async function syncStudioData(cfg) {
  if (cfg.mode === 'supabase') {
    return await fetchSupabaseStudioState();
  }

  if (cfg.mode === 'demo') {
    return {
      statusData: structuredClone(DEMO_STATUS_DATA),
      playlistsData: structuredClone(DEMO_PLAYLISTS),
      brainData: structuredClone(DEFAULT_CONTENT_BRAIN),
      analytics: structuredClone(DEMO_ANALYTICS),
      insightsHistory: structuredClone(DEMO_INSIGHTS_HISTORY),
      studioConfig: structuredClone(DEMO_STUDIO_CONFIG),
      fileSha: null,
      brainSha: null,
      runs: structuredClone(DEMO_RUNS),
      localJobs: [],
      localOverview: null,
    };
  }

  if (cfg.mode === 'local') {
    const [overview, epPayload, plPayload, brainRes, jobsRes] = await Promise.all([
      localFetch(cfg, '/api/overview'),
      localFetch(cfg, '/api/episodes'),
      localFetch(cfg, '/api/playlists').catch(() => DEMO_PLAYLISTS),
      localFetch(cfg, '/api/brain').catch(() => ({ brain: DEFAULT_CONTENT_BRAIN })),
      localFetch(cfg, '/api/jobs').catch(() => ({ jobs: [] })),
    ]);

    const insightsHistory = overview.insights_history || overview.insights || null;
    const episodesList = epPayload.episodes || [];
    const localAnalytics = Array.isArray(overview.analytics) && overview.analytics.length > 0
      ? overview.analytics
      : buildAnalyticsFromInsightsHistory(insightsHistory, episodesList);

    return {
      statusData: {
        launch_start_date: overview.launch_start_date || '2026-12-07',
        timezone: overview.timezone || 'Asia/Kolkata',
        daily_quota: overview.daily_quota || 6,
        episodes: episodesList,
      },
      playlistsData: plPayload,
      brainData: normalizeBrain(brainRes.brain || brainRes),
      analytics: localAnalytics,
      insightsHistory,
      studioConfig: overview.token_health ? { token_health: overview.token_health } : {},
      fileSha: null,
      brainSha: null,
      runs: [],
      localJobs: jobsRes.jobs || [],
      localOverview: overview,
    };
  }

  // GitHub Cloud API mode
  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  const branch = encodeURIComponent(cfg.branch);

  const fileRes = await ghFetch(
    cfg,
    `/repos/${owner}/${repo}/contents/${STATUS_FILE_PATH}?ref=${branch}`
  );
  const statusData = JSON.parse(decodeBase64Utf8(fileRes.content));

  let playlistsData = structuredClone(DEMO_PLAYLISTS);
  try {
    const plRes = await ghFetch(
      cfg,
      `/repos/${owner}/${repo}/contents/${PLAYLISTS_FILE_PATH}?ref=${branch}`
    );
    playlistsData = JSON.parse(decodeBase64Utf8(plRes.content));
  } catch {
    // Fallback to default playlists catalog
  }

  let brainData = structuredClone(DEFAULT_CONTENT_BRAIN);
  let brainSha = null;
  try {
    const brRes = await ghFetch(
      cfg,
      `/repos/${owner}/${repo}/contents/${BRAIN_FILE_PATH}?ref=${branch}`
    );
    brainSha = brRes.sha;
    brainData = normalizeBrain(JSON.parse(decodeBase64Utf8(brRes.content)));
  } catch {
    // content_brain.json not committed yet — use defaults until saved
  }

  let insightsHistory = null;
  try {
    const insRes = await ghFetch(
      cfg,
      `/repos/${owner}/${repo}/contents/${INSIGHTS_FILE_PATH}?ref=${branch}`
    );
    insightsHistory = JSON.parse(decodeBase64Utf8(insRes.content));
  } catch {
    // insights_history.json not committed yet
  }

  let runs = [];
  try {
    const runsRes = await ghFetch(cfg, `/repos/${owner}/${repo}/actions/runs?per_page=15`);
    runs = (runsRes && runsRes.workflow_runs) || [];
  } catch {
    runs = [];
  }

  const ghAnalytics = buildAnalyticsFromInsightsHistory(insightsHistory, statusData?.episodes || []);

  return {
    statusData,
    playlistsData,
    brainData,
    analytics: ghAnalytics,
    insightsHistory,
    studioConfig: {},
    fileSha: fileRes.sha,
    brainSha,
    runs,
    localJobs: [],
    localOverview: null,
  };
}

export async function saveEpisodeUpdate(cfg, statusData, fileSha, episodeId, patch) {
  const nextData = structuredClone(statusData);
  const idx = nextData.episodes.findIndex((e) => Number(e.episode_id) === Number(episodeId));
  if (idx === -1) throw new Error(`Episode ${episodeId} not found`);

  const updatedEp = {
    ...nextData.episodes[idx],
    ...patch,
    updated_at: new Date().toISOString(),
  };
  nextData.episodes[idx] = updatedEp;

  if (cfg.mode === 'supabase') {
    const updatedRow = await updateSupabaseEpisode(episodeId, patch);
    nextData.episodes[idx] = { ...updatedEp, ...updatedRow };
    return { statusData: nextData, fileSha: null, episode: nextData.episodes[idx] };
  }

  if (cfg.mode === 'demo') {
    return { statusData: nextData, fileSha, episode: updatedEp };
  }

  if (cfg.mode === 'local') {
    const res = await localFetch(cfg, `/api/episodes/${episodeId}`, {
      method: 'POST',
      body: JSON.stringify(patch),
    });
    nextData.episodes[idx] = res.episode || updatedEp;
    return { statusData: nextData, fileSha: null, episode: nextData.episodes[idx] };
  }

  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  const jsonStr = `${JSON.stringify(nextData, null, 2)}\n`;
  const putRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${STATUS_FILE_PATH}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: `Update Ep ${episodeId} metadata via Tiny Genius Studio`,
      content: encodeBase64Utf8(jsonStr),
      sha: fileSha,
      branch: cfg.branch,
    }),
  });

  return {
    statusData: nextData,
    fileSha: putRes.content.sha,
    episode: updatedEp,
  };
}

export async function saveContentBrain(cfg, brainData, brainSha) {
  const payload = {
    ...brainData,
    updated_at: new Date().toISOString(),
  };

  if (cfg.mode === 'supabase') {
    const savedRow = await updateSupabaseBrain(payload);
    return { brainData: normalizeBrain(savedRow || payload), brainSha: null };
  }

  if (cfg.mode === 'demo') {
    return { brainData: payload, brainSha };
  }

  if (cfg.mode === 'local') {
    const res = await localFetch(cfg, '/api/brain', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    return { brainData: normalizeBrain(res.brain || payload), brainSha: null };
  }

  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  const body = {
    message: 'Update AI Content Brain via Tiny Genius Studio',
    content: encodeBase64Utf8(`${JSON.stringify(payload, null, 2)}\n`),
    branch: cfg.branch,
  };
  if (brainSha) {
    body.sha = brainSha;
  }

  const putRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${BRAIN_FILE_PATH}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

  return {
    brainData: payload,
    brainSha: putRes.content.sha,
  };
}

export async function dispatchPipelineAction(cfg, inputs, extra = {}) {
  if (cfg.mode === 'demo') {
    return {
      ok: true,
      mode: 'demo',
      simulatedRun: {
        id: Date.now(),
        run_number: 43,
        name: 'Tiny Genius 6x/Day Hybrid Shorts & Reels Pipeline',
        display_title: `${inputs.action} (slot=${inputs.slot || 'all'}, dry_run=${inputs.dry_run || 'false'})`,
        event: 'workflow_dispatch',
        status: 'queued',
        conclusion: null,
        created_at: new Date().toISOString(),
        html_url: `https://github.com/${cfg.owner}/${cfg.repo}/actions`,
      },
    };
  }

  if (cfg.mode === 'local') {
    const localPayload = {
      action: inputs.action,
      dry_run: inputs.dry_run === 'true',
    };
    if (extra.episode_id) localPayload.episode_id = Number(extra.episode_id);
    if (inputs.day) localPayload.day = Number(inputs.day);
    if (inputs.date) localPayload.date = inputs.date;
    if (inputs.slot && inputs.slot !== 'all') localPayload.slot = inputs.slot;
    if (inputs.schedule_days) localPayload.days = Number(inputs.schedule_days);
    if (inputs.ig_schedule_mode) localPayload.ig_mode = inputs.ig_schedule_mode;

    const jobRes = await localFetch(cfg, '/api/actions/run', {
      method: 'POST',
      body: JSON.stringify(localPayload),
    });
    return { ok: true, mode: 'local', job: jobRes.job };
  }

  const payloadInputs = {
    action: inputs.action,
    day: String(inputs.day ?? ''),
    date: String(inputs.date ?? ''),
    slot: String(inputs.slot || 'all'),
    schedule_days: String(inputs.schedule_days ?? ''),
    ig_schedule_mode: String(inputs.ig_schedule_mode || 'queue'),
    dry_run: String(inputs.dry_run || 'false'),
  };

  if (cfg.mode === 'supabase') {
    try {
      return await invokeDispatchEdge({
        op: 'dispatch',
        owner: cfg.owner,
        repo: cfg.repo,
        ref: cfg.branch,
        workflow: WORKFLOW_FILE,
        inputs: payloadInputs,
      });
    } catch (edgeErr) {
      if (!String(cfg.pat || '').trim()) {
        throw edgeErr;
      }
      // Optional browser PAT fallback if Edge Function isn't deployed yet
    }
  }

  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  await ghFetch(cfg, `/repos/${owner}/${repo}/actions/workflows/${WORKFLOW_FILE}/dispatches`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ref: cfg.branch,
      inputs: payloadInputs,
    }),
  });
  return { ok: true, mode: 'github' };
}

export async function fetchWorkflowRuns(cfg) {
  if (cfg.mode === 'supabase') {
    try {
      const edgeRes = await invokeDispatchEdge({
        op: 'runs',
        owner: cfg.owner,
        repo: cfg.repo,
      });
      if (Array.isArray(edgeRes?.workflow_runs)) {
        return edgeRes.workflow_runs;
      }
    } catch {
      // Fallback to optional PAT or Postgres pipeline_runs history if Edge Function isn't deployed yet
    }
    if (String(cfg.pat || '').trim()) {
      try {
        const owner = encodeURIComponent(cfg.owner);
        const repo = encodeURIComponent(cfg.repo);
        const res = await ghFetch(cfg, `/repos/${owner}/${repo}/actions/runs?per_page=15`);
        return (res && res.workflow_runs) || [];
      } catch {
        // Ignore PAT fallback errors and fall back to Postgres pipeline_runs
      }
    }
    const st = await fetchSupabaseStudioState();
    return st.localJobs || [];
  }
  if (cfg.mode === 'demo') return structuredClone(DEMO_RUNS);
  if (cfg.mode === 'local') {
    const res = await localFetch(cfg, '/api/jobs');
    return res.jobs || [];
  }
  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  const res = await ghFetch(cfg, `/repos/${owner}/${repo}/actions/runs?per_page=15`);
  return (res && res.workflow_runs) || [];
}

export async function fetchRunArtifacts(cfg, runId) {
  if (cfg.mode !== 'github') return [];
  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  const res = await ghFetch(cfg, `/repos/${owner}/${repo}/actions/runs/${runId}/artifacts`);
  return (res && res.artifacts) || [];
}
