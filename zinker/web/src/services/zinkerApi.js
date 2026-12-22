import { workflowInputs } from '../../../../core/studio/workflow.mjs';
import {
  DEFAULT_ZINKER_BRAIN,
  DEMO_ZINKER_PLAYLISTS,
  DEMO_ZINKER_STATUS,
  ZINKER_BRAIN_PATH,
  ZINKER_INSIGHTS_PATH,
  ZINKER_PLAYLISTS_PATH,
  ZINKER_STATUS_PATH,
  ZINKER_WORKFLOW_FILE,
} from '../data/defaults';
import { decodeBase64Utf8, encodeBase64Utf8 } from '../utils/formatters';

function resolveTrackKey(ep) {
  const mode = String(ep?.runtime_mode || '').toLowerCase();
  if (mode === 'daily_short' || mode === 'cringe_tease' || mode === 'comedy_long') {
    return mode;
  }
  const slot = String(ep?.slot || '').toLowerCase();
  if (slot === 'morning_0900') return 'daily_short';
  if (slot === 'afternoon_1430') return 'cringe_tease';
  if (slot === 'evening_2000') return 'comedy_long';
  const g = String(ep?.genre || '').toLowerCase();
  if (g.includes('daily')) return 'daily_short';
  if (g.includes('cringe') || g.includes('teas') || g.includes('roast')) return 'cringe_tease';
  return 'comedy_long';
}

export function buildFallbackInsights(episodes = [], brainData = {}) {
  const summary = brainData?.insights_summary || {};
  const ytVideos = [];
  const igMedia = [];
  const fbVideos = [];

  const trackPerf = summary.track_performance
    ? structuredClone(summary.track_performance)
    : {
        daily_short: { videos: 0, reach_views: 0, likes: 0, comments: 0, shares: 0, like_view_ratio: 0, score: 0, avg_score: 0 },
        cringe_tease: { videos: 0, reach_views: 0, likes: 0, comments: 0, shares: 0, like_view_ratio: 0, score: 0, avg_score: 0 },
        comedy_long: { videos: 0, reach_views: 0, likes: 0, comments: 0, shares: 0, like_view_ratio: 0, score: 0, avg_score: 0 },
      };

  for (const ep of episodes) {
    const tk = resolveTrackKey(ep);
    const hasYt = Boolean(ep.youtube_url);
    const hasIg = Boolean(ep.instagram_url);
    const hasFb = Boolean(ep.facebook_url);
    const views = Number(ep.views || ep.yt_views || 0);
    const likes = Number(ep.likes || ep.yt_likes || 0);
    const comments = Number(ep.comments || ep.yt_comments || 0);

    if (hasYt) {
      ytVideos.push({
        platform: 'youtube',
        video_id: String(ep.youtube_url).split('/').pop() || `ep-${ep.episode_id}`,
        url: ep.youtube_url,
        title: ep.title || `Episode ${ep.episode_id}`,
        published_at: ep.updated_at || ep.scheduled_date || '',
        views,
        likes,
        comments,
        episode_id: ep.episode_id,
      });
    }
    if (hasIg) {
      igMedia.push({
        platform: 'instagram',
        media_id: `ig-ep-${ep.episode_id}`,
        permalink: ep.instagram_url,
        caption: ep.title || `Episode ${ep.episode_id}`,
        timestamp: ep.updated_at || ep.scheduled_date || '',
        views: Number(ep.ig_views || views),
        reach: Number(ep.ig_reach || views),
        likes: Number(ep.ig_likes || likes),
        comments: Number(ep.ig_comments || comments),
        episode_id: ep.episode_id,
      });
    }
    if (hasFb) {
      fbVideos.push({
        platform: 'facebook',
        video_id: `fb-ep-${ep.episode_id}`,
        url: ep.facebook_url,
        description: ep.title || `Episode ${ep.episode_id}`,
        views: Number(ep.fb_views || views),
        likes: Number(ep.fb_likes || likes),
        comments: Number(ep.fb_comments || comments),
        episode_id: ep.episode_id,
      });
    }

    if (!summary.track_performance && (hasYt || hasIg || hasFb || ep.status === 'uploaded')) {
      const bucket = trackPerf[tk] || (trackPerf[tk] = { videos: 0, reach_views: 0, likes: 0, comments: 0, shares: 0, like_view_ratio: 0, score: 0, avg_score: 0 });
      bucket.videos += 1;
      bucket.reach_views += views;
      bucket.likes += likes;
      bucket.comments += comments;
    }
  }

  const rankedTracks = Array.isArray(summary.ranked_tracks)
    ? summary.ranked_tracks
    : Object.entries(trackPerf)
        .map(([key, stats]) => ({ key, ...stats }))
        .sort((a, b) => Number(b.score || b.reach_views || b.videos || 0) - Number(a.score || a.reach_views || a.videos || 0));

  const hookPerf = summary.hook_performance || {};
  const rankedHooks = Array.isArray(summary.ranked_hooks)
    ? summary.ranked_hooks
    : Object.entries(brainData?.hook_frameworks || {}).map(([key, cfg]) => ({
        key,
        videos: Number(cfg?.performance?.videos || 0),
        reach_views: Number(cfg?.performance?.reach_views || 0),
        likes: Number(cfg?.performance?.likes || 0),
        comments: Number(cfg?.performance?.comments || 0),
        shares: Number(cfg?.performance?.shares || 0),
        like_view_ratio: Number(cfg?.performance?.like_view_ratio || 0),
        score: Number(cfg?.performance?.avg_score || 0),
        avg_score: Number(cfg?.performance?.avg_score || 0),
      }));

  return {
    updated_at: summary.last_synced_at || brainData?.updated_at || '',
    is_fallback: true,
    youtube: {
      ok: ytVideos.length > 0,
      channel: { title: 'Zinker', videos: ytVideos.length, views: ytVideos.reduce((s, v) => s + Number(v.views || 0), 0) },
      videos_count: ytVideos.length,
      videos: ytVideos,
      errors: [],
    },
    instagram: {
      ok: igMedia.length > 0,
      media_count: igMedia.length,
      media: igMedia,
    },
    facebook: {
      videos_count: fbVideos.length,
      videos: fbVideos,
    },
    recent_comments: [],
    track_performance: trackPerf,
    hook_performance: hookPerf,
    ranked_tracks: rankedTracks,
    ranked_hooks: rankedHooks,
    top_performing_track: summary.top_performing_track || rankedTracks[0]?.key || 'daily_short',
    top_performing_hook: summary.top_performing_hook || rankedHooks[0]?.key || 'daily_relatable_snap',
    comment_themes: Array.isArray(summary.comment_themes) ? summary.comment_themes : [],
    dynamic_guidance: summary.dynamic_guidance || brainData?.winning_patterns?.[0] || '',
    suggested_future_hooks: Array.isArray(summary.suggested_future_hooks) ? summary.suggested_future_hooks : [],
  };
}

