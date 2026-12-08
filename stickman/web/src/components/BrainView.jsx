import React, { useEffect, useState } from 'react';
import { BrainCircuit, Plus, Save, Sparkles, Trash2 } from 'lucide-react';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { MovingBorderButton } from './aceternity/MovingBorder';

export default function BrainView({ brainData, onSaveBrain, saving }) {
  const [draft, setDraft] = useState(brainData);
  const [newPattern, setNewPattern] = useState('');
  const [newCliche, setNewCliche] = useState('');

  useEffect(() => {
    setDraft(brainData);
  }, [brainData]);

  const hooks = draft?.hook_frameworks || {};
  const rules = draft?.retention_rules || {};
  const directives = draft?.series_directives || {};

  const toggleHook = (k) => {
    setDraft((prev) => ({
      ...prev,
      hook_frameworks: {
        ...prev.hook_frameworks,
        [k]: { ...prev.hook_frameworks[k], enabled: !prev.hook_frameworks[k]?.enabled },
      },
    }));
  };

  const toggleRule = (k) => {
    setDraft((prev) => ({
      ...prev,
      retention_rules: {
        ...prev.retention_rules,
        [k]: { ...prev.retention_rules[k], enabled: !prev.retention_rules[k]?.enabled },
      },
    }));
  };

  const updateDirective = (k, field, value) => {
    setDraft((prev) => ({
      ...prev,
      series_directives: {
        ...prev.series_directives,
        [k]: { ...prev.series_directives[k], [field]: value },
      },
    }));
  };

  return (
    <div className="space-y-6">
      <CardSpotlight className="p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="inline-flex items-center gap-1.5 rounded-full border border-indigo-400/30 bg-indigo-500/10 px-2.5 py-0.5 font-mono text-[10px] text-indigo-200">
            <BrainCircuit className="h-3 w-3" />
            ZINKER AI CONTENT BRAIN · v{draft?.version || '1.0.0'}
          </div>
          <h2 className="mt-1.5 text-lg font-bold text-white">Hook Frameworks, Retention Pacing &amp; Comedy Directives</h2>
          <p className="text-xs text-slate-400">Saved live to stickman/data/content_brain.json</p>
        </div>
        <MovingBorderButton disabled={saving} onClick={() => onSaveBrain(draft)}>
          <Save className="h-3.5 w-3.5" />
          <span>{saving ? 'Saving Brain...' : 'Save Zinker Brain'}</span>
        </MovingBorderButton>
      </CardSpotlight>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <CardSpotlight className="p-5 space-y-3">
          <h3 className="text-sm font-semibold text-white">Hook Frameworks</h3>
          {Object.entries(hooks).map(([key, item]) => (
            <div key={key} className="rounded-xl border border-white/[0.08] bg-[#060A14]/80 p-3 space-y-1.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-orange-200">{item.label || key}</span>
                <button
                  type="button"
                  onClick={() => toggleHook(key)}
                  className={`rounded-lg px-2 py-0.5 font-mono text-[10px] ${
                    item.enabled ? 'bg-emerald-500/20 text-emerald-200' : 'bg-slate-700 text-slate-400'
                  }`}
                >
                  {item.enabled ? 'ENABLED' : 'OFF'}
                </button>
              </div>
              <p className="text-slate-300">{item.formula}</p>
              <p className="font-mono text-[11px] text-slate-400">Example: &ldquo;{item.example}&rdquo;</p>
            </div>
          ))}
        </CardSpotlight>

        <CardSpotlight className="p-5 space-y-3">
          <h3 className="text-sm font-semibold text-white">Retention Rules</h3>
          {Object.entries(rules).map(([key, item]) => (
            <div key={key} className="rounded-xl border border-white/[0.08] bg-[#060A14]/80 p-3 space-y-1.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-sky-200">{item.label || key}</span>
                <button
                  type="button"
                  onClick={() => toggleRule(key)}
                  className={`rounded-lg px-2 py-0.5 font-mono text-[10px] ${
                    item.enabled ? 'bg-emerald-500/20 text-emerald-200' : 'bg-slate-700 text-slate-400'
                  }`}
                >
                  {item.enabled ? 'ENABLED' : 'OFF'}
                </button>
              </div>
              <p className="text-slate-300">{item.rule}</p>
            </div>
          ))}
        </CardSpotlight>
      </div>

      {/* Track Directives */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {Object.entries(directives).map(([key, dir]) => (
          <CardSpotlight key={key} className="p-5 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-white">{dir.series || key}</h3>
              <span className="rounded bg-white/[0.06] px-2 py-0.5 font-mono text-[10px] text-orange-200">
                {dir.runtime_target}
              </span>
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Tone</label>
              <input
                type="text"
                value={dir.tone || ''}
                onChange={(e) => updateDirective(key, 'tone', e.target.value)}
                className="w-full rounded-xl border border-white/[0.1] bg-[#060A14] px-3 py-2 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-slate-400">Visual &amp; Framing Focus</label>
              <textarea
                rows={2}
                value={dir.visual_focus || ''}
                onChange={(e) => updateDirective(key, 'visual_focus', e.target.value)}
                className="w-full rounded-xl border border-white/[0.1] bg-[#060A14] px-3 py-2 text-slate-100"
              />
            </div>
          </CardSpotlight>
        ))}
      </div>

      {/* Winning Patterns & Banned Cliches */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <CardSpotlight className="p-5 space-y-3 text-xs">
          <div className="flex items-center gap-1.5 text-sm font-semibold text-white">
            <Sparkles className="h-4 w-4 text-emerald-400" />
            <span>Winning Patterns</span>
          </div>
          <div className="space-y-1.5">
            {(draft?.winning_patterns || []).map((p, idx) => (
              <div key={idx} className="flex items-center justify-between gap-2 rounded-lg border border-white/[0.08] bg-[#060A14] px-3 py-2">
                <span className="text-slate-200">{p}</span>
                <button
                  type="button"
                  onClick={() =>
                    setDraft((prev) => ({
                      ...prev,
                      winning_patterns: prev.winning_patterns.filter((_, i) => i !== idx),
                    }))
                  }
                  className="text-slate-400 hover:text-rose-300"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={newPattern}
              onChange={(e) => setNewPattern(e.target.value)}
              placeholder="Add winning rule..."
              className="flex-1 rounded-xl border border-white/[0.1] bg-[#060A14] px-3 py-2 text-slate-100"
            />
            <button
              type="button"
              onClick={() => {
                if (!newPattern.trim()) return;
                setDraft((prev) => ({
                  ...prev,
                  winning_patterns: [...(prev.winning_patterns || []), newPattern.trim()],
                }));
                setNewPattern('');
              }}
              className="rounded-xl border border-emerald-400/35 bg-emerald-500/15 px-3 py-2 text-emerald-200"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
          </div>
        </CardSpotlight>

        <CardSpotlight className="p-5 space-y-3 text-xs">
          <h3 className="text-sm font-semibold text-white">Banned Opening Clichés</h3>
          <div className="flex flex-wrap gap-2">
            {(draft?.banned_cliches || []).map((c, idx) => (
              <span
                key={idx}
                className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-rose-500/10 px-3 py-1 text-rose-200"
              >
                {c}
                <button
                  type="button"
                  onClick={() =>
                    setDraft((prev) => ({
                      ...prev,
                      banned_cliches: prev.banned_cliches.filter((_, i) => i !== idx),
                    }))
                  }
                  className="hover:text-white"
                >
                  ×
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={newCliche}
              onChange={(e) => setNewCliche(e.target.value)}
              placeholder="Add banned phrase..."
              className="flex-1 rounded-xl border border-white/[0.1] bg-[#060A14] px-3 py-2 text-slate-100"
            />
            <button
              type="button"
              onClick={() => {
                if (!newCliche.trim()) return;
                setDraft((prev) => ({
                  ...prev,
                  banned_cliches: [...(prev.banned_cliches || []), newCliche.trim()],
                }));
                setNewCliche('');
              }}
              className="rounded-xl border border-rose-400/35 bg-rose-500/15 px-3 py-2 text-rose-200"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>
          </div>
        </CardSpotlight>
      </div>
    </div>
  );
}
