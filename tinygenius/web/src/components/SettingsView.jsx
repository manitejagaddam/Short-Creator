import React, { useState } from 'react';
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Cloud,
  Copy,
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
  X,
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
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';
import TokenHealthBanner from './TokenHealthBanner';

export default function SettingsView({
  config,
  studioConfig = {},
  localJobs = [],
  runs = [],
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
  const [showAuthPw, setShowAuthPw] = useState(false);
  const [authEmail, setAuthEmail] = useState(ALLOWED_CREATOR_EMAIL);
  const [authPassword, setAuthPassword] = useState('');
  const [authMode, setAuthMode] = useState('signin'); // 'signin' | 'signup'
  const [authBusy, setAuthBusy] = useState(false);
  const [authFeedback, setAuthFeedback] = useState(null);
  const [copiedKey, setCopiedKey] = useState('');

  React.useEffect(() => {
    setDraft(config);
  }, [config]);

  const modes = [
    {
      id: 'supabase',
      title: 'Supabase Cloud (Live)',
      desc: 'Real-time Postgres, Storage MP4 previews & RLS-protected sync across every device.',
      icon: Database,
      badge: 'Recommended',
    },
    {
      id: 'github',
      title: 'GitHub Cloud API',
      desc: 'Direct browser-to-GitHub REST v3. Reads/commits JSON & dispatches Actions.',
      icon: Cloud,
      badge: 'Zero-Backend',
    },
    {
      id: 'local',
      title: 'Local Studio API',
      desc: 'Connects to local tinygenius/dashboard/server.py (127.0.0.1:8787) for live rendering & logs.',
      icon: Server,
      badge: 'Local Dev',
    },
    {
      id: 'demo',
      title: 'Offline Preview Mode',
      desc: 'Instant workspace preview using bundled 85-episode & Content Brain fixtures.',
      icon: Eye,
      badge: 'Sandbox',
    },
  ];

  const creatorAuthenticated = isCreatorSession(sbSession);
  const hasStoredPat = Boolean((draft.pat || config.pat || '').trim());
  const modeChanged = draft.mode !== config.mode;

  const handleCopyText = async (key, text) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? '' : prev));
      }, 1800);
    } catch {
      // Ignore clipboard failures in restricted environments
    }
  };

  const handlePasswordAuth = async (evt) => {
    if (evt) evt.preventDefault();
    if (authBusy || !authPassword) return;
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

  const handleAuthKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handlePasswordAuth();
    }
  };

  const handleSubmit = (evt) => {
    evt.preventDefault();
    onConnectAndSync(draft);
  };

  return (
    <div className="space-y-6 max-w-4xl">
      {/* 4.4 Proactive Token Expiry & Free-Tier Quota Health */}
      <TokenHealthBanner
        studioConfig={studioConfig}
        localJobs={localJobs}
        runs={runs}
        variant="detailed"
      />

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
            <span className="rounded-lg border border-white/[0.08] bg-white/[0.04] px-2.5 py-1 font-mono text-[11px] text-slate-300">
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
                aria-pressed={active}
                onClick={() => setDraft({ ...draft, mode: m.id })}
                className={`min-h-[124px] rounded-xl border p-4 text-left transition-all flex flex-col justify-between ${
                  active
                    ? 'border-indigo-400/55 bg-gradient-to-br from-indigo-500/20 to-emerald-500/10 shadow-[0_0_24px_-8px_rgba(99,102,241,0.55)]'
                    : 'border-white/[0.08] bg-[#070B15]/85 hover:border-white/[0.2] hover:bg-[#0B1120]'
                }`}
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <Icon className={`h-4 w-4 ${active ? 'text-indigo-300' : 'text-slate-400'}`} />
                    {active ? (
                      <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
                    ) : (
                      <span className="rounded bg-white/[0.05] px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider text-slate-400">
                        {m.badge}
                      </span>
                    )}
                  </div>
                  <div className="mt-2.5 text-xs font-semibold text-white">{m.title}</div>
                  <p className="mt-1 text-[11px] leading-relaxed text-slate-400">{m.desc}</p>
                </div>
              </button>
            );
          })}
        </div>
      </CardSpotlight>

      {/* Credentials / Endpoint Form */}
      <CardSpotlight
        spotlightColor={draft.mode === 'supabase' ? 'rgba(16, 185, 129, 0.14)' : 'rgba(99, 102, 241, 0.16)'}
        className="p-5"
      >
        <form onSubmit={handleSubmit} className="space-y-5">
          {draft.mode === 'supabase' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Database className="h-4 w-4 text-emerald-400" />
                  <h3 className="text-sm font-semibold text-white">
                    Supabase Cloud Backend &amp; Creator Auth
                  </h3>
                </div>
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-[10px] font-medium ${
                    realtimeStatus === 'SUBSCRIBED'
                      ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                      : 'border-white/[0.1] bg-slate-800/90 text-slate-300'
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
                <div className="rounded-xl border border-white/[0.08] bg-[#070B15]/90 p-3.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                      Project Endpoint
                    </span>
                    <button
                      type="button"
                      onClick={() => handleCopyText('sb_url', SUPABASE_URL)}
                      className="inline-flex items-center gap-1 rounded-md border border-white/[0.08] bg-white/[0.04] px-2 py-0.5 text-[10px] text-slate-300 hover:border-emerald-400/40 hover:text-white"
                    >
                      {copiedKey === 'sb_url' ? (
                        <>
                          <Check className="h-3 w-3 text-emerald-400" />
                          Copied
                        </>
                      ) : (
                        <>
                          <Copy className="h-3 w-3" />
                          Copy
                        </>
                      )}
                    </button>
                  </div>
                  <div className="mt-1.5 truncate font-mono text-[11px] text-emerald-300">
                    {SUPABASE_URL}
                  </div>
                </div>
                <div className="rounded-xl border border-white/[0.08] bg-[#070B15]/90 p-3.5 text-xs">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-slate-400">
                    Creator Policy Lock (RLS)
                  </div>
                  <div className="mt-1.5 truncate font-mono text-[11px] text-slate-200">
                    {creatorAuthenticated
                      ? `Signed in: ${sbSession.user.email}`
                      : `Locked to ${ALLOWED_CREATOR_EMAIL}`}
                  </div>
                </div>
              </div>

              {authFeedback && (
                <div
                  role="status"
                  className={`flex items-start justify-between gap-3 rounded-xl border px-3.5 py-2.5 text-xs ${
                    authFeedback.kind === 'err'
                      ? 'border-rose-500/35 bg-rose-500/10 text-rose-200'
                      : 'border-emerald-500/35 bg-emerald-500/10 text-emerald-200'
                  }`}
                >
                  <span className="inline-flex items-start gap-2">
                    {authFeedback.kind === 'err' ? (
                      <AlertCircle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
                    ) : (
                      <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" />
                    )}
                    <span>{authFeedback.text}</span>
                  </span>
                  <button
                    type="button"
                    onClick={() => setAuthFeedback(null)}
                    className="rounded-md p-1 opacity-75 hover:opacity-100"
                    aria-label="Dismiss auth feedback"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}

              {creatorAuthenticated ? (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4">
                  <div className="flex items-center gap-2.5 text-xs text-emerald-100">
                    <ShieldCheck className="h-4 w-4 text-emerald-400 shrink-0" />
                    <span>
                      Authenticated as <strong>{sbSession.user.email}</strong>. Postgres live reads/writes and Realtime sync are active.
                    </span>
                  </div>
                  <HoverBorderGradient
                    type="button"
                    disabled={authBusy}
                    onClick={handleSignOut}
                    className="min-h-[38px] px-3.5 py-1.5"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    <span>Sign Out</span>
                  </HoverBorderGradient>
                </div>
              ) : (
                <div className="rounded-xl border border-white/[0.1] bg-[#070B15]/90 p-4 space-y-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="text-xs font-semibold text-white">
                        Sign In to Unlock Live Postgres &amp; Storage
                      </span>
                      <p className="text-[11px] text-slate-400">
                        Use your creator password or request a passwordless Gmail magic link.
                      </p>
                    </div>
                    <div
                      role="tablist"
                      aria-label="Supabase authentication mode"
                      className="inline-flex rounded-xl border border-white/[0.1] bg-[#0E1526] p-1 text-xs"
                    >
                      <button
                        type="button"
                        role="tab"
                        aria-selected={authMode === 'signin'}
                        onClick={() => setAuthMode('signin')}
                        className={`min-h-[32px] rounded-lg px-3 py-1 font-medium transition-colors ${
                          authMode === 'signin'
                            ? 'bg-indigo-500 text-white'
                            : 'text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        Sign In
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={authMode === 'signup'}
                        onClick={() => setAuthMode('signup')}
                        className={`min-h-[32px] rounded-lg px-3 py-1 font-medium transition-colors ${
                          authMode === 'signup'
                            ? 'bg-indigo-500 text-white'
                            : 'text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        First-Time Setup
                      </button>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="block space-y-1.5">
                      <span className="text-[11px] font-medium text-slate-300">Creator Email</span>
                      <input
                        type="email"
                        value={authEmail}
                        onChange={(e) => setAuthEmail(e.target.value)}
                        onKeyDown={handleAuthKeyDown}
                        className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#0B1120] px-3 py-2 font-mono text-xs text-slate-100 focus:border-emerald-400 focus:outline-none"
                      />
                    </label>
                    <label className="block space-y-1.5">
                      <span className="text-[11px] font-medium text-slate-300">
                        {authMode === 'signup' ? 'Create Studio Password (8+ chars)' : 'Studio Password'}
                      </span>
                      <div className="relative">
                        <input
                          type={showAuthPw ? 'text' : 'password'}
                          value={authPassword}
                          onChange={(e) => setAuthPassword(e.target.value)}
                          onKeyDown={handleAuthKeyDown}
                          placeholder="••••••••••••"
                          className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#0B1120] py-2 pl-3 pr-10 font-mono text-xs text-slate-100 focus:border-emerald-400 focus:outline-none"
                        />
                        <button
                          type="button"
                          onClick={() => setShowAuthPw((v) => !v)}
                          className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.08] hover:text-slate-200 transition-colors"
                          aria-label={showAuthPw ? 'Hide password' : 'Show password'}
                          title={showAuthPw ? 'Hide password' : 'Show password'}
                        >
                          {showAuthPw ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                        </button>
                      </div>
                    </label>
                  </div>

                  <div className="flex flex-wrap items-center gap-2.5 pt-1">
                    <button
                      type="button"
                      disabled={authBusy || !authPassword}
                      onClick={handlePasswordAuth}
                      className="min-h-[40px] inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50 transition-colors"
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      <span>
                        {authBusy
                          ? 'Authenticating...'
                          : authMode === 'signup'
                          ? 'Create Creator Password'
                          : 'Sign In & Sync Live'}
                      </span>
                    </button>
                    <button
                      type="button"
                      disabled={authBusy}
                      onClick={handleMagicLink}
                      className="min-h-[40px] inline-flex items-center gap-1.5 rounded-xl border border-white/[0.12] bg-[#0E1526] px-4 py-2 text-xs font-medium text-slate-200 hover:border-emerald-400/40 hover:text-white disabled:opacity-50 transition-colors"
                    >
                      <Mail className="h-3.5 w-3.5 text-emerald-300" />
                      <span>Email Magic Link</span>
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
                <h3 className="text-sm font-semibold text-white">
                  GitHub Repository &amp; Fine-Grained PAT
                </h3>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-300">Owner</span>
                  <input
                    type="text"
                    value={draft.owner}
                    onChange={(e) => setDraft({ ...draft, owner: e.target.value })}
                    className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                  />
                </label>
                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-300">Repository</span>
                  <input
                    type="text"
                    value={draft.repo}
                    onChange={(e) => setDraft({ ...draft, repo: e.target.value })}
                    className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                  />
                </label>
                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-300">Branch</span>
                  <input
                    type="text"
                    value={draft.branch}
                    onChange={(e) => setDraft({ ...draft, branch: e.target.value })}
                    className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                  />
                </label>
              </div>
            </div>
          )}

          {(draft.mode === 'github' || draft.mode === 'supabase') && (
            <div className="space-y-3 border-t border-white/[0.08] pt-4">
              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-slate-300">
                  GitHub Fine-Grained Personal Access Token{' '}
                  {draft.mode === 'supabase' ? '(Optional — enables Cloud Actions Dispatch)' : ''}
                </span>
                <div className="relative">
                  <input
                    type={showPat ? 'text' : 'password'}
                    value={draft.pat}
                    onChange={(e) => setDraft({ ...draft, pat: e.target.value })}
                    placeholder="github_pat_... (stored strictly in browser localStorage)"
                    autoComplete="off"
                    className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] py-2 pl-3 pr-11 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPat((v) => !v)}
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.08] hover:text-slate-100 transition-colors"
                    aria-label={showPat ? 'Hide token' : 'Show token'}
                    title={showPat ? 'Hide PAT' : 'Reveal PAT'}
                  >
                    {showPat ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </label>

              <div className="rounded-xl border border-white/[0.08] bg-[#070B15]/90 p-3.5 text-xs text-slate-300 space-y-1.5">
                <div className="flex items-center gap-1.5 font-medium text-slate-200">
                  <ShieldCheck className="h-4 w-4 text-emerald-400" />
                  {draft.mode === 'supabase'
                    ? 'Cross-Device Edge Dispatch + Optional Local PAT Override'
                    : 'Zero-Backend Token Security & Required Scopes'}
                </div>
                <p className="text-[11px] leading-relaxed text-slate-400">
                  {draft.mode === 'supabase' ? (
                    <>
                      When signed in to Supabase, GitHub Actions dispatch uses the server-side{' '}
                      <code className="font-mono text-emerald-300">dispatch-github</code> Edge Function across all your
                      devices automatically. Leave this blank unless you want to override it in this browser.
                    </>
                  ) : (
                    <>
                      Your PAT stays strictly in browser <code className="font-mono text-slate-300">localStorage</code>{' '}
                      except in HTTPS calls to <code className="font-mono text-slate-300">api.github.com</code>. Select repo{' '}
                      <code className="font-mono text-slate-300">{draft.owner}/{draft.repo}</code> and grant{' '}
                      <strong className="text-slate-200">Actions: Read &amp; Write</strong> and{' '}
                      <strong className="text-slate-200">Contents: Read &amp; Write</strong> (without Actions write access on a private repo, GitHub returns 404).
                    </>
                  )}
                </p>
              </div>
            </div>
          )}

          {draft.mode === 'local' && (
            <div className="space-y-4">
              <div className="flex items-center gap-2">
                <Server className="h-4 w-4 text-indigo-400" />
                <h3 className="text-sm font-semibold text-white">Local Studio Server Endpoint</h3>
              </div>
              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-slate-300">Studio API Base URL</span>
                <input
                  type="url"
                  value={draft.localUrl}
                  onChange={(e) => setDraft({ ...draft, localUrl: e.target.value })}
                  placeholder="http://127.0.0.1:8787"
                  className="w-full min-h-[40px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
                <p className="text-[11px] text-slate-500">
                  Enables local 9:16 video previews, poster generation, and live worker stdout logs.
                </p>
              </label>
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-[#070B15]/90 p-3.5 font-mono text-[11px] text-slate-300">
                <span>
                  Run locally: <span className="text-indigo-300">python -m tinygenius.dashboard.server --port 8787</span>
                </span>
                <button
                  type="button"
                  onClick={() => handleCopyText('local_cmd', 'python -m tinygenius.dashboard.server --port 8787')}
                  className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2.5 py-1 text-[10px] text-slate-300 hover:border-indigo-400/40 hover:text-white"
                >
                  {copiedKey === 'local_cmd' ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-400" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" />
                      Copy Command
                    </>
                  )}
                </button>
              </div>
            </div>
          )}

          {draft.mode === 'demo' && (
            <div className="rounded-xl border border-amber-500/25 bg-amber-500/10 p-4 text-xs leading-relaxed text-amber-100/90">
              Offline Preview Mode loads realistic 6-track catalog, Content Brain, and workflow fixtures
              with zero network credentials. Edits apply only to your active browser session.
            </div>
          )}

          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-t border-white/[0.08] pt-4">
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                disabled={!hasStoredPat}
                title={
                  hasStoredPat
                    ? 'Remove stored GitHub PAT from localStorage'
                    : 'No GitHub PAT is stored in browser localStorage'
                }
                onClick={() => {
                  setDraft({ ...draft, pat: '' });
                  onForgetToken();
                }}
                className="min-h-[40px] inline-flex items-center gap-1.5 rounded-xl border border-rose-500/25 bg-rose-500/10 px-3.5 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Forget Stored PAT</span>
              </button>
              {!hasStoredPat && (
                <span className="text-[11px] text-slate-500">No PAT stored</span>
              )}
              {modeChanged && (
                <span className="rounded-full border border-indigo-400/35 bg-indigo-500/10 px-2.5 py-0.5 font-mono text-[10px] text-indigo-200">
                  Unsaved mode switch: {draft.mode}
                </span>
              )}
            </div>

            <MovingBorderButton
              type="submit"
              disabled={syncing}
              className="min-h-[42px] px-4 py-2"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
              <span>{syncing ? 'Connecting & Syncing...' : 'Connect & Sync Workspace'}</span>
            </MovingBorderButton>
          </div>
        </form>
      </CardSpotlight>
    </div>
  );
}
