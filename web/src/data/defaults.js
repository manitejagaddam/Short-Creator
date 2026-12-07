export const WORKFLOW_FILE = 'tiny_genius_pipeline.yml';
export const STATUS_FILE_PATH = 'data/episodes_status.json';
export const PLAYLISTS_FILE_PATH = 'data/playlists.json';
export const BRAIN_FILE_PATH = 'data/content_brain.json';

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
  critic_rubric: {
    min_score: 82,
    weights: {
      hook_strength: 0.3,
      clarity_for_ages_5_11: 0.25,
      visual_specificity: 0.25,
      retention_pacing: 0.2,
    },
  },
};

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
