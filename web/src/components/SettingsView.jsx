import React, { useState } from 'react';
import {
  CheckCircle2,
  Cloud,
  Database,
  Eye,
  EyeOff,
  KeyRound,
  LogOut,
  Mail,
  RefreshCw,
  Server,
  ShieldCheck,
  Sparkles,
  Trash2,
} from 'lucide-react';
import {
  ALLOWED_CREATOR_EMAIL,
  SUPABASE_URL,
  isCreatorSession,
  sendMagicLink,
  signInWithPassword,
  signOutSupabase,
  signUpCreator,
} from '../services/supabaseClient';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { MovingBorderButton } from './aceternity/MovingBorder';

export default function SettingsView({
  config,
  onConnectAndSync,
  onForgetToken,
  syncing,
  lastSyncedAt,
  sbSession,
  realtimeStatus,
  onSupabaseAuthSuccess,
}) {
  const [draft, setDraft] = useState(config);
  const [showPat, setShowPat] = useState(false);
  const [authEmail, setAuthEmail] = useState(ALLOWED_CREATOR_EMAIL);
  const [authPassword, setAuthPassword] = useState('');
  const [authMode, setAuthMode] = useState('signin'); // 'signin' | 'signup'
  const [authBusy, setAuthBusy] = useState(false);
  const [authFeedback, setAuthFeedback] = useState(null);

  React.useEffect(() => {
    setDraft(config);
  }, [config]);

  const modes = [
    {
      id: 'supabase',
      title: 'Supabase Cloud (Live)',
      desc: 'Real-time Postgres, Storage MP4 previews & RLS-protected sync across every device.',
      icon: Database,
    },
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

  const creatorAuthenticated = isCreatorSession(sbSession);

  const handlePasswordAuth = async (evt) => {
    evt.preventDefault();
    setAuthBusy(true);
    setAuthFeedback(null);
    try {
      if (authMode === 'signup') {
        const res = await signUpCreator(authEmail, authPassword);
        if (res.needsEmailConfirm) {
          setAuthFeedback({
            kind: 'ok',
            text: `Verification email sent to ${authEmail}. Click the link in Gmail, then click Sync!`,
          });
        } else {
          setAuthFeedback({ kind: 'ok', text: `Creator account verified & signed in as ${authEmail}.` });
          if (onSupabaseAuthSuccess) await onSupabaseAuthSuccess('supabase');
        }
      } else {
        await signInWithPassword(authEmail, authPassword);
        setAuthFeedback({ kind: 'ok', text: `Signed in cleanly as ${authEmail}. Syncing live Supabase data...` });
        if (onSupabaseAuthSuccess) await onSupabaseAuthSuccess('supabase');
      }
    } catch (err) {
      setAuthFeedback({ kind: 'err', text: err.message });
    } finally {
      setAuthBusy(false);
    }
  };

  const handleMagicLink = async () => {
    setAuthBusy(true);
    setAuthFeedback(null);
    try {
      await sendMagicLink(authEmail);
      setAuthFeedback({
        kind: 'ok',
        text: `Magic sign-in link sent to ${authEmail}. Open it on this browser to unlock Supabase Live!`,
      });
    } catch (err) {
      setAuthFeedback({ kind: 'err', text: err.message });
    } finally {
      setAuthBusy(false);
    }
  };

  const handleSignOut = async () => {
    setAuthBusy(true);
    setAuthFeedback(null);
    try {
      await signOutSupabase();
      setAuthFeedback({ kind: 'ok', text: 'Signed out of Supabase Cloud.' });
    } catch (err) {
      setAuthFeedback({ kind: 'err', text: err.message });
    } finally {
      setAuthBusy(false);
    }
  };

  const handleSubmit = (evt) => {
    evt.preventDefault();
    onConnectAndSync(draft);
  };

  return (
    <div className="space-y-6 max-w-4xl">
      {/* Mode Selector */}
      <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.2)" className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white">Studio Connection Mode</h2>
            <p className="text-xs text-slate-400">
              Switch seamlessly between Supabase Live, GitHub Cloud Control, Local Studio, or Offline Preview.
            </p>
          </div>
          {lastSyncedAt && (
            <span className="rounded-md border border-white/[0.08] bg-white/[0.04] px-2.5 py-1 font-mono text-[11px] text-slate-300">
              Last synced: {lastSyncedAt}
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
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
                    ? 'border-indigo-400/55 bg-gradient-to-br from-indigo-500/20 to-emerald-500/10 shadow-[0_0_24px_-8px_rgba(99,102,241,0.55)]'
                    : 'border-white/[0.08] bg-[#070B15]/80 hover:border-white/[0.2]'
                }`}
              >
                <div className="flex items-center justify-between">
                  <Icon className={`h-4 w-4 ${active ? 'text-indigo-300' : 'text-slate-400'}`} />
                  {active && <CheckCircle2 className="h-4 w-4 text-emerald-400" />}
                </div>
                <div className="mt-2.5 text-xs font-semibold text-slate-100">{m.title}</div>
                <p className="mt-1 text-[11px] leading-relaxed text-slate-400">{m.desc}</p>
              </button>
            );
          })}
        </div>
      </CardSpotlight>

      {/* Credentials / Endpoint Form */}
      <form onSubmit={handleSubmit} className="studio-surface rounded-xl p-5 space-y-5">
        {draft.mode === 'supabase' && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Database className="h-4 w-4 text-emerald-400" />
                <h3 className="text-sm font-semibold text-slate-100">
                  Supabase Cloud Backend &amp; Creator Auth
                </h3>
              </div>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[10px] ${
                  realtimeStatus === 'SUBSCRIBED'
                    ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                    : 'border-slate-400/20 bg-slate-800 text-slate-300'
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    realtimeStatus === 'SUBSCRIBED' ? 'bg-emerald-400 animate-pulse' : 'bg-slate-400'
                  }`}
                />
                Realtime: {realtimeStatus === 'SUBSCRIBED' ? 'LIVE' : realtimeStatus || 'IDLE'}
              </span>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-400/15 bg-[#0B101B] p-3 text-xs">
                <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  Project Endpoint
                </div>
                <div className="mt-1 truncate font-mono text-[11px] text-emerald-300">
                  {SUPABASE_URL}
                </div>
              </div>
              <div className="rounded-lg border border-slate-400/15 bg-[#0B101B] p-3 text-xs">
                <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                  Creator Policy Lock (RLS)
                </div>
                <div className="mt-1 truncate font-mono text-[11px] text-slate-200">
                  {creatorAuthenticated
                    ? `Signed in: ${sbSession.user.email}`
                    : `Locked to ${ALLOWED_CREATOR_EMAIL}`}
                </div>
              </div>
            </div>

            {authFeedback && (
              <div
                className={`rounded-lg border px-3.5 py-2.5 text-xs ${
                  authFeedback.kind === 'err'
                    ? 'border-rose-500/35 bg-rose-500/10 text-rose-200'
                    : 'border-emerald-500/35 bg-emerald-500/10 text-emerald-200'
                }`}
              >
                {authFeedback.text}
              </div>
            )}

            {creatorAuthenticated ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-4">
                <div className="flex items-center gap-2.5 text-xs text-emerald-100">
                  <ShieldCheck className="h-4 w-4 text-emerald-400 shrink-0" />
                  <span>
                    Authenticated as <strong>{sbSession.user.email}</strong>. Postgres live reads/writes and Realtime sync are active.
                  </span>
                </div>
                <button
                  type="button"
                  disabled={authBusy}
                  onClick={handleSignOut}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400/25 bg-[#0B101B] px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  Sign Out
                </button>
              </div>
            ) : (
              <div className="rounded-xl border border-slate-400/15 bg-[#0B101B] p-4 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-200">
                    Sign In to Unlock Live Postgres &amp; Storage
                  </span>
                  <div className="inline-flex rounded-lg border border-slate-400/20 bg-[#111827] p-0.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setAuthMode('signin')}
                      className={`rounded-md px-2.5 py-1 font-medium ${
                        authMode === 'signin' ? 'bg-indigo-500 text-white' : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      Sign In
                    </button>
                    <button
                      type="button"
                      onClick={() => setAuthMode('signup')}
                      className={`rounded-md px-2.5 py-1 font-medium ${
                        authMode === 'signup' ? 'bg-indigo-500 text-white' : 'text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      First-Time Setup
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <label className="block space-y-1">
                    <span className="text-[11px] font-medium text-slate-300">Creator Email</span>
                    <input
                      type="email"
                      value={authEmail}
                      onChange={(e) => setAuthEmail(e.target.value)}
                      className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 font-mono text-xs text-slate-100 focus:border-emerald-400 focus:outline-none"
                    />
                  </label>
                  <label className="block space-y-1">
                    <span className="text-[11px] font-medium text-slate-300">
                      {authMode === 'signup' ? 'Create Studio Password (8+ chars)' : 'Studio Password'}
                    </span>
                    <input
                      type="password"
                      value={authPassword}
                      onChange={(e) => setAuthPassword(e.target.value)}
                      placeholder="••••••••••••"
                      className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 font-mono text-xs text-slate-100 focus:border-emerald-400 focus:outline-none"
                    />
                  </label>
                </div>

                <div className="flex flex-wrap items-center gap-2.5 pt-1">
                  <button
                    type="button"
                    disabled={authBusy || !authPassword}
                    onClick={handlePasswordAuth}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    {authMode === 'signup' ? 'Create Creator Password' : 'Sign In & Sync Live'}
                  </button>
                  <button
                    type="button"
                    disabled={authBusy}
                    onClick={handleMagicLink}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400/25 bg-[#111827] px-3.5 py-2 text-xs font-medium text-slate-200 hover:border-emerald-400/40 disabled:opacity-50"
                  >
                    <Mail className="h-3.5 w-3.5" />
                    Email Magic Link
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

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

          <MovingBorderButton type="submit" disabled={syncing}>
            <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
            <span>{syncing ? 'Connecting & Syncing...' : 'Connect & Sync Workspace'}</span>
          </MovingBorderButton>
        </div>
      </form>
    </div>
  );
}
