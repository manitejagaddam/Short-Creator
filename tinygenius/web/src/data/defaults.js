export const WORKFLOW_FILE = 'tiny_genius_pipeline.yml';
export const STATUS_FILE_PATH = 'tinygenius/data/episodes_status.json';
export const PLAYLISTS_FILE_PATH = 'tinygenius/data/playlists.json';
export const BRAIN_FILE_PATH = 'tinygenius/data/content_brain.json';
export const INSIGHTS_FILE_PATH = 'tinygenius/data/insights_history.json';

export const PIPELINE_ACTIONS = [
  { value: 'run_catchup', label: 'Run Catch-Up', desc: 'Process all due slots up to today IST' },
  { value: 'run_slot', label: 'Run Single Slot', desc: 'Generate & publish a specific day/slot' },
  { value: 'schedule_days', label: 'Travel Pre-Schedule', desc: 'Queue N days ahead on YT & IG' },
  { value: 'sync_playlists', label: 'Sync YT Playlists', desc: 'Reconcile 6 series playlists on YouTube' },
  { value: 'replenish_playlists', label: 'Replenish Low Playlists', desc: 'Auto-draft next volume when queue < 4' },
  { value: 'preflight', label: 'Run Preflight', desc: 'Verify API keys, fonts, FFmpeg & brain' },
  { value: 'dry_run', label: 'Dry Run Today', desc: 'Simulate pipeline without rendering/upload' },
  { value: 'generate_poster', label: 'Generate Poster', desc: 'Render 1080x1920 vertical cover poster' },
];

export const PIPELINE_SLOTS = [
  { value: 'all', label: 'All Slots (6/day)', time: '07:30–21:00 IST' },
  { value: 'slot_1_0730', label: 'Slot 1 · Devotional Stories', time: '07:30 IST' },
  { value: 'slot_2_1030', label: 'Slot 2 · History & Wonders', time: '10:30 IST' },
  { value: 'slot_3_1330', label: 'Slot 3 · Animals & Inventions', time: '13:30 IST' },
  { value: 'slot_4_1630', label: 'Slot 4 · Science Mysteries', time: '16:30 IST' },
  { value: 'slot_5_1900', label: 'Slot 5 · Space & Cosmos', time: '19:00 IST' },
  { value: 'slot_6_2100', label: 'Slot 6 · Magical Math', time: '21:00 IST' },
  { value: 'morning', label: 'Legacy · Day 1 Morning', time: '07:30 IST' },
  { value: 'afternoon', label: 'Legacy · Day 1 Afternoon', time: '19:00 IST' },
];

export const IG_SCHEDULE_MODES = [
  { value: 'queue', label: 'queue (recommended)' },
  { value: 'publish_now', label: 'publish_now' },
  { value: 'skip', label: 'skip' },
];

