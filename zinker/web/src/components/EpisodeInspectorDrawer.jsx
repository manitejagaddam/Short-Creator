import React, { useEffect, useMemo, useState } from 'react';
import { AnimatePresence, motion as Motion } from 'framer-motion';
import {
  CheckCircle2,
  ExternalLink,
  Film,
  Play,
  Save,
  UploadCloud,
  X,
} from 'lucide-react';
import StatusPill from './StatusPill';
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';
import { safeHttpUrl } from '../utils/formatters';

function buildForm(ep) {
  return {
    status: ep.status || 'pending',
    engine: 'zinker_v2',
    slot: ep.slot || 'morning_0900',
    scheduled_date: ep.scheduled_date || '',
    genre: ep.genre || 'Daily Life Relatable',
    title: ep.title || '',
    hook_line: ep.hook_line || '',
    problem: ep.problem || '',
    lesson: ep.lesson || '',
    twist: ep.twist || '',
    playlist_name: ep.playlist_name || 'Zinker Comedy Shorts',
    youtube_privacy: ep.youtube_privacy || 'public',
    youtube_title: ep.youtube_title || `${ep.title || ''} #shorts`.trim(),
    youtube_description: ep.youtube_description || '',
    instagram_caption: ep.instagram_caption || '',
    youtube_url: ep.youtube_url || '',
    instagram_url: ep.instagram_url || '',
    facebook_url: ep.facebook_url || '',
  };
}

