import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { MotionConfig, motion as Motion } from 'framer-motion';
import { Clock, RefreshCw } from 'lucide-react';
import { Spotlight } from './components/aceternity/Spotlight';
import { FloatingDock } from './components/aceternity/FloatingDock';
import {
  DEFAULT_CONTENT_BRAIN,
  DEMO_ANALYTICS,
  DEMO_INSIGHTS_HISTORY,
  DEMO_PLAYLISTS,
  DEMO_RUNS,
  DEMO_STATUS_DATA,
  DEMO_STUDIO_CONFIG,
} from './data/defaults';

const OverviewView = lazy(() => import('./components/OverviewView'));
const InsightsView = lazy(() => import('./components/InsightsView'));
const CatalogView = lazy(() => import('./components/CatalogView'));
const BrainView = lazy(() => import('./components/BrainView'));
const OrchestratorView = lazy(() => import('./components/OrchestratorView'));
const SettingsView = lazy(() => import('./components/SettingsView'));
const LoginGate = lazy(() => import('./components/LoginGate'));
const EpisodeInspectorDrawer = lazy(() => import('./components/EpisodeInspectorDrawer'));
const CompanionCardsModal = lazy(() => import('./components/CompanionCardsModal'));

function StudioViewFallback() {
  return (
    <div className="flex min-h-[260px] flex-col items-center justify-center gap-2.5 rounded-2xl border border-white/[0.08] bg-[#0B101B]/75 p-8 text-slate-400">
      <RefreshCw className="h-5 w-5 animate-spin text-indigo-400" />
      <span className="font-mono text-xs">Loading Studio module...</span>
    </div>
  );
}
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
    title: 'Home · Upcoming Shorts',
    subtitle: 'Chronological publish queue & quick dispatch',
  },
  insights: {
    title: 'Insights & Charts',
    subtitle: 'KPIs, weekly velocity, pipeline breakdown, platform analytics & playlists',
  },
  orchestrator: {
    title: 'Schedule & Events',
    subtitle: 'Workflow dispatch, travel pre-schedules & telemetry runs',
  },
  catalog: {
    title: 'Catalog',
    subtitle: 'Inspect, filter, preview media & edit episode metadata',
  },
  brain: {
    title: 'Brain',
    subtitle: 'Hook frameworks, retention rules, directives & critic rubric',
  },
  settings: {
    title: 'Settings',
    subtitle: 'Supabase Cloud, GitHub API, Local Studio & token health',
  },
};

const TAB_SHORTCUTS = {
  1: 'overview',
  2: 'insights',
  3: 'orchestrator',
  4: 'catalog',
  5: 'brain',
  6: 'settings',
};