export const DEFAULT_CONTENT_BRAIN = {
  version: '1.0.0',
  updated_at: '2026-12-07T22:20:00+05:30',
  active_strategy: 'groq:openai/gpt-oss-120b',
  hook_frameworks: {
    curiosity_gap: {
      label: 'Curiosity Gap',
      formula: 'Open an irresistible unanswered question or hidden paradox in the first 3 seconds without giving away the twist.',
      example: 'Why does a giant river from heaven land gently on Earth without flooding a single village?',
      best_for: ['devotional_stories', 'science_mysteries', 'space_cosmos'],
      enabled: true,
    },
    impossible_number: {
      label: 'Impossible Number',
      formula: 'Lead with a jaw-dropping number, speed, or scale contrast kids can picture instantly.',
      example: 'A 10-year-old boy added every number from 1 to 100 in FIVE seconds—before his teacher even sat down!',
      best_for: ['magical_math', 'space_cosmos', 'indian_history_wonders', 'animals_inventions'],
      enabled: true,
    },
    story_reversal: {
      label: 'Story Reversal',
      formula: "Start mid-action where the underdog or unexpected character flips everyone's assumption.",
      example: 'Kartikeya flew around the whole Earth in a flash—yet Little Ganesha won the race without leaving home!',
      best_for: ['devotional_stories', 'indian_history_wonders', 'magical_math'],
      enabled: true,
    },
    myth_buster: {
      label: 'Myth Buster',
      formula: 'Challenge a common everyday assumption kids believe and reveal the hidden truth right away.',
      example: "Cold things sink—so why doesn't a winter lake freeze solid from the bottom up and trap the fish?",
      best_for: ['science_mysteries', 'animals_inventions', 'space_cosmos'],
      enabled: true,
    },
  },
  retention_rules: {
    zero_sec_hook: {
      label: '0.0s Hook Rule',
      rule: 'Start speaking immediately at 0.0s with action, tension, or surprise. Zero greetings, zero channel intros, zero throat-clearing.',
      max_hook_words: 18,
      enabled: true,
    },
    caption_pacing: {
      label: '1-2 Word Pop Caption Pacing',
      rule: 'Write crisp, rhythmic spoken sentences (10-15 words per scene, 80-100 words total) so Whisper aligns clean 1-2 word pop captions.',
      target_words_per_caption: '1-2',
      target_scene_words: [10, 15],
      target_total_words: [80, 100],
      enabled: true,
    },
    visual_cut_rhythm: {
      label: 'Visual Cut Rhythm',
      rule: 'Build 7 distinct visual beats (~4.5-6.5s each) that escalate scale and detail across scenes with zero repeated compositions.',
      scene_count: 7,
      beat_seconds_range: [4.5, 6.5],
      enabled: true,
    },
    open_curiosity_loop: {
      label: 'Open Curiosity Loop Ending',
      rule: 'Close Scene 7 with a memorable takeaway plus an open curiosity question that sparks discussion and rewatches.',
      enabled: true,
    },
  },
  series_directives: {
    devotional_stories: {
      series: 'Series 1: Sacred Devi Maa & Indian God Stories',
      visual_mode: 'storybook_ai',
      use_mascot: false,
      tone: 'Warm, reverent, wondrous, family-safe Indian devotional storytelling filled with courage and kindness.',
      hook_preference: ['story_reversal', 'curiosity_gap'],
      visual_focus: 'Full-bleed 2D Indian storybook art with warm golden-hour lighting, sacred symbols, expressive emotion, and NO mascot or embedded text.',
      narrative_arc: '0.0s vivid moment -> challenge or wonder -> divine wisdom/courage -> heartwarming moral -> gentle reflection question',
    },
    indian_history_wonders: {
      series: 'Series 2: Indian History, Legends & World Wonders',
      visual_mode: 'storybook_ai',
      use_mascot: false,
      tone: 'Cinematic, proud, awe-inspiring historical storytelling tailored for curious ages 5-11.',
      hook_preference: ['impossible_number', 'story_reversal'],
      visual_focus: 'Rich 2D storybook scenes of ancient architecture, carved stone details, explorers, and dramatic scale with NO mascot or embedded text.',
      narrative_arc: '0.0s astonishing feat -> historical puzzle -> ingenious craft/bravery -> enduring legacy -> wonder question',
    },
    animals_inventions: {
      series: 'Series 3: Amazing Animals & Cool Inventions',
      visual_mode: 'hybrid_story_explainer',
      use_mascot: false,
      tone: 'Playful, energetic, wow-factor discovery connecting wildlife superpowers and ingenious inventions.',
      hook_preference: ['myth_buster', 'impossible_number'],
      visual_focus: 'Dynamic 2D wildlife or inventor scenes showing clear action, close-up adaptations, or accidental eureka moments with NO mascot or text.',
      narrative_arc: '0.0s surprising superpower -> everyday obstacle -> clever twist or mechanism -> real-world impact -> curiosity prompt',
    },
    science_mysteries: {
      series: 'Series 4: Science & Everyday Mysteries',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      tone: 'Curious, ultra-clear, hands-on STEM storytelling making invisible physics & biology effortless for kids.',
      hook_preference: ['myth_buster', 'curiosity_gap'],
      visual_focus: 'Animated HTML5/SVG cross-section diagrams (arrows, thermal/pressure cues, bold callouts inside x=120..1176, y=280..1140) with Mascot ON.',
      narrative_arc: '0.0s everyday paradox -> intuitive wrong guess -> zoomed-in diagram mechanism -> aha reveal -> look-around challenge',
    },
    space_cosmos: {
      series: 'Series 5: Space & Cosmic Adventures',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      tone: 'Awe-struck, crystal-clear cosmic exploration turning massive astronomical scales into kid-friendly comparisons.',
      hook_preference: ['impossible_number', 'curiosity_gap'],
      visual_focus: 'Animated HTML5/SVG orbital diagrams, planet cutaways, and scale comparisons inside x=120..1176, y=280..1140 with Mascot ON.',
      narrative_arc: '0.0s cosmic contrast -> zoom into space -> physical law in action -> kid-scale comparison -> stargazing question',
    },
    magical_math: {
      series: 'Series 6: Magical Mathematics & Brain Tricks',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      tone: 'Clever, playful, empowering—turning numbers and geometry into instant superpowers kids can test immediately.',
      hook_preference: ['impossible_number', 'story_reversal'],
      visual_focus: 'Animated HTML5/SVG chunky number blocks, geometry folds, and bold callouts inside x=120..1176, y=280..1140 with Mascot ON.',
      narrative_arc: '0.0s seemingly impossible math puzzle -> clever pattern reveal -> step-by-step visual proof -> instant trick -> try-it challenge',
    },
  },
  banned_cliches: [
    'Did you know guys',
    'Hey guys welcome back',
    'Hello friends today',
    'In this video we will',
    'Before we start please subscribe',
    'Once upon a time long ago',
    'Wait until the end',
    'Stay tuned to find out',
  ],
  winning_patterns: [
    'Put a concrete visual object, action, or surprising number in the very first 5 words.',
    'Use kid-relatable scale anchors (school bus, pizza slice, cricket field, teaspoon, mountain) to explain big numbers.',
    'Vary camera framing across the 7 scenes: wide wonder -> close-up detail -> mechanism/action -> big reveal -> warm payoff.',
    'Keep devotional and Indian history frames respectful, luminous, and strictly free of mascot overlays.',
    'In Science, Space, and Math explainers, tie every key spoken fact to a large animated diagram callout.',
  ],
  micro_critics: {
    zero_sec_hook_punch: {
      label: '0.0s Hook Punch',
      dimension: 'hook_strength',
      enabled: true,
      severity: 'critical',
      weight: 0.22,
      max_words: 18,
      rule: 'Start speaking immediately at 0.0s with action, tension, or surprise in <= 18 words. Zero greetings or slow channel intros.',
      checks: [
        'Scene 1 hook <= 18 words',
        'Zero greeting or banned cliche opener',
        'Concrete action, contrast, or number in first 5 words',
      ],
    },
    caption_pop_rhythm: {
      label: '1-2 Word Pop Caption Rhythm',
      dimension: 'retention_pacing',
      enabled: true,
      severity: 'high',
      weight: 0.18,
      target_scene_words: [10, 15],
      target_total_words: [80, 100],
      rule: 'Write crisp spoken sentences (10-15 words/scene, 80-100 words total) so Whisper renders snappy 1-2 word pop captions.',
      checks: [
        '10-15 words per scene average',
        '80-100 total script words across 7 scenes',
        'Short rhythmic clauses without run-ons',
      ],
    },
    age_4_10_clarity: {
      label: 'Age 4-10 Clarity',
      dimension: 'clarity_for_ages_5_11',
      enabled: true,
      severity: 'high',
      weight: 0.18,
      max_avg_word_len: 5.6,
      rule: 'Use concrete, kid-relatable scale anchors (school bus, pizza slice, cricket field) and short everyday words ages 4-10 understand immediately.',
      checks: [
        'Average word length <= 5.6 characters',
        'Minimal dense academic jargon (>12 chars)',
        'Kid-friendly & family-safe tone',
      ],
    },
    visual_mascot_framing: {
      label: 'Visual & Lady Mascot Framing',
      dimension: 'visual_specificity',
      enabled: true,
      severity: 'critical',
      weight: 0.18,
      safe_zone: 'x=120..1176, y=280..1140',
      rule: 'Enforce Lady Mascot OFF on storytelling tracks (Series 1-3) and Mascot ON + diagram safe zone (x=120..1176, y=280..1140) on explainers (Series 4-6).',
      checks: [
        'Series mascot policy strictly enforced',
        'Explainers keep diagrams inside safe zone',
        'Zero cluttered baked-in text on storybook art',
      ],
    },
    open_curiosity_loop: {
      label: 'Open Curiosity Loop',
      dimension: 'retention_pacing',
      enabled: true,
      severity: 'medium',
      weight: 0.12,
      rule: "Close Scene 7 with a memorable takeaway plus an open curiosity question ('?') that sparks comments and rewatches.",
      checks: [
        "Scene 7 ends with an open '?' question",
        'Memorable takeaway included before signoff',
        "No dead-end 'like and subscribe' filler",
      ],
    },
    seo_title_tag_hygiene: {
      label: 'SEO Title & Tag Hygiene',
      dimension: 'hook_strength',
      enabled: true,
      severity: 'high',
      weight: 0.12,
      max_title_chars: 75,
      max_tags_bytes: 460,
      min_tags_count: 4,
      rule: 'Keep youtube_title <= 75 chars ending in #shorts, and maintain >= 4 clean youtube_tags with joined length <= 460 bytes.',
      checks: [
        'youtube_title <= 75 characters',
        'youtube_title ends with #shorts',
        'youtube_tags >= 4 items and <= 460 bytes',
      ],
    },
  },
  critic_rubric: {
    min_score: 82,
    active_preset: 'balanced_studio',
    weights: {
      hook_strength: 0.3,
      clarity_for_ages_5_11: 0.25,
      visual_specificity: 0.25,
      retention_pacing: 0.2,
    },
    presets: {
      viral_hook_focus: {
        label: 'Viral Hook Focus',
        description: 'Prioritizes 0.0s scroll-stopping hooks, tight pop captions, and high-retention loops.',
        min_score: 85,
        weights: {
          hook_strength: 0.4,
          clarity_for_ages_5_11: 0.2,
          visual_specificity: 0.2,
          retention_pacing: 0.2,
        },
        micro_weights: {
          zero_sec_hook_punch: 0.3,
          caption_pop_rhythm: 0.2,
          age_4_10_clarity: 0.1,
          visual_mascot_framing: 0.14,
          open_curiosity_loop: 0.16,
          seo_title_tag_hygiene: 0.1,
        },
      },
      kid_safe_storyteller: {
        label: 'Kid-Safe Storyteller',
        description: 'Maximizes warm age 4-10 clarity, storybook framing, and strict Lady Mascot OFF safety on Series 1-3.',
        min_score: 82,
        weights: {
          hook_strength: 0.25,
          clarity_for_ages_5_11: 0.35,
          visual_specificity: 0.25,
          retention_pacing: 0.15,
        },
        micro_weights: {
          zero_sec_hook_punch: 0.18,
          caption_pop_rhythm: 0.12,
          age_4_10_clarity: 0.28,
          visual_mascot_framing: 0.24,
          open_curiosity_loop: 0.1,
          seo_title_tag_hygiene: 0.08,
        },
      },
      stem_explainer: {
        label: 'STEM Explainer',
        description: 'Focuses on Lady Mascot + SVG diagram safe zones (x=120..1176, y=280..1140) and crystal-clear kid analogies.',
        min_score: 84,
        weights: {
          hook_strength: 0.25,
          clarity_for_ages_5_11: 0.25,
          visual_specificity: 0.35,
          retention_pacing: 0.15,
        },
        micro_weights: {
          zero_sec_hook_punch: 0.2,
          caption_pop_rhythm: 0.14,
          age_4_10_clarity: 0.22,
          visual_mascot_framing: 0.28,
          open_curiosity_loop: 0.08,
          seo_title_tag_hygiene: 0.08,
        },
      },
    },
    micro_critics: {
      zero_sec_hook_punch: {
        label: '0.0s Hook Punch',
        dimension: 'hook_strength',
        enabled: true,
        severity: 'critical',
        weight: 0.22,
        max_words: 18,
        rule: 'Start speaking immediately at 0.0s with action, tension, or surprise in <= 18 words. Zero greetings or slow channel intros.',
        checks: [
          'Scene 1 hook <= 18 words',
          'Zero greeting or banned cliche opener',
          'Concrete action, contrast, or number in first 5 words',
        ],
      },
      caption_pop_rhythm: {
        label: '1-2 Word Pop Caption Rhythm',
        dimension: 'retention_pacing',
        enabled: true,
        severity: 'high',
        weight: 0.18,
        target_scene_words: [10, 15],
        target_total_words: [80, 100],
        rule: 'Write crisp spoken sentences (10-15 words/scene, 80-100 words total) so Whisper renders snappy 1-2 word pop captions.',
        checks: [
          '10-15 words per scene average',
          '80-100 total script words across 7 scenes',
          'Short rhythmic clauses without run-ons',
        ],
      },
      age_4_10_clarity: {
        label: 'Age 4-10 Clarity',
        dimension: 'clarity_for_ages_5_11',
        enabled: true,
        severity: 'high',
        weight: 0.18,
        max_avg_word_len: 5.6,
        rule: 'Use concrete, kid-relatable scale anchors (school bus, pizza slice, cricket field) and short everyday words ages 4-10 understand immediately.',
        checks: [
          'Average word length <= 5.6 characters',
          'Minimal dense academic jargon (>12 chars)',
          'Kid-friendly & family-safe tone',
        ],
      },
      visual_mascot_framing: {
        label: 'Visual & Lady Mascot Framing',
        dimension: 'visual_specificity',
        enabled: true,
        severity: 'critical',
        weight: 0.18,
        safe_zone: 'x=120..1176, y=280..1140',
        rule: 'Enforce Lady Mascot OFF on storytelling tracks (Series 1-3) and Mascot ON + diagram safe zone (x=120..1176, y=280..1140) on explainers (Series 4-6).',
        checks: [
          'Series mascot policy strictly enforced',
          'Explainers keep diagrams inside safe zone',
          'Zero cluttered baked-in text on storybook art',
        ],
      },
      open_curiosity_loop: {
        label: 'Open Curiosity Loop',
        dimension: 'retention_pacing',
        enabled: true,
        severity: 'medium',
        weight: 0.12,
        rule: "Close Scene 7 with a memorable takeaway plus an open curiosity question ('?') that sparks comments and rewatches.",
        checks: [
          "Scene 7 ends with an open '?' question",
          'Memorable takeaway included before signoff',
          "No dead-end 'like and subscribe' filler",
        ],
      },
      seo_title_tag_hygiene: {
        label: 'SEO Title & Tag Hygiene',
        dimension: 'hook_strength',
        enabled: true,
        severity: 'high',
        weight: 0.12,
        max_title_chars: 75,
        max_tags_bytes: 460,
        min_tags_count: 4,
        rule: 'Keep youtube_title <= 75 chars ending in #shorts, and maintain >= 4 clean youtube_tags with joined length <= 460 bytes.',
        checks: [
          'youtube_title <= 75 characters',
          'youtube_title ends with #shorts',
          'youtube_tags >= 4 items and <= 460 bytes',
        ],
      },
    },
  },
};

