import React, { useEffect, useState } from 'react';
import { CheckCircle2, Cloud, Eye, RefreshCw, Save, Server, ShieldCheck } from 'lucide-react';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { MovingBorderButton } from './aceternity/MovingBorder';
import { clearStoredPat, saveSettings } from '../services/zinkerApi';

export default function SettingsView({
  config,
  overview,
  onConnectAndSync,
  syncing,
  lastSyncedAt,
  showToast,
}) {
  const [draftCfg, setDraftCfg] = useState(config);
  const [envDraft, setEnvDraft] = useState({
    ZINKER_FREE_TIER_ONLY: 'true',
    ZINKER_DRY_RUN: 'true',
    ZINKER_TTS_PROVIDER: 'edge_tts',
    ZINKER_EDGE_TTS_VOICE: 'en-US-ChristopherNeural',
    ZINKER_YOUTUBE_DEFAULT_PRIVACY: 'public',
    ZINKER_TIMEZONE: 'Asia/Kolkata',
  });
  const [savingEnv, setSavingEnv] = useState(false);

  useEffect(() => {
    setDraftCfg(config);
  }, [config]);

  useEffect(() => {
    if (overview?.settings) {
      setEnvDraft((prev) => ({ ...prev, ...overview.settings }));
    }
  }, [overview]);

  const uploaders = overview?.uploaders || {};
  const readinessRows = [
    { name: 'YouTube Channel Lock', ready: uploaders.youtube?.ready, detail: uploaders.youtube?.details || 'UC4t3S6Ulmqm4b_3McQcfjoQ' },
    { name: 'Instagram Reels', ready: uploaders.instagram?.ready, detail: uploaders.instagram?.details || '@zinker_stickman' },
    { name: 'Facebook Page Reels', ready: uploaders.facebook?.ready, detail: uploaders.facebook?.details || 'Zinker FB Page' },
    { name: 'Groq LLM Engine', ready: uploaders.groq?.ready, detail: uploaders.groq?.model || 'openai/gpt-oss-120b' },
    { name: 'Cloudflare Flux Art', ready: uploaders.cloudflare?.ready, detail: uploaders.cloudflare?.model || '@cf/black-forest-labs/flux-1-schnell' },
    { name: 'Zinker Supabase Sync', ready: uploaders.supabase?.reachable, detail: uploaders.supabase?.url || 'Isolated Postgres + Storage' },
  ];

  const modes = [
    { id: 'local', title: 'Local Zinker Studio API', desc: 'Connects to zinker/dashboard/server.py (:8788) for Storyline creation, MP4 preview & live uploads.', icon: Server },
    { id: 'github', title: 'GitHub Cloud API', desc: 'Triggers zinker_pipeline.yml workflow dispatches remotely.', icon: Cloud },
    { id: 'demo', title: 'Offline Preview', desc: 'Browse local UI fixtures without local backend.', icon: Eye },
  ];

  const handleSaveEnv = async (e) => {
    e.preventDefault();
    setSavingEnv(true);
    try {
      await saveSettings(config, envDraft);
      showToast('Saved safe Zinker settings to zinker/.env');
    } catch (err) {
      showToast(`Settings save failed: ${err.message}`, 'err');
    } finally {
      setSavingEnv(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Zinker Isolation & Channel Locks */}
      <CardSpotlight className="p-5 space-y-4">
        <div className="flex items-center gap-2 text-sm font-bold text-white">
          <ShieldCheck className="h-4 w-4 text-emerald-400" />
          <span>Zinker Channel Locks &amp; Credential Readiness</span>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {readinessRows.map((row) => (
            <div
              key={row.name}
              className="rounded-xl border border-white/[0.09] bg-[#060A14]/80 p-3 text-xs space-y-1"
            >
              <div className="flex items-center justify-between">
                <span className="font-semibold text-white">{row.name}</span>
                <span
                  className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 font-mono text-[10px] ${
                    row.ready
                      ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-400/30'
                      : 'bg-amber-500/15 text-amber-300 border border-amber-400/30'
                  }`}
                >
                  <CheckCircle2 className="h-3 w-3" />
                  {row.ready ? 'READY' : 'CHECK'}
                </span>
              </div>
              <div className="text-[11px] text-slate-400 truncate">{row.detail}</div>
            </div>
          ))}
        </div>
      </CardSpotlight>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Connection Mode */}
        <CardSpotlight className="p-5 space-y-4 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-white">Dashboard Connection Mode</h3>
            {lastSyncedAt && <span className="font-mono text-[10px] text-slate-400">Synced {lastSyncedAt} IST</span>}
          </div>
          <div className="space-y-2">
            {modes.map((m) => {
              const Icon = m.icon;
              const active = draftCfg.mode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => {
                    if (m.id !== 'github') clearStoredPat();
                    setDraftCfg({
                      ...draftCfg,
                      mode: m.id,
                      ...(m.id !== 'github' ? { pat: '' } : {}),
                    });
                  }}
                  className={`w-full flex items-start gap-3 rounded-xl border p-3 text-left transition-colors ${
                    active ? 'border-orange-400/45 bg-orange-500/15' : 'border-white/[0.08] bg-[#060A14]/70'
                  }`}
                >
                  <Icon className={`h-4 w-4 mt-0.5 ${active ? 'text-orange-300' : 'text-slate-400'}`} />
                  <div>
                    <div className="font-semibold text-white">{m.title}</div>
                    <div className="text-[11px] text-slate-400">{m.desc}</div>
                  </div>
                </button>
              );
            })}
          </div>
          {draftCfg.mode === 'local' && (
            <div>
              <label className="mb-1 block text-slate-400">Local Zinker Studio URL</label>
              <input
                type="text"
                value={draftCfg.localUrl}
                onChange={(e) => setDraftCfg({ ...draftCfg, localUrl: e.target.value })}
                className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
              />
            </div>
          )}
          {draftCfg.mode === 'github' && (
            <div className="space-y-2">
              <input
                type="text"
                value={draftCfg.owner}
                onChange={(e) => setDraftCfg({ ...draftCfg, owner: e.target.value })}
                placeholder="GitHub Owner"
                className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
              />
              <input
                type="text"
                value={draftCfg.repo}
                onChange={(e) => setDraftCfg({ ...draftCfg, repo: e.target.value })}
                placeholder="GitHub Repo"
                className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
              />
              <input
                type="password"
                value={draftCfg.pat}
                onChange={(e) => setDraftCfg({ ...draftCfg, pat: e.target.value })}
                placeholder="GitHub PAT (session-only in memory, never saved)"
                autoComplete="off"
                className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
              />
              <div className="text-[10px] text-slate-400">
                Kept in memory for this tab session only; never persisted to localStorage.
              </div>
            </div>
          )}
          <MovingBorderButton disabled={syncing} onClick={() => onConnectAndSync(draftCfg)}>
            <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
            <span>Save &amp; Sync Studio</span>
          </MovingBorderButton>
        </CardSpotlight>

        {/* Safe zinker/.env Controls */}
        <CardSpotlight className="p-5 space-y-4 text-xs">
          <h3 className="text-sm font-bold text-white">Runtime Settings (`zinker/.env`)</h3>
          <form onSubmit={handleSaveEnv} className="space-y-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-slate-400">ZINKER_DRY_RUN</label>
                <select
                  value={envDraft.ZINKER_DRY_RUN}
                  onChange={(e) => setEnvDraft({ ...envDraft, ZINKER_DRY_RUN: e.target.value })}
                  className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                >
                  <option value="true">true (safe preview)</option>
                  <option value="false">false (live publish enabled)</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-slate-400">ZINKER_YOUTUBE_DEFAULT_PRIVACY</label>
                <select
                  value={envDraft.ZINKER_YOUTUBE_DEFAULT_PRIVACY}
                  onChange={(e) => setEnvDraft({ ...envDraft, ZINKER_YOUTUBE_DEFAULT_PRIVACY: e.target.value })}
                  className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                >
                  <option value="public">public</option>
                  <option value="unlisted">unlisted</option>
                  <option value="private">private</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-slate-400">ZINKER_TTS_PROVIDER</label>
                <input
                  type="text"
                  value={envDraft.ZINKER_TTS_PROVIDER}
                  onChange={(e) => setEnvDraft({ ...envDraft, ZINKER_TTS_PROVIDER: e.target.value })}
                  className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                />
              </div>
              <div>
                <label className="mb-1 block text-slate-400">ZINKER_EDGE_TTS_VOICE</label>
                <input
                  type="text"
                  value={envDraft.ZINKER_EDGE_TTS_VOICE}
                  onChange={(e) => setEnvDraft({ ...envDraft, ZINKER_EDGE_TTS_VOICE: e.target.value })}
                  className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-slate-100"
                />
              </div>
            </div>
            <button
              type="submit"
              disabled={savingEnv}
              className="inline-flex items-center gap-1.5 rounded-xl bg-orange-500 px-4 py-2 font-bold text-slate-950 hover:brightness-110 disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              <span>{savingEnv ? 'Saving...' : 'Save Runtime Settings'}</span>
            </button>
          </form>
        </CardSpotlight>
      </div>
    </div>
  );
}
