import React, { useMemo, useState } from 'react';
import {
  CalendarRange,
  CheckCircle2,
  ExternalLink,
  Image as ImageIcon,
  Layers,
  Package,
  Play,
  RefreshCw,
  Send,
  Terminal,
  X,
  Zap,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { IG_SCHEDULE_MODES, PIPELINE_ACTIONS, PIPELINE_SLOTS } from '../data/defaults';
import { fetchRunArtifacts } from '../services/studioApi';
import { getIstDateStr, safeHttpUrl } from '../utils/formatters';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';

function ExecutionModeToggle({
  isDryRun,
  onChange,
  liveLabel = 'Live Run',
  dryLabel = 'Dry Run',
  ariaLabel = 'Execution mode',
}) {
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className="grid grid-cols-2 rounded-xl border border-white/[0.1] bg-[#070B15] p-1 gap-1"
    >
      <button
        type="button"
        role="radio"
        aria-checked={!isDryRun}
        onClick={() => onChange(false)}
        className={`min-h-[34px] rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-all ${
          !isDryRun
            ? 'bg-indigo-500 text-white shadow-[0_0_16px_-4px_rgba(99,102,241,0.75)]'
            : 'text-slate-400 hover:text-slate-200'
        }`}
      >
        {liveLabel}
      </button>
      <button
        type="button"
        role="radio"
        aria-checked={isDryRun}
        onClick={() => onChange(true)}
        className={`min-h-[34px] rounded-lg px-2.5 py-1.5 text-xs font-semibold transition-all ${
          isDryRun
            ? 'bg-emerald-500/20 text-emerald-200 border border-emerald-400/40 shadow-[0_0_16px_-6px_rgba(16,185,129,0.5)]'
            : 'text-slate-400 hover:text-slate-200'
        }`}
      >
        {dryLabel}
      </button>
    </div>
  );
}