const STORAGE_CFG_KEY = 'zinker_studio_cfg_v1';
const LEGACY_PAT_KEY = 'zinker_studio_pat_v1';
const LOCAL_ONLY_ACTIONS = new Set(['scheduler_install', 'scheduler_uninstall']);

export function clearStoredPat() {
  try {
    localStorage.removeItem(LEGACY_PAT_KEY);
  } catch {
    // ignore
  }
}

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
    // Purge any legacy plaintext PAT stored in localStorage.
    clearStoredPat();
    const saved = localStorage.getItem(STORAGE_CFG_KEY);
    if (saved) {
      const parsed = JSON.parse(saved);
      const { pat: _ignoredPat, ...safeSaved } = parsed && typeof parsed === 'object' ? parsed : {};
      cfg = { ...cfg, ...safeSaved, pat: '' };
    }
  } catch {
    // ignore storage errors
  }
  return cfg;
}

export function persistConfig(cfg) {
  try {
    clearStoredPat();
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
  if (apiPath.includes('/contents/') && apiPath.includes('/data/')) {
    throw new Error('Channel data is private. Select the Supabase connection in Studio.');
  }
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
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { message: text.slice(0, 200) };
    }
  }
  if (!resp.ok) throw new Error((data && data.message) || `GitHub API HTTP ${resp.status}`);
  return data;
}

