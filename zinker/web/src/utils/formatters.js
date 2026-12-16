export function getIstDateStr(date = new Date()) {
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).formatToParts(date);
    const map = Object.fromEntries(parts.map((p) => [p.type, p.value]));
    return `${map.year}-${map.month}-${map.day}`;
  } catch {
    return date.toISOString().slice(0, 10);
  }
}

export function getIstClockDisplay() {
  try {
    return new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(11, 16);
  }
}

export function addDaysIso(isoDate, deltaDays) {
  const d = new Date(`${isoDate}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + deltaDays);
  return d.toISOString().slice(0, 10);
}

export function decodeBase64Utf8(b64) {
  const clean = String(b64 || '').replace(/\s+/g, '');
  const bin = atob(clean);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return new TextDecoder('utf-8').decode(bytes);
}

export function encodeBase64Utf8(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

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