export default function EpisodeInspectorDrawer({
  episode,
  localUrl = 'http://127.0.0.1:8788',
  onClose,
  onSave,
  onRenderOnly,
  onRunPublish,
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
    setForm(buildForm(episode));
    setError('');
  }, [episode]);

  useEffect(() => {
    if (!episode) return undefined;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [episode, onClose]);

  const metrics = useMemo(() => {
    if (!form) return { titleLen: 0, hookWords: 0 };
    return {
      titleLen: form.title.trim().length,
      ytTitleLen: form.youtube_title.trim().length,
      hookWords: form.hook_line.trim() ? form.hook_line.trim().split(/\s+/).length : 0,
    };
  }, [form]);

  const mediaBase = localUrl.replace(/\/+$/, '');
  const videoSrc = episode?.video_url
    ? `${mediaBase}${episode.video_url}?v=${encodeURIComponent(episode.updated_at || '1')}`
    : null;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!episode || !form) return;
    if (form.title.trim().length >= 60) {
      setError('Episode title must be under 60 characters for Zinker preflight compliance.');
      return;
    }
    setError('');
    await onSave(episode.episode_id, {
      status: form.status,
      engine: form.engine,
      slot: form.slot,
      scheduled_date: form.scheduled_date,
      genre: form.genre,
      title: form.title.trim(),
      hook_line: form.hook_line.trim(),
      problem: form.problem.trim(),
      lesson: form.lesson.trim(),
      twist: form.twist.trim(),
      playlist_name: form.playlist_name.trim(),
      youtube_privacy: form.youtube_privacy,
      youtube_title: form.youtube_title.trim(),
      youtube_description: form.youtube_description.trim(),
      instagram_caption: form.instagram_caption.trim(),
      youtube_url: form.youtube_url.trim(),
      instagram_url: form.instagram_url.trim(),
      facebook_url: form.facebook_url.trim(),
    });
  };

  return (
    <AnimatePresence>
      {episode && form && (
        <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label={`Inspect EP${episode.episode_id}`}>
          <Motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="fixed inset-0 bg-black/75 backdrop-blur-sm"
            onClick={onClose}
          />
          <Motion.aside
            initial={{ opacity: 0, x: 28 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 28 }}
            transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
            className="relative z-10 flex h-full w-full max-w-2xl flex-col border-l border-white/[0.1] bg-[#070B15] shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-white/[0.08] px-5 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs font-bold text-orange-300">
                    EP{String(episode.episode_id).padStart(2, '0')}
                  </span>
                  <StatusPill status={form.status} />
                  <span className="rounded-full border border-white/[0.12] bg-white/[0.04] px-2 py-0.5 font-mono text-[10px] text-slate-300">
                    Zinker V2 AI
                  </span>
                </div>
                <h2 className="mt-1 truncate text-base font-bold text-white">{episode.title}</h2>
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label="Close inspector"
                className="rounded-xl border border-white/[0.1] p-2 text-slate-400 hover:bg-white/[0.06] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-orange-400"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={handleSubmit} className="contain-scroll flex-1 overflow-y-auto p-5 space-y-5">
              {/* Media Preview Section */}
              <div className="grid grid-cols-1 gap-4 rounded-2xl border border-white/[0.08] bg-[#0B1222]/80 p-4 sm:grid-cols-12">
                <div className="sm:col-span-5">
                  {videoSrc ? (
                    <video
                      key={videoSrc}
                      src={videoSrc}
                      controls
                      playsInline
                      className="aspect-[9/16] w-full rounded-xl border border-white/[0.1] bg-black object-contain"
                    />
                  ) : (
                    <div className="flex aspect-[9/16] items-center justify-center rounded-xl border border-dashed border-white/[0.12] bg-[#060A14] text-center text-xs text-slate-500 p-3">
                      <div>
                        <Film className="mx-auto h-6 w-6 mb-1.5 opacity-60" />
                        MP4 not rendered yet
                      </div>
                    </div>
                  )}
                </div>
                <div className="sm:col-span-7 flex flex-col justify-between space-y-3 text-xs">
                  <div className="space-y-2">
                    <div className="flex items-center gap-1.5 font-mono text-[11px] text-emerald-300">
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      <span>Title Length: {metrics.titleLen}/59 · Hook: {metrics.hookWords} words</span>
                    </div>
                    {episode.keyframes?.length > 0 && (
                      <div>
                        <div className="mb-1 text-[10px] font-mono uppercase text-slate-400">Rendered Keyframes</div>
                        <div className="grid grid-cols-4 gap-1.5">
                          {episode.keyframes.slice(0, 4).map((kf) => (
                            <img
                              key={kf}
                              src={`${mediaBase}${kf}`}
                              alt="Keyframe"
                              className="aspect-[9/16] w-full rounded-lg border border-white/[0.1] object-cover"
                            />
                          ))}
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap gap-2">
                    <HoverBorderGradient type="button" onClick={() => onRenderOnly(episode)} className="px-3 py-1.5 text-xs">
                      <Play className="h-3 w-3" />
                      <span>Render MP4</span>
                    </HoverBorderGradient>
                    <MovingBorderButton type="button" onClick={() => onRunPublish(episode, false)}>
                      <UploadCloud className="h-3 w-3" />
                      <span>Publish Live</span>
                    </MovingBorderButton>
                  </div>
                </div>
              </div>

              {error && (
                <div className="rounded-xl border border-rose-500/40 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
                  {error}
                </div>
              )}

              {/* Core Fields */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-4 text-xs">
                <div>
                  <label className="mb-1 block text-slate-400">Engine</label>
                  <select
                    value={form.engine}
                    onChange={(e) => setForm({ ...form, engine: e.target.value })}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                  >
                    <option value="zinker_v2">Zinker V2 AI</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-slate-400">Status</label>
                  <select
                    value={form.status}
                    onChange={(e) => setForm({ ...form, status: e.target.value })}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                  >
                    <option value="pending">pending</option>
                    <option value="generated">generated</option>
                    <option value="scheduled">scheduled</option>
                    <option value="uploaded">uploaded</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-slate-400">Slot</label>
                  <select
                    value={form.slot}
                    onChange={(e) => setForm({ ...form, slot: e.target.value })}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                  >
                    <option value="morning_0900">morning_0900 (&lt;20s)</option>
                    <option value="afternoon_1430">afternoon_1430 (Cringe/Tease)</option>
                    <option value="evening_2000">evening_2000 (Comedy)</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-slate-400">Scheduled Date</label>
                  <input
                    type="date"
                    value={form.scheduled_date}
                    onChange={(e) => setForm({ ...form, scheduled_date: e.target.value })}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                  />
                </div>
              </div>

              <div className="space-y-3 text-xs">
                <div>
                  <label className="mb-1 block text-slate-400">Episode Title (&lt; 60 chars)</label>
                  <input
                    type="text"
                    value={form.title}
                    onChange={(e) => setForm({ ...form, title: e.target.value })}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-slate-400">0.0s Hook Line</label>
                  <input
                    type="text"
                    value={form.hook_line}
                    onChange={(e) => setForm({ ...form, hook_line: e.target.value })}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                  />
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-slate-400">Problem / Premise</label>
                    <textarea
                      rows={2}
                      value={form.problem}
                      onChange={(e) => setForm({ ...form, problem: e.target.value })}
                      className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">Takeaway / Lesson</label>
                    <textarea
                      rows={2}
                      value={form.lesson}
                      onChange={(e) => setForm({ ...form, lesson: e.target.value })}
                      className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                    />
                  </div>
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label className="mb-1 block text-slate-400">YouTube Playlist</label>
                    <input
                      type="text"
                      value={form.playlist_name}
                      onChange={(e) => setForm({ ...form, playlist_name: e.target.value })}
                      className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-slate-400">YouTube URL</label>
                    <div className="flex gap-1.5">
                      <input
                        type="text"
                        value={form.youtube_url}
                        onChange={(e) => setForm({ ...form, youtube_url: e.target.value })}
                        className="flex-1 rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                      />
                      {(() => {
                        const safeYtUrl = safeHttpUrl(form.youtube_url);
                        return safeYtUrl ? (
                          <a
                            href={safeYtUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="rounded-xl border border-white/[0.1] px-2.5 py-2 text-sky-300"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        ) : null;
                      })()}
                    </div>
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-end gap-2 border-t border-white/[0.08] pt-4">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-xl border border-white/[0.1] px-4 py-2 text-xs text-slate-300 hover:bg-white/[0.06]"
                >
                  Close
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-orange-500 px-4 py-2 text-xs font-bold text-slate-950 hover:brightness-110 disabled:opacity-50"
                >
                  <Save className="h-3.5 w-3.5" />
                  <span>{saving ? 'Saving...' : 'Save Changes'}</span>
                </button>
              </div>
            </form>
          </Motion.aside>
        </div>
      )}
    </AnimatePresence>
  );
}
