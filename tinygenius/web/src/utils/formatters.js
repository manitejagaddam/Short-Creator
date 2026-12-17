export {
  getIstDateStr,
  getIstClockDisplay,
  addDaysIso,
  decodeBase64Utf8,
  encodeBase64Utf8,
} from '../../../../core/studio/formatters.mjs';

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
