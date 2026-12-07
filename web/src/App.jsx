import React, { useCallback, useEffect, useState } from 'react';
import { motion as Motion } from 'framer-motion';
import { Clock, Menu, RefreshCw, Settings2 } from 'lucide-react';
import Sidebar from './components/Sidebar';
import OverviewView from './components/OverviewView';
import CatalogView from './components/CatalogView';
import BrainView from './components/BrainView';
import OrchestratorView from './components/OrchestratorView';
import SettingsView from './components/SettingsView';
import EpisodeInspectorDrawer from './components/EpisodeInspectorDrawer';
import { Spotlight } from './components/aceternity/Spotlight';
import { FloatingDock } from './components/aceternity/FloatingDock';
import {
  DEFAULT_CONTENT_BRAIN,
  DEMO_PLAYLISTS,
  DEMO_RUNS,
  DEMO_STATUS_DATA,
} from './data/defaults';
import {
  clearStoredPat,
  dispatchPipelineAction,
  fetchWorkflowRuns,
  getDefaultConfig,
  persistConfig,
  saveContentBrain,
  saveEpisodeUpdate,
  syncStudioData,
} from './services/studioApi';
import {
  getSupabaseSession,
  isCreatorSession,
  onSupabaseAuthChange,
  subscribeSupabaseRealtime,
} from './services/supabaseClient';
import { getIstClockDisplay, getIstDateStr } from './utils/formatters';

const VIEW_META = {
  overview: {
    title: 'Overview & Scale Metrics',
    subtitle: '6x/day production telemetry, weekly queue runway & series track distribution',
  },
  catalog: {
    title: 'Catalog & Episode Studio',
    subtitle: 'Inspect, filter, preview media, and sync episode scripts, schedules & SEO metadata',
  },
  brain: {
    title: 'AI Content Brain',
    subtitle: 'Hook frameworks, retention rules, series visual directives & critic rubric',
  },
  orchestrator: {
    title: 'Cloud Orchestrator & Travel Scheduler',
    subtitle: 'Dispatch GitHub Actions workflows, travel pre-schedules & inspect telemetry runs',
  },
  settings: {
    title: 'Connection & Settings',
    subtitle: 'Configure Supabase Cloud (Live), GitHub API, Local Studio, or Offline Preview mode',
  },
};

