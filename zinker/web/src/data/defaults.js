export const ZINKER_WORKFLOW_FILE = 'zinker_pipeline.yml';
export const ZINKER_STATUS_PATH = 'zinker/data/stickman_episodes.json';
export const ZINKER_PLAYLISTS_PATH = 'zinker/data/playlists.json';
export const ZINKER_BRAIN_PATH = 'zinker/data/content_brain.json';
export const ZINKER_INSIGHTS_PATH = 'zinker/data/insights_history.json';

export const ZINKER_CAST = [
  { id: 'MainDoodle', name: 'Orange-Scarf Doodle', role: 'Lead Stickman', color: '#FF6B35', prop: 'Tangerine Scarf' },
  { id: 'CalmFriend', name: 'Glasses Doodle', role: 'Calm Bestie', color: '#2D9CDB', prop: 'Blue Notebook' },
  { id: 'HyperFriend', name: 'Crown Doodle', role: 'Hype Buddy', color: '#27AE60', prop: 'Green Paper Crown' },
  { id: 'ChillFriend', name: 'Umbrella Doodle', role: 'Deadpan Foil', color: '#F2C94C', prop: 'Yellow Umbrella' },
  { id: 'InventorFriend', name: 'Goggles Doodle', role: 'Inventor Buddy', color: '#8B5CF6', prop: 'Purple Bandana' },
];

export const ZINKER_SLOTS = [
  { value: 'morning_0900', label: 'Morning 09:00 IST · Daily Life (16–24s · 8–10 Beats)', time: '09:00 IST' },
  { value: 'afternoon_1430', label: 'Afternoon 14:30 IST · Cringe & Tease Friends (16–24s · 8–10 Beats)', time: '14:30 IST' },
  { value: 'evening_2000', label: 'Evening 20:00 IST · Comedy Slapstick (16–24s · 8–10 Beats)', time: '20:00 IST' },
];

export const ZINKER_PIPELINE_ACTIONS = [
  { value: 'preflight', label: 'Run Zinker V2 Preflight', desc: 'Verify ZINKER_* env, FLUX AI keys, FFmpeg & channel locks' },
  { value: 'auth_check', label: 'Verify Channel Locks', desc: 'Live YouTube (UC4t3...), Instagram & Facebook page verify' },
  { value: 'dry_run', label: 'Dry Run Episode / Day', desc: 'Preview doodle story beats & upload readiness safely' },
  { value: 'render_only', label: 'Render Local MP4 Only', desc: 'Render 1080x1920 V2 AI doodle video without uploading' },
  { value: 'run_catchup', label: 'Run 3x/Day Catch-Up', desc: 'Generate & publish incomplete episodes scheduled <= today IST' },
  { value: 'sync_playlists', label: 'Sync Zinker YT Playlists', desc: 'Ensure playlists exist on YouTube and insert uploaded Shorts' },
  { value: 'scheduler_install', label: 'Install Windows 3x/Day Tasks', desc: 'Register 09:00, 14:30 & 20:00 IST local auto-publisher tasks', localOnly: true },
  { value: 'scheduler_uninstall', label: 'Remove Windows Tasks', desc: 'Unregister ZinkerV2 Windows scheduled tasks', localOnly: true },
];

