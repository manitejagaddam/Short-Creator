import React, { useEffect, useMemo, useState } from 'react';
import { ExternalLink, Film, Play, Save, X } from 'lucide-react';
import StatusPill from './StatusPill';
import { PIPELINE_SLOTS } from '../data/defaults';

export default function EpisodeInspectorDrawer({
  episode,
  onClose,
  onSave,
  onRun,
  mode,
  localUrl = 'http://127.0.0.1:8787',
  saving,
}) {
  const [form, setForm] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!episode) {
      setForm(null);
      setError('');
      return;
    }
    setForm({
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
    });
    setError('');
  }, [episode]);

  const metrics = useMemo(() => {
    if (!form) return { ytTitleLen: 0, tagsCount: 0, tagsJoinedLen: 0, tagsByteLen: 0 };
    const ytTitleLen = form.youtube_title.length;
    const tags = form.youtube_tags_str
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean);
    const joined = tags.join(',');
    const tagsByteLen = new TextEncoder().encode(joined).length;
    return {
      ytTitleLen,
      tagsCount: tags.length,
      tagsJoinedLen: joined.length,
      tagsByteLen,
      tags,
    };
  }, [form]);

  if (!episode || !form) return null;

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
    episode.storage_video_url ||
    (mode === 'local' && episode.video_url ? `${cleanLocal}${episode.video_url}` : '') ||
    (mode === 'local' && episode.video_path ? `${cleanLocal}/media/${episode.video_path}` : '');
  const previewPosterSrc =
    episode.storage_poster_url ||
    (mode === 'local' && episode.poster_url ? `${cleanLocal}${episode.poster_url}` : '') ||
    (mode === 'local' && episode.poster_path ? `${cleanLocal}/media/${episode.poster_path}` : '');

  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="Episode Inspector">
      <div
        className="fixed inset-0 bg-black/70 backdrop-blur-xs"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside className="relative z-10 flex h-full w-full max-w-2xl flex-col bg-[#0B101B] border-l border-slate-400/15 shadow-2xl">
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-slate-400/15 px-6 py-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs font-semibold text-indigo-300">
                EP {episode.episode_id} · #{episode.sequence_no || '-'}
              </span>
              <StatusPill status={form.status} />
              <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                Day {episode.day}
              </span>
            </div>
            <h2 className="mt-1 truncate text-base font-semibold text-slate-100">
              {episode.title}
            </h2>
            <p className="truncate text-xs text-slate-400">{episode.series}</p>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => onRun(episode, false)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-400/30 bg-indigo-500/15 px-2.5 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-500/25"
            >
              <Play className="h-3.5 w-3.5" />
              Run Slot
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
              aria-label="Close inspector"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Form Body */}
        <form id="inspector-form" onSubmit={handleSubmit} className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
          {(previewVideoSrc || previewPosterSrc) && (
            <div className="rounded-xl border border-slate-400/15 bg-[#111827] p-3.5">
              <div className="mb-2.5 flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                  <Film className="h-3.5 w-3.5 text-indigo-400" />
                  In-Browser Short &amp; Cover Poster Preview
                </div>
                <span className="font-mono text-[10px] text-slate-400">
                  {episode.storage_video_url ? 'Supabase Storage CDN' : 'Local Studio Media'}
                </span>
              </div>
              <div className="flex flex-wrap items-start gap-4">
                {previewVideoSrc && (
                  <div className="w-36 shrink-0 overflow-hidden rounded-lg border border-slate-400/20 bg-black aspect-[9/16]">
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
                  <div className="w-36 shrink-0 overflow-hidden rounded-lg border border-slate-400/20 bg-black aspect-[9/16]">
                    <img
                      src={previewPosterSrc}
                      alt={`Ep ${episode.episode_id} cover poster`}
                      className="h-full w-full object-cover"
                    />
                  </div>
                )}
                <div className="min-w-[160px] flex-1 space-y-1.5 text-[11px] text-slate-400">
                  <div>
                    Visual Mode:{' '}
                    <span className="font-mono text-slate-200">{episode.visual_mode || '-'}</span>
                  </div>
                  <div>
                    Mascot Guide:{' '}
                    <span className="font-mono text-slate-200">
                      {episode.use_mascot ? 'ON (Explainer)' : 'OFF (Clean Storyboard)'}
                    </span>
                  </div>
                  {episode.critic_score != null && (
                    <div>
                      Brain Critic Score:{' '}
                      <span className="font-mono text-emerald-300">{episode.critic_score}/100</span>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {error && (
            <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3.5 py-2.5 text-xs text-rose-200">
              {error}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">Status</span>
              <select
                value={form.status}
                onChange={(e) => setForm({ ...form, status: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                <option value="pending">pending</option>
                <option value="generated">generated</option>
                <option value="scheduled">scheduled</option>
                <option value="uploaded">uploaded</option>
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">Schedule Slot</span>
              <select
                value={form.slot}
                onChange={(e) => setForm({ ...form, slot: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              >
                {PIPELINE_SLOTS.filter((s) => s.value !== 'all').map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.value} ({s.time})
                  </option>
                ))}
              </select>
            </label>

            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">Scheduled Date (IST)</span>
              <input
                type="date"
                value={form.scheduled_date}
                onChange={(e) => setForm({ ...form, scheduled_date: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>
          </div>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Episode Title</span>
            <input
              type="text"
              required
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
              className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-sm text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">0.0s–3.0s Opening Hook</span>
            <textarea
              rows={2}
              value={form.hook}
              onChange={(e) => setForm({ ...form, hook: e.target.value })}
              className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Core Kid-Friendly Takeaway</span>
            <textarea
              rows={2}
              value={form.takeaway}
              onChange={(e) => setForm({ ...form, takeaway: e.target.value })}
              className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>

          <label className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Visual Direction Idea</span>
            <textarea
              rows={2}
              value={form.visual_idea}
              onChange={(e) => setForm({ ...form, visual_idea: e.target.value })}
              className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>

          <div className="border-t border-slate-400/15 pt-4 space-y-3">
            <h3 className="font-mono text-[11px] uppercase tracking-wider text-slate-400">
              Platform Distribution Metadata
            </h3>

            <label className="block space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-slate-300">YouTube Title (must include #shorts)</span>
                <span
                  className={`font-mono text-[11px] ${
                    metrics.ytTitleLen > 75 ? 'text-rose-400' : 'text-slate-400'
                  }`}
                >
                  {metrics.ytTitleLen} / 75 chars
                </span>
              </div>
              <input
                type="text"
                value={form.youtube_title}
                onChange={(e) => setForm({ ...form, youtube_title: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">YouTube Description</span>
              <textarea
                rows={4}
                value={form.youtube_description}
                onChange={(e) => setForm({ ...form, youtube_description: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-slate-300">YouTube Tags (comma-separated)</span>
                <span
                  className={`font-mono text-[11px] ${
                    metrics.tagsByteLen > 460 ? 'text-rose-400' : 'text-slate-400'
                  }`}
                >
                  {metrics.tagsCount} tags · {metrics.tagsByteLen} / 460 bytes
                </span>
              </div>
              <textarea
                rows={2}
                value={form.youtube_tags_str}
                onChange={(e) => setForm({ ...form, youtube_tags_str: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <label className="block space-y-1">
              <span className="text-xs font-medium text-slate-300">Instagram / Facebook Caption</span>
              <textarea
                rows={4}
                value={form.instagram_caption}
                onChange={(e) => setForm({ ...form, instagram_caption: e.target.value })}
                className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
              />
            </label>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block space-y-1">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-300">YouTube URL</span>
                  {form.youtube_url && (
                    <a
                      href={form.youtube_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 font-mono text-[10px] text-indigo-300 hover:text-indigo-200"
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
                  className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 font-mono text-[11px] text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
              </label>

              <label className="block space-y-1">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-300">Instagram URL</span>
                  {form.instagram_url && (
                    <a
                      href={form.instagram_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 font-mono text-[10px] text-indigo-300 hover:text-indigo-200"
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
                  className="w-full rounded-lg border border-slate-400/20 bg-[#111827] px-3 py-2 font-mono text-[11px] text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
              </label>
            </div>
          </div>
        </form>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-400/15 bg-[#090D16] px-6 py-3.5">
          <span className="font-mono text-[11px] text-slate-400">
            Target: {mode === 'supabase' ? 'Supabase public.episodes' : 'data/episodes_status.json'}
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-400/20 px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              form="inspector-form"
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-500 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-400 disabled:opacity-50 transition-colors"
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? 'Saving...' : commitLabel}
            </button>
          </div>
        </div>
      </aside>
    </div>
  );
}