const EXPLAINER_KEYS = new Set(['science_mysteries', 'space_cosmos', 'magical_math']);

export function getMergedMicroCritics(brain) {
  const base = DEFAULT_CONTENT_BRAIN.micro_critics;
  const top = (brain && brain.micro_critics) || {};
  const nested = (brain && brain.critic_rubric && brain.critic_rubric.micro_critics) || {};
  const keys = Array.from(new Set([...Object.keys(base), ...Object.keys(top), ...Object.keys(nested)]));
  const out = {};
  for (const k of keys) {
    out[k] = {
      ...(base[k] || {}),
      ...(top[k] || {}),
      ...(nested[k] || {}),
    };
  }
  return out;
}

export function evaluateMicroCritics(draftInput, brain) {
  const b = brain || DEFAULT_CONTENT_BRAIN;
  const criticsCfg = getMergedMicroCritics(b);
  const banned = Array.isArray(b.banned_cliches) ? b.banned_cliches : DEFAULT_CONTENT_BRAIN.banned_cliches;
  const minScore = Number((b.critic_rubric && b.critic_rubric.min_score) ?? 82);

  const hook = String(draftInput.hook || '').trim();
  const closing = String(draftInput.closing || draftInput.takeaway || '').trim();
  const bodySample = String(draftInput.body || `${hook} ${closing}`).trim();
  const visualPrompt = String(draftInput.visual_idea || draftInput.visual_prompt || '').trim();
  const seriesKey = String(draftInput.series_key || 'science_mysteries');
  const ytTitle = String(draftInput.youtube_title || draftInput.title || '').trim();
  const rawTags = Array.isArray(draftInput.youtube_tags)
    ? draftInput.youtube_tags
    : String(draftInput.youtube_tags || '')
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean);

  const hookWords = hook ? hook.match(/[A-Za-z0-9']+/g) || [] : [];
  const sampleWords = bodySample ? bodySample.match(/[A-Za-z0-9']+/g) || [] : [];
  const alphaWords = bodySample ? bodySample.match(/[A-Za-z]+/g) || [] : [];
  const expectedMascot = EXPLAINER_KEYS.has(seriesKey);
  const directiveMascot = Boolean(
    b.series_directives && b.series_directives[seriesKey]
      ? b.series_directives[seriesKey].use_mascot
      : expectedMascot
  );
  const epMascot = draftInput.use_mascot !== undefined ? Boolean(draftInput.use_mascot) : directiveMascot;

  const evalMap = {
    zero_sec_hook_punch: (cfg) => {
      const maxW = Number(cfg.max_words || 18);
      const low = hook.toLowerCase();
      const slowOpeners = ['hey ', 'hello ', 'hi ', 'welcome', 'today we', 'in this video'];
      const hits = [
        ...banned.filter((p) => p && low.includes(p.toLowerCase())),
        ...slowOpeners.filter((o) => low.startsWith(o)).map((o) => o.trim()),
      ];
      let score = 100;
      const findings = [];
      if (!hookWords.length) return { score: 0, findings: ['Missing 0.0s hook line'], metrics: { hookWords: 0, maxW } };
      if (hookWords.length > maxW) {
        score -= Math.min(35, (hookWords.length - maxW) * 4.5);
        findings.push(`Hook is ${hookWords.length}/${maxW} words (trim opening)`);
      }
      if (hits.length) {
        score -= 40;
        findings.push(`Slow/cliché opener: ${hits.slice(0, 2).join(', ')}`);
      }
      if (!/[?!—\d]/.test(hook)) {
        score -= 10;
        findings.push("Add contrast, a number, or '?' / '!' punch");
      }
      if (!findings.length) findings.push(`Hook ${hookWords.length}/${maxW}w, cliché-free`);
      return { score: Math.max(0, Math.round(score)), findings, metrics: { hookWords: hookWords.length, maxW } };
    },
    caption_pop_rhythm: (cfg) => {
      const totalRange = cfg.target_total_words || [80, 100];
      const [minT, maxT] = [Number(totalRange[0] || 80), Number(totalRange[1] || 100)];
      const wordCount = sampleWords.length;
      const sentences = bodySample.split(/[.!?]+/).map((s) => s.trim()).filter(Boolean);
      const avgWordsPerBeat = sentences.length ? Math.round((wordCount / sentences.length) * 10) / 10 : wordCount;
      let score = 100;
      const findings = [];
      if (wordCount < 14) {
        score -= 30;
        findings.push(`Sample only ${wordCount}w — add fuller 7-beat narration to test ${minT}-${maxT}w target`);
      } else if (wordCount > maxT) {
        score -= Math.min(32, (wordCount - maxT) * 1.4);
        findings.push(`Script ${wordCount}w exceeds ${minT}-${maxT}w pop-caption window`);
      }
      if (avgWordsPerBeat > 17) {
        score -= 18;
        findings.push(`Long clauses (${avgWordsPerBeat}w/beat) blur 1-2w Whisper pops`);
      }
      if (!findings.length) findings.push(`Snappy ${avgWordsPerBeat}w/beat cadence for 1-2w pop captions`);
      return { score: Math.max(0, Math.round(score)), findings, metrics: { wordCount, avgWordsPerBeat } };
    },
    age_4_10_clarity: (cfg) => {
      const maxAvg = Number(cfg.max_avg_word_len || 5.6);
      if (!alphaWords.length) return { score: 0, findings: ['No text to evaluate age clarity'], metrics: { avgLen: 0 } };
      const avgLen = Math.round((alphaWords.reduce((a, w) => a + w.length, 0) / alphaWords.length) * 100) / 100;
      const complex = alphaWords.filter((w) => w.length >= 12);
      let score = 100;
      const findings = [];
      if (avgLen > maxAvg) {
        score -= Math.min(35, (avgLen - maxAvg) * 28);
        findings.push(`Avg word length ${avgLen} chars (target <= ${maxAvg})`);
      }
      if (complex.length > 2) {
        score -= Math.min(25, (complex.length - 2) * 7);
        findings.push(`${complex.length} dense words (>=12ch): ${complex.slice(0, 2).join(', ')}`);
      }
      if (!findings.length) findings.push(`Kid-clear vocabulary (avg ${avgLen}ch/word)`);
      return { score: Math.max(0, Math.round(score)), findings, metrics: { avgLen, complexCount: complex.length } };
    },
    visual_mascot_framing: () => {
      let score = 100;
      const findings = [];
      if (epMascot !== expectedMascot || directiveMascot !== expectedMascot) {
        score -= 45;
        findings.push(`Mascot policy mismatch on ${seriesKey} (must be ${expectedMascot ? 'ON' : 'OFF'})`);
      }
      if (!expectedMascot && /mascot|watermark text|baked text/i.test(visualPrompt)) {
        score -= 30;
        findings.push('Storytelling visual mentions mascot or baked text');
      }
      if (visualPrompt.length < 15) {
        score -= 25;
        findings.push('Visual prompt needs concrete scene framing details');
      }
      if (!findings.length) {
        findings.push(expectedMascot ? 'Mascot ON + explainer safe-zone policy verified' : 'Mascot OFF storybook framing clean');
      }
      return { score: Math.max(0, Math.round(score)), findings, metrics: { expectedMascot, epMascot } };
    },
    open_curiosity_loop: () => {
      let score = 100;
      const findings = [];
      if (!closing) return { score: 0, findings: ['Missing Scene 7 closing line'], metrics: { hasQuestion: false } };
      const hasQuestion = closing.includes('?');
      if (!hasQuestion) {
        score -= 28;
        findings.push("Closing line lacks an open '?' curiosity question");
      }
      if (/like and subscribe|thanks for watching|bye bye/i.test(closing)) {
        score -= 30;
        findings.push('Avoid dead-end signoffs — ask a wonder question instead');
      }
      if (!findings.length) findings.push("Open '?' curiosity loop present");
      return { score: Math.max(0, Math.round(score)), findings, metrics: { hasQuestion } };
    },
    seo_title_tag_hygiene: (cfg) => {
      const maxChars = Number(cfg.max_title_chars || 75);
      const maxBytes = Number(cfg.max_tags_bytes || 460);
      const minTags = Number(cfg.min_tags_count || 4);
      const joinedTags = rawTags.join(',');
      const tagBytes = new TextEncoder().encode(joinedTags).length;
      let score = 100;
      const findings = [];
      if (!ytTitle) {
        score -= 40;
        findings.push('Missing youtube_title');
      } else {
        if (ytTitle.length > maxChars) {
          score -= 25;
          findings.push(`YT title ${ytTitle.length}/${maxChars} chars (over limit)`);
        }
        if (!ytTitle.toLowerCase().endsWith('#shorts')) {
          score -= 22;
          findings.push('YT title must end with #shorts');
        }
      }
      if (rawTags.length < minTags) {
        score -= 22;
        findings.push(`Only ${rawTags.length}/${minTags} tags`);
      }
      if (tagBytes > maxBytes) {
        score -= 25;
        findings.push(`Tags ${tagBytes}/${maxBytes}B (over limit)`);
      }
      if (!findings.length) findings.push(`SEO clean: ${ytTitle.length}/${maxChars}ch #shorts · ${tagBytes}/${maxBytes}B`);
      return {
        score: Math.max(0, Math.round(score)),
        findings,
        metrics: { titleChars: ytTitle.length, tagCount: rawTags.length, tagBytes },
      };
    },
  };

  const results = {};
  let totalW = 0;
  let weightedSum = 0;
  let enabledCount = 0;
  let criticalFail = false;

  const dimTotals = {
    hook_strength: { sum: 0, w: 0 },
    clarity_for_ages_5_11: { sum: 0, w: 0 },
    visual_specificity: { sum: 0, w: 0 },
    retention_pacing: { sum: 0, w: 0 },
  };

  for (const [cid, cfg] of Object.entries(criticsCfg)) {
    const enabled = cfg.enabled !== false;
    const weight = Math.max(0, Number(cfg.weight ?? 0.15));
    const severity = cfg.severity || 'medium';
    const dimension = cfg.dimension || 'hook_strength';
    if (!enabled) {
      results[cid] = {
        id: cid,
        label: cfg.label || cid,
        dimension,
        severity,
        weight,
        enabled: false,
        score: null,
        status: 'disabled',
        findings: ['Disabled in Content Brain'],
        metrics: {},
      };
      continue;
    }
    enabledCount += 1;
    const ev = evalMap[cid] ? evalMap[cid](cfg) : { score: 100, findings: ['Active rule'], metrics: {} };
    const status = ev.score >= 85 ? 'pass' : ev.score >= 65 ? 'warn' : 'fail';
    if (severity === 'critical' && ev.score < 65) criticalFail = true;
    weightedSum += ev.score * weight;
    totalW += weight;
    if (dimTotals[dimension]) {
      dimTotals[dimension].sum += ev.score * weight;
      dimTotals[dimension].w += weight;
    }
    results[cid] = {
      id: cid,
      label: cfg.label || cid,
      dimension,
      severity,
      weight,
      enabled: true,
      score: ev.score,
      status,
      findings: ev.findings,
      metrics: ev.metrics,
    };
  }

  const overallScore = totalW > 0 ? Math.round((weightedSum / totalW) * 10) / 10 : 100;
  const dimensionScores = {};
  for (const [dim, acc] of Object.entries(dimTotals)) {
    dimensionScores[dim] = acc.w > 0 ? Math.round(acc.sum / acc.w) : overallScore;
  }

  return {
    overallScore,
    minScore,
    passed: overallScore >= minScore && !criticalFail,
    enabledCount,
    totalCount: Object.keys(criticsCfg).length,
    dimensionScores,
    critics: results,
  };
}

export const DEMO_PLAYLISTS = {
  daily_quota: 6,
  playlists: [
    {
      key: 'devotional_stories_v1',
      series_key: 'devotional_stories',
      series: 'Series 1: Sacred Devi Maa & Indian God Stories',
      playlist_name: 'Tiny Genius: Sacred Devi Maa & Indian God Stories',
      playlist_volume: 1,
      slot: 'slot_1_0730',
      publish_time_ist: '07:30',
      visual_mode: 'storybook_ai',
      use_mascot: false,
      description: 'Inspiring devotional stories of Devi Maa, Ganesha, Krishna, and Hanuman.',
      youtube_playlist_id: 'PLdIYYZopqE2g',
      youtube_playlist_url: 'https://www.youtube.com/playlist?list=PLdIYYZopqE2g',
      episode_count: 10,
      pending_count: 9,
      uploaded_count: 1,
    },
    {
      key: 'indian_history_wonders_v1',
      series_key: 'indian_history_wonders',
      series: 'Series 2: Indian History, Legends & World Wonders',
      playlist_name: 'Tiny Genius: Indian History, Legends & World Wonders',
      playlist_volume: 1,
      slot: 'slot_2_1030',
      publish_time_ist: '10:30',
      visual_mode: 'storybook_ai',
      use_mascot: false,
      description: 'Ancient India, brave queens, Harappa, Kailasa Temple, and world wonders.',
      youtube_playlist_id: 'PLHv3-74K5IjM',
      youtube_playlist_url: 'https://www.youtube.com/playlist?list=PLHv3-74K5IjM',
      episode_count: 30,
      pending_count: 28,
      uploaded_count: 2,
    },
    {
      key: 'animals_inventions_v1',
      series_key: 'animals_inventions',
      series: 'Series 3: Amazing Animals & Cool Inventions',
      playlist_name: 'Tiny Genius: Amazing Animals & Cool Inventions',
      playlist_volume: 1,
      slot: 'slot_3_1330',
      publish_time_ist: '13:30',
      visual_mode: 'hybrid_story_explainer',
      use_mascot: false,
      description: 'Wild animal superpowers and accidental inventions that changed life.',
      youtube_playlist_id: 'PLQWGD97tWyDk',
      youtube_playlist_url: 'https://www.youtube.com/playlist?list=PLQWGD97tWyDk',
      episode_count: 15,
      pending_count: 14,
      uploaded_count: 1,
    },
    {
      key: 'science_mysteries_v1',
      series_key: 'science_mysteries',
      series: 'Series 4: Science & Everyday Mysteries',
      playlist_name: 'Tiny Genius: Science & Everyday Mysteries',
      playlist_volume: 1,
      slot: 'slot_4_1630',
      publish_time_ist: '16:30',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      description: 'Animated science diagrams explaining everyday mysteries.',
      youtube_playlist_id: 'PLXZPhFIfhl5o',
      youtube_playlist_url: 'https://www.youtube.com/playlist?list=PLXZPhFIfhl5o',
      episode_count: 10,
      pending_count: 10,
      uploaded_count: 0,
    },
    {
      key: 'space_cosmos_v1',
      series_key: 'space_cosmos',
      series: 'Series 5: Space & Cosmic Adventures',
      playlist_name: 'Tiny Genius: Space & Cosmic Adventures',
      playlist_volume: 1,
      slot: 'slot_5_1900',
      publish_time_ist: '19:00',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      description: 'Blast off across the Moon, planets, stars, and Chandrayaan-3.',
      youtube_playlist_id: 'PLcoX6XRadycc',
      youtube_playlist_url: 'https://www.youtube.com/playlist?list=PLcoX6XRadycc',
      episode_count: 10,
      pending_count: 9,
      uploaded_count: 1,
    },
    {
      key: 'magical_math_v1',
      series_key: 'magical_math',
      series: 'Series 6: Magical Mathematics & Brain Tricks',
      playlist_name: 'Tiny Genius: Magical Mathematics & Brain Tricks',
      playlist_volume: 1,
      slot: 'slot_6_2100',
      publish_time_ist: '21:00',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      description: 'Visual math magic, geometry tricks, and number mysteries.',
      youtube_playlist_id: 'PLPeR6DI-yjlA',
      youtube_playlist_url: 'https://www.youtube.com/playlist?list=PLPeR6DI-yjlA',
      episode_count: 10,
      pending_count: 9,
      uploaded_count: 1,
    },
  ],
};

function buildDemoEpisodes() {
  const tracks = [
    {
      series_key: 'devotional_stories',
      series: 'Series 1: Sacred Devi Maa & Indian God Stories',
      slot: 'slot_1_0730',
      time: '07:30',
      visual_mode: 'storybook_ai',
      use_mascot: false,
      titles: [
        'How Baby Ganesha Won the Universe Race in 3 Steps!',
        'Devi Maa Durga & The Golden Lion That Protected the Skies',
        'Why Goddess Saraswati Carries a Veena and a Swan',
        'Little Krishna & The Secret Inside the Butter Pot',
        'How Hanuman Carried an Entire Glowing Mountain!',
        'The Story of Maa Lakshmi & The Sparkling Diwali Lamp',
        'How Young Prahlad Stood Fearless Like a Mountain',
        'Ganesha’s Broken Tusk: The Most Famous Pen in History',
        'Why Lord Shiva Has a Crescent Moon on His Crown',
        'Savitri’s Clever Question That Outsmarted Fate',
      ],
    },
    {
      series_key: 'indian_history_wonders',
      series: 'Series 2: Indian History, Legends & World Wonders',
      slot: 'slot_2_1030',
      time: '10:30',
      visual_mode: 'storybook_ai',
      use_mascot: false,
      titles: [
        'How Ancient India Gave the World ZERO! (Aryabhata & Brahmagupta)',
        'Kailasa Temple: Carved Top-Down From ONE Single Mountain!',
        'How Ancient Harappa Built Flush Toilets 4,500 Years Ago',
        'Rani Lakshmibai: The Warrior Queen Who Leapt Across History',
        'How Nalanda Library Burned for Months With 9 Million Books',
        'The 1,600-Year-Old Delhi Iron Pillar That NEVER Rusts',
        'How Ancient Indian Ships Sailed Using Star Maps Alone',
        'Petra: The Secret Rose City Hidden Inside Canyon Walls',
        'How Stepwells of Gujarat Turned Desert Heat Into Ice-Cool Water',
        'Sushruta: The Ancient Indian Doctor Who Pioneered Surgery',
      ],
    },
    {
      series_key: 'animals_inventions',
      series: 'Series 3: Amazing Animals & Cool Inventions',
      slot: 'slot_3_1330',
      time: '13:30',
      visual_mode: 'hybrid_story_explainer',
      use_mascot: false,
      titles: [
        'Why Octopuses Have THREE Hearts and Blue Blood!',
        'How Sticky Burrs Inspired Velcro on Your Sneakers',
        'The Immortal Jellyfish That Turns Back Into a Baby',
        'How a Melted Chocolate Bar Invented the Microwave',
        'Why Sea Otters Hold Hands While Sleeping on Waves',
        'How Kingfisher Beaks Redesigned Japan’s Bullet Train',
        'Why Bees Dance in a Figure-Eight to Give GPS Directions',
        'The Accidental Lab Mistake That Created Post-it Notes',
        'How Bats Paint 3D Pictures Using Echoes in Pitch Dark',
        'Why Sharks Have Zero Bones Yet Rule Every Ocean',
      ],
    },
    {
      series_key: 'science_mysteries',
      series: 'Series 4: Science & Everyday Mysteries',
      slot: 'slot_4_1630',
      time: '16:30',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      titles: [
        'Why Do Frozen Lakes Freeze ONLY on Top, Never the Bottom?',
        'Why Is the Sky Blue at Noon and Fiery Red at Sunset?',
        'What Really Makes Your Tummy Growl Before Lunch?',
        'How One Tiny Raindrop Splits Sunlight Into 7 Colors',
        'Why Do Onions Make Your Eyes Cry Within Seconds?',
        'How Does a Giant Metal Airplane Stay Floating in Thin Air?',
        'Why Does Hot Water Sometimes Freeze Faster Than Cold Water?',
        'How Static Electricity Makes Your Hair Stand Straight Up!',
        'Why Do Popcorn Kernels Explode Like Mini Rockets?',
        'How Clouds Weighing 500 Tons Float Effortlessly Above Us',
      ],
    },
    {
      series_key: 'space_cosmos',
      series: 'Series 5: Space & Cosmic Adventures',
      slot: 'slot_5_1900',
      time: '19:00',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      titles: [
        'Chandrayaan-3: How India Landed Where NO Country Went Before!',
        'Why One Day on Venus Is Longer Than Its Entire Year!',
        'What Happens If You Drop a Feather and Hammer on the Moon?',
        'How Saturn’s Rings Are Actually Billions of Spinning Icebergs',
        'Why Astronauts Grow 2 Inches Taller in Zero Gravity',
        'The Planet Where It Literally Rains Liquid Diamonds!',
        'How Sunlight Takes 8 Minutes to Travel 150 Million Kilometers',
        'Why Mars Looks Rusty Red From Edge to Edge',
        'How Voyager 1 Still Whispers From Outside Our Solar System',
        'What Is Inside a Black Hole’s Point of No Return?',
      ],
    },
    {
      series_key: 'magical_math',
      series: 'Series 6: Magical Mathematics & Brain Tricks',
      slot: 'slot_6_2100',
      time: '21:00',
      visual_mode: 'explainer_mascot',
      use_mascot: true,
      titles: [
        'How 10-Year-Old Gauss Added 1 to 100 in 5 Seconds!',
        'The Magic Number 1089 Trick That Works Every Single Time',
        'How to Multiply ANY Two-Digit Number by 11 in Your Head',
        'Why Honeybees Always Build Hexagons Instead of Squares',
        'The Fibonacci Spiral Hidden Inside Pinecones & Galaxies',
        'How Folding Paper 42 Times Reaches All the Way to the Moon!',
        'Why Zero Divided by Zero Breaks Every Calculator',
        'The Birthday Paradox: Why 23 Kids Share a Birthday Half the Time',
        'How Ancient Rope-Stretchers Built Perfect 90° Pyramid Corners',
        'The Kaprekar Constant 6174 That Traps Every 4-Digit Number',
      ],
    },
  ];

  const baseDate = new Date('2026-12-07T00:00:00Z');
  const episodes = [];
  let seq = 1;
  let epId = 1;

  for (let day = 1; day <= 14; day += 1) {
    const d = new Date(baseDate);
    d.setUTCDate(baseDate.getUTCDate() + (day - 1));
    const dateIso = d.toISOString().slice(0, 10);
    const week = Math.min(5, Math.floor((day - 1) / 3) + 1);
    const weekLabels = {
      1: 'Week 1 (2026-12-07 to 2026-12-13)',
      2: 'Week 2 (2026-12-14 to 2026-12-20)',
      3: 'Week 3 (2026-12-21 to 2026-12-27)',
      4: 'Week 4 (2026-12-28 to 2027-01-03)',
      5: 'Week 5 (2027-01-04 to 2027-01-05)',
    };

    for (let tIdx = 0; tIdx < tracks.length; tIdx += 1) {
      if (episodes.length >= 85) break;
      const tr = tracks[tIdx];
      const title = tr.titles[(day - 1) % tr.titles.length];
      let status = 'pending';
      if (seq <= 3) status = 'uploaded';
      else if (seq <= 6) status = 'generated';
      else if (seq <= 12) status = 'scheduled';

      const idToUse = seq === 1 ? 2 : epId === 2 ? 1 : epId;
      episodes.push({
        sequence_no: seq,
        day,
        scheduled_date: dateIso,
        week,
        week_label: weekLabels[week],
        slot: tr.slot,
        publish_time_ist: tr.time,
        episode_id: idToUse,
        title,
        series: tr.series,
        series_key: tr.series_key,
        visual_mode: tr.visual_mode,
        use_mascot: tr.use_mascot,
        playlist_volume: 1,
        playlist_order: day,
        hook: `Wait—${title.replace(/\?$/, '')}? Here is the hidden science & story behind it!`,
        takeaway: 'Every curiosity sparks a crisp mental model kids remember and share.',
        visual_idea: `Vibrant 9:16 keyframe composition illustrating ${title} with clear visual contrast.`,
        status,
        youtube_title: `${title.slice(0, 62)} #shorts`,
        youtube_description: `Tiny Genius | ${tr.series}\n${title}\n#shorts #TinyGenius #KidsEducation`,
        youtube_tags: ['tiny genius', 'kids learning', tr.series_key.replace('_', ' '), 'educational shorts'],
        instagram_caption: `${title}\n\nFollow @tiny_genius_001 for 6 daily curious adventures!`,
        youtube_url: status === 'uploaded' ? 'https://www.youtube.com/shorts/BGpVR0846bI' : null,
        instagram_url: status === 'uploaded' ? 'https://www.instagram.com/reel/DgpjYsIScBH/' : null,
        facebook_url: null,
        updated_at: '2026-12-07T19:46:02+05:30',
      });
      seq += 1;
      epId += 1;
    }
  }

  return {
    launch_start_date: '2026-12-07',
    timezone: 'Asia/Kolkata',
    daily_quota: 6,
    episodes,
  };
}

export const DEMO_STATUS_DATA = buildDemoEpisodes();

export const DEMO_RUNS = [
  {
    id: 900142,
    run_number: 42,
    name: 'Tiny Genius 6x/Day Hybrid Shorts & Reels Pipeline',
    display_title: 'run_catchup (slot=all, dry_run=false)',
    event: 'schedule',
    status: 'completed',
    conclusion: 'success',
    created_at: '2026-12-07T16:30:05Z',
    html_url: 'https://github.com/manitejagaddam/tiny-genius-shorts/actions',
  },
  {
    id: 900141,
    run_number: 41,
    name: 'Tiny Genius 6x/Day Hybrid Shorts & Reels Pipeline',
    display_title: 'preflight (dry_run=false)',
    event: 'workflow_dispatch',
    status: 'completed',
    conclusion: 'success',
    created_at: '2026-12-07T14:12:40Z',
    html_url: 'https://github.com/manitejagaddam/tiny-genius-shorts/actions',
  },
];

export const DEMO_ANALYTICS = [
  {
    episode_id: 2,
    platform: 'youtube',
    views: 4280,
    likes: 318,
    comments: 29,
    avg_view_percentage: 108.4,
    fetched_at: '2026-12-08T18:30:00Z',
  },
  {
    episode_id: 2,
    platform: 'instagram',
    views: 2150,
    likes: 184,
    comments: 17,
    avg_view_percentage: 94.2,
    fetched_at: '2026-12-08T18:30:00Z',
  },
  {
    episode_id: 1,
    platform: 'youtube',
    views: 3190,
    likes: 242,
    comments: 21,
    avg_view_percentage: 101.6,
    fetched_at: '2026-12-08T18:30:00Z',
  },
  {
    episode_id: 3,
    platform: 'youtube',
    views: 2840,
    likes: 196,
    comments: 18,
    avg_view_percentage: 96.8,
    fetched_at: '2026-12-08T18:30:00Z',
  },
  {
    episode_id: 3,
    platform: 'facebook',
    views: 1120,
    likes: 78,
    comments: 9,
    avg_view_percentage: 89.5,
    fetched_at: '2026-12-08T18:30:00Z',
  },
];

export const DEMO_STUDIO_CONFIG = {
  channel_name: 'Tiny Genius',
  launch_start_date: '2026-12-07',
  timezone: 'Asia/Kolkata',
  daily_quota: 6,
  token_health: {
    meta: { status: 'ok', days_remaining: 42 },
    youtube: { status: 'ok', token_valid: true, has_playlist_scope: true },
    gemini: { status: 'ok', usage_pct: 28 },
  },
};

export const DEMO_INSIGHTS_HISTORY = {
  channel: 'tiny_genius',
  updated_at: '2026-12-09T17:40:17+05:30',
  top_performing_track: 'space_cosmos',
  top_performing_hook: 'myth_buster',
  youtube: {
    ok: true,
    channel: {
      id: 'UCU-iBDmgIBGvauaTB9Hvt0A',
      title: 'Tiny Genius',
      views: 10310,
      subscribers: 142,
      videos: 15,
    },
    videos_count: 3,
    videos: [
      {
        platform: 'youtube',
        video_id: 'BGpVR0846bI',
        url: 'https://www.youtube.com/shorts/BGpVR0846bI',
        title: 'How Baby Ganesha Won the Universe Race in 3 Steps! #shorts',
        published_at: '2026-12-07T07:30:00Z',
        views: 4280,
        likes: 318,
        comments: 29,
        avg_view_percentage: 108.4,
        episode_id: 2,
      },
      {
        platform: 'youtube',
        video_id: 'DRy9O7f5a7w',
        url: 'https://www.youtube.com/shorts/DRy9O7f5a7w',
        title: 'How Ancient India Gave the World ZERO! #shorts',
        published_at: '2026-12-07T10:30:00Z',
        views: 3190,
        likes: 242,
        comments: 21,
        avg_view_percentage: 101.6,
        episode_id: 1,
      },
      {
        platform: 'youtube',
        video_id: 'F3hCWX0vi4U',
        url: 'https://www.youtube.com/shorts/F3hCWX0vi4U',
        title: 'Why Octopuses Have THREE Hearts and Blue Blood! #shorts',
        published_at: '2026-12-07T13:30:00Z',
        views: 2840,
        likes: 196,
        comments: 18,
        avg_view_percentage: 96.8,
        episode_id: 3,
      },
    ],
  },
  instagram: {
    ok: true,
    media_count: 1,
    account_insights: { reach: 1840, views: 2150, accounts_engaged: 201 },
    media: [
      {
        platform: 'instagram',
        media_id: '18111458132635257',
        permalink: 'https://www.instagram.com/reel/DgpjYsIScBH/',
        caption: 'How Baby Ganesha Won the Universe Race in 3 Steps!',
        timestamp: '2026-12-07T07:32:00Z',
        views: 2150,
        likes: 184,
        comments: 17,
        avg_watch_ms: 42100,
        episode_id: 2,
      },
    ],
  },
  facebook: {
    ok: true,
    videos_count: 1,
    videos: [
      {
        platform: 'facebook',
        video_id: '1196669323052183',
        url: 'https://www.facebook.com/reel/1196669323052183',
        description: 'Why Octopuses Have THREE Hearts and Blue Blood!',
        views: 1120,
        likes: 78,
        comments: 9,
        episode_id: 3,
      },
    ],
  },
  track_performance: {
    devotional_stories: { key: 'devotional_stories', videos: 3, views: 6430, likes: 502, comments: 46, score: 6932 },
    indian_history_wonders: { key: 'indian_history_wonders', videos: 3, views: 3190, likes: 242, comments: 21, score: 3432 },
    animals_inventions: { key: 'animals_inventions', videos: 3, views: 3960, likes: 274, comments: 27, score: 4234 },
    science_mysteries: { key: 'science_mysteries', videos: 2, views: 1480, likes: 112, comments: 11, score: 1592 },
    space_cosmos: { key: 'space_cosmos', videos: 2, views: 2240, likes: 168, comments: 14, score: 2408 },
    magical_math: { key: 'magical_math', videos: 2, views: 1190, likes: 88, comments: 8, score: 1278 },
  },
  hook_performance: {
    myth_buster: { key: 'myth_buster', videos: 5, views: 5440, likes: 410, comments: 38, avg_score: 117 },
    curiosity_gap: { key: 'curiosity_gap', videos: 4, views: 4120, likes: 298, comments: 26, avg_score: 110.5 },
    impossible_number: { key: 'impossible_number', videos: 3, views: 3190, likes: 242, comments: 21, avg_score: 114.4 },
    story_reversal: { key: 'story_reversal', videos: 3, views: 2830, likes: 212, comments: 19, avg_score: 101.4 },
  },
};
