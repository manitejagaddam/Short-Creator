export function summarizeAnalytics(analytics = [], episodes = []) {
  const rows = Array.isArray(analytics) ? analytics : [];
  const epById = new Map();
  for (const ep of Array.isArray(episodes) ? episodes : []) {
    if (ep?.episode_id != null) {
      epById.set(Number(ep.episode_id), ep);
    }
  }

  let totalViews = 0;
  let totalLikes = 0;
  let totalComments = 0;
  let retentionWeightedSum = 0;
  let retentionWeightViews = 0;
  let retentionSimpleSum = 0;
  let retentionSimpleCount = 0;

  const byPlatform = {
    youtube: { platform: 'youtube', label: 'YouTube Shorts', views: 0, likes: 0, comments: 0, count: 0, avgRetention: null, _retSum: 0, _retCount: 0 },
    instagram: { platform: 'instagram', label: 'Instagram Reels', views: 0, likes: 0, comments: 0, count: 0, avgRetention: null, _retSum: 0, _retCount: 0 },
    facebook: { platform: 'facebook', label: 'Facebook Reels', views: 0, likes: 0, comments: 0, count: 0, avgRetention: null, _retSum: 0, _retCount: 0 },
  };

  const byEpisodeMap = new Map();
  const bySeriesMap = new Map();

  for (const row of rows) {
    const epId = Number(row.episode_id);
    if (!Number.isFinite(epId)) continue;
    const platform = String(row.platform || 'youtube').toLowerCase();
    const views = Math.max(0, Number(row.views || 0));
    const likes = Math.max(0, Number(row.likes || 0));
    const comments = Math.max(0, Number(row.comments || 0));
    const ret = row.avg_view_percentage != null && row.avg_view_percentage !== ''
      ? Number(row.avg_view_percentage)
      : null;

    totalViews += views;
    totalLikes += likes;
    totalComments += comments;

    if (ret != null && Number.isFinite(ret)) {
      retentionSimpleSum += ret;
      retentionSimpleCount += 1;
      if (views > 0) {
        retentionWeightedSum += ret * views;
        retentionWeightViews += views;
      }
    }

    if (byPlatform[platform]) {
      byPlatform[platform].views += views;
      byPlatform[platform].likes += likes;
      byPlatform[platform].comments += comments;
      byPlatform[platform].count += 1;
      if (ret != null && Number.isFinite(ret)) {
        byPlatform[platform]._retSum += ret;
        byPlatform[platform]._retCount += 1;
      }
    }

    const epMeta = epById.get(epId) || null;
    if (!byEpisodeMap.has(epId)) {
      byEpisodeMap.set(epId, {
        episode_id: epId,
        episode: epMeta,
        title: epMeta?.title || `Episode ${epId}`,
        series_key: epMeta?.series_key || 'other',
        series: epMeta?.series || 'Tiny Genius',
        use_mascot: Boolean(epMeta?.use_mascot),
        views: 0,
        likes: 0,
        comments: 0,
        platforms: [],
        _retSum: 0,
        _retCount: 0,
      });
    }
    const epAgg = byEpisodeMap.get(epId);
    epAgg.views += views;
    epAgg.likes += likes;
    epAgg.comments += comments;
    epAgg.platforms.push({ platform, views, likes, comments, avg_view_percentage: ret, fetched_at: row.fetched_at });
    if (ret != null && Number.isFinite(ret)) {
      epAgg._retSum += ret;
      epAgg._retCount += 1;
    }

    const sKey = epMeta?.series_key || 'other';
    if (!bySeriesMap.has(sKey)) {
      bySeriesMap.set(sKey, {
        series_key: sKey,
        series: epMeta?.series || sKey,
        use_mascot: Boolean(epMeta?.use_mascot),
        views: 0,
        likes: 0,
        comments: 0,
        episodes: new Set(),
        _retSum: 0,
        _retCount: 0,
      });
    }
    const sAgg = bySeriesMap.get(sKey);
    sAgg.views += views;
    sAgg.likes += likes;
    sAgg.comments += comments;
    sAgg.episodes.add(epId);
    if (ret != null && Number.isFinite(ret)) {
      sAgg._retSum += ret;
      sAgg._retCount += 1;
    }
  }

  for (const p of Object.values(byPlatform)) {
    p.avgRetention = p._retCount > 0 ? Number((p._retSum / p._retCount).toFixed(1)) : null;
  }

  const topEpisodes = Array.from(byEpisodeMap.values())
    .map((item) => ({
      ...item,
      avgRetention: item._retCount > 0 ? Number((item._retSum / item._retCount).toFixed(1)) : null,
      engagementPct: item.views > 0 ? Number((((item.likes + item.comments) / item.views) * 100).toFixed(1)) : 0,
    }))
    .sort((a, b) => b.views - a.views);

  const bySeries = Array.from(bySeriesMap.values())
    .map((item) => ({
      series_key: item.series_key,
      series: item.series,
      use_mascot: item.use_mascot,
      episodeCount: item.episodes.size,
      views: item.views,
      likes: item.likes,
      comments: item.comments,
      avgRetention: item._retCount > 0 ? Number((item._retSum / item._retCount).toFixed(1)) : null,
      likeRatePct: item.views > 0 ? Number(((item.likes / item.views) * 100).toFixed(1)) : 0,
    }))
    .sort((a, b) => b.views - a.views);

  const avgRetentionPct =
    retentionWeightViews > 0
      ? Number((retentionWeightedSum / retentionWeightViews).toFixed(1))
      : retentionSimpleCount > 0
      ? Number((retentionSimpleSum / retentionSimpleCount).toFixed(1))
      : null;

  const likeRatePct = totalViews > 0 ? Number(((totalLikes / totalViews) * 100).toFixed(1)) : 0;

  return {
    hasData: rows.length > 0,
    rowCount: rows.length,
    episodeCount: byEpisodeMap.size,
    totalViews,
    totalLikes,
    totalComments,
    avgRetentionPct,
    likeRatePct,
    byPlatform,
    topEpisodes,
    bySeries,
  };
}

