import React, { useMemo, useState } from 'react';
import { motion as Motion } from 'framer-motion';
import {
  ArrowRight,
  CalendarClock,
  CheckCircle2,
  Clapperboard,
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
import { ZINKER_CAST } from '../data/defaults';
import { addDaysIso, formatSlotTime, getIstDateStr, shortGenreName } from '../utils/formatters';

export default function OverviewView({
  episodes,
  playlistsData,
  dailyQuota = 2,
  launchStartDate = '2026-12-08',
  onEditEpisode,
  onRunEpisode,
  onSyncPlaylists,
  onOpenStoryline,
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

    for (const ep of episodes) {
      const st = ep.status || 'pending';
      counts[st] = (counts[st] || 0) + 1;
      if (st === 'uploaded' && ep.scheduled_date === todayIso) {
        uploadedToday += 1;
      }

      const wk = Math.ceil(Number(ep.day || 1) / 7);
      if (!weeksMap[wk]) {
        weeksMap[wk] = {
          week: wk,
          week_label: `Week ${wk}`,
          total: 0,
          uploaded: 0,
          scheduled: 0,
          generated: 0,
          pending: 0,
        };
      }
      weeksMap[wk].total += 1;
      weeksMap[wk][st] = (weeksMap[wk][st] || 0) + 1;
    }

    const quota = Math.max(1, Number(dailyQuota || 2));
    const runwayPool = counts.pending + counts.generated + counts.scheduled;
    const runwayDays = (runwayPool / quota).toFixed(1);
    const weeks = Object.values(weeksMap).sort((a, b) => a.week - b.week);
    return { counts, uploadedToday, runwayDays, runwayPool, weeks, quota };
  }, [episodes, dailyQuota, todayIso]);

  const playlists = playlistsData?.playlists || [];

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
    return windowEps.length > 0 ? windowEps.slice(0, 10) : episodes.slice(0, 8);
  }, [episodes, todayIso, plus48Iso]);

  const nextEpisode = useMemo(() => {
    return episodes.find((e) => e.status !== 'uploaded') || episodes[0] || null;
  }, [episodes]);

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
      sub: `${metrics.runwayPool} pending/rendered at ${metrics.quota}/day`,
      icon: Timer,
      accent: 'text-indigo-400',
      spotlight: 'rgba(99, 102, 241, 0.24)',
      pill: 'AUTOPILOT',
    },
    {
      label: 'Daily Format Split',
      value: `${metrics.quota}/day`,
      sub: '09:00 Daily (<20s) · 20:00 Comedy',
      icon: TrendingUp,
      accent: 'text-orange-400',
      spotlight: 'rgba(255, 107, 53, 0.22)',
      pill: '2 SLOTS',
    },
    {
      label: 'Total Catalog',
      value: episodes.length,
      sub: `${metrics.counts.generated} rendered · ${metrics.counts.pending} pending`,
      icon: Layers,
      accent: 'text-amber-400',
      spotlight: 'rgba(245, 158, 11, 0.22)',
      pill: `${completionPct}% DONE`,
    },
  ];

  return (
    <div className="space-y-6">
      <CardSpotlight
        spotlightColor="rgba(255, 107, 53, 0.24)"
        radius={420}
        className="border-orange-400/20 bg-gradient-to-br from-[#0D1528]/95 via-[#091020]/95 to-[#0B1626]/95"
      >
        <BackgroundBeams />
        <div className="relative z-10 flex flex-col justify-between gap-6 p-5 sm:p-6 lg:flex-row lg:items-center">
          <div className="space-y-3 max-w-2xl">
            <div className="inline-flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] font-medium text-emerald-300">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                ZINKER 5-CAST ENGINE · GROQ + EDGE TTS + PLAYWRIGHT
              </span>
              <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 font-mono text-[10px] text-slate-300">
                {episodes.length} Episodes · $0 Stack
              </span>
            </div>

            <div>
              <h2 className="bg-gradient-to-r from-white via-slate-100 to-orange-200 bg-clip-text text-xl font-bold tracking-tight text-transparent sm:text-2xl">
                Zinker Stickman Production &amp; Publishing Console
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-slate-300/90 sm:text-[13px]">
                09:00 IST drops snappy Daily Life Shorts under 20s; 20:00 IST ships full Comedy Slapstick arcs. Insert any
                custom storyline in Storyline Studio to generate and publish to YouTube, Instagram &amp; Facebook.
              </p>
            </div>

            {nextEpisode && (
              <div className="flex flex-wrap items-center gap-2.5 rounded-xl border border-white/[0.09] bg-[#060A14]/80 px-3 py-2 text-xs">
                <Sparkles className="h-3.5 w-3.5 text-amber-300 shrink-0" />
                <span className="font-mono text-[11px] text-slate-400">NEXT UP:</span>
                <span className="font-semibold text-slate-100 truncate max-w-[240px]">
                  EP{nextEpisode.episode_id} · {nextEpisode.title}
                </span>
                <span className="rounded-md bg-orange-500/20 px-2 py-0.5 font-mono text-[10px] text-orange-200">
                  {nextEpisode.scheduled_date} · {formatSlotTime(nextEpisode.slot)}
                </span>
                <button
                  type="button"
                  onClick={() => onEditEpisode(nextEpisode)}
                  className="ml-auto inline-flex items-center gap-1 rounded-lg border border-white/[0.12] bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:border-orange-400/45 hover:bg-orange-500/20"
                >
                  <SlidersHorizontal className="h-3 w-3" />
                  <span>Inspect</span>
                </button>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <MovingBorderButton onClick={onOpenStoryline}>
                <Clapperboard className="h-3.5 w-3.5" />
                <span>Insert Storyline &amp; Create Short</span>
              </MovingBorderButton>
              <HoverBorderGradient onClick={onSyncPlaylists} disabled={dispatching} className="min-h-[36px] px-4 py-2">
                <RefreshCw className={`h-3.5 w-3.5 ${dispatching ? 'animate-spin' : ''}`} />
                <span>Sync YT Playlists</span>
              </HoverBorderGradient>
              <button
                type="button"
                onClick={() => onOpenCatalogFilter('', '')}
                className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-white/[0.08]"
              >
                <span>Catalog ({episodes.length})</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="hidden sm:block shrink-0 rounded-2xl border border-white/[0.09] bg-[#070C18]/80 px-4 py-3.5 backdrop-blur-xl">
            <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400 mb-2">
              Active 5-Cast Rig (ZinkerCast)
            </div>
            <div className="space-y-1.5">
              {ZINKER_CAST.map((c) => (
                <div key={c.id} className="flex items-center justify-between gap-4 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: c.color }} />
                    <span className="font-semibold text-white">{c.name}</span>
                  </div>
                  <span className="text-[11px] text-slate-400">{c.prop}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </CardSpotlight>

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {kpiCards.map((kpi, idx) => {
          const Icon = kpi.icon;
          return (
            <Motion.div
              key={kpi.label}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.22, delay: idx * 0.04 }}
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

      {/* Chart + Next 48h Strip */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.16)" className="p-5 xl:col-span-7">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Weekly Velocity &amp; Queue Runway</h2>
              <p className="text-xs text-slate-400">
                Launch {launchStartDate} · {episodes.length} episodes across {metrics.weeks.length || 1} weeks
              </p>
            </div>
            <span className="rounded-full border border-indigo-400/25 bg-indigo-500/10 px-3 py-1 font-mono text-[11px] text-indigo-200">
              {metrics.counts.uploaded}/{episodes.length} Shipped
            </span>
          </div>
          <WeeklyVelocityChart
            weeks={metrics.weeks}
            hoveredWeek={hoveredWeek}
            onHoverWeek={setHoveredWeek}
            onSelectWeek={(wk) => onOpenCatalogFilter('', String(wk))}
          />
        </CardSpotlight>

        <CardSpotlight spotlightColor="rgba(255, 107, 53, 0.16)" className="p-5 xl:col-span-5">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-slate-100">Upcoming Schedule Queue</h2>
              <p className="text-xs text-slate-400">Click any episode to inspect, preview video, or publish</p>
            </div>
            <CalendarClock className="h-4 w-4 text-orange-400" />
          </div>
          <div className="space-y-2 max-h-[300px] overflow-y-auto pr-1">
            {scheduleStrip.map((ep) => (
              <div
                key={ep.episode_id}
                onClick={() => onEditEpisode(ep)}
                className="flex items-center justify-between gap-3 rounded-xl border border-white/[0.08] bg-[#060A14]/75 px-3 py-2 text-xs hover:border-orange-400/35 cursor-pointer transition-colors"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[10px] text-orange-300">EP{String(ep.episode_id).padStart(2, '0')}</span>
                    <span className="truncate font-semibold text-slate-100">{ep.title}</span>
                  </div>
                  <div className="mt-0.5 text-[10px] text-slate-400">
                    {ep.scheduled_date} · {shortGenreName(ep.genre)}
                  </div>
                </div>
                <StatusPill status={ep.status} />
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onRunEpisode(ep, false);
                  }}
                  title="Render & Publish"
                  className="rounded-lg border border-white/[0.1] bg-white/[0.05] p-1.5 text-slate-200 hover:bg-orange-500/25"
                >
                  <Play className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        </CardSpotlight>
      </div>

      {/* Playlists Section */}
      <CardSpotlight className="p-5">
        <div className="mb-4 flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">Zinker YouTube Playlists</h2>
            <p className="text-xs text-slate-400">All Shorts can be assigned to any playlist right from Storyline Studio</p>
          </div>
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {playlists.map((pl) => (
            <div key={pl.key || pl.playlist_name} className="rounded-xl border border-white/[0.09] bg-[#060A14]/80 p-4 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-sm text-white truncate">{pl.playlist_name || pl.title}</span>
                {pl.youtube_playlist_url && (
                  <a
                    href={pl.youtube_playlist_url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-sky-300 hover:text-sky-200"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                )}
              </div>
              <p className="text-xs text-slate-400 line-clamp-2">{pl.description}</p>
              <div className="flex items-center justify-between pt-1 font-mono text-[10px] text-slate-400">
                <span>Privacy: {pl.privacy || 'public'}</span>
                <span>{pl.youtube_playlist_id ? `ID: ${pl.youtube_playlist_id.slice(0, 12)}...` : 'Auto-create on first YT upload'}</span>
              </div>
            </div>
          ))}
        </div>
      </CardSpotlight>
    </div>
  );
}
