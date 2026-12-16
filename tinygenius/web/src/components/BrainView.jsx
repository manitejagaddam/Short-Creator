import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  BarChart2,
  BrainCircuit,
  CheckCircle2,
  Code2,
  FlaskConical,
  Gauge,
  Plus,
  RotateCcw,
  Save,
  Scale,
  ShieldAlert,
  Sliders,
  Sparkles,
  Trash2,
  Wand2,
  X,
  XCircle,
} from 'lucide-react';
import {
  DEFAULT_CONTENT_BRAIN,
  DEMO_STATUS_DATA,
  evaluateMicroCritics,
  getMergedMicroCritics,
} from '../data/defaults';
import { summarizeAnalytics } from '../utils/analyticsInsights';
import { shortSeriesName } from '../utils/formatters';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { BackgroundBeams } from './aceternity/Spotlight';
import { HoverBorderGradient, MovingBorderButton } from './aceternity/MovingBorder';
import { AnimatedTabs } from './aceternity/AnimatedTabs';

const SERIES_TIMES = {
  devotional_stories: '07:30 IST · slot_1_0730',
  indian_history_wonders: '10:30 IST · slot_2_1030',
  animals_inventions: '13:30 IST · slot_3_1330',
  science_mysteries: '16:30 IST · slot_4_1630',
  space_cosmos: '19:00 IST · slot_5_1900',
  magical_math: '21:00 IST · slot_6_2100',
};

const STORYTELLING_KEYS = new Set([
  'devotional_stories',
  'indian_history_wonders',
  'animals_inventions',
]);

const SEVERITY_STYLES = {
  critical: 'border-rose-500/35 bg-rose-500/15 text-rose-200',
  high: 'border-amber-500/35 bg-amber-500/15 text-amber-200',
  medium: 'border-sky-500/35 bg-sky-500/15 text-sky-200',
  low: 'border-slate-400/25 bg-slate-500/15 text-slate-300',
};

const DIMENSION_LABELS = {
  hook_strength: 'Hook Strength',
  clarity_for_ages_5_11: 'Age 4–10 Clarity',
  visual_specificity: 'Visual & Mascot',
  retention_pacing: 'Retention & Captions',
};

function normalizeBrainDraft(raw) {
  const base = structuredClone(DEFAULT_CONTENT_BRAIN);
  if (!raw || typeof raw !== 'object') return base;
  const mergedMicro = getMergedMicroCritics(raw);
  const rubric = {
    ...base.critic_rubric,
    ...(raw.critic_rubric || {}),
    weights: {
      ...base.critic_rubric.weights,
      ...((raw.critic_rubric && raw.critic_rubric.weights) || {}),
    },
    presets: {
      ...base.critic_rubric.presets,
      ...((raw.critic_rubric && raw.critic_rubric.presets) || {}),
    },
    micro_critics: structuredClone(mergedMicro),
  };
  return {
    ...base,
    ...raw,
    hook_frameworks: { ...base.hook_frameworks, ...(raw.hook_frameworks || {}) },
    retention_rules: { ...base.retention_rules, ...(raw.retention_rules || {}) },
    series_directives: { ...base.series_directives, ...(raw.series_directives || {}) },
    banned_cliches: Array.isArray(raw.banned_cliches) ? raw.banned_cliches : base.banned_cliches,
    winning_patterns: Array.isArray(raw.winning_patterns) ? raw.winning_patterns : base.winning_patterns,
    micro_critics: structuredClone(mergedMicro),
    critic_rubric: rubric,
  };
}

function buildSimulatorInputFromEpisode(ep) {
  const title = ep?.title || 'Why Do Frozen Lakes Freeze ONLY on Top, Never the Bottom?';
  const hook =
    ep?.hook ||
    'Cold things sink—so why doesn’t a winter lake freeze solid from the bottom up?';
  const takeaway =
    ep?.takeaway ||
    'Ice floats like a cozy blanket, keeping fish safe below! What else floats when it freezes?';
  const body = `${hook} Water acts backwards near freezing and expands into crystal rings. Lighter ice floats on top like a warm winter roof for fish below. ${takeaway}`;
  return {
    episode_id: ep?.episode_id || '',
    series_key: ep?.series_key || 'science_mysteries',
    use_mascot: ep?.use_mascot !== undefined ? Boolean(ep.use_mascot) : true,
    hook,
    body,
    closing: takeaway.includes('?')
      ? takeaway
      : `${takeaway} What secret in nature surprises you most?`,
    visual_idea:
      ep?.visual_idea ||
      'Animated cross-section diagram of a winter pond inside x=120..1176, y=280..1140 showing ice layer above swimming fish.',
    youtube_title: ep?.youtube_title || `${title.slice(0, 62)} #shorts`,
    youtube_tags: Array.isArray(ep?.youtube_tags)
      ? ep.youtube_tags.join(', ')
      : 'tiny genius, kids science, frozen lake, educational shorts',
  };
}

function ToggleSwitch({ checked, onChange, label, tone = 'indigo' }) {
  const activeBg =
    tone === 'amber'
      ? 'border-amber-400/50 bg-amber-500/25'
      : tone === 'emerald'
      ? 'border-emerald-400/50 bg-emerald-500/25'
      : 'border-indigo-400/50 bg-indigo-500/30';
  const knobBg =
    tone === 'amber'
      ? 'bg-amber-300'
      : tone === 'emerald'
      ? 'bg-emerald-300'
      : 'bg-indigo-300';

  return (
    <button
      type="button"
      role="switch"
      aria-checked={Boolean(checked)}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`inline-flex items-center gap-2 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 ${
        checked
          ? `${activeBg} text-white`
          : 'border-white/[0.12] bg-[#0B101B] text-slate-400 hover:text-slate-200'
      }`}
    >
      <span
        className={`relative inline-flex h-4 w-7 items-center rounded-full transition-colors ${
          checked ? 'bg-black/35' : 'bg-slate-800'
        }`}
      >
        <span
          className={`inline-block h-3 w-3 transform rounded-full transition-transform ${
            checked ? `translate-x-3.5 ${knobBg}` : 'translate-x-0.5 bg-slate-400'
          }`}
        />
      </span>
      <span>{label}</span>
    </button>
  );
}

