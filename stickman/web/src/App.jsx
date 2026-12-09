import React, { useCallback, useEffect, useState } from 'react';
import { Clock, Menu, RefreshCw } from 'lucide-react';
import Sidebar from './components/Sidebar';
import { NAV_ITEMS } from './data/nav';
import StorylineStudioView from './components/StorylineStudioView';
import OverviewView from './components/OverviewView';
import CatalogView from './components/CatalogView';
import BrainView from './components/BrainView';
import OrchestratorView from './components/OrchestratorView';
import SettingsView from './components/SettingsView';
import EpisodeInspectorDrawer from './components/EpisodeInspectorDrawer';
import { Spotlight } from './components/aceternity/Spotlight';
import { FloatingDock } from './components/aceternity/FloatingDock';
import { DEFAULT_ZINKER_BRAIN, DEMO_ZINKER_PLAYLISTS, DEMO_ZINKER_STATUS } from './data/defaults';
import {
  dispatchPipelineAction,
  fetchJobs,
  fetchPlaylistsLive,
  getDefaultConfig,
  persistConfig,
  saveContentBrain,
  saveEpisodeUpdate,
  swapEpisodes,
  syncStudioData,
} from './services/zinkerApi';
import { getIstClockDisplay } from './utils/formatters';

const VIEW_META = {
  storyline: {
    title: 'Storyline Studio · Instant Video & Publish',
    subtitle: 'Insert any storyline, draft beats & dialogue bubbles with AI, render 9:16 video & publish to YouTube/IG/FB',
  },
  overview: {
    title: 'Overview & Scale Metrics',
    subtitle: '2x/day production telemetry, queue runway, Daily (<20s) & Comedy Slapstick split',
  },
  catalog: {
    title: 'Catalog & Episode Studio',
    subtitle: 'Filter episodes, preview vertical renders, edit scripts, swap slots & publish',
  },
  brain: {
    title: 'AI Content Brain',
    subtitle: 'Hook frameworks, retention pacing (<20s vs comedy), banned clichés & directives',
  },
  orchestrator: {
    title: 'Orchestrator & Job Logs',
    subtitle: 'Run preflight, dry-runs, live slot renders, playlist sync & view terminal logs',
  },
  settings: {
    title: 'Channel Locks & Settings',
    subtitle: 'YouTube UC4t3..., Instagram, Facebook readiness & safe stickman/.env configuration',
  },
};