export const STORYLINE_TEMPLATES = [
  {
    label: 'Missing Pencil Box (Daily 16–24s)',
    style_mode: 'daily_short',
    slot: 'morning_0900',
    characters: ['MainDoodle', 'CalmFriend', 'HyperFriend'],
    setting_hint: 'sunny school classroom',
    storyline:
      'Teacher announces a surprise math quiz! One frantic stickman pats every desk pocket looking for his lucky pencil, suspects his hyper friend playfully, then his smart bestie points out it is tucked right behind his own ear!',
  },
  {
    label: '5 More Minutes Alarm (Daily 16–24s)',
    style_mode: 'daily_short',
    slot: 'morning_0900',
    characters: ['MainDoodle', 'ChillFriend', 'CalmFriend'],
    setting_hint: 'cozy morning bedroom',
    storyline:
      'One sleepy doodle slams the snooze button telling himself "just 5 more minutes", blinks for half a second, and wakes up to his calm friend holding the clock showing the school bus already honking outside!',
  },
  {
    label: 'Why Friends Say "Two Minutes Away!" (Cringe & Tease 16–24s)',
    style_mode: 'cringe_tease',
    slot: 'afternoon_1430',
    characters: ['MainDoodle', 'CalmFriend', 'HyperFriend'],
    setting_hint: 'Scene 1 tea stall; Scene 2 bedroom under ceiling fan; Scene 3-5 back at tea stall',
    storyline:
      'Two friends wait in the afternoon sun at a roadside tea stall while calling their friend, who insists he just crossed the main signal and is two minutes away. Meanwhile inside his bedroom, he is fast asleep under a blanket beneath the ceiling fan! Forty minutes later he casually arrives blaming heavy traffic—until his friends point straight at the giant pillow crease still pressed across his cheek, ending with "Tag that friend right now!"',
  },
  {
    label: 'Top-Secret Snack Heist (Comedy 16–24s)',
    style_mode: 'comedy_long',
    slot: 'evening_2000',
    characters: ['MainDoodle', 'CalmFriend', 'ChillFriend', 'HyperFriend'],
    setting_hint: 'sunny home kitchen',
    storyline:
      'Two mischievous stickmen build a ridiculously over-engineered spoon-and-umbrella contraption to sneak one chocolate cookie off the top counter while another friend reads calmly. Every attempt makes a louder squeak until the chill buddy quietly hands them a full plate of cookies sitting on the low table all along!',
  },
  {
    label: 'Science Fair Volcano Fail (Comedy 16–24s)',
    style_mode: 'comedy_long',
    slot: 'evening_2000',
    characters: ['InventorFriend', 'MainDoodle', 'CalmFriend', 'ChillFriend'],
    setting_hint: 'sunny school science fair',
    storyline:
      'Our inventor doodle promises a gentle baking-soda volcano demo. His clumsy buddy sneaks in "just one extra scoop" while everyone cheers. Foam lifts the yellow umbrella like a hot-air balloon before raining confetti stars on the judges, winning First Prize for Best Special Effects!',
  },
];

export const DEFAULT_ZINKER_BRAIN = {
  version: '1.0.0',
  channel_name: 'Zinker',
  updated_at: '2026-12-08T14:00:00+05:30',
  active_strategy: 'groq:openai/gpt-oss-120b',
  hook_frameworks: {
    daily_relatable_snap: {
      label: '0.0s Daily Relatable Snap',
      formula: 'Drop viewers straight into an everyday school, home, or friend struggle they recognize in 1 second, with zero greeting.',
      example: "Teacher asks for homework—Orange-scarf friend's bag swallows it!",
      best_for: ['daily_life_relatable'],
      enabled: true,
    },
    contrast_gag: {
      label: 'Split Contrast Gag',
      formula: 'Put two opposite reactions side by side in the same beat (dramatic panic vs deadpan victory or hype).',
      example: 'Glasses buddy cries over 97/100 while Orange-scarf friend throws confetti over 36/100 PASS!',
      best_for: ['comedy_slapstick', 'daily_life_relatable'],
      enabled: true,
    },
    rule_of_three_twist: {
      label: 'Rule of Three Escalation',
      formula: 'Establish a funny attempt twice with rising absurdity, pause with a reaction close-up, then flip on the punchline.',
      example: 'Out flies a pillow, out flies a rubber duck... and the homework was in the front pocket!',
      best_for: ['comedy_slapstick'],
      enabled: true,
    },
  },
  retention_rules: {
    daily_short_under_20s: {
      label: 'Daily Life (16–24s · 8–10 Beats)',
      rule: 'Give morning_0900 Daily Life Relatable skits 16–24s across 8–10 rapid stickman beats so every line uses fluent, complete English.',
      scene_count: 9,
      target_duration_range: [16.0, 24.0],
      enabled: true,
    },
    cringe_tease_roast: {
      label: 'Cringe & Tease Friends (16–24s · 8–10 Beats)',
      rule: 'Give afternoon_1430 Cringe & Tease episodes 16–24s across 8–10 rapid stickman beats with complete, fluent storytelling and a direct "Tag that friend" trigger.',
      scene_count: 9,
      target_duration_range: [16.0, 24.0],
      enabled: true,
    },
    comedy_slapstick_arc: {
      label: 'Comedy Slapstick (16–24s · 8–10 Beats)',
      rule: 'Give evening_2000 Comedy episodes 16–24s across 8–10 rapid stickman beats with anticipation micro-pauses and reaction_closeup punch-ins.',
      scene_count: 9,
      target_duration_range: [16.0, 24.0],
      enabled: true,
    },
    mute_bubble_clarity: {
      label: 'Mute-First Comic Bubbles',
      rule: 'Keep 1x-crisp dialogue bubbles <=28 chars outside camera zoom plus 1–2 word SFX pops.',
      max_bubble_chars: 28,
      enabled: true,
    },
  },
  series_directives: {
    daily_life_relatable: {
      series: 'Daily Life Relatable (Morning 09:00 IST)',
      visual_mode: 'zinker_v2',
      slot: 'morning_0900',
      runtime_target: '16.0s–24.0s (8–10 Beats)',
      tone: 'Fast, snappy, relatable school & home moments without character names.',
      visual_focus: 'Single continuous watercolor world + pure black-ink stickman eyes.',
      narrative_arc: '0.0s trouble -> rapid escalation -> funny reveal -> friend-tag punchline',
    },
    cringe_tease: {
      series: 'Cringe & Teasing Friends (Afternoon 14:30 IST)',
      visual_mode: 'zinker_v2',
      slot: 'afternoon_1430',
      runtime_target: '16.0s–24.0s (8–10 Beats)',
      tone: 'Playful secondhand cringe & harmless bestie roasts that spark comment tags.',
      visual_focus: 'Smug flex poses paired with best-friend side-eye close-ups.',
      narrative_arc: 'Fake claim -> shameless flex -> exposed receipt -> Tag THAT friend!',
    },
    comedy_slapstick: {
      series: 'Comedy Slapstick (Evening 20:00 IST)',
      visual_mode: 'zinker_v2',
      slot: 'evening_2000',
      runtime_target: '16.0s–24.0s (8–10 Beats)',
      tone: 'Physical slapstick, contrast gags & confetti payoffs.',
      visual_focus: 'Camera punch-ins, reaction close-ups & flying doodle props.',
      narrative_arc: 'Setup -> escalation -> reaction closeup -> twist payoff',
    },
  },
  banned_cliches: [
    'hello kids',
    'hi friends',
    'welcome back to our channel',
    'today we are going to',
    'in this video',
    "don't forget to like and subscribe",
  ],
  winning_patterns: [
    'One continuous world background (bg_slug) per Short.',
    'Contrast panicked Orange-scarf friend / Glasses buddy against deadpan Umbrella friend or hyped Crown friend.',
    'Speech bubbles <= 28 chars outside camera zoom.',
  ],
  critic_rubric: {
    min_pass_score: 82,
    weights: {
      hook_strength: 0.3,
      clarity_for_ages_5_11: 0.2,
      visual_specificity: 0.25,
      retention_pacing: 0.25,
    },
  },
};

