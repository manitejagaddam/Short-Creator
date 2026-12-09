import React, { useMemo } from 'react';
import { AlertTriangle, CheckCircle2, KeyRound, ShieldAlert, Settings2 } from 'lucide-react';
import { extractTokenHealthWarnings } from '../utils/tokenHealth';

export default function TokenHealthBanner({
  studioConfig = {},
  localJobs = [],
  runs = [],
  variant = 'compact', // 'compact' (Overview) | 'detailed' (Settings)
  onOpenSettings,
}) {
  const health = useMemo(
    () => extractTokenHealthWarnings({ studioConfig, localJobs, runs }),
    [studioConfig, localJobs, runs]
  );

  if (variant === 'compact') {
    if (health.healthy) return null;

    const hasCritical = health.criticalCount > 0;
    return (
      <div
        role="alert"
        className={`no-print flex flex-wrap items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-xs backdrop-blur-xl ${
          hasCritical
            ? 'border-rose-500/40 bg-rose-500/12 text-rose-100'
            : 'border-amber-500/40 bg-amber-500/12 text-amber-100'
        }`}
      >
        <div className="flex items-start gap-2.5 min-w-0 flex-1">
          {hasCritical ? (
            <ShieldAlert className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
          ) : (
            <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0 mt-0.5" />
          )}
          <div className="min-w-0 space-y-0.5">
            <div className="font-semibold">
              {health.alerts.length} Proactive Token / Free-Tier Quota Alert{health.alerts.length > 1 ? 's' : ''}
            </div>
            <div className="text-[11px] opacity-90 truncate">
              {health.alerts.map((a) => `${a.provider}: ${a.title}`).join(' · ')}
            </div>
          </div>
        </div>
        {onOpenSettings && (
          <button
            type="button"
            onClick={onOpenSettings}
            className="inline-flex min-h-[32px] items-center gap-1.5 rounded-xl border border-white/[0.18] bg-black/30 px-3 py-1.5 text-[11px] font-medium text-white hover:bg-black/45 transition-colors shrink-0"
          >
            <Settings2 className="h-3.5 w-3.5" />
            <span>Inspect Health</span>
          </button>
        )}
      </div>
    );
  }

  // Detailed SettingsView card
  return (
    <div className="rounded-2xl border border-white/[0.09] bg-[#080D1A]/90 p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <KeyRound className="h-4 w-4 text-amber-400" />
          <div>
            <h3 className="text-sm font-semibold text-white">
              Proactive Token Expiry &amp; $0 Quota Health
            </h3>
            <p className="text-xs text-slate-400">
              Monitors Meta token expiry, YouTube OAuth refresh state, Gemini free-tier &amp; Cloudflare neurons via{' '}
              <code className="font-mono text-slate-300">studio_config</code> &amp;{' '}
              <code className="font-mono text-slate-300">pipeline_runs</code>.
            </p>
          </div>
        </div>
        <span
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] font-medium ${
            health.healthy
              ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
              : health.criticalCount > 0
              ? 'border-rose-500/40 bg-rose-500/15 text-rose-200'
              : 'border-amber-500/40 bg-amber-500/15 text-amber-200'
          }`}
        >
          {health.healthy ? (
            <>
              <CheckCircle2 className="h-3.5 w-3.5" />
              All Tokens &amp; Quotas Healthy
            </>
          ) : (
            <>
              <AlertTriangle className="h-3.5 w-3.5" />
              {health.alerts.length} Active Warning{health.alerts.length > 1 ? 's' : ''}
            </>
          )}
        </span>
      </div>

      {health.healthy ? (
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 text-xs">
          <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 px-3.5 py-2.5">
            <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Meta Graph (IG / FB)</div>
            <div className="mt-1 font-medium text-emerald-200">
              {health.metaDaysRemaining != null ? `${health.metaDaysRemaining}d remaining` : 'No expiry warning'}
            </div>
          </div>
          <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 px-3.5 py-2.5">
            <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">YouTube OAuth</div>
            <div className="mt-1 font-medium text-emerald-200">Refresh &amp; scope OK</div>
          </div>
          <div className="rounded-xl border border-emerald-500/20 bg-emerald-500/5 px-3.5 py-2.5">
            <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">$0 AI Quotas</div>
            <div className="mt-1 font-medium text-emerald-200">Within free-tier limits</div>
          </div>
        </div>
      ) : (
        <div className="space-y-2.5">
          {health.alerts.map((al) => (
            <div
              key={al.id}
              className={`rounded-xl border px-3.5 py-3 text-xs space-y-1 ${
                al.severity === 'critical'
                  ? 'border-rose-500/35 bg-rose-500/10 text-rose-100'
                  : 'border-amber-500/35 bg-amber-500/10 text-amber-100'
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold">{al.title}</span>
                <span className="rounded-md bg-black/25 px-2 py-0.5 font-mono text-[10px]">
                  {al.provider}
                </span>
              </div>
              {al.detail && <p className="text-[11px] opacity-90">{al.detail}</p>}
              {al.action && (
                <p className="font-mono text-[10px] opacity-80">Fix: {al.action}</p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
