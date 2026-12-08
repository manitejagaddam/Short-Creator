import React, { useEffect, useMemo, useState } from 'react';
import {
  CheckCircle2,
  Clapperboard,
  ExternalLink,
  Film,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Rocket,
  Sparkles,
  Terminal,
  UploadCloud,
  Users,
  Wand2,
} from 'lucide-react';
import { CardSpotlight } from './aceternity/CardSpotlight';
import { MovingBorderButton } from './aceternity/MovingBorder';
import { STORYLINE_TEMPLATES, ZINKER_CAST } from '../data/defaults';
import { createAndPublishStoryline, createPlaylist, draftFromStoryline } from '../services/zinkerApi';
import { getIstDateStr } from '../utils/formatters';

const SETTING_OPTIONS = [
  '',
  'sunny school classroom',
  'cozy morning bedroom',
  'sunny home kitchen',
  'sunny park trail',
  'rainy city sidewalk',
  'sunny school science fair',
];

export default function StorylineStudioView({
  config,
  episodes,
  playlistsData,
  uploaders,
  localJobs,
  onSyncAll,
  onRefreshPlaylistsLive,
  onRefreshJobs,
  showToast,
}) {
  const [storyline, setStoryline] = useState(STORYLINE_TEMPLATES[0].storyline);
  const [engine, setEngine] = useState('zinker_v2');
  const [styleMode, setStyleMode] = useState('daily_short');
  const [slot, setSlot] = useState('morning_0900');
  const [scheduledDate, setScheduledDate] = useState(() => getIstDateStr());
  const [characters, setCharacters] = useState(['MainDoodle', 'CalmFriend', 'HyperFriend']);
  const [settingHint, setSettingHint] = useState('sunny school classroom');
  const [episodeTargetMode, setEpisodeTargetMode] = useState('new'); // 'new' | 'overwrite'
  const [targetEpisodeId, setTargetEpisodeId] = useState('');

  // Playlist + YouTube destination settings
  const [playlistName, setPlaylistName] = useState('Zinker AI Storytime');
  const [youtubePlaylistId, setYoutubePlaylistId] = useState('');
  const [newPlaylistTitle, setNewPlaylistTitle] = useState('');
  const [creatingPlaylist, setCreatingPlaylist] = useState(false);

  const [youtubePrivacy, setYoutubePrivacy] = useState('public'); // public | unlisted | private | scheduled
  const [scheduleDatetimeIst, setScheduleDatetimeIst] = useState('');
  const [madeForKids, setMadeForKids] = useState(false);

  const [uploadYoutube, setUploadYoutube] = useState(true);
  const [uploadInstagram, setUploadInstagram] = useState(false);
  const [uploadFacebook, setUploadFacebook] = useState(false);
  const [executionMode, setExecutionMode] = useState('render_only'); // 'live' | 'render_only' | 'dry_run'

  // AI Draft state
  const [drafting, setDrafting] = useState(false);
  const [draftResult, setDraftResult] = useState(null);
  const [titleOverride, setTitleOverride] = useState('');
  const [ytTitle, setYtTitle] = useState('');
  const [ytDesc, setYtDesc] = useState('');
  const [ytTagsStr, setYtTagsStr] = useState('stickman stories, zinker, kids animation, youtube shorts');
  const [igCaption, setIgCaption] = useState('');

  // Active creation job tracking
  const [submitting, setSubmitting] = useState(false);
  const [activeJobId, setActiveJobId] = useState(null);

  const playlistChoices = useMemo(() => {
    const map = new Map();
    const localList = playlistsData?.playlists || [];
    for (const p of localList) {
      const name = String(p.playlist_name || p.title || '').trim();
      if (name) {
        map.set(name.toLowerCase(), {
          title: name,
          id: String(p.youtube_playlist_id || ''),
          source: 'catalog',
        });
      }
    }
    const ytList = playlistsData?.youtube_playlists || [];
    for (const yp of ytList) {
      const name = String(yp.title || '').trim();
      if (name) {
        map.set(name.toLowerCase(), {
          title: name,
          id: String(yp.id || ''),
          source: `youtube (${yp.item_count || 0} vids)`,
        });
      }
    }
    return Array.from(map.values());
  }, [playlistsData]);

  const activeJob = useMemo(() => {
    if (!activeJobId) return null;
    return (localJobs || []).find((j) => j.job_id === activeJobId) || null;
  }, [localJobs, activeJobId]);

  useEffect(() => {
    if (!activeJob || activeJob.status !== 'running') return undefined;
    const t = setInterval(() => {
      onRefreshJobs();
    }, 1500);
    return () => clearInterval(t);
  }, [activeJob, onRefreshJobs]);

  useEffect(() => {
    if (activeJob && activeJob.status === 'completed') {
      onSyncAll(true);
    }
  }, [activeJob?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggleCharacter = (charName) => {
    setCharacters((prev) => {
      if (prev.includes(charName)) {
        if (prev.length <= 1) return prev;
        return prev.filter((c) => c !== charName);
      }
      return [...prev, charName];
    });
  };

  const applyTemplate = (tpl) => {
    setStoryline(tpl.storyline);
    setStyleMode(tpl.style_mode);
    setSlot(tpl.slot);
    setCharacters(tpl.characters);
    setSettingHint(tpl.setting_hint);
    setDraftResult(null);
    showToast(`Loaded template: ${tpl.label}`);
  };

  const handleCreateCustomPlaylist = async () => {
    const clean = newPlaylistTitle.trim();
    if (!clean) return;
    setCreatingPlaylist(true);
    try {
      const res = await createPlaylist(config, {
        playlist_name: clean,
        privacy: youtubePrivacy === 'scheduled' ? 'public' : youtubePrivacy,
        create_on_youtube: Boolean(uploaders?.youtube?.ready),
      });
      setPlaylistName(res.playlist.playlist_name);
      setYoutubePlaylistId(res.playlist.youtube_playlist_id || '');
      setNewPlaylistTitle('');
      await onRefreshPlaylistsLive();
      showToast(
        res.playlist.youtube_playlist_id
          ? `Created playlist "${clean}" on Zinker YouTube!`
          : `Added playlist "${clean}" to Zinker Studio.`
      );
    } catch (err) {
      showToast(`Playlist error: ${err.message}`, 'err');
    } finally {
      setCreatingPlaylist(false);
    }
  };

  const handleDraftWithAI = async () => {
    if (storyline.trim().length < 6) {
      showToast('Enter a short storyline first.', 'err');
      return;
    }
    setDrafting(true);
    try {
      const res = await draftFromStoryline(config, {
        storyline,
        engine,
        style_mode: styleMode,
        slot,
        scheduled_date: scheduledDate,
        characters,
        setting_hint: settingHint,
        title_override: titleOverride,
        playlist_name: playlistName,
        youtube_playlist_id: youtubePlaylistId,
      });
      setDraftResult(res);
      setTitleOverride(res.story?.title || '');
      setYtTitle(res.metadata?.youtube_title || '');
      setYtDesc(res.metadata?.youtube_description || '');
      setYtTagsStr((res.metadata?.youtube_tags || []).join(', '));
      setIgCaption(res.metadata?.instagram_caption || '');
      showToast(
        `Drafted ${res.story?.scenes?.length || 0} animated beats (~${res.estimated_duration_sec}s)!`
      );
    } catch (err) {
      showToast(`Draft failed: ${err.message}`, 'err');
    } finally {
      setDrafting(false);
    }
  };

  const handleUpdateSceneField = (idx, key, value) => {
    setDraftResult((prev) => {
      if (!prev?.story?.scenes) return prev;
      const nextScenes = prev.story.scenes.map((sc, i) => (i === idx ? { ...sc, [key]: value } : sc));
      return { ...prev, story: { ...prev.story, scenes: nextScenes } };
    });
  };

  const handleUpdateBubbleText = (idx, text) => {
    setDraftResult((prev) => {
      if (!prev?.story?.scenes) return prev;
      const nextScenes = prev.story.scenes.map((sc, i) =>
        i === idx ? { ...sc, bubble: { ...(sc.bubble || { character: 'Zink' }), text } } : sc
      );
      return { ...prev, story: { ...prev.story, scenes: nextScenes } };
    });
  };

  const handleCreateAndPublish = async () => {
    if (storyline.trim().length < 6) {
      showToast('Enter a storyline before generating.', 'err');
      return;
    }
    setSubmitting(true);
    try {
      let publishAtIso = '';
      if (youtubePrivacy === 'scheduled' && scheduleDatetimeIst) {
        publishAtIso = scheduleDatetimeIst.includes('+') ? scheduleDatetimeIst : `${scheduleDatetimeIst}:00+05:30`;
      }

      const payload = {
        storyline,
        engine,
        style_mode: styleMode,
        slot,
        scheduled_date: scheduledDate,
        characters,
        setting_hint: settingHint,
        episode_id: episodeTargetMode === 'overwrite' && targetEpisodeId ? Number(targetEpisodeId) : undefined,
        title: titleOverride || draftResult?.story?.title,
        hook_line: draftResult?.story?.hook,
        lesson: draftResult?.story?.lesson,
        story_override: draftResult?.story || undefined,
        playlist_name: playlistName,
        youtube_playlist_id: youtubePlaylistId,
        youtube_privacy: youtubePrivacy === 'scheduled' ? 'private' : youtubePrivacy,
        youtube_publish_at: publishAtIso || undefined,
        made_for_kids: madeForKids,
        youtube_title: ytTitle || undefined,
        youtube_description: ytDesc || undefined,
        youtube_tags_str: ytTagsStr || undefined,
        instagram_caption: igCaption || undefined,
        upload_youtube: uploadYoutube,
        upload_instagram: uploadInstagram,
        upload_facebook: uploadFacebook,
        render_only: executionMode === 'render_only',
        dry_run: executionMode === 'dry_run',
      };

      const res = await createAndPublishStoryline(config, payload);
      setActiveJobId(res.job_id);
      await onRefreshJobs();
      showToast(
        executionMode === 'live'
          ? `Generating & publishing EP${res.episode_id} to selected channels...`
          : `Started job #${res.job_id} for EP${res.episode_id} (${executionMode}).`
      );
    } catch (err) {
      showToast(`Launch failed: ${err.message}`, 'err');
    } finally {
      setSubmitting(false);
    }
  };

  const resultEpisode = activeJob?.result?.episode || null;
  const mediaBase = (config.localUrl || 'http://127.0.0.1:8788').replace(/\/+$/, '');

  return (
    <div className="space-y-6">
      {/* Top Banner */}
      <CardSpotlight
        spotlightColor="rgba(255, 107, 53, 0.22)"
        className="border-orange-400/20 bg-gradient-to-r from-[#11182C]/95 via-[#0B1222]/95 to-[#121629]/95 p-5"
      >
        <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full border border-orange-400/35 bg-orange-500/10 px-2.5 py-0.5 font-mono text-[10px] text-orange-200">
              <Sparkles className="h-3 w-3" />
              {engine === 'zinker_v2'
                ? 'INSTANT STORYLINE TO AI CINEMA SHORT · CLOUDFLARE FLUX + EDGE TTS + KEN BURNS'
                : 'INSTANT STORYLINE TO STICKMAN SHORT · GROQ + EDGE TTS + PLAYWRIGHT'}
            </div>
            <h2 className="mt-2 text-lg font-bold text-white sm:text-xl">
              Insert Your Storyline → Generate Video → Publish to Specified YouTube Parts
            </h2>
            <p className="mt-1 text-xs text-slate-300/90 max-w-3xl">
              Type any idea or skit premise below. Draft animated scenes &amp; dialogue bubbles with AI, tweak anything you want,
              pick your target YouTube Playlist &amp; Privacy/Schedule, and click Generate &amp; Upload.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {STORYLINE_TEMPLATES.map((tpl) => (
              <button
                key={tpl.label}
                type="button"
                onClick={() => applyTemplate(tpl)}
                className="rounded-xl border border-white/[0.1] bg-white/[0.04] px-3 py-1.5 text-[11px] font-medium text-slate-200 hover:border-orange-400/45 hover:bg-orange-500/15 transition-colors"
              >
                + {tpl.label}
              </button>
            ))}
          </div>
        </div>
      </CardSpotlight>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* Left Builder Form */}
        <div className="space-y-5 xl:col-span-6">
          <CardSpotlight className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <label className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                1. Your Storyline / Premise
              </label>
              <span className="font-mono text-[11px] text-slate-400">{storyline.length} chars</span>
            </div>
            <textarea
              rows={4}
              value={storyline}
              onChange={(e) => setStoryline(e.target.value)}
              placeholder="Write your storyline here... e.g., Zink tries to finish homework before the bus arrives while Boing launches paper airplanes across the desk..."
              className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-orange-400/60 focus:outline-none"
            />

            {/* Animation Engine Selector */}
            <div>
              <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Animation Engine
              </div>
              <div className="grid grid-cols-1 gap-1.5 rounded-xl border border-white/[0.1] bg-[#060A14] p-1 sm:grid-cols-2">
                <button
                  type="button"
                  onClick={() => setEngine('zinker_v2')}
                  className={`rounded-lg px-3 py-2 text-xs font-semibold transition-all ${
                    engine === 'zinker_v2'
                      ? 'bg-gradient-to-r from-orange-500 to-amber-500 text-slate-950 shadow'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Zinker V2 AI Cinema (Cloudflare FLUX)
                </button>
                <button
                  type="button"
                  onClick={() => setEngine('stickman_svg')}
                  className={`rounded-lg px-3 py-2 text-xs font-semibold transition-all ${
                    engine === 'stickman_svg'
                      ? 'bg-indigo-500 text-white shadow'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  Legacy Stickman 2D SVG
                </button>
              </div>
            </div>

            {/* Runtime Style + Slot */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Format &amp; Length
                </div>
                <div className="grid grid-cols-3 gap-1.5 rounded-xl border border-white/[0.1] bg-[#060A14] p-1">
                  <button
                    type="button"
                    onClick={() => {
                      setStyleMode('daily_short');
                      setSlot('morning_0900');
                    }}
                    className={`rounded-lg px-2 py-1.5 text-[11px] font-semibold transition-all ${
                      styleMode === 'daily_short'
                        ? 'bg-orange-500 text-white shadow'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    Daily (&lt;20s)
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setStyleMode('cringe_tease');
                      setSlot('afternoon_1430');
                    }}
                    className={`rounded-lg px-2 py-1.5 text-[11px] font-semibold transition-all ${
                      styleMode === 'cringe_tease'
                        ? 'bg-pink-500 text-white shadow'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    Cringe/Tease
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setStyleMode('comedy_long');
                      setSlot('evening_2000');
                    }}
                    className={`rounded-lg px-2 py-1.5 text-[11px] font-semibold transition-all ${
                      styleMode === 'comedy_long'
                        ? 'bg-indigo-500 text-white shadow'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    Comedy (26–50s)
                  </button>
                </div>
              </div>

              <div>
                <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Setting / World
                </div>
                <select
                  value={settingHint}
                  onChange={(e) => setSettingHint(e.target.value)}
                  className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-xs text-slate-100 focus:border-orange-400/60 focus:outline-none"
                >
                  <option value="">Auto-detect from Storyline</option>
                  {SETTING_OPTIONS.filter(Boolean).map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {/* Cast Selector */}
            <div>
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                <Users className="h-3.5 w-3.5 text-orange-300" />
                <span>Cast Characters ({characters.length} selected)</span>
              </div>
              <div className="flex flex-wrap gap-2">
                {ZINKER_CAST.map((c) => {
                  const selected = characters.includes(c.id);
                  return (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => toggleCharacter(c.id)}
                      className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-medium transition-all ${
                        selected
                          ? 'border-white/30 bg-white/[0.12] text-white'
                          : 'border-white/[0.08] bg-white/[0.02] text-slate-400 hover:text-slate-200'
                      }`}
                    >
                      <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: c.color }} />
                      <span>{c.name}</span>
                      <span className="text-[10px] opacity-70">({c.role.split(' ')[0]})</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <MovingBorderButton disabled={drafting} onClick={handleDraftWithAI}>
                {drafting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
                <span>{drafting ? 'Drafting Story Beats...' : '1. AI Draft Beats & Metadata'}</span>
              </MovingBorderButton>
              <span className="text-[11px] text-slate-400">
                Optional step to inspect/edit scenes before rendering
              </span>
            </div>
          </CardSpotlight>

          {/* YouTube & Destination Targeting Card */}
          <CardSpotlight spotlightColor="rgba(56, 189, 248, 0.18)" className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
                <UploadCloud className="h-4 w-4 text-sky-400" />
                <span>2. Specified YouTube &amp; Social Destinations</span>
              </div>
              <button
                type="button"
                onClick={() => onRefreshPlaylistsLive()}
                className="inline-flex items-center gap-1 rounded-lg border border-white/[0.1] bg-white/[0.04] px-2 py-1 text-[11px] text-slate-300 hover:text-white"
              >
                <RefreshCw className="h-3 w-3" />
                <span>Fetch YT Playlists</span>
              </button>
            </div>

            {/* Channel Lock + Target Episode */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/5 px-3 py-2 text-xs">
                <div className="text-[10px] font-mono uppercase text-emerald-300">Locked YouTube Channel</div>
                <div className="mt-0.5 font-semibold text-white truncate">
                  Zinker ({uploaders?.youtube?.channel_id || 'UC4t3S6Ulmqm4b_3McQcfjoQ'})
                </div>
              </div>

              <div>
                <div className="mb-1 text-[10px] font-mono uppercase text-slate-400">Catalog Target</div>
                <div className="flex gap-1.5">
                  <select
                    value={episodeTargetMode}
                    onChange={(e) => setEpisodeTargetMode(e.target.value)}
                    className="rounded-xl border border-white/[0.12] bg-[#060A14] px-2.5 py-2 text-xs text-slate-100"
                  >
                    <option value="new">Create New Episode</option>
                    <option value="overwrite">Replace Existing EP</option>
                  </select>
                  {episodeTargetMode === 'overwrite' && (
                    <select
                      value={targetEpisodeId}
                      onChange={(e) => setTargetEpisodeId(e.target.value)}
                      className="flex-1 min-w-0 rounded-xl border border-white/[0.12] bg-[#060A14] px-2.5 py-2 text-xs text-slate-100"
                    >
                      <option value="">Select EP...</option>
                      {episodes.map((ep) => (
                        <option key={ep.episode_id} value={ep.episode_id}>
                          EP{String(ep.episode_id).padStart(2, '0')} · {ep.title}
                        </option>
                      ))}
                    </select>
                  )}
                </div>
              </div>
            </div>

            {/* YouTube Playlist Picker + Inline Creator */}
            <div className="space-y-2">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Target YouTube Playlist
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <select
                  value={playlistName}
                  onChange={(e) => {
                    const name = e.target.value;
                    setPlaylistName(name);
                    const match = playlistChoices.find((p) => p.title === name);
                    setYoutubePlaylistId(match?.id || '');
                  }}
                  className="rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-xs text-slate-100 focus:border-sky-400/60 focus:outline-none"
                >
                  {playlistChoices.map((pl) => (
                    <option key={pl.title} value={pl.title}>
                      {pl.title} {pl.id ? `(${pl.id.slice(0, 10)}...)` : ''}
                    </option>
                  ))}
                </select>
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={newPlaylistTitle}
                    onChange={(e) => setNewPlaylistTitle(e.target.value)}
                    placeholder="Or create new playlist..."
                    className="flex-1 min-w-0 rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500"
                  />
                  <button
                    type="button"
                    disabled={creatingPlaylist || !newPlaylistTitle.trim()}
                    onClick={handleCreateCustomPlaylist}
                    className="inline-flex items-center gap-1 rounded-xl border border-sky-400/35 bg-sky-500/15 px-3 py-2 text-xs font-semibold text-sky-200 hover:bg-sky-500/25 disabled:opacity-40"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>Add</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Privacy / Schedule / Kid-Safe */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  YouTube Visibility
                </div>
                <select
                  value={youtubePrivacy}
                  onChange={(e) => setYoutubePrivacy(e.target.value)}
                  className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-xs text-slate-100"
                >
                  <option value="public">Public (Immediate)</option>
                  <option value="unlisted">Unlisted (Review Link)</option>
                  <option value="private">Private</option>
                  <option value="scheduled">Scheduled (IST)</option>
                </select>
              </div>
              <div>
                <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  {youtubePrivacy === 'scheduled' ? 'Publish Date/Time IST' : 'Catalog Date'}
                </div>
                {youtubePrivacy === 'scheduled' ? (
                  <input
                    type="datetime-local"
                    value={scheduleDatetimeIst}
                    onChange={(e) => setScheduleDatetimeIst(e.target.value)}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-1.5 text-xs text-slate-100"
                  />
                ) : (
                  <input
                    type="date"
                    value={scheduledDate}
                    onChange={(e) => setScheduledDate(e.target.value)}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-1.5 text-xs text-slate-100"
                  />
                )}
              </div>
              <div className="flex items-end pb-1.5">
                <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={madeForKids}
                    onChange={(e) => setMadeForKids(e.target.checked)}
                    className="h-4 w-4 rounded border-white/20 bg-[#060A14] accent-orange-500"
                  />
                  <span>Made for Kids flag</span>
                </label>
              </div>
            </div>

            {/* Platform Target Checkboxes */}
            <div>
              <div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Publish Destinations
              </div>
              <div className="flex flex-wrap gap-2">
                <label
                  className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs cursor-pointer ${
                    uploadYoutube
                      ? 'border-red-400/40 bg-red-500/15 text-white'
                      : 'border-white/[0.08] bg-[#060A14] text-slate-400'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={uploadYoutube}
                    onChange={(e) => setUploadYoutube(e.target.checked)}
                    className="accent-red-500"
                  />
                  <span>YouTube Shorts + Playlist</span>
                </label>
                <label
                  className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs cursor-pointer ${
                    uploadInstagram
                      ? 'border-pink-400/40 bg-pink-500/15 text-white'
                      : 'border-white/[0.08] bg-[#060A14] text-slate-400'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={uploadInstagram}
                    onChange={(e) => setUploadInstagram(e.target.checked)}
                    className="accent-pink-500"
                  />
                  <span>Instagram Reels (@zinker_stickman)</span>
                </label>
                <label
                  className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs cursor-pointer ${
                    uploadFacebook
                      ? 'border-blue-400/40 bg-blue-500/15 text-white'
                      : 'border-white/[0.08] bg-[#060A14] text-slate-400'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={uploadFacebook}
                    onChange={(e) => setUploadFacebook(e.target.checked)}
                    className="accent-blue-500"
                  />
                  <span>Facebook Page Reels</span>
                </label>
              </div>
            </div>

            {/* Execution Mode & Launch Button */}
            <div className="flex flex-col gap-3 border-t border-white/[0.08] pt-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="inline-flex rounded-xl border border-white/[0.1] bg-[#060A14] p-1 text-xs">
                {[
                  { id: 'render_only', label: 'Render Local MP4' },
                  { id: 'live', label: 'Render + Upload Live' },
                  { id: 'dry_run', label: 'Dry Run Check' },
                ].map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setExecutionMode(m.id)}
                    className={`rounded-lg px-2.5 py-1.5 font-semibold transition-all ${
                      executionMode === m.id
                        ? m.id === 'live'
                          ? 'bg-emerald-500 text-slate-950'
                          : 'bg-indigo-500 text-white'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    {m.label}
                  </button>
                ))}
              </div>

              <button
                type="button"
                disabled={submitting || (activeJob && activeJob.status === 'running')}
                onClick={handleCreateAndPublish}
                className="inline-flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-orange-500 to-amber-500 px-4 py-2.5 text-xs font-bold text-slate-950 shadow-[0_0_24px_-6px_rgba(255,107,53,0.8)] hover:brightness-110 disabled:opacity-50"
              >
                {submitting || activeJob?.status === 'running' ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Rocket className="h-4 w-4" />
                )}
                <span>
                  {executionMode === 'live'
                    ? '2. Generate Video & Publish Now'
                    : executionMode === 'render_only'
                    ? '2. Generate Video Now'
                    : '2. Run Storyline Dry-Run'}
                </span>
              </button>
            </div>
          </CardSpotlight>
        </div>

        {/* Right Preview / Script Editor / Live Video Output */}
        <div className="space-y-5 xl:col-span-6">
          {/* Live Job Runner & Video Player */}
          <CardSpotlight spotlightColor="rgba(16, 185, 129, 0.18)" className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
                <Film className="h-4 w-4 text-emerald-400" />
                <span>Rendered Video &amp; Live Upload Status</span>
              </div>
              {activeJob && (
                <span
                  className={`rounded-full border px-2.5 py-0.5 font-mono text-[10px] uppercase ${
                    activeJob.status === 'completed'
                      ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                      : activeJob.status === 'failed'
                      ? 'border-rose-400/35 bg-rose-500/15 text-rose-200'
                      : 'border-amber-400/35 bg-amber-500/15 text-amber-200'
                  }`}
                >
                  Job #{activeJob.job_id} · {activeJob.status}
                </span>
              )}
            </div>

            {resultEpisode?.video_url ? (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-12 items-start">
                <div className="sm:col-span-5 overflow-hidden rounded-2xl border border-white/[0.12] bg-black">
                  <video
                    key={resultEpisode.video_url}
                    src={`${mediaBase}${resultEpisode.video_url}?t=${Date.now()}`}
                    controls
                    playsInline
                    className="aspect-[9/16] w-full object-contain bg-black"
                  />
                </div>
                <div className="sm:col-span-7 space-y-3">
                  <div>
                    <div className="font-mono text-[10px] uppercase text-emerald-300">
                      EP{String(resultEpisode.episode_id).padStart(2, '0')} Ready
                    </div>
                    <h3 className="text-sm font-bold text-white">{resultEpisode.title}</h3>
                    <p className="mt-1 text-xs text-slate-400">{resultEpisode.hook_line}</p>
                  </div>

                  <div className="space-y-2 text-xs">
                    {resultEpisode.youtube_url ? (
                      <a
                        href={resultEpisode.youtube_url}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center justify-between rounded-xl border border-red-400/30 bg-red-500/10 px-3 py-2 text-red-200 hover:bg-red-500/20"
                      >
                        <span className="font-semibold">YouTube Short Live</span>
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    ) : (
                      <div className="rounded-xl border border-white/[0.08] bg-white/[0.03] px-3 py-2 text-slate-400">
                        YouTube: Not uploaded yet (switch mode to &ldquo;Render + Upload Live&rdquo; above)
                      </div>
                    )}
                    {resultEpisode.instagram_url && (
                      <a
                        href={resultEpisode.instagram_url}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center justify-between rounded-xl border border-pink-400/30 bg-pink-500/10 px-3 py-2 text-pink-200"
                      >
                        <span className="font-semibold">Instagram Reel Live</span>
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    )}
                    {resultEpisode.facebook_url && (
                      <a
                        href={resultEpisode.facebook_url}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center justify-between rounded-xl border border-blue-400/30 bg-blue-500/10 px-3 py-2 text-blue-200"
                      >
                        <span className="font-semibold">Facebook Reel Live</span>
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-white/[0.12] bg-[#060A14]/60 p-6 text-center text-xs text-slate-400">
                <Clapperboard className="mx-auto h-7 w-7 text-slate-500 mb-2" />
                Click <strong className="text-slate-200">Generate Video Now</strong> or{' '}
                <strong className="text-slate-200">Generate Video &amp; Publish Now</strong> to render a vertical
                1080×1920 {engine === 'zinker_v2' ? 'Zinker V2 AI Cinema' : 'Stickman'} Short here for instant playback &amp; upload.
              </div>
            )}

            {activeJob?.output_tail && (
              <div className="rounded-xl border border-white/[0.1] bg-[#04070F] p-3">
                <div className="mb-1.5 flex items-center gap-1.5 font-mono text-[10px] uppercase text-slate-400">
                  <Terminal className="h-3 w-3 text-emerald-400" />
                  <span>Live Pipeline Console</span>
                </div>
                <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap font-mono text-[11px] text-slate-300">
                  {activeJob.output_tail}
                </pre>
              </div>
            )}
          </CardSpotlight>

          {/* Drafted Script & Metadata Editor */}
          <CardSpotlight className="p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-200">
                <Play className="h-4 w-4 text-orange-400" />
                <span>AI Script Beats &amp; YouTube Metadata</span>
              </div>
              {draftResult && (
                <div className="flex flex-wrap items-center gap-1.5">
                  {(draftResult.critic_score ?? draftResult.story?.critic_score) != null && (
                    <span className="rounded-full border border-orange-400/35 bg-orange-500/15 px-2.5 py-0.5 font-mono text-[10px] text-orange-200">
                      Critic {draftResult.critic_score ?? draftResult.story?.critic_score}/100
                    </span>
                  )}
                  <span className="rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[10px] text-emerald-200">
                    {draftResult.story?.scenes?.length || 0} beats · ~{draftResult.estimated_duration_sec}s
                  </span>
                </div>
              )}
            </div>

            <div className="space-y-3">
              <div>
                <div className="mb-1 flex justify-between text-[11px] text-slate-400">
                  <span>YouTube Short Title (include #shorts, &lt;60 chars)</span>
                  <span className={ytTitle.length > 59 ? 'text-amber-300 font-mono' : 'font-mono text-emerald-300'}>
                    {ytTitle.length}/59
                  </span>
                </div>
                <input
                  type="text"
                  value={ytTitle}
                  onChange={(e) => {
                    setYtTitle(e.target.value);
                    setTitleOverride(e.target.value.replace(/#shorts/gi, '').trim());
                  }}
                  placeholder="Auto-generated catchy title + #shorts"
                  className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-xs text-slate-100"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <div className="mb-1 text-[11px] text-slate-400">YouTube Description</div>
                  <textarea
                    rows={3}
                    value={ytDesc}
                    onChange={(e) => setYtDesc(e.target.value)}
                    placeholder="Auto-generated with parent prompt & #Shorts tags..."
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-xs text-slate-100"
                  />
                </div>
                <div>
                  <div className="mb-1 text-[11px] text-slate-400">Tags (comma separated)</div>
                  <textarea
                    rows={3}
                    value={ytTagsStr}
                    onChange={(e) => setYtTagsStr(e.target.value)}
                    className="w-full rounded-xl border border-white/[0.12] bg-[#060A14] px-3 py-2 text-xs text-slate-100"
                  />
                </div>
              </div>
            </div>

            {draftResult?.story?.scenes?.length > 0 && (
              <div className="space-y-2.5 max-h-[380px] overflow-y-auto pr-1">
                {draftResult.story.scenes.map((sc, idx) => {
                  const isV2Scene = sc.image_prompt !== undefined || sc.camera_motion !== undefined;
                  return (
                    <div
                      key={sc.id || idx}
                      className="rounded-xl border border-white/[0.08] bg-[#060A14]/80 p-3 space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono">
                        <span className="text-orange-300 font-semibold">
                          {isV2Scene
                            ? `BEAT ${idx + 1} · ${sc.name || sc.speaker || 'Scene'} (${sc.speaker_badge || sc.speaker || 'Narrator'})`
                            : `BEAT ${idx + 1} · ${sc.camera_shot || 'wide'} (${sc.camera_target || sc.speaker})`}
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5 text-slate-400">
                          {isV2Scene && sc.camera_motion && (
                            <span className="rounded bg-sky-500/15 border border-sky-400/25 px-1.5 py-0.5 text-sky-200">
                              {sc.camera_motion}
                            </span>
                          )}
                          {isV2Scene && sc.transition && (
                            <span className="rounded bg-purple-500/15 border border-purple-400/25 px-1.5 py-0.5 text-purple-200">
                              {sc.transition}
                            </span>
                          )}
                          <span className="rounded bg-white/[0.06] px-1.5 py-0.5 text-amber-200">
                            {sc.on_screen_text || 'POP!'}
                          </span>
                          <span>~{sc.duration_hint}s</span>
                        </div>
                      </div>
                      <input
                        type="text"
                        value={sc.narration || ''}
                        onChange={(e) => handleUpdateSceneField(idx, 'narration', e.target.value)}
                        className="w-full rounded-lg border border-white/[0.1] bg-[#0B1222] px-2.5 py-1.5 text-xs text-slate-100"
                      />
                      {isV2Scene ? (
                        <div className="space-y-2">
                          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 text-[11px]">
                            <label className="block">
                              <span className="mb-0.5 block font-mono text-[10px] text-slate-400">camera_motion</span>
                              <input
                                type="text"
                                value={sc.camera_motion || ''}
                                onChange={(e) => handleUpdateSceneField(idx, 'camera_motion', e.target.value)}
                                className="w-full rounded-lg border border-white/[0.1] bg-[#0B1222] px-2 py-1 font-mono text-[11px] text-sky-200"
                              />
                            </label>
                            <label className="block">
                              <span className="mb-0.5 block font-mono text-[10px] text-slate-400">transition</span>
                              <input
                                type="text"
                                value={sc.transition || ''}
                                onChange={(e) => handleUpdateSceneField(idx, 'transition', e.target.value)}
                                className="w-full rounded-lg border border-white/[0.1] bg-[#0B1222] px-2 py-1 font-mono text-[11px] text-purple-200"
                              />
                            </label>
                            <label className="block">
                              <span className="mb-0.5 block font-mono text-[10px] text-slate-400">on_screen_text</span>
                              <input
                                type="text"
                                value={sc.on_screen_text || ''}
                                onChange={(e) => handleUpdateSceneField(idx, 'on_screen_text', e.target.value)}
                                className="w-full rounded-lg border border-white/[0.1] bg-[#0B1222] px-2 py-1 font-mono text-[11px] text-amber-200"
                              />
                            </label>
                          </div>
                          <div>
                            <div className="mb-0.5 font-mono text-[10px] text-slate-400">
                              FLUX Visual Prompt (image_prompt)
                            </div>
                            <textarea
                              rows={2}
                              value={sc.image_prompt || ''}
                              onChange={(e) => handleUpdateSceneField(idx, 'image_prompt', e.target.value)}
                              className="w-full rounded-lg border border-white/[0.1] bg-[#0B1222] px-2.5 py-1.5 text-[11px] text-slate-300"
                            />
                          </div>
                        </div>
                      ) : (
                        <div className="flex items-center gap-2 text-[11px]">
                          <span className="shrink-0 font-mono text-sky-300">
                            Bubble ({sc.bubble?.character || 'Zink'}):
                          </span>
                          <input
                            type="text"
                            value={sc.bubble?.text || ''}
                            onChange={(e) => handleUpdateBubbleText(idx, e.target.value)}
                            className="flex-1 rounded-lg border border-white/[0.1] bg-[#0B1222] px-2.5 py-1 text-xs text-slate-200"
                          />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </CardSpotlight>
        </div>
      </div>
    </div>
  );
}
