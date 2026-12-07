import React, { useMemo, useState } from 'react';
import { motion as Motion } from 'framer-motion';
import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  ExternalLink,
  Layers,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Timer,
  TrendingUp,
} from 'lucide-react';
import StatusPill from './StatusPill';
import WeeklyVelocityChart from './WeeklyVelocityChart';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { BackgroundBeams } from './aceternity/Spotlight';
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';
import { addDaysIso, formatSlotTime, getIstDateStr, shortSeriesName } from '../utils/formatters';

const TRACK_ACCENTS = {
  devotional_stories: { spotlight: 'rgba(245, 158, 11, 0.24)', bar: 'from-amber-400 to-orange-500' },
  indian_history_wonders: { spotlight: 'rgba(244, 63, 94, 0.22)', bar: 'from-rose-400 to-amber-400' },
  animals_inventions: { spotlight: 'rgba(16, 185, 129, 0.22)', bar: 'from-emerald-400 to-teal-400' },
  science_mysteries: { spotlight: 'rgba(6, 182, 212, 0.24)', bar: 'from-cyan-400 to-sky-500' },
  space_cosmos: { spotlight: 'rgba(99, 102, 241, 0.26)', bar: 'from-indigo-400 to-violet-500' },
  magical_math: { spotlight: 'rgba(168, 85, 247, 0.24)', bar: 'from-fuchsia-400 to-purple-500' },
};

