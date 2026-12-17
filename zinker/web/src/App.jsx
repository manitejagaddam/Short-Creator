import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { AnimatePresence, MotionConfig, motion as Motion } from 'framer-motion';
import { Clock, RefreshCw } from 'lucide-react';
import { ZinkerBrandMark } from './components/Sidebar';
import { NAV_ITEMS } from './data/nav';
import EpisodeInspectorDrawer from './components/EpisodeInspectorDrawer';
import { Spotlight } from './components/aceternity/Spotlight';
import { FloatingDock } from './components/aceternity/FloatingDock';
import { DEFAULT_ZINKER_BRAIN, DEMO_ZINKER_PLAYLISTS, DEMO_ZINKER_STATUS } from './data/defaults';
import {
  buildFallbackInsights,
  dispatchPipelineAction,
  fetchJobs,
  fetchPlaylistsLive,
  getDefaultConfig,
  persistConfig,
  saveContentBrain,
  saveEpisodeUpdate,
  swapEpisodes,
  syncInsightsLive,
  syncStudioData,
} from './services/zinkerApi';
import { getIstClockDisplay } from './utils/formatters';

const StorylineStudioView = lazy(() => import('./components/StorylineStudioView'));
const OverviewView = lazy(() => import('./components/OverviewView'));
const InsightsView = lazy(() => import('./components/InsightsView'));
const CatalogView = lazy(() => import('./components/CatalogView'));
const BrainView = lazy(() => import('./components/BrainView'));
const OrchestratorView = lazy(() => import('./components/OrchestratorView'));
const SettingsView = lazy(() => import('./components/SettingsView'));

const VIEW_META = {
  overview: {
    title: 'Upcoming Shorts',
    subtitle: 'Next scheduled Zinker Shorts in IST & quick launch to Schedule',
  },
  insights: {
    title: 'Insights & Analytics',
    subtitle: 'KPIs, weekly velocity, pipeline ring, platform reach & AI hook insights',
  },
  orchestrator: {
    title: 'Schedule & Events',
    subtitle: 'Run preflight, dry-runs, live slot renders, playlist sync & job logs',
  },
  storyline: {
    title: 'Storyline Studio',
    subtitle: 'Draft beats & dialogue bubbles with AI, render 9:16 video & publish',
  },
  catalog: {
    title: 'Catalog & Studio',
    subtitle: 'Filter episodes, preview vertical renders, edit scripts, swap slots & publish',
  },
  brain: {
    title: 'AI Content Brain',
    subtitle: 'Hook frameworks, retention pacing, banned clichés & series directives',
  },
  settings: {
    title: 'Channel Locks & Settings',
    subtitle: 'YouTube, Instagram, Facebook readiness & safe zinker/.env configuration',
  },
};

