import React, { useMemo, useState } from 'react';
import {
  Activity,
  ArrowUpRight,
  BarChart3,
  BrainCircuit,
  CalendarClock,
  CheckCircle2,
  ExternalLink,
  Film,
  Flame,
  ListVideo,
  MessageSquare,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  ThumbsUp,
  TrendingUp,
  Users,
} from 'lucide-react';
import { CardSpotlight } from './aceternity/CardSpotlight';
import StatusPill from './StatusPill';
import WeeklyVelocityChart from './WeeklyVelocityChart';
import { ZINKER_CAST } from '../data/defaults';
import { getIstDateStr, safeHttpUrl, shortGenreName } from '../utils/formatters';

const TRACK_META = {
  daily_short: { label: 'Daily Life (<20s)', short: 'Daily Life', color: '#FF6B35', badgeCls: 'border-orange-400/35 bg-orange-500/15 text-orange-200' },
  cringe_tease: { label: 'Cringe & Tease', short: 'Cringe/Tease', color: '#F59E0B', badgeCls: 'border-amber-400/35 bg-amber-500/15 text-amber-200' },
  comedy_long: { label: 'Comedy Slapstick', short: 'Comedy', color: '#38BDF8', badgeCls: 'border-sky-400/35 bg-sky-500/15 text-sky-200' },
};

const PLATFORM_META = {
  youtube: { label: 'YouTube Shorts', short: 'YT', color: '#EF4444', gradStart: '#FB7185', gradEnd: '#DC2626', pillCls: 'border-rose-400/35 bg-rose-500/15 text-rose-200' },
  instagram: { label: 'Instagram Reels', short: 'IG', color: '#F59E0B', gradStart: '#FBBF24', gradEnd: '#EA580C', pillCls: 'border-amber-400/35 bg-amber-500/15 text-amber-200' },
  facebook: { label: 'Facebook Reels', short: 'FB', color: '#38BDF8', gradStart: '#60A5FA', gradEnd: '#2563EB', pillCls: 'border-sky-400/35 bg-sky-500/15 text-sky-200' },
};

const PIPELINE_COLORS = {
  uploaded: { label: 'Uploaded', color: '#10B981', barCls: 'bg-emerald-500', textCls: 'text-emerald-300' },
  scheduled: { label: 'Scheduled', color: '#6366F1', barCls: 'bg-indigo-500', textCls: 'text-indigo-300' },
  generated: { label: 'Generated', color: '#F59E0B', barCls: 'bg-amber-500', textCls: 'text-amber-300' },
  pending: { label: 'Pending', color: '#475569', barCls: 'bg-slate-600', textCls: 'text-slate-300' },
};

