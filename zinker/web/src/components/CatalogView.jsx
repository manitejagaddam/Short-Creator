import React, { useMemo, useState } from 'react';
import {
  ArrowLeftRight,
  ExternalLink,
  Film,
  LayoutGrid,
  List,
  Play,
  RotateCcw,
  Search,
  SlidersHorizontal,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { AnimatedTabs } from './aceternity/AnimatedTabs';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { formatSlotShort, safeHttpUrl, shortGenreName } from '../utils/formatters';

const STATUS_CHIPS = [
  { value: '', label: 'All' },
  { value: 'pending', label: 'Pending' },
  { value: 'generated', label: 'Generated' },
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'uploaded', label: 'Uploaded' },
];

export default function CatalogView({
  episodes,
  onEditEpisode,
  onRunEpisode,
  onSwapEpisodes,
  dispatching,
  weekFilter = null,
  onClearWeekFilter,
}) {
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [slotFilter, setSlotFilter] = useState('');
  const [genreTab, setGenreTab] = useState('');
  const [viewMode, setViewMode] = useState('table');
  const [swapA, setSwapA] = useState('');
  const [swapB, setSwapB] = useState('');

  const genreTabs = useMemo(() => {
    const dailyCount = episodes.filter((e) => String(e.genre || '').toLowerCase().includes('daily')).length;
    const cringeCount = episodes.filter((e) => {
      const g = String(e.genre || '').toLowerCase();
      return g.includes('cringe') || g.includes('teas') || g.includes('roast');
    }).length;
    const comedyCount = episodes.filter((e) => String(e.genre || '').toLowerCase().includes('comedy')).length;
    return [
      { value: '', label: 'All Episodes', badge: episodes.length },
      { value: 'daily', label: 'Daily Life', badge: dailyCount },
      { value: 'cringe', label: 'Cringe & Tease', badge: cringeCount },
      { value: 'comedy', label: 'Comedy Slapstick', badge: comedyCount },
    ];
  }, [episodes]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return episodes.filter((ep) => {
      if (weekFilter != null) {
        const epWeek = Number(ep.week || Math.floor((Math.max(1, Number(ep.day || 1)) - 1) / 7) + 1);
        if (epWeek !== Number(weekFilter)) return false;
      }
      if (statusFilter && ep.status !== statusFilter) return false;
      if (slotFilter && ep.slot !== slotFilter) return false;
      if (genreTab && !String(ep.genre || '').toLowerCase().includes(genreTab)) return false;
      if (q) {
        const hay = `${ep.episode_id} ${ep.title || ''} ${ep.hook_line || ''} ${ep.genre || ''} ${(ep.characters || []).join(' ')}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [episodes, search, statusFilter, slotFilter, genreTab, weekFilter]);

  return (
    <div className="space-y-5">
      <CardSpotlight className="p-4 space-y-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <AnimatedTabs tabs={genreTabs} value={genreTab} onChange={setGenreTab} />

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                id="catalog-search-input"
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search title, cast, hook..."
                className="rounded-xl border border-white/[0.12] bg-[#060A14] pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-orange-400/50 focus:outline-none"
              />
            </div>

            <select
              value={slotFilter}
              onChange={(e) => setSlotFilter(e.target.value)}
              className="rounded-xl border border-white/[0.12] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="">All Slots</option>
              <option value="morning_0900">09:00 · Daily Life</option>
              <option value="afternoon_1430">14:30 · Cringe/Tease</option>
              <option value="evening_2000">20:00 · Comedy</option>
            </select>

            <div className="inline-flex rounded-xl border border-white/[0.1] bg-[#060A14] p-0.5">
              <button
                type="button"
                onClick={() => setViewMode('table')}
                className={`rounded-lg p-1.5 ${viewMode === 'table' ? 'bg-white/10 text-white' : 'text-slate-400'}`}
                aria-label="Table view"
              >
                <List className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => setViewMode('grid')}
                className={`rounded-lg p-1.5 ${viewMode === 'grid' ? 'bg-white/10 text-white' : 'text-slate-400'}`}
                aria-label="Grid view"
              >
                <LayoutGrid className="h-3.5 w-3.5" />
              </button>
            </div>

            {(search || statusFilter || slotFilter || genreTab || weekFilter != null) && (
              <button
                type="button"
                onClick={() => {
                  setSearch('');
                  setStatusFilter('');
                  setSlotFilter('');
                  setGenreTab('');
                  onClearWeekFilter?.();
                }}
                className="inline-flex items-center gap-1 rounded-xl border border-white/[0.1] px-2.5 py-1.5 text-xs text-slate-300 hover:text-white"
              >
                <RotateCcw className="h-3 w-3" />
                <span>{weekFilter != null ? `Clear W${weekFilter}` : 'Reset'}</span>
              </button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {STATUS_CHIPS.map((c) => (
              <button
                key={c.label}
                type="button"
                onClick={() => setStatusFilter(c.value)}
                className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                  statusFilter === c.value
                    ? 'border-orange-400/40 bg-orange-500/20 text-orange-100'
                    : 'border-white/[0.08] bg-white/[0.03] text-slate-400 hover:text-slate-200'
                }`}
              >
                {c.label}
              </button>
            ))}
            {weekFilter != null && (
              <button
                type="button"
                onClick={onClearWeekFilter}
                className="inline-flex items-center gap-1 rounded-lg border border-orange-400/45 bg-orange-500/20 px-2.5 py-1 font-mono text-[11px] font-semibold text-orange-100 hover:bg-orange-500/30"
              >
                <span>Week {weekFilter}</span>
                <span aria-hidden="true">×</span>
              </button>
            )}
          </div>

          {/* Swap Slot Control (parity with Tiny Genius catalog) */}
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-[11px] text-slate-400">Swap slots:</span>
            <select
              value={swapA}
              onChange={(e) => setSwapA(e.target.value)}
              className="rounded-lg border border-white/[0.1] bg-[#060A14] px-2 py-1 text-[11px] text-slate-200"
            >
              <option value="">EP A</option>
              {episodes.map((e) => (
                <option key={e.episode_id} value={e.episode_id}>
                  EP{e.episode_id}
                </option>
              ))}
            </select>
            <select
              value={swapB}
              onChange={(e) => setSwapB(e.target.value)}
              className="rounded-lg border border-white/[0.1] bg-[#060A14] px-2 py-1 text-[11px] text-slate-200"
            >
              <option value="">EP B</option>
              {episodes.map((e) => (
                <option key={e.episode_id} value={e.episode_id}>
                  EP{e.episode_id}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!swapA || !swapB || swapA === swapB}
              onClick={() => {
                onSwapEpisodes(swapA, swapB);
                setSwapA('');
                setSwapB('');
              }}
              className="inline-flex items-center gap-1 rounded-lg border border-indigo-400/35 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-semibold text-indigo-200 disabled:opacity-40"
            >
              <ArrowLeftRight className="h-3 w-3" />
              <span>Swap</span>
            </button>
          </div>
        </div>
      </CardSpotlight>

      {viewMode === 'table' ? (
        <CardSpotlight className="overflow-hidden">
          <div className="contain-scroll overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-white/[0.08] bg-white/[0.02] font-mono text-[10px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th scope="col" className="px-4 py-3">EP</th>
                  <th scope="col" className="px-4 py-3">Schedule</th>
                  <th scope="col" className="px-4 py-3">Title &amp; Hook</th>
                  <th scope="col" className="px-4 py-3">Cast &amp; Playlist</th>
                  <th scope="col" className="px-4 py-3">Status</th>
                  <th scope="col" className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06]">
                {filtered.map((ep) => (
                  <tr
                    key={ep.episode_id}
                    onClick={() => onEditEpisode(ep)}
                    className="hover:bg-white/[0.03] cursor-pointer transition-colors"
                  >
                    <td className="px-4 py-3 font-mono font-bold text-orange-300">
                      #{String(ep.episode_id).padStart(2, '0')}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <div className="text-slate-200">{ep.scheduled_date}</div>
                      <div className="text-[10px] text-slate-400">{formatSlotShort(ep.slot)}</div>
                    </td>
                    <td className="px-4 py-3 max-w-md">
                      <div className="font-semibold text-white truncate">{ep.title}</div>
                      <div className="mt-0.5 text-[11px] text-slate-400 line-clamp-1">{ep.hook_line}</div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="text-slate-300">{(ep.characters || []).join(', ')}</div>
                      <div className="text-[10px] text-slate-400 truncate max-w-[180px]">
                        {ep.playlist_name || 'Zinker Comedy Shorts'}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <StatusPill status={ep.status} />
                      {(() => {
                        const safeYtUrl = safeHttpUrl(ep.youtube_url);
                        return safeYtUrl ? (
                          <a
                            href={safeYtUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={(e) => e.stopPropagation()}
                            className="ml-2 inline-flex items-center text-red-300 hover:text-red-200"
                          >
                            <ExternalLink className="h-3 w-3" />
                          </a>
                        ) : null;
                      })()}
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onEditEpisode(ep)}
                          className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-[11px] text-slate-200 hover:bg-white/[0.1]"
                        >
                          <SlidersHorizontal className="inline h-3 w-3 mr-1" />
                          Inspect
                        </button>
                        <button
                          type="button"
                          disabled={dispatching}
                          onClick={() => onRunEpisode(ep, false)}
                          className="rounded-lg border border-orange-400/35 bg-orange-500/15 px-2.5 py-1 text-[11px] font-semibold text-orange-200 hover:bg-orange-500/25"
                        >
                          <Play className="inline h-3 w-3 mr-1" />
                          Publish
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardSpotlight>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          {filtered.map((ep) => (
            <CardSpotlight
              key={ep.episode_id}
              onClick={() => onEditEpisode(ep)}
              spotlightColor="rgba(255, 107, 53, 0.16)"
              className="min-h-[280px] p-6 sm:p-7 flex flex-col cursor-pointer hover:border-orange-400/35 transition-colors"
            >
              <article className="flex flex-1 min-h-[224px] flex-col justify-between gap-4">
                <header className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-lg border border-orange-400/30 bg-orange-500/15 px-2.5 py-0.5 font-mono text-xs font-bold text-orange-300">
                        EP{String(ep.episode_id).padStart(2, '0')}
                      </span>
                      <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 text-[11px] font-medium text-slate-300">
                        {shortGenreName(ep.genre)}
                      </span>
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusPill status={ep.status} />
                      {(() => {
                        const safeYtUrl = safeHttpUrl(ep.youtube_url);
                        return safeYtUrl ? (
                          <a
                            href={safeYtUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            onClick={(e) => e.stopPropagation()}
                            aria-label={`Watch EP${ep.episode_id} on YouTube`}
                            className="inline-flex items-center rounded-lg border border-rose-400/30 bg-rose-500/15 p-1.5 text-rose-300 hover:text-rose-200"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        ) : null;
                      })()}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs text-slate-400">
                    <span>
                      {ep.scheduled_date} · {formatSlotShort(ep.slot)}
                    </span>
                    <span className="inline-flex items-center gap-1.5 text-slate-200">
                      <Film className={`h-3.5 w-3.5 ${ep.video_exists ? 'text-emerald-400' : 'text-slate-500'}`} />
                      {ep.video_exists ? 'MP4 Ready' : 'Not rendered'}
                    </span>
                  </div>
                </header>

                <div className="flex-1 space-y-2.5">
                  <h3 className="text-lg font-bold leading-snug text-white line-clamp-2">{ep.title}</h3>
                  <p className="text-sm leading-relaxed text-slate-300/90 line-clamp-3">
                    {ep.hook_line || ep.problem || 'No hook or premise drafted yet.'}
                  </p>
                </div>

                <footer
                  className="flex flex-wrap items-center justify-between gap-3 border-t border-white/[0.08] pt-4"
                  onClick={(e) => e.stopPropagation()}
                >
                  <div className="text-[11px] text-slate-400 truncate max-w-[220px]">
                    {(ep.characters || []).join(', ') || 'MainDoodle'}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onEditEpisode(ep)}
                      className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.05] px-3.5 py-2 text-xs font-semibold text-slate-100 hover:border-white/[0.22] hover:bg-white/[0.1] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
                    >
                      <SlidersHorizontal className="h-3.5 w-3.5 text-slate-300" />
                      <span>Inspect / Edit</span>
                    </button>
                    <button
                      type="button"
                      disabled={dispatching}
                      onClick={() => onRunEpisode(ep, false)}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-orange-500 to-amber-500 px-3.5 py-2 text-xs font-bold text-slate-950 shadow-[0_0_20px_-8px_rgba(255,107,53,0.75)] hover:brightness-110 disabled:opacity-50 transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-300"
                    >
                      <Play className="h-3.5 w-3.5 fill-current" />
                      <span>Publish</span>
                    </button>
                  </div>
                </footer>
              </article>
            </CardSpotlight>
          ))}
        </div>
      )}
    </div>
  );
}