export default function App() {
  const [config, setConfig] = useState(() => getDefaultConfig());
  const [activeTab, setActiveTab] = useState('overview');

  const [statusData, setStatusData] = useState(() => structuredClone(DEMO_STATUS_DATA));
  const [playlistsData, setPlaylistsData] = useState(() => structuredClone(DEMO_PLAYLISTS));
  const [brainData, setBrainData] = useState(() => structuredClone(DEFAULT_CONTENT_BRAIN));
  const [analytics, setAnalytics] = useState(() => structuredClone(DEMO_ANALYTICS));
  const [insightsHistory, setInsightsHistory] = useState(() => structuredClone(DEMO_INSIGHTS_HISTORY));
  const [studioConfig, setStudioConfig] = useState(() => structuredClone(DEMO_STUDIO_CONFIG));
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
  const [companionCardsOpen, setCompanionCardsOpen] = useState(false);
  const [companionCardsWeek, setCompanionCardsWeek] = useState(1);
  const [catalogSeriesFilter, setCatalogSeriesFilter] = useState('');
  const [catalogWeekFilter, setCatalogWeekFilter] = useState('');
  const [toast, setToast] = useState(null);
  const [sbSession, setSbSession] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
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

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === 'Escape' && editingEpisode) {
        setEditingEpisode(null);
        return;
      }
      const tag = e.target?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target?.isContentEditable) {
        return;
      }
      if (TAB_SHORTCUTS[e.key]) {
        setActiveTab(TAB_SHORTCUTS[e.key]);
      } else if (e.key === '/') {
        e.preventDefault();
        setActiveTab('catalog');
        setTimeout(() => {
          document.getElementById('catalog-search-input')?.focus();
        }, 60);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [editingEpisode]);

  const performSync = useCallback(
    async (targetCfg = config, silent = false) => {
      setSyncing(true);
      try {
        const res = await syncStudioData(targetCfg);
        setStatusData(res.statusData);
        setPlaylistsData(res.playlistsData || structuredClone(DEMO_PLAYLISTS));
        setBrainData(res.brainData);
        setAnalytics(Array.isArray(res.analytics) ? res.analytics : []);
        setInsightsHistory(res.insightsHistory || null);
        setStudioConfig(res.studioConfig && typeof res.studioConfig === 'object' ? res.studioConfig : {});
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
      setAuthChecked(true);
      if (config.mode === 'supabase' && isCreatorSession(sess)) {
        performSync(config, true);
      } else if (config.mode === 'demo' && isCreatorSession(sess)) {
        const nextCfg = { ...config, mode: 'supabase' };
        setConfig(nextCfg);
        persistConfig(nextCfg);
        performSync(nextCfg, true);
      }
    });

    const unsubAuth = onSupabaseAuthChange((event, sess) => {
      setSbSession(sess);
      if (event === 'SIGNED_IN' && isCreatorSession(sess)) {
        setConfig((prev) => {
          if (prev.mode !== 'supabase') return prev;
          performSync(prev, true);
          return prev;
        });
      }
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
        } else if (table === 'episode_analytics' && payload.new) {
          setAnalytics((prev) => {
            const list = Array.isArray(prev) ? [...prev] : [];
            const row = payload.new;
            const idx = list.findIndex(
              (item) =>
                Number(item.episode_id) === Number(row.episode_id) &&
                String(item.platform) === String(row.platform)
            );
            if (idx >= 0) {
              list[idx] = { ...list[idx], ...row };
            } else {
              list.unshift(row);
            }
            return list;
          });
          setLastSyncedAt(getIstClockDisplay());
        } else if (table === 'studio_config' && payload.new?.config) {
          setStudioConfig(payload.new.config);
          setLastSyncedAt(getIstClockDisplay());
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
          ? `Saved Ep ${episodeId} to local tinygenius/data/episodes_status.json.`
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
          ? `Committed tinygenius/data/content_brain.json to ${config.branch}.`
          : config.mode === 'local'
          ? 'Saved AI Content Brain to local tinygenius/data/content_brain.json.'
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

  const episodes = Array.isArray(statusData?.episodes) ? statusData.episodes : [];
  const connectedLabel =
    config.mode === 'supabase'
      ? sbSession?.user?.email || 'tiny-genius-studio (ap-south-1)'
      : config.mode === 'github'
      ? `${config.owner}/${config.repo}`
      : config.mode === 'local'
      ? config.localUrl
      : 'Offline Fixture';

  const connectionPill =
    config.mode === 'supabase'
      ? realtimeStatus === 'SUBSCRIBED'
        ? {
            label: 'Realtime LIVE',
            dot: 'bg-emerald-400',
            cls: 'border-emerald-500/35 bg-emerald-500/12 text-emerald-200 hover:bg-emerald-500/20',
          }
        : {
            label: 'Supabase Live',
            dot: 'bg-emerald-400',
            cls: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200 hover:bg-emerald-500/20',
          }
      : config.mode === 'github'
      ? {
          label: 'GitHub API',
          dot: 'bg-sky-400',
          cls: 'border-sky-500/30 bg-sky-500/10 text-sky-200 hover:bg-sky-500/20',
        }
      : config.mode === 'local'
      ? {
          label: 'Local Studio',
          dot: 'bg-indigo-400',
          cls: 'border-indigo-500/30 bg-indigo-500/10 text-indigo-200 hover:bg-indigo-500/20',
        }
      : {
          label: 'Preview · Connect',
          dot: 'bg-amber-400',
          cls: 'border-amber-500/35 bg-amber-500/15 text-amber-200 hover:bg-amber-500/25',
        };

  const currentMeta = VIEW_META[activeTab] || VIEW_META.overview;

  if (config.mode === 'supabase' && !authChecked) {
    return (
      <MotionConfig reducedMotion="user">
        <div className="min-h-screen bg-[#050811] text-slate-300 flex flex-col items-center justify-center gap-3">
          <RefreshCw className="h-6 w-6 animate-spin text-indigo-400" />
          <p className="font-mono text-xs text-slate-400">Checking Tiny Genius creator session...</p>
        </div>
      </MotionConfig>
    );
  }

  if (config.mode === 'supabase' && !isCreatorSession(sbSession)) {
    return (
      <MotionConfig reducedMotion="user">
        <Suspense fallback={<StudioViewFallback />}>
          <LoginGate
            onAuthSuccess={handleSupabaseAuthSuccess}
            onSwitchMode={(targetMode) => {
              const nextCfg = { ...config, mode: targetMode };
              setConfig(nextCfg);
              persistConfig(nextCfg);
              performSync(nextCfg, false);
            }}
          />
        </Suspense>
      </MotionConfig>
    );
  }

  return (
    <MotionConfig reducedMotion="user">
      <div className="relative min-h-screen overflow-x-hidden bg-[#050811] text-slate-100 flex flex-col">
        {/* Aceternity Ambient Grid + Dual Radial Spotlights */}
        <div className="pointer-events-none fixed inset-0 bg-grid-subtle opacity-60 [mask-image:radial-gradient(ellipse_at_top,white_20%,transparent_75%)]" />
        <Spotlight className="-top-40 left-0 md:left-48 md:-top-20" fill="rgba(99, 102, 241, 0.24)" />
        <Spotlight className="top-16 right-0" fill="rgba(16, 185, 129, 0.14)" />

        <div className="relative z-10 flex-1 min-w-0 flex flex-col">
          {/* Sleek Single-Row Top Header */}
          <header className="no-print sticky top-0 z-30 h-14 border-b border-white/[0.08] bg-[#060913]/85 backdrop-blur-xl px-3 sm:px-6">
            <div className="mx-auto flex h-full max-w-[1440px] items-center justify-between gap-3">
              <div className="flex items-center gap-3 min-w-0">
                <button
                  type="button"
                  onClick={() => setActiveTab('overview')}
                  className="group flex items-center gap-2.5 shrink-0 rounded-xl pr-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400/70"
                  title="Tiny Genius Studio — Return to Home"
                >
                  <div className="relative h-8 w-8 overflow-hidden rounded-lg border border-indigo-400/35 bg-gradient-to-br from-indigo-500/25 to-emerald-500/20 shadow-[0_0_20px_-6px_rgba(99,102,241,0.65)] transition-transform duration-150 group-hover:scale-105">
                    <img
                      src="./brand/tiny_genius_avatar_icon.png"
                      alt="Tiny Genius"
                      className="h-full w-full object-cover"
                    />
                  </div>
                  <span className="hidden sm:inline bg-gradient-to-r from-white to-indigo-200 bg-clip-text text-xs font-bold tracking-tight text-transparent">
                    Tiny Genius
                  </span>
                </button>

                <span className="hidden sm:inline-block h-4 w-px bg-white/[0.1] shrink-0" />

                <div className="flex items-baseline gap-2.5 min-w-0">
                  <h1 className="truncate text-sm font-semibold tracking-tight text-white">
                    {currentMeta.title}
                  </h1>
                  <p className="hidden xl:block truncate text-xs text-slate-400">
                    {currentMeta.subtitle}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <div className="hidden lg:inline-flex min-h-[32px] items-center gap-1.5 rounded-lg border border-white/[0.09] bg-[#0B1120]/90 px-2.5 py-1 font-mono text-[11px] text-slate-300">
                  <Clock className="h-3.5 w-3.5 text-indigo-400" />
                  <span>IST {istClock}</span>
                </div>

                <button
                  type="button"
                  onClick={() => setActiveTab('settings')}
                  title={`Connection: ${connectedLabel} (Click to configure)`}
                  className={`inline-flex min-h-[32px] items-center gap-1.5 rounded-lg border px-2.5 py-1 font-mono text-[11px] font-medium transition-colors ${connectionPill.cls}`}
                >
                  <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${connectionPill.dot}`} />
                  <span className="truncate max-w-[110px] sm:max-w-none">{connectionPill.label}</span>
                </button>

                <button
                  type="button"
                  disabled={syncing}
                  onClick={() => performSync(config, false)}
                  aria-label="Sync studio data"
                  className="inline-flex min-h-[32px] items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#0B1120]/90 px-2.5 py-1 text-xs font-medium text-slate-200 hover:border-indigo-400/50 hover:bg-[#111B33] hover:text-white disabled:opacity-50 transition-colors"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
                  <span className="hidden sm:inline">{syncing ? 'Syncing' : 'Sync'}</span>
                </button>
              </div>
            </div>
          </header>

          {/* Full-Width Main Workspace (pb-28 prevents overlap with bottom Command Navigation Bar) */}
          <main className="no-print flex-1 p-4 sm:p-6 pb-28 max-w-[1440px] w-full mx-auto">
            <Motion.div
              key={activeTab}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            >
              <Suspense fallback={<StudioViewFallback />}>
                {activeTab === 'overview' && (
                  <OverviewView
                    episodes={episodes}
                    studioConfig={studioConfig}
                    runs={runs}
                    localJobs={localJobs}
                    onEditEpisode={setEditingEpisode}
                    onRunEpisode={handleRunEpisode}
                    onOpenInsights={() => setActiveTab('insights')}
                    onOpenOrchestrator={() => setActiveTab('orchestrator')}
                    onOpenCatalogFilter={(series = '', week = '') => {
                      setCatalogSeriesFilter(series);
                      setCatalogWeekFilter(week ? String(week) : '');
                      setActiveTab('catalog');
                    }}
                    onOpenSettings={() => setActiveTab('settings')}
                    dispatching={dispatching}
                  />
                )}

                {activeTab === 'insights' && (
                  <InsightsView
                    episodes={episodes}
                    playlistsData={playlistsData}
                    analytics={analytics}
                    insightsHistory={insightsHistory}
                    dailyQuota={studioConfig?.daily_quota || statusData?.daily_quota || 3}
                    onEditEpisode={setEditingEpisode}
                    onSyncPlaylists={() =>
                      handleDispatch({
                        action: 'sync_playlists',
                        day: '',
                        date: '',
                        slot: 'all',
                        schedule_days: '',
                        ig_schedule_mode: 'queue',
                        dry_run: 'false',
                      })
                    }
                    onOpenCatalogFilter={(series = '', week = '') => {
                      setCatalogSeriesFilter(series);
                      setCatalogWeekFilter(week ? String(week) : '');
                      setActiveTab('catalog');
                    }}
                    onOpenCompanionCards={(wk = 1) => {
                      setCompanionCardsWeek(Number(wk || 1));
                      setCompanionCardsOpen(true);
                    }}
                    onOpenOrchestrator={() => setActiveTab('orchestrator')}
                    dispatching={dispatching}
                  />
                )}

              {activeTab === 'catalog' && (
                <CatalogView
                  episodes={episodes}
                  initialSeriesFilter={catalogSeriesFilter}
                  initialWeekFilter={catalogWeekFilter}
                  onClearInitialSeries={() => setCatalogSeriesFilter('')}
                  onClearInitialWeek={() => setCatalogWeekFilter('')}
                  onEditEpisode={setEditingEpisode}
                  onRunEpisode={handleRunEpisode}
                  onOpenCompanionCards={(wk = 1) => {
                    setCompanionCardsWeek(Number(wk || 1));
                    setCompanionCardsOpen(true);
                  }}
                  dispatching={dispatching}
                />
              )}

              {activeTab === 'brain' && (
                <BrainView
                  brainData={brainData}
                  onSaveBrain={handleSaveBrain}
                  saving={savingBrain}
                  mode={config.mode}
                  episodes={episodes}
                  analytics={analytics}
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
                  studioConfig={studioConfig}
                  localJobs={localJobs}
                  runs={runs}
                  onConnectAndSync={handleConnectAndSync}
                  onForgetToken={handleForgetToken}
                  syncing={syncing}
                  lastSyncedAt={lastSyncedAt}
                  sbSession={sbSession}
                  realtimeStatus={realtimeStatus}
                  onSupabaseAuthSuccess={handleSupabaseAuthSuccess}
                />
              )}
            </Suspense>
          </Motion.div>
        </main>
      </div>

      {/* Responsive Bottom Command Navigation Bar (Mobile + Desktop) */}
      <FloatingDock
        activeId={activeTab}
        onSelect={setActiveTab}
        episodeCount={episodes.length}
        className="no-print"
      />

      {/* Slide-over Episode Inspector */}
      <Suspense fallback={null}>
        <EpisodeInspectorDrawer
          episode={editingEpisode}
          analytics={analytics}
          onClose={() => setEditingEpisode(null)}
          onSave={handleSaveEpisode}
          onRun={handleRunEpisode}
          mode={config.mode}
          localUrl={config.localUrl}
          saving={savingEpisode}
        />
      </Suspense>

      {/* Printable Weekly Parent/Teacher Companion Cards */}
      <Suspense fallback={null}>
        <CompanionCardsModal
          open={companionCardsOpen}
          onClose={() => setCompanionCardsOpen(false)}
          episodes={episodes}
          initialWeek={companionCardsWeek}
        />
      </Suspense>

        {/* Toast Notification (positioned cleanly above bottom dock) */}
        {toast && (
          <div
            role="status"
            className={`no-print fixed bottom-24 right-4 sm:right-6 z-50 max-w-md rounded-xl border px-4 py-3 text-xs font-medium shadow-2xl backdrop-blur-xl ${
              toast.kind === 'err'
                ? 'border-rose-500/40 bg-[#1B1016]/95 text-rose-200'
                : 'border-emerald-500/35 bg-[#0F1B1A]/95 text-emerald-200'
            }`}
          >
            {toast.message}
          </div>
        )}
      </div>
    </MotionConfig>
  );
}