export const DEMO_ZINKER_PLAYLISTS = {
  channel_name: 'Zinker',
  daily_quota: 3,
  slots: ['morning_0900', 'afternoon_1430', 'evening_2000'],
  playlists: [
    {
      key: 'zinker_comedy_shorts',
      slug: 'zinker_comedy_shorts',
      series_key: 'stickman_storytime',
      series: 'Zinker Stickman Storytime',
      playlist_name: 'Zinker Comedy Shorts',
      channel_name: 'Zinker',
      description: '3x/Day Daily Life, Cringe & Tease Friends & Comedy Slapstick stickman Shorts (8–10 Beats · 16–24s).',
      privacy: 'public',
      youtube_playlist_id: '',
      youtube_playlist_url: '',
    },
  ],
};

export const DEMO_ZINKER_STATUS = {
  channel_name: 'Zinker',
  daily_quota: 3,
  launch_start_date: '2026-12-08',
  timezone: 'Asia/Kolkata',
  episodes: [
    {
      episode_id: 1,
      day: 1,
      scheduled_date: '2026-12-08',
      slot: 'morning_0900',
      genre: 'Daily Life Relatable',
      title: 'Why Your Backpack Always Hides Your Homework!',
      hook_line: 'Your teacher asks for homework right now—so why has your backpack suddenly swallowed it?',
      problem: 'Every morning you empty an entire bag before checking the tiny front zip pocket.',
      lesson: 'Always check the tiny front pocket first!',
      characters: ['MainDoodle', 'CalmFriend', 'HyperFriend'],
      status: 'pending',
      playlist_name: 'Zinker Comedy Shorts',
    },
    {
      episode_id: 2,
      day: 1,
      scheduled_date: '2026-12-08',
      slot: 'evening_2000',
      genre: 'Comedy Slapstick',
      title: '97/100 Crying vs 36/100 Victory Dance!',
      hook_line: 'Test papers just came back in morning class—watch two completely opposite reactions!',
      problem: 'One friend cries over ninety-seven out of a hundred while another celebrates thirty-six like the World Cup.',
      lesson: 'Celebrate every win and keep smiling!',
      characters: ['CalmFriend', 'MainDoodle', 'HyperFriend'],
      status: 'pending',
      playlist_name: 'Zinker Comedy Shorts',
    },
  ],
};
