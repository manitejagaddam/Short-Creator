export function normalizeTitleKey(text) {
  return String(text || '').toLowerCase().normalize('NFC').replace(/#shorts\b/g, '')
    .replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ').trim();
}

function youtubeId(url) {
  return String(url || '').match(/(?:shorts\/|v=|youtu\.be\/)([A-Za-z0-9_-]{6,})/)?.[1];
}

export function episodeIndex(episodes) {
  const titles = new Map();
  const ids = new Map();
  const videos = new Map();
  function add(map, key, ep) {
    if (!key) return;
    const conflict = map.has(key) && map.get(key)?.episode_id !== ep.episode_id;
    map.set(key, conflict ? null : ep);
  }
  for (const ep of episodes || []) {
    ids.set(Number(ep.episode_id), ep);
    add(videos, youtubeId(ep.youtube_url), ep);
    for (const text of [ep.title, ep.youtube_title]) add(titles, normalizeTitleKey(text), ep);
  }
  function match(row) {
    if (row.video_id && videos.has(row.video_id)) return videos.get(row.video_id);
    if (['ambiguous', 'conflicting_id', 'unmatched'].includes(row.match_status)) return null;
    const candidate = ids.get(Number(row.episode_id)) || titles.get(normalizeTitleKey(row.title));
    const known = youtubeId(candidate?.youtube_url);
    return known && row.video_id && known !== row.video_id ? null : candidate;
  }
  return { ids, titles, match };
}