export default function OverviewView({
  episodes,
  playlistsData,
  dailyQuota = 6,
  launchStartDate = '2026-12-07',
  onEditEpisode,
  onRunEpisode,
  onSyncPlaylists,
  onOpenCatalogFilter,
  dispatching,
}) {
  const [hoveredWeek, setHoveredWeek] = useState(null);
  const todayIso = getIstDateStr();
  const plus48Iso = addDaysIso(todayIso, 2);

  const metrics = useMemo(() => {
    const counts = { uploaded: 0, scheduled: 0, generated: 0, pending: 0 };
    let uploadedToday = 0;
    const weeksMap = {};
    const seriesMap = {};

    for (const ep of episodes) {
      const st = ep.status || 'pending';
      counts[st] = (counts[st] || 0) + 1;
      if (st === 'uploaded' && ep.scheduled_date === todayIso) {
        uploadedToday += 1;
      }

      const wk = Number(ep.week || 1);
      if (!weeksMap[wk]) {
        weeksMap[wk] = {
          week: wk,
          week_label: ep.week_label || `Week ${wk}`,
          total: 0,
          uploaded: 0,
          scheduled: 0,
          generated: 0,
          pending: 0,
        };
      }
      weeksMap[wk].total += 1;
      weeksMap[wk][st] = (weeksMap[wk][st] || 0) + 1;

      const sKey = ep.series_key || ep.series || 'other';
      if (!seriesMap[sKey]) {
        seriesMap[sKey] = {
          series_key: ep.series_key,
          series: ep.series,
          total: 0,
          uploaded: 0,
          scheduled: 0,
          generated: 0,
          pending: 0,
        };
      }
      seriesMap[sKey].total += 1;
      seriesMap[sKey][st] = (seriesMap[sKey][st] || 0) + 1;
    }

    const quota = Math.max(1, Number(dailyQuota || 6));
    const runwayPool = counts.pending + counts.generated + counts.scheduled;
    const runwayDays = (runwayPool / quota).toFixed(1);
    const weeks = Object.values(weeksMap).sort((a, b) => a.week - b.week);

    return { counts, uploadedToday, runwayDays, runwayPool, weeks, seriesMap, quota };
  }, [episodes, dailyQuota, todayIso]);

  const playlists = useMemo(() => {
    const list = playlistsData && Array.isArray(playlistsData.playlists) ? playlistsData.playlists : [];
    return list.map((pl) => {
      const stats =
        metrics.seriesMap[pl.series_key] ||
        Object.values(metrics.seriesMap).find((s) => s.series === pl.series) ||
        null;
      const total = stats ? stats.total : Number(pl.episode_count || 0);
      const uploaded = stats ? stats.uploaded : Number(pl.uploaded_count || 0);
      const pending = stats ? stats.pending : Number(pl.pending_count || 0);
      const scheduled = stats ? stats.scheduled : 0;
      return { ...pl, total, uploaded, pending, scheduled };
    });
  }, [playlistsData, metrics.seriesMap]);

  const scheduleStrip = useMemo(() => {
    const windowEps = episodes
      .filter((e) => {
        const d = e.scheduled_date || '';
        return d >= todayIso && d <= plus48Iso;
      })
      .sort((a, b) => {
        if ((a.scheduled_date || '') !== (b.scheduled_date || '')) {
          return (a.scheduled_date || '').localeCompare(b.scheduled_date || '');
        }
        return String(a.slot || '').localeCompare(String(b.slot || ''));
      });
    if (windowEps.length > 0) return windowEps.slice(0, 12);
    return episodes.filter((e) => e.status !== 'uploaded').slice(0, 8);
  }, [episodes, todayIso, plus48Iso]);

  const nextEpisode = useMemo(() => {
    return (
      scheduleStrip.find((e) => e.status !== 'uploaded') ||
      episodes.find((e) => e.status !== 'uploaded') ||
      episodes[0] ||
      null
    );
  }, [scheduleStrip, episodes]);

  const completionPct = episodes.length
    ? Math.round(((metrics.counts.uploaded + metrics.counts.scheduled) / episodes.length) * 100)
    : 0;

  const kpiCards = [
    {
      label: 'Uploaded Today',
      value: metrics.uploadedToday,
      sub: `${metrics.counts.uploaded} live total · ${metrics.counts.generated} rendered`,
      icon: CheckCircle2,
      accent: 'text-emerald-400',
      spotlight: 'rgba(16, 185, 129, 0.22)',
      pill: 'LIVE',
    },
    {
      label: 'Queue Runway',
      value: `${metrics.runwayDays}d`,
      sub: `${metrics.runwayPool} queued/pending at ${metrics.quota}/day`,
      icon: Timer,
      accent: 'text-indigo-400',
      spotlight: 'rgba(99, 102, 241, 0.24)',
      pill: 'AUTOPILOT',
    },
    {
      label: 'Active Daily Tracks',
      value: `${metrics.quota}/day`,
      sub: '07:30 – 21:00 IST hybrid cadence',
      icon: TrendingUp,
      accent: 'text-sky-400',
      spotlight: 'rgba(56, 189, 248, 0.22)',
      pill: '6 SLOTS',
    },
    {
      label: 'Total Catalog',
      value: episodes.length,
      sub: `${metrics.counts.scheduled} scheduled · ${metrics.counts.pending} pending`,
      icon: Layers,
      accent: 'text-amber-400',
      spotlight: 'rgba(245, 158, 11, 0.22)',
      pill: `${completionPct}% DONE`,
    },
  ];

  return (
    <div className="space-y-6">
      {/* Aceternity Hero Command Deck */}
      <CardSpotlight
        spotlightColor="rgba(99, 102, 241, 0.24)"
        radius={420}
        className="border-indigo-400/20 bg-gradient-to-br from-[#0D1528]/95 via-[#091020]/95 to-[#0B1626]/95"
      >
        <BackgroundBeams />
        <div className="relative z-10 flex flex-col justify-between gap-6 p-5 sm:p-6 lg:flex-row lg:items-center">
          <div className="space-y-3 max-w-2xl">
            <div className="inline-flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] font-medium text-emerald-300">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                HYBRID AI ENGINE · GPT-OSS-120B + FLUX + GEMINI TTS
              </span>
              <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 font-mono text-[10px] text-slate-300">
                30-Day Runway · {episodes.length} Shorts
              </span>
            </div>

            <div>
              <h2 className="bg-gradient-to-r from-white via-slate-100 to-indigo-200 bg-clip-text text-xl font-bold tracking-tight text-transparent sm:text-2xl">
                Tiny Genius Autonomous Production Console
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-slate-300/90 sm:text-[13px]">
                Storytelling tracks (Devotional, History, Animals) render full-bleed visuals while STEM explainers
                feature our updated transparent Lady Mascot across 6 daily IST slots.
              </p>
            </div>

            {nextEpisode && (
              <div className="flex flex-wrap items-center gap-2.5 rounded-xl border border-white/[0.09] bg-[#060A14]/80 px-3 py-2 text-xs">
                <Sparkles className="h-3.5 w-3.5 text-amber-300 shrink-0" />
                <span className="font-mono text-[11px] text-slate-400">NEXT UP:</span>
                <span className="font-semibold text-slate-100 truncate max-w-[220px] sm:max-w-xs">
                  Ep {nextEpisode.episode_id} · {nextEpisode.title}
                </span>
                <span className="rounded-md bg-indigo-500/20 px-2 py-0.5 font-mono text-[10px] text-indigo-200">
                  {nextEpisode.scheduled_date} {formatSlotTime(nextEpisode.slot)}
                </span>
                <button
                  type="button"
                  onClick={() => onEditEpisode(nextEpisode)}
                  className="ml-auto inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:border-indigo-400/45 hover:bg-indigo-500/20 hover:text-white transition-all"
                >
                  <SlidersHorizontal className="h-3 w-3" />
                  <span>Inspect Next</span>
                </button>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <MovingBorderButton disabled={dispatching} onClick={onSyncPlaylists}>
                <RefreshCw className={`h-3.5 w-3.5 ${dispatching ? 'animate-spin' : ''}`} />
                <span>Sync YT Playlists</span>
              </MovingBorderButton>
              <HoverBorderGradient
                onClick={() => onOpenCatalogFilter('', '')}
                className="min-h-[36px] px-4 py-2"
              >
                <span>Explore {episodes.length}-Episode Catalog</span>
                <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
              </HoverBorderGradient>
            </div>
          </div>

          {/* Floating Lady Mascot Showcase Badge */}
          <div className="hidden sm:flex items-center gap-4 shrink-0 rounded-2xl border border-white/[0.09] bg-[#070C18]/80 px-4 py-3 backdrop-blur-xl">
            <Motion.img
              src="./mascot/content_creator.png"
              alt="Tiny Genius Lady Mascot"
              className="h-24 w-24 object-contain drop-shadow-[0_10px_22px_rgba(99,102,241,0.45)]"
              animate={{ y: [0, -5, 0] }}
              transition={{ duration: 4, repeat: Infinity, ease: 'easeInOut' }}
            />
            <div className="space-y-1 text-right">
              <div className="flex items-center justify-end gap-1.5">
                <img
                  src="./brand/tiny_genius_avatar_icon.png"
                  alt="Tiny Genius Brand"
                  className="h-5 w-5 rounded-full border border-amber-400/40 object-cover"
                />
                <span className="text-xs font-semibold text-slate-100">Lady Mascot v2</span>
              </div>
              <div className="font-mono text-[10px] text-emerald-300">8 RGBA Poses Ready</div>
              <div className="font-mono text-[10px] text-slate-400">Active on Science · Space · Math</div>
            </div>
          </div>
        </div>
      </CardSpotlight>

      {/* 4 Spotlight KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {kpiCards.map((kpi, idx) => {
          const Icon = kpi.icon;
          return (
            <Motion.div
              key={kpi.label}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.25, delay: idx * 0.04 }}
              whileHover={{ y: -2 }}
            >
              <CardSpotlight spotlightColor={kpi.spotlight} className="p-4 h-full">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                    {kpi.label}
                  </span>
                  <div className="flex items-center gap-1.5">
                    <span className="rounded bg-white/[0.05] px-1.5 py-0.5 font-mono text-[9px] text-slate-300">
                      {kpi.pill}
                    </span>
                    <Icon className={`h-4 w-4 ${kpi.accent}`} />
                  </div>
                </div>
                <div className="mt-2.5 font-mono text-2xl font-bold tracking-tight text-white">
                  {kpi.value}
                </div>
                <div className="mt-1 text-xs text-slate-400">{kpi.sub}</div>
              </CardSpotlight>
            </Motion.div>
          );
        })}
      </div>

      {/* Bento Telemetry Chart + Interactive Timeline */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.16)" className="p-5 xl:col-span-7">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Weekly Velocity &amp; Queue Runway
              </h2>
              <p className="text-xs text-slate-400">
                Launch start {launchStartDate} · {episodes.length} episodes across {metrics.weeks.length || 5} weeks · Click any week to drill down
              </p>
            </div>
            <span className="rounded-full border border-indigo-400/25 bg-indigo-500/10 px-3 py-1 font-mono text-[11px] text-indigo-200">
              {metrics.counts.uploaded}/{episodes.length} shipped ({completionPct}%)
            </span>
          </div>

          <WeeklyVelocityChart
            weeks={metrics.weeks}
            hoveredWeek={hoveredWeek}
            onHoverWeek={setHoveredWeek}
            onSelectWeek={(wk) => onOpenCatalogFilter('', wk)}
          />

          <div className="mt-4 grid grid-cols-2 gap-2.5 border-t border-white/[0.07] pt-3.5 sm:grid-cols-3 lg:grid-cols-5">
            {metrics.weeks.map((w) => {
              const pct = w.total ? Math.round(((w.uploaded + w.scheduled) / w.total) * 100) : 0;
              const isHighlighted = Number(hoveredWeek) === Number(w.week);
              return (
                <button
                  key={w.week}
                  type="button"
                  onMouseEnter={() => setHoveredWeek(w.week)}
                  onMouseLeave={() => setHoveredWeek(null)}
                  onClick={() => onOpenCatalogFilter('', w.week)}
                  className={`group/wk text-left rounded-xl border px-3 py-2.5 transition-all duration-200 active:scale-[0.98] ${
                    isHighlighted
                      ? 'border-indigo-400/50 bg-indigo-500/15 shadow-[0_0_20px_-6px_rgba(99,102,241,0.5)]'
                      : 'border-white/[0.07] bg-[#060A14]/80 hover:border-indigo-400/35 hover:bg-[#0B1224]'
                  }`}
                >
                  <div className="flex items-center justify-between font-mono text-[11px]">
                    <span className="font-semibold text-slate-200">Week {w.week}</span>
                    <span className="text-emerald-300">{pct}%</span>
                  </div>
                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-indigo-400 to-emerald-400 transition-all duration-500"
                      style={{ width: `${Math.min(100, pct)}%` }}
                    />
                  </div>
                  <div className="mt-1.5 flex items-center justify-between font-mono text-[10px] text-slate-400">
                    <span>{w.uploaded + w.scheduled}/{w.total} eps</span>
                    <span className="text-indigo-300 opacity-0 group-hover/wk:opacity-100 transition-opacity">
                      View →
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        </CardSpotlight>

        <CardSpotlight spotlightColor="rgba(56, 189, 248, 0.16)" className="p-5 xl:col-span-5 flex flex-col">
          <div className="mb-4 flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Today &amp; Next 48h Publication Timeline
              </h2>
              <p className="text-xs text-slate-400">
                IST Window: {todayIso} → {plus48Iso}
              </p>
            </div>
            <CalendarClock className="h-4 w-4 text-sky-400 shrink-0" />
          </div>

          <div className="relative flex-1 space-y-2.5 overflow-y-auto max-h-[380px] pr-1 pl-3 before:absolute before:left-[7px] before:top-2 before:bottom-2 before:w-px before:bg-gradient-to-b before:from-indigo-500/60 before:via-slate-700 before:to-transparent">
            {scheduleStrip.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-400/20 p-6 text-center text-xs text-slate-400">
                No upcoming slots in window. Replenish playlists or inspect Catalog.
              </div>
            ) : (
              scheduleStrip.map((ep) => {
                const isToday = ep.scheduled_date === todayIso;
                return (
                  <div
                    key={ep.episode_id}
                    className="group/item relative flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 rounded-xl bg-[#0A1122]/90 border border-white/[0.07] px-3 py-2.5 hover:border-indigo-400/35 hover:bg-[#0D162B] transition-all"
                  >
                    <span
                      className={`absolute -left-[12px] top-4 sm:top-1/2 sm:-translate-y-1/2 h-2.5 w-2.5 rounded-full border-2 border-[#0B1120] ${
                        ep.status === 'uploaded'
                          ? 'bg-emerald-400'
                          : isToday
                          ? 'bg-indigo-400 shadow-[0_0_10px_rgba(99,102,241,0.9)]'
                          : 'bg-slate-600'
                      }`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        {isToday && (
                          <span className="rounded bg-indigo-500/25 border border-indigo-400/35 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-indigo-200">
                            TODAY
                          </span>
                        )}
                        <span className="font-mono text-[11px] text-slate-400">
                          Ep {ep.episode_id} · {ep.scheduled_date} · {formatSlotTime(ep.slot)}
                        </span>
                      </div>
                      <div className="mt-0.5 truncate text-xs font-medium text-slate-100">
                        {ep.title}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                      <StatusPill status={ep.status} />
                      <button
                        type="button"
                        onClick={() => onEditEpisode(ep)}
                        className="inline-flex min-h-[32px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:border-white/[0.22] hover:bg-white/[0.12] hover:text-white active:scale-[0.97] transition-all"
                      >
                        <SlidersHorizontal className="h-3 w-3" />
                        <span>Inspect</span>
                      </button>
                      <button
                        type="button"
                        disabled={dispatching}
                        onClick={() => onRunEpisode(ep, false)}
                        className="inline-flex min-h-[32px] items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/20 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:border-indigo-400/60 hover:bg-indigo-500/35 hover:text-white active:scale-[0.97] disabled:opacity-50 disabled:cursor-not-allowed transition-all"
                      >
                        <Play className="h-3 w-3" />
                        <span>Run</span>
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </CardSpotlight>
      </div>

      {/* 6 Active Series Tracks Bento Grid */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white">
              6 Active Series Tracks &amp; YouTube Playlists
            </h2>
            <p className="text-xs text-slate-400">
              Open any track&apos;s filtered episode queue or jump directly to the live YouTube playlist
            </p>
          </div>
          <HoverBorderGradient
            disabled={dispatching}
            onClick={onSyncPlaylists}
            className="min-h-[36px] px-4 py-2"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${dispatching ? 'animate-spin' : ''}`} />
            <span>Sync YT Playlists</span>
          </HoverBorderGradient>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {playlists.map((pl) => {
            const accent = TRACK_ACCENTS[pl.series_key] || {
              spotlight: 'rgba(99, 102, 241, 0.22)',
              bar: 'from-indigo-400 to-cyan-400',
            };
            const modeLabel = pl.use_mascot
              ? 'Lady Mascot ON'
              : pl.visual_mode === 'hybrid_story_explainer'
              ? 'Hybrid Storybook'
              : 'Storybook AI';
            const modeStyle = pl.use_mascot
              ? 'bg-emerald-500/10 text-emerald-200 border-emerald-400/30'
              : 'bg-amber-500/10 text-amber-200 border-amber-400/25';
            const lowQueue = pl.pending < 4;
            const trackPct = pl.total ? Math.round(((pl.uploaded + pl.scheduled) / pl.total) * 100) : 0;

            return (
              <CardSpotlight
                key={pl.key || pl.series_key}
                spotlightColor={accent.spotlight}
                className="p-4 flex flex-col justify-between gap-3 hover:-translate-y-0.5 transition-transform duration-200"
              >
                <div className="space-y-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="rounded-lg bg-white/[0.06] border border-white/[0.1] px-2.5 py-0.5 font-mono text-[11px] font-semibold text-slate-100">
                      {pl.publish_time_ist || '07:30'} IST
                    </span>
                    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[10px] ${modeStyle}`}>
                      {pl.use_mascot && (
                        <img src="./mascot/explaining.png" alt="" className="h-3.5 w-3.5 object-contain" />
                      )}
                      {modeLabel}
                    </span>
                  </div>

                  <div>
                    <h3 className="text-sm font-semibold text-white leading-snug">
                      {shortSeriesName(pl.series || pl.playlist_name)}
                    </h3>
                    <p className="mt-1 line-clamp-2 text-xs text-slate-400">
                      {pl.description}
                    </p>
                  </div>
                </div>

                <div className="space-y-3 border-t border-white/[0.07] pt-3">
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between font-mono text-[11px] text-slate-300">
                      <span>{pl.total} episodes</span>
                      <span>
                        <span className="text-emerald-300">{pl.uploaded} up</span>
                        {' · '}
                        <span className={lowQueue ? 'text-rose-300' : 'text-slate-300'}>
                          {pl.pending} pending
                        </span>
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800/90">
                      <div
                        className={`h-full rounded-full bg-gradient-to-r ${accent.bar}`}
                        style={{ width: `${Math.max(4, Math.min(100, trackPct))}%` }}
                      />
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => onOpenCatalogFilter(pl.series, '')}
                      className="group/btn inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-indigo-400/25 bg-indigo-500/10 px-3 py-1.5 text-xs font-medium text-indigo-200 hover:border-indigo-400/50 hover:bg-indigo-500/20 hover:text-white active:scale-[0.98] transition-all"
                    >
                      <span>Filter Catalog</span>
                      <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover/btn:translate-x-0.5" />
                    </button>
                    {pl.youtube_playlist_url ? (
                      <a
                        href={pl.youtube_playlist_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-1.5 font-mono text-[11px] font-medium text-slate-200 hover:border-rose-400/45 hover:bg-rose-500/10 hover:text-white transition-all"
                      >
                        <span>YT Playlist</span>
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    ) : (
                      <span className="font-mono text-[11px] text-slate-500">Not synced</span>
                    )}
                  </div>
                </div>
              </CardSpotlight>
            );
          })}
        </div>
      </section>
    </div>
  );
}
