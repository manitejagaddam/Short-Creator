import React from 'react';

const STATUS_STYLES = {
  uploaded: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25',
  success: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25',
  completed: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/25',
  scheduled: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25',
  queued: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25',
  in_progress: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25',
  running: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25',
  generated: 'bg-amber-500/10 text-amber-300 border-amber-500/25',
  pending: 'bg-slate-500/10 text-slate-300 border-slate-500/25',
  failure: 'bg-rose-500/10 text-rose-300 border-rose-500/25',
  failed: 'bg-rose-500/10 text-rose-300 border-rose-500/25',
  cancelled: 'bg-rose-500/10 text-rose-300 border-rose-500/25',
};

const DOT_STYLES = {
  uploaded: 'bg-emerald-400',
  success: 'bg-emerald-400',
  completed: 'bg-emerald-400',
  scheduled: 'bg-indigo-400',
  queued: 'bg-indigo-400',
  in_progress: 'bg-indigo-400',
  running: 'bg-indigo-400',
  generated: 'bg-amber-400',
  pending: 'bg-slate-400',
  failure: 'bg-rose-400',
  failed: 'bg-rose-400',
  cancelled: 'bg-rose-400',
};

export default function StatusPill({ status, label }) {
  const key = String(status || 'pending').toLowerCase();
  const cls = STATUS_STYLES[key] || STATUS_STYLES.pending;
  const dot = DOT_STYLES[key] || DOT_STYLES.pending;

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[11px] font-medium tracking-tight ${cls}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} />
      {label || key}
    </span>
  );
}