export async function syncStudioData(cfg) {
  if (cfg.mode === 'demo') {
    const statusData = structuredClone(DEMO_ZINKER_STATUS);
    const brainData = structuredClone(DEFAULT_ZINKER_BRAIN);
    return {
      statusData,
      playlistsData: structuredClone(DEMO_ZINKER_PLAYLISTS),
      brainData,
      insightsData: buildFallbackInsights(statusData.episodes, brainData),
      overview: null,
      runs: [],
      localJobs: [],
      logs: { events: [], tail: '' },
      fileSha: null,
      brainSha: null,
    };
  }

  if (cfg.mode === 'local') {
    const [overview, epPayload, plPayload, brainRes, jobsRes, logsRes, insightsRes] = await Promise.all([
      localFetch(cfg, '/api/overview'),
      localFetch(cfg, '/api/episodes'),
      localFetch(cfg, '/api/playlists').catch(() => structuredClone(DEMO_ZINKER_PLAYLISTS)),
      localFetch(cfg, '/api/brain').catch(() => ({ brain: structuredClone(DEFAULT_ZINKER_BRAIN) })),
      localFetch(cfg, '/api/jobs').catch(() => ({ jobs: [] })),
      localFetch(cfg, '/api/logs?limit=60').catch(() => ({ events: [], tail: '' })),
      localFetch(cfg, '/api/insights').catch(() => null),
    ]);

    if (!epPayload || !Array.isArray(epPayload.episodes)) {
      throw new Error('Zinker Studio local API returned an invalid episodes payload.');
    }

    const mergedBrain = { ...structuredClone(DEFAULT_ZINKER_BRAIN), ...(brainRes.brain || brainRes || {}) };
    const rawInsights = insightsRes?.insights || insightsRes;
    const hasInsights = rawInsights && typeof rawInsights === 'object' && Object.keys(rawInsights).length > 0;
    const insightsData = hasInsights
      ? rawInsights
      : buildFallbackInsights(epPayload.episodes || [], mergedBrain);

    return {
      statusData: {
        launch_start_date: overview.launch_start_date || '2026-12-08',
        timezone: overview.timezone || 'Asia/Kolkata',
        daily_quota: overview.daily_quota || 3,
        episodes: epPayload.episodes || [],
      },
      playlistsData: plPayload,
      brainData: mergedBrain,
      insightsData,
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

  let insightsData = null;
  try {
    const insRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_INSIGHTS_PATH}?ref=${branch}`);
    insightsData = JSON.parse(decodeBase64Utf8(insRes.content));
  } catch {
    insightsData = buildFallbackInsights(statusData?.episodes || [], brainData);
  }
  if (!insightsData || typeof insightsData !== 'object' || Object.keys(insightsData).length === 0) {
    insightsData = buildFallbackInsights(statusData?.episodes || [], brainData);
  }

  let runs = [];
  try {
    const runsRes = await ghFetch(cfg, `/repos/${owner}/${repo}/actions/runs?per_page=15`);
    runs = (runsRes && runsRes.workflow_runs) || [];
  } catch {
    runs = [];
  }

  let weeklyReport = null;
  try {
    const wrRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/zinker/data/weekly_report.json?ref=${branch}`);
    weeklyReport = JSON.parse(decodeBase64Utf8(wrRes.content));
  } catch {
    weeklyReport = null;
  }

  let slotRecommendations = null;
  try {
    const srRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/zinker/data/slot_recommendations.json?ref=${branch}`);
    slotRecommendations = JSON.parse(decodeBase64Utf8(srRes.content));
  } catch {
    slotRecommendations = null;
  }

  return {
    statusData,
    playlistsData,
    brainData,
    insightsData,
    studioConfig: {
      weekly_report: weeklyReport,
      slot_recommendations: slotRecommendations,
    },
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
  const branch = encodeURIComponent(cfg.branch || 'main');
  const latestRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_STATUS_PATH}?ref=${branch}`);
  const remoteData = JSON.parse(decodeBase64Utf8(latestRes.content));
  const remoteIdx = Array.isArray(remoteData?.episodes)
    ? remoteData.episodes.findIndex((e) => Number(e.episode_id) === Number(episodeId))
    : -1;
  if (remoteIdx === -1) throw new Error(`Episode ${episodeId} not found in remote state`);
  const mergedEp = { ...remoteData.episodes[remoteIdx], ...patch, updated_at: new Date().toISOString() };
  remoteData.episodes[remoteIdx] = mergedEp;
  const putRes = await ghFetch(cfg, `/repos/${owner}/${repo}/contents/${ZINKER_STATUS_PATH}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: `Update Zinker EP${episodeId} via Zinker Studio`,
      content: encodeBase64Utf8(`${JSON.stringify(remoteData, null, 2)}\n`),
      sha: latestRes.sha || fileSha,
      branch: cfg.branch,
    }),
  });
  return { statusData: remoteData, fileSha: putRes.content.sha, episode: mergedEp };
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

export async function syncInsightsLive(cfg) {
  if (cfg.mode !== 'local') {
    throw new Error('Live insights sync requires Local Studio mode (:8788).');
  }
  const res = await localFetch(cfg, '/api/insights/sync', { method: 'POST', body: '{}' });
  return {
    insights: res?.insights || res || {},
    brain: res?.brain || null,
  };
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
  if (LOCAL_ONLY_ACTIONS.has(inputs.action)) {
    throw new Error(`Action "${inputs.action}" is only supported in Local Studio mode.`);
  }
  const owner = encodeURIComponent(cfg.owner);
  const repo = encodeURIComponent(cfg.repo);
  await ghFetch(cfg, `/repos/${owner}/${repo}/actions/workflows/${ZINKER_WORKFLOW_FILE}/dispatches`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      ref: cfg.branch,
      inputs: {
        ...workflowInputs(inputs),
        ep: String(extra.episode_id || inputs.ep || ''),
      },
    }),
  });
  return { mode: 'github' };
}
