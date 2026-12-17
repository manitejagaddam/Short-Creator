import { useMemo } from 'react';
import { PLATFORM_META } from './platformMeta';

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

export function usePlatformInsights(episodes, insightsData) {
  return useMemo(() => {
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
}
