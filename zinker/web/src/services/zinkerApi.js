import {
  DEFAULT_ZINKER_BRAIN,
  DEMO_ZINKER_PLAYLISTS,
  DEMO_ZINKER_STATUS,
  ZINKER_BRAIN_PATH,
  ZINKER_PLAYLISTS_PATH,
  ZINKER_STATUS_PATH,
  ZINKER_WORKFLOW_FILE,
} from '../data/defaults';
import { decodeBase64Utf8, encodeBase64Utf8 } from '../utils/formatters';

const STORAGE_CFG_KEY = 'zinker_studio_cfg_v1';
const STORAGE_PAT_KEY = 'zinker_studio_pat_v1';

export function getDefaultConfig() {
  const isLocalHost =
    typeof window !== 'undefined' &&
    ['127.0.0.1', 'localhost'].includes(window.location.hostname);

  let cfg = {
    mode: isLocalHost ? 'local' : 'demo',
    owner: 'manitejagaddam',
    repo: 'tiny-genius-shorts',
    branch: 'main',
    localUrl: isLocalHost && window.location.port ? window.location.origin : 'http://127.0.0.1:8788',
    pat: '',
  };

  try {
    const saved = localStorage.getItem(STORAGE_CFG_KEY);
    const savedPat = localStorage.getItem(STORAGE_PAT_KEY);
    if (saved) cfg = { ...cfg, ...JSON.parse(saved) };
    if (savedPat) cfg.pat = savedPat;
  } catch {
    // ignore storage errors
  }
  return cfg;
}

export function persistConfig(cfg) {
  try {
    localStorage.setItem(
      STORAGE_CFG_KEY,
      JSON.stringify({
        mode: cfg.mode,
        owner: cfg.owner,
        repo: cfg.repo,
        branch: cfg.branch,
        localUrl: cfg.localUrl,
      })
    );
    if (String(cfg.pat || '').trim()) {
      localStorage.setItem(STORAGE_PAT_KEY, String(cfg.pat).trim());
    }
  } catch {
    // ignore
  }
}

export function clearStoredPat() {
  try {
    localStorage.removeItem(STORAGE_PAT_KEY);
  } catch {
    // ignore
  }
}

async function localFetch(cfg, apiPath, options = {}) {
  const base = (cfg.localUrl || 'http://127.0.0.1:8788').replace(/\/+$/, '');
  const resp = await fetch(`${base}${apiPath}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
  });
  const text = await resp.text();
  const contentType = String(resp.headers.get('content-type') || '').toLowerCase();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      const looksLikeHtml = contentType.includes('text/html') || text.trimStart().startsWith('<');
      throw new Error(
        looksLikeHtml
          ? 'Zinker Studio local API unavailable (received HTML instead of JSON).'
          : `Zinker Studio API returned invalid JSON (HTTP ${resp.status}).`
      );
    }
  }
  if (!resp.ok) {
    throw new Error((data && data.error) || `Zinker Studio API HTTP ${resp.status}`);
  }
  if (contentType.includes('text/html')) {
    throw new Error('Zinker Studio local API unavailable (received HTML response).');
  }
  return data;
}

async function ghFetch(cfg, apiPath, options = {}) {
  const token = String(cfg.pat || '').trim();
  if (!token) throw new Error('GitHub PAT is required for GitHub Cloud API mode.');
  const resp = await fetch(`https://api.github.com${apiPath}`, {
    ...options,
    headers: {
      Accept: 'application/vnd.github+json',
      Authorization: `Bearer ${token}`,
      'X-GitHub-Api-Version': '2022-11-28',
      ...(options.headers || {}),
    },
  });
  if (resp.status === 204) return null;
  const text = await resp.text();
  const data = text ? JSON.parse(text) : null;
  if (!resp.ok) throw new Error((data && data.message) || `GitHub API HTTP ${resp.status}`);
  return data;
}

