import React, { useMemo, useState } from 'react';
import {
  BookOpenCheck,
  ExternalLink,
  Film,
  LayoutGrid,
  List,
  Play,
  RotateCcw,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { AnimatedTabs } from './aceternity/AnimatedTabs';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { formatSlotShort, safeHttpUrl, shortSeriesName } from '../utils/formatters';

const SERIES_QUICK_TABS = [
  { value: '', label: 'All Tracks' },
  { value: 'devotional_stories', label: 'Devotional' },
  { value: 'indian_history_wonders', label: 'History' },
  { value: 'animals_inventions', label: 'Animals & Tech' },
  { value: 'science_mysteries', label: 'Science' },
  { value: 'space_cosmos', label: 'Space' },
  { value: 'magical_math', label: 'Math' },
];

const STATUS_QUICK_CHIPS = [
  { value: '', label: 'All Statuses' },
  { value: 'pending', label: 'Pending' },
  { value: 'generated', label: 'Generated' },
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'uploaded', label: 'Uploaded' },
];

export default function CatalogView({
  episodes,
  initialSeriesFilter = '',
  initialWeekFilter = '',
  onClearInitialSeries,
  onClearInitialWeek,
  onEditEpisode,
  onRunEpisode,
  onOpenCompanionCards,
  dispatching,
}) {
  const [search, setSearch] = useState('');
  const [weekFilter, setWeekFilter] = useState(initialWeekFilter ? String(initialWeekFilter) : '');
  const [statusFilter, setStatusFilter] = useState('');
  const [slotFilter, setSlotFilter] = useState('');
  const [seriesFilter, setSeriesFilter] = useState(initialSeriesFilter);
  const [seriesKeyTab, setSeriesKeyTab] = useState('');
  const [viewMode, setViewMode] = useState('table');

  React.useEffect(() => {
    if (initialSeriesFilter) {
      setSeriesFilter(initialSeriesFilter);
      setSeriesKeyTab('');
    }
  }, [initialSeriesFilter]);

  React.useEffect(() => {
    if (initialWeekFilter) {
      setWeekFilter(String(initialWeekFilter));
    }
  }, [initialWeekFilter]);

  const seriesOptions = useMemo(() => {
    return [...new Set(episodes.map((e) => e.series).filter(Boolean))];
  }, [episodes]);

  const weekOptions = useMemo(() => {
    return [...new Set(episodes.map((e) => Number(e.week)).filter(Boolean))].sort((a, b) => a - b);
  }, [episodes]);

  const tabsWithCounts = useMemo(() => {
    return SERIES_QUICK_TABS.map((t) => ({
      ...t,
      badge: t.value
        ? episodes.filter((e) => e.series_key === t.value).length
        : episodes.length,
    }));
  }, [episodes]);

  const statusCounts = useMemo(() => {
    const counts = { all: 0, pending: 0, generated: 0, scheduled: 0, uploaded: 0 };
    const q = search.trim().toLowerCase();
    for (const e of episodes) {
      if (weekFilter && String(e.week) !== weekFilter) continue;
      if (slotFilter && e.slot !== slotFilter) continue;
      if (seriesFilter && e.series !== seriesFilter) continue;
      if (seriesKeyTab && e.series_key !== seriesKeyTab) continue;
      if (q) {
        const hay = `${e.episode_id} ${e.title} ${e.hook} ${e.youtube_title || ''} ${(
          e.youtube_tags || []
        ).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) continue;
      }
      counts.all += 1;
      const st = e.status || 'pending';
      counts[st] = (counts[st] || 0) + 1;
    }
    return counts;
  }, [episodes, search, weekFilter, slotFilter, seriesFilter, seriesKeyTab]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return episodes.filter((e) => {
      if (weekFilter && String(e.week) !== weekFilter) return false;
      if (statusFilter && e.status !== statusFilter) return false;
      if (slotFilter && e.slot !== slotFilter) return false;
      if (seriesFilter && e.series !== seriesFilter) return false;
      if (seriesKeyTab && e.series_key !== seriesKeyTab) return false;
      if (q) {
        const hay = `${e.episode_id} ${e.title} ${e.hook} ${e.youtube_title || ''} ${(
          e.youtube_tags || []
        ).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [episodes, search, weekFilter, statusFilter, slotFilter, seriesFilter, seriesKeyTab]);

  const activeFilterCount = [
    search.trim(),
    weekFilter,
    statusFilter,
    slotFilter,
    seriesFilter,
    seriesKeyTab,
  ].filter(Boolean).length;

  const hasFilters = activeFilterCount > 0;

  const resetFilters = () => {
    setSearch('');
    setWeekFilter('');
    setStatusFilter('');
    setSlotFilter('');
    setSeriesFilter('');
    setSeriesKeyTab('');
    if (onClearInitialSeries) onClearInitialSeries();
    if (onClearInitialWeek) onClearInitialWeek();
  };

  return (
    <div className="space-y-4">
      {/* Aceternity Animated Track Quick Filter + View Controls */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="max-w-full overflow-x-auto pb-1">
          <AnimatedTabs
            tabs={tabsWithCounts}
            activeValue={seriesKeyTab}
            onChange={(val) => {
              setSeriesKeyTab(val);
              setSeriesFilter('');
              if (onClearInitialSeries) onClearInitialSeries();
            }}
            layoutGroup="catalog-series-tabs"
            className="w-max sm:w-auto flex-nowrap sm:flex-wrap"
          />
        </div>

        <div className="inline-flex self-start lg:self-auto rounded-xl border border-white/[0.1] bg-[#070B14]/90 p-1 shrink-0">
          <button
            type="button"
            onClick={() => setViewMode('table')}
            className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              viewMode === 'table'
                ? 'bg-indigo-500/25 text-indigo-100 border border-indigo-400/30'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <List className="h-3.5 w-3.5" />
            <span>Table View</span>
          </button>
          <button
            type="button"
            onClick={() => setViewMode('grid')}
            className={`inline-flex min-h-[34px] items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              viewMode === 'grid'
                ? 'bg-indigo-500/25 text-indigo-100 border border-indigo-400/30'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <LayoutGrid className="h-3.5 w-3.5" />
            <span>Card Grid</span>
          </button>
        </div>
      </div>

      {/* Filter Toolbar */}
      <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.14)" className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              id="catalog-search-input"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search episode #id, title, hook, or YouTube tags..."
              className="w-full min-h-[38px] rounded-xl border border-white/[0.1] bg-[#060A14]/90 py-2 pl-9 pr-14 text-xs text-slate-100 placeholder:text-slate-500 focus:border-indigo-400 focus:outline-none"
            />
            {search ? (
              <button
                type="button"
                onClick={() => setSearch('')}
                aria-label="Clear search"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 inline-flex h-6 w-6 items-center justify-center rounded-lg border border-white/[0.1] bg-white/[0.06] text-slate-300 hover:bg-white/[0.12] hover:text-white transition-colors"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            ) : (
              <kbd className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 hidden sm:inline-flex h-5 items-center rounded border border-white/[0.1] bg-white/[0.04] px-1.5 font-mono text-[10px] text-slate-400">
                /
              </kbd>
            )}
          </div>

          <div className="flex items-center gap-2">
            <span className="rounded-xl border border-white/[0.08] bg-white/[0.04] px-3 py-1.5 font-mono text-xs text-slate-300">
              Showing {filtered.length} / {episodes.length} episodes
            </span>
            {onOpenCompanionCards && (
              <button
                type="button"
                onClick={() => onOpenCompanionCards(weekFilter || 1)}
                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl border border-emerald-400/30 bg-emerald-500/10 px-3 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-500/20 transition-colors"
              >
                <BookOpenCheck className="h-3.5 w-3.5" />
                <span>Companion Cards</span>
              </button>
            )}
          </div>
        </div>

        {/* 1-Click Status Quick-Filter Chips */}
        <div className="flex flex-wrap items-center gap-1.5">
          {STATUS_QUICK_CHIPS.map((chip) => {
            const active = statusFilter === chip.value;
            const count = chip.value ? statusCounts[chip.value] || 0 : statusCounts.all;
            return (
              <button
                key={chip.value || 'all'}
                type="button"
                onClick={() => setStatusFilter(chip.value)}
                className={`inline-flex min-h-[30px] items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-medium transition-all ${
                  active
                    ? 'border-indigo-400/50 bg-indigo-500/20 text-indigo-100 shadow-[0_0_14px_-4px_rgba(99,102,241,0.6)]'
                    : 'border-white/[0.08] bg-white/[0.03] text-slate-400 hover:border-white/[0.18] hover:text-slate-200'
                }`}
              >
                <span>{chip.label}</span>
                <span
                  className={`rounded-full px-1.5 py-0.2 font-mono text-[10px] ${
                    active ? 'bg-indigo-400/25 text-indigo-100' : 'bg-white/[0.06] text-slate-400'
                  }`}
                >
                  {count}
                </span>
              </button>
            );
          })}
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          <select
            value={weekFilter}
            onChange={(e) => {
              setWeekFilter(e.target.value);
              if (!e.target.value && onClearInitialWeek) onClearInitialWeek();
            }}
            aria-label="Filter by week"
            className="min-h-[38px] rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
          >
            <option value="">All Weeks</option>
            {weekOptions.map((w) => (
              <option key={w} value={String(w)}>
                Week {w}
              </option>
            ))}
          </select>

          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter by status"
            className="min-h-[38px] rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
          >
            <option value="">All Statuses</option>
            <option value="pending">Pending</option>
            <option value="generated">Generated</option>
            <option value="scheduled">Scheduled</option>
            <option value="uploaded">Uploaded</option>
          </select>

          <select
            value={slotFilter}
            onChange={(e) => setSlotFilter(e.target.value)}
            aria-label="Filter by slot"
            className="min-h-[38px] rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
          >
            <option value="">All Slots</option>
            <option value="slot_1_0730">07:30 · Devotional</option>
            <option value="slot_2_1030">10:30 · History &amp; Wonders</option>
            <option value="slot_3_1330">13:30 · Animals &amp; Inventions</option>
            <option value="slot_4_1630">16:30 · Science Mysteries</option>
            <option value="slot_5_1900">19:00 · Space &amp; Cosmos</option>
            <option value="slot_6_2100">21:00 · Magical Math</option>
            <option value="morning">Day 1 Morning</option>
            <option value="afternoon">Day 1 Afternoon</option>
          </select>

          <select
            value={seriesFilter}
            onChange={(e) => {
              setSeriesFilter(e.target.value);
              setSeriesKeyTab('');
              if (!e.target.value && onClearInitialSeries) onClearInitialSeries();
            }}
            aria-label="Filter by series"
            className="min-h-[38px] rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
          >
            <option value="">All Series Tracks</option>
            {seriesOptions.map((s) => (
              <option key={s} value={s}>
                {shortSeriesName(s)}
              </option>
            ))}
          </select>

          <button
            type="button"
            disabled={!hasFilters}
            onClick={resetFilters}
            className="inline-flex min-h-[38px] items-center justify-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:bg-white/[0.1] hover:text-white active:scale-[0.98] disabled:opacity-40 disabled:cursor-not-allowed transition-all"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            <span>{hasFilters ? `Reset (${activeFilterCount})` : 'Reset Filters'}</span>
          </button>
        </div>
      </CardSpotlight>

      {/* Catalog Display */}
      {filtered.length === 0 ? (
        <div className="studio-surface flex flex-col items-center justify-center gap-3 rounded-2xl p-10 text-center">
          <p className="text-sm text-slate-300">No episodes match the active filters.</p>
          {hasFilters && (
            <button
              type="button"
              onClick={resetFilters}
              className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/20 px-4 py-2 text-xs font-medium text-indigo-100 hover:bg-indigo-500/30 transition-colors"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span>Reset All Filters</span>
            </button>
          )}
        </div>
      ) : viewMode === 'table' ? (
        <section className="studio-surface overflow-hidden rounded-2xl">
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-white/[0.08] bg-[#070B15] font-mono text-[11px] uppercase tracking-wider text-slate-400">
                  <th className="px-4 py-3">Seq / ID</th>
                  <th className="px-4 py-3">Schedule</th>
                  <th className="px-4 py-3">Episode &amp; Hook</th>
                  <th className="px-4 py-3">Series &amp; Mode</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Live Links</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06]">
                {filtered.map((ep) => (
                  <tr
                    key={ep.episode_id}
                    onClick={() => onEditEpisode(ep)}
                    className="group cursor-pointer hover:bg-indigo-500/[0.06] transition-colors"
                  >
                    <td className="px-4 py-3 align-top whitespace-nowrap">
                      <div className="font-mono font-semibold text-white group-hover:text-indigo-200">
                        #{ep.sequence_no || '-'}
                      </div>
                      <div className="font-mono text-[11px] text-slate-400">Ep {ep.episode_id}</div>
                    </td>
                    <td className="px-4 py-3 align-top whitespace-nowrap">
                      <div className="font-mono text-slate-200">Day {ep.day} · W{ep.week || 1}</div>
                      <div className="font-mono text-[11px] text-slate-400">{ep.scheduled_date}</div>
                      <div className="font-mono text-[10px] text-indigo-300">
                        {formatSlotShort(ep.slot)}
                      </div>
                    </td>
                    <td className="px-4 py-3 align-top max-w-md">
                      <div className="font-medium text-slate-100 leading-snug">{ep.title}</div>
                      <div className="mt-1 line-clamp-1 text-[11px] text-slate-400">{ep.hook}</div>
                    </td>
                    <td className="px-4 py-3 align-top whitespace-nowrap">
                      <div className="text-slate-200">{shortSeriesName(ep.series)}</div>
                      <div className="mt-0.5 inline-flex items-center gap-1 font-mono text-[10px] text-slate-400">
                        {ep.use_mascot && (
                          <img src="./mascot/thumbs_up.png" alt="" className="h-3.5 w-3.5 object-contain" />
                        )}
                        <span>
                          {ep.use_mascot ? 'Lady Mascot' : 'Storybook AI'} · PL #{ep.playlist_order || '-'}
                        </span>
                      </div>
                    </td>
                    <td className="px-4 py-3 align-top whitespace-nowrap">
                      <StatusPill status={ep.status} />
                    </td>
                    <td
                      className="px-4 py-3 align-top whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      {(() => {
                        const ytHref = safeHttpUrl(ep.youtube_url);
                        const igHref = safeHttpUrl(ep.instagram_url);
                        const fbHref = safeHttpUrl(ep.facebook_url);
                        const videoHref = safeHttpUrl(ep.storage_video_url);
                        return (
                          <div className="flex items-center gap-1.5">
                            {ytHref ? (
                              <a
                                href={ytHref}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex min-h-[28px] items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-rose-200 hover:bg-rose-500/20 hover:text-white transition-colors"
                              >
                                <span>YT</span>
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            ) : null}
                            {igHref ? (
                              <a
                                href={igHref}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex min-h-[28px] items-center gap-1 rounded-lg border border-fuchsia-500/35 bg-fuchsia-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-fuchsia-200 hover:bg-fuchsia-500/20 hover:text-white transition-colors"
                              >
                                <span>IG</span>
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            ) : null}
                            {fbHref ? (
                              <a
                                href={fbHref}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex min-h-[28px] items-center gap-1 rounded-lg border border-sky-500/35 bg-sky-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-sky-200 hover:bg-sky-500/20 hover:text-white transition-colors"
                              >
                                <span>FB</span>
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            ) : null}
                            {videoHref ? (
                              <a
                                href={videoHref}
                                target="_blank"
                                rel="noopener noreferrer"
                                title="Open MP4 in Supabase Storage"
                                className="inline-flex min-h-[28px] items-center gap-1 rounded-lg border border-indigo-500/35 bg-indigo-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/20 hover:text-white transition-colors"
                              >
                                <Film className="h-3 w-3" />
                                <span>MP4</span>
                              </a>
                            ) : null}
                            {!ytHref && !igHref && !fbHref && !videoHref && (
                              <span className="font-mono text-[11px] text-slate-600">—</span>
                            )}
                          </div>
                        );
                      })()}
                    </td>
                    <td
                      className="px-4 py-3 align-top text-right whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onEditEpisode(ep)}
                          className="inline-flex min-h-[32px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-2.5 py-1.5 text-[11px] font-medium text-slate-200 hover:border-white/[0.22] hover:bg-white/[0.12] hover:text-white active:scale-[0.97] transition-all"
                        >
                          <SlidersHorizontal className="h-3 w-3" />
                          <span>Inspect</span>
                        </button>
                        <button
                          type="button"
                          disabled={dispatching}
                          onClick={() => onRunEpisode(ep, false)}
                          className="inline-flex min-h-[32px] items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/20 px-2.5 py-1.5 text-[11px] font-medium text-indigo-200 hover:border-indigo-400/60 hover:bg-indigo-500/35 hover:text-white active:scale-[0.97] disabled:opacity-50 disabled:cursor-not-allowed transition-all"
                        >
                          <Play className="h-3 w-3" />
                          <span>Run</span>
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          {filtered.map((ep) => (
            <CardSpotlight
              key={ep.episode_id}
              onClick={() => onEditEpisode(ep)}
              spotlightColor={ep.use_mascot ? 'rgba(16, 185, 129, 0.2)' : 'rgba(99, 102, 241, 0.2)'}
              className="p-6 sm:p-7 min-h-[300px] motion-safe:hover:-translate-y-0.5 transition-transform duration-200"
            >
              <div className="flex h-full min-h-[244px] flex-col justify-between gap-5">
                <div className="space-y-4">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] text-slate-400">
                      #{ep.sequence_no || '-'} · Ep {ep.episode_id} · Day {ep.day} · W{ep.week || 1}
                    </span>
                    <StatusPill status={ep.status} />
                  </div>

                  <div className="flex items-start justify-between gap-4">
                    <div className="min-w-0 flex-1 space-y-2">
                      <h3 className="text-base font-semibold text-white leading-snug">{ep.title}</h3>
                      <p className="line-clamp-3 text-sm leading-relaxed text-slate-300/90">{ep.hook}</p>
                      <div className="flex flex-wrap items-center gap-2 pt-0.5 font-mono text-[11px] text-slate-400">
                        <span>{shortSeriesName(ep.series)}</span>
                        <span>·</span>
                        <span>{ep.use_mascot ? 'Lady Mascot' : 'Storybook AI'}</span>
                      </div>
                    </div>
                    {(safeHttpUrl(ep.storage_poster_url) || safeHttpUrl(ep.storage_video_url) || ep.video_path) && (
                      <div className="h-24 w-14 shrink-0 overflow-hidden rounded-xl border border-white/[0.12] bg-[#060A14] flex items-center justify-center">
                        {safeHttpUrl(ep.storage_poster_url) ? (
                          <img
                            src={safeHttpUrl(ep.storage_poster_url)}
                            alt=""
                            className="h-full w-full object-cover"
                          />
                        ) : safeHttpUrl(ep.storage_video_url) ? (
                          <video
                            src={safeHttpUrl(ep.storage_video_url)}
                            muted
                            playsInline
                            preload="metadata"
                            className="h-full w-full object-cover"
                          />
                        ) : (
                          <Film className="h-5 w-5 text-indigo-300" />
                        )}
                      </div>
                    )}
                  </div>

                  {(() => {
                    const ytHref = safeHttpUrl(ep.youtube_url);
                    const igHref = safeHttpUrl(ep.instagram_url);
                    const fbHref = safeHttpUrl(ep.facebook_url);
                    const videoHref = safeHttpUrl(ep.storage_video_url);
                    if (!ytHref && !igHref && !fbHref && !videoHref) return null;
                    return (
                      <div
                        className="flex flex-wrap items-center gap-1.5 pt-1"
                        onClick={(e) => e.stopPropagation()}
                      >
                        {videoHref && (
                          <a
                            href={videoHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-indigo-500/35 bg-indigo-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/20"
                          >
                            <Film className="h-3 w-3" />
                            <span>MP4</span>
                          </a>
                        )}
                        {ytHref && (
                          <a
                            href={ytHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-rose-200 hover:bg-rose-500/20"
                          >
                            <span>YT</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                        {igHref && (
                          <a
                            href={igHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-fuchsia-500/35 bg-fuchsia-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-fuchsia-200 hover:bg-fuchsia-500/20"
                          >
                            <span>IG</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                        {fbHref && (
                          <a
                            href={fbHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex min-h-[30px] items-center gap-1 rounded-lg border border-sky-500/35 bg-sky-500/10 px-2.5 py-1 font-mono text-[11px] font-medium text-sky-200 hover:bg-sky-500/20"
                          >
                            <span>FB</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                    );
                  })()}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-white/[0.08] pt-4">
                  <span className="font-mono text-xs text-indigo-300">
                    {ep.scheduled_date} · {formatSlotShort(ep.slot)}
                  </span>
                  <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
                    <button
                      type="button"
                      onClick={() => onEditEpisode(ep)}
                      className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-white/[0.22] hover:bg-white/[0.12] hover:text-white active:scale-[0.97] transition-all"
                    >
                      <SlidersHorizontal className="h-3.5 w-3.5" />
                      <span>Inspect</span>
                    </button>
                    <button
                      type="button"
                      disabled={dispatching}
                      onClick={() => onRunEpisode(ep, false)}
                      className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/20 px-3.5 py-2 text-xs font-medium text-indigo-200 hover:border-indigo-400/60 hover:bg-indigo-500/35 hover:text-white active:scale-[0.97] disabled:opacity-50 disabled:cursor-not-allowed transition-all"
                    >
                      <Play className="h-3.5 w-3.5" />
                      <span>Run</span>
                    </button>
                  </div>
                </div>
              </div>
            </CardSpotlight>
          ))}
        </div>
      )}
    </div>
  );
}