export default function BrainView({ brainData, onSaveBrain, saving, mode, episodes, analytics = [] }) {
  const baseline = useMemo(() => normalizeBrainDraft(brainData), [brainData]);
  const [draft, setDraft] = useState(() => normalizeBrainDraft(brainData));
  const [activeSubTab, setActiveSubTab] = useState('critics');
  const [newCliche, setNewCliche] = useState('');
  const [newPattern, setNewPattern] = useState('');
  const [showJson, setShowJson] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);

  const sampleEpisodes = useMemo(
    () => (Array.isArray(episodes) && episodes.length ? episodes : DEMO_STATUS_DATA.episodes),
    [episodes]
  );
  const [selectedSimEpId, setSelectedSimEpId] = useState(() =>
    String((sampleEpisodes[3] || sampleEpisodes[0])?.episode_id || '')
  );
  const [simInput, setSimInput] = useState(() =>
    buildSimulatorInputFromEpisode(sampleEpisodes[3] || sampleEpisodes[0])
  );

  useEffect(() => {
    setDraft(normalizeBrainDraft(brainData));
    setConfirmReset(false);
  }, [brainData]);

  const isDirty = useMemo(
    () => JSON.stringify(draft) !== JSON.stringify(baseline),
    [draft, baseline]
  );

  const hookEntries = Object.entries(draft.hook_frameworks || {});
  const retentionEntries = Object.entries(draft.retention_rules || {});
  const seriesEntries = Object.entries(draft.series_directives || {});
  const microEntries = Object.entries(getMergedMicroCritics(draft));
  const activeMicroCount = microEntries.filter(([, mc]) => mc.enabled !== false).length;
  const presets = draft.critic_rubric?.presets || DEFAULT_CONTENT_BRAIN.critic_rubric.presets;
  const activePresetKey = draft.critic_rubric?.active_preset || 'balanced_studio';

  const weights = draft.critic_rubric?.weights || {};
  const weightSum = Object.values(weights).reduce((acc, v) => acc + Number(v || 0), 0);
  const microWeightSum = microEntries
    .filter(([, mc]) => mc.enabled !== false)
    .reduce((acc, [, mc]) => acc + Number(mc.weight || 0), 0);

  const simReport = useMemo(() => evaluateMicroCritics(simInput, draft), [simInput, draft]);
  const analyticsSummary = useMemo(
    () => summarizeAnalytics(analytics, sampleEpisodes),
    [analytics, sampleEpisodes]
  );

  const updateMicroCritics = (updater) => {
    setDraft((prev) => {
      const current = getMergedMicroCritics(prev);
      const nextMicro = updater(structuredClone(current));
      return {
        ...prev,
        micro_critics: structuredClone(nextMicro),
        critic_rubric: {
          ...prev.critic_rubric,
          micro_critics: structuredClone(nextMicro),
        },
      };
    });
  };

  const applyPreset = (presetKey) => {
    if (presetKey === 'balanced_studio') {
      const def = DEFAULT_CONTENT_BRAIN;
      setDraft((prev) => ({
        ...prev,
        micro_critics: structuredClone(def.micro_critics),
        critic_rubric: {
          ...prev.critic_rubric,
          active_preset: 'balanced_studio',
          min_score: def.critic_rubric.min_score,
          weights: structuredClone(def.critic_rubric.weights),
          micro_critics: structuredClone(def.micro_critics),
        },
      }));
      return;
    }
    const preset = presets[presetKey];
    if (!preset) return;
    setDraft((prev) => {
      const currentMicro = getMergedMicroCritics(prev);
      const nextMicro = structuredClone(currentMicro);
      for (const [cid, w] of Object.entries(preset.micro_weights || {})) {
        if (nextMicro[cid]) {
          nextMicro[cid].weight = w;
          nextMicro[cid].enabled = true;
        }
      }
      return {
        ...prev,
        micro_critics: structuredClone(nextMicro),
        critic_rubric: {
          ...prev.critic_rubric,
          active_preset: presetKey,
          min_score: Number(preset.min_score ?? prev.critic_rubric?.min_score ?? 82),
          weights: { ...prev.critic_rubric?.weights, ...(preset.weights || {}) },
          micro_critics: structuredClone(nextMicro),
        },
      };
    });
  };

  const normalizeDimensionWeights = () => {
    const entries = Object.entries(weights);
    const sum = entries.reduce((acc, [, v]) => acc + Math.max(0, Number(v || 0)), 0);
    if (sum <= 0) return;
    const scaled = {};
    let running = 0;
    entries.forEach(([k, v], idx) => {
      if (idx === entries.length - 1) {
        scaled[k] = Math.max(0.05, Number((1 - running).toFixed(2)));
      } else {
        const val = Number((Math.max(0, Number(v || 0)) / sum).toFixed(2));
        scaled[k] = val;
        running += val;
      }
    });
    setDraft((prev) => ({
      ...prev,
      critic_rubric: {
        ...prev.critic_rubric,
        weights: scaled,
      },
    }));
  };

  const normalizeMicroWeights = () => {
    const active = microEntries.filter(([, mc]) => mc.enabled !== false);
    const sum = active.reduce((acc, [, mc]) => acc + Math.max(0, Number(mc.weight || 0)), 0);
    if (sum <= 0 || !active.length) return;
    updateMicroCritics((next) => {
      let running = 0;
      active.forEach(([cid, mc], idx) => {
        if (idx === active.length - 1) {
          next[cid].weight = Math.max(0.01, Number((1 - running).toFixed(2)));
        } else {
          const val = Number((Math.max(0, Number(mc.weight || 0)) / sum).toFixed(2));
          next[cid].weight = val;
          running += val;
        }
      });
      return next;
    });
  };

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

  const handleLoadSimEpisode = (epId) => {
    setSelectedSimEpId(epId);
    const ep = sampleEpisodes.find((e) => String(e.episode_id) === String(epId));
    if (ep) {
      setSimInput(buildSimulatorInputFromEpisode(ep));
    }
  };

  const injectWeakDraft = () => {
    setSimInput({
      episode_id: 'sim-weak',
      series_key: 'devotional_stories',
      use_mascot: true,
      hook: 'Hey guys welcome back today we are going to talk for a very long time about a classic story from ancient India in this video.',
      body: 'Hey guys welcome back today we are going to talk about an extraordinary philosophical phenomenon with complicated explanations.',
      closing: 'Thanks for watching and please like and subscribe for more.',
      visual_idea: 'Mascot on screen',
      youtube_title:
        'A super long devotional story title that exceeds seventy five characters without the hashtag',
      youtube_tags: 'kids, story',
    });
  };

  const saveLabel =
    mode === 'supabase'
      ? 'Save Brain to Supabase'
      : mode === 'github'
      ? 'Commit Brain to GitHub'
      : mode === 'local'
      ? 'Save to Local /api/brain'
      : 'Save Preview Brain';

  const subTabs = [
    {
      value: 'critics',
      label: 'Micro-Critics & Simulator',
      icon: FlaskConical,
      badge: `${activeMicroCount}/${microEntries.length}`,
    },
    {
      value: 'rubric',
      label: 'Rubric, Clichés & Patterns',
      icon: Gauge,
      badge: `${(draft.banned_cliches || []).length + (draft.winning_patterns || []).length}`,
    },
    {
      value: 'hooks',
      label: 'Hooks & Retention',
      icon: Sliders,
      badge: `${hookEntries.length + retentionEntries.length}`,
    },
    {
      value: 'series',
      label: '6 Series Directives',
      icon: Sparkles,
      badge: `${seriesEntries.length}`,
    },
  ];

  const simTitleChars = (simInput.youtube_title || '').length;
  const simTagBytes = new TextEncoder().encode(String(simInput.youtube_tags || '')).length;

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
                className="h-10 w-10 rounded-xl border border-indigo-400/30 bg-[#070C18] object-contain p-0.5"
              />
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <BrainCircuit className="h-4 w-4 text-indigo-400" />
                  <h2 className="text-base font-semibold text-white">
                    AI Content Brain &amp; Micro-Critics Architecture
                  </h2>
                  <span className="rounded-md border border-white/[0.1] bg-white/[0.06] px-2 py-0.5 font-mono text-[11px] text-slate-200">
                    v{draft.version || '1.0.0'}
                  </span>
                  {isDirty && (
                    <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/40 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
                      <AlertTriangle className="h-3 w-3" />
                      Unsaved changes
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-xs text-slate-400">
                  Granular 0.0s hook, pop-caption rhythm, age 4–10 clarity, Lady Mascot framing, curiosity loop &amp; SEO guards in{' '}
                  <code className="font-mono text-slate-300">tinygenius/data/content_brain.json</code>.
                </p>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <HoverBorderGradient onClick={() => setShowJson((v) => !v)}>
              <Code2 className="h-3.5 w-3.5" />
              <span>{showJson ? 'Hide JSON' : 'Inspect JSON'}</span>
            </HoverBorderGradient>

            {confirmReset ? (
              <div className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-xs">
                <span className="text-rose-200 font-medium">Reset to defaults?</span>
                <button
                  type="button"
                  onClick={() => {
                    setDraft(normalizeBrainDraft(DEFAULT_CONTENT_BRAIN));
                    setConfirmReset(false);
                  }}
                  className="rounded-full bg-rose-500 px-2.5 py-0.5 text-[11px] font-semibold text-white hover:bg-rose-400"
                >
                  Confirm
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmReset(false)}
                  className="rounded-full px-2 py-0.5 text-[11px] text-slate-300 hover:text-white"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <HoverBorderGradient onClick={() => setConfirmReset(true)}>
                <RotateCcw className="h-3.5 w-3.5" />
                <span>Reset Defaults</span>
              </HoverBorderGradient>
            )}

            <MovingBorderButton disabled={saving} onClick={() => onSaveBrain(draft)}>
              <Save className="h-3.5 w-3.5" />
              <span>{saving ? 'Saving...' : saveLabel}</span>
            </MovingBorderButton>
          </div>
        </div>

        {/* Strategy + Preset Profiles */}
        <div className="relative z-10 mt-4 grid grid-cols-1 gap-3 border-t border-white/[0.08] pt-4 lg:grid-cols-3">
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
          <div className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Active Critic Profile</span>
            <div className="flex items-center justify-between rounded-xl border border-indigo-400/25 bg-indigo-500/10 px-3 py-2 text-xs text-indigo-200">
              <span className="font-semibold">
                {activePresetKey === 'balanced_studio'
                  ? 'Balanced Studio (Default)'
                  : presets[activePresetKey]?.label || activePresetKey}
              </span>
              <span className="font-mono text-[11px] text-indigo-300">
                Min {draft.critic_rubric?.min_score ?? 82}/100
              </span>
            </div>
          </div>
        </div>

        {/* Preset Profile Switcher */}
        <div className="relative z-10 mt-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-medium text-slate-300">
              1-Click Critic Preset Profiles
            </span>
            <button
              type="button"
              onClick={() => applyPreset('balanced_studio')}
              className={`rounded-lg border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                activePresetKey === 'balanced_studio'
                  ? 'border-indigo-400/50 bg-indigo-500/20 text-indigo-100'
                  : 'border-white/[0.1] bg-[#070C18] text-slate-300 hover:border-white/[0.2] hover:text-white'
              }`}
            >
              Balanced Studio (82)
            </button>
          </div>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {Object.entries(presets).map(([pKey, preset]) => {
              const selected = activePresetKey === pKey;
              return (
                <button
                  key={pKey}
                  type="button"
                  onClick={() => applyPreset(pKey)}
                  className={`text-left rounded-xl border p-3.5 transition-all ${
                    selected
                      ? 'border-indigo-400/60 bg-gradient-to-br from-indigo-500/20 via-sky-500/10 to-emerald-500/10 shadow-[0_0_24px_-8px_rgba(99,102,241,0.55)]'
                      : 'border-white/[0.08] bg-[#070B14]/85 hover:border-white/[0.2] hover:bg-[#0D1424]'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-white">{preset.label}</span>
                    <span
                      className={`rounded-md px-2 py-0.5 font-mono text-[10px] ${
                        selected
                          ? 'bg-indigo-400/25 text-indigo-100 border border-indigo-400/40'
                          : 'bg-white/[0.06] text-slate-300'
                      }`}
                    >
                      Min {preset.min_score}
                    </span>
                  </div>
                  <p className="mt-1.5 text-[11px] leading-relaxed text-slate-400">
                    {preset.description}
                  </p>
                </button>
              );
            })}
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

      {/* Aceternity AnimatedTabs */}
      <div className="overflow-x-auto pb-1">
        <AnimatedTabs
          tabs={subTabs}
          activeValue={activeSubTab}
          onChange={setActiveSubTab}
          layoutGroup="brain-subtabs"
          className="min-w-max sm:min-w-0"
        />
      </div>

      {/* 2.2 Live Analytics Feedback Loop Overlay */}
      <CardSpotlight spotlightColor="rgba(16, 185, 129, 0.16)" className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BarChart2 className="h-4 w-4 text-emerald-400" />
            <div>
              <h3 className="text-xs font-semibold text-white">
                Live Analytics Auto-Tuning Overlay (episode_analytics)
              </h3>
              <p className="text-[11px] text-slate-400">
                Real retention &amp; like-rate signals per Tiny Genius track · Series 1–3 Mascot OFF / Series 4–6 Mascot ON preserved
              </p>
            </div>
          </div>
          {analyticsSummary.hasData ? (
            <span className="rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] text-emerald-200">
              {analyticsSummary.totalViews.toLocaleString()} views ·{' '}
              {analyticsSummary.avgRetentionPct != null ? `${analyticsSummary.avgRetentionPct}% avg ret` : 'live'}
            </span>
          ) : (
            <span className="rounded-full border border-white/[0.1] bg-white/[0.04] px-2.5 py-0.5 font-mono text-[10px] text-slate-400">
              Awaiting analytics_collector sync
            </span>
          )}
        </div>

        {analyticsSummary.hasData && (
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {analyticsSummary.bySeries.slice(0, 6).map((s, idx) => {
              const highRetention = s.avgRetention != null && s.avgRetention >= 95;
              return (
                <div
                  key={s.series_key}
                  className="rounded-xl border border-white/[0.08] bg-[#060A14]/85 px-3 py-2.5 text-xs space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-semibold text-slate-100">
                      {idx === 0 ? '★ ' : ''}{shortSeriesName(s.series)}
                    </span>
                    <span
                      className={`rounded px-1.5 py-0.5 font-mono text-[9px] ${
                        highRetention
                          ? 'bg-emerald-500/20 text-emerald-200'
                          : 'bg-indigo-500/20 text-indigo-200'
                      }`}
                    >
                      {s.avgRetention != null ? `${s.avgRetention}% ret` : '—'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between font-mono text-[10px] text-slate-400">
                    <span>{s.views.toLocaleString()} views</span>
                    <span>{s.likeRatePct}% likes</span>
                    <span>{s.use_mascot ? 'Mascot ON' : 'Mascot OFF'}</span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </CardSpotlight>

      {/* TAB 1: MICRO-CRITICS & LIVE SIMULATOR */}
      {activeSubTab === 'critics' && (
        <div className="space-y-6">
          {/* Micro-Critics Scorecards Header */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-white">
                Specialized Micro-Critics &amp; Auto-Guards ({activeMicroCount}/{microEntries.length} Active)
              </h3>
              <p className="text-xs text-slate-400">
                Toggle individual micro-critics, tune severity weights, or edit rules enforced during script critique.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <span
                className={`rounded-lg border px-2.5 py-1 font-mono text-xs ${
                  Math.abs(microWeightSum - 1) <= 0.02
                    ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-200'
                    : 'border-amber-500/35 bg-amber-500/10 text-amber-200'
                }`}
              >
                Active Weight Sum: {microWeightSum.toFixed(2)}
              </span>
              <HoverBorderGradient onClick={normalizeMicroWeights}>
                <Scale className="h-3.5 w-3.5" />
                <span>Normalize to 1.00</span>
              </HoverBorderGradient>
            </div>
          </div>

          {/* 6 Micro-Critic Scorecards */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {microEntries.map(([cid, mc]) => {
              const enabled = mc.enabled !== false;
              const sevStyle = SEVERITY_STYLES[mc.severity] || SEVERITY_STYLES.medium;
              return (
                <CardSpotlight
                  key={cid}
                  spotlightColor={enabled ? 'rgba(99, 102, 241, 0.22)' : 'rgba(100, 116, 139, 0.14)'}
                  className={`p-4 transition-opacity ${enabled ? 'opacity-100' : 'opacity-65'}`}
                >
                  <div className="flex h-full flex-col justify-between space-y-3">
                    <div className="space-y-2.5">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-xs font-semibold text-white">{mc.label || cid}</span>
                            <span className={`rounded-md border px-1.5 py-0.5 font-mono text-[10px] uppercase ${sevStyle}`}>
                              {mc.severity || 'medium'}
                            </span>
                          </div>
                          <div className="mt-0.5 font-mono text-[10px] text-slate-400">
                            {cid} · {DIMENSION_LABELS[mc.dimension] || mc.dimension}
                          </div>
                        </div>
                        <ToggleSwitch
                          checked={enabled}
                          label={enabled ? 'On' : 'Off'}
                          tone="emerald"
                          onChange={(val) =>
                            updateMicroCritics((next) => {
                              next[cid].enabled = val;
                              return next;
                            })
                          }
                        />
                      </div>

                      <textarea
                        rows={2}
                        value={mc.rule || ''}
                        onChange={(e) =>
                          updateMicroCritics((next) => {
                            next[cid].rule = e.target.value;
                            return next;
                          })
                        }
                        className="w-full rounded-lg border border-white/[0.1] bg-[#060A14]/90 px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
                      />

                      <ul className="space-y-1">
                        {(mc.checks || []).map((chk, idx) => (
                          <li key={idx} className="flex items-center gap-1.5 text-[11px] text-slate-300">
                            <CheckCircle2 className="h-3 w-3 shrink-0 text-indigo-400" />
                            <span>{chk}</span>
                          </li>
                        ))}
                      </ul>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-white/[0.08] pt-2.5">
                      <label className="inline-flex items-center gap-2 text-[11px] text-slate-300">
                        <span>Weight</span>
                        <input
                          type="number"
                          step="0.02"
                          min={0}
                          max={1}
                          value={mc.weight ?? 0.15}
                          onChange={(e) =>
                            updateMicroCritics((next) => {
                              next[cid].weight = Number(e.target.value);
                              return next;
                            })
                          }
                          className="w-16 rounded-md border border-white/[0.12] bg-[#060A14] px-2 py-1 text-right font-mono text-xs text-white focus:border-indigo-400 focus:outline-none"
                        />
                      </label>

                      {mc.max_words !== undefined && (
                        <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-300">
                          <span>Max words</span>
                          <input
                            type="number"
                            min={6}
                            max={30}
                            value={mc.max_words}
                            onChange={(e) =>
                              updateMicroCritics((next) => {
                                next[cid].max_words = Number(e.target.value);
                                return next;
                              })
                            }
                            className="w-14 rounded-md border border-white/[0.12] bg-[#060A14] px-2 py-1 text-right font-mono text-xs text-white focus:border-indigo-400 focus:outline-none"
                          />
                        </label>
                      )}

                      {mc.max_avg_word_len !== undefined && (
                        <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-300">
                          <span>Max ch/w</span>
                          <input
                            type="number"
                            step="0.1"
                            min={4}
                            max={8}
                            value={mc.max_avg_word_len}
                            onChange={(e) =>
                              updateMicroCritics((next) => {
                                next[cid].max_avg_word_len = Number(e.target.value);
                                return next;
                              })
                            }
                            className="w-14 rounded-md border border-white/[0.12] bg-[#060A14] px-2 py-1 text-right font-mono text-xs text-white focus:border-indigo-400 focus:outline-none"
                          />
                        </label>
                      )}

                      {mc.safe_zone && (
                        <span className="rounded-md border border-cyan-500/25 bg-cyan-500/10 px-2 py-0.5 font-mono text-[10px] text-cyan-200">
                          {mc.safe_zone}
                        </span>
                      )}

                      {mc.max_title_chars !== undefined && (
                        <span className="rounded-md border border-indigo-400/25 bg-indigo-500/10 px-2 py-0.5 font-mono text-[10px] text-indigo-200">
                          ≤{mc.max_title_chars}ch · ≤{mc.max_tags_bytes}B
                        </span>
                      )}
                    </div>
                  </div>
                </CardSpotlight>
              );
            })}
          </div>

          {/* Live Rubric & Micro-Critic Simulator */}
          <CardSpotlight spotlightColor="rgba(16, 185, 129, 0.2)" className="p-5">
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.08] pb-3">
                <div className="flex items-center gap-2.5">
                  <Wand2 className="h-4 w-4 text-emerald-400" />
                  <div>
                    <h3 className="text-sm font-semibold text-white">
                      Live Rubric &amp; Micro-Critic Simulator
                    </h3>
                    <p className="text-xs text-slate-400">
                      Test active micro-critics &amp; threshold rules instantaneously against any episode or draft.
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <select
                    aria-label="Test Against Episode"
                    value={selectedSimEpId}
                    onChange={(e) => handleLoadSimEpisode(e.target.value)}
                    className="max-w-[260px] rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                  >
                    {sampleEpisodes.slice(0, 24).map((ep) => (
                      <option key={ep.episode_id} value={ep.episode_id}>
                        Ep #{ep.episode_id} · {ep.series_key} — {ep.title?.slice(0, 34)}
                      </option>
                    ))}
                  </select>
                  <HoverBorderGradient
                    onClick={() => handleLoadSimEpisode(selectedSimEpId || String(sampleEpisodes[0]?.episode_id || ''))}
                  >
                    <span>Load Clean Sample</span>
                  </HoverBorderGradient>
                  <HoverBorderGradient onClick={injectWeakDraft}>
                    <AlertTriangle className="h-3.5 w-3.5 text-amber-300" />
                    <span>Test Weak Draft</span>
                  </HoverBorderGradient>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                {/* Simulator Inputs */}
                <div className="space-y-3 lg:col-span-7">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="block space-y-1">
                      <span className="text-[11px] font-medium text-slate-300">Series Track</span>
                      <select
                        value={simInput.series_key}
                        onChange={(e) => {
                          const sKey = e.target.value;
                          setSimInput((prev) => ({
                            ...prev,
                            series_key: sKey,
                            use_mascot: !STORYTELLING_KEYS.has(sKey),
                          }));
                        }}
                        className="w-full rounded-lg border border-white/[0.1] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                      >
                        {seriesEntries.map(([sk, sd]) => (
                          <option key={sk} value={sk}>
                            {sk} ({sd.use_mascot ? 'Mascot ON' : 'Mascot OFF'})
                          </option>
                        ))}
                      </select>
                    </label>
                    <div className="flex items-end pb-0.5">
                      <ToggleSwitch
                        checked={simInput.use_mascot}
                        label={simInput.use_mascot ? 'Draft Mascot: ON' : 'Draft Mascot: OFF'}
                        onChange={(val) => setSimInput((prev) => ({ ...prev, use_mascot: val }))}
                      />
                    </div>
                  </div>

                  <label className="block space-y-1">
                    <span className="text-[11px] font-medium text-slate-300">Scene 1 · 0.0s Hook Line</span>
                    <textarea
                      rows={2}
                      value={simInput.hook}
                      onChange={(e) => setSimInput((prev) => ({ ...prev, hook: e.target.value }))}
                      className="w-full rounded-lg border border-white/[0.1] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                    />
                  </label>

                  <label className="block space-y-1">
                    <span className="text-[11px] font-medium text-slate-300">Script Sample (10-12 Scene Narration)</span>
                    <textarea
                      rows={2}
                      value={simInput.body}
                      onChange={(e) => setSimInput((prev) => ({ ...prev, body: e.target.value }))}
                      className="w-full rounded-lg border border-white/[0.1] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                    />
                  </label>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="block space-y-1">
                      <span className="text-[11px] font-medium text-slate-300">Closing Scene · Open Curiosity Loop</span>
                      <input
                        type="text"
                        value={simInput.closing}
                        onChange={(e) => setSimInput((prev) => ({ ...prev, closing: e.target.value }))}
                        className="w-full rounded-lg border border-white/[0.1] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                      />
                    </label>
                    <label className="block space-y-1">
                      <span className="text-[11px] font-medium text-slate-300">Visual Framing Prompt</span>
                      <input
                        type="text"
                        value={simInput.visual_idea}
                        onChange={(e) => setSimInput((prev) => ({ ...prev, visual_idea: e.target.value }))}
                        className="w-full rounded-lg border border-white/[0.1] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                      />
                    </label>
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="block space-y-1">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="font-medium text-slate-300">YouTube Title</span>
                        <span className={`font-mono ${simTitleChars <= 75 ? 'text-emerald-300' : 'text-rose-300'}`}>
                          {simTitleChars}/75ch
                        </span>
                      </div>
                      <input
                        type="text"
                        value={simInput.youtube_title}
                        onChange={(e) => setSimInput((prev) => ({ ...prev, youtube_title: e.target.value }))}
                        className="w-full rounded-lg border border-white/[0.1] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                      />
                    </label>
                    <label className="block space-y-1">
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="font-medium text-slate-300">YouTube Tags (comma-separated)</span>
                        <span className={`font-mono ${simTagBytes <= 460 ? 'text-emerald-300' : 'text-rose-300'}`}>
                          {simTagBytes}/460B
                        </span>
                      </div>
                      <input
                        type="text"
                        value={simInput.youtube_tags}
                        onChange={(e) => setSimInput((prev) => ({ ...prev, youtube_tags: e.target.value }))}
                        className="w-full rounded-lg border border-white/[0.1] bg-[#060A14] px-2.5 py-1.5 text-xs text-slate-100 focus:border-indigo-400 focus:outline-none"
                      />
                    </label>
                  </div>
                </div>

                {/* Simulator Results */}
                <div className="space-y-3 rounded-xl border border-white/[0.08] bg-[#060A14]/90 p-4 lg:col-span-5">
                  <div className="flex items-center justify-between gap-3 border-b border-white/[0.08] pb-3">
                    <div>
                      <div className="text-[11px] uppercase tracking-wider text-slate-400">
                        Simulated Rubric Score
                      </div>
                      <div className="mt-0.5 flex items-baseline gap-2">
                        <span className="font-mono text-2xl font-bold text-white">
                          {simReport.overallScore}
                        </span>
                        <span className="font-mono text-xs text-slate-400">
                          / 100 (Min {simReport.minScore})
                        </span>
                      </div>
                    </div>
                    <span
                      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold ${
                        simReport.passed
                          ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200'
                          : 'border-amber-500/40 bg-amber-500/15 text-amber-200'
                      }`}
                    >
                      {simReport.passed ? (
                        <>
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          PASS
                        </>
                      ) : (
                        <>
                          <AlertTriangle className="h-3.5 w-3.5" />
                          NEEDS UPGRADE
                        </>
                      )}
                    </span>
                  </div>

                  {/* Dimension Breakdown */}
                  <div className="grid grid-cols-2 gap-2">
                    {Object.entries(simReport.dimensionScores || {}).map(([dim, val]) => (
                      <div key={dim} className="rounded-lg border border-white/[0.06] bg-white/[0.03] px-2.5 py-1.5">
                        <div className="flex items-center justify-between text-[10px] text-slate-400">
                          <span>{DIMENSION_LABELS[dim] || dim}</span>
                          <span className="font-mono text-slate-200">{val}</span>
                        </div>
                        <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            className={`h-full rounded-full ${
                              val >= 85 ? 'bg-emerald-400' : val >= 65 ? 'bg-amber-400' : 'bg-rose-400'
                            }`}
                            style={{ width: `${Math.max(4, Math.min(100, val))}%` }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>

                  {/* Per-Critic Live Findings */}
                  <div className="space-y-2 pt-1">
                    {Object.values(simReport.critics || {}).map((res) => (
                      <div
                        key={res.id}
                        className="flex items-start justify-between gap-2 rounded-lg border border-white/[0.07] bg-[#0B1120]/80 px-2.5 py-2 text-xs"
                      >
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex items-center gap-1.5">
                            {res.status === 'pass' ? (
                              <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                            ) : res.status === 'warn' ? (
                              <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                            ) : res.status === 'disabled' ? (
                              <span className="h-2.5 w-2.5 rounded-full bg-slate-600" />
                            ) : (
                              <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-400" />
                            )}
                            <span className="font-medium text-slate-100">{res.label}</span>
                          </div>
                          <p className="text-[11px] text-slate-400">{res.findings.join(' · ')}</p>
                        </div>
                        <span
                          className={`shrink-0 rounded-md px-1.5 py-0.5 font-mono text-[11px] ${
                            res.status === 'pass'
                              ? 'bg-emerald-500/15 text-emerald-300'
                              : res.status === 'warn'
                              ? 'bg-amber-500/15 text-amber-300'
                              : res.status === 'disabled'
                              ? 'bg-slate-800 text-slate-400'
                              : 'bg-rose-500/15 text-rose-300'
                          }`}
                        >
                          {res.score == null ? 'OFF' : res.score}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </CardSpotlight>
        </div>
      )}

      {/* TAB 2: RUBRIC, CLICHES & PATTERNS */}
      {activeSubTab === 'rubric' && (
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
          {/* Banned Cliches */}
          <CardSpotlight spotlightColor="rgba(244, 63, 94, 0.2)" className="p-5">
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-rose-400" />
                <h3 className="text-sm font-semibold text-slate-100">Banned Clichés</h3>
              </div>
              <p className="text-xs text-slate-400">
                Phrases blocked by script synthesis &amp; penalized by the 0.0s Hook Punch critic.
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
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400/20 bg-[#161F30] px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-indigo-400/40 hover:text-white"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add Phrase
                </button>
              </div>
              <div className="flex flex-wrap gap-2 pt-1">
                {(draft.banned_cliches || []).map((item, idx) => (
                  <span
                    key={`${item}-${idx}`}
                    className="inline-flex items-center gap-1 rounded-full border border-rose-500/25 bg-rose-500/10 py-1 pl-3 pr-1.5 text-xs text-rose-200"
                  >
                    <span>{item}</span>
                    <button
                      type="button"
                      onClick={() => removeCliche(idx)}
                      className="inline-flex h-6 w-6 items-center justify-center rounded-full text-rose-300 transition-colors hover:bg-rose-500/25 hover:text-white"
                      aria-label={`Remove ${item}`}
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </span>
                ))}
              </div>
            </div>
          </CardSpotlight>

          {/* Winning Patterns */}
          <CardSpotlight spotlightColor="rgba(16, 185, 129, 0.2)" className="p-5">
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-emerald-400" />
                <h3 className="text-sm font-semibold text-slate-100">Winning Patterns</h3>
              </div>
              <p className="text-xs text-slate-400">
                Field-tested rules injected into LLM context to sharpen retention.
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
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-400/20 bg-[#161F30] px-3 py-1.5 text-xs font-medium text-slate-200 hover:border-emerald-400/40 hover:text-white"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add Pattern
                </button>
              </div>
              <div className="max-h-64 space-y-2 overflow-y-auto pr-1 pt-1">
                {(draft.winning_patterns || []).map((pat, idx) => (
                  <div
                    key={`pat-${idx}`}
                    className="flex items-start justify-between gap-2 rounded-lg border border-slate-400/15 bg-[#0B101B] p-2.5 text-xs text-slate-200"
                  >
                    <span className="leading-relaxed">{pat}</span>
                    <button
                      type="button"
                      onClick={() => removePattern(idx)}
                      className="shrink-0 rounded-lg p-1.5 text-slate-400 transition-colors hover:bg-rose-500/15 hover:text-rose-300"
                      aria-label="Remove pattern"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          </CardSpotlight>

          {/* Critic Rubric Threshold */}
          <CardSpotlight spotlightColor="rgba(99, 102, 241, 0.22)" className="p-5">
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-slate-100">Critic Rubric Threshold</h3>
                <span className="rounded-md border border-indigo-400/30 bg-indigo-500/15 px-2.5 py-0.5 font-mono text-xs text-indigo-200">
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
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-medium text-slate-300">Dimension Weights</span>
                  <div className="flex items-center gap-2">
                    <span
                      className={`font-mono text-[11px] ${
                        Math.abs(weightSum - 1) < 0.02 ? 'text-emerald-300' : 'text-amber-300'
                      }`}
                    >
                      Sum: {weightSum.toFixed(2)}
                    </span>
                    <button
                      type="button"
                      onClick={normalizeDimensionWeights}
                      className="inline-flex items-center gap-1 rounded-lg border border-indigo-400/30 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-500/25"
                    >
                      <Scale className="h-3 w-3" />
                      Normalize to 1.00
                    </button>
                  </div>
                </div>
                {Object.entries(weights).map(([k, val]) => (
                  <label key={k} className="flex items-center justify-between gap-3 text-xs">
                    <span className="text-slate-300">{DIMENSION_LABELS[k] || k}</span>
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
            </div>
          </CardSpotlight>
        </div>
      )}

      {/* TAB 3: HOOK FRAMEWORKS & RETENTION RULES */}
      {activeSubTab === 'hooks' && (
        <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <section className="studio-surface space-y-4 rounded-xl p-5">
            <div>
              <h3 className="text-sm font-semibold text-slate-100">Hook Frameworks</h3>
              <p className="text-xs text-slate-400">
                Proven opening formulas selected per series during script synthesis.
              </p>
            </div>
            <div className="space-y-3">
              {hookEntries.map(([hookKey, hf]) => (
                <div key={hookKey} className="studio-elevated space-y-2.5 rounded-lg p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[11px] text-indigo-300">{hookKey}</span>
                      <span className="text-xs font-semibold text-slate-100">{hf.label}</span>
                    </div>
                    <ToggleSwitch
                      checked={hf.enabled !== false}
                      label={hf.enabled !== false ? 'Active' : 'Paused'}
                      onChange={(val) => updateHookField(hookKey, 'enabled', val)}
                    />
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

          <section className="studio-surface space-y-4 rounded-xl p-5">
            <div>
              <h3 className="text-sm font-semibold text-slate-100">Retention &amp; Pacing Rules</h3>
              <p className="text-xs text-slate-400">
                Structural constraints enforced across every 45-second Short.
              </p>
            </div>
            <div className="space-y-3">
              {retentionEntries.map(([ruleKey, rr]) => (
                <div key={ruleKey} className="studio-elevated space-y-2 rounded-lg p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-semibold text-slate-100">{rr.label}</span>
                      <span className="font-mono text-[10px] text-slate-400">{ruleKey}</span>
                    </div>
                    <ToggleSwitch
                      checked={rr.enabled !== false}
                      label={rr.enabled !== false ? 'Enabled' : 'Disabled'}
                      tone="emerald"
                      onChange={(val) => updateRetentionField(ruleKey, 'enabled', val)}
                    />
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
      )}

      {/* TAB 4: PER-SERIES DIRECTIVES */}
      {activeSubTab === 'series' && (
        <section className="studio-surface space-y-4 rounded-xl p-5">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">
              Per-Series Tone &amp; Visual Directives (6 Tracks)
            </h3>
            <p className="text-xs text-slate-400">
              Storytelling tracks preserve Lady Mascot OFF; STEM explainer tracks run Animated Diagrams + Lady Mascot ON.
            </p>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {seriesEntries.map(([seriesKey, sd]) => {
              const expectedMascot = !STORYTELLING_KEYS.has(seriesKey);
              const policyMismatch = Boolean(sd.use_mascot) !== expectedMascot;
              return (
                <CardSpotlight key={seriesKey} className="p-4">
                  <div className="space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="truncate text-xs font-semibold text-slate-100">
                          {sd.series || seriesKey}
                        </div>
                        <div className="font-mono text-[11px] text-slate-400">
                          {seriesKey} · {SERIES_TIMES[seriesKey] || sd.visual_mode}
                        </div>
                      </div>
                      <ToggleSwitch
                        checked={Boolean(sd.use_mascot)}
                        label={sd.use_mascot ? 'Mascot ON' : 'Mascot OFF'}
                        tone={sd.use_mascot ? 'indigo' : 'amber'}
                        onChange={(val) => updateSeriesField(seriesKey, 'use_mascot', val)}
                      />
                    </div>

                    {policyMismatch && (
                      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/35 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
                        <span>
                          Policy guard expects Mascot {expectedMascot ? 'ON' : 'OFF'} for {seriesKey}.
                        </span>
                        <button
                          type="button"
                          onClick={() => updateSeriesField(seriesKey, 'use_mascot', expectedMascot)}
                          className="rounded-md bg-amber-500/25 px-2 py-0.5 font-semibold text-amber-100 hover:bg-amber-500/40"
                        >
                          Restore Policy
                        </button>
                      </div>
                    )}

                    <label className="block space-y-1">
                      <span className="text-[11px] font-medium text-slate-400">
                        Tone &amp; Voiceover Guidance
                      </span>
                      <textarea
                        rows={2}
                        value={sd.tone || ''}
                        onChange={(e) => updateSeriesField(seriesKey, 'tone', e.target.value)}
                        className="w-full rounded-md border border-slate-400/15 bg-[#0B101B] px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
                      />
                    </label>

                    <label className="block space-y-1">
                      <span className="text-[11px] font-medium text-slate-400">
                        Visual Focus &amp; Prompt Directive
                      </span>
                      <textarea
                        rows={2}
                        value={sd.visual_focus || ''}
                        onChange={(e) => updateSeriesField(seriesKey, 'visual_focus', e.target.value)}
                        className="w-full rounded-md border border-slate-400/15 bg-[#0B101B] px-2.5 py-1.5 text-xs text-slate-200 focus:border-indigo-400 focus:outline-none"
                      />
                    </label>
                  </div>
                </CardSpotlight>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