export function getEpisodeAnalytics(analytics = [], episodeId) {
  if (episodeId == null) return { rows: [], totalViews: 0, totalLikes: 0, totalComments: 0, avgRetentionPct: null };
  const targetId = Number(episodeId);
  const rows = (Array.isArray(analytics) ? analytics : []).filter(
    (r) => Number(r.episode_id) === targetId
  );
  let totalViews = 0;
  let totalLikes = 0;
  let totalComments = 0;
  let retSum = 0;
  let retCount = 0;
  for (const r of rows) {
    totalViews += Math.max(0, Number(r.views || 0));
    totalLikes += Math.max(0, Number(r.likes || 0));
    totalComments += Math.max(0, Number(r.comments || 0));
    if (r.avg_view_percentage != null && r.avg_view_percentage !== '') {
      const val = Number(r.avg_view_percentage);
      if (Number.isFinite(val)) {
        retSum += val;
        retCount += 1;
      }
    }
  }
  return {
    rows,
    totalViews,
    totalLikes,
    totalComments,
    avgRetentionPct: retCount > 0 ? Number((retSum / retCount).toFixed(1)) : null,
  };
}

export const SERIES_ORDER = [
  {
    key: 'devotional_stories',
    label: 'Devotional Stories',
    series: 'Series 1: Sacred Devi Maa & Indian God Stories',
    slotTime: '07:30 IST',
    useMascot: false,
    color: '#f59e0b',
    barClass: 'from-amber-400 to-orange-500',
  },
  {
    key: 'indian_history_wonders',
    label: 'History & Wonders',
    series: 'Series 2: Indian History, Legends & World Wonders',
    slotTime: '10:30 IST',
    useMascot: false,
    color: '#fb7185',
    barClass: 'from-rose-400 to-amber-400',
  },
  {
    key: 'animals_inventions',
    label: 'Animals & Tech',
    series: 'Series 3: Amazing Animals & Cool Inventions',
    slotTime: '13:30 IST',
    useMascot: false,
    color: '#34d399',
    barClass: 'from-emerald-400 to-teal-400',
  },
  {
    key: 'science_mysteries',
    label: 'Science Mysteries',
    series: 'Series 4: Science & Everyday Mysteries',
    slotTime: '16:30 IST',
    useMascot: true,
    color: '#22d3ee',
    barClass: 'from-cyan-400 to-sky-500',
  },
  {
    key: 'space_cosmos',
    label: 'Space & Cosmos',
    series: 'Series 5: Space & Cosmic Adventures',
    slotTime: '19:00 IST',
    useMascot: true,
    color: '#818cf8',
    barClass: 'from-indigo-400 to-violet-500',
  },
  {
    key: 'magical_math',
    label: 'Magical Math',
    series: 'Series 6: Magical Mathematics & Brain Tricks',
    slotTime: '21:00 IST',
    useMascot: true,
    color: '#e879f9',
    barClass: 'from-fuchsia-400 to-purple-500',
  },
];