export default function App() {
  const [config, setConfig] = useState(() => getDefaultConfig());
  const [activeTab, setActiveTab] = useState('overview');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const [statusData, setStatusData] = useState(() => structuredClone(DEMO_STATUS_DATA));
  const [playlistsData, setPlaylistsData] = useState(() => structuredClone(DEMO_PLAYLISTS));
  const [brainData, setBrainData] = useState(() => structuredClone(DEFAULT_CONTENT_BRAIN));
  const [runs, setRuns] = useState(() => structuredClone(DEMO_RUNS));
  const [localJobs, setLocalJobs] = useState([]);
  const [fileSha, setFileSha] = useState(null);
  const [brainSha, setBrainSha] = useState(null);

  const [istClock, setIstClock] = useState(() => getIstClockDisplay());
  const [syncing, setSyncing] = useState(false);
  const [savingEpisode, setSavingEpisode] = useState(false);
  const [savingBrain, setSavingBrain] = useState(false);
  const [dispatching, setDispatching] = useState(false);
  const [lastSyncedAt, setLastSyncedAt] = useState('');

  const [editingEpisode, setEditingEpisode] = useState(null);
  const [catalogSeriesFilter, setCatalogSeriesFilter] = useState('');
  const [toast, setToast] = useState(null);
  const [sbSession, setSbSession] = useState(null);
  const [realtimeStatus, setRealtimeStatus] = useState('IDLE');

  const showToast = useCallback((message, kind = 'ok') => {
    setToast({ message, kind, id: Date.now() });
  }, []);

  useEffect(() => {
    if (!toast) return undefined;
    const t = setTimeout(() => setToast(null), 5500);
    return () => clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    const t = setInterval(() => setIstClock(getIstClockDisplay()), 30000);
    return () => clearInterval(t);
  }, []);

  const performSync = useCallback(
    async (targetCfg = config, silent = false) => {
      setSyncing(true);
      try {
        const res = await syncStudioData(targetCfg);
        setStatusData(res.statusData);
        setPlaylistsData(res.playlistsData);
        setBrainData(res.brainData);
        setFileSha(res.fileSha);
        setBrainSha(res.brainSha);
        setRuns(res.runs || []);
        setLocalJobs(res.localJobs || []);
        setLastSyncedAt(getIstClockDisplay());
        if (!silent) {
          const epCount = res.statusData?.episodes?.length || 0;
          showToast(
            targetCfg.mode === 'demo'
              ? `Loaded Offline Preview (${epCount} episodes)`
              : `Synced ${epCount} episodes via ${
                  targetCfg.mode === 'supabase'
                    ? 'Supabase Cloud (Postgres)'
                    : targetCfg.mode === 'github'
                    ? 'GitHub Cloud API'
                    : 'Local Studio API'
                }.`
          );
        }
      } catch (err) {
        showToast(`Sync failed: ${err.message}`, 'err');
      } finally {
        setSyncing(false);
      }
    },
    [config, showToast]
  );

  useEffect(() => {
    let active = true;
    getSupabaseSession().then((sess) => {
      if (!active) return;
      setSbSession(sess);
      if (config.mode === 'supabase' && isCreatorSession(sess)) {
        performSync(config, true);
      } else if (config.mode === 'demo' && isCreatorSession(sess)) {
        const nextCfg = { ...config, mode: 'supabase' };
        setConfig(nextCfg);
        persistConfig(nextCfg);
        performSync(nextCfg, true);
      }
    });

    const unsubAuth = onSupabaseAuthChange((_event, sess) => {
      setSbSession(sess);
    });

    if (config.mode === 'github' && config.pat) {
      performSync(config, true);
    } else if (config.mode === 'local') {
      performSync(config, true);
    }
    return () => {
      active = false;
      unsubAuth();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (config.mode !== 'supabase' || !isCreatorSession(sbSession)) {
      setRealtimeStatus('IDLE');
      return undefined;
    }

    const unsubRt = subscribeSupabaseRealtime(
      (table, payload) => {
        if (table === 'episodes' && payload.new) {
          setStatusData((prev) => {
            const eps = Array.isArray(prev?.episodes) ? [...prev.episodes] : [];
            const idx = eps.findIndex((e) => Number(e.episode_id) === Number(payload.new.episode_id));
            if (idx >= 0) {
              eps[idx] = { ...eps[idx], ...payload.new };
            } else {
              eps.push(payload.new);
              eps.sort((a, b) => Number(a.sequence_no || 0) - Number(b.sequence_no || 0));
            }
            return { ...prev, episodes: eps };
          });
          setLastSyncedAt(getIstClockDisplay());
        } else if (table === 'content_brain' && payload.new) {
          setBrainData((prev) => ({ ...prev, ...payload.new }));
          setLastSyncedAt(getIstClockDisplay());
        } else if (table === 'pipeline_runs' && payload.new) {
          const r = payload.new;
          setLocalJobs((prev) => [
            {
              job_id: `sb-${r.id}`,
              action: r.event_type,
              episode_id: r.episode_id,
              slot: r.slot,
              status: r.status === 'ok' ? 'completed' : r.status === 'error' ? 'failed' : r.status,
              created_at: r.created_at,
              duration_sec: r.duration_sec,
              details: r.details,
            },
            ...prev.slice(0, 24),
          ]);
        } else if (table === 'playlists' && payload.new) {
          performSync(config, true);
        }
      },
      (status) => setRealtimeStatus(status)
    );

    return () => unsubRt();
  }, [config, sbSession, performSync]);

  const handleSupabaseAuthSuccess = async (targetMode = 'supabase') => {
    const sess = await getSupabaseSession();
    setSbSession(sess);
    const nextCfg = { ...config, mode: targetMode };
    setConfig(nextCfg);
    persistConfig(nextCfg);
    await performSync(nextCfg, false);
  };

  const handleConnectAndSync = async (nextCfg) => {
    const cleaned = {
      ...nextCfg,
      owner: (nextCfg.owner || 'manitejagaddam').trim(),
      repo: (nextCfg.repo || 'tiny-genius-shorts').trim(),
      branch: (nextCfg.branch || 'main').trim(),
      localUrl: (nextCfg.localUrl || 'http://127.0.0.1:8787').trim(),
      pat: (nextCfg.pat || '').trim(),
    };
    setConfig(cleaned);
    persistConfig(cleaned);
    await performSync(cleaned, false);
  };

  const handleForgetToken = () => {
    clearStoredPat();
    const nextCfg = { ...config, pat: '', mode: 'demo' };
    setConfig(nextCfg);
    persistConfig(nextCfg);
    performSync(nextCfg, true);
    showToast('PAT removed from browser localStorage. Switched to Offline Preview.');
  };

  const handleSaveEpisode = async (episodeId, patch) => {
    setSavingEpisode(true);
    try {
      const res = await saveEpisodeUpdate(config, statusData, fileSha, episodeId, patch);
      setStatusData(res.statusData);
      if (res.fileSha !== undefined) setFileSha(res.fileSha);
      setEditingEpisode(null);
      showToast(
        config.mode === 'supabase'
          ? `Saved Ep ${episodeId} live to Supabase Postgres.`
          : config.mode === 'github'
          ? `Committed Ep ${episodeId} updates to ${config.branch}.`
          : config.mode === 'local'
          ? `Saved Ep ${episodeId} to local data/episodes_status.json.`
          : `Updated Ep ${episodeId} in preview session.`
      );
    } finally {
      setSavingEpisode(false);
    }
  };

  const handleSaveBrain = async (nextBrain) => {
    setSavingBrain(true);
    try {
      const res = await saveContentBrain(config, nextBrain, brainSha);
      setBrainData(res.brainData);
      if (res.brainSha !== undefined) setBrainSha(res.brainSha);
      showToast(
        config.mode === 'supabase'
          ? 'Saved AI Content Brain live to Supabase Postgres.'
          : config.mode === 'github'
          ? `Committed data/content_brain.json to ${config.branch}.`
          : config.mode === 'local'
          ? 'Saved AI Content Brain to local data/content_brain.json.'
          : 'Saved AI Content Brain in preview session.'
      );
    } catch (err) {
      showToast(`Failed to save Content Brain: ${err.message}`, 'err');
    } finally {
      setSavingBrain(false);
    }
  };

  const handleRefreshRuns = async () => {
    try {
      const data = await fetchWorkflowRuns(config);
      if (config.mode === 'local') {
        setLocalJobs(data);
      } else {
        setRuns(data);
      }
    } catch (err) {
      showToast(`Refresh failed: ${err.message}`, 'err');
    }
  };

  const handleDispatch = async (inputs, extra = {}) => {
    setDispatching(true);
    try {
      const res = await dispatchPipelineAction(config, inputs, extra);
      if (res.mode === 'demo' && res.simulatedRun) {
        setRuns((prev) => [res.simulatedRun, ...prev]);
        showToast(`Preview dispatch simulated: ${inputs.action} (dry_run=${inputs.dry_run}).`);
      } else if (res.mode === 'local' && res.job) {
        setLocalJobs((prev) => [res.job, ...prev]);
        showToast(`Started local job: ${inputs.action} (#${res.job.job_id}).`);
        setTimeout(handleRefreshRuns, 1500);
      } else {
        showToast(`Dispatched GitHub Action: ${inputs.action} (dry_run=${inputs.dry_run}).`);
        setTimeout(handleRefreshRuns, 2200);
      }
    } catch (err) {
      showToast(`Dispatch failed: ${err.message}`, 'err');
    } finally {
      setDispatching(false);
    }
  };

  const handleRunEpisode = (ep, dryRun = false) => {
    handleDispatch(
      {
        action: 'run_slot',
        day: String(ep.day),
        date: String(ep.scheduled_date || getIstDateStr()),
        slot: String(ep.slot || 'slot_1_0730'),
        schedule_days: '',
        ig_schedule_mode: 'queue',
        dry_run: dryRun ? 'true' : 'false',
      },
      { episode_id: ep.episode_id }
    );
  };

  const handleSyncPlaylists = () => {
    handleDispatch({
      action: 'sync_playlists',
      day: '',
      date: getIstDateStr(),
      slot: 'all',
      schedule_days: '',
      ig_schedule_mode: 'queue',
      dry_run: 'false',
    });
  };

  const episodes = Array.isArray(statusData?.episodes) ? statusData.episodes : [];
  const connectedLabel =
    config.mode === 'supabase'
      ? sbSession?.user?.email || 'tiny-genius-studio (ap-south-1)'
      : config.mode === 'github'
      ? `${config.owner}/${config.repo}`
      : config.mode === 'local'
      ? config.localUrl
      : 'Offline Fixture';

  const currentMeta = VIEW_META[activeTab] || VIEW_META.overview;

  return (
    <div className="relative min-h-screen overflow-x-hidden bg-[#050811] text-slate-100 flex">
      {/* Aceternity Ambient Grid + Dual Radial Spotlights */}
      <div className="pointer-events-none fixed inset-0 bg-grid-subtle opacity-60 [mask-image:radial-gradient(ellipse_at_top,white_20%,transparent_75%)]" />
      <Spotlight className="-top-40 left-0 md:left-48 md:-top-20" fill="rgba(99, 102, 241, 0.24)" />
      <Spotlight className="top-16 right-0" fill="rgba(16, 185, 129, 0.14)" />

      <Sidebar
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        mode={config.mode}
        connectedLabel={connectedLabel}
        episodeCount={episodes.length}
        dailyQuota={statusData?.daily_quota || 6}
      />

      <div className="relative z-10 flex-1 min-w-0 flex flex-col">
        {/* Top Console Header */}
        <header className="sticky top-0 z-30 h-16 border-b border-white/[0.08] bg-[#060913]/80 backdrop-blur-xl px-4 sm:px-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="lg:hidden rounded-xl border border-white/[0.1] bg-[#0B1120] p-2 text-slate-300 hover:text-white"
              aria-label="Open menu"
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="min-w-0">
              <h1 className="truncate text-sm sm:text-base font-semibold tracking-tight text-white">
                {currentMeta.title}
              </h1>
              <p className="hidden sm:block truncate text-xs text-slate-400">
                {currentMeta.subtitle}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <div className="hidden md:inline-flex items-center gap-1.5 rounded-xl border border-white/[0.09] bg-[#0B1120]/90 px-3 py-1.5 font-mono text-[11px] text-slate-300">
              <Clock className="h-3.5 w-3.5 text-indigo-400" />
              <span>IST {istClock}</span>
            </div>

            {config.mode === 'supabase' && realtimeStatus === 'SUBSCRIBED' && (
              <div className="hidden sm:inline-flex items-center gap-1.5 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-1.5 font-mono text-[11px] text-emerald-300">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                <span>Realtime LIVE</span>
              </div>
            )}

            {config.mode === 'demo' && (
              <button
                type="button"
                onClick={() => setActiveTab('settings')}
                className="inline-flex items-center gap-1.5 rounded-xl border border-amber-500/35 bg-amber-500/15 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/25"
              >
                <Settings2 className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Connect Live</span>
              </button>
            )}

            <button
              type="button"
              disabled={syncing}
              onClick={() => performSync(config, false)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/[0.1] bg-[#0B1120]/90 px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-400/45 hover:text-white disabled:opacity-50 transition-colors"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
              <span>Sync</span>
            </button>
          </div>
        </header>

        {/* Main Workspace */}
        <main className="flex-1 p-4 sm:p-6 pb-24 max-w-[1440px] w-full mx-auto">
          <Motion.div
            key={activeTab}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.22, ease: 'easeOut' }}
          >
          {activeTab === 'overview' && (
            <OverviewView
              episodes={episodes}
              playlistsData={playlistsData}
              dailyQuota={statusData?.daily_quota || 6}
              launchStartDate={statusData?.launch_start_date || '2026-12-07'}
              onEditEpisode={setEditingEpisode}
              onRunEpisode={handleRunEpisode}
              onSyncPlaylists={handleSyncPlaylists}
              onOpenCatalogFilter={(series) => {
                setCatalogSeriesFilter(series);
                setActiveTab('catalog');
              }}
              dispatching={dispatching}
            />
          )}

          {activeTab === 'catalog' && (
            <CatalogView
              episodes={episodes}
              initialSeriesFilter={catalogSeriesFilter}
              onClearInitialSeries={() => setCatalogSeriesFilter('')}
              onEditEpisode={setEditingEpisode}
              onRunEpisode={handleRunEpisode}
              dispatching={dispatching}
            />
          )}

          {activeTab === 'brain' && (
            <BrainView
              brainData={brainData}
              onSaveBrain={handleSaveBrain}
              saving={savingBrain}
              mode={config.mode}
            />
          )}

          {activeTab === 'orchestrator' && (
            <OrchestratorView
              episodes={episodes}
              runs={runs}
              localJobs={localJobs}
              config={config}
              dispatching={dispatching}
              onDispatch={handleDispatch}
              onRefreshRuns={handleRefreshRuns}
            />
          )}

          {activeTab === 'settings' && (
            <SettingsView
              config={config}
              onConnectAndSync={handleConnectAndSync}
              onForgetToken={handleForgetToken}
              syncing={syncing}
              lastSyncedAt={lastSyncedAt}
              sbSession={sbSession}
              realtimeStatus={realtimeStatus}
              onSupabaseAuthSuccess={handleSupabaseAuthSuccess}
            />
          )}
          </Motion.div>
        </main>
      </div>

      {/* Aceternity Floating Dock */}
      <FloatingDock activeId={activeTab} onSelect={setActiveTab} />

      {/* Slide-over Episode Inspector */}
      <EpisodeInspectorDrawer
        episode={editingEpisode}
        onClose={() => setEditingEpisode(null)}
        onSave={handleSaveEpisode}
        onRun={handleRunEpisode}
        mode={config.mode}
        localUrl={config.localUrl}
        saving={savingEpisode}
      />

      {/* Toast Notification */}
      {toast && (
        <div
          role="status"
          className={`fixed bottom-20 right-5 z-50 max-w-md rounded-xl border px-4 py-3 text-xs font-medium shadow-2xl ${
            toast.kind === 'err'
              ? 'border-rose-500/40 bg-[#1B1016] text-rose-200'
              : 'border-emerald-500/35 bg-[#0F1B1A] text-emerald-200'
          }`}
        >
          {toast.message}
        </div>
      )}
    </div>
  );
}
