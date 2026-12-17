export {
  getIstDateStr,
  getIstClockDisplay,
  addDaysIso,
  decodeBase64Utf8,
  encodeBase64Utf8,
} from '../../../../core/studio/formatters.mjs';

export function formatSlotTime(slot) {
  const map = {
    morning_0900: '09:00 IST · Daily (18–34s)',
    afternoon_1430: '14:30 IST · Cringe & Tease',
    evening_2000: '20:00 IST · Comedy (30–55s)',
  };
  return map[slot] || slot || '—';
}

export function formatSlotShort(slot) {
  const map = {
    morning_0900: '09:00 · Daily Life',
    afternoon_1430: '14:30 · Cringe/Tease',
    evening_2000: '20:00 · Comedy',
  };
  return map[slot] || slot || '—';
}

export function shortGenreName(genre) {
  const g = String(genre || 'Story');
  const gl = g.toLowerCase();
  if (gl.includes('daily')) return 'Daily Life';
  if (gl.includes('cringe') || gl.includes('teas') || gl.includes('roast')) return 'Cringe & Tease Friends';
  if (gl.includes('comedy')) return 'Comedy Slapstick';
  return g;
}

export function safeHttpUrl(rawUrl) {
  const s = String(rawUrl || '').trim();
  if (!s) return null;
  try {
    const parsed = new URL(s);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}
