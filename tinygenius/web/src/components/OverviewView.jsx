import React, { useMemo, useState } from 'react';
import {
  ArrowRight,
  BarChart3,
  CalendarClock,
  CheckCircle2,
  Film,
  Play,
  SlidersHorizontal,
} from 'lucide-react';
import StatusPill from './StatusPill';
import TokenHealthBanner from './TokenHealthBanner';
import { addDaysIso, formatSlotTime, getIstDateStr, shortSeriesName } from '../utils/formatters';

const SLOT_ORDER_TIME = {
  slot_1_0730: '07:30',
  morning: '07:30',
  slot_2_1030: '10:30',
  slot_3_1330: '13:30',
  slot_4_1630: '16:30',
  slot_5_1900: '19:00',
  afternoon: '19:00',
  slot_6_2100: '21:00',
};

const SERIES_PILL_TONES = {
  devotional_stories: 'border-amber-400/30 bg-amber-500/10 text-amber-200',
  indian_history_wonders: 'border-rose-400/30 bg-rose-500/10 text-rose-200',
  animals_inventions: 'border-emerald-400/30 bg-emerald-500/10 text-emerald-200',
  science_mysteries: 'border-cyan-400/30 bg-cyan-500/10 text-cyan-200',
  space_cosmos: 'border-indigo-400/30 bg-indigo-500/10 text-indigo-200',
  magical_math: 'border-fuchsia-400/30 bg-fuchsia-500/10 text-fuchsia-200',
};

const FILTER_OPTIONS = [
  { id: 'all', label: 'All Upcoming' },
  { id: 'today', label: 'Today' },
  { id: '48h', label: 'Next 48h' },
  { id: 'week', label: 'This Week' },
];

function getSlotTimeKey(ep) {
  if (ep.publish_time_ist && /^\d{2}:\d{2}/.test(String(ep.publish_time_ist))) {
    return String(ep.publish_time_ist).slice(0, 5);
  }
  return SLOT_ORDER_TIME[ep.slot] || String(ep.slot || '23:59');
}

function getSlotDisplayIst(ep) {
  if (ep.publish_time_ist && /^\d{2}:\d{2}/.test(String(ep.publish_time_ist))) {
    return `${String(ep.publish_time_ist).slice(0, 5)} IST`;
  }
  return formatSlotTime(ep.slot);
}

