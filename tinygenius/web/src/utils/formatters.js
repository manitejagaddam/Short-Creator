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
  const dt = new Date(`${isoDate}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() + deltaDays);
  return dt.toISOString().slice(0, 10);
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
    slot_1_0730: '07:30 IST',
    slot_2_1030: '10:30 IST',
    slot_3_1330: '13:30 IST',
    slot_4_1630: '16:30 IST',
    slot_5_1900: '19:00 IST',
    slot_6_2100: '21:00 IST',
    morning: '07:30 IST',
    afternoon: '19:00 IST',
  };
  return map[slot] || slot || '—';
}

export function formatSlotShort(slot) {
  const map = {
    slot_1_0730: '07:30 · S1',
    slot_2_1030: '10:30 · S2',
    slot_3_1330: '13:30 · S3',
    slot_4_1630: '16:30 · S4',
    slot_5_1900: '19:00 · S5',
    slot_6_2100: '21:00 · S6',
    morning: 'Morning',
    afternoon: 'Afternoon',
  };
  return map[slot] || slot || '—';
}

export function shortSeriesName(series) {
  if (!series) return 'Unassigned';
  const parts = String(series).split(':');
  return (parts.length > 1 ? parts.slice(1).join(':') : series).trim();
}

export function safeHttpUrl(raw) {
  const text = String(raw || '').trim();
  if (!text) return null;
  try {
    const parsed = new URL(text);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}
