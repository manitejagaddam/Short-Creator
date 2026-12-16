import React, { useEffect, useState } from 'react';
import { Play, RefreshCw, Terminal, Zap } from 'lucide-react';
import StatusPill from './StatusPill';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { MovingBorderButton } from './aceternity/MovingBorder';
import { ZINKER_PIPELINE_ACTIONS, ZINKER_SLOTS } from '../data/defaults';

export default function OrchestratorView({
  episodes,
  localJobs,
  logs,
  runs,
  dispatching,
  onDispatch,
  onRefreshJobs,
  mode = 'local',
}) {
  const [selectedEpId, setSelectedEpId] = useState('');
  const [customSlot, setCustomSlot] = useState('all');
  const [dryRun, setDryRun] = useState(true);
  const [expandedJobId, setExpandedJobId] = useState(null);

  useEffect(() => {
    if (!selectedEpId && episodes?.length) {
      setSelectedEpId(String(episodes[0].episode_id));
    }
  }, [episodes, selectedEpId]);

  const hasRunning = (localJobs || []).some((j) => j.status === 'running');
  useEffect(() => {
    if (!hasRunning) return undefined;
    const t = setInterval(onRefreshJobs, 1500);
    return () => clearInterval(t);
  }, [hasRunning, onRefreshJobs]);

  const fire = (action, extra = {}) => {
    onDispatch(
      {
        action,
        ep: extra.episode_id || selectedEpId || '',
        slot: customSlot,
        dry_run: dryRun ? 'true' : 'false',
      },
      extra
    );
  };

  return (
    <div className="space-y-6">
      <CardSpotlight className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-bold text-white">Zinker Quick Actions &amp; Slot Orchestrator</h2>
            <p className="text-xs text-slate-400">
              Launch local `zinker.runner` jobs, Windows 3x/day scheduler, or GitHub Actions (`zinker_pipeline.yml`)
            </p>
          </div>
          <div className="inline-flex rounded-xl border border-white/[0.1] bg-[#060A14] p-1 text-xs">
            <button
              type="button"
              onClick={() => setDryRun(false)}
              className={`rounded-lg px-3 py-1 font-semibold ${
                !dryRun ? 'bg-indigo-500 text-white' : 'text-slate-400'
              }`}
            >
              Live Mode
            </button>
            <button
              type="button"
              onClick={() => setDryRun(true)}
              className={`rounded-lg px-3 py-1 font-semibold ${
                dryRun ? 'bg-emerald-500/25 text-emerald-200 border border-emerald-400/40' : 'text-slate-400'
              }`}
            >
              Dry-Run Safe
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          {ZINKER_PIPELINE_ACTIONS.filter((act) => mode === 'local' || !act.localOnly).map((act) => (
            <button
              key={act.value}
              type="button"
              disabled={dispatching}
              onClick={() => fire(act.value)}
              className="rounded-xl border border-white/[0.1] bg-[#060A14]/80 p-3 text-left hover:border-orange-400/40 hover:bg-orange-500/10 transition-all"
            >
              <div className="flex items-center justify-between text-xs font-semibold text-white">
                <span>{act.label}</span>
                <Zap className="h-3.5 w-3.5 text-orange-400" />
              </div>
              <div className="mt-1 text-[11px] text-slate-400">{act.desc}</div>
            </button>
          ))}
        </div>

        <div className="grid grid-cols-1 gap-3 rounded-xl border border-white/[0.08] bg-[#060A14]/60 p-4 sm:grid-cols-12 items-end text-xs">
          <div className="sm:col-span-5">
            <label className="mb-1 block text-slate-400">Target Episode</label>
            <select
              value={selectedEpId}
              onChange={(e) => setSelectedEpId(e.target.value)}
              className="w-full rounded-xl border border-white/[0.12] bg-[#090D16] px-3 py-2 text-slate-100"
            >
              {episodes.map((ep) => (
                <option key={ep.episode_id} value={ep.episode_id}>
                  EP{String(ep.episode_id).padStart(2, '0')} · {ep.title} ({ep.status})
                </option>
              ))}
            </select>
          </div>
          <div className="sm:col-span-4">
            <label className="mb-1 block text-slate-400">Slot Filter</label>
            <select
              value={customSlot}
              onChange={(e) => setCustomSlot(e.target.value)}
              className="w-full rounded-xl border border-white/[0.12] bg-[#090D16] px-3 py-2 text-slate-100"
            >
              <option value="all">All Slots (Morning + Afternoon + Evening)</option>
              {ZINKER_SLOTS.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </div>
          <div className="sm:col-span-3 flex gap-2">
            <MovingBorderButton
              disabled={dispatching || !selectedEpId}
              onClick={() => fire('run_slot', { episode_id: selectedEpId })}
              className="w-full justify-center"
            >
              <Play className="h-3.5 w-3.5" />
              <span>Run Episode</span>
            </MovingBorderButton>
          </div>
        </div>
      </CardSpotlight>

      {/* Local Jobs + Recent Logs */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <CardSpotlight className="p-5 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <Terminal className="h-4 w-4 text-emerald-400" />
              <span>Local Jobs &amp; Live Output</span>
            </div>
            <button
              type="button"
              onClick={onRefreshJobs}
              className="inline-flex items-center gap-1 rounded-lg border border-white/[0.1] px-2.5 py-1 text-xs text-slate-300"
            >
              <RefreshCw className="h-3 w-3" />
              <span>Refresh</span>
            </button>
          </div>

          <div className="contain-scroll space-y-2 max-h-[360px] overflow-y-auto">
            {(localJobs || []).length === 0 ? (
              <div className="text-xs text-slate-500 py-6 text-center">No jobs launched in this session yet.</div>
            ) : (
              localJobs.map((job) => (
                <div key={job.job_id} className="rounded-xl border border-white/[0.08] bg-[#060A14] p-3 text-xs space-y-2">
                  <div
                    onClick={() => setExpandedJobId(expandedJobId === job.job_id ? null : job.job_id)}
                    className="flex items-center justify-between cursor-pointer"
                  >
                    <div className="min-w-0">
                      <span className="font-mono text-orange-300 mr-2">#{job.job_id}</span>
                      <span className="font-semibold text-white">{job.action}</span>
                    </div>
                    <StatusPill status={job.status} />
                  </div>
                  {(expandedJobId === job.job_id || job.status === 'running') && job.output_tail && (
                    <pre className="contain-scroll max-h-48 overflow-y-auto rounded-lg bg-[#03050B] p-2 font-mono text-[10px] text-slate-300 whitespace-pre-wrap">
                      {job.output_tail}
                    </pre>
                  )}
                </div>
              ))
            )}
          </div>
        </CardSpotlight>

        <CardSpotlight className="p-5 space-y-3">
          <h3 className="text-sm font-semibold text-white">Recent Pipeline Events / Logs</h3>
          <div className="contain-scroll space-y-1.5 max-h-[360px] overflow-y-auto text-xs">
            {(logs?.events || runs || []).length === 0 ? (
              <div className="text-slate-500 py-6 text-center">No recent events recorded yet.</div>
            ) : (
              (logs?.events || runs).slice(0, 30).map((ev, i) => (
                <div key={i} className="flex items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-[#060A14]/70 px-3 py-2">
                  <div className="min-w-0 truncate">
                    <span className="font-mono text-[10px] text-slate-400 mr-2">
                      {(ev.timestamp || ev.created_at || '').slice(11, 19)}
                    </span>
                    <span className="font-semibold text-slate-200">{ev.event_type || ev.name}</span>
                    {ev.episode_id && <span className="ml-2 font-mono text-orange-300">EP{ev.episode_id}</span>}
                  </div>
                  <StatusPill status={ev.status === 'ok' ? 'completed' : ev.status || ev.conclusion || 'info'} />
                </div>
              ))
            )}
          </div>
        </CardSpotlight>
      </div>
    </div>
  );
}
