import React, { useState } from 'react';
import {
  CheckCircle2,
  Cloud,
  Eye,
  EyeOff,
  KeyRound,
  RefreshCw,
  Server,
  ShieldCheck,
  Trash2,
} from 'lucide-react';

export default function SettingsView({
  config,
  onConnectAndSync,
  onForgetToken,
  syncing,
  lastSyncedAt,
}) {
  const [draft, setDraft] = useState(config);
  const [showPat, setShowPat] = useState(false);

  React.useEffect(() => {
    setDraft(config);
  }, [config]);

  const modes = [
    {
      id: 'github',
      title: 'GitHub Cloud API',
      desc: 'Direct browser-to-GitHub REST v3. Reads/commits JSON & dispatches Actions.',
      icon: Cloud,
    },
    {
      id: 'local',
      title: 'Local Studio API',
      desc: 'Connects to local dashboard/server.py (127.0.0.1:8787) for live rendering & logs.',
      icon: Server,
    },
    {
      id: 'demo',
      title: 'Offline Preview Mode',
      desc: 'Instant workspace preview using bundled 85-episode & Content Brain fixtures.',
      icon: Eye,
    },
  ];

  const handleSubmit = (evt) => {
    evt.preventDefault();
    onConnectAndSync(draft);
  };

  return (
    <div className="space-y-6 max-w-4xl">
      {/* Mode Selector */}
      <section className="studio-surface rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-100">Studio Connection Mode</h2>
            <p className="text-xs text-slate-400">
              Switch seamlessly between GitHub Cloud Control, Local Python Studio, or Offline Preview.
            </p>
          </div>
          {lastSyncedAt && (
            <span className="font-mono text-[11px] text-slate-400">
              Last synced: {lastSyncedAt}
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {modes.map((m) => {
            const Icon = m.icon;
            const active = draft.mode === m.id;
            return (
              <button
                key={m.id}
                type="button"
                onClick={() => setDraft({ ...draft, mode: m.id })}
                className={`rounded-xl border p-4 text-left transition-all ${
                  active
                    ? 'border-indigo-400/50 bg-indigo-500/10'
                    : 'border-slate-400/15 bg-[#161F30] hover:border-slate-400/30'
                }`}
              >
                <div className="flex items-center justify-between">
                  <Icon className={`h-4 w-4 ${active ? 'text-indigo-300' : 'text-slate-400'}`} />
                  {active && <CheckCircle2 className="h-4 w-4 text-indigo-300" />}
                </div>
                <div className="mt-2.5 text-xs font-semibold text-slate-100">{m.title}</div>
                <p className="mt-1 text-[11px] leading-relaxed text-slate-400">{m.desc}</p>
              </button>
            );
          })}
        </div>
      </section>

      {/* Credentials / Endpoint Form */}
      <form onSubmit={handleSubmit} className="studio-surface rounded-xl p-5 space-y-5">
        {draft.mode === 'github' && (
          <div className="space-y-4">
            <div className="flex items-center gap-2">
              <KeyRound className="h-4 w-4 text-indigo-400" />
              <h3 className="text-sm font-semibold text-slate-100">
                GitHub Repository &amp; Fine-Grained PAT
              </h3>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label className="block space-y-1">
                <span className="text-xs font-medium text-slate-300">Owner</span>
                <input
                  type="text"
                  value={draft.owner}
                  onChange={(e) => setDraft({ ...draft, owner: e.target.value })}
                  className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-xs font-medium text-slate-300">Repository</span>
                <input
                  type="text"
                  value={draft.repo}
                  onChange={(e) => setDraft({ ...draft, repo: e.target.value })}
                  className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-xs font-medium text-slate-300">Branch</span>
                <input
                  type="text"
                  value={draft.branch}
                  onChange={(e) => setDraft({ ...draft, branch: e.target.value })}
                  className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </label>
            </div>

            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">
                GitHub Fine-Grained Personal Access Token
              </span>
              <div className="relative">
                <input
                  type={showPat ? 'text' : 'password'}
                  value={draft.pat}
                  onChange={(e) => setDraft({ ...draft, pat: e.target.value })}
                  placeholder="github_pat_... (stored strictly in browser localStorage)"
                  autoComplete="off"
                  className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] py-2 pl-3 pr-10 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShowPat((v) => !v)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-200"
                  aria-label={showPat ? 'Hide token' : 'Show token'}
                >
                  {showPat ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </label>

            <div className="rounded-lg border border-slate-400/15 bg-[#0B101B] p-3.5 text-xs text-slate-300 space-y-1.5">
              <div className="flex items-center gap-1.5 font-medium text-slate-200">
                <ShieldCheck className="h-4 w-4 text-emerald-400" />
                Zero-Backend Token Security &amp; Required Scopes
              </div>
              <p className="text-[11px] text-slate-400">
                Your PAT never leaves your browser except in HTTPS calls to{' '}
                <code className="font-mono text-slate-300">api.github.com</code>. Grant only{' '}
                <strong className="text-slate-200">Contents: Read &amp; Write</strong> and{' '}
                <strong className="text-slate-200">Actions: Read &amp; Write</strong> for your repo.
              </p>
            </div>
          </div>
        )}

        {draft.mode === 'local' && (
          <div className="space-y-4">
            <div className="flex items-center gap-2">
              <Server className="h-4 w-4 text-indigo-400" />
              <h3 className="text-sm font-semibold text-slate-100">Local Studio Server Endpoint</h3>
            </div>
            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">Studio API Base URL</span>
              <input
                type="url"
                value={draft.localUrl}
                onChange={(e) => setDraft({ ...draft, localUrl: e.target.value })}
                placeholder="http://127.0.0.1:8787"
                className="w-full rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>
            <div className="rounded-lg border border-slate-400/15 bg-[#0B101B] p-3.5 font-mono text-[11px] text-slate-300">
              Run locally: <span className="text-indigo-300">python dashboard/server.py --port 8787</span>
            </div>
          </div>
        )}

        {draft.mode === 'demo' && (
          <div className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-4 text-xs text-slate-300">
            Offline Preview Mode loads realistic 6-track catalog, Content Brain, and workflow fixtures
            with zero network credentials. Edits apply to your active browser session.
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-400/10 pt-4">
          <button
            type="button"
            onClick={() => {
              setDraft({ ...draft, pat: '' });
              onForgetToken();
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/25 bg-rose-500/10 px-3 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Forget Stored PAT
          </button>

          <button
            type="submit"
            disabled={syncing}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-500 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-400 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
            {syncing ? 'Connecting & Syncing...' : 'Connect & Sync Workspace'}
          </button>
        </div>
      </form>
    </div>
  );
}