export default function App() {
  const [config, setConfig] = useState(() => getDefaultConfig());
  const [activeTab, setActiveTab] = useState('overview');

  const [statusData, setStatusData] = useState(() => structuredClone(DEMO_ZINKER_STATUS));
  const [playlistsData, setPlaylistsData] = useState(() => structuredClone(DEMO_ZINKER_PLAYLISTS));
  const [brainData, setBrainData] = useState(() => structuredClone(DEFAULT_ZINKER_BRAIN));
  const [insightsData, setInsightsData] = useState(() =>
    buildFallbackInsights(DEMO_ZINKER_STATUS.episodes, DEFAULT_ZINKER_BRAIN)
  );
  const [overview, setOverview] = useState(null);
  const [studioConfig, setStudioConfig] = useState({});
  const [localJobs, setLocalJobs] = useState([]);
  const [logs, setLogs] = useState({ events: [], tail: '' });
  const [runs, setRuns] = useState([]);
  const [fileSha, setFileSha] = useState(null);
  const [brainSha, setBrainSha] = useState(null);

  const [istClock, setIstClock] = useState(() => getIstClockDisplay());
  const [syncing, setSyncing] = useState(false);
  const [syncingInsights, setSyncingInsights] = useState(false);
  const [savingEpisode, setSavingEpisode] = useState(false);
  const [savingBrain, setSavingBrain] = useState(false);
  const [dispatching, setDispatching] = useState(false);
  const [lastSyncedAt, setLastSyncedAt] = useState('');
  const [editingEpisode, setEditingEpisode] = useState(null);
  const [catalogWeekFilter, setCatalogWeekFilter] = useState(null);
  const [toast, setToast] = useState(null);

  const showToast = useCallback((message, kind = 'ok') => {
    setToast({ message, kind, id: Date.now() });
  }, []);

  useEffect(() => {
    if (!toast) return undefined;
    const t = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    const t = setInterval(() => setIstClock(getIstClockDisplay()), 30000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    if (!editingEpisode) return undefined;
    const handleEsc = (e) => {
      if (e.key === 'Escape') {
        setEditingEpisode(null);
      }
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [editingEpisode]);

  const performSync = useCallback(
    async (silent = false, targetCfg = config) => {
      setSyncing(true);
      try {
        const res = await syncStudioData(targetCfg);
        setStatusData(res.statusData);
        setPlaylistsData(res.playlistsData);
        setBrainData(res.brainData);
        setInsightsData(
          res.insightsData || buildFallbackInsights(res.statusData?.episodes, res.brainData)
        );
        setOverview(res.overview);
        setStudioConfig(res.studioConfig || {});
        setLocalJobs(res.localJobs || []);
        setLogs(res.logs || { events: [], tail: '' });
        setRuns(res.runs || []);
        setFileSha(res.fileSha);
        setBrainSha(res.brainSha);
        setLastSyncedAt(getIstClockDisplay());
        if (!silent) {
          showToast(`Synced ${res.statusData?.episodes?.length || 0} Zinker episodes.`);
        }
      } catch (err) {
        if (!silent) showToast(`Sync failed: ${err.message}`, 'err');
      } finally {
        setSyncing(false);
      }
    },
    [config, showToast]
  );

  useEffect(() => {
    performSync(true, config);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleRefreshJobs = useCallback(async () => {
    try {
      const jobs = await fetchJobs(config);
      setLocalJobs(jobs);
    } catch {
      // ignore
    }
  }, [config]);

  const handleRefreshPlaylistsLive = useCallback(async () => {
    try {
      const pl = await fetchPlaylistsLive(config);
      setPlaylistsData(pl);
      showToast(`Fetched ${(pl.youtube_playlists || pl.playlists || []).length} Zinker playlists.`);
    } catch (err) {
      showToast(`Playlist fetch failed: ${err.message}`, 'err');
    }
  }, [config, showToast]);

  const handleSyncInsights = useCallback(async () => {
    setSyncingInsights(true);
    try {
      const res = await syncInsightsLive(config);
      if (res.insights) setInsightsData(res.insights);
      if (res.brain) setBrainData((prev) => ({ ...prev, ...res.brain }));
      showToast('Synced live YouTube, Instagram & Facebook insights.');
    } catch (err) {
      showToast(`Live insights sync failed: ${err.message}`, 'err');
    } finally {
      setSyncingInsights(false);
    }
  }, [config, showToast]);

  const handleSaveEpisode = async (epId, patch) => {
    setSavingEpisode(true);
    try {
      const res = await saveEpisodeUpdate(config, statusData, fileSha, epId, patch);
      setStatusData(res.statusData);
      if (res.fileSha !== undefined) setFileSha(res.fileSha);
      setEditingEpisode(res.episode);
      showToast(`Saved EP${epId} changes.`);
    } catch (err) {
      showToast(`Save failed: ${err.message}`, 'err');
    } finally {
      setSavingEpisode(false);
    }
  };

  const handleSwapEpisodes = async (epA, epB) => {
    try {
      await swapEpisodes(config, epA, epB);
      await performSync(true);
      showToast(`Swapped schedule slots between EP${epA} and EP${epB}.`);
    } catch (err) {
      showToast(`Swap failed: ${err.message}`, 'err');
    }
  };

  const handleSaveBrain = async (nextBrain) => {
    setSavingBrain(true);
    try {
      const res = await saveContentBrain(config, nextBrain, brainSha);
      setBrainData(res.brainData);
      if (res.brainSha !== undefined) setBrainSha(res.brainSha);
      showToast('Saved Zinker AI Content Brain.');
    } catch (err) {
      showToast(`Save brain failed: ${err.message}`, 'err');
    } finally {
      setSavingBrain(false);
    }
  };

  const handleDispatch = async (inputs, extra = {}) => {
    setDispatching(true);
    try {
      const res = await dispatchPipelineAction(config, inputs, extra);
      if (res.job) {
        setLocalJobs((prev) => [res.job, ...prev]);
        showToast(`Started Zinker job #${res.job.job_id}: ${inputs.action}`);
      } else if (res.simulatedRun) {
        setRuns((prev) => [res.simulatedRun, ...prev]);
        showToast(`Simulated: ${inputs.action}`);
      } else {
        showToast(`Dispatched GitHub Action: ${inputs.action}`);
      }
    } catch (err) {
      showToast(`Dispatch failed: ${err.message}`, 'err');
    } finally {
      setDispatching(false);
    }
  };

  const episodes = Array.isArray(statusData?.episodes) ? statusData.episodes : [];
  const meta = VIEW_META[activeTab] || VIEW_META.overview;

  return (
    <MotionConfig reducedMotion="user">
      <div className="relative min-h-screen bg-[#050811] text-slate-100 flex flex-col">
        <div className="pointer-events-none fixed inset-0 bg-grid-subtle opacity-40" />
        <Spotlight className="-top-40 left-0 md:left-60 md:-top-20" fill="rgba(255, 107, 53, 0.14)" />

        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-4 border-b border-white/[0.08] bg-[#050811]/85 px-4 sm:px-6 backdrop-blur-xl">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setActiveTab('overview')}
              className="flex items-center gap-2.5 shrink-0 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
              aria-label="Go to Zinker Home"
            >
              <div className="h-8 w-8 overflow-hidden rounded-xl border border-orange-400/40 shadow-[0_0_16px_-6px_rgba(255,107,53,0.6)]">
                <ZinkerBrandMark className="h-full w-full" />
              </div>
              <span className="hidden sm:inline bg-gradient-to-r from-white to-orange-200 bg-clip-text text-sm font-bold tracking-tight text-transparent">
                Zinker Studio
              </span>
            </button>

            <span className="hidden sm:inline text-slate-700">/</span>

            <div className="min-w-0">
              <h1 className="truncate text-sm font-semibold text-white">{meta.title}</h1>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <span className="hidden md:inline-flex items-center gap-1.5 rounded-xl border border-white/[0.08] bg-white/[0.03] px-2.5 py-1 font-mono text-[11px] text-slate-300">
              <Clock className="h-3.5 w-3.5 text-orange-300" />
              <span>{istClock} IST</span>
            </span>
            <button
              type="button"
              disabled={syncing}
              onClick={() => performSync(false)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.1] bg-white/[0.05] px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/[0.1] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
              <span className="hidden sm:inline">Sync</span>
            </button>
          </div>
        </header>

        <main className="relative z-10 flex-1 px-4 py-6 sm:px-6 pb-28 max-w-7xl w-full mx-auto">
          <Suspense fallback={<p role="status">Loading Studio module...</p>}>
          <AnimatePresence mode="wait">
            <Motion.div
              key={activeTab}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              {activeTab === 'overview' && (
                <OverviewView
                  episodes={episodes}
                  studioConfig={studioConfig}
                  brainData={brainData}
                  onEditEpisode={setEditingEpisode}
                  onRunEpisode={(ep, dry) =>
                    handleDispatch(
                      { action: 'run_slot', slot: ep.slot, dry_run: dry ? 'true' : 'false' },
                      { episode_id: ep.episode_id }
                    )
                  }
                  onOpenInsights={() => setActiveTab('insights')}
                  onOpenSchedule={() => setActiveTab('orchestrator')}
                  onOpenStoryline={() => setActiveTab('storyline')}
                  onOpenCatalogFilter={() => setActiveTab('catalog')}
                  dispatching={dispatching}
                />
              )}

              {activeTab === 'insights' && (
                <InsightsView
                  episodes={episodes}
                  statusData={statusData}
                  overview={overview}
                  insightsData={insightsData}
                  brainData={brainData}
                  playlistsData={playlistsData}
                  onSelectWeek={(wk) => {
                    setCatalogWeekFilter(wk);
                    setActiveTab('catalog');
                  }}
                  onEditEpisode={setEditingEpisode}
                  onSyncInsights={handleSyncInsights}
                  onSyncPlaylists={() => handleDispatch({ action: 'sync_playlists', dry_run: 'false' })}
                  syncingInsights={syncingInsights}
                  dispatching={dispatching}
                />
              )}

              {activeTab === 'storyline' && (
                <StorylineStudioView
                  config={config}
                  episodes={episodes}
                  playlistsData={playlistsData}
                  uploaders={overview?.uploaders}
                  localJobs={localJobs}
                  onSyncAll={performSync}
                  onRefreshPlaylistsLive={handleRefreshPlaylistsLive}
                  onRefreshJobs={handleRefreshJobs}
                  showToast={showToast}
                />
              )}

              {activeTab === 'catalog' && (
                <CatalogView
                  episodes={episodes}
                  onEditEpisode={setEditingEpisode}
                  onRunEpisode={(ep, dry) =>
                    handleDispatch(
                      { action: 'run_slot', slot: ep.slot, dry_run: dry ? 'true' : 'false' },
                      { episode_id: ep.episode_id }
                    )
                  }
                  onSwapEpisodes={handleSwapEpisodes}
                  dispatching={dispatching}
                  weekFilter={catalogWeekFilter}
                  onClearWeekFilter={() => setCatalogWeekFilter(null)}
                />
              )}

              {activeTab === 'brain' && (
                <BrainView brainData={brainData} onSaveBrain={handleSaveBrain} saving={savingBrain} />
              )}

              {activeTab === 'orchestrator' && (
                <OrchestratorView
                  episodes={episodes}
                  localJobs={localJobs}
                  logs={logs}
                  runs={runs}
                  dispatching={dispatching}
                  onDispatch={handleDispatch}
                  onRefreshJobs={handleRefreshJobs}
                  mode={config.mode}
                />
              )}

              {activeTab === 'settings' && (
                <SettingsView
                  config={config}
                  overview={overview}
                  onConnectAndSync={async (nextCfg) => {
                    const cleanCfg = nextCfg.mode === 'github' ? nextCfg : { ...nextCfg, pat: '' };
                    setConfig(cleanCfg);
                    persistConfig(cleanCfg);
                    await performSync(false, cleanCfg);
                  }}
                  syncing={syncing}
                  lastSyncedAt={lastSyncedAt}
                  showToast={showToast}
                />
              )}
            </Motion.div>
          </AnimatePresence>
          </Suspense>
        </main>

        <FloatingDock items={NAV_ITEMS} activeId={activeTab} onSelect={setActiveTab} />

        <EpisodeInspectorDrawer
          episode={editingEpisode}
          localUrl={config.localUrl}
          onClose={() => setEditingEpisode(null)}
          onSave={handleSaveEpisode}
          onRenderOnly={(ep) => handleDispatch({ action: 'render_only' }, { episode_id: ep.episode_id })}
          onRunPublish={(ep, dry) =>
            handleDispatch({ action: 'run_slot', dry_run: dry ? 'true' : 'false' }, { episode_id: ep.episode_id })
          }
          saving={savingEpisode}
        />

        {toast && (
          <div
            role="status"
            aria-live="polite"
            className={`fixed bottom-24 right-5 z-50 max-w-sm rounded-xl border px-4 py-2.5 text-xs font-medium shadow-2xl backdrop-blur-xl ${
              toast.kind === 'err'
                ? 'border-rose-500/40 bg-rose-950/90 text-rose-100'
                : 'border-emerald-500/40 bg-[#0A1424]/95 text-emerald-100'
            }`}
          >
            {toast.message}
          </div>
        )}
      </div>
    </MotionConfig>
  );
}
