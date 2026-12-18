import { PipelineDonutChart, PlatformBarChart, SeriesComparisonChart } from './InsightCharts';
import { PIPELINE_STATUS_META } from './pipelineStatus';
import React, { useMemo, useState } from 'react';
import {
  ArrowRight,
  BarChart2,
  BarChart3,
  BookOpenCheck,
  CalendarClock,
  CheckCircle2,
  ExternalLink,
  Film,
  Flame,
  Heart,
  Layers,
  MessageCircle,
  PieChart,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Timer,
  TrendingUp,
} from 'lucide-react';
import WeeklyVelocityChart from './WeeklyVelocityChart';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';
import { buildInsightsDashboardModel } from '../utils/analyticsInsights';
import { getIstDateStr, safeHttpUrl, shortSeriesName } from '../utils/formatters';

const TRACK_ACCENTS = {
  devotional_stories: { spotlight: 'rgba(245, 158, 11, 0.24)', bar: 'from-amber-400 to-orange-500' },
  indian_history_wonders: { spotlight: 'rgba(244, 63, 94, 0.22)', bar: 'from-rose-400 to-amber-400' },
  animals_inventions: { spotlight: 'rgba(16, 185, 129, 0.22)', bar: 'from-emerald-400 to-teal-400' },
  science_mysteries: { spotlight: 'rgba(6, 182, 212, 0.24)', bar: 'from-cyan-400 to-sky-500' },
  space_cosmos: { spotlight: 'rgba(99, 102, 241, 0.26)', bar: 'from-indigo-400 to-violet-500' },
  magical_math: { spotlight: 'rgba(168, 85, 247, 0.24)', bar: 'from-fuchsia-400 to-purple-500' },
};

