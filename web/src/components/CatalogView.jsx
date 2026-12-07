import React, { useMemo, useState } from 'react';
import {
  ExternalLink,
  Film,
  LayoutGrid,
  List,
  Play,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { AnimatedTabs } from './aceternity/AnimatedTabs';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { formatSlotShort, shortSeriesName } from '../utils/formatters';

const SERIES_QUICK_TABS = [
  { value: '', label: 'All Tracks' },
  { value: 'devotional_stories', label: 'Devotional' },
  { value: 'indian_history_wonders', label: 'History' },
  { value: 'animals_inventions', label: 'Animals & Tech' },
  { value: 'science_mysteries', label: 'Science' },
  { value: 'space_cosmos', label: 'Space' },
  { value: 'magical_math', label: 'Math' },
];

export default function CatalogView({
  episodes,
  initialSeriesFilter = '',
  onClearInitialSeries,
  onEditEpisode,
  onRunEpisode,
  dispatching,
}) {
  const [search, setSearch] = useState('');
  const [weekFilter, setWeekFilter] = useState('');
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

  const hasFilters = Boolean(
    search || weekFilter || statusFilter || slotFilter || seriesFilter || seriesKeyTab
  );

  const resetFilters = () => {
    setSearch('');
    setWeekFilter('');
    setStatusFilter('');
    setSlotFilter('');
    setSeriesFilter('');
    setSeriesKeyTab('');
    if (onClearInitialSeries) onClearInitialSeries();
  };

  return (
    <div className="space-y-4">
      {/* Aceternity Animated Track Quick Filter + View Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <AnimatedTabs
          tabs={tabsWithCounts}
          activeValue={seriesKeyTab}
          onChange={(val) => {
            setSeriesKeyTab(val);
            setSeriesFilter('');
            if (onClearInitialSeries) onClearInitialSeries();
          }}
          layoutGroup="catalog-series-tabs"
        />

        <div className="inline-flex rounded-xl border border-white/[0.1] bg-[#070B14]/90 p-1">
          <button
            type="button"
            onClick={() => setViewMode('table')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              viewMode === 'table'
                ? 'bg-indigo-500/25 text-indigo-100 border border-indigo-400/30'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <List className="h-3.5 w-3.5" />
            Table
          </button>
          <button
            type="button"
            onClick={() => setViewMode('grid')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
              viewMode === 'grid'
                ? 'bg-indigo-500/25 text-indigo-100 border border-indigo-400/30'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            <LayoutGrid className="h-3.5 w-3.5" />
            Cards
          </button>
        </div>
      </div>

      {/* Filter Toolbar */}
      <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.14)" className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search episode #id, title, hook, or YouTube tags..."
              className="w-full rounded-xl border border-white/[0.1] bg-[#060A14]/90 py-2 pl-9 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-indigo-400 focus:outline-none"
            />
          </div>

          <span className="rounded-lg border border-white/[0.08] bg-white/[0.04] px-2.5 py-1 font-mono text-xs text-slate-300">
            Showing {filtered.length} / {episodes.length} episodes
          </span>
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          <select
            value={weekFilter}
            onChange={(e) => setWeekFilter(e.target.value)}
            className="rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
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
            className="rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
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
            className="rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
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
            }}
            className="rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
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
            className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 py-2 text-xs font-medium text-slate-300 hover:bg-white/[0.08] hover:text-white disabled:opacity-40"
          >
            <X className="h-3.5 w-3.5" />
            Reset Filters
          </button>
        </div>
      </CardSpotlight>

      {/* Catalog Display */}
      {filtered.length === 0 ? (
        <div className="studio-surface rounded-2xl p-10 text-center text-sm text-slate-400">
          No episodes match the active filters.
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
                      <div className="font-mono text-slate-200">Day {ep.day}</div>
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
                      <div className="flex items-center gap-1.5">
                        {ep.youtube_url ? (
                          <a
                            href={ep.youtube_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-0.5 rounded-md border border-rose-500/30 bg-rose-500/10 px-1.5 py-0.5 font-mono text-[10px] text-rose-200 hover:bg-rose-500/20"
                          >
                            YT <ExternalLink className="h-2.5 w-2.5" />
                          </a>
                        ) : null}
                        {ep.instagram_url ? (
                          <a
                            href={ep.instagram_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-0.5 rounded-md border border-fuchsia-500/30 bg-fuchsia-500/10 px-1.5 py-0.5 font-mono text-[10px] text-fuchsia-200 hover:bg-fuchsia-500/20"
                          >
                            IG <ExternalLink className="h-2.5 w-2.5" />
                          </a>
                        ) : null}
                        {ep.facebook_url ? (
                          <a
                            href={ep.facebook_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-0.5 rounded-md border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] text-sky-200 hover:bg-sky-500/20"
                          >
                            FB <ExternalLink className="h-2.5 w-2.5" />
                          </a>
                        ) : null}
                        {!ep.youtube_url && !ep.instagram_url && !ep.facebook_url && (
                          <span className="font-mono text-[11px] text-slate-600">—</span>
                        )}
                      </div>
                    </td>
                    <td
                      className="px-4 py-3 align-top text-right whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onEditEpisode(ep)}
                          className="inline-flex items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-white/[0.1]"
                        >
                          <SlidersHorizontal className="h-3 w-3" />
                          Inspect
                        </button>
                        <button
                          type="button"
                          disabled={dispatching}
                          onClick={() => onRunEpisode(ep, false)}
                          className="inline-flex items-center gap-1 rounded-lg border border-indigo-400/35 bg-indigo-500/20 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/35 disabled:opacity-50"
                        >
                          <Play className="h-3 w-3" />
                          Run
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
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {filtered.map((ep) => (
            <CardSpotlight
              key={ep.episode_id}
              onClick={() => onEditEpisode(ep)}
              spotlightColor={ep.use_mascot ? 'rgba(16, 185, 129, 0.2)' : 'rgba(99, 102, 241, 0.2)'}
              className="p-4 flex flex-col justify-between gap-3"
            >
              <div className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] text-slate-400">
                    #{ep.sequence_no || '-'} · Ep {ep.episode_id} · Day {ep.day}
                  </span>
                  <StatusPill status={ep.status} />
                </div>

                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <h3 className="text-sm font-semibold text-white leading-snug">{ep.title}</h3>
                    <p className="line-clamp-2 text-xs text-slate-400">{ep.hook}</p>
                  </div>
                  {(ep.storage_poster_url || ep.video_path) && (
                    <div className="h-14 w-9 shrink-0 overflow-hidden rounded-md border border-white/[0.12] bg-[#060A14] flex items-center justify-center">
                      {ep.storage_poster_url ? (
                        <img
                          src={ep.storage_poster_url}
                          alt=""
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <Film className="h-4 w-4 text-indigo-300" />
                      )}
                    </div>
                  )}
                </div>
              </div>

              <div className="flex items-center justify-between border-t border-white/[0.08] pt-3">
                <span className="font-mono text-[11px] text-indigo-300">
                  {ep.scheduled_date} · {formatSlotShort(ep.slot)}
                </span>
                <div className="flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
                  <button
                    type="button"
                    onClick={() => onEditEpisode(ep)}
                    className="rounded-lg border border-white/[0.1] bg-white/[0.05] px-2.5 py-1 text-[11px] text-slate-200 hover:bg-white/[0.1]"
                  >
                    Inspect
                  </button>
                  <button
                    type="button"
                    disabled={dispatching}
                    onClick={() => onRunEpisode(ep, false)}
                    className="rounded-lg border border-indigo-400/35 bg-indigo-500/20 px-2.5 py-1 text-[11px] text-indigo-200 hover:bg-indigo-500/35"
                  >
                    Run
                  </button>
                </div>
              </div>
            </CardSpotlight>
          ))}
        </div>
      )}
    </div>
  );
}