export async function syncStudioData(cfg) {
  if (cfg.mode === 'demo') {
    return {
      statusData: structuredClone(DEMO_ZINKER_STATUS),
      playlistsData: structuredClone(DEMO_ZINKER_PLAYLISTS),
      brainData: structuredClone(DEFAULT_ZINKER_BRAIN),
      overview: null,
      runs: [],
      localJobs: [],
      logs: { events: [], tail: '' },
      fileSha: null,
      brainSha: null,
    };
  }

  if (cfg.mode === 'local') {
    const [overview, epPayload, plPayload, brainRes, jobsRes, logsRes] = await Promise.all([
      localFetch(cfg, '/api/overview'),
      localFetch(cfg, '/api/episodes'),
      localFetch(cfg, '/api/playlists').catch(() => structuredClone(DEMO_ZINKER_PLAYLISTS)),
      localFetch(cfg, '/api/brain').catch(() => ({ brain: structuredClone(DEFAULT_ZINKER_BRAIN) })),
      localFetch(cfg, '/api/jobs').catch(() => ({ jobs: [] })),
      localFetch(cfg, '/api/logs?limit=60').catch(() => ({ events: [], tail: '' })),
    ]);

    if (!epPayload || !Array.isArray(epPayload.episodes)) {
      throw new Error('Zinker Studio local API returned an invalid episodes payload.');
    }

    return {
      statusData: {
        launch_start_date: overview.launch_start_date || '2026-12-08',
        timezone: overview.timezone || 'Asia/Kolkata',
        daily_quota: overview.daily_quota || 2,
        episodes: epPayload.episodes || [],
      },
      playlistsData: plPayload,
      brainData: { ...structuredClone(DEFAULT_ZINKER_BRAIN), ...(brainRes.brain || brainRes || {}) },
      overview,
      runs: [],
      localJobs: jobsRes.jobs || [],
      logs: logsRes,
      fileSha: null,
      brainSha: null,
    };
  }

  // GitHub mode
  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  const branch = encodeURIComponent(cfg.branch);
  const fileRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_STATUS_PATH}?ref=${branch}`);
  const statusData = JSON.parse(decodeBase64Utf8(fileRes.content));

  let playlistsData = structuredClone(DEMO_ZINKER_PLAYLISTS);
  try {
    const plRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_PLAYLISTS_PATH}?ref=${branch}`);
    playlistsData = JSON.parse(decodeBase64Utf8(plRes.content));
  } catch {
    // fallback
  }

  let brainData = structuredClone(DEFAULT_ZINKER_BRAIN);
  let brainSha = null;
  try {
    const brRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_BRAIN_PATH}?ref=${branch}`);
    brainSha = brRes.sha;
    brainData = { ...brainData, ...JSON.parse(decodeBase64Utf8(brRes.content)) };
  } catch {
    // fallback
  }

  let runs = [];
  try {
    const runsRes = await ghFetch(cfg, `/repos/${owner}/${repo}/actions/runs?per_page=15`);
    runs = (runsRes && runsRes.workflow_runs) || [];
  } catch {
    runs = [];
  }

  return {
    statusData,
    playlistsData,
    brainData,
    overview: null,
    runs,
    localJobs: [],
    logs: { events: [], tail: '' },
    fileSha: fileRes.sha,
    brainSha,
  };
}

export async function saveEpisodeUpdate(cfg, statusData, fileSha, episodeId, patch) {
  const nextData = structuredClone(statusData);
  const idx = nextData.episodes.findIndex((e) => Number(e.episode_id) === Number(episodeId));
  if (idx === -1) throw new Error(`Episode ${episodeId} not found`);

  const updatedEp = { ...nextData.episodes[idx], ...patch, updated_at: new Date().toISOString() };
  nextData.episodes[idx] = updatedEp;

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
  const putRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_STATUS_PATH}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: `Update Zinker EP${episodeId} via Zinker Studio`,
      content: encodeBase64Utf8(`${JSON.stringify(nextData, null, 2)}\n`),
      sha: fileSha,
      branch: cfg.branch,
    }),
  });
  return { statusData: nextData, fileSha: putRes.content.sha, episode: updatedEp };
}

export async function swapEpisodes(cfg, epA, epB) {
  if (cfg.mode !== 'local') {
    throw new Error('Slot swap requires Local Studio mode.');
  }
  return await localFetch(cfg, '/api/episodes/swap', {
    method: 'POST',
    body: JSON.stringify({ ep_a: Number(epA), ep_b: Number(epB) }),
  });
}

export async function saveContentBrain(cfg, brainData, brainSha) {
  const payload = { ...brainData, updated_at: new Date().toISOString() };
  if (cfg.mode === 'demo') return { brainData: payload, brainSha };
  if (cfg.mode === 'local') {
    const res = await localFetch(cfg, '/api/brain', { method: 'POST', body: JSON.stringify(payload) });
    return { brainData: res.brain || payload, brainSha: null };
  }
  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  const putRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_BRAIN_PATH}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: 'Update Zinker AI Content Brain via Studio',
      content: encodeBase64Utf8(`${JSON.stringify(payload, null, 2)}\n`),
      ...(brainSha ? { sha: brainSha } : {}),
      branch: cfg.branch,
    }),
  });
  return { brainData: payload, brainSha: putRes.content.sha };
}

export async function saveSettings(cfg, patch) {
  if (cfg.mode !== 'local') throw new Error('Settings writes require Local Studio mode.');
  return await localFetch(cfg, '/api/settings', { method: 'POST', body: JSON.stringify(patch) });
}

export async function fetchPlaylistsLive(cfg) {
  if (cfg.mode !== 'local') return structuredClone(DEMO_ZINKER_PLAYLISTS);
  return await localFetch(cfg, '/api/playlists?live=1');
}

export async function createPlaylist(cfg, payload) {
  if (cfg.mode !== 'local') throw new Error('Playlist creation requires Local Studio mode.');
  return await localFetch(cfg, '/api/playlists', { method: 'POST', body: JSON.stringify(payload) });
}

export async function draftFromStoryline(cfg, payload) {
  if (cfg.mode !== 'local') {
    throw new Error('Storyline AI drafting requires Local Studio API running on port 8788.');
  }
  return await localFetch(cfg, '/api/storyline/draft', { method: 'POST', body: JSON.stringify(payload) });
}

export async function createAndPublishStoryline(cfg, payload) {
  if (cfg.mode !== 'local') {
    throw new Error('Video rendering & publishing requires Local Studio API running on port 8788.');
  }
  return await localFetch(cfg, '/api/storyline/create', { method: 'POST', body: JSON.stringify(payload) });
}

export async function fetchJobs(cfg) {
  if (cfg.mode !== 'local') return [];
  const res = await localFetch(cfg, '/api/jobs');
  return res.jobs || [];
}

export async function fetchLogs(cfg) {
  if (cfg.mode !== 'local') return { events: [], tail: '' };
  return await localFetch(cfg, '/api/logs?limit=60');
}

export async function dispatchPipelineAction(cfg, inputs, extra = {}) {
  if (cfg.mode === 'demo') {
    return {
      mode: 'demo',
      simulatedRun: {
        id: Date.now(),
        name: `Preview: ${inputs.action}`,
        status: 'completed',
        conclusion: 'success',
        created_at: new Date().toISOString(),
      },
    };
  }
  if (cfg.mode === 'local') {
    const res = await localFetch(cfg, '/api/actions/run', {
      method: 'POST',
      body: JSON.stringify({ ...inputs, ...extra, dry_run: inputs.dry_run === 'true' }),
    });
    return { mode: 'local', job: res.job };
  }
  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  await ghFetch(cfg, `/repos/${owner}/${repo}/actions/workflows/${ZINKER_WORKFLOW_FILE}/dispatches`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ref: cfg.branch,
      inputs: {
        action: inputs.action || 'run_catchup',
        ep: String(extra.episode_id || inputs.ep || ''),
        slot: inputs.slot || 'all',
        dry_run: String(inputs.dry_run || 'false'),
      },
    }),
  });
  return { mode: 'github' };
}
