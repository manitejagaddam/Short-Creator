import React, { useMemo } from 'react';
import {
  CalendarClock,
  CheckCircle2,
  ExternalLink,
  Layers,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Timer,
  TrendingUp,
} from 'lucide-react';
import StatusPill from './StatusPill';
import WeeklyVelocityChart from './WeeklyVelocityChart';
import { addDaysIso, formatSlotTime, getIstDateStr, shortSeriesName } from '../utils/formatters';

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
    const list = (playlistsData && Array.isArray(playlistsData.playlists)) ? playlistsData.playlists : [];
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

  const kpiCards = [
    {
      label: 'Uploaded Today',
      value: metrics.uploadedToday,
      sub: `${metrics.counts.uploaded} total live · ${metrics.counts.generated} rendered`,
      icon: CheckCircle2,
      accent: 'text-emerald-400',
      border: 'border-emerald-500/20',
    },
    {
      label: 'Queue Runway',
      value: `${metrics.runwayDays}d`,
      sub: `${metrics.runwayPool} queued/pending at ${metrics.quota}/day`,
      icon: Timer,
      accent: 'text-indigo-400',
      border: 'border-indigo-500/20',
    },
    {
      label: 'Active Daily Tracks',
      value: `${metrics.quota}/day`,
      sub: '07:30 – 21:00 IST hybrid cadence',
      icon: TrendingUp,
      accent: 'text-sky-400',
      border: 'border-sky-500/20',
    },
    {
      label: 'Total Catalog',
      value: episodes.length,
      sub: `${metrics.counts.scheduled} scheduled · ${metrics.counts.pending} pending`,
      icon: Layers,
      accent: 'text-amber-400',
      border: 'border-amber-500/20',
    },
  ];

  return (
    <div className="space-y-6">
      {/* KPI Row */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {kpiCards.map((kpi) => {
          const Icon = kpi.icon;
          return (
            <div
              key={kpi.label}
              className={`studio-surface rounded-xl p-4 transition-colors hover:border-slate-400/25 ${kpi.border}`}
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium uppercase tracking-wider text-slate-400">
                  {kpi.label}
                </span>
                <Icon className={`h-4 w-4 ${kpi.accent}`} />
              </div>
              <div className="mt-2 font-mono text-2xl font-semibold tracking-tight text-slate-50">
                {kpi.value}
              </div>
              <div className="mt-1 text-xs text-slate-400">{kpi.sub}</div>
            </div>
          );
        })}
      </div>

      {/* Velocity Chart + Schedule Strip */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <section className="studio-surface rounded-xl p-5 xl:col-span-7">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Weekly Velocity &amp; Queue Runway
              </h2>
              <p className="text-xs text-slate-400">
                Launch start {launchStartDate} · {episodes.length} episodes across {metrics.weeks.length || 5} weeks
              </p>
            </div>
            <span className="rounded-md bg-slate-800/80 border border-slate-400/15 px-2.5 py-1 font-mono text-[11px] text-slate-300">
              {metrics.counts.uploaded}/{episodes.length} shipped
            </span>
          </div>

          <WeeklyVelocityChart weeks={metrics.weeks} />

          <div className="mt-4 grid grid-cols-2 gap-2 border-t border-slate-400/10 pt-3 sm:grid-cols-4">
            {metrics.weeks.slice(0, 4).map((w) => {
              const pct = w.total ? Math.round(((w.uploaded + w.scheduled) / w.total) * 100) : 0;
              return (
                <div key={w.week} className="rounded-lg bg-[#0B101B] border border-slate-400/10 px-3 py-2">
                  <div className="flex items-center justify-between font-mono text-[11px]">
                    <span className="text-slate-300">Week {w.week}</span>
                    <span className="text-emerald-300">{pct}%</span>
                  </div>
                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className="h-full rounded-full bg-indigo-400"
                      style={{ width: `${Math.min(100, pct)}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        <section className="studio-surface rounded-xl p-5 xl:col-span-5 flex flex-col">
          <div className="mb-4 flex items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Today &amp; Next 48h Schedule
              </h2>
              <p className="text-xs text-slate-400">
                IST Window: {todayIso} → {plus48Iso}
              </p>
            </div>
            <CalendarClock className="h-4 w-4 text-indigo-400" />
          </div>

          <div className="flex-1 space-y-2 overflow-y-auto max-h-[320px] pr-1">
            {scheduleStrip.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-400/20 p-6 text-center text-xs text-slate-400">
                No upcoming slots in window. Replenish playlists or inspect Catalog.
              </div>
            ) : (
              scheduleStrip.map((ep) => {
                const isToday = ep.scheduled_date === todayIso;
                return (
                  <div
                    key={ep.episode_id}
                    className="flex items-center justify-between gap-3 rounded-lg bg-[#161F30] border border-slate-400/12 px-3 py-2.5 hover:border-slate-400/25 transition-colors"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        {isToday && (
                          <span className="rounded bg-indigo-500/20 border border-indigo-400/30 px-1.5 py-0.5 font-mono text-[10px] font-medium text-indigo-300">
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
                    <div className="flex items-center gap-1.5 shrink-0">
                      <StatusPill status={ep.status} />
                      <button
                        type="button"
                        onClick={() => onEditEpisode(ep)}
                        className="rounded-md border border-slate-400/20 bg-slate-800/70 p-1.5 text-slate-300 hover:bg-slate-700 hover:text-white"
                        title="Inspect & Edit"
                      >
                        <SlidersHorizontal className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        disabled={dispatching}
                        onClick={() => onRunEpisode(ep, false)}
                        className="rounded-md border border-indigo-400/30 bg-indigo-500/15 p-1.5 text-indigo-200 hover:bg-indigo-500/25 disabled:opacity-50"
                        title="Run Slot"
                      >
                        <Play className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </section>
      </div>

      {/* 6 Active Series Playlists Grid */}
      <section className="studio-surface rounded-xl p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              6 Active Series Tracks &amp; YouTube Playlists
            </h2>
            <p className="text-xs text-slate-400">
              Storytelling slots run Mascot OFF (Storybook AI) · STEM explainer slots run Mascot ON (Animated Diagrams)
            </p>
          </div>
          <button
            type="button"
            disabled={dispatching}
            onClick={onSyncPlaylists}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400/20 bg-[#161F30] px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:text-white disabled:opacity-50 transition-colors"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${dispatching ? 'animate-spin' : ''}`} />
            Sync YT Playlists
          </button>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {playlists.map((pl) => {
            const modeLabel = pl.use_mascot
              ? 'Animated + Mascot'
              : pl.visual_mode === 'hybrid_story_explainer'
              ? 'Hybrid Storybook'
              : 'Storybook AI';
            const modeStyle = pl.use_mascot
              ? 'bg-indigo-500/10 text-indigo-300 border-indigo-500/25'
              : 'bg-amber-500/10 text-amber-300 border-amber-500/25';
            const lowQueue = pl.pending < 4;

            return (
              <div
                key={pl.key || pl.series_key}
                className="studio-elevated rounded-xl p-4 flex flex-col justify-between gap-3 hover:border-slate-400/30 transition-colors"
              >
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="rounded bg-slate-800/90 border border-slate-400/15 px-2 py-0.5 font-mono text-[11px] font-medium text-slate-200">
                      {pl.publish_time_ist || '07:30'} IST
                    </span>
                    <span className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] ${modeStyle}`}>
                      {modeLabel}
                    </span>
                  </div>

                  <div>
                    <h3 className="text-sm font-semibold text-slate-100 leading-snug">
                      {shortSeriesName(pl.series || pl.playlist_name)}
                    </h3>
                    <p className="mt-1 line-clamp-2 text-xs text-slate-400">
                      {pl.description}
                    </p>
                  </div>
                </div>

                <div className="space-y-2.5 border-t border-slate-400/10 pt-3">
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

                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => onOpenCatalogFilter(pl.series)}
                      className="text-xs font-medium text-indigo-300 hover:text-indigo-200 transition-colors"
                    >
                      Filter Catalog →
                    </button>
                    {pl.youtube_playlist_url ? (
                      <a
                        href={pl.youtube_playlist_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 rounded-md border border-slate-400/20 bg-slate-800/80 px-2.5 py-1 font-mono text-[11px] text-slate-200 hover:border-indigo-400/40 hover:text-white"
                      >
                        YT Playlist
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    ) : (
                      <span className="font-mono text-[11px] text-slate-500">Not synced</span>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