function formatHookLabel(key) {
  if (!key) return '—';
  return String(key)
    .split('_')
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

export default function InsightsView({
  episodes = [],
  playlistsData,
  analytics = [],
  insightsHistory = null,
  dailyQuota = 6,
  onEditEpisode,
  onSyncPlaylists,
  onOpenCatalogFilter,
  onOpenCompanionCards,
  onOpenOrchestrator,
  dispatching = false,
}) {
  const [hoveredWeek, setHoveredWeek] = useState(null);
  const todayIso = getIstDateStr();

  const metrics = useMemo(() => {
    const counts = { uploaded: 0, scheduled: 0, generated: 0, pending: 0 };
    let uploadedToday = 0;
    let storytellingCount = 0;
    let storytellingShipped = 0;
    let mascotCount = 0;
    let mascotShipped = 0;
    const weeksMap = {};
    const seriesMap = {};

    for (const ep of Array.isArray(episodes) ? episodes : []) {
      const st = ep.status || 'pending';
      counts[st] = (counts[st] || 0) + 1;
      if (st === 'uploaded' && ep.scheduled_date === todayIso) {
        uploadedToday += 1;
      }

      const isShipped = st === 'uploaded' || st === 'scheduled';
      if (ep.use_mascot) {
        mascotCount += 1;
        if (isShipped) mascotShipped += 1;
      } else {
        storytellingCount += 1;
        if (isShipped) storytellingShipped += 1;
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

    return {
      counts,
      uploadedToday,
      runwayDays,
      runwayPool,
      weeks,
      seriesMap,
      quota,
      storytellingCount,
      storytellingShipped,
      mascotCount,
      mascotShipped,
    };
  }, [episodes, dailyQuota, todayIso]);

  const ytRows = insightsHistory?.youtube?.videos || [];
  const perfModel = useMemo(
    () => buildInsightsDashboardModel(analytics, insightsHistory, episodes),
    [analytics, insightsHistory, episodes]
  );

  const playlists = useMemo(() => {
    const list =
      playlistsData && Array.isArray(playlistsData.playlists) ? playlistsData.playlists : [];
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

  const totalEpisodes = episodes.length;
  const completionPct = totalEpisodes
    ? Math.round(((metrics.counts.uploaded + metrics.counts.scheduled) / totalEpisodes) * 100)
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
      value: totalEpisodes,
      sub: `${metrics.counts.scheduled} scheduled · ${metrics.counts.pending} pending`,
      icon: Layers,
      accent: 'text-amber-400',
      spotlight: 'rgba(245, 158, 11, 0.22)',
      pill: `${completionPct}% DONE`,
    },
  ];

  const storytellingPct = totalEpisodes
    ? Math.round((metrics.storytellingCount / totalEpisodes) * 100)
    : 50;
  const mascotPct = Math.max(0, 100 - storytellingPct);

  return (
    <div className="space-y-6">
      {/* Top Insights Banner */}
      <section
        aria-label="Insights summary and quick actions"
        className="studio-surface rounded-2xl p-5 sm:p-6 flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between"
      >
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] font-medium text-emerald-200">
              <BarChart3 className="h-3 w-3" />
              CHANNEL TELEMETRY &amp; ANALYTICS
            </span>
            {perfModel.updatedAt && (
              <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 font-mono text-[10px] text-slate-300">
                Snapshot: {String(perfModel.updatedAt).slice(0, 16).replace('T', ' ')}
              </span>
            )}
          </div>
          <h2 className="text-lg font-bold tracking-tight text-white sm:text-xl">
            Tiny Genius Production Velocity &amp; Platform Performance
          </h2>
          <p className="text-xs leading-relaxed text-slate-400">
            Track daily 6x/day queue runway, pipeline health, YouTube/Instagram/Facebook reach, series performance, and playlist readiness.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          {onSyncPlaylists && (
            <MovingBorderButton disabled={dispatching} onClick={onSyncPlaylists}>
              <RefreshCw className={`h-3.5 w-3.5 ${dispatching ? 'animate-spin' : ''}`} />
              <span>Sync YT Playlists</span>
            </MovingBorderButton>
          )}
          {onOpenCompanionCards && (
            <HoverBorderGradient
              onClick={() => onOpenCompanionCards(metrics.weeks[0]?.week || 1)}
              className="min-h-[38px] px-4 py-2 border-emerald-400/30 text-emerald-100"
            >
              <BookOpenCheck className="h-3.5 w-3.5 text-emerald-300" />
              <span>Weekly Companion Cards</span>
            </HoverBorderGradient>
          )}
          {onOpenOrchestrator && (
            <button
              type="button"
              onClick={onOpenOrchestrator}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:bg-indigo-500/15 hover:text-white transition-colors"
            >
              <CalendarClock className="h-3.5 w-3.5 text-indigo-300" />
              <span>Schedule &amp; Events</span>
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </section>

      {/* a) 4 KPI Summary Cards */}
      <section aria-label="Key performance indicators" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {kpiCards.map((kpi) => {
          const Icon = kpi.icon;
          return (
            <CardSpotlight
              key={kpi.label}
              spotlightColor={kpi.spotlight}
              className="p-5 sm:p-6"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="space-y-1.5">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[11px] uppercase tracking-wider text-slate-400">
                      {kpi.label}
                    </span>
                    <span className="rounded-md border border-white/[0.1] bg-white/[0.05] px-1.5 py-0.5 font-mono text-[9px] font-semibold text-slate-300">
                      {kpi.pill}
                    </span>
                  </div>
                  <div className="font-mono text-2xl font-bold tracking-tight text-white tabular-nums sm:text-3xl">
                    {kpi.value}
                  </div>
                </div>
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/[0.1] bg-[#060A14]/85">
                  <Icon className={`h-5 w-5 ${kpi.accent}`} />
                </div>
              </div>
              <p className="mt-3 text-xs text-slate-400">{kpi.sub}</p>
            </CardSpotlight>
          );
        })}
      </section>

      {/* b) Weekly Production Velocity & Queue Runway */}
      <section aria-label="Weekly production velocity">
        <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.2)" className="p-5 sm:p-6 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-white">
                Weekly Production Velocity &amp; Queue Runway
              </h2>
              <p className="text-xs text-slate-400">
                Interactive stacked volume &amp; completion spline across Weeks 1–{metrics.weeks.length || 5}. Click any week to filter Catalog.
              </p>
            </div>
            <span className="rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-1 font-mono text-[11px] font-semibold text-indigo-200 tabular-nums">
              {metrics.counts.uploaded}/{totalEpisodes} shipped ({completionPct}%)
            </span>
          </div>

          <WeeklyVelocityChart
            weeks={metrics.weeks}
            hoveredWeek={hoveredWeek}
            onHoverWeek={setHoveredWeek}
            onSelectWeek={(wk) => onOpenCatalogFilter?.('', wk)}
          />

          <div className="grid grid-cols-2 gap-3 border-t border-white/[0.08] pt-4 sm:grid-cols-3 lg:grid-cols-5">
            {metrics.weeks.map((w) => {
              const pct = w.total ? Math.round(((w.uploaded + w.scheduled) / w.total) * 100) : 0;
              const isHighlighted = Number(hoveredWeek) === Number(w.week);
              return (
                <button
                  key={w.week}
                  type="button"
                  onMouseEnter={() => setHoveredWeek(w.week)}
                  onMouseLeave={() => setHoveredWeek(null)}
                  onFocus={() => setHoveredWeek(w.week)}
                  onBlur={() => setHoveredWeek(null)}
                  onClick={() => onOpenCatalogFilter?.('', w.week)}
                  className={`group/wk rounded-xl border px-3.5 py-3 text-left transition-colors ${
                    isHighlighted
                      ? 'border-indigo-400/55 bg-indigo-500/15 shadow-[0_0_20px_-6px_rgba(99,102,241,0.5)]'
                      : 'border-white/[0.08] bg-[#060A14]/80 hover:border-indigo-400/35 hover:bg-[#0B1224]'
                  }`}
                >
                  <div className="flex items-center justify-between font-mono text-xs">
                    <span className="font-semibold text-slate-100">Week {w.week}</span>
                    <span className="text-emerald-300 tabular-nums">{pct}%</span>
                  </div>
                  <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-indigo-400 to-emerald-400"
                      style={{ width: `${Math.min(100, pct)}%` }}
                    />
                  </div>
                  <div className="mt-2 flex items-center justify-between font-mono text-[10px] text-slate-400 tabular-nums">
                    <span>
                      {w.uploaded + w.scheduled}/{w.total} eps
                    </span>
                    <span className="text-indigo-300 opacity-75 group-hover/wk:opacity-100">
                      Filter →
                    </span>
                  </div>
                </button>
              );
            })}
          </div>
        </CardSpotlight>
      </section>

      {/* c) Video & Pipeline Status Visualization */}
      <section aria-label="Pipeline status and track split" className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <CardSpotlight spotlightColor="rgba(56, 189, 248, 0.18)" className="p-5 sm:p-6 lg:col-span-7 space-y-5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-white">Video &amp; Pipeline Status Breakdown</h2>
              <p className="text-xs text-slate-400">
                Hover or focus any ring slice to inspect stage counts across all {totalEpisodes} episodes
              </p>
            </div>
            <PieChart className="h-4 w-4 text-sky-400 shrink-0" />
          </div>

          <PipelineDonutChart counts={metrics.counts} total={totalEpisodes} />

          {/* Proportional Stacked Bar */}
          <div className="space-y-2 border-t border-white/[0.08] pt-4">
            <div className="flex items-center justify-between font-mono text-[11px] text-slate-400">
              <span>Proportional Pipeline Bar</span>
              <span>{totalEpisodes} total episodes</span>
            </div>
            <div
              className="flex h-3 w-full overflow-hidden rounded-full bg-slate-800/90"
              role="img"
              aria-label={`Pipeline bar: ${metrics.counts.uploaded} uploaded, ${metrics.counts.scheduled} scheduled, ${metrics.counts.generated} generated, ${metrics.counts.pending} pending`}
            >
              {PIPELINE_STATUS_META.map((meta) => {
                const count = metrics.counts[meta.key] || 0;
                const widthPct = totalEpisodes ? (count / totalEpisodes) * 100 : 0;
                if (widthPct <= 0) return null;
                return (
                  <div
                    key={meta.key}
                    className={`${meta.barClass} h-full border-r border-[#060A14]/70 last:border-r-0`}
                    style={{ width: `${widthPct}%` }}
                    title={`${meta.label}: ${count}`}
                  />
                );
              })}
            </div>
          </div>
        </CardSpotlight>

        <CardSpotlight spotlightColor="rgba(16, 185, 129, 0.18)" className="p-5 sm:p-6 lg:col-span-5">
          <div className="flex h-full flex-col justify-between gap-5">
            <div className="flex items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-white">
                  Storytelling vs Mascot Explainer Split
                </h2>
                <p className="text-xs text-slate-400">
                  Full-bleed AI art (Series 1–3) vs Lady Mascot STEM diagrams (Series 4–6)
                </p>
              </div>
              <Sparkles className="h-4 w-4 text-emerald-400 shrink-0" />
            </div>

            <div className="space-y-4">
              <div className="space-y-2">
                <div className="flex items-center justify-between font-mono text-xs">
                  <span className="text-amber-300">Storytelling ({storytellingPct}%)</span>
                  <span className="text-emerald-300">Mascot Explainers ({mascotPct}%)</span>
                </div>
                <div
                  className="flex h-3.5 w-full overflow-hidden rounded-full bg-slate-800"
                  role="img"
                  aria-label={`Track split: ${metrics.storytellingCount} storytelling episodes (${storytellingPct}%), ${metrics.mascotCount} mascot explainer episodes (${mascotPct}%)`}
                >
                  <div
                    className="h-full bg-gradient-to-r from-amber-400 to-rose-400"
                    style={{ width: `${storytellingPct}%` }}
                  />
                  <div
                    className="h-full bg-gradient-to-r from-cyan-400 to-emerald-400"
                    style={{ width: `${mascotPct}%` }}
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">
                <div className="rounded-xl border border-amber-400/25 bg-[#060A14]/80 p-3.5 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-amber-200">Storytelling AI</span>
                    <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-200">
                      Mascot OFF
                    </span>
                  </div>
                  <div className="font-mono text-xl font-bold text-white tabular-nums">
                    {metrics.storytellingCount} eps
                  </div>
                  <p className="text-[11px] text-slate-400">
                    {metrics.storytellingShipped} shipped · Series 1–3
                  </p>
                </div>

                <div className="rounded-xl border border-emerald-400/25 bg-[#060A14]/80 p-3.5 space-y-1.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-emerald-200">STEM Explainers</span>
                    <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 font-mono text-[10px] text-emerald-200">
                      <img src="./mascot/explaining.png" alt="" className="h-3 w-3 object-contain" />
                      ON
                    </span>
                  </div>
                  <div className="font-mono text-xl font-bold text-white tabular-nums">
                    {metrics.mascotCount} eps
                  </div>
                  <p className="text-[11px] text-slate-400">
                    {metrics.mascotShipped} shipped · Series 4–6
                  </p>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between border-t border-white/[0.08] pt-3 text-xs text-slate-400">
              <span>All 6 tracks run daily 07:30–21:00 IST</span>
              <button
                type="button"
                onClick={() => onOpenCatalogFilter?.('', '')}
                className="inline-flex items-center gap-1 font-medium text-indigo-300 hover:text-indigo-200"
              >
                <span>Open Catalog</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </CardSpotlight>
      </section>

      {/* d) Live Platform & Video Performance Charts */}
      <section aria-label="Live platform and video performance" className="space-y-6">
        <CardSpotlight spotlightColor="rgba(16, 185, 129, 0.18)" className="p-5 sm:p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <BarChart2 className="h-5 w-5 text-emerald-400" />
              <div>
                <h2 className="text-base font-semibold text-white">
                  Live Platform &amp; Video Performance
                </h2>
                <p className="text-xs text-slate-400">
                  Aggregated across <code className="font-mono text-slate-300">episode_analytics</code> &amp;{' '}
                  <code className="font-mono text-slate-300">insights_history.json</code>
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {perfModel.topPerformingTrack && (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-1 font-mono text-[11px] text-indigo-200">
                  <Flame className="h-3.5 w-3.5 text-amber-300" />
                  Top Track: {formatHookLabel(perfModel.topPerformingTrack)}
                </span>
              )}
              {perfModel.topPerformingHook && (
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/15 px-3 py-1 font-mono text-[11px] text-emerald-200">
                  Top Hook: {formatHookLabel(perfModel.topPerformingHook)}
                </span>
              )}
            </div>
          </div>

          {/* Analytics Metric Summary Strip */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-white/[0.08] bg-[#060A14]/85 p-3.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Total Views</div>
              <div className="mt-1 font-mono text-xl font-bold text-white tabular-nums">
                {perfModel.totalViews.toLocaleString()}
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-[#060A14]/85 p-3.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Likes &amp; Rate</div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="font-mono text-xl font-bold text-rose-300">
                  {perfModel.totalLikes.toLocaleString()}
                </span>
                <span className="font-mono text-xs text-slate-400">{perfModel.likeRatePct}%</span>
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-[#060A14]/85 p-3.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Comments</div>
              <div className="mt-1 font-mono text-xl font-bold text-sky-300 tabular-nums">
                {perfModel.totalComments.toLocaleString()}
              </div>
            </div>
            <div className="rounded-xl border border-white/[0.08] bg-[#060A14]/85 p-3.5">
              <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">Avg Retention</div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="font-mono text-xl font-bold text-emerald-300">
                  {perfModel.avgRetentionPct != null ? `${perfModel.avgRetentionPct}%` : '—'}
                </span>
                {perfModel.avgRetentionPct != null && perfModel.avgRetentionPct >= 100 && (
                  <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 font-mono text-[10px] text-emerald-200">
                    LOOP+
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* Interactive SVG Charts Grid: Platform Comparison + 6 Series Comparison */}
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
            <PlatformBarChart platformRows={perfModel.platformRows} />
            <SeriesComparisonChart
              seriesTracks={perfModel.seriesTracks}
              onSelectSeries={(series) => onOpenCatalogFilter?.(series, '')}
            />
          </div>

          {/* Hook Framework Performance Strip (when available from insightsHistory) */}
          {perfModel.hookPerformance.length > 0 && (
            <div className="space-y-3 border-t border-white/[0.08] pt-4">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300 font-mono">
                  Hook Framework Performance
                </h3>
                <span className="font-mono text-[11px] text-slate-400">
                  Views &amp; avg engagement score by hook archetype
                </span>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
                {perfModel.hookPerformance.map((hook) => {
                  const maxHookViews = Math.max(1, perfModel.hookPerformance[0]?.views || 1);
                  const wPct = Math.max(8, Math.round((hook.views / maxHookViews) * 100));
                  return (
                    <div
                      key={hook.key}
                      className="rounded-xl border border-white/[0.08] bg-[#060A14]/80 p-3.5 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-white">{hook.label}</span>
                        <span className="font-mono text-[10px] text-indigo-300 tabular-nums">
                          {hook.videos} vids
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                        <div
                          className="h-full rounded-full bg-gradient-to-r from-amber-400 via-emerald-400 to-sky-400"
                          style={{ width: `${wPct}%` }}
                        />
                      </div>
                      <div className="flex items-center justify-between font-mono text-[11px] text-slate-400 tabular-nums">
                        <span className="text-white">{hook.views.toLocaleString()} views</span>
                        <span>{hook.likes} likes</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Top Performing Videos Leaderboard Table */}
          <div className="space-y-3 border-t border-white/[0.08] pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-white">Top Performing Videos Leaderboard</h3>
                <p className="text-xs text-slate-400">
                  Ranked by cross-platform views with quick Episode Inspector &amp; live watch links
                </p>
              </div>
              <span className="font-mono text-[11px] text-slate-400">
                {perfModel.topEpisodes.length} tracked videos · YouTube matched {ytRows.filter(row => row.episode_id != null).length}/{ytRows.length} · Retention available {ytRows.filter(row => row.avg_view_percentage != null).length}/{ytRows.length}
              </span>
            </div>

            {perfModel.topEpisodes.length === 0 ? (
              <div className="rounded-xl border border-dashed border-white/[0.12] bg-[#060A14]/55 p-6 text-center text-xs text-slate-400">
                No per-episode analytics rows synced yet. Run{' '}
                <code className="font-mono text-emerald-300">
                  python -m tinygenius.uploaders.analytics_collector
                </code>{' '}
                to stream live YouTube &amp; Meta video stats.
              </div>
            ) : (
              <div className="overflow-x-auto overscroll-contain rounded-xl border border-white/[0.08] bg-[#060A14]/75">
                <table className="w-full border-collapse text-left text-xs">
                  <caption className="sr-only">
                    Top performing Tiny Genius videos ranked by views with likes, comments, retention, and watch links
                  </caption>
                  <thead>
                    <tr className="border-b border-white/[0.08] bg-[#070B15] font-mono text-[10px] uppercase tracking-wider text-slate-400">
                      <th scope="col" className="px-4 py-3">Rank</th>
                      <th scope="col" className="px-4 py-3">Episode</th>
                      <th scope="col" className="px-4 py-3">Platforms</th>
                      <th scope="col" className="px-4 py-3 text-right">Views</th>
                      <th scope="col" className="px-4 py-3 text-right">Likes</th>
                      <th scope="col" className="px-4 py-3 text-right">Comments</th>
                      <th scope="col" className="px-4 py-3 text-right">Retention</th>
                      <th scope="col" className="px-4 py-3 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.06]">
                    {perfModel.topEpisodes.slice(0, 10).map((item, idx) => {
                      const ep = item.episode;
                      const ytUrl = safeHttpUrl(
                        ep?.youtube_url ||
                          item.platforms.find((p) => p.platform === 'youtube')?.url ||
                          null
                      );
                      const igUrl = safeHttpUrl(
                        ep?.instagram_url ||
                          item.platforms.find((p) => p.platform === 'instagram')?.url ||
                          null
                      );
                      const fbUrl = safeHttpUrl(
                        ep?.facebook_url ||
                          item.platforms.find((p) => p.platform === 'facebook')?.url ||
                          null
                      );
                      const watchUrl = safeHttpUrl(ep?.storage_video_url);

                      return (
                        <tr
                          key={item.episode_id}
                          className="hover:bg-indigo-500/[0.06] transition-colors"
                        >
                          <td className="px-4 py-3 font-mono text-slate-400 tabular-nums whitespace-nowrap">
                            #{idx + 1} · Ep {item.episode_id}
                          </td>
                          <td className="px-4 py-3 max-w-sm">
                            <div className="font-medium text-slate-100 truncate">{item.title}</div>
                            <div className="mt-0.5 text-[11px] text-slate-400">
                              {shortSeriesName(item.series)}
                            </div>
                          </td>
                          <td className="px-4 py-3 whitespace-nowrap">
                            <div className="flex items-center gap-1.5 font-mono text-[10px]">
                              {ytUrl && (
                                <a
                                  href={ytUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 rounded-md border border-rose-400/35 bg-rose-500/15 px-2 py-0.5 text-rose-200 hover:bg-rose-500/25"
                                >
                                  <span>YT</span>
                                  <ExternalLink className="h-2.5 w-2.5" />
                                </a>
                              )}
                              {igUrl && (
                                <a
                                  href={igUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 rounded-md border border-fuchsia-400/35 bg-fuchsia-500/15 px-2 py-0.5 text-fuchsia-200 hover:bg-fuchsia-500/25"
                                >
                                  <span>IG</span>
                                  <ExternalLink className="h-2.5 w-2.5" />
                                </a>
                              )}
                              {fbUrl && (
                                <a
                                  href={fbUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex items-center gap-1 rounded-md border border-sky-400/35 bg-sky-500/15 px-2 py-0.5 text-sky-200 hover:bg-sky-500/25"
                                >
                                  <span>FB</span>
                                  <ExternalLink className="h-2.5 w-2.5" />
                                </a>
                              )}
                              {!ytUrl && !igUrl && !fbUrl && (
                                <span className="text-slate-500">
                                  {item.platforms.map((p) => p.platform.toUpperCase()).join(', ') || '—'}
                                </span>
                              )}
                            </div>
                          </td>
                          <td className="px-4 py-3 text-right font-mono font-semibold text-white tabular-nums whitespace-nowrap">
                            {item.views.toLocaleString()}
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-rose-300 tabular-nums whitespace-nowrap">
                            <span className="inline-flex items-center justify-end gap-1">
                              <Heart className="h-3 w-3" />
                              {item.likes.toLocaleString()}
                            </span>
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-sky-300 tabular-nums whitespace-nowrap">
                            <span className="inline-flex items-center justify-end gap-1">
                              <MessageCircle className="h-3 w-3" />
                              {item.comments.toLocaleString()}
                            </span>
                          </td>
                          <td className="px-4 py-3 text-right font-mono tabular-nums whitespace-nowrap">
                            {item.avgRetention != null ? (
                              <span
                                className={`rounded-md px-2 py-0.5 text-[10px] font-semibold ${
                                  item.avgRetention >= 100
                                    ? 'bg-emerald-500/20 text-emerald-200'
                                    : 'bg-indigo-500/20 text-indigo-200'
                                }`}
                              >
                                {item.avgRetention}%
                              </span>
                            ) : (
                              <span className="text-slate-500">—</span>
                            )}
                          </td>
                          <td className="px-4 py-3 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1.5">
                              {ep && onEditEpisode && (
                                <button
                                  type="button"
                                  onClick={() => onEditEpisode(ep)}
                                  className="inline-flex min-h-[30px] items-center gap-1.5 rounded-lg border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:border-indigo-400/45 hover:bg-indigo-500/20 hover:text-white transition-colors"
                                >
                                  <SlidersHorizontal className="h-3 w-3" />
                                  <span>Inspect</span>
                                </button>
                              )}
                              {watchUrl && (
                                <a
                                  href={watchUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-indigo-400/30 bg-indigo-500/15 px-2.5 py-1 font-mono text-[10px] text-indigo-200 hover:bg-indigo-500/25"
                                >
                                  <Film className="h-3 w-3" />
                                  <span>Watch</span>
                                </a>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </CardSpotlight>
      </section>

      {/* e) Playlist Tracks Grid */}
      <section aria-label="6 series playlists" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white">6 Series Playlist Tracks</h2>
            <p className="text-xs text-slate-400">
              Daily IST broadcast slots, visual mode alignment, and YouTube playlist completion progress
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {onSyncPlaylists && (
              <button
                type="button"
                disabled={dispatching}
                onClick={onSyncPlaylists}
                className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/15 px-3.5 py-1.5 text-xs font-medium text-indigo-100 hover:bg-indigo-500/25 disabled:opacity-50 transition-colors"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${dispatching ? 'animate-spin' : ''}`} />
                <span>Sync YT Playlists</span>
              </button>
            )}
            {onOpenCompanionCards && (
              <button
                type="button"
                onClick={() => onOpenCompanionCards(metrics.weeks[0]?.week || 1)}
                className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-emerald-400/30 bg-emerald-500/10 px-3.5 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-500/20 transition-colors"
              >
                <BookOpenCheck className="h-3.5 w-3.5" />
                <span>Weekly Companion Cards</span>
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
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
            const trackPct = pl.total
              ? Math.round(((pl.uploaded + pl.scheduled) / pl.total) * 100)
              : 0;

            return (
              <CardSpotlight
                key={pl.key || pl.series_key}
                spotlightColor={accent.spotlight}
                className="p-5 sm:p-6 min-h-[260px] motion-safe:hover:-translate-y-0.5 transition-transform duration-200"
              >
                <div className="flex h-full flex-col justify-between gap-4">
                  <div className="space-y-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="rounded-lg border border-white/[0.1] bg-white/[0.06] px-2.5 py-0.5 font-mono text-[11px] font-semibold text-slate-100">
                        {pl.publish_time_ist || '07:30'} IST
                      </span>
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[10px] ${modeStyle}`}
                      >
                        {pl.use_mascot && (
                          <img src="./mascot/explaining.png" alt="" className="h-3.5 w-3.5 object-contain" />
                        )}
                        {modeLabel}
                      </span>
                    </div>

                    <div>
                      <h3 className="text-base font-semibold text-white leading-snug">
                        {shortSeriesName(pl.series || pl.playlist_name)}
                      </h3>
                      <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-slate-400">
                        {pl.description}
                      </p>
                    </div>
                  </div>

                  <div className="space-y-3 border-t border-white/[0.08] pt-4">
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between font-mono text-[11px] text-slate-300 tabular-nums">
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
                        onClick={() => onOpenCatalogFilter?.(pl.series, '')}
                        className="group/btn inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-indigo-400/25 bg-indigo-500/10 px-3 py-1.5 text-xs font-medium text-indigo-200 hover:border-indigo-400/50 hover:bg-indigo-500/20 hover:text-white transition-colors"
                      >
                        <span>Filter Catalog</span>
                        <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover/btn:translate-x-0.5" />
                      </button>
                      {safeHttpUrl(pl.youtube_playlist_url) ? (
                        <a
                          href={safeHttpUrl(pl.youtube_playlist_url)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-1.5 font-mono text-[11px] font-medium text-slate-200 hover:border-rose-400/45 hover:bg-rose-500/10 hover:text-white transition-colors"
                        >
                          <span>YT Playlist</span>
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      ) : (
                        <span className="font-mono text-[11px] text-slate-500">Not synced</span>
                      )}
                    </div>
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
