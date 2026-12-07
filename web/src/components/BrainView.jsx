import React, { useEffect, useState } from 'react';
import {
  BrainCircuit,
  Code2,
  Plus,
  RotateCcw,
  Save,
  ShieldAlert,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { DEFAULT_CONTENT_BRAIN } from '../data/defaults';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { BackgroundBeams } from './aceternity/Spotlight';
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';

const SERIES_TIMES = {
  devotional_stories: '07:30 IST · slot_1_0730',
  indian_history_wonders: '10:30 IST · slot_2_1030',
  animals_inventions: '13:30 IST · slot_3_1330',
  science_mysteries: '16:30 IST · slot_4_1630',
  space_cosmos: '19:00 IST · slot_5_1900',
  magical_math: '21:00 IST · slot_6_2100',
};

export default function BrainView({ brainData, onSaveBrain, saving, mode }) {
  const [draft, setDraft] = useState(() => structuredClone(brainData || DEFAULT_CONTENT_BRAIN));
  const [newCliche, setNewCliche] = useState('');
  const [newPattern, setNewPattern] = useState('');
  const [showJson, setShowJson] = useState(false);

  useEffect(() => {
    setDraft(structuredClone(brainData || DEFAULT_CONTENT_BRAIN));
  }, [brainData]);

  const hookEntries = Object.entries(draft.hook_frameworks || {});
  const retentionEntries = Object.entries(draft.retention_rules || {});
  const seriesEntries = Object.entries(draft.series_directives || {});
  const weights = draft.critic_rubric?.weights || {};
  const weightSum = Object.values(weights).reduce((acc, v) => acc + Number(v || 0), 0);

  const updateSeriesField = (seriesKey, field, value) => {
    setDraft((prev) => ({
      ...prev,
      series_directives: {
        ...prev.series_directives,
        [seriesKey]: {
          ...prev.series_directives[seriesKey],
          [field]: value,
        },
      },
    }));
  };

  const updateHookField = (hookKey, field, value) => {
    setDraft((prev) => ({
      ...prev,
      hook_frameworks: {
        ...prev.hook_frameworks,
        [hookKey]: {
          ...prev.hook_frameworks[hookKey],
          [field]: value,
        },
      },
    }));
  };

  const updateRetentionField = (ruleKey, field, value) => {
    setDraft((prev) => ({
      ...prev,
      retention_rules: {
        ...prev.retention_rules,
        [ruleKey]: {
          ...prev.retention_rules[ruleKey],
          [field]: value,
        },
      },
    }));
  };

  const addCliche = () => {
    const val = newCliche.trim();
    if (!val) return;
    if ((draft.banned_cliches || []).includes(val)) return;
    setDraft((prev) => ({
      ...prev,
      banned_cliches: [...(prev.banned_cliches || []), val],
    }));
    setNewCliche('');
  };

  const removeCliche = (idx) => {
    setDraft((prev) => ({
      ...prev,
      banned_cliches: prev.banned_cliches.filter((_, i) => i !== idx),
    }));
  };

  const addPattern = () => {
    const val = newPattern.trim();
    if (!val) return;
    setDraft((prev) => ({
      ...prev,
      winning_patterns: [...(prev.winning_patterns || []), val],
    }));
    setNewPattern('');
  };

  const removePattern = (idx) => {
    setDraft((prev) => ({
      ...prev,
      winning_patterns: prev.winning_patterns.filter((_, i) => i !== idx),
    }));
  };

  const saveLabel =
    mode === 'supabase'
      ? 'Save Brain to Supabase'
      : mode === 'github'
      ? 'Commit Brain to GitHub'
      : mode === 'local'
      ? 'Save to Local /api/brain'
      : 'Save Preview Brain';

  return (
    <div className="space-y-6">
      {/* Aceternity Spotlight Brain Header */}
      <CardSpotlight spotlightColor="rgba(168, 85, 247, 0.22)" className="p-5">
        <BackgroundBeams />
        <div className="relative z-10 flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2.5">
              <img
                src="./mascot/thinking.png"
                alt="AI Content Brain"
                className="h-9 w-9 rounded-xl border border-indigo-400/30 bg-[#070C18] object-contain p-0.5"
              />
              <div>
                <div className="flex items-center gap-2">
                  <BrainCircuit className="h-4 w-4 text-indigo-400" />
                  <h2 className="text-base font-semibold text-white">
                    AI Content Brain &amp; Critic Directives
                  </h2>
                  <span className="rounded-md border border-white/[0.1] bg-white/[0.06] px-2 py-0.5 font-mono text-[11px] text-slate-200">
                    v{draft.version || '1.0.0'}
                  </span>
                </div>
                <p className="mt-0.5 text-xs text-slate-400">
                  Steers script generation, visual prompting, and automated critic scoring in{' '}
                  <code className="font-mono text-slate-300">data/content_brain.json</code>.
                </p>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <HoverBorderGradient onClick={() => setShowJson((v) => !v)}>
              <Code2 className="h-3.5 w-3.5" />
              <span>{showJson ? 'Hide JSON' : 'Inspect JSON'}</span>
            </HoverBorderGradient>
            <HoverBorderGradient onClick={() => setDraft(structuredClone(DEFAULT_CONTENT_BRAIN))}>
              <RotateCcw className="h-3.5 w-3.5" />
              <span>Reset Defaults</span>
            </HoverBorderGradient>
            <MovingBorderButton
              disabled={saving}
              onClick={() => onSaveBrain(draft)}
            >
              <Save className="h-3.5 w-3.5" />
              <span>{saving ? 'Saving...' : saveLabel}</span>
            </MovingBorderButton>
          </div>
        </div>

        <div className="relative z-10 mt-4 grid grid-cols-1 gap-3 border-t border-white/[0.08] pt-4 sm:grid-cols-2">
          <label className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Active Reasoning Strategy</span>
            <input
              type="text"
              value={draft.active_strategy || ''}
              onChange={(e) => setDraft({ ...draft, active_strategy: e.target.value })}
              className="w-full rounded-xl border border-white/[0.1] bg-[#060A14]/90 px-3 py-2 font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
          </label>
          <div className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Last Updated</span>
            <div className="rounded-xl border border-white/[0.08] bg-[#060A14]/90 px-3 py-2 font-mono text-xs text-slate-400">
              {draft.updated_at || '—'}
            </div>
          </div>
        </div>
      </CardSpotlight>

      {showJson && (
        <section className="studio-surface rounded-xl p-4">
          <pre className="max-h-80 overflow-auto rounded-lg bg-[#0B101B] p-4 font-mono text-[11px] text-slate-300">
            {JSON.stringify(draft, null, 2)}
          </pre>
        </section>
      )}

      {/* Hook Frameworks & Retention Rules */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
        <section className="studio-surface rounded-xl p-5 space-y-4">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">Hook Frameworks</h3>
            <p className="text-xs text-slate-400">
              Proven opening formulas selected per series during script synthesis.
            </p>
          </div>
          <div className="space-y-3">
            {hookEntries.map(([hookKey, hf]) => (
              <div key={hookKey} className="studio-elevated rounded-lg p-3.5 space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[11px] text-indigo-300">{hookKey}</span>
                    <span className="text-xs font-semibold text-slate-100">{hf.label}</span>
                  </div>
                  <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={hf.enabled !== false}
                      onChange={(e) => updateHookField(hookKey, 'enabled', e.target.checked)}
                      className="rounded border-slate-500 bg-slate-900 text-indigo-500 focus:ring-indigo-500"
                    />
                    Active
                  </label>
                </div>
                <textarea
                  rows={2}
                  value={hf.formula || ''}
                  onChange={(e) => updateHookField(hookKey, 'formula', e.target.value)}
                  className="w-full rounded-md border border-slate-400/15 bg-[#0B101B] px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
                <input
                  type="text"
                  value={hf.example || ''}
                  onChange={(e) => updateHookField(hookKey, 'example', e.target.value)}
                  placeholder="Example hook line..."
                  className="w-full rounded-md border border-slate-400/15 bg-[#0B101B] px-2.5 py-1.5 text-[11px] text-slate-400 focus:border-indigo-400 focus:outline-none"
                />
              </div>
            ))}
          </div>
        </section>

        <section className="studio-surface rounded-xl p-5 space-y-4">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">Retention &amp; Pacing Rules</h3>
            <p className="text-xs text-slate-400">
              Structural constraints enforced across every 45-second Short.
            </p>
          </div>
          <div className="space-y-3">
            {retentionEntries.map(([ruleKey, rr]) => (
              <div key={ruleKey} className="studio-elevated rounded-lg p-3.5 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="text-xs font-semibold text-slate-100">{rr.label}</span>
                    <span className="font-mono text-[10px] text-slate-400">{ruleKey}</span>
                  </div>
                  <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={rr.enabled !== false}
                      onChange={(e) => updateRetentionField(ruleKey, 'enabled', e.target.checked)}
                      className="rounded border-slate-500 bg-slate-900 text-indigo-500"
                    />
                    Enabled
                  </label>
                </div>
                <textarea
                  rows={2}
                  value={rr.rule || ''}
                  onChange={(e) => updateRetentionField(ruleKey, 'rule', e.target.value)}
                  className="w-full rounded-md border border-slate-400/15 bg-[#0B101B] px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
              </div>
            ))}
          </div>
        </section>
      </div>

      {/* Per-Series Tone & Visual Directives */}
      <section className="studio-surface rounded-xl p-5 space-y-4">
        <div>
          <h3 className="text-sm font-semibold text-slate-100">
            Per-Series Tone &amp; Visual Directives (6 Tracks)
          </h3>
          <p className="text-xs text-slate-400">
            Storytelling tracks preserve Mascot OFF; STEM explainer tracks run Animated Diagrams + Mascot ON.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {seriesEntries.map(([seriesKey, sd]) => (
            <div key={seriesKey} className="studio-elevated rounded-xl p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-xs font-semibold text-slate-100">
                    {sd.series || seriesKey}
                  </div>
                  <div className="font-mono text-[11px] text-slate-400">
                    {seriesKey} · {SERIES_TIMES[seriesKey] || sd.visual_mode}
                  </div>
                </div>
                <label className="inline-flex items-center gap-2 rounded-full border border-slate-400/20 bg-[#0B101B] px-2.5 py-1 text-[11px] cursor-pointer shrink-0">
                  <input
                    type="checkbox"
                    checked={Boolean(sd.use_mascot)}
                    onChange={(e) => updateSeriesField(seriesKey, 'use_mascot', e.target.checked)}
                    className="rounded border-slate-500 bg-slate-900 text-indigo-500"
                  />
                  <span className={sd.use_mascot ? 'font-mono text-indigo-300' : 'font-mono text-amber-300'}>
                    {sd.use_mascot ? 'Mascot ON' : 'Mascot OFF'}
                  </span>
                </label>
              </div>

              <label className="block space-y-1">
                <span className="text-[11px] font-medium text-slate-400">Tone &amp; Voiceover Guidance</span>
                <textarea
                  rows={2}
                  value={sd.tone || ''}
                  onChange={(e) => updateSeriesField(seriesKey, 'tone', e.target.value)}
                  className="w-full rounded-md border border-slate-400/15 bg-[#0B101B] px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
              </label>

              <label className="block space-y-1">
                <span className="text-[11px] font-medium text-slate-400">Visual Focus &amp; Prompt Directive</span>
                <textarea
                  rows={2}
                  value={sd.visual_focus || ''}
                  onChange={(e) => updateSeriesField(seriesKey, 'visual_focus', e.target.value)}
                  className="w-full rounded-md border border-slate-400/15 bg-[#0B101B] px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
                />
              </label>
            </div>
          ))}
        </div>
      </section>

      {/* Banned Cliches + Winning Patterns + Critic Rubric */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        {/* Banned Cliches */}
        <section className="studio-surface rounded-xl p-5 space-y-3">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-rose-400" />
            <h3 className="text-sm font-semibold text-slate-100">Banned Clichés</h3>
          </div>
          <p className="text-xs text-slate-400">
            Phrases blocked by script synthesis &amp; penalized by the Critic.
          </p>
          <div className="flex gap-2">
            <input
              type="text"
              value={newCliche}
              onChange={(e) => setNewCliche(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  addCliche();
                }
              }}
              placeholder="Add banned phrase..."
              className="flex-1 rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
            <button
              type="button"
              onClick={addCliche}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-400/20 bg-[#161F30] px-3 py-1.5 text-xs font-medium text-slate-200 hover:text-white"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </div>
          <div className="flex flex-wrap gap-2 pt-1">
            {(draft.banned_cliches || []).map((item, idx) => (
              <span
                key={`${item}-${idx}`}
                className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/25 bg-rose-500/10 px-2.5 py-1 text-xs text-rose-200"
              >
                {item}
                <button
                  type="button"
                  onClick={() => removeCliche(idx)}
                  className="text-rose-300 hover:text-white"
                  aria-label={`Remove ${item}`}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
        </section>

        {/* Winning Patterns */}
        <section className="studio-surface rounded-xl p-5 space-y-3">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-emerald-400" />
            <h3 className="text-sm font-semibold text-slate-100">Winning Patterns</h3>
          </div>
          <p className="text-xs text-slate-400">
            Field-tested notes injected into LLM context to sharpen retention.
          </p>
          <div className="flex gap-2">
            <input
              type="text"
              value={newPattern}
              onChange={(e) => setNewPattern(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  addPattern();
                }
              }}
              placeholder="Add winning pattern..."
              className="flex-1 rounded-lg border border-slate-400/20 bg-[#0B101B] px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
            />
            <button
              type="button"
              onClick={addPattern}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-400/20 bg-[#161F30] px-3 py-1.5 text-xs font-medium text-slate-200 hover:text-white"
            >
              <Plus className="h-3.5 w-3.5" />
              Add
            </button>
          </div>
          <div className="space-y-2 pt-1 max-h-56 overflow-y-auto pr-1">
            {(draft.winning_patterns || []).map((pat, idx) => (
              <div
                key={`pat-${idx}`}
                className="flex items-start justify-between gap-2 rounded-lg border border-slate-400/15 bg-[#0B101B] p-2.5 text-xs text-slate-200"
              >
                <span className="leading-relaxed">{pat}</span>
                <button
                  type="button"
                  onClick={() => removePattern(idx)}
                  className="shrink-0 text-slate-400 hover:text-rose-300"
                  aria-label="Remove pattern"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        </section>

        {/* Critic Rubric */}
        <section className="studio-surface rounded-xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-100">Critic Rubric Threshold</h3>
            <span className="rounded bg-indigo-500/15 border border-indigo-400/30 px-2 py-0.5 font-mono text-xs text-indigo-200">
              Min {draft.critic_rubric?.min_score ?? 82}/100
            </span>
          </div>

          <div className="space-y-2">
            <input
              type="range"
              min={50}
              max={95}
              value={draft.critic_rubric?.min_score ?? 82}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  critic_rubric: {
                    ...draft.critic_rubric,
                    min_score: Number(e.target.value),
                  },
                })
              }
              className="w-full accent-indigo-500"
            />
            <p className="text-[11px] text-slate-400">
              Scripts scoring below threshold trigger a single structured LLM upgrade pass.
            </p>
          </div>

          <div className="space-y-2.5 border-t border-slate-400/10 pt-3">
            <div className="flex items-center justify-between text-xs">
              <span className="text-slate-300 font-medium">Dimension Weights (0.0 – 1.0)</span>
              <span
                className={`font-mono text-[11px] ${
                  Math.abs(weightSum - 1) < 0.01 ? 'text-emerald-300' : 'text-amber-300'
                }`}
              >
                Sum: {weightSum.toFixed(2)}
              </span>
            </div>
            {Object.entries(weights).map(([k, val]) => (
              <label key={k} className="flex items-center justify-between gap-3 text-xs">
                <span className="font-mono text-[11px] text-slate-300">{k}</span>
                <input
                  type="number"
                  step="0.05"
                  min={0}
                  max={1}
                  value={val}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      critic_rubric: {
                        ...draft.critic_rubric,
                        weights: {
                          ...weights,
                          [k]: Number(e.target.value),
                        },
                      },
                    })
                  }
                  className="w-20 rounded-md border border-slate-400/20 bg-[#0B101B] px-2.5 py-1 text-right font-mono text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                />
              </label>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