export default function OrchestratorView({
  episodes,
  runs,
  localJobs,
  config,
  dispatching,
  onDispatch,
  onRefreshRuns,
}) {
  const todayIso = getIstDateStr();

  // Single Episode / Poster state
  const [selectedEpId, setSelectedEpId] = useState(() =>
    episodes[0] ? String(episodes[0].episode_id) : ''
  );
  const [singleDryRun, setSingleDryRun] = useState(false);

  // Travel Pre-Scheduler state
  const [schedStartDate, setSchedStartDate] = useState(todayIso);
  const [schedDays, setSchedDays] = useState(3);
  const [schedIgMode, setSchedIgMode] = useState('queue');
  const [schedDryRun, setSchedDryRun] = useState(true);

  // Custom Pipeline Dispatcher state (all exact workflow_dispatch inputs)
  const [customAction, setCustomAction] = useState('run_slot');
  const [customSlot, setCustomSlot] = useState('all');
  const [customDay, setCustomDay] = useState('');
  const [customDate, setCustomDate] = useState(todayIso);
  const [customSchedDays, setCustomSchedDays] = useState('3');
  const [customIgMode, setCustomIgMode] = useState('queue');
  const [customDryRun, setCustomDryRun] = useState('false');

  // Inline feedback & expandable Artifacts / Job logs
  const [dispatchNotice, setDispatchNotice] = useState(null);
  const [refreshingRuns, setRefreshingRuns] = useState(false);
  const [artifactsByRun, setArtifactsByRun] = useState({});
  const [loadingArtifactsFor, setLoadingArtifactsFor] = useState(null);
  const [expandedJobId, setExpandedJobId] = useState(null);

  React.useEffect(() => {
    if (!selectedEpId && episodes.length) {
      setSelectedEpId(String(episodes[0].episode_id));
    }
  }, [episodes, selectedEpId]);

  const selectedEpisode = useMemo(
    () => episodes.find((e) => String(e.episode_id) === String(selectedEpId)) || null,
    [episodes, selectedEpId]
  );

  const clampedTravelDays = Math.max(1, Math.min(30, Number(schedDays || 3)));
  const isScheduleDaysAction = customAction === 'schedule_days';

  const recordNotice = (inputs, label) => {
    setDispatchNotice({
      label,
      action: inputs.action,
      dryRun: inputs.dry_run === 'true',
      time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
    });
  };

  const handleQuickAction = (action, dryRun = false, label = action) => {
    const inputs = {
      action,
      day: '',
      date: todayIso,
      slot: 'all',
      schedule_days: '',
      ig_schedule_mode: 'queue',
      dry_run: dryRun ? 'true' : 'false',
    };
    onDispatch(inputs);
    recordNotice(inputs, label);
  };

  const handleSingleEpisode = (action) => {
    if (!selectedEpisode) return;
    const inputs = {
      action,
      day: String(selectedEpisode.day),
      date: String(selectedEpisode.scheduled_date || todayIso),
      slot: String(selectedEpisode.slot || 'slot_1_0730'),
      schedule_days: '',
      ig_schedule_mode: 'queue',
      dry_run: action === 'generate_poster' ? 'false' : singleDryRun ? 'true' : 'false',
    };
    onDispatch(inputs, { episode_id: selectedEpisode.episode_id });
    recordNotice(
      inputs,
      `${action === 'generate_poster' ? 'Generate Poster' : 'Run Episode'} · Ep ${selectedEpisode.episode_id}`
    );
  };

  const handleTravelSchedule = (evt) => {
    evt.preventDefault();
    const inputs = {
      action: 'schedule_days',
      day: '',
      date: schedStartDate || todayIso,
      slot: 'all',
      schedule_days: String(clampedTravelDays),
      ig_schedule_mode: schedIgMode,
      dry_run: schedDryRun ? 'true' : 'false',
    };
    onDispatch(inputs);
    recordNotice(inputs, `Travel Pre-Schedule (${clampedTravelDays} days from ${inputs.date})`);
  };

  const handleCustomDispatch = (evt) => {
    evt.preventDefault();
    const inputs = {
      action: customAction,
      day: customDay.trim(),
      date: customDate.trim(),
      slot: customSlot,
      schedule_days: isScheduleDaysAction ? String(customSchedDays || '3') : '',
      ig_schedule_mode: customIgMode,
      dry_run: customDryRun,
    };
    onDispatch(inputs);
    recordNotice(inputs, `Custom dispatch: ${customAction} (${customSlot})`);
  };

  const handleRefreshClick = async () => {
    setRefreshingRuns(true);
    try {
      await onRefreshRuns();
    } finally {
      setRefreshingRuns(false);
    }
  };

  const toggleArtifacts = async (runId) => {
    if (artifactsByRun[runId]) {
      setArtifactsByRun((prev) => {
        const next = { ...prev };
        delete next[runId];
        return next;
      });
      return;
    }
    setLoadingArtifactsFor(runId);
    try {
      const arts = await fetchRunArtifacts(config, runId);
      setArtifactsByRun((prev) => ({ ...prev, [runId]: arts }));
    } catch (err) {
      setArtifactsByRun((prev) => ({ ...prev, [runId]: { error: err.message } }));
    } finally {
      setLoadingArtifactsFor(null);
    }
  };

  return (
    <div className="space-y-6">
      {dispatchNotice && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-100"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
            <span>
              Dispatched <strong>{dispatchNotice.label}</strong>{' '}
              <span className="font-mono text-[11px] text-emerald-300">
                ({dispatchNotice.dryRun ? 'dry_run=true' : 'live'}) · {dispatchNotice.time}
              </span>
            </span>
          </div>
          <button
            type="button"
            onClick={() => setDispatchNotice(null)}
            className="rounded-lg p-1 text-emerald-300 hover:bg-emerald-500/20"
            aria-label="Dismiss dispatch notification"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Top 3 Aceternity Spotlight Control Panels */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        {/* Quick Triggers */}
        <CardSpotlight
          spotlightColor="rgba(99, 102, 241, 0.22)"
          className="p-5 flex flex-col justify-between gap-4"
        >
          <div className="space-y-1">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Zap className="h-4 w-4 text-indigo-400" />
                <h2 className="text-sm font-semibold text-white">Quick Pipeline Triggers</h2>
              </div>
              <span className="rounded-md border border-indigo-400/25 bg-indigo-500/10 px-2 py-0.5 font-mono text-[10px] text-indigo-200">
                1-Click
              </span>
            </div>
            <p className="text-xs text-slate-400">
              Instant workflow dispatch on <code className="font-mono text-slate-300">tiny_genius_pipeline.yml</code>.
            </p>
          </div>

          <div className="space-y-2.5">
            <MovingBorderButton
              disabled={dispatching}
              onClick={() => handleQuickAction('run_catchup', false, 'Run Catch-Up Live')}
              containerClassName="w-full"
              className="min-h-[42px] justify-between px-3.5 py-2.5"
            >
              <span>Run Catch-Up Live</span>
              <span className="font-mono text-[10px] text-indigo-200">run_catchup</span>
            </MovingBorderButton>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('dry_run', true, 'Dry Run Today')}
              className="w-full min-h-[40px] flex items-center justify-between rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-xs font-medium text-emerald-200 hover:bg-emerald-500/20 disabled:opacity-50 transition-colors"
            >
              <span>Dry Run Today</span>
              <span className="font-mono text-[10px]">dry_run=true</span>
            </button>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('sync_playlists', false, 'Sync YouTube Playlists')}
              className="w-full min-h-[40px] flex items-center justify-between rounded-xl border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:bg-white/[0.07] disabled:opacity-50 transition-colors"
            >
              <span>Sync YouTube Playlists</span>
              <span className="font-mono text-[10px] text-slate-400">sync_playlists</span>
            </button>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('replenish_playlists', false, 'Replenish Low Playlists')}
              className="w-full min-h-[40px] flex items-center justify-between rounded-xl border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:bg-white/[0.07] disabled:opacity-50 transition-colors"
            >
              <span>Replenish Low Playlists</span>
              <span className="font-mono text-[10px] text-slate-400">replenish</span>
            </button>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('preflight', false, 'Preflight Diagnostics')}
              className="w-full min-h-[40px] flex items-center justify-between rounded-xl border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:bg-white/[0.07] disabled:opacity-50 transition-colors"
            >
              <span>Run Preflight Diagnostics</span>
              <span className="font-mono text-[10px] text-slate-400">preflight</span>
            </button>
          </div>
        </CardSpotlight>

        {/* Single Episode & Poster */}
        <CardSpotlight
          spotlightColor="rgba(56, 189, 248, 0.2)"
          className="p-5 flex flex-col justify-between gap-4"
        >
          <div className="space-y-1">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Play className="h-4 w-4 text-sky-400" />
                <h2 className="text-sm font-semibold text-white">Single Episode / Poster</h2>
              </div>
              {selectedEpisode && <StatusPill status={selectedEpisode.status} />}
            </div>
            <p className="text-xs text-slate-400">
              Target any episode by sequence, day, and slot for render or 1080×1920 cover poster.
            </p>
          </div>

          <div className="space-y-3.5">
            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">Select Episode</span>
              <select
                value={selectedEpId}
                onChange={(e) => setSelectedEpId(e.target.value)}
                className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 text-xs text-slate-100 focus:border-sky-400 focus:outline-none"
              >
                {episodes.map((e) => (
                  <option key={e.episode_id} value={String(e.episode_id)}>
                    #{e.sequence_no || e.episode_id} | D{e.day} {e.slot} | Ep {e.episode_id}: {e.title}
                  </option>
                ))}
              </select>
              {selectedEpisode && (
                <p className="font-mono text-[11px] text-slate-400 truncate">
                  {selectedEpisode.scheduled_date || todayIso} · {selectedEpisode.visual_mode || 'storybook_ai'} ·{' '}
                  {selectedEpisode.use_mascot ? 'Mascot ON' : 'Mascot OFF'}
                </p>
              )}
            </label>

            <div className="space-y-1.5">
              <span className="text-xs font-medium text-slate-300">Run Mode</span>
              <ExecutionModeToggle
                isDryRun={singleDryRun}
                onChange={setSingleDryRun}
                liveLabel="Live Render & Publish"
                dryLabel="Dry Run (Simulate)"
                ariaLabel="Single episode execution mode"
              />
              <p className="text-[11px] text-slate-500">
                {singleDryRun
                  ? 'Validates prompts and metadata without FFmpeg rendering or channel uploads.'
                  : 'Generates full 9:16 video, Whisper pop captions, and dispatches upload.'}
              </p>
            </div>

            <div className="grid grid-cols-2 gap-2.5 pt-1">
              <button
                type="button"
                disabled={dispatching || !selectedEpId}
                onClick={() => handleSingleEpisode('run_slot')}
                className="min-h-[42px] inline-flex items-center justify-center gap-1.5 rounded-xl bg-indigo-500 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-400 disabled:opacity-50 transition-colors"
              >
                <Play className="h-3.5 w-3.5" />
                <span>Run Episode</span>
              </button>
              <button
                type="button"
                disabled={dispatching || !selectedEpId}
                onClick={() => handleSingleEpisode('generate_poster')}
                className="min-h-[42px] inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/[0.12] bg-white/[0.04] px-3 py-2 text-xs font-medium text-slate-100 hover:border-sky-400/40 hover:bg-white/[0.08] disabled:opacity-50 transition-colors"
              >
                <ImageIcon className="h-3.5 w-3.5 text-sky-300" />
                <span>Generate Poster</span>
              </button>
            </div>
          </div>
        </CardSpotlight>

        {/* Travel Pre-Scheduler */}
        <CardSpotlight
          spotlightColor="rgba(245, 158, 11, 0.2)"
          className="p-5 flex flex-col justify-between gap-4"
        >
          <form onSubmit={handleTravelSchedule} className="flex h-full flex-col justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <CalendarRange className="h-4 w-4 text-amber-400" />
                  <h2 className="text-sm font-semibold text-white">Travel Pre-Scheduler (N Days)</h2>
                </div>
                <span className="rounded-md border border-amber-400/25 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] text-amber-200">
                  {clampedTravelDays * 3} slots
                </span>
              </div>
              <p className="text-xs text-slate-400">
                Batch-render &amp; pre-schedule upcoming 3x/day slots ahead of travel.
              </p>
            </div>

            <div className="space-y-3">
              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-slate-300">Start Date (IST)</span>
                <input
                  type="date"
                  value={schedStartDate}
                  onChange={(e) => setSchedStartDate(e.target.value)}
                  className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 font-mono text-xs text-slate-100 focus:border-amber-400 focus:outline-none"
                />
              </label>

              <div className="grid grid-cols-2 gap-2.5">
                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-300">Days Ahead (1–30)</span>
                  <input
                    type="number"
                    min={1}
                    max={30}
                    value={schedDays}
                    onChange={(e) => setSchedDays(e.target.value)}
                    className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 font-mono text-xs text-slate-100 focus:border-amber-400 focus:outline-none"
                  />
                </label>
                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-300">IG Schedule Mode</span>
                  <select
                    value={schedIgMode}
                    onChange={(e) => setSchedIgMode(e.target.value)}
                    className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 text-xs text-slate-100 focus:border-amber-400 focus:outline-none"
                  >
                    {IG_SCHEDULE_MODES.map((m) => (
                      <option key={m.value} value={m.value}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="space-y-1.5">
                <span className="text-xs font-medium text-slate-300">Schedule Execution</span>
                <ExecutionModeToggle
                  isDryRun={schedDryRun}
                  onChange={setSchedDryRun}
                  liveLabel="Live Batch Queue"
                  dryLabel="Dry Run First"
                  ariaLabel="Travel pre-schedule execution mode"
                />
              </div>

              <button
                type="submit"
                disabled={dispatching}
                className="w-full min-h-[42px] rounded-xl border border-amber-400/35 bg-amber-500/15 px-3.5 py-2 text-xs font-semibold text-amber-100 hover:bg-amber-500/25 disabled:opacity-50 transition-colors"
              >
                Dispatch Travel Pre-Schedule
              </button>
            </div>
          </form>
        </CardSpotlight>
      </div>

      {/* Full Workflow Dispatch Builder (All exact inputs from tiny_genius_pipeline.yml) */}
      <section className="studio-surface rounded-2xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <Layers className="h-4 w-4 text-indigo-400" />
            <div>
              <h2 className="text-sm font-semibold text-white">
                Custom Workflow Dispatch Builder
              </h2>
              <p className="text-xs text-slate-400">
                Full parameter matrix matching <code className="font-mono text-slate-300">.github/workflows/tiny_genius_pipeline.yml</code>
              </p>
            </div>
          </div>
          <span className="rounded-md border border-white/[0.08] bg-white/[0.04] px-2.5 py-1 font-mono text-[10px] text-slate-300">
            workflow_dispatch
          </span>
        </div>

        <form onSubmit={handleCustomDispatch} className="space-y-4">
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-12">
            <label className="block space-y-1.5 lg:col-span-3">
              <span className="text-[11px] font-medium text-slate-300">Action</span>
              <select
                value={customAction}
                onChange={(e) => setCustomAction(e.target.value)}
                className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#090D16] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                {PIPELINE_ACTIONS.map((a) => (
                  <option key={a.value} value={a.value}>
                    {a.value} — {a.label}
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1.5 lg:col-span-3">
              <span className="text-[11px] font-medium text-slate-300">Target Slot</span>
              <select
                value={customSlot}
                onChange={(e) => setCustomSlot(e.target.value)}
                className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#090D16] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                {PIPELINE_SLOTS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.value} ({s.time})
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1.5 lg:col-span-2">
              <span className="text-[11px] font-medium text-slate-300">Day (1–30)</span>
              <input
                type="text"
                value={customDay}
                onChange={(e) => setCustomDay(e.target.value)}
                placeholder="optional"
                className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#090D16] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1.5 lg:col-span-2">
              <span className="text-[11px] font-medium text-slate-300">Date (IST)</span>
              <input
                type="date"
                value={customDate}
                onChange={(e) => setCustomDate(e.target.value)}
                className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#090D16] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1.5 lg:col-span-2">
              <span
                className={`text-[11px] font-medium ${
                  isScheduleDaysAction ? 'text-slate-300' : 'text-slate-500'
                }`}
              >
                schedule_days
              </span>
              <input
                type="text"
                value={customSchedDays}
                onChange={(e) => setCustomSchedDays(e.target.value)}
                disabled={!isScheduleDaysAction}
                placeholder={isScheduleDaysAction ? '3' : 'N/A'}
                title={
                  isScheduleDaysAction
                    ? 'Number of days ahead to batch-schedule'
                    : 'Active only when action is schedule_days'
                }
                className={`w-full min-h-[40px] rounded-xl border px-3 py-2 font-mono text-xs focus:outline-none ${
                  isScheduleDaysAction
                    ? 'border-white/[0.12] bg-[#090D16] text-slate-100 focus:border-indigo-400'
                    : 'border-white/[0.06] bg-[#070B15]/60 text-slate-500 cursor-not-allowed opacity-60'
                }`}
              />
            </label>
          </div>

          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-12 items-end pt-1 border-t border-white/[0.06]">
            <label className="block space-y-1.5 lg:col-span-3">
              <span className="text-[11px] font-medium text-slate-300">IG Schedule Mode</span>
              <select
                value={customIgMode}
                onChange={(e) => setCustomIgMode(e.target.value)}
                className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#090D16] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                {IG_SCHEDULE_MODES.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>

            <div className="space-y-1.5 lg:col-span-3">
              <span className="text-[11px] font-medium text-slate-300">Execution Mode</span>
              <ExecutionModeToggle
                isDryRun={customDryRun === 'true'}
                onChange={(isDry) => setCustomDryRun(isDry ? 'true' : 'false')}
                liveLabel="Live"
                dryLabel="Dry Run"
                ariaLabel="Custom workflow execution mode"
              />
            </div>

            <div className="lg:col-span-4 rounded-xl border border-white/[0.07] bg-[#070B15]/80 px-3.5 py-2.5 text-[11px] text-slate-400">
              <span className="text-slate-500">Payload preview: </span>
              <code className="font-mono text-indigo-200">
                {customAction} · {customSlot} · {customDryRun === 'true' ? 'dry' : 'live'}
                {isScheduleDaysAction ? ` · ${customSchedDays || 3}d` : ''}
              </code>
            </div>

            <div className="lg:col-span-2 flex justify-end">
              <MovingBorderButton
                type="submit"
                disabled={dispatching}
                containerClassName="w-full"
                className="min-h-[42px] w-full px-4 py-2"
              >
                <Send className="h-3.5 w-3.5" />
                <span>{dispatching ? 'Dispatching...' : 'Dispatch'}</span>
              </MovingBorderButton>
            </div>
          </div>
        </form>
      </section>

      {/* Runs & Artifacts Monitor (or Local Jobs) */}
      <section className="studio-surface rounded-2xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-white">
              {config.mode === 'local'
                ? 'Local Studio Execution Jobs'
                : config.mode === 'supabase' && !config.pat
                ? 'Supabase Realtime Pipeline Telemetry'
                : 'GitHub Actions Runs & Artifacts'}
            </h2>
            <p className="text-xs text-slate-400">
              {config.mode === 'local'
                ? 'Live background worker logs from local tinygenius/dashboard/server.py'
                : config.mode === 'supabase' && !config.pat
                ? 'Live streamed events from public.pipeline_runs via Supabase Realtime'
                : 'Inspect workflow status and download rendered MP4s, cover posters, and run logs.'}
            </p>
          </div>
          <HoverBorderGradient
            type="button"
            disabled={refreshingRuns}
            onClick={handleRefreshClick}
            className="min-h-[38px] px-3.5 py-1.5"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshingRuns ? 'animate-spin' : ''}`} />
            <span>{refreshingRuns ? 'Refreshing...' : 'Refresh Runs'}</span>
          </HoverBorderGradient>
        </div>

        {config.mode === 'local' || (config.mode === 'supabase' && !config.pat) ? (
          <div className="space-y-2.5">
            {!localJobs.length ? (
              <div className="rounded-xl border border-dashed border-white/[0.12] bg-[#070B15]/50 p-6 text-center text-xs text-slate-400">
                {config.mode === 'supabase'
                  ? 'No pipeline_runs telemetry events logged yet. Trigger a quick action above to stream live events.'
                  : 'No local jobs launched in this session yet. Use Quick Triggers or Single Episode above to start one.'}
              </div>
            ) : (
              localJobs.map((job) => {
                const open = expandedJobId === job.job_id;
                const ts = job.started_at || job.created_at || '';
                const subtitle =
                  job.command ||
                  `${job.episode_id ? `Ep ${job.episode_id}` : 'global'}${job.slot ? ` [${job.slot}]` : ''}${
                    job.duration_sec != null ? ` · ${job.duration_sec}s` : ''
                  }`;
                const logBody =
                  job.output_tail ||
                  (job.details ? JSON.stringify(job.details, null, 2) : '(waiting for output...)');
                return (
                  <div key={job.job_id} className="studio-elevated rounded-xl p-3.5 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-white">
                            {job.action}
                          </span>
                          <span className="font-mono text-[11px] text-slate-400">
                            #{job.job_id}
                          </span>
                        </div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                          {ts} · {subtitle}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <StatusPill status={job.status} />
                        <button
                          type="button"
                          onClick={() => setExpandedJobId(open ? null : job.job_id)}
                          className="min-h-[34px] inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:text-white transition-colors"
                        >
                          <Terminal className="h-3.5 w-3.5 text-indigo-300" />
                          <span>{open ? 'Hide Log' : 'View Log'}</span>
                        </button>
                      </div>
                    </div>
                    {open && (
                      <pre className="max-h-60 overflow-auto rounded-lg border border-white/[0.06] bg-[#060913] p-3 font-mono text-[11px] text-slate-300">
                        {logBody}
                      </pre>
                    )}
                  </div>
                );
              })
            )}
          </div>
        ) : (
          <div className="space-y-2.5">
            {!runs.length ? (
              <div className="rounded-xl border border-dashed border-white/[0.12] bg-[#070B15]/50 p-6 text-center text-xs text-slate-400">
                Connect your GitHub repository in Settings to load live workflow runs and artifacts.
              </div>
            ) : (
              runs.map((r) => {
                const stateVal = r.conclusion || r.status;
                const arts = artifactsByRun[r.id];
                return (
                  <div key={r.id} className="studio-elevated rounded-xl p-3.5 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-indigo-300">
                            #{r.run_number}
                          </span>
                          <span className="truncate text-xs font-medium text-white">
                            {r.display_title || r.name}
                          </span>
                        </div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                          {r.event} · {r.created_at}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 shrink-0">
                        <StatusPill status={stateVal} />
                        {config.mode === 'github' && (
                          <button
                            type="button"
                            disabled={loadingArtifactsFor === r.id}
                            onClick={() => toggleArtifacts(r.id)}
                            className="min-h-[34px] inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:text-white disabled:opacity-50 transition-colors"
                          >
                            <Package className="h-3.5 w-3.5 text-indigo-300" />
                            <span>
                              {loadingArtifactsFor === r.id
                                ? 'Loading...'
                                : arts
                                ? 'Hide Artifacts'
                                : 'Artifacts'}
                            </span>
                          </button>
                        )}
                        {safeHttpUrl(r.html_url) && (
                          <a
                            href={safeHttpUrl(r.html_url)}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="min-h-[34px] inline-flex items-center gap-1.5 rounded-lg border border-white/[0.12] bg-[#0B1120] px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:text-white transition-colors"
                          >
                            <span>GitHub</span>
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        )}
                      </div>
                    </div>

                    {arts && (
                      <div className="flex flex-wrap gap-2 border-t border-white/[0.08] pt-2.5">
                        {arts.error ? (
                          <span className="text-xs text-rose-300">Artifact error: {arts.error}</span>
                        ) : arts.length === 0 ? (
                          <span className="text-xs text-slate-400">No artifacts attached to this run.</span>
                        ) : (
                          arts.map((a) => {
                            const mb = (a.size_in_bytes / (1024 * 1024)).toFixed(2);
                            const link = safeHttpUrl(`${r.html_url || ''}#artifacts`);
                            if (!link) return null;
                            return (
                              <a
                                key={a.id}
                                href={link}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-400/25 bg-indigo-500/10 px-3 py-1.5 font-mono text-[11px] text-indigo-200 hover:bg-indigo-500/20 transition-colors"
                              >
                                <Package className="h-3.5 w-3.5" />
                                <span>
                                  {a.name} ({mb} MB)
                                </span>
                              </a>
                            );
                          })
                        )}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}
      </section>
    </div>
  );
}
