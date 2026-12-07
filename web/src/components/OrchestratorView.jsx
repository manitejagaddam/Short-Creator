import React, { useState } from 'react';
import {
  CalendarRange,
  ExternalLink,
  Image as ImageIcon,
  Layers,
  Package,
  Play,
  RefreshCw,
  Terminal,
  Zap,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { IG_SCHEDULE_MODES, PIPELINE_ACTIONS, PIPELINE_SLOTS } from '../data/defaults';
import { fetchRunArtifacts } from '../services/studioApi';
import { getIstDateStr } from '../utils/formatters';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { MovingBorderButton } from './aceternity/MovingBorder';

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

  // Expandable Artifacts / Job logs
  const [artifactsByRun, setArtifactsByRun] = useState({});
  const [loadingArtifactsFor, setLoadingArtifactsFor] = useState(null);
  const [expandedJobId, setExpandedJobId] = useState(null);

  React.useEffect(() => {
    if (!selectedEpId && episodes.length) {
      setSelectedEpId(String(episodes[0].episode_id));
    }
  }, [episodes, selectedEpId]);

  const handleQuickAction = (action, dryRun = false) => {
    onDispatch({
      action,
      day: '',
      date: todayIso,
      slot: 'all',
      schedule_days: '',
      ig_schedule_mode: 'queue',
      dry_run: dryRun ? 'true' : 'false',
    });
  };

  const handleSingleEpisode = (action) => {
    const ep = episodes.find((e) => String(e.episode_id) === String(selectedEpId));
    if (!ep) return;
    onDispatch(
      {
        action,
        day: String(ep.day),
        date: String(ep.scheduled_date || todayIso),
        slot: String(ep.slot || 'slot_1_0730'),
        schedule_days: '',
        ig_schedule_mode: 'queue',
        dry_run: action === 'generate_poster' ? 'false' : singleDryRun ? 'true' : 'false',
      },
      { episode_id: ep.episode_id }
    );
  };

  const handleTravelSchedule = (evt) => {
    evt.preventDefault();
    const clampedDays = Math.max(1, Math.min(30, Number(schedDays || 3)));
    onDispatch({
      action: 'schedule_days',
      day: '',
      date: schedStartDate || todayIso,
      slot: 'all',
      schedule_days: String(clampedDays),
      ig_schedule_mode: schedIgMode,
      dry_run: schedDryRun ? 'true' : 'false',
    });
  };

  const handleCustomDispatch = (evt) => {
    evt.preventDefault();
    onDispatch({
      action: customAction,
      day: customDay.trim(),
      date: customDate.trim(),
      slot: customSlot,
      schedule_days: customAction === 'schedule_days' ? String(customSchedDays || '3') : '',
      ig_schedule_mode: customIgMode,
      dry_run: customDryRun,
    });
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
      {/* Top 3 Aceternity Spotlight Control Panels */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        {/* Quick Triggers */}
        <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.22)" className="p-5 flex flex-col justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <Zap className="h-4 w-4 text-indigo-400" />
              <h2 className="text-sm font-semibold text-white">Quick Pipeline Triggers</h2>
            </div>
            <p className="text-xs text-slate-400">
              One-click execution on <code className="font-mono text-slate-300">tiny_genius_pipeline.yml</code>.
            </p>
          </div>

          <div className="space-y-2.5">
            <MovingBorderButton
              disabled={dispatching}
              onClick={() => handleQuickAction('run_catchup', false)}
              containerClassName="w-full"
              className="justify-between px-3.5 py-2.5"
            >
              <span>Run Catch-Up Live</span>
              <span className="font-mono text-[10px] text-indigo-200">run_catchup</span>
            </MovingBorderButton>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('dry_run', true)}
              className="w-full flex items-center justify-between rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2 text-xs font-medium text-emerald-200 hover:bg-emerald-500/20 disabled:opacity-50"
            >
              <span>Dry Run Today</span>
              <span className="font-mono text-[10px]">dry_run=true</span>
            </button>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('sync_playlists', false)}
              className="w-full flex items-center justify-between rounded-xl border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 disabled:opacity-50"
            >
              <span>Sync YouTube Playlists</span>
              <span className="font-mono text-[10px] text-slate-400">sync_playlists</span>
            </button>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('replenish_playlists', false)}
              className="w-full flex items-center justify-between rounded-xl border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 disabled:opacity-50"
            >
              <span>Replenish Low Playlists</span>
              <span className="font-mono text-[10px] text-slate-400">replenish</span>
            </button>
            <button
              type="button"
              disabled={dispatching}
              onClick={() => handleQuickAction('preflight', false)}
              className="w-full flex items-center justify-between rounded-xl border border-white/[0.1] bg-white/[0.04] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/40 disabled:opacity-50"
            >
              <span>Run Preflight Diagnostics</span>
              <span className="font-mono text-[10px] text-slate-400">preflight</span>
            </button>
          </div>
        </CardSpotlight>

        {/* Single Episode & Poster */}
        <section className="studio-surface rounded-xl p-5 flex flex-col justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <Play className="h-4 w-4 text-sky-400" />
              <h2 className="text-sm font-semibold text-slate-100">Single Episode / Poster</h2>
            </div>
            <p className="text-xs text-slate-400">
              Target any episode by sequence, day, and slot for render or 1080×1920 poster generation.
            </p>
          </div>

          <div className="space-y-3">
            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">Select Episode</span>
              <select
                value={selectedEpId}
                onChange={(e) => setSelectedEpId(e.target.value)}
                className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                {episodes.map((e) => (
                  <option key={e.episode_id} value={String(e.episode_id)}>
                    #{e.sequence_no || e.episode_id} | D{e.day} {e.slot} | Ep {e.episode_id}: {e.title}
                  </option>
                ))}
              </select>
            </label>

            <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={singleDryRun}
                onChange={(e) => setSingleDryRun(e.target.checked)}
                className="rounded border-slate-500 bg-slate-900 text-indigo-500"
              />
              Dry Run only (skip FFmpeg render &amp; upload)
            </label>

            <div className="grid grid-cols-2 gap-2 pt-1">
              <button
                type="button"
                disabled={dispatching || !selectedEpId}
                onClick={() => handleSingleEpisode('run_slot')}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-500 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-400 disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" />
                Run Episode
              </button>
              <button
                type="button"
                disabled={dispatching || !selectedEpId}
                onClick={() => handleSingleEpisode('generate_poster')}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-400/20 bg-[#161F30] px-3 py-2 text-xs font-medium text-slate-200 hover:border-slate-400/40 disabled:opacity-50"
              >
                <ImageIcon className="h-3.5 w-3.5" />
                Poster
              </button>
            </div>
          </div>
        </section>

        {/* Travel Pre-Scheduler */}
        <form onSubmit={handleTravelSchedule} className="studio-surface rounded-xl p-5 flex flex-col justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <CalendarRange className="h-4 w-4 text-amber-400" />
              <h2 className="text-sm font-semibold text-slate-100">Travel Pre-Scheduler (N Days)</h2>
            </div>
            <p className="text-xs text-slate-400">
              Batch-render &amp; pre-schedule upcoming 6x/day slots ahead of travel.
            </p>
          </div>

          <div className="space-y-3">
            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">Start Date (IST)</span>
              <input
                type="date"
                value={schedStartDate}
                onChange={(e) => setSchedStartDate(e.target.value)}
                className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <div className="grid grid-cols-2 gap-2.5">
              <label className="block space-y-1">
                <span className="text-xs font-medium text-slate-300">Days Ahead (N)</span>
                <input
                  type="number"
                  min={1}
                  max={30}
                  value={schedDays}
                  onChange={(e) => setSchedDays(e.target.value)}
                  className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-xs font-medium text-slate-300">IG Schedule Mode</span>
                <select
                  value={schedIgMode}
                  onChange={(e) => setSchedIgMode(e.target.value)}
                  className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                >
                  {IG_SCHEDULE_MODES.map((m) => (
                    <option key={m.value} value={m.value}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                checked={schedDryRun}
                onChange={(e) => setSchedDryRun(e.target.checked)}
                className="rounded border-slate-500 bg-slate-900 text-indigo-500"
              />
              Dry Run simulation first
            </label>

            <button
              type="submit"
              disabled={dispatching}
              className="w-full rounded-lg border border-amber-400/30 bg-amber-500/15 px-3.5 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-50"
            >
              Dispatch Travel Pre-Schedule
            </button>
          </div>
        </form>
      </div>

      {/* Full Workflow Dispatch Builder (All exact inputs from tiny_genius_pipeline.yml) */}
      <section className="studio-surface rounded-xl p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Layers className="h-4 w-4 text-indigo-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Custom Workflow Dispatch Builder
              </h2>
              <p className="text-xs text-slate-400">
                Full parameter matrix matching <code className="font-mono text-slate-300">.github/workflows/tiny_genius_pipeline.yml</code>
              </p>
            </div>
          </div>
        </div>

        <form onSubmit={handleCustomDispatch} className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-7 items-end">
          <label className="block space-y-1">
            <span className="text-[11px] font-medium text-slate-400">action</span>
            <select
              value={customAction}
              onChange={(e) => setCustomAction(e.target.value)}
              className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            >
              {PIPELINE_ACTIONS.map((a) => (
                <option key={a.value} value={a.value}>
                  {a.value}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-[11px] font-medium text-slate-400">slot</span>
            <select
              value={customSlot}
              onChange={(e) => setCustomSlot(e.target.value)}
              className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            >
              {PIPELINE_SLOTS.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.value}
                </option>
              ))}
            </select>
          </label>

          <label className="block space-y-1">
            <span className="text-[11px] font-medium text-slate-400">day (1–30)</span>
            <input
              type="text"
              value={customDay}
              onChange={(e) => setCustomDay(e.target.value)}
              placeholder="optional"
              className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-[11px] font-medium text-slate-400">date (YYYY-MM-DD)</span>
            <input
              type="date"
              value={customDate}
              onChange={(e) => setCustomDate(e.target.value)}
              className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-[11px] font-medium text-slate-400">schedule_days</span>
            <input
              type="text"
              value={customSchedDays}
              onChange={(e) => setCustomSchedDays(e.target.value)}
              placeholder="3"
              className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-2.5 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-[11px] font-medium text-slate-400">ig_schedule_mode / dry_run</span>
            <div className="grid grid-cols-2 gap-1.5">
              <select
                value={customIgMode}
                onChange={(e) => setCustomIgMode(e.target.value)}
                className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-2 py-2 font-mono text-[11px] text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                {IG_SCHEDULE_MODES.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.value}
                  </option>
                ))}
              </select>
              <select
                value={customDryRun}
                onChange={(e) => setCustomDryRun(e.target.value)}
                className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-2 py-2 font-mono text-[11px] text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                <option value="false">live</option>
                <option value="true">dry</option>
              </select>
            </div>
          </label>

          <button
            type="submit"
            disabled={dispatching}
            className="rounded-lg bg-indigo-500 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-400 disabled:opacity-50"
          >
            Dispatch
          </button>
        </form>
      </section>

      {/* Runs & Artifacts Monitor (or Local Jobs) */}
      <section className="studio-surface rounded-xl p-5 space-y-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              {config.mode === 'local'
                ? 'Local Studio Execution Jobs'
                : config.mode === 'supabase' && !config.pat
                ? 'Supabase Realtime Pipeline Telemetry'
                : 'GitHub Actions Runs & Artifacts'}
            </h2>
            <p className="text-xs text-slate-400">
              {config.mode === 'local'
                ? 'Live background worker logs from local dashboard/server.py'
                : config.mode === 'supabase' && !config.pat
                ? 'Live streamed events from public.pipeline_runs via Supabase Realtime'
                : 'Inspect workflow status and download rendered MP4s, cover posters, and run logs.'}
            </p>
          </div>
          <button
            type="button"
            onClick={onRefreshRuns}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400/20 bg-[#161F30] px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-400/40"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh Runs
          </button>
        </div>

        {config.mode === 'local' || (config.mode === 'supabase' && !config.pat) ? (
          <div className="space-y-2.5">
            {!localJobs.length ? (
              <div className="rounded-lg border border-dashed border-slate-400/20 p-6 text-center text-xs text-slate-400">
                {config.mode === 'supabase'
                  ? 'No pipeline_runs telemetry events logged yet.'
                  : 'No local jobs launched in this session yet.'}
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
                  <div key={job.job_id} className="studio-elevated rounded-lg p-3.5 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-slate-100">
                            {job.action}
                          </span>
                          <span className="font-mono text-[11px] text-slate-400">
                            #{job.job_id}
                          </span>
                        </div>
                        <div className="font-mono text-[11px] text-slate-400">
                          {ts} · {subtitle}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <StatusPill status={job.status} />
                        <button
                          type="button"
                          onClick={() => setExpandedJobId(open ? null : job.job_id)}
                          className="inline-flex items-center gap-1 rounded border border-slate-400/20 bg-slate-800 px-2.5 py-1 text-[11px] text-slate-200"
                        >
                          <Terminal className="h-3 w-3" />
                          {open ? 'Hide Log' : 'View Log'}
                        </button>
                      </div>
                    </div>
                    {open && (
                      <pre className="max-h-60 overflow-auto rounded bg-[#090D16] p-3 font-mono text-[11px] text-slate-300">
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
              <div className="rounded-lg border border-dashed border-slate-400/20 p-6 text-center text-xs text-slate-400">
                Connect your GitHub repository in Settings to load live workflow runs and artifacts.
              </div>
            ) : (
              runs.map((r) => {
                const stateVal = r.conclusion || r.status;
                const arts = artifactsByRun[r.id];
                return (
                  <div key={r.id} className="studio-elevated rounded-lg p-3.5 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-xs font-semibold text-indigo-300">
                            #{r.run_number}
                          </span>
                          <span className="truncate text-xs font-medium text-slate-100">
                            {r.display_title || r.name}
                          </span>
                        </div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-400">
                          {r.event} · {r.created_at}
                        </div>
                      </div>

                      <div className="flex items-center gap-2 shrink-0">
                        <StatusPill status={stateVal} />
                        {config.mode === 'github' && (
                          <button
                            type="button"
                            disabled={loadingArtifactsFor === r.id}
                            onClick={() => toggleArtifacts(r.id)}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-400/20 bg-slate-800/80 px-2.5 py-1 text-[11px] text-slate-200 hover:bg-slate-700"
                          >
                            <Package className="h-3 w-3" />
                            {loadingArtifactsFor === r.id ? 'Loading...' : 'Artifacts'}
                          </button>
                        )}
                        <a
                          href={r.html_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 rounded-md border border-slate-400/20 bg-slate-800/80 px-2.5 py-1 text-[11px] text-slate-200 hover:border-indigo-400/40"
                        >
                          GitHub
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      </div>
                    </div>

                    {arts && (
                      <div className="flex flex-wrap gap-2 border-t border-slate-400/10 pt-2.5">
                        {arts.error ? (
                          <span className="text-xs text-rose-300">Artifact error: {arts.error}</span>
                        ) : arts.length === 0 ? (
                          <span className="text-xs text-slate-400">No artifacts attached to this run.</span>
                        ) : (
                          arts.map((a) => {
                            const mb = (a.size_in_bytes / (1024 * 1024)).toFixed(2);
                            const link = `${r.html_url}#artifacts`;
                            return (
                              <a
                                key={a.id}
                                href={link}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-1.5 rounded-md border border-indigo-400/25 bg-indigo-500/10 px-2.5 py-1 font-mono text-[11px] text-indigo-200 hover:bg-indigo-500/20"
                              >
                                <Package className="h-3 w-3" />
                                {a.name} ({mb} MB)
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
