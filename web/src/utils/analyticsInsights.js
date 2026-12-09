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
