import React, { useMemo, useState } from 'react';
import { motion as Motion } from 'framer-motion';
import {
  ArrowRight,
  BarChart3,
  CalendarClock,
  Clapperboard,
  Clock,
  Film,
  Play,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { addDaysIso, getIstDateStr, shortGenreName } from '../utils/formatters';

const SLOT_ORDER = {
  morning_0900: 1,
  afternoon_1430: 2,
  evening_2000: 3,
};

const SLOT_TIME_LABELS = {
  morning_0900: '09:00 IST',
  afternoon_1430: '14:30 IST',
  evening_2000: '20:00 IST',
};

const FILTER_OPTIONS = [
  { id: 'all', label: 'All Upcoming' },
  { id: 'today', label: 'Today' },
  { id: '48h', label: 'Next 48h' },
  { id: 'week', label: 'This Week' },
];

function getSlotTimeLabel(ep) {
  if (ep.publish_time_ist && /^\d{2}:\d{2}/.test(String(ep.publish_time_ist))) {
    return `${String(ep.publish_time_ist).slice(0, 5)} IST`;
  }
  if (SLOT_TIME_LABELS[ep.slot]) return SLOT_TIME_LABELS[ep.slot];
  return ep.slot || '—';
}

function getPreviewCopy(ep) {
  return ep.hook_line || ep.problem || ep.lesson || 'No hook or premise drafted yet.';
}

export default function OverviewView({
  episodes = [],
  studioConfig = {},
  brainData = {},
  onEditEpisode,
  onRunEpisode,
  onOpenInsights,
  onOpenSchedule,
  onOpenStoryline,
  onOpenCatalogFilter,
  dispatching,
}) {
  const [filterWindow, setFilterWindow] = useState('all');
  const todayIso = getIstDateStr();
  const plus48Iso = addDaysIso(todayIso, 2);
  const plusWeekIso = addDaysIso(todayIso, 7);

  const upcomingEpisodes = useMemo(() => {
    return episodes
      .filter((ep) => String(ep.status || 'pending').toLowerCase() !== 'uploaded')
      .slice()
      .sort((a, b) => {
        const dateA = a.scheduled_date || '9999-99-99';
        const dateB = b.scheduled_date || '9999-99-99';
        if (dateA !== dateB) return dateA.localeCompare(dateB);
        const slotA = SLOT_ORDER[a.slot] || 99;
        const slotB = SLOT_ORDER[b.slot] || 99;
        if (slotA !== slotB) return slotA - slotB;
        return Number(a.episode_id || 0) - Number(b.episode_id || 0);
      });
  }, [episodes]);

  const todayCount = useMemo(
    () => upcomingEpisodes.filter((ep) => ep.scheduled_date === todayIso).length,
    [upcomingEpisodes, todayIso]
  );

  const nextUpId = upcomingEpisodes[0]?.episode_id ?? null;

  const weeklyReport = studioConfig?.weekly_report || null;
  const slotRec = studioConfig?.slot_recommendations || weeklyReport?.slot_recommendations || null;
  const brainDecisions = brainData?.insights_summary?.sunday_decisions || {};
  const sundayActions = weeklyReport?.sunday_actions || brainDecisions || {};
  const topTracks = weeklyReport?.hooks_and_tracks?.top_tracks || [];
  const topHooks = weeklyReport?.hooks_and_tracks?.top_hooks || [];
  const slotShifts = Array.isArray(sundayActions?.slots_applied?.updates)
    ? sundayActions.slots_applied.updates
    : Array.isArray(slotRec?.recommended_ist_us_windows)
      ? slotRec.recommended_ist_us_windows
      : [];
  const annotatedCount =
    sundayActions?.annotated_episode_ids?.length ?? sundayActions?.annotated_count ?? 0;
  const rewrittenCount =
    sundayActions?.rewritten_hook_ids?.length ?? sundayActions?.rewritten_hook_count ?? 0;
  const hasSundaySummary =
    Boolean(weeklyReport?.generated_at) ||
    topTracks.length > 0 ||
    topHooks.length > 0 ||
    slotShifts.length > 0 ||
    annotatedCount > 0 ||
    (sundayActions?.top_tracks?.length || 0) > 0;

  const filteredEpisodes = useMemo(() => {
    if (filterWindow === 'today') {
      return upcomingEpisodes.filter((ep) => ep.scheduled_date === todayIso);
    }
    if (filterWindow === '48h') {
      return upcomingEpisodes.filter((ep) => {
        const d = ep.scheduled_date || '';
        return d >= todayIso && d <= plus48Iso;
      });
    }
    if (filterWindow === 'week') {
      return upcomingEpisodes.filter((ep) => {
        const d = ep.scheduled_date || '';
        return d >= todayIso && d <= plusWeekIso;
      });
    }
    return upcomingEpisodes;
  }, [upcomingEpisodes, filterWindow, todayIso, plus48Iso, plusWeekIso]);

  return (
    <div className="space-y-6">
      {hasSundaySummary && (
        <section
          aria-label="Sunday analytics decisions and slot shifts"
          className="rounded-2xl border border-orange-400/25 bg-orange-950/20 px-4 py-3.5 sm:px-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded-md border border-orange-400/40 bg-orange-500/20 px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wide text-orange-100">
                Sunday Brain
              </span>
              {weeklyReport?.window_end && (
                <span className="font-mono text-[11px] text-slate-400">
                  Report {weeklyReport.window_end}
                </span>
              )}
              {annotatedCount > 0 && (
                <span className="text-slate-200">
                  Queued notes on <strong className="font-semibold text-white">{annotatedCount}</strong> pending eps
                  {rewrittenCount > 0 ? ` (${rewrittenCount} hooks upgraded)` : ''}
                </span>
              )}
            </div>

            <button
              type="button"
              onClick={onOpenInsights}
              className="text-xs font-medium text-orange-300 hover:text-orange-200 transition-colors"
            >
              View full analytics →
            </button>
          </div>

          <div className="mt-2.5 flex flex-wrap items-center gap-2 text-[11px]">
            {(topTracks[0]?.key || sundayActions?.top_tracks?.[0]) && (
              <span className="rounded-lg border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-200">
                Top Format:{' '}
                <strong className="font-semibold">
                  {shortGenreName(topTracks[0]?.key || sundayActions?.top_tracks?.[0])}
                </strong>
              </span>
            )}
            {(topHooks[0]?.key || sundayActions?.top_hooks?.[0]) && (
              <span className="rounded-lg border border-cyan-400/30 bg-cyan-500/10 px-2.5 py-1 text-cyan-200">
                Top Hook:{' '}
                <strong className="font-semibold">
                  {topHooks[0]?.key || sundayActions?.top_hooks?.[0]}
                </strong>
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
        className="rounded-2xl border border-white/[0.08] bg-[#0B1120]/85 p-4 sm:p-5 backdrop-blur-xl shadow-[0_18px_40px_-24px_rgba(2,6,23,0.95)]"
      >
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-wrap items-center gap-3">
            <div className="inline-flex items-center gap-2 rounded-xl border border-orange-400/25 bg-orange-500/10 px-3 py-1.5 text-xs">
              <span className="font-mono font-bold text-orange-300">{todayCount}</span>
              <span className="text-slate-300">Today</span>
              <span className="text-slate-600">/</span>
              <span className="font-mono font-bold text-amber-200">{upcomingEpisodes.length}</span>
              <span className="text-slate-300">Total Upcoming</span>
            </div>

            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter upcoming shorts">
              {FILTER_OPTIONS.map((opt) => {
                const active = filterWindow === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setFilterWindow(opt.id)}
                    aria-pressed={active}
                    className={`rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400 ${
                      active
                        ? 'border-orange-400/50 bg-orange-500/20 text-orange-100'
                        : 'border-white/[0.08] bg-white/[0.03] text-slate-400 hover:bg-white/[0.06] hover:text-slate-100'
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onOpenStoryline}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 py-2 text-xs font-medium text-slate-200 hover:border-orange-400/35 hover:bg-white/[0.08] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              <Clapperboard className="h-3.5 w-3.5 text-orange-300" />
              <span>Storyline Studio</span>
            </button>

            <button
              type="button"
              onClick={() => onOpenCatalogFilter?.('', '')}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 py-2 text-xs font-medium text-slate-200 hover:border-white/[0.2] hover:bg-white/[0.08] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              <Film className="h-3.5 w-3.5 text-slate-300" />
              <span>All Catalog</span>
            </button>

            <button
              type="button"
              onClick={onOpenInsights}
              className="inline-flex items-center gap-1.5 rounded-xl border border-orange-400/45 bg-orange-500/15 px-3.5 py-2 text-xs font-semibold text-orange-100 hover:border-orange-300/60 hover:bg-orange-500/25 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              <BarChart3 className="h-3.5 w-3.5 text-orange-300" />
              <span>Insights &amp; Charts →</span>
            </button>

            <button
              type="button"
              onClick={onOpenSchedule}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-orange-500 to-amber-500 px-4 py-2 text-xs font-bold text-slate-950 shadow-[0_0_24px_-8px_rgba(255,107,53,0.75)] hover:brightness-110 transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-300"
            >
              <CalendarClock className="h-3.5 w-3.5" />
              <span>Schedule &amp; Events →</span>
            </button>
          </div>
        </div>
      </section>

      {/* Upcoming Shorts Grid */}
      {filteredEpisodes.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-white/[0.12] bg-[#0B1120]/70 p-10 text-center space-y-4">
          <Sparkles className="mx-auto h-8 w-8 text-orange-300/80" />
          <div className="space-y-1">
            <h2 className="text-base font-semibold text-white">
              {upcomingEpisodes.length === 0
                ? 'All scheduled Zinker shorts are uploaded!'
                : 'No upcoming shorts match this time window.'}
            </h2>
            <p className="text-xs text-slate-400 max-w-md mx-auto">
              {upcomingEpisodes.length === 0
                ? 'Create a fresh storyline in Storyline Studio or manage slots in Schedule & Events.'
                : 'Switch to All Upcoming to view the full queue, or jump to Schedule & Events.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2.5 pt-1">
            {upcomingEpisodes.length > 0 && filterWindow !== 'all' && (
              <button
                type="button"
                onClick={() => setFilterWindow('all')}
                className="rounded-xl border border-white/[0.12] bg-white/[0.05] px-4 py-2 text-xs font-medium text-slate-200 hover:bg-white/[0.1]"
              >
                Show All Upcoming ({upcomingEpisodes.length})
              </button>
            )}
            <button
              type="button"
              onClick={onOpenStoryline}
              className="inline-flex items-center gap-1.5 rounded-xl border border-orange-400/35 bg-orange-500/15 px-4 py-2 text-xs font-semibold text-orange-200 hover:bg-orange-500/25"
            >
              <Clapperboard className="h-3.5 w-3.5" />
              <span>Storyline Studio</span>
            </button>
            <button
              type="button"
              onClick={onOpenInsights}
              className="inline-flex items-center gap-1.5 rounded-xl border border-orange-400/40 bg-orange-500/15 px-4 py-2 text-xs font-semibold text-orange-100 hover:bg-orange-500/25"
            >
              <BarChart3 className="h-3.5 w-3.5 text-orange-300" />
              <span>Insights &amp; Charts →</span>
            </button>
            <button
              type="button"
              onClick={onOpenSchedule}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-orange-500 to-amber-500 px-4 py-2 text-xs font-bold text-slate-950 hover:brightness-110"
            >
              <span>Schedule &amp; Events →</span>
            </button>
          </div>
        </div>
      ) : (
        <div className="upcoming-grid gap-6">
          {filteredEpisodes.map((ep, idx) => {
            const isToday = ep.scheduled_date === todayIso;
            const isNextUp = ep.episode_id === nextUpId;
            const epNum = String(ep.episode_id).padStart(2, '0');
            const genreLabel = shortGenreName(ep.genre);

            return (
              <Motion.article
                key={ep.episode_id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.2, delay: Math.min(idx * 0.03, 0.24) }}
                style={{ containerType: 'inline-size' }}
                className="upcoming-card group flex min-h-[290px] flex-col justify-between gap-5 rounded-2xl border border-white/[0.09] bg-[#0B1120]/88 p-6 sm:p-7 backdrop-blur-xl shadow-[0_18px_42px_-24px_rgba(2,6,23,0.95),inset_0_1px_0_0_rgba(255,255,255,0.05)] transition-colors hover:border-orange-400/35"
              >
                {/* Card Header */}
                <header className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-lg border border-orange-400/30 bg-orange-500/15 px-2.5 py-0.5 font-mono text-xs font-bold text-orange-300">
                        EP{epNum}
                      </span>
                      <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 text-[11px] font-medium text-slate-300">
                        {genreLabel}
                      </span>
                      <StatusPill status={ep.status} />
                    </div>

                    <div className="flex items-center gap-1.5">
                      {isToday && (
                        <span className="rounded-full border border-emerald-400/40 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-emerald-300">
                          TODAY
                        </span>
                      )}
                      {isNextUp && (
                        <span className="rounded-full border border-amber-400/45 bg-amber-500/20 px-2.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-amber-200">
                          NEXT UP
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center gap-2 font-mono text-xs text-slate-400">
                    <Clock className="h-3.5 w-3.5 text-orange-300/90 shrink-0" />
                    <span className="text-slate-200">{ep.scheduled_date || 'Unscheduled'}</span>
                    <span aria-hidden="true" className="text-slate-600">·</span>
                    <span className="text-orange-200/90">{getSlotTimeLabel(ep)}</span>
                  </div>
                </header>

                {/* Card Body */}
                <div className="flex-1 space-y-2.5">
                  <h2 className="text-lg sm:text-xl font-bold leading-snug tracking-tight text-white group-hover:text-orange-50 transition-colors">
                    {ep.title}
                  </h2>
                  <p className="text-sm leading-relaxed text-slate-300/90 line-clamp-3">
                    {getPreviewCopy(ep)}
                  </p>
                </div>

                {/* Card Footer */}
                <footer className="upcoming-card-footer border-t border-white/[0.08] pt-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onEditEpisode(ep)}
                      className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3.5 py-2 text-xs font-semibold text-slate-100 hover:border-white/[0.22] hover:bg-white/[0.1] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
                    >
                      <SlidersHorizontal className="h-3.5 w-3.5 text-slate-300" />
                      <span>Inspect / Edit</span>
                    </button>

                    <button
                      type="button"
                      disabled={dispatching}
                      onClick={() => onRunEpisode(ep, false)}
                      className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-orange-500 to-amber-500 px-3.5 py-2 text-xs font-bold text-slate-950 shadow-[0_0_20px_-8px_rgba(255,107,53,0.75)] hover:brightness-110 disabled:opacity-50 transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-300"
                    >
                      <Play className="h-3.5 w-3.5 fill-current" />
                      <span>Run Now</span>
                    </button>
                  </div>

                  <button
                    type="button"
                    onClick={onOpenSchedule}
                    className="inline-flex items-center justify-center gap-1 rounded-xl border border-orange-400/25 bg-orange-500/10 px-3 py-2 text-xs font-semibold text-orange-200 hover:border-orange-400/45 hover:bg-orange-500/20 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
                  >
                    <span>Schedule</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </footer>
              </Motion.article>
            );
          })}
        </div>
      )}
    </div>
  );
}