export default function App() {
  const [config, setConfig] = useState(() => getDefaultConfig());
  const [activeTab, setActiveTab] = useState('storyline');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const [statusData, setStatusData] = useState(() => structuredClone(DEMO_ZINKER_STATUS));
  const [playlistsData, setPlaylistsData] = useState(() => structuredClone(DEMO_ZINKER_PLAYLISTS));
  const [brainData, setBrainData] = useState(() => structuredClone(DEFAULT_ZINKER_BRAIN));
  const [overview, setOverview] = useState(null);
  const [localJobs, setLocalJobs] = useState([]);
  const [logs, setLogs] = useState({ events: [], tail: '' });
  const [runs, setRuns] = useState([]);
  const [fileSha, setFileSha] = useState(null);
  const [brainSha, setBrainSha] = useState(null);

  const [istClock, setIstClock] = useState(() => getIstClockDisplay());
  const [syncing, setSyncing] = useState(false);
  const [savingEpisode, setSavingEpisode] = useState(false);
  const [savingBrain, setSavingBrain] = useState(false);
  const [dispatching, setDispatching] = useState(false);
  const [lastSyncedAt, setLastSyncedAt] = useState('');
  const [editingEpisode, setEditingEpisode] = useState(null);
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

  const performSync = useCallback(
    async (silent = false, targetCfg = config) => {
      setSyncing(true);
      try {
        const res = await syncStudioData(targetCfg);
        setStatusData(res.statusData);
        setPlaylistsData(res.playlistsData);
        setBrainData(res.brainData);
        setOverview(res.overview);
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
  const meta = VIEW_META[activeTab] || VIEW_META.storyline;

  return (
    <div className="relative min-h-screen bg-[#050811] text-slate-100 flex">
      <div className="pointer-events-none fixed inset-0 bg-grid-subtle opacity-45" />
      <Spotlight className="-top-40 left-0 md:left-60 md:-top-20" fill="rgba(255, 107, 53, 0.16)" />

      <Sidebar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        mode={config.mode}
        connectedLabel={config.mode === 'local' ? config.localUrl : 'Zinker Studio'}
        episodeCount={episodes.length}
        dailyQuota={statusData?.daily_quota || 2}
      />

      <div className="relative z-10 flex-1 flex flex-col min-w-0">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b border-white/[0.08] bg-[#050811]/85 px-4 sm:px-6 backdrop-blur-xl">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.06] lg:hidden"
              aria-label="Open menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="min-w-0">
              <h1 className="truncate text-sm font-bold text-white sm:text-base">{meta.title}</h1>
              <p className="hidden sm:block truncate text-[11px] text-slate-400">{meta.subtitle}</p>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <span className="hidden md:inline-flex items-center gap-1.5 rounded-xl border border-white/[0.08] bg-white/[0.03] px-2.5 py-1.5 font-mono text-[11px] text-slate-300">
              <Clock className="h-3.5 w-3.5 text-orange-300" />
              <span>{istClock} IST</span>
            </span>
            <button
              type="button"
              disabled={syncing}
              onClick={() => performSync(false)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.1] bg-white/[0.05] px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-white/[0.1]"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
              <span className="hidden sm:inline">Sync</span>
            </button>
          </div>
        </header>

        <main className="flex-1 px-4 py-6 sm:px-6 pb-24 lg:pb-10 max-w-7xl w-full mx-auto">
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

          {activeTab === 'overview' && (
            <OverviewView
              episodes={episodes}
              playlistsData={playlistsData}
              dailyQuota={statusData?.daily_quota || 2}
              launchStartDate={statusData?.launch_start_date || '2026-12-08'}
              onEditEpisode={setEditingEpisode}
              onRunEpisode={(ep, dry) =>
                handleDispatch({ action: 'run_slot', slot: ep.slot, dry_run: dry ? 'true' : 'false' }, { episode_id: ep.episode_id })
              }
              onSyncPlaylists={() => handleDispatch({ action: 'sync_playlists', dry_run: 'false' })}
              onOpenStoryline={() => setActiveTab('storyline')}
              onOpenCatalogFilter={() => setActiveTab('catalog')}
              dispatching={dispatching}
            />
          )}

          {activeTab === 'catalog' && (
            <CatalogView
              episodes={episodes}
              onEditEpisode={setEditingEpisode}
              onRunEpisode={(ep, dry) =>
                handleDispatch({ action: 'run_slot', slot: ep.slot, dry_run: dry ? 'true' : 'false' }, { episode_id: ep.episode_id })
              }
              onSwapEpisodes={handleSwapEpisodes}
              dispatching={dispatching}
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
            />
          )}

          {activeTab === 'settings' && (
            <SettingsView
              config={config}
              overview={overview}
              onConnectAndSync={async (nextCfg) => {
                setConfig(nextCfg);
                persistConfig(nextCfg);
                await performSync(false, nextCfg);
              }}
              syncing={syncing}
              lastSyncedAt={lastSyncedAt}
              showToast={showToast}
            />
          )}
        </main>
      </div>

      <FloatingDock items={NAV_ITEMS} activeId={activeTab} onSelect={setActiveTab} />

      <EpisodeInspectorDrawer
        episode={editingEpisode}
        localUrl={config.localUrl}
        onClose={() => setEditingEpisode(null)}
        onSave={handleSaveEpisode}
        onRenderOnly={(ep) => handleDispatch({ action: 'render_only' }, { episode_id: ep.episode_id })}
        onRunPublish={(ep, dry) => handleDispatch({ action: 'run_slot', dry_run: dry ? 'true' : 'false' }, { episode_id: ep.episode_id })}
        saving={savingEpisode}
      />

      {toast && (
        <div
          className={`fixed bottom-20 right-5 z-50 max-w-sm rounded-xl border px-4 py-2.5 text-xs font-medium shadow-2xl backdrop-blur-xl lg:bottom-6 ${
            toast.kind === 'err'
              ? 'border-rose-500/40 bg-rose-950/90 text-rose-100'
              : 'border-emerald-500/40 bg-[#0A1424]/95 text-emerald-100'
          }`}
        >
          {toast.message}
        </div>
      )}
    </div>
  );
}
