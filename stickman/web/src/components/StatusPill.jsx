import React from 'react';

const STATUS_META = {
  uploaded: {
    label: 'Uploaded',
    pill: 'bg-emerald-500/15 text-emerald-200 border-emerald-400/35',
    dot: 'bg-emerald-400',
    ping: 'bg-emerald-400',
    pulse: false,
    hint: 'Published to distribution channels',
  },
  success: {
    label: 'Success',
    pill: 'bg-emerald-500/15 text-emerald-200 border-emerald-400/35',
    dot: 'bg-emerald-400',
    ping: 'bg-emerald-400',
    pulse: false,
    hint: 'Workflow run succeeded',
  },
  completed: {
    label: 'Completed',
    pill: 'bg-emerald-500/15 text-emerald-200 border-emerald-400/35',
    dot: 'bg-emerald-400',
    ping: 'bg-emerald-400',
    pulse: false,
    hint: 'Job finished cleanly',
  },
  ok: {
    label: 'OK',
    pill: 'bg-emerald-500/15 text-emerald-200 border-emerald-400/35',
    dot: 'bg-emerald-400',
    ping: 'bg-emerald-400',
    pulse: false,
    hint: 'Check passed',
  },
  live: {
    label: 'Live',
    pill: 'bg-emerald-500/15 text-emerald-200 border-emerald-400/40',
    dot: 'bg-emerald-400',
    ping: 'bg-emerald-400',
    pulse: true,
    hint: 'Active live stream',
  },
  scheduled: {
    label: 'Scheduled',
    pill: 'bg-indigo-500/15 text-indigo-200 border-indigo-400/35',
    dot: 'bg-indigo-400',
    ping: 'bg-indigo-400',
    pulse: false,
    hint: 'Queued for upcoming publish window',
  },
  queued: {
    label: 'Queued',
    pill: 'bg-indigo-500/15 text-indigo-200 border-indigo-400/35',
    dot: 'bg-indigo-400',
    ping: 'bg-indigo-400',
    pulse: true,
    hint: 'Waiting in pipeline runner queue',
  },
  in_progress: {
    label: 'In Progress',
    pill: 'bg-sky-500/15 text-sky-200 border-sky-400/35',
    dot: 'bg-sky-400',
    ping: 'bg-sky-400',
    pulse: true,
    hint: 'Pipeline step currently running',
  },
  running: {
    label: 'Running',
    pill: 'bg-sky-500/15 text-sky-200 border-sky-400/35',
    dot: 'bg-sky-400',
    ping: 'bg-sky-400',
    pulse: true,
    hint: 'Actively rendering or publishing',
  },
  generated: {
    label: 'Generated',
    pill: 'bg-amber-500/15 text-amber-200 border-amber-400/35',
    dot: 'bg-amber-400',
    ping: 'bg-amber-400',
    pulse: false,
    hint: 'Media rendered and ready for upload',
  },
  pending: {
    label: 'Pending',
    pill: 'bg-slate-500/15 text-slate-200 border-slate-400/30',
    dot: 'bg-slate-400',
    ping: 'bg-slate-400',
    pulse: false,
    hint: 'Awaiting production run',
  },
  failure: {
    label: 'Failed',
    pill: 'bg-rose-500/15 text-rose-200 border-rose-400/35',
    dot: 'bg-rose-400',
    ping: 'bg-rose-400',
    pulse: false,
    hint: 'Workflow failed — inspect run logs',
  },
  failed: {
    label: 'Failed',
    pill: 'bg-rose-500/15 text-rose-200 border-rose-400/35',
    dot: 'bg-rose-400',
    ping: 'bg-rose-400',
    pulse: false,
    hint: 'Execution failed — inspect logs',
  },
  error: {
    label: 'Error',
    pill: 'bg-rose-500/15 text-rose-200 border-rose-400/35',
    dot: 'bg-rose-400',
    ping: 'bg-rose-400',
    pulse: false,
    hint: 'Error encountered during execution',
  },
  cancelled: {
    label: 'Cancelled',
    pill: 'bg-rose-500/15 text-rose-200 border-rose-400/30',
    dot: 'bg-rose-400',
    ping: 'bg-rose-400',
    pulse: false,
    hint: 'Run was cancelled before completion',
  },
};

export default function StatusPill({ status, label, title, pulse, className = '' }) {
  const key = String(status || 'pending').toLowerCase().trim();
  const meta = STATUS_META[key] || {
    label: key.replace(/_/g, ' '),
    pill: STATUS_META.pending.pill,
    dot: STATUS_META.pending.dot,
    ping: STATUS_META.pending.ping,
    pulse: false,
    hint: `Status: ${key}`,
  };
  const isPulsing = typeof pulse === 'boolean' ? pulse : meta.pulse;
  const displayLabel = label || meta.label;
  const tooltip = title || meta.hint;

  return (
    <span
      title={tooltip}
      aria-label={`Status: ${displayLabel}`}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-tight shadow-[inset_0_1px_0_rgba(255,255,255,0.06)] transition-colors ${meta.pill} ${className}`}
    >
      <span className="relative flex h-2 w-2 items-center justify-center shrink-0">
        {isPulsing && (
          <span
            className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-75 ${meta.ping}`}
          />
        )}
        <span
          className={`relative inline-flex h-1.5 w-1.5 rounded-full ${meta.dot} ${
            isPulsing ? 'animate-pulse' : ''
          }`}
        />
      </span>
      <span>{displayLabel}</span>
    </span>
  );
}