function formatCompactNumber(val) {
  const num = Number(val || 0);
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(1)}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`;
  return String(Math.round(num));
}

function normalizeTitleKey(str) {
  return String(str || '')
    .toLowerCase()
    .replace(/#shorts/gi, '')
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function extractYtId(url) {
  const m = String(url || '').match(/(?:shorts\/|v=|youtu\.be\/)([A-Za-z0-9_-]{6,})/);
  return m ? m[1] : '';
}

function resolveEpisodeTrack(ep) {
  const mode = String(ep?.runtime_mode || '').toLowerCase();
  if (mode === 'daily_short' || mode === 'cringe_tease' || mode === 'comedy_long') return mode;
  const slot = String(ep?.slot || '').toLowerCase();
  if (slot === 'morning_0900') return 'daily_short';
  if (slot === 'afternoon_1430') return 'cringe_tease';
  if (slot === 'evening_2000') return 'comedy_long';
  const g = String(ep?.genre || '').toLowerCase();
  if (g.includes('daily')) return 'daily_short';
  if (g.includes('cringe') || g.includes('teas') || g.includes('roast')) return 'cringe_tease';
  return 'comedy_long';
}

function deriveWeeksFromEpisodes(episodes, launchStart = '2026-12-08') {
  const map = new Map();
  for (const ep of episodes) {
    const day = Math.max(1, Number(ep.day || 1));
    const wk = Number(ep.week || Math.floor((day - 1) / 7) + 1);
    const sdate = String(ep.scheduled_date || launchStart);
    const st = String(ep.status || 'pending').toLowerCase();
    if (!map.has(wk)) {
      map.set(wk, {
        week: wk,
        week_label: ep.week_label || `Week ${wk}`,
        min_date: sdate,
        max_date: sdate,
        total: 0,
        uploaded: 0,
        scheduled: 0,
        generated: 0,
        pending: 0,
      });
    }
    const bucket = map.get(wk);
    if (sdate < bucket.min_date) bucket.min_date = sdate;
    if (sdate > bucket.max_date) bucket.max_date = sdate;
    bucket.total += 1;
    if (st === 'uploaded' || st === 'scheduled' || st === 'generated' || st === 'pending') {
      bucket[st] += 1;
    } else {
      bucket.pending += 1;
    }
  }
  return Array.from(map.values()).sort((a, b) => a.week - b.week);
}

export default function InsightsView({
  episodes = [],
  statusData = {},
  overview = null,
  insightsData = null,
  brainData = {},
  playlistsData = {},
  onSelectWeek,
  onEditEpisode,
  onSyncInsights,
  onSyncPlaylists,
  syncingInsights = false,
  dispatching = false,
}) {
  const [hoveredWeek, setHoveredWeek] = useState(null);
  const [hoveredStatus, setHoveredStatus] = useState(null);
  const [platformMetric, setPlatformMetric] = useState('views'); // 'views' | 'likes' | 'comments' | 'videos'
  const [videoMetric, setVideoMetric] = useState('views'); // 'views' | 'likes' | 'comments'
  const [hoveredPlatform, setHoveredPlatform] = useState(null);
  const [hoveredVideoIdx, setHoveredVideoIdx] = useState(null);

  const todayIso = getIstDateStr();
  const dailyQuota = Math.max(1, Number(statusData?.daily_quota || overview?.daily_quota || 3));

  const pipelineCounts = useMemo(() => {
    const counts = { total: episodes.length, uploaded: 0, scheduled: 0, generated: 0, pending: 0, mp4Ready: 0 };
    for (const ep of episodes) {
      const st = String(ep.status || 'pending').toLowerCase();
      if (st === 'uploaded') counts.uploaded += 1;
      else if (st === 'scheduled') counts.scheduled += 1;
      else if (st === 'generated') counts.generated += 1;
      else counts.pending += 1;

      if (ep.video_exists || ep.video_path || ep.v2_video_path) {
        counts.mp4Ready += 1;
      }
    }
    counts.completionPct = counts.total ? Math.round((counts.uploaded / counts.total) * 100) : 0;
    counts.remaining = Math.max(0, counts.total - counts.uploaded);
    counts.runwayDays = Math.ceil(counts.remaining / dailyQuota);
    return counts;
  }, [episodes, dailyQuota]);

  const todayStats = useMemo(() => {
    const todayEps = episodes.filter((ep) => ep.scheduled_date === todayIso);
    const uploadedToday = todayEps.filter((ep) => String(ep.status || '').toLowerCase() === 'uploaded').length;
    const readyToday = todayEps.filter((ep) => String(ep.status || '').toLowerCase() === 'generated').length;
    return {
      total: todayEps.length,
      uploaded: uploadedToday,
      ready: readyToday,
      target: Math.max(dailyQuota, todayEps.length),
    };
  }, [episodes, todayIso, dailyQuota]);

  const formatCounts = useMemo(() => {
    const counts = { daily_short: 0, cringe_tease: 0, comedy_long: 0 };
    for (const ep of episodes) {
      const tk = resolveEpisodeTrack(ep);
      counts[tk] = (counts[tk] || 0) + 1;
    }
    return counts;
  }, [episodes]);

  const weeks = useMemo(() => {
    if (Array.isArray(overview?.weeks) && overview.weeks.length > 0) {
      return overview.weeks;
    }
    return deriveWeeksFromEpisodes(episodes, statusData?.launch_start_date);
  }, [overview, episodes, statusData?.launch_start_date]);

  // Donut segments calculation
  const donutSegments = useMemo(() => {
    const total = pipelineCounts.total;
    const radius = 78;
    const circumference = 2 * Math.PI * radius;
    const keys = ['uploaded', 'scheduled', 'generated', 'pending'];
    let cumulative = 0;
    return keys.map((key) => {
      const count = pipelineCounts[key] || 0;
      const pct = total ? (count / total) * 100 : 0;
      const dashLen = total ? (count / total) * circumference : 0;
      const dashOffset = -cumulative;
      cumulative += dashLen;
      return {
        key,
        ...PIPELINE_COLORS[key],
        count,
        pct: Math.round(pct),
        radius,
        circumference,
        dashLen,
        dashOffset,
      };
    });
  }, [pipelineCounts]);

  const activeDonutSegment = hoveredStatus
    ? donutSegments.find((s) => s.key === hoveredStatus)
    : null;

  // Platform & Video insights aggregation
  const { platformTotals, mergedVideos } = useMemo(() => {
    const epById = new Map();
    const epByYt = new Map();
    const epByTitle = new Map();

    for (const ep of episodes) {
      epById.set(Number(ep.episode_id), ep);
      const yid = extractYtId(ep.youtube_url);
      if (yid) epByYt.set(yid, ep);
      const tKey = normalizeTitleKey(ep.title);
      if (tKey) epByTitle.set(tKey, ep);
    }

    const ytVideosRaw = Array.isArray(insightsData?.youtube?.videos) ? insightsData.youtube.videos : [];
    const igMediaRaw = Array.isArray(insightsData?.instagram?.media) ? insightsData.instagram.media : [];
    const fbVideosRaw = Array.isArray(insightsData?.facebook?.videos) ? insightsData.facebook.videos : [];

    const totals = {
      youtube: {
        key: 'youtube',
        ...PLATFORM_META.youtube,
        videos: ytVideosRaw.length || episodes.filter((e) => Boolean(e.youtube_url)).length,
        views: ytVideosRaw.reduce((s, v) => s + Number(v.views || 0), 0),
        likes: ytVideosRaw.reduce((s, v) => s + Number(v.likes || 0), 0),
        comments: ytVideosRaw.reduce((s, v) => s + Number(v.comments || 0), 0),
      },
      instagram: {
        key: 'instagram',
        ...PLATFORM_META.instagram,
        videos: igMediaRaw.length || episodes.filter((e) => Boolean(e.instagram_url)).length,
        views: igMediaRaw.reduce((s, v) => s + Number(v.views || v.plays || v.reach || 0), 0),
        likes: igMediaRaw.reduce((s, v) => s + Number(v.likes || 0), 0),
        comments: igMediaRaw.reduce((s, v) => s + Number(v.comments || 0), 0),
      },
      facebook: {
        key: 'facebook',
        ...PLATFORM_META.facebook,
        videos: fbVideosRaw.length || episodes.filter((e) => Boolean(e.facebook_url)).length,
        views: fbVideosRaw.reduce((s, v) => s + Number(v.views || 0), 0),
        likes: fbVideosRaw.reduce((s, v) => s + Number(v.likes || 0), 0),
        comments: fbVideosRaw.reduce((s, v) => s + Number(v.comments || 0), 0),
      },
    };

    const byEpOrKey = new Map();
    const upsertRow = (rowKey, data) => {
      if (!byEpOrKey.has(rowKey)) {
        byEpOrKey.set(rowKey, {
          id: rowKey,
          episode: data.episode || null,
          episode_id: data.episode_id || data.episode?.episode_id || null,
          title: data.title || data.episode?.title || 'Zinker Short',
          genre: data.episode?.genre || '',
          views: 0,
          likes: 0,
          comments: 0,
          platforms: new Set(),
          urls: {
            youtube: data.episode?.youtube_url || '',
            instagram: data.episode?.instagram_url || '',
            facebook: data.episode?.facebook_url || '',
          },
        });
      }
      const entry = byEpOrKey.get(rowKey);
      entry.views += Number(data.views || 0);
      entry.likes += Number(data.likes || 0);
      entry.comments += Number(data.comments || 0);
      if (data.platform) entry.platforms.add(data.platform);
      if (data.url && data.platform && !entry.urls[data.platform]) {
        entry.urls[data.platform] = data.url;
      }
      if (!entry.episode && data.episode) {
        entry.episode = data.episode;
        entry.episode_id = data.episode.episode_id;
        entry.genre = data.episode.genre || entry.genre;
      }
    };

    for (const v of ytVideosRaw) {
      const matchedEp =
        (v.episode_id && epById.get(Number(v.episode_id))) ||
        (v.video_id && epByYt.get(String(v.video_id))) ||
        epByTitle.get(normalizeTitleKey(v.title));
      const rowKey = matchedEp ? `ep-${matchedEp.episode_id}` : `yt-${v.video_id || normalizeTitleKey(v.title)}`;
      upsertRow(rowKey, {
        platform: 'youtube',
        episode: matchedEp,
        episode_id: v.episode_id,
        title: v.title,
        views: v.views,
        likes: v.likes,
        comments: v.comments,
        url: v.url,
      });
    }

    for (const m of igMediaRaw) {
      const matchedEp =
        (m.episode_id && epById.get(Number(m.episode_id))) ||
        epByTitle.get(normalizeTitleKey(m.caption));
      const rowKey = matchedEp ? `ep-${matchedEp.episode_id}` : `ig-${m.media_id || normalizeTitleKey(m.caption)}`;
      upsertRow(rowKey, {
        platform: 'instagram',
        episode: matchedEp,
        episode_id: m.episode_id,
        title: m.caption,
        views: m.views || m.plays || m.reach,
        likes: m.likes,
        comments: m.comments,
        url: m.permalink,
      });
    }

    for (const fb of fbVideosRaw) {
      const matchedEp =
        (fb.episode_id && epById.get(Number(fb.episode_id))) ||
        epByTitle.get(normalizeTitleKey(fb.description));
      const rowKey = matchedEp ? `ep-${matchedEp.episode_id}` : `fb-${fb.video_id || normalizeTitleKey(fb.description)}`;
      upsertRow(rowKey, {
        platform: 'facebook',
        episode: matchedEp,
        episode_id: fb.episode_id,
        title: fb.description,
        views: fb.views,
        likes: fb.likes,
        comments: fb.comments,
        url: fb.url,
      });
    }

    // Ensure uploaded episodes appear even if remote insights are empty
    for (const ep of episodes) {
      if (ep.status === 'uploaded' || ep.youtube_url || ep.instagram_url || ep.facebook_url) {
        const rowKey = `ep-${ep.episode_id}`;
        if (!byEpOrKey.has(rowKey)) {
          upsertRow(rowKey, {
            platform: ep.youtube_url ? 'youtube' : ep.instagram_url ? 'instagram' : 'facebook',
            episode: ep,
            episode_id: ep.episode_id,
            title: ep.title,
            views: Number(ep.views || 0),
            likes: Number(ep.likes || 0),
            comments: Number(ep.comments || 0),
          });
        } else {
          const existing = byEpOrKey.get(rowKey);
          if (ep.youtube_url) existing.platforms.add('youtube');
          if (ep.instagram_url) existing.platforms.add('instagram');
          if (ep.facebook_url) existing.platforms.add('facebook');
        }
      }
    }

    const list = Array.from(byEpOrKey.values()).map((item) => ({
      ...item,
      platformsList: Array.from(item.platforms),
      primaryUrl: item.urls.youtube || item.urls.instagram || item.urls.facebook || '',
    }));

    return {
      platformTotals: [totals.youtube, totals.instagram, totals.facebook],
      mergedVideos: list,
    };
  }, [episodes, insightsData]);

  const sortedVideos = useMemo(() => {
    return mergedVideos
      .slice()
      .sort((a, b) => {
        const diff = Number(b[videoMetric] || 0) - Number(a[videoMetric] || 0);
        if (diff !== 0) return diff;
        return Number(b.views || 0) - Number(a.views || 0);
      });
  }, [mergedVideos, videoMetric]);

  const chartVideos = useMemo(() => sortedVideos.slice(0, 8), [sortedVideos]);
  const maxPlatformVal = useMemo(
    () => Math.max(1, ...platformTotals.map((p) => Number(p[platformMetric] || 0))),
    [platformTotals, platformMetric]
  );
  const maxVideoVal = useMemo(
    () => Math.max(1, ...chartVideos.map((v) => Number(v[videoMetric] || 0))),
    [chartVideos, videoMetric]
  );

  // Brain insights & hooks
  const summary = useMemo(() => brainData?.insights_summary || {}, [brainData]);
  const rankedHooks = useMemo(() => {
    const raw =
      (Array.isArray(insightsData?.ranked_hooks) && insightsData.ranked_hooks.length > 0 && insightsData.ranked_hooks) ||
      (Array.isArray(summary.ranked_hooks) && summary.ranked_hooks) ||
      [];
    if (raw.length > 0) return raw;
    return Object.entries(brainData?.hook_frameworks || {}).map(([key, cfg]) => ({
      key,
      videos: Number(cfg?.performance?.videos || 0),
      reach_views: Number(cfg?.performance?.reach_views || 0),
      likes: Number(cfg?.performance?.likes || 0),
      comments: Number(cfg?.performance?.comments || 0),
      avg_score: Number(cfg?.performance?.avg_score || 0),
    }));
  }, [insightsData, summary, brainData]);

  const maxHookScore = useMemo(
    () => Math.max(1, ...rankedHooks.map((h) => Number(h.reach_views || h.score || 0))),
    [rankedHooks]
  );

  const topTrackKey = insightsData?.top_performing_track || summary.top_performing_track || 'daily_short';
  const topHookKey = insightsData?.top_performing_hook || summary.top_performing_hook || 'daily_relatable_snap';
  const dynamicGuidance = insightsData?.dynamic_guidance || summary.dynamic_guidance || brainData?.winning_patterns?.[0] || '';
  const commentThemes =
    (Array.isArray(insightsData?.comment_themes) && insightsData.comment_themes.length > 0
      ? insightsData.comment_themes
      : summary.comment_themes) || [];
  const suggestedHooks =
    (Array.isArray(insightsData?.suggested_future_hooks) && insightsData.suggested_future_hooks.length > 0
      ? insightsData.suggested_future_hooks
      : summary.suggested_future_hooks) || [];

  const castCounts = useMemo(() => {
    const map = {};
    for (const c of ZINKER_CAST) map[c.id] = 0;
    for (const ep of episodes) {
      for (const cid of ep.characters || []) {
        map[cid] = (map[cid] || 0) + 1;
      }
    }
    return map;
  }, [episodes]);

  const playlists = useMemo(() => {
    if (Array.isArray(playlistsData?.playlists)) return playlistsData.playlists;
    if (Array.isArray(playlistsData?.youtube_playlists)) return playlistsData.youtube_playlists;
    return [];
  }, [playlistsData]);

  const enabledRetentionRules = useMemo(
    () => Object.entries(brainData?.retention_rules || {}).filter(([, r]) => r?.enabled !== false),
    [brainData]
  );

  const lastInsightsSync = insightsData?.updated_at || summary.last_synced_at || '';
  const totalRemoteViews = platformTotals.reduce((s, p) => s + Number(p.views || 0), 0);

  return (
    <div className="space-y-6">
      {/* Insights Action Header */}
      <section
        aria-label="Insights synchronization controls"
        className="rounded-2xl border border-white/[0.08] bg-[#0B1120]/85 p-5 backdrop-blur-xl shadow-[0_18px_40px_-24px_rgba(2,6,23,0.95)]"
      >
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="space-y-1">
            <div className="inline-flex items-center gap-2 rounded-full border border-orange-400/30 bg-orange-500/10 px-3 py-0.5 font-mono text-[10px] uppercase tracking-wider text-orange-200">
              <TrendingUp className="h-3 w-3 text-orange-300" />
              <span>Zinker Analytics &amp; Telemetry</span>
              {insightsData?.is_fallback && (
                <span className="text-amber-300/90">· Local/Demo Snapshot</span>
              )}
            </div>
            <h2 className="text-lg sm:text-xl font-bold tracking-tight text-white">
              Channel Growth, Production Runway &amp; Format Performance
            </h2>
            <p className="text-xs text-slate-400">
              {lastInsightsSync
                ? `Last analytics snapshot: ${lastInsightsSync.replace('T', ' ').slice(0, 19)} IST`
                : 'Derived from active episode catalog and AI Content Brain metrics'}
              {totalRemoteViews > 0 && ` · ${totalRemoteViews.toLocaleString()} cross-platform views tracked`}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              disabled={dispatching}
              onClick={onSyncPlaylists}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3.5 py-2 text-xs font-semibold text-slate-100 hover:border-orange-400/35 hover:bg-white/[0.09] disabled:opacity-50 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              <ListVideo className="h-3.5 w-3.5 text-amber-300" />
              <span>Sync YT Playlists</span>
            </button>

            <button
              type="button"
              disabled={syncingInsights}
              onClick={onSyncInsights}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-orange-500 to-amber-500 px-4 py-2 text-xs font-bold text-slate-950 shadow-[0_0_24px_-8px_rgba(255,107,53,0.75)] hover:brightness-110 disabled:opacity-55 transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-300"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncingInsights ? 'animate-spin' : ''}`} />
              <span>{syncingInsights ? 'Syncing Live Insights...' : 'Sync Live Insights'}</span>
            </button>
          </div>
        </div>
      </section>

      {/* (a) 4 KPI Summary Cards */}
      <section aria-label="Key performance indicators" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {/* KPI 1: Uploaded Today */}
        <CardSpotlight spotlightColor="rgba(255, 107, 53, 0.18)" className="p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-wider text-slate-400">Uploaded Today</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-3xl font-extrabold tracking-tight text-white">
                  {todayStats.uploaded}
                </span>
                <span className="font-mono text-xs text-slate-400">
                  / {todayStats.target} slots
                </span>
              </div>
            </div>
            <div className="rounded-xl border border-orange-400/30 bg-orange-500/15 p-2.5 text-orange-300">
              <CheckCircle2 className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-4 space-y-1.5">
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
              <div
                className="h-full rounded-full bg-gradient-to-r from-orange-500 to-amber-400 transition-all"
                style={{ width: `${Math.min(100, Math.round((todayStats.uploaded / Math.max(1, todayStats.target)) * 100))}%` }}
              />
            </div>
            <p className="text-[11px] text-slate-400">
              {todayStats.total > 0
                ? `${todayStats.total} scheduled for ${todayIso} · ${todayStats.ready} ready to publish`
                : `No unuploaded slots left on ${todayIso}`}
            </p>
          </div>
        </CardSpotlight>

        {/* KPI 2: Queue Runway */}
        <CardSpotlight spotlightColor="rgba(245, 158, 11, 0.18)" className="p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-wider text-slate-400">Queue Runway</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-3xl font-extrabold tracking-tight text-white">
                  {pipelineCounts.runwayDays}d
                </span>
                <span className="font-mono text-xs text-amber-300">
                  ({pipelineCounts.remaining} eps)
                </span>
              </div>
            </div>
            <div className="rounded-xl border border-amber-400/30 bg-amber-500/15 p-2.5 text-amber-300">
              <CalendarClock className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-4 space-y-1.5">
            <div className="flex items-center justify-between text-[11px] text-slate-300">
              <span>Pace: {dailyQuota} Shorts/day</span>
              <span className="font-mono text-amber-200">{pipelineCounts.generated} MP4 buffered</span>
            </div>
            <p className="text-[11px] text-slate-400">
              {pipelineCounts.pending} pending scripts · {pipelineCounts.scheduled} queued slots
            </p>
          </div>
        </CardSpotlight>

        {/* KPI 3: Daily Format Split */}
        <CardSpotlight spotlightColor="rgba(56, 189, 248, 0.16)" className="p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-wider text-slate-400">Daily Format Split</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-2xl font-extrabold tracking-tight text-white">
                  {formatCounts.daily_short}
                </span>
                <span className="text-xs text-slate-500">/</span>
                <span className="text-2xl font-extrabold tracking-tight text-amber-300">
                  {formatCounts.cringe_tease}
                </span>
                <span className="text-xs text-slate-500">/</span>
                <span className="text-2xl font-extrabold tracking-tight text-sky-300">
                  {formatCounts.comedy_long}
                </span>
              </div>
            </div>
            <div className="rounded-xl border border-sky-400/30 bg-sky-500/15 p-2.5 text-sky-300">
              <Flame className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-4 space-y-1.5">
            <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
              {pipelineCounts.total > 0 && (
                <>
                  <div
                    className="bg-orange-500"
                    style={{ width: `${(formatCounts.daily_short / pipelineCounts.total) * 100}%` }}
                  />
                  <div
                    className="bg-amber-400"
                    style={{ width: `${(formatCounts.cringe_tease / pipelineCounts.total) * 100}%` }}
                  />
                  <div
                    className="bg-sky-400"
                    style={{ width: `${(formatCounts.comedy_long / pipelineCounts.total) * 100}%` }}
                  />
                </>
              )}
            </div>
            <p className="text-[11px] text-slate-400">
              Daily Life &lt;20s · Cringe/Tease · Comedy Slapstick
            </p>
          </div>
        </CardSpotlight>

        {/* KPI 4: Total Catalog & Completion % */}
        <CardSpotlight spotlightColor="rgba(16, 185, 129, 0.16)" className="p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-wider text-slate-400">Catalog &amp; Completion</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-3xl font-extrabold tracking-tight text-white">
                  {pipelineCounts.completionPct}%
                </span>
                <span className="font-mono text-xs text-emerald-300">
                  {pipelineCounts.uploaded}/{pipelineCounts.total} live
                </span>
              </div>
            </div>
            <div className="rounded-xl border border-emerald-400/30 bg-emerald-500/15 p-2.5 text-emerald-300">
              <Film className="h-5 w-5" />
            </div>
          </div>
          <div className="mt-4 space-y-1.5">
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
              <div
                className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-300 transition-all"
                style={{ width: `${pipelineCounts.completionPct}%` }}
              />
            </div>
            <p className="text-[11px] text-slate-400">
              {pipelineCounts.mp4Ready} MP4 files rendered · {totalRemoteViews.toLocaleString()} total views
            </p>
          </div>
        </CardSpotlight>
      </section>

      {/* (b) Weekly Velocity & Runway */}
      <section aria-label="Weekly velocity and runway">
        <CardSpotlight className="p-5 sm:p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <Activity className="h-4 w-4 text-orange-300" />
                <h3>Weekly Production Velocity &amp; Runway</h3>
              </div>
              <p className="mt-0.5 text-xs text-slate-400">
                Stacked status per week with active pipeline trendline — hover or click any week to filter Catalog.
              </p>
            </div>
            {onSelectWeek && (
              <span className="rounded-full border border-orange-400/25 bg-orange-500/10 px-2.5 py-1 font-mono text-[10px] text-orange-200">
                Click week to inspect in Catalog
              </span>
            )}
          </div>

          {weeks.length > 0 ? (
            <>
              <WeeklyVelocityChart
                weeks={weeks}
                onSelectWeek={onSelectWeek}
                hoveredWeek={hoveredWeek}
                onHoverWeek={setHoveredWeek}
              />

              {/* Week Drilldown Cards */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 pt-1">
                {weeks.map((w) => {
                  const uploaded = Number(w.uploaded || 0);
                  const scheduled = Number(w.scheduled || 0);
                  const generated = Number(w.generated || 0);
                  const pending = Number(w.pending || 0);
                  const total = Math.max(1, Number(w.total || uploaded + scheduled + generated + pending));
                  const pct = Math.round(((uploaded + scheduled) / total) * 100);
                  const isHovered = Number(hoveredWeek) === Number(w.week);

                  return (
                    <button
                      key={w.week}
                      type="button"
                      onMouseEnter={() => setHoveredWeek(w.week)}
                      onMouseLeave={() => setHoveredWeek(null)}
                      onFocus={() => setHoveredWeek(w.week)}
                      onBlur={() => setHoveredWeek(null)}
                      onClick={() => onSelectWeek?.(w.week)}
                      className={`group rounded-xl border p-3.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 ${
                        isHovered
                          ? 'border-orange-400/50 bg-orange-500/10'
                          : 'border-white/[0.08] bg-[#060A14]/75 hover:border-orange-400/35 hover:bg-white/[0.04]'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono text-xs font-bold text-white">
                          Week {w.week}
                        </span>
                        <span className="rounded-md border border-emerald-400/30 bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-emerald-300">
                          {pct}%
                        </span>
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[11px] text-slate-400">
                        <span className="truncate">{w.min_date} → {w.max_date}</span>
                        <ArrowUpRight className="h-3 w-3 text-orange-300 opacity-70 group-hover:opacity-100 shrink-0" />
                      </div>
                      <div className="mt-2.5 flex h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
                        <div className="bg-emerald-500" style={{ width: `${(uploaded / total) * 100}%` }} />
                        <div className="bg-indigo-500" style={{ width: `${(scheduled / total) * 100}%` }} />
                        <div className="bg-amber-500" style={{ width: `${(generated / total) * 100}%` }} />
                        <div className="bg-slate-600" style={{ width: `${(pending / total) * 100}%` }} />
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 font-mono text-[10px] text-slate-400">
                        <span className="text-emerald-300">{uploaded} up</span>
                        <span className="text-amber-300">{generated} gen</span>
                        <span className="text-indigo-300">{scheduled} sch</span>
                        <span>{pending} pen</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </>
          ) : (
            <div className="rounded-xl border border-dashed border-white/[0.1] p-8 text-center text-xs text-slate-400">
              No scheduled episodes available yet to plot weekly velocity.
            </div>
          )}
        </CardSpotlight>
      </section>

      {/* (c) Video & Pipeline Status Visualization */}
      <section aria-label="Video and pipeline status breakdown" className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Custom SVG Segmented Donut / Ring */}
        <CardSpotlight className="p-5 sm:p-6 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold text-white">Pipeline Status Ring</h3>
              <p className="text-xs text-slate-400">Uploaded vs Scheduled vs Generated vs Pending</p>
            </div>
            <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 font-mono text-[11px] text-slate-300">
              {pipelineCounts.total} Total
            </span>
          </div>

          <div className="flex flex-col items-center gap-6 sm:flex-row">
            <div className="relative h-48 w-48 shrink-0">
              <svg
                viewBox="0 0 200 200"
                className="h-full w-full -rotate-90"
                role="img"
                aria-label={`Pipeline status distribution: ${pipelineCounts.uploaded} uploaded, ${pipelineCounts.scheduled} scheduled, ${pipelineCounts.generated} generated, ${pipelineCounts.pending} pending out of ${pipelineCounts.total} episodes`}
              >
                <title>Zinker Pipeline Status Ring</title>
                <circle
                  cx="100"
                  cy="100"
                  r="78"
                  fill="none"
                  stroke="rgba(148,163,184,0.12)"
                  strokeWidth="22"
                />
                {donutSegments.map((seg) => {
                  if (seg.count <= 0) return null;
                  const isActive = hoveredStatus === seg.key;
                  const dimmed = hoveredStatus && !isActive;
                  return (
                    <circle
                      key={seg.key}
                      cx="100"
                      cy="100"
                      r={seg.radius}
                      fill="none"
                      stroke={seg.color}
                      strokeWidth={isActive ? '26' : '22'}
                      strokeDasharray={`${seg.dashLen} ${seg.circumference}`}
                      strokeDashoffset={seg.dashOffset}
                      opacity={dimmed ? 0.35 : 0.96}
                      className="cursor-pointer transition-all duration-200"
                      onMouseEnter={() => setHoveredStatus(seg.key)}
                      onMouseLeave={() => setHoveredStatus(null)}
                    />
                  );
                })}
              </svg>
              <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
                <span className="font-mono text-2xl font-extrabold text-white">
                  {activeDonutSegment ? `${activeDonutSegment.pct}%` : `${pipelineCounts.completionPct}%`}
                </span>
                <span className="text-[11px] font-medium text-slate-400">
                  {activeDonutSegment ? activeDonutSegment.label : 'Uploaded'}
                </span>
              </div>
            </div>

            <div className="flex-1 w-full space-y-2.5">
              {donutSegments.map((seg) => {
                const isActive = hoveredStatus === seg.key;
                return (
                  <button
                    key={seg.key}
                    type="button"
                    onMouseEnter={() => setHoveredStatus(seg.key)}
                    onMouseLeave={() => setHoveredStatus(null)}
                    onFocus={() => setHoveredStatus(seg.key)}
                    onBlur={() => setHoveredStatus(null)}
                    className={`w-full rounded-xl border px-3.5 py-2.5 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 ${
                      isActive
                        ? 'border-orange-400/45 bg-white/[0.06]'
                        : 'border-white/[0.07] bg-[#060A14]/75 hover:border-white/[0.16]'
                    }`}
                  >
                    <div className="flex items-center justify-between text-xs">
                      <span className="inline-flex items-center gap-2 font-semibold text-slate-100">
                        <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: seg.color }} />
                        {seg.label}
                      </span>
                      <span className="font-mono text-slate-300">
                        <strong className="text-white">{seg.count}</strong> · {seg.pct}%
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </CardSpotlight>

        {/* Format Split & Readiness Bars */}
        <CardSpotlight className="p-5 sm:p-6 space-y-5">
          <div>
            <h3 className="text-sm font-bold text-white">Format Mix &amp; Render Readiness</h3>
            <p className="text-xs text-slate-400">
              Daily Life (&lt;20s) vs Cringe &amp; Tease vs Comedy Slapstick distribution
            </p>
          </div>

          <div className="space-y-4">
            {['daily_short', 'cringe_tease', 'comedy_long'].map((tk) => {
              const meta = TRACK_META[tk];
              const count = formatCounts[tk] || 0;
              const pct = pipelineCounts.total ? Math.round((count / pipelineCounts.total) * 100) : 0;
              return (
                <div key={tk} className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold text-slate-200">{meta.label}</span>
                    <span className="font-mono text-slate-300">
                      <strong className="text-white">{count}</strong> eps ({pct}%)
                    </span>
                  </div>
                  <div
                    className="h-2.5 w-full overflow-hidden rounded-full bg-white/[0.07]"
                    role="progressbar"
                    aria-valuenow={pct}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-label={`${meta.label}: ${count} episodes (${pct}%)`}
                  >
                    <div
                      className="h-full rounded-full transition-all duration-300"
                      style={{ width: `${pct}%`, backgroundColor: meta.color }}
                    />
                  </div>
                </div>
              );
            })}
          </div>

          <div className="rounded-xl border border-white/[0.08] bg-[#060A14]/75 p-4 space-y-3">
            <div className="flex items-center justify-between text-xs">
              <span className="font-semibold text-orange-200">Daily Life &lt;20s vs Comedy Slapstick</span>
              <span className="font-mono text-[11px] text-slate-300">
                {formatCounts.daily_short} : {formatCounts.comedy_long}
              </span>
            </div>
            <div className="flex h-3 w-full overflow-hidden rounded-full bg-white/[0.06]">
              {formatCounts.daily_short + formatCounts.comedy_long > 0 && (
                <>
                  <div
                    className="bg-gradient-to-r from-orange-500 to-amber-400"
                    style={{
                      width: `${(formatCounts.daily_short / (formatCounts.daily_short + formatCounts.comedy_long)) * 100}%`,
                    }}
                    title={`Daily Life <20s: ${formatCounts.daily_short}`}
                  />
                  <div
                    className="bg-gradient-to-r from-sky-500 to-indigo-400"
                    style={{
                      width: `${(formatCounts.comedy_long / (formatCounts.daily_short + formatCounts.comedy_long)) * 100}%`,
                    }}
                    title={`Comedy Slapstick: ${formatCounts.comedy_long}`}
                  />
                </>
              )}
            </div>
            <div className="flex items-center justify-between text-[11px] text-slate-400">
              <span>MP4 Render Coverage: <strong className="text-emerald-300">{pipelineCounts.mp4Ready}/{pipelineCounts.total}</strong></span>
              <span>Unrendered: <strong className="text-slate-200">{Math.max(0, pipelineCounts.total - pipelineCounts.mp4Ready)}</strong></span>
            </div>
          </div>
        </CardSpotlight>
      </section>

      {/* (d) Platform & Video Performance Charts */}
      <section aria-label="Platform and video performance charts" className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Platform Comparison SVG Bar Chart */}
        <CardSpotlight className="p-5 sm:p-6 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div>
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <BarChart3 className="h-4 w-4 text-orange-300" />
                <h3>YouTube vs Instagram vs Facebook</h3>
              </div>
              <p className="text-xs text-slate-400">Cross-platform totals from live insights &amp; episode links</p>
            </div>
            <div className="inline-flex rounded-xl border border-white/[0.1] bg-[#060A14] p-0.5 text-[11px]" role="tablist" aria-label="Platform chart metric">
              {[
                { id: 'views', label: 'Views' },
                { id: 'likes', label: 'Likes' },
                { id: 'comments', label: 'Comments' },
                { id: 'videos', label: 'Videos' },
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  role="tab"
                  aria-selected={platformMetric === m.id}
                  onClick={() => setPlatformMetric(m.id)}
                  className={`rounded-lg px-2.5 py-1 font-medium transition-colors ${
                    platformMetric === m.id
                      ? 'bg-orange-500/25 text-orange-100 border border-orange-400/40'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-white/[0.06] bg-[#060A14]/75 p-3">
            <svg
              viewBox="0 0 480 210"
              className="w-full h-52 select-none"
              role="img"
              aria-label={`Platform comparison bar chart by ${platformMetric}`}
            >
              <title>Platform Comparison by {platformMetric}</title>
              <defs>
                {platformTotals.map((p) => (
                  <linearGradient key={p.key} id={`z-plat-${p.key}`} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={p.gradStart} />
                    <stop offset="100%" stopColor={p.gradEnd} />
                  </linearGradient>
                ))}
              </defs>

              {[0, 0.33, 0.66, 1].map((frac, i) => {
                const y = 166 - frac * 132;
                const val = Math.round(maxPlatformVal * frac);
                return (
                  <g key={i}>
                    <line x1="48" y1={y} x2="462" y2={y} stroke="rgba(148,163,184,0.12)" strokeDasharray="3 3" />
                    <text x="40" y={y + 3.5} textAnchor="end" fill="#64748b" fontSize="10" fontFamily="ui-monospace, monospace">
                      {formatCompactNumber(val)}
                    </text>
                  </g>
                );
              })}

              {platformTotals.map((p, idx) => {
                const val = Number(p[platformMetric] || 0);
                const slotW = 414 / 3;
                const barW = 68;
                const cx = 48 + idx * slotW + slotW / 2;
                const x = cx - barW / 2;
                const h = val > 0 ? Math.max(6, (val / maxPlatformVal) * 132) : 2;
                const y = 166 - h;
                const active = hoveredPlatform === p.key;

                return (
                  <g
                    key={p.key}
                    tabIndex={0}
                    role="button"
                    aria-label={`${p.label}: ${p.views} views, ${p.likes} likes, ${p.comments} comments, ${p.videos} videos`}
                    onMouseEnter={() => setHoveredPlatform(p.key)}
                    onMouseLeave={() => setHoveredPlatform(null)}
                    onFocus={() => setHoveredPlatform(p.key)}
                    onBlur={() => setHoveredPlatform(null)}
                    className="cursor-pointer outline-none"
                  >
                    <rect x={48 + idx * slotW} y="22" width={slotW} height="170" fill="transparent" />
                    <rect
                      x={x}
                      y={y}
                      width={barW}
                      height={h}
                      rx="8"
                      fill={`url(#z-plat-${p.key})`}
                      opacity={hoveredPlatform && !active ? 0.45 : 0.96}
                    />
                    <text
                      x={cx}
                      y={Math.max(16, y - 7)}
                      textAnchor="middle"
                      fill="#f8fafc"
                      fontSize="11"
                      fontWeight="700"
                      fontFamily="ui-monospace, monospace"
                    >
                      {val.toLocaleString()}
                    </text>
                    <text
                      x={cx}
                      y="186"
                      textAnchor="middle"
                      fill={active ? '#fdba74' : '#cbd5e1'}
                      fontSize="11"
                      fontWeight="600"
                    >
                      {p.label}
                    </text>
                    <text
                      x={cx}
                      y="200"
                      textAnchor="middle"
                      fill="#64748b"
                      fontSize="9.5"
                      fontFamily="ui-monospace, monospace"
                    >
                      {p.videos} vids · {p.likes} likes
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>

          <div className="grid grid-cols-3 gap-2.5 text-xs">
            {platformTotals.map((p) => (
              <div key={p.key} className="rounded-xl border border-white/[0.08] bg-[#060A14]/70 p-2.5">
                <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">{p.short}</div>
                <div className="mt-1 font-mono text-sm font-bold text-white">{p.views.toLocaleString()}</div>
                <div className="text-[10px] text-slate-400">
                  {p.videos} vids · {p.likes} likes · {p.comments} cmts
                </div>
              </div>
            ))}
          </div>
        </CardSpotlight>

        {/* Per-Video Performance SVG Bar Chart */}
        <CardSpotlight className="p-5 sm:p-6 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div>
              <div className="flex items-center gap-2 text-sm font-bold text-white">
                <TrendingUp className="h-4 w-4 text-amber-300" />
                <h3>Per-Video Performance</h3>
              </div>
              <p className="text-xs text-slate-400">Top {chartVideos.length} published shorts by {videoMetric}</p>
            </div>
            <div className="inline-flex rounded-xl border border-white/[0.1] bg-[#060A14] p-0.5 text-[11px]" role="tablist" aria-label="Per-video chart metric">
              {[
                { id: 'views', label: 'Views', icon: TrendingUp },
                { id: 'likes', label: 'Likes', icon: ThumbsUp },
                { id: 'comments', label: 'Comments', icon: MessageSquare },
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  role="tab"
                  aria-selected={videoMetric === m.id}
                  onClick={() => setVideoMetric(m.id)}
                  className={`rounded-lg px-2.5 py-1 font-medium transition-colors ${
                    videoMetric === m.id
                      ? 'bg-orange-500/25 text-orange-100 border border-orange-400/40'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>

          {chartVideos.length > 0 ? (
            <div className="space-y-3">
              <div className="rounded-xl border border-white/[0.06] bg-[#060A14]/75 p-3">
                <svg
                  viewBox="0 0 520 210"
                  className="w-full h-52 select-none"
                  role="img"
                  aria-label={`Per-video ${videoMetric} bar chart for top ${chartVideos.length} videos`}
                >
                  <title>Per-Video {videoMetric} Performance</title>
                  <defs>
                    <linearGradient id="z-vid-bar" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#FBBF24" />
                      <stop offset="100%" stopColor="#FF6B35" />
                    </linearGradient>
                  </defs>

                  {[0, 0.33, 0.66, 1].map((frac, i) => {
                    const y = 164 - frac * 130;
                    const val = Math.round(maxVideoVal * frac);
                    return (
                      <g key={i}>
                        <line x1="44" y1={y} x2="504" y2={y} stroke="rgba(148,163,184,0.12)" strokeDasharray="3 3" />
                        <text x="38" y={y + 3.5} textAnchor="end" fill="#64748b" fontSize="10" fontFamily="ui-monospace, monospace">
                          {formatCompactNumber(val)}
                        </text>
                      </g>
                    );
                  })}

                  {chartVideos.map((v, idx) => {
                    const slotW = 460 / chartVideos.length;
                    const barW = Math.min(42, Math.max(18, slotW * 0.56));
                    const cx = 44 + idx * slotW + slotW / 2;
                    const x = cx - barW / 2;
                    const val = Number(v[videoMetric] || 0);
                    const h = val > 0 ? Math.max(6, (val / maxVideoVal) * 130) : 2;
                    const y = 164 - h;
                    const active = hoveredVideoIdx === idx;
                    const xLabel = v.episode_id ? `EP${String(v.episode_id).padStart(2, '0')}` : `#${idx + 1}`;

                    return (
                      <g
                        key={v.id}
                        tabIndex={0}
                        role="button"
                        aria-label={`${v.title}: ${v.views} views, ${v.likes} likes, ${v.comments} comments`}
                        onMouseEnter={() => setHoveredVideoIdx(idx)}
                        onMouseLeave={() => setHoveredVideoIdx(null)}
                        onFocus={() => setHoveredVideoIdx(idx)}
                        onBlur={() => setHoveredVideoIdx(null)}
                        onClick={() => v.episode && onEditEpisode?.(v.episode)}
                        className="cursor-pointer outline-none"
                      >
                        <rect x={44 + idx * slotW} y="20" width={slotW} height="172" fill="transparent" />
                        <rect
                          x={x}
                          y={y}
                          width={barW}
                          height={h}
                          rx="6"
                          fill="url(#z-vid-bar)"
                          opacity={hoveredVideoIdx != null && !active ? 0.45 : 0.96}
                        />
                        <text
                          x={cx}
                          y={Math.max(14, y - 6)}
                          textAnchor="middle"
                          fill={active ? '#ffffff' : '#cbd5e1'}
                          fontSize="10"
                          fontWeight="600"
                          fontFamily="ui-monospace, monospace"
                        >
                          {formatCompactNumber(val)}
                        </text>
                        <text
                          x={cx}
                          y="184"
                          textAnchor="middle"
                          fill={active ? '#fdba74' : '#94a3b8'}
                          fontSize="10"
                          fontWeight="600"
                          fontFamily="ui-monospace, monospace"
                        >
                          {xLabel}
                        </text>
                      </g>
                    );
                  })}
                </svg>
              </div>

              <div className="rounded-xl border border-white/[0.08] bg-[#060A14]/70 px-3.5 py-2.5 text-xs flex items-center justify-between gap-3">
                {hoveredVideoIdx != null && chartVideos[hoveredVideoIdx] ? (
                  <>
                    <div className="min-w-0">
                      <div className="truncate font-semibold text-white">{chartVideos[hoveredVideoIdx].title}</div>
                      <div className="font-mono text-[10px] text-slate-400">
                        {chartVideos[hoveredVideoIdx].views.toLocaleString()} views · {chartVideos[hoveredVideoIdx].likes} likes · {chartVideos[hoveredVideoIdx].comments} comments
                      </div>
                    </div>
                    {chartVideos[hoveredVideoIdx].episode && (
                      <span className="shrink-0 font-mono text-[10px] text-orange-300">Click bar to inspect</span>
                    )}
                  </>
                ) : (
                  <span className="text-slate-400">Hover or focus any bar to preview video metrics; click linked episodes to inspect.</span>
                )}
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-white/[0.1] p-10 text-center text-xs text-slate-400">
              No published video telemetry found yet. Publish an episode or run Sync Live Insights.
            </div>
          )}
        </CardSpotlight>
      </section>

      {/* Brain Insights Summary + Top Videos Leaderboard */}
      <section aria-label="AI content insights and top videos leaderboard" className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Brain Winning Hooks & Retention Insights */}
        <CardSpotlight className="p-5 sm:p-6 space-y-4 xl:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <BrainCircuit className="h-4 w-4 text-orange-300" />
              <h3>Winning Hooks &amp; Retention Insights</h3>
            </div>
            <span className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] ${TRACK_META[topTrackKey]?.badgeCls || 'border-orange-400/35 bg-orange-500/15 text-orange-200'}`}>
              Winner: {TRACK_META[topTrackKey]?.short || topTrackKey}
            </span>
          </div>

          {dynamicGuidance && (
            <div className="rounded-xl border border-orange-400/25 bg-gradient-to-br from-orange-500/10 to-amber-500/5 p-3.5 text-xs leading-relaxed text-orange-100">
              <div className="mb-1 flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-orange-300">
                <Sparkles className="h-3 w-3" />
                <span>AI Dynamic Guidance · Top Hook: {topHookKey}</span>
              </div>
              {dynamicGuidance}
            </div>
          )}

          {/* Ranked Hooks Performance */}
          <div className="space-y-2.5">
            <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Hook Performance Leaderboard</div>
            {rankedHooks.slice(0, 5).map((hk) => {
              const label = brainData?.hook_frameworks?.[hk.key]?.label || hk.key;
              const metricVal = Number(hk.reach_views || hk.score || 0);
              const pct = Math.min(100, Math.round((metricVal / maxHookScore) * 100));
              return (
                <div key={hk.key} className="rounded-xl border border-white/[0.07] bg-[#060A14]/75 p-2.5 text-xs space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-slate-100 truncate">{label}</span>
                    <span className="font-mono text-[10px] text-amber-200 shrink-0">
                      {Number(hk.reach_views || 0).toLocaleString()} views · {hk.videos || 0} vids
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-orange-500 to-amber-400"
                      style={{ width: `${Math.max(metricVal > 0 ? 6 : 0, pct)}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>

          {commentThemes.length > 0 && (
            <div className="space-y-1.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Audience Comment Themes</div>
              <ul className="space-y-1.5 text-xs text-slate-300">
                {commentThemes.slice(0, 3).map((theme, idx) => (
                  <li key={idx} className="rounded-lg border border-white/[0.06] bg-[#060A14]/65 px-3 py-1.5">
                    {theme}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {suggestedHooks.length > 0 && (
            <div className="space-y-1.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Suggested Next Hooks</div>
              <div className="flex flex-wrap gap-1.5">
                {suggestedHooks.slice(0, 3).map((sh, idx) => (
                  <span key={idx} className="rounded-lg border border-amber-400/25 bg-amber-500/10 px-2.5 py-1 text-[11px] text-amber-100">
                    &ldquo;{sh}&rdquo;
                  </span>
                ))}
              </div>
            </div>
          )}

          {enabledRetentionRules.length > 0 && (
            <div className="space-y-1.5 pt-1">
              <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Active Retention Rules</div>
              <div className="flex flex-wrap gap-1.5">
                {enabledRetentionRules.slice(0, 5).map(([rk, rv]) => (
                  <span key={rk} className="rounded-full border border-emerald-400/25 bg-emerald-500/10 px-2.5 py-0.5 text-[10px] text-emerald-200">
                    {rv.label || rk}
                  </span>
                ))}
              </div>
            </div>
          )}
        </CardSpotlight>

        {/* Top Videos Leaderboard */}
        <CardSpotlight className="p-5 sm:p-6 space-y-4 xl:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-bold text-white">Top Videos Leaderboard</h3>
              <p className="text-xs text-slate-400">Ranked by {videoMetric} across YouTube Shorts, IG Reels &amp; FB Reels</p>
            </div>
            <span className="font-mono text-[11px] text-slate-400">{sortedVideos.length} tracked videos</span>
          </div>

          {sortedVideos.length === 0 ? (
            <div className="rounded-xl border border-dashed border-white/[0.1] p-10 text-center text-xs text-slate-400">
              No uploaded videos tracked yet.
            </div>
          ) : (
            <div className="contain-scroll overflow-x-auto max-h-[460px] overflow-y-auto rounded-xl border border-white/[0.08] bg-[#060A14]/65">
              <table className="w-full text-left text-xs">
                <thead className="sticky top-0 z-10 border-b border-white/[0.08] bg-[#080E1C] font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  <tr>
                    <th scope="col" className="px-3.5 py-3">Rank</th>
                    <th scope="col" className="px-3.5 py-3">Video &amp; Format</th>
                    <th scope="col" className="px-3.5 py-3">Platforms</th>
                    <th scope="col" className="px-3.5 py-3 text-right">Views</th>
                    <th scope="col" className="px-3.5 py-3 text-right">Likes</th>
                    <th scope="col" className="px-3.5 py-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {sortedVideos.map((v, idx) => (
                    <tr key={v.id} className="hover:bg-white/[0.03] transition-colors">
                      <td className="px-3.5 py-3 font-mono font-bold text-orange-300">
                        #{idx + 1}
                      </td>
                      <td className="px-3.5 py-3 max-w-[260px]">
                        <div className="flex items-center gap-2">
                          {v.episode_id && (
                            <span className="rounded border border-orange-400/30 bg-orange-500/15 px-1.5 py-0.5 font-mono text-[10px] font-bold text-orange-200 shrink-0">
                              EP{String(v.episode_id).padStart(2, '0')}
                            </span>
                          )}
                          <span className="truncate font-semibold text-white">{v.title}</span>
                        </div>
                        {v.genre && (
                          <div className="mt-0.5 text-[10px] text-slate-400">{shortGenreName(v.genre)}</div>
                        )}
                      </td>
                      <td className="px-3.5 py-3">
                        <div className="flex flex-wrap gap-1">
                          {v.platformsList.map((pk) => (
                            <span
                              key={pk}
                              className={`rounded border px-1.5 py-0.5 font-mono text-[9px] font-semibold ${
                                PLATFORM_META[pk]?.pillCls || 'border-white/15 bg-white/5 text-slate-200'
                              }`}
                            >
                              {PLATFORM_META[pk]?.short || pk}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="px-3.5 py-3 text-right font-mono font-semibold text-white">
                        {Number(v.views || 0).toLocaleString()}
                      </td>
                      <td className="px-3.5 py-3 text-right font-mono text-slate-300">
                        {Number(v.likes || 0).toLocaleString()}
                      </td>
                      <td className="px-3.5 py-3 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          {v.episode && (
                            <button
                              type="button"
                              onClick={() => onEditEpisode?.(v.episode)}
                              className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-white/[0.1] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
                            >
                              <SlidersHorizontal className="h-3 w-3" />
                              <span>Inspect</span>
                            </button>
                          )}
                          {(() => {
                            const safePrimaryUrl = safeHttpUrl(v.primaryUrl);
                            return safePrimaryUrl ? (
                              <a
                                href={safePrimaryUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-1 rounded-lg border border-orange-400/35 bg-orange-500/15 px-2.5 py-1 text-[11px] font-semibold text-orange-200 hover:bg-orange-500/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
                              >
                                <span>Watch</span>
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            ) : null;
                          })()}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardSpotlight>
      </section>

      {/* (e) Active 5-Cast Rig & Zinker Playlists */}
      <section aria-label="Active cast rig and Zinker playlists" className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Active 5-Cast Rig */}
        <CardSpotlight className="p-5 sm:p-6 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <Users className="h-4 w-4 text-orange-300" />
              <h3>Active 5-Cast Stickman Rig</h3>
            </div>
            <span className="font-mono text-[11px] text-slate-400">Zero-Name Doodle Cast</span>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {ZINKER_CAST.map((member) => (
              <div
                key={member.id}
                className="flex items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-[#060A14]/75 p-3.5"
              >
                <div className="flex items-center gap-3 min-w-0">
                  <span
                    className="h-3.5 w-3.5 rounded-full shrink-0 ring-2 ring-white/15"
                    style={{ backgroundColor: member.color }}
                    aria-hidden="true"
                  />
                  <div className="min-w-0">
                    <div className="truncate text-xs font-bold text-white">{member.name}</div>
                    <div className="truncate text-[11px] text-slate-400">
                      {member.role} · {member.prop}
                    </div>
                  </div>
                </div>
                <span className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-2 py-1 font-mono text-[11px] font-semibold text-orange-200 shrink-0">
                  {castCounts[member.id] || 0} eps
                </span>
              </div>
            ))}
          </div>
        </CardSpotlight>

        {/* Zinker Playlists */}
        <CardSpotlight className="p-5 sm:p-6 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-bold text-white">
              <ListVideo className="h-4 w-4 text-amber-300" />
              <h3>Zinker Playlists</h3>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={dispatching}
                onClick={onSyncPlaylists}
                className="inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-white/[0.1] disabled:opacity-50"
              >
                <ListVideo className="h-3 w-3 text-amber-300" />
                <span>Sync YT Playlists</span>
              </button>
              <button
                type="button"
                disabled={syncingInsights}
                onClick={onSyncInsights}
                className="inline-flex items-center gap-1 rounded-lg border border-orange-400/35 bg-orange-500/15 px-2.5 py-1 text-[11px] font-semibold text-orange-200 hover:bg-orange-500/25 disabled:opacity-50"
              >
                <RefreshCw className={`h-3 w-3 ${syncingInsights ? 'animate-spin' : ''}`} />
                <span>Sync Live Insights</span>
              </button>
            </div>
          </div>

          <div className="space-y-3">
            {playlists.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/[0.1] p-6 text-center text-xs text-slate-400">
                No Zinker playlists configured yet.
              </div>
            ) : (
              playlists.map((pl) => (
                <div
                  key={pl.key || pl.slug || pl.playlist_name}
                  className="rounded-xl border border-white/[0.08] bg-[#060A14]/75 p-4 space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0">
                      <h4 className="truncate text-sm font-bold text-white">
                        {pl.playlist_name || pl.title || 'Zinker AI Storytime'}
                      </h4>
                      <div className="font-mono text-[10px] text-slate-400">
                        {pl.series || 'Zinker Stickman Storytime'} · Privacy: {pl.privacy || 'public'}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusPill status={pl.youtube_playlist_id ? 'live' : 'pending'} />
                      {(() => {
                        const safePlaylistUrl = safeHttpUrl(pl.youtube_playlist_url);
                        return safePlaylistUrl ? (
                          <a
                            href={safePlaylistUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 rounded-lg border border-orange-400/35 bg-orange-500/15 px-2.5 py-1 text-[11px] font-semibold text-orange-200 hover:bg-orange-500/25"
                          >
                            <span>YouTube</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        ) : null;
                      })()}
                    </div>
                  </div>
                  {pl.description && (
                    <p className="text-xs leading-relaxed text-slate-300/90 line-clamp-2">{pl.description}</p>
                  )}
                  <div className="flex flex-wrap items-center gap-3 font-mono text-[11px] text-slate-400">
                    <span>Episodes: <strong className="text-white">{pl.episode_count ?? episodes.length}</strong></span>
                    {pl.uploaded_count != null && (
                      <span>Uploaded: <strong className="text-emerald-300">{pl.uploaded_count}</strong></span>
                    )}
                    {pl.pending_count != null && (
                      <span>Pending: <strong className="text-amber-300">{pl.pending_count}</strong></span>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        </CardSpotlight>
      </section>
    </div>
  );
}
