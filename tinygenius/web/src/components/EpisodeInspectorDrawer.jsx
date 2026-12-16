import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  BarChart2,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  Film,
  Play,
  Save,
  Sparkles,
  Wand2,
  X,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { PIPELINE_SLOTS } from '../data/defaults';
import { getEpisodeAnalytics } from '../utils/analyticsInsights';
import { safeHttpUrl } from '../utils/formatters';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';

const CLICHE_PHRASES = [
  'hello kids',
  'hi kids',
  'hi friends',
  'hey guys',
  'welcome back',
  'welcome to',
  'today we are going to',
  'in this video',
  "don't forget to like",
  "don't forget to subscribe",
];

function buildInitialForm(episode) {
  return {
    status: episode.status || 'pending',
    slot: episode.slot || 'slot_1_0730',
    scheduled_date: episode.scheduled_date || '',
    title: episode.title || '',
    hook: episode.hook || '',
    takeaway: episode.takeaway || '',
    visual_idea: episode.visual_idea || '',
    youtube_title: episode.youtube_title || '',
    youtube_description: episode.youtube_description || '',
    youtube_tags_str: Array.isArray(episode.youtube_tags)
      ? episode.youtube_tags.join(', ')
      : String(episode.youtube_tags || ''),
    instagram_caption: episode.instagram_caption || '',
    youtube_url: episode.youtube_url || '',
    instagram_url: episode.instagram_url || '',
  };
}