export default function OverviewView({
  episodes = [],
  studioConfig = {},
  runs = [],
  localJobs = [],
  onEditEpisode,
  onRunEpisode,
  onOpenInsights,
  onOpenOrchestrator,
  onOpenCatalogFilter,
  onOpenSettings,
  dispatching = false,
}) {
  const [windowFilter, setWindowFilter] = useState('all');

  const todayIso = getIstDateStr();
  const plus48Iso = addDaysIso(todayIso, 2);
  const plus7Iso = addDaysIso(todayIso, 6);

  const upcomingSorted = useMemo(() => {
    return (Array.isArray(episodes) ? episodes : [])
      .filter((ep) => String(ep.status || 'pending').toLowerCase() !== 'uploaded')
      .sort((a, b) => {
        const da = a.scheduled_date || '9999-99-99';
        const db = b.scheduled_date || '9999-99-99';
        if (da !== db) return da.localeCompare(db);

        const ta = getSlotTimeKey(a);
        const tb = getSlotTimeKey(b);
        if (ta !== tb) return ta.localeCompare(tb);

        return Number(a.sequence_no || a.episode_id || 0) - Number(b.sequence_no || b.episode_id || 0);
      });
  }, [episodes]);

  const counts = useMemo(() => {
    let today = 0;
    let next48h = 0;
    let week = 0;
    for (const ep of upcomingSorted) {
      const d = ep.scheduled_date || '';
      if (!d) continue;
      if (d === todayIso) today += 1;
      if (d >= todayIso && d <= plus48Iso) next48h += 1;
      if (d >= todayIso && d <= plus7Iso) week += 1;
    }
    return {
      all: upcomingSorted.length,
      today,
      '48h': next48h,
      week,
    };
  }, [upcomingSorted, todayIso, plus48Iso, plus7Iso]);

  const visibleEpisodes = useMemo(() => {
    if (windowFilter === 'today') {
      return upcomingSorted.filter((ep) => ep.scheduled_date === todayIso);
    }
    if (windowFilter === '48h') {
      return upcomingSorted.filter((ep) => {
        const d = ep.scheduled_date || '';
        return d >= todayIso && d <= plus48Iso;
      });
    }
    if (windowFilter === 'week') {
      return upcomingSorted.filter((ep) => {
        const d = ep.scheduled_date || '';
        return d >= todayIso && d <= plus7Iso;
      });
    }
    return upcomingSorted;
  }, [upcomingSorted, windowFilter, todayIso, plus48Iso, plus7Iso]);

  const nextUpEpisodeId = upcomingSorted[0]?.episode_id ?? null;

  const weeklyReport = studioConfig?.weekly_report || null;
  const slotRec = studioConfig?.slot_recommendations || weeklyReport?.slot_recommendations || null;
  const sundayActions = weeklyReport?.sunday_actions || {};
  const topTracks = weeklyReport?.hooks_and_tracks?.top_tracks || [];
  const topHooks = weeklyReport?.hooks_and_tracks?.top_hooks || [];
  const slotShifts = Array.isArray(sundayActions?.slots_applied?.updates)
    ? sundayActions.slots_applied.updates
    : Array.isArray(slotRec?.recommended_ist_us_windows)
      ? slotRec.recommended_ist_us_windows
      : [];
  const hasSundaySummary =
    Boolean(weeklyReport?.generated_at) ||
    topTracks.length > 0 ||
    topHooks.length > 0 ||
    slotShifts.length > 0 ||
    (sundayActions?.annotated_episode_ids?.length || 0) > 0;

  return (
    <div className="space-y-6">
      {/* Hidden automatically unless there is an actual warning or error */}
      <TokenHealthBanner
        studioConfig={studioConfig}
        localJobs={localJobs}
        runs={runs}
        variant="compact"
        onOpenSettings={onOpenSettings}
      />

      {hasSundaySummary && (
        <section
          aria-label="Sunday analytics decisions and slot shifts"
          className="studio-surface rounded-2xl border border-indigo-400/20 bg-indigo-950/20 px-4 py-3.5 sm:px-6"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded-md border border-indigo-400/35 bg-indigo-500/20 px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wide text-indigo-100">
                Sunday Brain
              </span>
              {weeklyReport?.window_end && (
                <span className="font-mono text-[11px] text-slate-400">
                  Report {weeklyReport.window_end}
                </span>
              )}
              {(sundayActions?.annotated_episode_ids?.length || 0) > 0 && (
                <span className="text-slate-200">
                  Queued guidance on{' '}
                  <strong className="font-semibold text-white">
                    {sundayActions.annotated_episode_ids.length}
                  </strong>{' '}
                  pending eps
                  {(sundayActions?.rewritten_hook_ids?.length || 0) > 0
                    ? ` (${sundayActions.rewritten_hook_ids.length} hooks upgraded)`
                    : ''}
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={onOpenInsights}
              className="text-xs font-medium text-indigo-300 hover:text-indigo-200 transition-colors"
            >
              View full analytics →
            </button>
          </div>

          <div className="mt-2.5 flex flex-wrap items-center gap-2 text-[11px]">
            {topTracks[0]?.key && (
              <span className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-200">
                Top Series: <strong className="font-semibold">{shortSeriesName(topTracks[0].key)}</strong>
              </span>
            )}
            {topHooks[0]?.key && (
              <span className="rounded-lg border border-cyan-400/30 bg-cyan-500/10 px-2.5 py-1 text-cyan-200">
                Top Hook: <strong className="font-semibold">{topHooks[0].key}</strong>
              </span>
            )}
            {slotShifts.slice(0, 2).map((shift, idx) => (
              <span
                key={idx}
                className="rounded-lg border border-amber-400/30 bg-amber-500/10 px-2.5 py-1 font-mono text-amber-200"
              >
                {shift.slot || 'Slot'}:{' '}
                {shift.from_time_ist && shift.to_time_ist
                  ? `${shift.from_time_ist} → ${shift.to_time_ist} IST`
                  : `${shift.recommended_time_ist || shift.time_ist || ''} IST`}
              </span>
            ))}
          </div>
        </section>
      )}

      {/* Compact Top Action Bar */}
      <section
        aria-label="Upcoming shorts controls"
        className="studio-surface rounded-2xl px-4 py-4 sm:px-6 flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between"
      >
        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex items-center gap-2 rounded-xl border border-white/[0.08] bg-[#070B15]/90 px-3 py-1.5 text-xs">
            <span className="font-mono text-slate-400">Today</span>
            <span className="font-mono font-semibold text-indigo-300">{counts.today}</span>
            <span className="h-3.5 w-px bg-white/[0.1]" />
            <span className="font-mono text-slate-400">Total Upcoming</span>
            <span className="font-mono font-semibold text-white">{counts.all}</span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter upcoming window">
            {FILTER_OPTIONS.map((opt) => {
              const active = windowFilter === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setWindowFilter(opt.id)}
                  className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors duration-150 ${
                    active
                      ? 'border-indigo-400/55 bg-indigo-500/20 text-white'
                      : 'border-white/[0.09] bg-white/[0.03] text-slate-400 hover:border-white/[0.18] hover:text-slate-200'
                  }`}
                >
                  <span>{opt.label}</span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] leading-none ${
                      active ? 'bg-indigo-400/25 text-indigo-100' : 'bg-white/[0.06] text-slate-400'
                    }`}
                  >
                    {counts[opt.id]}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          <button
            type="button"
            onClick={() => onOpenCatalogFilter?.('', '')}
            className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-white/[0.22] hover:bg-white/[0.08] hover:text-white transition-colors"
          >
            <Film className="h-3.5 w-3.5 text-slate-400" />
            <span>All Catalog</span>
          </button>
          <button
            type="button"
            onClick={onOpenInsights}
            className="inline-flex min-h-[38px] items-center gap-2 rounded-xl border border-emerald-400/40 bg-emerald-500/15 px-4 py-2 text-xs font-semibold text-emerald-100 shadow-[0_8px_24px_-8px_rgba(16,185,129,0.55)] hover:border-emerald-300/65 hover:bg-emerald-500/25 hover:text-white transition-colors"
          >
            <BarChart3 className="h-3.5 w-3.5 text-emerald-300" />
            <span>Insights &amp; Charts →</span>
          </button>
          <button
            type="button"
            onClick={onOpenOrchestrator}
            className="inline-flex min-h-[38px] items-center gap-2 rounded-xl bg-indigo-500 px-4 py-2 text-xs font-semibold text-white shadow-[0_8px_24px_-6px_rgba(99,102,241,0.7)] hover:bg-indigo-400 transition-colors"
          >
            <CalendarClock className="h-3.5 w-3.5" />
            <span>Schedule &amp; Events →</span>
          </button>
        </div>
      </section>

      {/* Upcoming Shorts Grid or Calm Empty State */}
      {visibleEpisodes.length === 0 ? (
        <section className="studio-surface rounded-2xl p-10 sm:p-12 text-center flex flex-col items-center justify-center gap-4">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-emerald-400/30 bg-emerald-500/10 text-emerald-300">
            <CheckCircle2 className="h-6 w-6" />
          </div>
          <div className="max-w-md space-y-1.5">
            <h2 className="text-base font-semibold text-white">
              {upcomingSorted.length === 0
                ? 'All catalog shorts are uploaded!'
                : 'No upcoming shorts in this window'}
            </h2>
            <p className="text-xs leading-relaxed text-slate-400">
              {upcomingSorted.length === 0
                ? 'Every scheduled Tiny Genius short has already shipped. Open Schedule & Events to replenish playlists or inspect the full catalog.'
                : 'Try switching to All Upcoming or head to Schedule & Events to adjust upcoming release dates.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2.5 pt-1">
            {upcomingSorted.length > 0 && windowFilter !== 'all' && (
              <button
                type="button"
                onClick={() => setWindowFilter('all')}
                className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/[0.14] bg-white/[0.05] px-4 py-2 text-xs font-medium text-slate-200 hover:bg-white/[0.1] hover:text-white transition-colors"
              >
                Show All Upcoming ({upcomingSorted.length})
              </button>
            )}
            <button
              type="button"
              onClick={onOpenInsights}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-emerald-400/40 bg-emerald-500/15 px-4 py-2 text-xs font-semibold text-emerald-100 hover:bg-emerald-500/25 transition-colors"
            >
              <BarChart3 className="h-3.5 w-3.5 text-emerald-300" />
              <span>Insights &amp; Charts →</span>
            </button>
            <button
              type="button"
              onClick={onOpenOrchestrator}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl bg-indigo-500 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-400 transition-colors"
            >
              <span>Schedule &amp; Events →</span>
            </button>
            <button
              type="button"
              onClick={() => onOpenCatalogFilter?.('', '')}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-4 py-2 text-xs font-medium text-slate-200 hover:bg-white/[0.08] hover:text-white transition-colors"
            >
              <span>All Catalog</span>
            </button>
          </div>
        </section>
      ) : (
        <section aria-label="Upcoming shorts queue" className="upcoming-grid">
          {visibleEpisodes.map((ep) => {
            const isToday = ep.scheduled_date === todayIso;
            const isNextUp = ep.episode_id === nextUpEpisodeId;
            const seriesTone =
              SERIES_PILL_TONES[ep.series_key] ||
              'border-white/[0.12] bg-white/[0.05] text-slate-200';
            const previewText =
              ep.hook || ep.takeaway || ep.visual_idea || 'Ready for script review and 9:16 rendering.';

            return (
              <article
                key={ep.episode_id}
                className="upcoming-card group flex h-full min-h-[290px] flex-col justify-between gap-5 rounded-2xl border border-white/[0.09] bg-[#0B1120]/90 p-6 sm:p-7 shadow-[0_18px_40px_-24px_rgba(2,6,23,0.95),inset_0_1px_0_0_rgba(255,255,255,0.05)] transition-colors duration-200 hover:border-indigo-400/40 hover:bg-[#0D1426]/95"
              >
                {/* Card Header */}
                <header className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {isToday && (
                        <span className="rounded-md border border-indigo-400/40 bg-indigo-500/20 px-2 py-0.5 font-mono text-[10px] font-semibold tracking-wide text-indigo-100">
                          TODAY
                        </span>
                      )}
                      {isNextUp && (
                        <span className="rounded-md border border-emerald-400/40 bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold tracking-wide text-emerald-200">
                          NEXT UP
                        </span>
                      )}
                      <span className="rounded-md border border-white/[0.1] bg-white/[0.04] px-2 py-0.5 font-mono text-[11px] font-medium text-slate-300">
                        Ep {ep.episode_id}
                      </span>
                    </div>

                    <StatusPill status={ep.status} />
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-mono text-xs text-slate-300">
                      {ep.scheduled_date || 'Unscheduled'} · {getSlotDisplayIst(ep)}
                    </span>
                    <span
                      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${seriesTone}`}
                    >
                      {shortSeriesName(ep.series)}
                    </span>
                  </div>
                </header>

                {/* Card Body */}
                <div className="flex-1 space-y-2.5">
                  <h2 className="text-lg font-semibold leading-snug tracking-tight text-white">
                    {ep.title}
                  </h2>
                  <p className="line-clamp-3 text-sm leading-relaxed text-slate-300/90">
                    {previewText}
                  </p>
                </div>

                {/* Card Footer */}
                <footer className="upcoming-card-footer border-t border-white/[0.08] pt-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onEditEpisode?.(ep)}
                      className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-1.5 text-xs font-medium text-slate-100 hover:border-white/[0.24] hover:bg-white/[0.1] hover:text-white transition-colors"
                    >
                      <SlidersHorizontal className="h-3.5 w-3.5 text-slate-300" />
                      <span>Inspect / Edit</span>
                    </button>

                    <button
                      type="button"
                      disabled={dispatching}
                      onClick={() => onRunEpisode?.(ep, false)}
                      className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/20 px-3 py-1.5 text-xs font-medium text-indigo-100 hover:border-indigo-400/60 hover:bg-indigo-500/30 hover:text-white disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                    >
                      <Play className="h-3.5 w-3.5" />
                      <span>Run Now</span>
                    </button>
                  </div>

                  <button
                    type="button"
                    onClick={onOpenOrchestrator}
                    className="inline-flex min-h-[36px] items-center justify-center gap-1 rounded-xl border border-white/[0.08] bg-transparent px-3 py-1.5 text-xs font-medium text-slate-300 hover:border-indigo-400/35 hover:bg-indigo-500/10 hover:text-indigo-100 transition-colors"
                  >
                    <span>Schedule</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </footer>
              </article>
            );
          })}
        </section>
      )}
    </div>
  );
}
