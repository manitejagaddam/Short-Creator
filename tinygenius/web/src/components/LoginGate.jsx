import React, { useState } from 'react';
import { motion as Motion } from 'framer-motion';
import {
  AlertCircle,
  CheckCircle2,
  Database,
  Eye,
  EyeOff,
  Lock,
  Mail,
  Server,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { MovingBorderButton } from './aceternity/MovingBorder';
import { Spotlight } from './aceternity/Spotlight';
import {
  ALLOWED_CREATOR_EMAIL,
  sendMagicLink,
  signInWithPassword,
  signUpCreator,
} from '../services/supabaseClient';

/**
 * Dedicated creator login gate for deployed Tiny Genius Studio sessions.
 * Signing in once unlocks live Postgres, Storage MP4s, Realtime, and Edge-proxied Actions dispatch.
 */
export default function LoginGate({ onAuthSuccess, onSwitchMode }) {
  const [authMode, setAuthMode] = useState('signin'); // 'signin' | 'signup'
  const [email, setEmail] = useState(ALLOWED_CREATOR_EMAIL);
  const [password, setPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const handlePasswordSubmit = async (evt) => {
    evt.preventDefault();
    if (!email.trim() || !password) return;
    setBusy(true);
    setFeedback(null);
    try {
      if (authMode === 'signup') {
        const res = await signUpCreator(email, password);
        if (res.needsEmailConfirm) {
          setFeedback({
            kind: 'ok',
            text: `Confirmation email sent to ${email}. Confirm your email, then sign in.`,
          });
          setBusy(false);
          return;
        }
      } else {
        await signInWithPassword(email, password);
      }
      await onAuthSuccess('supabase');
    } catch (err) {
      setFeedback({ kind: 'err', text: err.message || 'Authentication failed.' });
    } finally {
      setBusy(false);
    }
  };

  const handleMagicLink = async () => {
    if (!email.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      await sendMagicLink(email);
      setFeedback({
        kind: 'ok',
        text: `Magic sign-in link sent to ${email}. Open the link in this browser to enter Studio.`,
      });
    } catch (err) {
      setFeedback({ kind: 'err', text: err.message || 'Could not send magic link.' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="relative min-h-screen overflow-hidden bg-[#050811] text-slate-100 flex items-center justify-center px-4 py-10">
      <div className="pointer-events-none fixed inset-0 bg-grid-subtle opacity-60 [mask-image:radial-gradient(ellipse_at_top,white_25%,transparent_78%)]" />
      <Spotlight className="-top-44 left-0 md:left-44 md:-top-24" fill="rgba(99, 102, 241, 0.28)" />
      <Spotlight className="top-20 right-0" fill="rgba(16, 185, 129, 0.16)" />

      <Motion.div
        initial={{ opacity: 0, y: 14 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.28, ease: 'easeOut' }}
        className="relative z-10 w-full max-w-md space-y-5"
      >
        {/* Header Brand Cluster */}
        <div className="flex flex-col items-center text-center space-y-3">
          <div className="relative flex items-center gap-3">
            <div className="h-14 w-14 overflow-hidden rounded-2xl border border-indigo-400/40 bg-gradient-to-br from-indigo-500/25 to-emerald-500/20 shadow-[0_0_28px_-6px_rgba(99,102,241,0.75)]">
              <img
                src="./brand/tiny_genius_avatar_icon.png"
                alt="Tiny Genius"
                className="h-full w-full object-cover"
              />
            </div>
            <img
              src="./mascot/waving.png"
              alt="Lady Mascot waving"
              className="h-14 w-14 object-contain drop-shadow-[0_6px_14px_rgba(16,185,129,0.28)]"
            />
          </div>
          <div>
            <div className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-emerald-300">
              <Database className="h-3 w-3" />
              Supabase Cloud · Single Sign-In
            </div>
            <h1 className="mt-2 bg-gradient-to-r from-white via-indigo-100 to-emerald-200 bg-clip-text text-2xl font-bold tracking-tight text-transparent">
              Tiny Genius Studio
            </h1>
            <p className="mt-1 text-xs text-slate-400">
              Sign in once on desktop or mobile to access live episodes, AI Content Brain, and remote workflow dispatch.
            </p>
          </div>
        </div>

        {/* Auth Card */}
        <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.2)" className="p-5 sm:p-6 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-medium text-slate-300">
              <ShieldCheck className="h-4 w-4 text-emerald-400" />
              <span>Creator Auth</span>
            </div>
            <div
              role="tablist"
              aria-label="Sign in or create password"
              className="inline-flex rounded-xl border border-white/[0.1] bg-[#0B1222] p-1 text-xs"
            >
              <button
                type="button"
                role="tab"
                aria-selected={authMode === 'signin'}
                onClick={() => setAuthMode('signin')}
                className={`min-h-[30px] rounded-lg px-3 py-1 font-medium transition-colors ${
                  authMode === 'signin'
                    ? 'bg-emerald-500/20 text-emerald-200'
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
                className={`min-h-[30px] rounded-lg px-3 py-1 font-medium transition-colors ${
                  authMode === 'signup'
                    ? 'bg-emerald-500/20 text-emerald-200'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Create Password
              </button>
            </div>
          </div>

          {feedback && (
            <div
              role="status"
              className={`flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${
                feedback.kind === 'err'
                  ? 'border-rose-500/35 bg-rose-500/10 text-rose-200'
                  : 'border-emerald-500/35 bg-emerald-500/10 text-emerald-200'
              }`}
            >
              {feedback.kind === 'err' ? (
                <AlertCircle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
              ) : (
                <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" />
              )}
              <span>{feedback.text}</span>
            </div>
          )}

          <form onSubmit={handlePasswordSubmit} className="space-y-3.5">
            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-slate-300">Creator Email</span>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="email"
                required
                className="w-full min-h-[42px] rounded-xl border border-white/[0.12] bg-[#070B15] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-slate-300">
                {authMode === 'signup' ? 'Create Studio Password (8+ chars)' : 'Studio Password'}
              </span>
              <div className="relative">
                <input
                  type={showPw ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••••••"
                  autoComplete={authMode === 'signup' ? 'new-password' : 'current-password'}
                  required
                  className="w-full min-h-[42px] rounded-xl border border-white/[0.12] bg-[#070B15] py-2 pl-3 pr-11 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShowPw((v) => !v)}
                  className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-slate-400 hover:bg-white/[0.08] hover:text-slate-100 transition-colors"
                  aria-label={showPw ? 'Hide password' : 'Show password'}
                >
                  {showPw ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </label>

            <div className="pt-1 flex flex-col sm:flex-row gap-2.5">
              <MovingBorderButton
                type="submit"
                disabled={busy || !password}
                containerClassName="flex-1"
                className="min-h-[42px] w-full"
              >
                <Sparkles className="h-3.5 w-3.5 text-emerald-300" />
                <span>
                  {busy
                    ? 'Signing in...'
                    : authMode === 'signup'
                    ? 'Create Account & Enter'
                    : 'Sign In to Studio'}
                </span>
              </MovingBorderButton>

              <button
                type="button"
                disabled={busy}
                onClick={handleMagicLink}
                className="min-h-[42px] inline-flex items-center justify-center gap-1.5 rounded-xl border border-white/[0.12] bg-[#0B1222] px-4 py-2 text-xs font-medium text-slate-200 hover:border-indigo-400/45 hover:text-white disabled:opacity-50 transition-colors"
              >
                <Mail className="h-3.5 w-3.5 text-indigo-300" />
                <span>Magic Link</span>
              </button>
            </div>
          </form>

          <div className="flex items-center justify-between gap-2 border-t border-white/[0.08] pt-3 text-[11px] text-slate-400">
            <span className="inline-flex items-center gap-1">
              <Lock className="h-3 w-3 text-slate-500" />
              Zero tokens stored per device
            </span>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => onSwitchMode('demo')}
                className="hover:text-slate-200 underline underline-offset-2 transition-colors"
              >
                Offline Preview
              </button>
              <button
                type="button"
                onClick={() => onSwitchMode('local')}
                className="inline-flex items-center gap-1 hover:text-slate-200 underline underline-offset-2 transition-colors"
              >
                <Server className="h-3 w-3" />
                Local
              </button>
            </div>
          </div>
        </CardSpotlight>
      </Motion.div>
    </div>
  );
}