export default function EpisodeInspectorDrawer({
  episode,
  analytics = [],
  onClose,
  onSave,
  onRun,
  mode,
  localUrl = 'http://127.0.0.1:8787',
  saving,
}) {
  const [form, setForm] = useState(null);
  const [initialSnapshot, setInitialSnapshot] = useState('');
  const [error, setError] = useState('');
  const [inlineNote, setInlineNote] = useState('');
  const [copiedField, setCopiedField] = useState('');

  useEffect(() => {
    if (!episode) {
      setForm(null);
      setInitialSnapshot('');
      setError('');
      setInlineNote('');
      setCopiedField('');
      return;
    }
    const nextForm = buildInitialForm(episode);
    setForm(nextForm);
    setInitialSnapshot(JSON.stringify(nextForm));
    setError('');
    setInlineNote('');
    setCopiedField('');
  }, [episode]);

  useEffect(() => {
    if (!episode) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [episode, onClose]);

  const metrics = useMemo(() => {
    if (!form) {
      return {
        ytTitleLen: 0,
        hasShortsTag: false,
        tagsCount: 0,
        tagsJoinedLen: 0,
        tagsByteLen: 0,
        tags: [],
        hookWords: 0,
        clicheMatch: null,
        hasVisualIdea: false,
        hasTakeaway: false,
        passCount: 0,
        totalChecks: 5,
      };
    }

    const ytTitleTrim = form.youtube_title.trim();
    const ytTitleLen = ytTitleTrim.length;
    const hasShortsTag = /#shorts\b/i.test(ytTitleTrim);

    const tags = form.youtube_tags_str
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean);
    const joined = tags.join(',');
    const tagsByteLen = new TextEncoder().encode(joined).length;

    const hookWords = form.hook.trim() ? form.hook.trim().split(/\s+/).length : 0;
    const lowerHook = form.hook.trim().toLowerCase();
    const clicheMatch = CLICHE_PHRASES.find((phrase) => lowerHook.includes(phrase)) || null;

    const hasVisualIdea = form.visual_idea.trim().length >= 8;
    const hasTakeaway = form.takeaway.trim().length >= 8;

    const checks = [
      hookWords > 0 && hookWords <= 18,
      !clicheMatch && hookWords > 0,
      ytTitleLen > 0 && ytTitleLen <= 75 && hasShortsTag,
      tagsByteLen <= 460 && tags.length > 0,
      hasVisualIdea && hasTakeaway,
    ];
    const passCount = checks.filter(Boolean).length;

    return {
      ytTitleLen,
      hasShortsTag,
      tagsCount: tags.length,
      tagsJoinedLen: joined.length,
      tagsByteLen,
      tags,
      hookWords,
      clicheMatch,
      hasVisualIdea,
      hasTakeaway,
      passCount,
      totalChecks: checks.length,
    };
  }, [form]);

  const isDirty = useMemo(() => {
    if (!form || !initialSnapshot) return false;
    return JSON.stringify(form) !== initialSnapshot;
  }, [form, initialSnapshot]);

  const epAnalytics = useMemo(
    () => getEpisodeAnalytics(analytics, episode?.episode_id),
    [analytics, episode]
  );

  if (!episode || !form) return null;

  const flashNote = (msg) => {
    setInlineNote(msg);
    setTimeout(() => {
      setInlineNote((prev) => (prev === msg ? '' : prev));
    }, 3000);
  };

  const handleCopy = async (fieldKey, value) => {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      setCopiedField(fieldKey);
      setTimeout(() => {
        setCopiedField((prev) => (prev === fieldKey ? '' : prev));
      }, 1800);
    } catch {
      flashNote('Clipboard unavailable in this browser context.');
    }
  };

  const handleAppendShorts = () => {
    if (metrics.hasShortsTag) return;
    const base = form.youtube_title.trim();
    const next = base ? `${base} #shorts` : '#shorts';
    setForm((prev) => ({ ...prev, youtube_title: next }));
    flashNote('Appended #shorts to YouTube Title.');
  };

  const handleTrimTagsTo460 = () => {
    const encoder = new TextEncoder();
    const kept = [];
    for (const tag of metrics.tags) {
      const candidate = [...kept, tag].join(',');
      if (encoder.encode(candidate).length <= 460) {
        kept.push(tag);
      } else {
        break;
      }
    }
    setForm((prev) => ({ ...prev, youtube_tags_str: kept.join(', ') }));
    flashNote(`Trimmed YouTube tags to ${kept.length} tags within 460 bytes.`);
  };

  const handleRunClick = () => {
    onRun(episode, false);
    flashNote(`Dispatched slot run for Ep ${episode.episode_id} (${form.slot}).`);
  };

  const handleSubmit = async (evt) => {
    evt.preventDefault();
    setError('');
    if (form.youtube_title.trim().length > 75) {
      setError(`YouTube title must be <= 75 chars (currently ${form.youtube_title.trim().length}).`);
      return;
    }
    if (metrics.tagsByteLen > 460) {
      setError(`YouTube tags payload must be <= 460 bytes (currently ${metrics.tagsByteLen}).`);
      return;
    }

    const patch = {
      status: form.status,
      slot: form.slot,
      scheduled_date: form.scheduled_date,
      title: form.title.trim(),
      hook: form.hook.trim(),
      takeaway: form.takeaway.trim(),
      visual_idea: form.visual_idea.trim(),
      youtube_title: form.youtube_title.trim(),
      youtube_description: form.youtube_description.trim(),
      youtube_tags: metrics.tags,
      instagram_caption: form.instagram_caption.trim(),
      youtube_url: form.youtube_url.trim() || null,
      instagram_url: form.instagram_url.trim() || null,
    };

    try {
      await onSave(episode.episode_id, patch);
    } catch (err) {
      setError(err.message || 'Failed to save episode');
    }
  };

  const commitLabel =
    mode === 'supabase'
      ? 'Save to Supabase'
      : mode === 'github'
      ? 'Commit to GitHub'
      : mode === 'local'
      ? 'Save to Local Studio'
      : 'Apply Preview Edit';

  const cleanLocal = String(localUrl || 'http://127.0.0.1:8787').replace(/\/$/, '');
  const previewVideoSrc =
    safeHttpUrl(episode.storage_video_url) ||
    (mode === 'local' && episode.video_url ? safeHttpUrl(`${cleanLocal}${episode.video_url}`) : '') ||
    (mode === 'local' && episode.video_path ? safeHttpUrl(`${cleanLocal}/media/${episode.video_path}`) : '');
  const previewPosterSrc =
    safeHttpUrl(episode.storage_poster_url) ||
    (mode === 'local' && episode.poster_url ? safeHttpUrl(`${cleanLocal}${episode.poster_url}`) : '') ||
    (mode === 'local' && episode.poster_path ? safeHttpUrl(`${cleanLocal}/media/${episode.poster_path}`) : '');

  const hookOk = metrics.hookWords > 0 && metrics.hookWords <= 18;
  const ytTitleOk = metrics.ytTitleLen > 0 && metrics.ytTitleLen <= 75 && metrics.hasShortsTag;
  const tagsOk = metrics.tagsByteLen <= 460;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label="Episode Inspector"
    >
      <div
        className="fixed inset-0 bg-black/75 backdrop-blur-xs transition-opacity"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside className="relative z-10 flex h-full w-full max-w-2xl flex-col bg-[#0B101B] border-l border-white/[0.1] shadow-2xl">
        {/* Header */}
        <div className="flex items-start justify-between gap-3 border-b border-white/[0.08] bg-[#090D16]/95 px-4 py-4 sm:px-6">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs font-semibold text-indigo-300">
                EP {episode.episode_id} · #{episode.sequence_no || '-'}
              </span>
              <StatusPill status={form.status} />
              <span className="rounded-md border border-white/[0.08] bg-slate-800/80 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                Day {episode.day}
              </span>
              <span
                className={`rounded-md border px-2 py-0.5 font-mono text-[10px] ${
                  metrics.passCount === metrics.totalChecks
                    ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                    : 'border-amber-500/35 bg-amber-500/10 text-amber-200'
                }`}
                title="Live Micro-Critic readiness checks"
              >
                Critic {metrics.passCount}/{metrics.totalChecks}
              </span>
            </div>
            <h2 className="mt-1.5 truncate text-base font-semibold text-white">
              {episode.title}
            </h2>
            <p className="truncate text-xs text-slate-400">{episode.series}</p>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <HoverBorderGradient
              type="button"
              onClick={handleRunClick}
              className="min-h-[38px] px-3 py-1.5 text-xs font-medium text-indigo-100"
              title="Dispatch pipeline run for this episode slot"
            >
              <Play className="h-3.5 w-3.5 text-indigo-300" />
              <span>Run Slot</span>
            </HoverBorderGradient>
            <button
              type="button"
              onClick={onClose}
              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-white/[0.1] bg-white/[0.04] px-2.5 py-1.5 text-slate-300 hover:border-white/[0.22] hover:bg-white/[0.08] hover:text-white transition-colors"
              aria-label="Close inspector"
              title="Close inspector (Esc)"
            >
              <X className="h-4 w-4" />
              <kbd className="hidden sm:inline-block rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                Esc
              </kbd>
            </button>
          </div>
        </div>

        {/* Form Body */}
        <form
          id="inspector-form"
          onSubmit={handleSubmit}
          className="flex-1 overflow-y-auto overscroll-contain px-4 py-5 sm:px-6 space-y-5"
        >
          {(previewVideoSrc || previewPosterSrc) && (
            <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.16)" className="p-4">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-xs font-semibold text-slate-100">
                  <Film className="h-3.5 w-3.5 text-indigo-400" />
                  <span>In-Browser 9:16 Short &amp; Cover Poster Preview</span>
                </div>
                <span className="rounded-md border border-white/[0.08] bg-white/[0.04] px-2 py-0.5 font-mono text-[10px] text-slate-300">
                  {episode.storage_video_url ? 'Supabase Storage CDN' : 'Local Studio Media'}
                </span>
              </div>
              <div className="flex flex-wrap items-start gap-4">
                {previewVideoSrc && (
                  <div className="w-32 sm:w-36 shrink-0 overflow-hidden rounded-xl border border-white/[0.14] bg-black aspect-[9/16] shadow-lg">
                    <video
                      key={previewVideoSrc}
                      src={previewVideoSrc}
                      poster={previewPosterSrc || undefined}
                      controls
                      playsInline
                      preload="metadata"
                      className="h-full w-full object-cover"
                    />
                  </div>
                )}
                {previewPosterSrc && (
                  <div className="w-32 sm:w-36 shrink-0 overflow-hidden rounded-xl border border-white/[0.14] bg-black aspect-[9/16] shadow-lg">
                    <img
                      src={previewPosterSrc}
                      alt={`Ep ${episode.episode_id} cover poster`}
                      className="h-full w-full object-cover"
                    />
                  </div>
                )}
                <div className="min-w-[170px] flex-1 space-y-2 text-xs text-slate-400">
                  <div className="rounded-lg border border-white/[0.06] bg-[#070B15]/80 px-3 py-2">
                    <div className="text-[10px] uppercase tracking-wider text-slate-500">
                      Visual Mode
                    </div>
                    <div className="mt-0.5 font-mono text-slate-200">
                      {episode.visual_mode || '-'}
                    </div>
                  </div>
                  <div className="rounded-lg border border-white/[0.06] bg-[#070B15]/80 px-3 py-2">
                    <div className="text-[10px] uppercase tracking-wider text-slate-500">
                      Lady Mascot Guide
                    </div>
                    <div className="mt-0.5 font-mono text-slate-200">
                      {episode.use_mascot ? 'ON (Explainer Track)' : 'OFF (Pure Storyboard)'}
                    </div>
                  </div>
                  {episode.critic_score != null && (
                    <div className="rounded-lg border border-emerald-500/20 bg-emerald-500/5 px-3 py-2">
                      <div className="text-[10px] uppercase tracking-wider text-emerald-400/80">
                        Brain Critic Score
                      </div>
                      <div className="mt-0.5 font-mono text-sm font-semibold text-emerald-300">
                        {episode.critic_score}/100
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </CardSpotlight>
          )}

          {inlineNote && (
            <div
              role="status"
              className="flex items-center justify-between gap-2 rounded-xl border border-emerald-500/35 bg-emerald-500/10 px-3.5 py-2.5 text-xs text-emerald-200"
            >
              <span className="inline-flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
                {inlineNote}
              </span>
              <button
                type="button"
                onClick={() => setInlineNote('')}
                className="rounded-md p-1 text-emerald-300 hover:bg-emerald-500/20"
                aria-label="Dismiss notice"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="flex items-center gap-2 rounded-xl border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200"
            >
              <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {/* Live Platform Performance & Retention (2.2) */}
          <div className="rounded-xl border border-emerald-500/20 bg-[#0A1320]/85 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <BarChart2 className="h-3.5 w-3.5 text-emerald-400" />
                <h3 className="font-mono text-[11px] uppercase tracking-wider text-slate-300">
                  Live Platform Performance &amp; Retention
                </h3>
              </div>
              {epAnalytics.avgRetentionPct != null && (
                <span className="rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] text-emerald-200">
                  Avg Retention {epAnalytics.avgRetentionPct}%
                </span>
              )}
            </div>

            {epAnalytics.rows.length === 0 ? (
              <p className="text-[11px] text-slate-400">
                No platform metrics synced for Ep #{episode.episode_id} yet.
              </p>
            ) : (
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                {epAnalytics.rows.map((r) => {
                  const ret = r.avg_view_percentage != null ? Number(r.avg_view_percentage) : null;
                  return (
                    <div
                      key={r.platform}
                      className="rounded-lg border border-white/[0.08] bg-[#070B15]/90 p-2.5 text-xs space-y-1.5"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-[10px] uppercase text-indigo-300">{r.platform}</span>
                        <span className="font-mono text-[10px] text-emerald-300">
                          {ret != null ? `${ret}%` : '—'}
                        </span>
                      </div>
                      <div className="font-mono text-[11px] text-slate-200">
                        {Number(r.views || 0).toLocaleString()} views · {Number(r.likes || 0)} likes · {Number(r.comments || 0)} cmt
                      </div>
                      {ret != null && (
                        <div className="h-1 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            className="h-full rounded-full bg-gradient-to-r from-indigo-400 to-emerald-400"
                            style={{ width: `${Math.min(100, Math.max(5, ret))}%` }}
                          />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Schedule & Production State */}
          <div className="rounded-xl border border-white/[0.08] bg-[#0E1526]/70 p-4 space-y-3">
            <h3 className="font-mono text-[11px] uppercase tracking-wider text-slate-400">
              Schedule &amp; Pipeline State
            </h3>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-slate-300">Status</span>
                <select
                  value={form.status}
                  onChange={(e) => setForm({ ...form, status: e.target.value })}
                  className="w-full min-h-[40px] rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                >
                  <option value="pending">pending</option>
                  <option value="generated">generated</option>
                  <option value="scheduled">scheduled</option>
                  <option value="uploaded">uploaded</option>
                </select>
              </label>

              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-slate-300">Schedule Slot</span>
                <select
                  value={form.slot}
                  onChange={(e) => setForm({ ...form, slot: e.target.value })}
                  className="w-full min-h-[40px] rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                >
                  {PIPELINE_SLOTS.filter((s) => s.value !== 'all').map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.value} ({s.time})
                    </option>
                  ))}
                </select>
              </label>

              <label className="block space-y-1.5">
                <span className="text-xs font-medium text-slate-300">Scheduled Date (IST)</span>
                <input
                  type="date"
                  value={form.scheduled_date}
                  onChange={(e) => setForm({ ...form, scheduled_date: e.target.value })}
                  className="w-full min-h-[40px] rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </label>
            </div>
          </div>

          {/* Core Narrative & Live Micro-Critics */}
          <div className="rounded-xl border border-white/[0.08] bg-[#0E1526]/70 p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-mono text-[11px] uppercase tracking-wider text-slate-400">
                Story &amp; 0.0s Hook Direction
              </h3>
              <span className="text-[11px] text-slate-500">
                Live micro-critic checks validate hook punch &amp; clarity
              </span>
            </div>

            <label className="block space-y-1.5">
              <span className="text-xs font-medium text-slate-300">Episode Title</span>
              <input
                type="text"
                required
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
                className="w-full min-h-[40px] rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-300">0.0s–3.0s Opening Hook</span>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                      hookOk
                        ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                        : 'border-amber-500/35 bg-amber-500/10 text-amber-200'
                    }`}
                  >
                    Hook {metrics.hookWords}/18w {hookOk ? '✓' : ''}
                  </span>
                  <span
                    className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                      !metrics.clicheMatch && metrics.hookWords > 0
                        ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                        : 'border-rose-500/35 bg-rose-500/10 text-rose-200'
                    }`}
                  >
                    {metrics.clicheMatch
                      ? `Cliché: "${metrics.clicheMatch}"`
                      : metrics.hookWords > 0
                      ? 'Cliché-free ✓'
                      : 'Hook empty'}
                  </span>
                </div>
              </div>
              <textarea
                rows={2}
                value={form.hook}
                onChange={(e) => setForm({ ...form, hook: e.target.value })}
                placeholder="Start mid-action or with an irresistible curiosity gap at 0.0s..."
                className="w-full rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-xs leading-relaxed text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
              <p className="text-[11px] text-slate-500">
                Keep under 18 words with zero greetings so Whisper lands an instant 0.0s scroll-stopper.
              </p>
            </label>

            <label className="block space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-300">Core Kid-Friendly Takeaway</span>
                <span
                  className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                    metrics.hasTakeaway
                      ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                      : 'border-slate-500/30 bg-slate-800 text-slate-400'
                  }`}
                >
                  {metrics.hasTakeaway ? 'Clear Moral ✓' : 'Add takeaway'}
                </span>
              </div>
              <textarea
                rows={2}
                value={form.takeaway}
                onChange={(e) => setForm({ ...form, takeaway: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-xs leading-relaxed text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-300">Visual Direction Idea</span>
                <span
                  className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                    metrics.hasVisualIdea
                      ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                      : 'border-slate-500/30 bg-slate-800 text-slate-400'
                  }`}
                >
                  {metrics.hasVisualIdea ? 'Visual Brief ✓' : 'Add visual note'}
                </span>
              </div>
              <textarea
                rows={2}
                value={form.visual_idea}
                onChange={(e) => setForm({ ...form, visual_idea: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-xs leading-relaxed text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>
          </div>

          {/* Platform Distribution Metadata & SEO Guards */}
          <div className="rounded-xl border border-white/[0.08] bg-[#0E1526]/70 p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-mono text-[11px] uppercase tracking-wider text-slate-400">
                Platform Distribution Metadata
              </h3>
              <span className="text-[11px] text-slate-500">
                Enforces YT 75-char title &amp; 460-byte tag API caps
              </span>
            </div>

            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <label htmlFor="inspector-yt-title" className="font-medium text-slate-300">
                  YouTube Title (must include #shorts)
                </label>
                <div className="flex flex-wrap items-center gap-1.5">
                  {metrics.hasShortsTag ? (
                    <span className="rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                      #shorts ✓
                    </span>
                  ) : (
                    <button
                      type="button"
                      onClick={handleAppendShorts}
                      className="inline-flex items-center gap-1 rounded-full border border-amber-400/40 bg-amber-500/15 px-2.5 py-0.5 font-mono text-[10px] font-medium text-amber-200 hover:bg-amber-500/25"
                    >
                      <Sparkles className="h-2.5 w-2.5" />
                      + #shorts
                    </button>
                  )}
                  <span
                    className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                      metrics.ytTitleLen > 75
                        ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                        : ytTitleOk
                        ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                        : 'border-slate-500/30 bg-slate-800 text-slate-300'
                    }`}
                  >
                    {metrics.ytTitleLen} / 75 chars
                  </span>
                  <button
                    type="button"
                    onClick={() => handleCopy('yt_title', form.youtube_title)}
                    className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2 py-0.5 text-[10px] text-slate-300 hover:border-indigo-400/40 hover:text-white"
                    title="Copy YouTube Title"
                  >
                    {copiedField === 'yt_title' ? (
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
              </div>
              <input
                id="inspector-yt-title"
                type="text"
                value={form.youtube_title}
                onChange={(e) => setForm({ ...form, youtube_title: e.target.value })}
                className={`w-full min-h-[40px] rounded-lg border bg-[#090D16] px-3 py-2 text-xs text-slate-100 focus:outline-none ${
                  metrics.ytTitleLen > 75
                    ? 'border-rose-500/60 focus:border-rose-400'
                    : 'border-slate-400/20 focus:border-indigo-400'
                }`}
              />
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2 text-xs">
                <label htmlFor="inspector-yt-desc" className="font-medium text-slate-300">
                  YouTube Description
                </label>
                <button
                  type="button"
                  onClick={() => handleCopy('yt_desc', form.youtube_description)}
                  className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2 py-0.5 text-[10px] text-slate-300 hover:border-indigo-400/40 hover:text-white"
                >
                  {copiedField === 'yt_desc' ? (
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
              <textarea
                id="inspector-yt-desc"
                rows={4}
                value={form.youtube_description}
                onChange={(e) => setForm({ ...form, youtube_description: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-xs leading-relaxed text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </div>

            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <label htmlFor="inspector-yt-tags" className="font-medium text-slate-300">
                  YouTube Tags (comma-separated)
                </label>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span
                    className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                      !tagsOk
                        ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                        : 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300'
                    }`}
                  >
                    {metrics.tagsCount} tags · {metrics.tagsByteLen} / 460B {tagsOk ? '✓' : ''}
                  </span>
                  {!tagsOk && (
                    <button
                      type="button"
                      onClick={handleTrimTagsTo460}
                      className="inline-flex items-center gap-1 rounded-full border border-amber-400/40 bg-amber-500/15 px-2.5 py-0.5 font-mono text-[10px] font-medium text-amber-200 hover:bg-amber-500/25"
                    >
                      <Wand2 className="h-2.5 w-2.5" />
                      Fit &le; 460B
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => handleCopy('yt_tags', form.youtube_tags_str)}
                    className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2 py-0.5 text-[10px] text-slate-300 hover:border-indigo-400/40 hover:text-white"
                  >
                    {copiedField === 'yt_tags' ? (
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
              </div>
              <textarea
                id="inspector-yt-tags"
                rows={2}
                value={form.youtube_tags_str}
                onChange={(e) => setForm({ ...form, youtube_tags_str: e.target.value })}
                className={`w-full rounded-lg border bg-[#090D16] px-3 py-2 font-mono text-xs text-slate-100 focus:outline-none ${
                  !tagsOk
                    ? 'border-rose-500/60 focus:border-rose-400'
                    : 'border-slate-400/20 focus:border-indigo-400'
                }`}
              />
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between gap-2 text-xs">
                <label htmlFor="inspector-ig-caption" className="font-medium text-slate-300">
                  Instagram / Facebook Caption
                </label>
                <button
                  type="button"
                  onClick={() => handleCopy('ig_caption', form.instagram_caption)}
                  className="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-white/[0.04] px-2 py-0.5 text-[10px] text-slate-300 hover:border-indigo-400/40 hover:text-white"
                >
                  {copiedField === 'ig_caption' ? (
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
              <textarea
                id="inspector-ig-caption"
                rows={4}
                value={form.instagram_caption}
                onChange={(e) => setForm({ ...form, instagram_caption: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 text-xs leading-relaxed text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-300">YouTube URL</span>
                  {safeHttpUrl(form.youtube_url) && (
                    <a
                      href={safeHttpUrl(form.youtube_url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded-md border border-indigo-400/25 bg-indigo-500/10 px-2 py-0.5 font-mono text-[10px] text-indigo-200 hover:bg-indigo-500/20"
                    >
                      Open <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
                <input
                  type="url"
                  value={form.youtube_url}
                  onChange={(e) => setForm({ ...form, youtube_url: e.target.value })}
                  placeholder="https://www.youtube.com/shorts/..."
                  className="w-full min-h-[40px] rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 font-mono text-[11px] text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
              </label>

              <label className="block space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-300">Instagram URL</span>
                  {safeHttpUrl(form.instagram_url) && (
                    <a
                      href={safeHttpUrl(form.instagram_url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded-md border border-indigo-400/25 bg-indigo-500/10 px-2 py-0.5 font-mono text-[10px] text-indigo-200 hover:bg-indigo-500/20"
                    >
                      Open <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
                <input
                  type="url"
                  value={form.instagram_url}
                  onChange={(e) => setForm({ ...form, instagram_url: e.target.value })}
                  placeholder="https://www.instagram.com/reel/..."
                  className="w-full min-h-[40px] rounded-lg border border-slate-400/20 bg-[#090D16] px-3 py-2 font-mono text-[11px] text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
              </label>
            </div>
          </div>
        </form>

        {/* Footer */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-t border-white/[0.08] bg-[#090D16] px-4 py-3.5 sm:px-6">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[11px] text-slate-400">
              Target: {mode === 'supabase' ? 'Supabase public.episodes' : 'tinygenius/data/episodes_status.json'}
            </span>
            {isDirty && (
              <span className="rounded-full border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] text-amber-200">
                Unsaved edits
              </span>
            )}
          </div>
          <div className="flex items-center justify-end gap-2.5">
            <button
              type="button"
              onClick={onClose}
              className="min-h-[40px] rounded-xl border border-white/[0.12] bg-white/[0.03] px-4 py-2 text-xs font-medium text-slate-300 hover:bg-white/[0.08] hover:text-white transition-colors"
            >
              Cancel
            </button>
            <MovingBorderButton
              type="submit"
              form="inspector-form"
              disabled={saving}
              className="min-h-[40px] px-4 py-2"
            >
              <Save className="h-3.5 w-3.5" />
              <span>{saving ? 'Saving...' : commitLabel}</span>
            </MovingBorderButton>
          </div>
        </div>
      </aside>
    </div>
  );
}