export function buildAnalyticsFromInsightsHistory(insightsHistory, episodes = []) {
  if (!insightsHistory || typeof insightsHistory !== 'object') return [];
  const epByTitle = new Map();
  for (const ep of Array.isArray(episodes) ? episodes : []) {
    const clean = String(ep?.title || '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
    if (clean) epByTitle.set(clean, ep);
  }

  const resolveEpisodeId = (rawId, text) => {
    if (rawId != null && Number.isFinite(Number(rawId))) return Number(rawId);
    const cleanText = String(text || '')
      .toLowerCase()
      .replace(/#shorts/gi, '')
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
    if (!cleanText) return null;
    for (const [titleKey, ep] of epByTitle.entries()) {
      if (cleanText.includes(titleKey.slice(0, 24)) || titleKey.includes(cleanText.slice(0, 24))) {
        return Number(ep.episode_id);
      }
    }
    return null;
  };

  const rows = [];
  const ytVideos = Array.isArray(insightsHistory.youtube?.videos) ? insightsHistory.youtube.videos : [];
  for (const v of ytVideos) {
    const epId = resolveEpisodeId(v.episode_id, v.title);
    if (epId == null) continue;
    rows.push({
      episode_id: epId,
      platform: 'youtube',
      views: Math.max(0, Number(v.views || 0)),
      likes: Math.max(0, Number(v.likes || 0)),
      comments: Math.max(0, Number(v.comments || 0)),
      avg_view_percentage: v.avg_view_percentage ?? null,
      fetched_at: v.published_at || insightsHistory.updated_at || null,
      url: v.url || null,
    });
  }

  const igMedia = Array.isArray(insightsHistory.instagram?.media) ? insightsHistory.instagram.media : [];
  for (const m of igMedia) {
    const epId = resolveEpisodeId(m.episode_id, m.caption);
    if (epId == null) continue;
    const views = Math.max(0, Number(m.views ?? m.plays ?? 0));
    rows.push({
      episode_id: epId,
      platform: 'instagram',
      views,
      likes: Math.max(0, Number(m.likes || 0)),
      comments: Math.max(0, Number(m.comments || 0)),
      avg_view_percentage: m.avg_view_percentage ?? null,
      fetched_at: m.timestamp || insightsHistory.updated_at || null,
      url: m.permalink || null,
    });
  }

  const fbVideos = Array.isArray(insightsHistory.facebook?.videos) ? insightsHistory.facebook.videos : [];
  for (const fv of fbVideos) {
    const epId = resolveEpisodeId(fv.episode_id, fv.description);
    if (epId == null) continue;
    rows.push({
      episode_id: epId,
      platform: 'facebook',
      views: Math.max(0, Number(fv.views || 0)),
      likes: Math.max(0, Number(fv.likes || 0)),
      comments: Math.max(0, Number(fv.comments || 0)),
      avg_view_percentage: fv.avg_view_percentage ?? null,
      fetched_at: insightsHistory.updated_at || null,
      url: fv.url || null,
    });
  }

  return rows;
}

export function buildInsightsDashboardModel(analytics = [], insightsHistory = null, episodes = []) {
  const rawRows = Array.isArray(analytics) ? analytics : [];
  const historyRows = buildAnalyticsFromInsightsHistory(insightsHistory, episodes);
  const effectiveRows = rawRows.length > 0 ? rawRows : historyRows;
  const summary = summarizeAnalytics(effectiveRows, episodes);

  const ytHistVideos = Array.isArray(insightsHistory?.youtube?.videos) ? insightsHistory.youtube.videos : [];
  const igHistMedia = Array.isArray(insightsHistory?.instagram?.media) ? insightsHistory.instagram.media : [];
  const fbHistVideos = Array.isArray(insightsHistory?.facebook?.videos) ? insightsHistory.facebook.videos : [];

  const sumField = (arr, field) => arr.reduce((acc, item) => acc + Math.max(0, Number(item?.[field] || 0)), 0);

  const ytChannelViews = Number(insightsHistory?.youtube?.channel?.views || 0);
  const igAcctViews = Number(insightsHistory?.instagram?.account_insights?.views || 0);

  const platformRows = [
    {
      platform: 'youtube',
      label: 'YouTube Shorts',
      shortLabel: 'YouTube',
      color: '#fb7185',
      glow: 'rgba(251, 113, 133, 0.35)',
      badgeClass: 'border-rose-400/35 bg-rose-500/15 text-rose-200',
      views: Math.max(
        summary.byPlatform.youtube.views,
        ytChannelViews || sumField(ytHistVideos, 'views')
      ),
      likes: Math.max(summary.byPlatform.youtube.likes, sumField(ytHistVideos, 'likes')),
      comments: Math.max(summary.byPlatform.youtube.comments, sumField(ytHistVideos, 'comments')),
      avgRetention: summary.byPlatform.youtube.avgRetention,
      videosCount: Math.max(
        summary.byPlatform.youtube.count,
        Number(insightsHistory?.youtube?.videos_count || ytHistVideos.length)
      ),
    },
    {
      platform: 'instagram',
      label: 'Instagram Reels',
      shortLabel: 'Instagram',
      color: '#e879f9',
      glow: 'rgba(232, 121, 249, 0.35)',
      badgeClass: 'border-fuchsia-400/35 bg-fuchsia-500/15 text-fuchsia-200',
      views: Math.max(
        summary.byPlatform.instagram.views,
        igAcctViews || sumField(igHistMedia, 'views')
      ),
      likes: Math.max(summary.byPlatform.instagram.likes, sumField(igHistMedia, 'likes')),
      comments: Math.max(summary.byPlatform.instagram.comments, sumField(igHistMedia, 'comments')),
      avgRetention: summary.byPlatform.instagram.avgRetention,
      videosCount: Math.max(
        summary.byPlatform.instagram.count,
        Number(insightsHistory?.instagram?.media_count || igHistMedia.length)
      ),
    },
    {
      platform: 'facebook',
      label: 'Facebook Reels',
      shortLabel: 'Facebook',
      color: '#38bdf8',
      glow: 'rgba(56, 189, 248, 0.35)',
      badgeClass: 'border-sky-400/35 bg-sky-500/15 text-sky-200',
      views: Math.max(summary.byPlatform.facebook.views, sumField(fbHistVideos, 'views')),
      likes: Math.max(summary.byPlatform.facebook.likes, sumField(fbHistVideos, 'likes')),
      comments: Math.max(summary.byPlatform.facebook.comments, sumField(fbHistVideos, 'comments')),
      avgRetention: summary.byPlatform.facebook.avgRetention,
      videosCount: Math.max(
        summary.byPlatform.facebook.count,
        Number(insightsHistory?.facebook?.videos_count || fbHistVideos.length)
      ),
    },
  ];

  const seriesAnalyticsMap = new Map(summary.bySeries.map((s) => [s.series_key, s]));
  const trackPerfMap = insightsHistory?.track_performance || {};
  const seriesEpisodeStats = new Map();

  for (const ep of Array.isArray(episodes) ? episodes : []) {
    const key = ep?.series_key || 'other';
    if (!seriesEpisodeStats.has(key)) {
      seriesEpisodeStats.set(key, { total: 0, uploaded: 0, scheduled: 0, generated: 0, pending: 0 });
    }
    const bucket = seriesEpisodeStats.get(key);
    bucket.total += 1;
    const st = ep?.status || 'pending';
    bucket[st] = (bucket[st] || 0) + 1;
  }

  const seriesTracks = SERIES_ORDER.map((meta) => {
    const epStats = seriesEpisodeStats.get(meta.key) || {
      total: 0,
      uploaded: 0,
      scheduled: 0,
      generated: 0,
      pending: 0,
    };
    const anStats = seriesAnalyticsMap.get(meta.key);
    const histStats = trackPerfMap[meta.key];
    const views = Math.max(Number(anStats?.views || 0), Number(histStats?.views || 0));
    const likes = Math.max(Number(anStats?.likes || 0), Number(histStats?.likes || 0));
    const comments = Math.max(Number(anStats?.comments || 0), Number(histStats?.comments || 0));
    const shipped = epStats.uploaded + epStats.scheduled;
    const progressPct = epStats.total ? Math.round((shipped / epStats.total) * 100) : 0;

    return {
      ...meta,
      ...epStats,
      shipped,
      progressPct,
      views,
      likes,
      comments,
      avgRetention: anStats?.avgRetention ?? null,
      likeRatePct: views > 0 ? Number(((likes / views) * 100).toFixed(1)) : 0,
    };
  });

  const hookPerformance = Object.values(insightsHistory?.hook_performance || {})
    .map((h) => ({
      key: h.key,
      label: String(h.key || '')
        .split('_')
        .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
        .join(' '),
      videos: Number(h.videos || 0),
      views: Number(h.views || 0),
      likes: Number(h.likes || 0),
      avgScore: Number(h.avg_score || 0),
    }))
    .sort((a, b) => b.views - a.views);

  const totalPlatformViews = platformRows.reduce((acc, p) => acc + p.views, 0);
  const totalPlatformLikes = platformRows.reduce((acc, p) => acc + p.likes, 0);
  const totalPlatformComments = platformRows.reduce((acc, p) => acc + p.comments, 0);

  return {
    summary,
    hasAnalytics: summary.hasData || totalPlatformViews > 0,
    totalViews: Math.max(summary.totalViews, totalPlatformViews),
    totalLikes: Math.max(summary.totalLikes, totalPlatformLikes),
    totalComments: Math.max(summary.totalComments, totalPlatformComments),
    likeRatePct:
      Math.max(summary.totalViews, totalPlatformViews) > 0
        ? Number(
            (
              (Math.max(summary.totalLikes, totalPlatformLikes) /
                Math.max(summary.totalViews, totalPlatformViews)) *
              100
            ).toFixed(1)
          )
        : 0,
    avgRetentionPct: summary.avgRetentionPct,
    platformRows,
    seriesTracks,
    hookPerformance,
    topEpisodes: summary.topEpisodes,
    topPerformingTrack: insightsHistory?.top_performing_track || null,
    topPerformingHook: insightsHistory?.top_performing_hook || null,
    updatedAt: insightsHistory?.updated_at || null,
  };
}
