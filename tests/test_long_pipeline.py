"""Offline long pipeline regressions. Never use channel credentials or production data writes."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from core import long_helpers as lh
from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.quota_ledger import YouTubeQuotaLedger
from tinygenius import long_runner as lr
from tinygenius.long_episode import series_fields, verify_facts
from tinygenius.long_renderer import phrases
from tinygenius.metadata_builder import build_long_upload_metadata


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.now = dt.datetime(2026, 12, 17, 16, tzinfo=dt.timezone.utc)
        self.ledger = CloudflareNeuronLedger(self.folder/"cf.json", neurons_per_image=200, now_fn=lambda: self.now)
        self.store = Mock()
        self.store.can_write.return_value = True
        self.save = Mock()
        self.ep = dict(episode_id=1, status="script_ready", story_override=dict(
            scenes=[dict(id=i, act=(i-1)//8+1) for i in range(1,25)]))
        lr.initialize(self.ep, self.now.date(), 8)
        self.limits = dict(available=50, reserve=0)

    def stage(self, store, eid, done):
        return {p.name: "https://example.org/"+p.name for p in done.values()}

    def batch(self, generate):
        with patch.object(lr.media, "generate_cloudflare_scene_image", side_effect=generate), \
             patch.object(lr.media, "has_scene_visual_detail", side_effect=lambda p:p.exists()), \
             patch.object(lh, "upload_staged_pngs_to_supabase", side_effect=self.stage):
            return lr.prep_batch(self.ep, self.folder, self.ledger, self.store, self.limits, self.save)

    def draw(self, ep, scene, path, **kwargs):
        path.touch()
        return True

    def test_days(self):
        for days, cap in enumerate([24,12,8,6], 1):
            with self.subTest(days=days):
                for sid in range(1,25):
                    lr.png(self.folder,sid).unlink(missing_ok=True)
                self.ep = dict(episode_id=1, status="script_ready", story_override=self.ep["story_override"])
                lr.initialize(self.ep, self.now.date(), cap)
                self.assertEqual(self.ep["prep_days_needed"],days)
                for i in range(days):
                    self.batch(self.draw)
                    self.assertIn("Already", self.batch(self.draw))
                    self.assertEqual(self.ep["prep_day_index"], i+1)
                    self.now += dt.timedelta(days=1)
                self.assertFalse(lh.next_scenes_batch(self.ep, 1))
                self.assertEqual(len(self.ep["staged_scenes_urls"]),24)
                self.assertFalse(set(self.ep["broll_scenes"]) & set(self.ep["rendered_scene_ids"]))

    def test_empty_attempt_can_retry_same_day(self):
        self.batch(lambda *args, **kwargs: False)
        self.assertFalse(self.ep.get("last_prep_utc_date"))
        self.batch(self.draw)
        self.assertEqual(self.ep["scenes_done"], 8)

    def test_failed_storage_does_not_advance(self):
        self.stage = lambda *args: {}
        with self.assertRaisesRegex(RuntimeError, "persistent storage"):
            self.batch(self.draw)
        self.assertEqual(self.ep["scenes_done"], 0)
        self.assertFalse(self.ep.get("last_prep_utc_date"))

    def test_partial(self):
        def draw(ep, sc, path, **kwargs):
            if sc["id"] == 4:
                raise RuntimeError("exhausted")
            return self.draw(ep, sc, path)
        with self.assertRaises(RuntimeError):
            self.batch(draw)
        self.assertEqual(self.ep["rendered_scene_ids"], [1,2,3])
        self.assertEqual(len(self.ep["staged_scenes_urls"]), 3)
        self.save.assert_called_once()
        self.now += dt.timedelta(days=2)
        self.batch(self.draw)
        self.assertEqual(self.ep["scheduled_date"], "2026-12-21")

    def test_reserve(self):
        self.limits["reserve"] = 48
        self.batch(self.draw)
        self.assertEqual(self.ledger.remaining_images(), 48)
        self.assertEqual(self.ep["scenes_done"], 2)

    def test_backlog(self):
        shorts = [dict(status="generated",scheduled_date="2026-12-16"),
                  dict(status="pending",scheduled_date="2026-12-17")]
        runner = SimpleNamespace(now=lambda:self.now, load_episodes=lambda **kw:dict(episodes=shorts),
            _uploads_done_today=lambda _:3, _yt_upload_need_units=lambda:1605,
            quota=YouTubeQuotaLedger(self.folder/"yt.json", now_fn=lambda:self.now))
        runner.cfg = SimpleNamespace(extra={}, paths=SimpleNamespace(data_dir=self.folder))
        runner.quota.record(7000,"other")
        limits = lr.budget(runner, shorts, self.ledger)
        self.assertTrue(limits["drain"])
        self.assertEqual(limits["reserve"],12)
        self.assertEqual(limits["yt_reserve"],3210)
        self.assertFalse(limits["yt_ok"])
        runner.plugin = SimpleNamespace(get_cloudflare_ledger=lambda:self.ledger)
        path = self.folder/"long_episodes.json"
        path.write_text('{"episodes":[]}')
        self.assertIn("deferred",lr.run_long_step(runner,dry_run=False))
        self.assertEqual(path.read_text(),'{"episodes":[]}')
        self.now += dt.timedelta(days=9)
        self.assertFalse(lr.budget(runner, shorts, self.ledger)["drain"])

    def test_retired_slots_excluded_from_long_backlog_reserve(self):
        active_slots = {
            "slot_1_0730": object(),
            "slot_2_1230": object(),
            "slot_4_1630": object(),
            "slot_5_1900": object(),
        }
        retired = [
            dict(status="pending", slot="slot_2_1030", scheduled_date="2026-12-16"),
            dict(status="pending", slot="slot_3_1330", scheduled_date="2026-12-17"),
            dict(status="generated", slot="slot_2_1030", scheduled_date="2026-12-16"),
            dict(status="generated", slot="slot_3_1330", scheduled_date="2026-12-17"),
            dict(status="generated", slot="bonus_2300", scheduled_date="2026-12-17"),
        ]
        runner = SimpleNamespace(
            now=lambda: self.now,
            load_episodes=lambda **kw: dict(episodes=retired),
            _uploads_done_today=lambda _: 3,
            _yt_upload_need_units=lambda: 1605,
            quota=YouTubeQuotaLedger(self.folder/"yt_retired.json", now_fn=lambda: self.now),
            cfg=SimpleNamespace(extra={}, slots=active_slots, daily_quota=4, paths=SimpleNamespace(data_dir=self.folder)),
        )
        limits = lr.budget(runner, retired, self.ledger)
        self.assertFalse(limits["drain"])
        self.assertEqual(limits["reserve"], 0)
        self.assertEqual(limits["yt_reserve"], 0)
        self.assertTrue(limits["yt_ok"])

        mixed = retired + [
            dict(status="generated", slot="slot_5_1900", scheduled_date="2026-12-17"),
            dict(status="pending", slot="slot_4_1630", scheduled_date="2026-12-17"),
        ]
        runner.load_episodes = lambda **kw: dict(episodes=mixed)
        limits_mixed = lr.budget(runner, mixed, self.ledger)
        self.assertTrue(limits_mixed["drain"])
        self.assertEqual(limits_mixed["reserve"], 12)
        self.assertEqual(limits_mixed["yt_reserve"], 3210)

    def test_catalog(self):
        for name in ("zinker","tinygenius"):
            self.assertTrue(lh.validate_long_catalog(Path(name)/"data/long_episodes.json")[0])
        path = self.folder/"long.json"
        path.write_text('{"episodes":[{"episode_id":1,"status":"invalid"}]}')
        self.assertFalse(lh.validate_long_catalog(path)[0])

    def test_metadata(self):
        story = self.ep["story_override"]
        story["chapters"] = ["Why", "How", "Quiz"]
        self.ep.update(title="#shorts " + "X"*120, media_attributions=[
            dict(source=s) for s in ["NASA", "Wikimedia Commons","Pexels","Pixabay"]])
        result = build_long_upload_metadata(self.ep, scenes_timing=[dict(start=i*10) for i in range(24)])
        self.assertEqual(len(result["youtube_title"]), 100)
        self.assertNotIn("#shorts", str(result).lower())
        for word in ["00:00 Why", "01:20 How", "02:40 Quiz", "Visual Credits:", "#NASA",
                     "#WikimediaCommons", "#Pexels", "#Pixabay", "#TinyGeniusTelugu"]:
            self.assertIn(word, result["youtube_description"])

    def test_title_tags_preserve_analytics_and_are_idempotent(self):
        from core.publishing.hashtags import tagged_title, strip_title_hashtags
        from tinygenius.metadata_builder import build_upload_metadata
        episode = dict(episode_id=210, title="The Chariot", series_key="devotional_stories",
                       topic_reference={"chapter": {"deity": "Sri Krishna"}})
        metadata = build_upload_metadata(episode)
        title = metadata["youtube_title"]
        self.assertTrue(title.endswith(" #KrishnaLeela #shorts"))
        self.assertIn("#BhagavataPurana", metadata["youtube_description"])
        self.assertEqual(tagged_title(title, "#KrishnaLeela", short=True), title)
        self.assertEqual(strip_title_hashtags(title), "The Chariot")
        self.assertLessEqual(len(tagged_title("word " * 100, "#MotionComic", short=True)), 100)

    def test_option_a_hashtag_caps_and_series_matching(self):
        from tinygenius.metadata_builder import build_upload_metadata
        from zinker.metadata_builder import build_long_episode_metadata, build_v2_metadata

        def _tags(text):
            return [w for w in str(text).split() if w.startswith("#")]

        tg_s = build_upload_metadata(
            dict(
                episode_id=1,
                title="Rama 02 | Vishwamitra Palukuta",
                series_key="devotional_stories",
                hook="Rama story hook?",
                takeaway="Kindness wins.",
            )
        )
        self.assertEqual(len(_tags(tg_s["youtube_description"])), 8)
        self.assertEqual(len(_tags(tg_s["instagram_caption"])), 5)
        self.assertNotIn("#shorts", [t.lower() for t in _tags(tg_s["instagram_caption"])])
        self.assertLessEqual(len(_tags(tg_s["facebook_caption"])), 6)
        self.assertNotIn("#shorts", [t.lower() for t in _tags(tg_s["facebook_caption"])])

        tg_l = build_long_upload_metadata(
            dict(title="Krishna Katha", series_key="devotional_stories", hook="Hook?", media_attributions=[]),
            story=dict(scenes=[dict(act=1), dict(act=2), dict(act=3)], chapters=["A", "B", "C"], facts=[]),
            scenes_timing=[dict(start=0), dict(start=60), dict(start=120)],
        )
        self.assertEqual(len(_tags(tg_l["youtube_description"])), 8)
        self.assertIn("#TeluguDevotional", _tags(tg_l["youtube_description"]))
        self.assertNotIn("#TeluguScience", _tags(tg_l["youtube_description"]))

        zk_s = build_v2_metadata(
            dict(episode_id=1, slot="afternoon_1430", title="The Quiet Dice", hook="A quiet roll."),
            dict(scenes=[]),
        )
        self.assertEqual(len(_tags(zk_s["youtube_description"])), 8)
        self.assertEqual(len(_tags(zk_s["instagram_caption"])), 5)
        self.assertNotIn("#ViralShorts", zk_s["youtube_description"])
        self.assertNotIn("#TrendingReels", zk_s["instagram_caption"])
        self.assertNotIn("#shorts", [t.lower() for t in _tags(zk_s["instagram_caption"])])
        self.assertLessEqual(len(_tags(zk_s["facebook_caption"])), 6)

        zk_l = build_long_episode_metadata(
            dict(episode_id=2, title="The Great Roommate Mix-up", hook="Wrong bag."),
            dict(scenes=[]),
        )
        self.assertEqual(len(_tags(zk_l["youtube_description"])), 8)
        self.assertEqual(len(_tags(zk_l["instagram_caption"])), 5)
        self.assertNotIn("#shorts", zk_l["youtube_description"].lower())
        self.assertNotIn("#shorts", zk_l["instagram_caption"].lower())

    def test_tg_short_hashtags_no_double_append_strip_inline_and_preserve_tail(self):
        from core.shared.youtube_core import clip_description
        from tinygenius.metadata_builder import (
            MAX_REELS_CAPTION_LEN,
            build_upload_metadata,
            format_saveable_reels_caption,
        )

        def _tags(text):
            return [w for w in str(text).split() if w.startswith("#")]

        # 1. Eight tags including #shorts prevents youtube_core double-append.
        tg_s = build_upload_metadata(
            dict(
                episode_id=101,
                title="Rama 02 | Vishwamitra Palukuta",
                series_key="devotional_stories",
                hook="Rama story hook?",
                takeaway="Kindness wins.",
            )
        )
        desc = tg_s["youtube_description"]
        self.assertIn("#shorts", desc.lower())
        yt_suffix = "#TeluguShorts #TeluguKids #Tenglish #shorts"
        uploaded_desc = (
            clip_description(desc, suffix=yt_suffix)
            if "#shorts" not in desc.lower()
            else clip_description(desc)
        )
        tags = _tags(uploaded_desc)
        self.assertEqual(tags, ["#TeluguShorts", "#TeluguKids", "#Tenglish", "#god", "#shorts", "#TeluguDevotional", "#BhaktiStories", "#TinyGeniusTelugu"])
        self.assertEqual(len(tags), len({t.lower() for t in tags}))

        # 2. Pre-populated description with inline + standalone old hashtags collapses to eight clean tags
        #    while preserving #fragment inside Bhagavata URLs.
        prepop = build_upload_metadata(
            dict(
                episode_id=2,
                title="Invention of Zero",
                series_key="indian_history_wonders",
                youtube_description=(
                    "0️⃣ Tiny Genius | Indian History\n"
                    "Before ancient India, how could you write 100?\n"
                    "#OldStandalone #ShouldDrop\n"
                    "Source: https://vedabase.io/en/library/sb/10/1/#verse1\n"
                    "Follow Tiny Genius for 2 curious mini-adventures every day (ages 4–10)! "
                    "#shorts #TinyGenius #KidsEducation #Aryabhata #InventionOfZero #IndianHistory"
                ),
            )
        )
        prepop_desc = prepop["youtube_description"]
        self.assertIn("https://vedabase.io/en/library/sb/10/1/#verse1", prepop_desc)
        self.assertIn("Follow Tiny Genius for 2 curious mini-adventures every day (ages 4–10)!", prepop_desc)
        self.assertNotIn("#Aryabhata", prepop_desc)
        self.assertNotIn("#OldStandalone", prepop_desc)
        self.assertEqual(
            _tags(prepop_desc),
            ["#TeluguShorts", "#TeluguKids", "#Tenglish", "#history", "#shorts", "#IndianHistory", "#TeluguStories", "#TinyGeniusTelugu"],
        )

        # 3. Long Telugu body (under 5000 chars but > 5000 UTF-8 bytes) preserves all eight hashtags.
        long_telugu_body = "తెలుగు కథ చందమామ " * 150  # ~2550 chars, >6000 UTF-8 bytes
        long_ep = build_upload_metadata(
            dict(
                episode_id=168,
                title="Long Telugu Story",
                series_key="devotional_stories",
                hook=long_telugu_body,
                takeaway=long_telugu_body,
                youtube_description=long_telugu_body,
                instagram_caption="తెలుగు కథ " * 300 + "\n\n#OldIg #ShouldReplace",
                topic_reference={
                    "url": "https://vedabase.io/en/library/sb/10/1/#main",
                    "chapter": {"library": True, "canto": 10, "source_chapter": 1, "segment": 1, "segments": 3},
                },
            )
        )
        long_desc = long_ep["youtube_description"]
        self.assertLessEqual(len(long_desc), 5000)
        self.assertLessEqual(len(long_desc.encode("utf-8")), 4950)
        self.assertEqual(clip_description(long_desc), long_desc)
        self.assertIn("Bhagavata Purana · 10.1 · Part 1/3 · https://vedabase.io/en/library/sb/10/1/#main", long_desc)
        self.assertEqual(
            _tags(long_desc),
            ["#TeluguShorts", "#TeluguKids", "#Tenglish", "#god", "#shorts", "#TeluguDevotional", "#BhaktiStories", "#TinyGeniusTelugu"],
        )
        self.assertLessEqual(len(long_ep["instagram_caption"]), MAX_REELS_CAPTION_LEN)
        self.assertEqual(len(_tags(long_ep["instagram_caption"])), 5)
        self.assertLessEqual(len(long_ep["facebook_caption"]), MAX_REELS_CAPTION_LEN)
        self.assertLessEqual(len(_tags(long_ep["facebook_caption"])), 6)
        self.assertGreaterEqual(len(_tags(long_ep["facebook_caption"])), 5)

        saved_cap = format_saveable_reels_caption(
            "A" * 2500 + "\n\n#TinyGeniusTelugu #TeluguReels #TeluguKids #god #Tenglish"
        )
        self.assertLessEqual(len(saved_cap), MAX_REELS_CAPTION_LEN)
        self.assertTrue(saved_cap.endswith("#TinyGeniusTelugu #TeluguReels #TeluguKids #god #Tenglish"))

    def test_subtitles(self):
        for n in range(3,40):
            text = " ".join(str(i) for i in range(n))
            self.assertTrue(all(3<=len(p.split())<=5 for p in phrases(text)))
            self.assertEqual(" ".join(phrases(text)), text)
        for n in range(1,7):
            self.assertEqual(series_fields(n)["use_mascot"], n>3)

    def test_sources(self):
        with patch("tinygenius.long_episode.ddg_text", return_value=[]):
            with self.assertRaises(ValueError):
                verify_facts({"queries":["space"]}, Mock())

    def test_staged_script(self):
        client = Mock()
        title = "Chandamama enduku merustundi?"
        outline = dict(title=title, chapters=["Moon", "Light", "Quiz"], queries=["Moon sunlight reflection", "Earth natural satellite"])
        quotes = ["The moon reflects light from the sun.", "Moonlight is reflected sunlight.",
                  "The Moon goes around Earth.", "The Moon is Earth's natural satellite."]
        rows = [dict(title="Moon", body=q, href=f"https://source{i}.example/moon")
                for i,q in enumerate(quotes)]
        facts = dict(facts=[dict(source=i, claim=q, quote=q) for i,q in enumerate(quotes)])
        def act_story(n):
            scenes = []
            for j in range(8):
                count = 2 if n == 1 and j == 0 else 4
                scenes.append(dict(title="Moon", narration=("మన చందమామ ఎలా వెలుగు ఇస్తుంది " * count).strip()+"?",
                    subtitle_tenglish=("mana moon ela velugu istundi " * count).strip()+"?"))
            return dict(scenes=scenes, quiz="How does it glow?", cheat_sheet=["Sunlight","Moonlight"])
        def act_visuals(n):
            return dict(scenes=[
                dict(id=j+1, image_query="moon from earth",
                     visual_prompt=f"Wide view of the moon above Earth during act {n} beat {j+1}")
                for j in range(8)
            ])
        client.generate_json.side_effect = [(r,"offline") for r in [
            dict(outline, title="Sunlight and earth"), outline, facts,
            act_story(1), act_visuals(1),
            act_story(2), act_visuals(2),
            act_story(3), act_visuals(3),
            {"verified":True},
        ]]
        with patch("tinygenius.long_episode.ddg_text",return_value=rows):
            ep = lr.generate_long_episode(client, 3, [dict(title="Sunlight and earth")], [])
        self.assertEqual(ep["title"], title)
        self.assertFalse(ep["use_mascot"])
        self.assertGreaterEqual(ep["critic_score"],85)
        self.assertEqual(ep["word_count"],470)
        self.assertEqual(len(client.generate_json.call_args_list), 10)
        for call in client.generate_json.call_args_list:
            prompt = call.args[0]
            system = call.kwargs["system_prompt"]
            writing = "Write act " in prompt
            illustrating = "Illustrate act " in prompt
            self.assertEqual("everyday Telugu" in system, writing)
            self.assertEqual("traditional story" in system, writing)
            if writing:
                self.assertEqual(call.kwargs["max_tokens"], 2800)
                self.assertEqual(call.kwargs["expect_type"], dict)
                self.assertIn('{"scenes": [...]', prompt)
            elif illustrating:
                self.assertEqual(call.kwargs["max_tokens"], 1800)
            elif "Use only evidence below." in prompt:
                self.assertEqual(call.kwargs["max_tokens"], 2600)
            else:
                self.assertEqual(call.kwargs["max_tokens"], 1250)
            if "Use only evidence below." in prompt:
                self.assertEqual(call.kwargs["expect_type"], (dict, list))
                self.assertIn('{"facts": [{"source": 0', prompt)
            if illustrating:
                self.assertIn("storyboard illustrator", system)
                self.assertNotIn("everyday Telugu", system)
        scenes = ep["story_override"]["scenes"]
        self.assertEqual(len(scenes), 24)
        self.assertIn("act 1 beat 1", scenes[0]["visual_prompt"])
        self.assertIn("act 2 beat 4", scenes[11]["visual_prompt"])
        self.assertIn("act 3 beat 8", scenes[23]["visual_prompt"])
        self.run_three_days(ep)

    def test_long_illustrator_maps_explicit_ids_and_retries_forbidden_prop(self):
        from tinygenius.long_episode import _illustrate_long_act
        client = Mock()
        bad = dict(scenes=[
            dict(id=9-i, image_query="sacred lamp", visual_prompt="Warm lamp beside a modern smartphone screen")
            for i in range(1, 9)
        ])
        good = dict(scenes=[
            dict(id=9-i, image_query=f"lamp beat {9-i}", visual_prompt=f"Gentle golden oil lamp scene {9-i}")
            for i in range(1, 9)
        ])
        client.generate_json.side_effect = [(bad, "offline"), (good, "offline")]
        act_scenes = [dict(title=f"Beat {i}", narration="చిన్ని దీపం మెల్లగా వెలిగింది.") for i in range(1, 9)]
        visuals = _illustrate_long_act(
            client,
            ep=dict(title="Deepam katha"),
            category="devotional",
            act=1,
            act_scenes=act_scenes,
            previous_visuals=[],
        )
        self.assertEqual(len(client.generate_json.call_args_list), 2)
        self.assertIn("forbidden_devotional_prop_scene_1", client.generate_json.call_args_list[1].args[0])
        self.assertEqual(visuals[0], ("lamp beat 1", "Gentle golden oil lamp scene 1"))
        self.assertEqual(visuals[7], ("lamp beat 8", "Gentle golden oil lamp scene 8"))

    def test_long_illustrator_fallback_preserves_locked_story(self):
        import io
        from contextlib import redirect_stdout
        from tinygenius.long_episode import _illustrate_long_act
        client = Mock()
        client.generate_json.side_effect = [(None, "offline"), ({}, "offline")]
        act_scenes = [dict(title=f"Moon clue {i}", narration="చందమామ మెల్లగా వెలిగింది.") for i in range(1, 9)]
        buf = io.StringIO()
        with redirect_stdout(buf):
            visuals = _illustrate_long_act(
                client,
                ep=dict(title="Chandamama"),
                category="space",
                act=2,
                act_scenes=act_scenes,
                previous_visuals=["Wide starry sky"],
            )
        self.assertEqual(len(visuals), 8)
        self.assertTrue(all(q and p for q, p in visuals))
        self.assertIn("::warning::long_illustrator_fallback act=2 reason=incomplete_scene_count", buf.getvalue())

    def test_verify_facts_wrapper_bare_array_normalization_and_retry(self):
        rows = [
            dict(
                title="Moon 1",
                body="The Moon\u2019s surface reflects sunlight toward Earth\nacross space.",
                href="https://source0.example/moon",
            ),
            dict(
                title="Moon 2",
                body='NASA calls it "Earth\u2019s natural satellite" in lunar guides.',
                href="https://source1.example/moon",
            ),
            dict(
                title="Moon 3",
                body="The Moon orbits Earth roughly once every twenty seven days.",
                href="https://source2.example/moon",
            ),
            dict(
                title="Moon 4",
                body="Lunar craters were formed by ancient asteroid impacts long ago.",
                href="https://source3.example/moon",
            ),
        ]
        bare_list = [
            dict(source="0", claim="Reflects sunlight", quote="Moon's surface reflects  sunlight toward Earth across space."),
            dict(source="1", claim="Natural satellite", quote="\u201cEarth's natural satellite\u201d in lunar guides."),
            dict(source=2, claim="Orbits Earth", quote="Moon orbits Earth roughly once every twenty seven days."),
            dict(source=3, claim="Impact craters", quote="Lunar craters were formed by ancient asteroid impacts"),
        ]
        with patch("tinygenius.long_episode.ddg_text", return_value=rows):
            ask_bare = Mock(return_value=bare_list)
            facts = verify_facts({"queries": ["moon facts"]}, ask_bare)
            self.assertEqual(len(facts), 4)
            self.assertEqual(len({f["url"] for f in facts}), 4)
            self.assertIn('{"facts": [{"source": 0', ask_bare.call_args.args[0])

            # Reject booleans, negative strings, floats, and non-ASCII digits while accepting wrapped dicts
            bad_indices = [
                dict(source=True, claim="bool idx", quote=rows[0]["body"]),
                dict(source="0.0", claim="float str", quote=rows[1]["body"]),
                dict(source="-1", claim="neg str", quote=rows[2]["body"]),
                dict(source="\u0660", claim="arabic digit", quote=rows[0]["body"]),
                # Duplicate of quote 0 differing only in curly quote / whitespace -> only 1 unique
                dict(source=0, claim="dup", quote="Moon's   surface reflects sunlight toward Earth across space."),
            ]
            ask_retry = Mock(side_effect=[{"facts": 42}, {"facts": bare_list}])
            facts_after_nonlist = verify_facts({"queries": ["moon facts"]}, ask_retry)
            self.assertEqual(len(facts_after_nonlist), 4)
            self.assertEqual(ask_retry.call_count, 2)
            self.assertIn("Previous output defect:", ask_retry.call_args_list[1].args[0])

            ask_too_few = Mock(side_effect=[{"facts": bad_indices}, {"facts": bare_list}])
            facts_after_retry = verify_facts({"queries": ["moon facts"]}, ask_too_few)
            self.assertEqual(len(facts_after_retry), 4)
            self.assertEqual(ask_too_few.call_count, 2)
            self.assertIn("only 1 unique verified quotes", ask_too_few.call_args_list[1].args[0])

            # Two consecutive non-list responses raise ValueError (not TypeError)
            with self.assertRaisesRegex(
                ValueError,
                r"^Insufficient grounded facts \(sources=4, raw=0, bad_idx=0, mismatch=0, short=0, quotes=0, urls=0\)$",
            ):
                verify_facts({"queries": ["moon facts"]}, Mock(return_value={"facts": 42}))

    def test_is_unsafe_educational_text_preserves_safety(self):
        from core import topics
        from core.shared.web_search import is_unsafe_educational_text, is_unsafe_headline

        safe_encyclopedic = (
            "The Kurukshetra War is described in the Mahabharata War epic.",
            "The temple has held religious significance across world religions.",
            "Legends describe liberation from the cycle of birth and death.",
            "Stories recall offerings before a sacred fire, yajna fire, and altar fire.",
        )
        for sample in safe_encyclopedic:
            with self.subTest(sample=sample):
                self.assertTrue(is_unsafe_headline(sample))
                self.assertFalse(is_unsafe_educational_text(sample, devotional=False))
                self.assertFalse(is_unsafe_educational_text(sample, devotional=True))

        # Standalone religion/religious allowed only when devotional=True and free of danger terms
        self.assertTrue(is_unsafe_headline("Hinduism is an ancient religion of India."))
        self.assertTrue(is_unsafe_educational_text("Hinduism is an ancient religion of India.", devotional=False))
        self.assertFalse(is_unsafe_educational_text("Hinduism is an ancient religion of India.", devotional=True))
        self.assertFalse(is_unsafe_educational_text("The tradition has religious festivals.", devotional=True))

        still_blocked = (
            "A city war erupts tonight.",
            "Suspect held by police.",
            "Forest fire damages homes.",
            "His sudden death shocked fans.",
            "Communal clash over religion breaks out.",
            "Riot linked to religion reported.",
            "Protest over religion turns loud.",
            "Political row about religion intensifies.",
            "Terror attack near religion center.",
            "Murder and violence linked to religion.",
        )
        for sample in still_blocked:
            with self.subTest(blocked=sample):
                self.assertTrue(is_unsafe_educational_text(sample, devotional=True))
                self.assertTrue(is_unsafe_educational_text(sample, devotional=False))

        wiki_rows = [
            dict(
                title="Krishna",
                body="Krishna is a major deity in Hindu mythology whose story includes the Kurukshetra War and has held religious significance.",
                href="https://en.wikipedia.org/?curid=16523",
            ),
            dict(
                title="Hindu mythology",
                body="Hindu mythology encompasses traditional narratives across ancient Sanskrit epics and Puranas.",
                href="https://en.wikipedia.org/?curid=99552",
            ),
        ]
        with patch("core.topics.source_rows", return_value=wiki_rows):
            # Strict Shorts/news fetch skips Krishna due to Kurukshetra War / held / religious
            self.assertEqual(
                [r["title"] for r in topics.fetch("devotional", set(), dt.date(2026, 12, 25))],
                ["Hindu mythology"],
            )
            # long_topic enables educational mode and includes/selects Krishna
            self.assertEqual(
                [r["title"] for r in topics.fetch("devotional", set(), dt.date(2026, 12, 25), educational=True)],
                ["Krishna", "Hindu mythology"],
            )
            picked = topics.long_topic("devotional", [], dt.date(2026, 12, 25))
            self.assertEqual(picked["title"], "Krishna")

    def test_verify_facts_casefold_source_index_topic_ref_and_counts(self):
        topic_ref = dict(
            title="Krishna",
            url="https://en.wikipedia.org/?curid=16523",
            angle=(
                "Krishna is described in the Kurukshetra War tradition. "
                "The shrine has held religious significance across world religions."
            ),
        )
        ddg_rows = [
            dict(
                title="Krishna Traditions",
                body="Worship centers on devotion and a sacred fire ritual. Tales speak of the cycle of birth and death.",
                href="https://www.britannica.com/topic/Krishna-Hindu-deity",
            ),
            # Duplicate host of topic_ref should be ignored
            dict(
                title="Duplicate Wiki",
                body="This wikipedia page should not duplicate the seeded host.",
                href="https://en.wikipedia.org/wiki/Krishna",
            ),
        ]
        ask = Mock(
            return_value={
                "facts": [
                    dict(
                        source=0,
                        claim="Epic tradition",
                        quote="krishna is described in the kurukshetra war tradition.",
                    ),
                    dict(
                        source=0,
                        claim="Historic significance",
                        quote="The Shrine Has Held Religious Significance Across World Religions.",
                    ),
                    dict(
                        source=1,
                        claim="Sacred fire ritual",
                        quote="WORSHIP CENTERS ON DEVOTION AND A SACRED FIRE RITUAL.",
                    ),
                    dict(
                        source=1,
                        claim="Cycle narrative",
                        quote="tales speak of the cycle of birth and death.",
                    ),
                ]
            }
        )
        with patch("tinygenius.long_episode.ddg_text", return_value=ddg_rows):
            facts = verify_facts(
                {"queries": ["Krishna mythology"]},
                ask,
                category="devotional",
                topic_reference=topic_ref,
            )
        self.assertEqual(len(facts), 4)
        self.assertEqual(len({f["url"] for f in facts}), 2)
        sent_sources = ask.call_args.args[1][1]
        self.assertEqual([s["source"] for s in sent_sources], [0, 1])
        self.assertEqual(sent_sources[0]["url"], topic_ref["url"])
        self.assertEqual(sent_sources[1]["url"], ddg_rows[0]["href"])

        # Non-devotional verify_facts still blocks standalone "religion"
        with patch(
            "tinygenius.long_episode.ddg_text",
            return_value=[
                dict(
                    title="Religion News",
                    body="A debate about religion in public schools today.",
                    href="https://a.example/1",
                ),
                dict(
                    title="Safe Science",
                    body="Sunlight travels through space and warms Earth every day.",
                    href="https://b.example/2",
                ),
            ],
        ):
            with self.assertRaisesRegex(ValueError, "Not enough independent sources"):
                verify_facts({"queries": ["sunlight"]}, Mock(), category="science")

        # Invalid topic_reference (http://, short, unsafe) is not seeded -> single host fails
        for bad_ref in (
            dict(title="Bad", url="http://en.wikipedia.org/?curid=1", angle="x" * 50),
            dict(title="Short", url="https://en.wikipedia.org/?curid=2", angle="Too short"),
            dict(
                title="Unsafe",
                url="https://en.wikipedia.org/?curid=3",
                angle="A communal riot and murder broke out near the station today.",
            ),
        ):
            with patch("tinygenius.long_episode.ddg_text", return_value=ddg_rows[:1]):
                with self.assertRaisesRegex(ValueError, "Not enough independent sources"):
                    verify_facts(
                        {"queries": ["Krishna mythology"]},
                        Mock(),
                        category="devotional",
                        topic_reference=bad_ref,
                    )

        # Numeric counts tracked in retry hint and raised ValueError without leaking raw text/URLs
        secret_quote = "PRIVATE_QUOTE_TEXT_NOT_TO_LEAK https://secret.example/x"
        attempt_1 = {
            "facts": [
                dict(source=0, claim="ok", quote="krishna is described in the kurukshetra war tradition."),
                dict(source=0, claim="dup", quote="Krishna is described in the Kurukshetra War tradition."),
                dict(source=9, claim="bad idx", quote="krishna is described in the kurukshetra war tradition."),
                dict(source=1, claim="mismatch", quote=secret_quote),
                dict(source=1, claim="short", quote="sacred fire"),
            ]
        }
        ask_fail = Mock(side_effect=[attempt_1, attempt_1])
        with patch("tinygenius.long_episode.ddg_text", return_value=ddg_rows[:1]):
            with self.assertRaises(ValueError) as ctx:
                verify_facts(
                    {"queries": ["Krishna mythology"]},
                    ask_fail,
                    category="devotional",
                    topic_reference=topic_ref,
                )
        retry_prompt = ask_fail.call_args_list[1].args[0]
        self.assertIn("sources=2, raw=5, bad_idx=1, mismatch=1, short=1, dup=1, missing_claim=0, quotes=1, urls=1", retry_prompt)
        msg = str(ctx.exception)
        self.assertEqual(
            msg,
            "Insufficient grounded facts (sources=2, raw=5, bad_idx=1, mismatch=1, short=1, quotes=1, urls=1)",
        )
        self.assertNotIn("PRIVATE_QUOTE_TEXT_NOT_TO_LEAK", msg)
        self.assertNotIn("https://", msg)
        self.assertNotIn("britannica", msg)

        # generate_long_episode forwards category and topic_reference to verify_facts
        client = Mock()
        outline = dict(title="Krishna enduku prasiddhudu?", chapters=["A", "B", "C"], queries=["Krishna mythology tradition", "Krishna Bhagavad Gita"])
        client.generate_json.side_effect = [(outline, "offline")]
        with patch("core.topics.long_topic", return_value=topic_ref), \
             patch("tinygenius.long_episode.verify_facts", side_effect=ValueError("stop")) as vf:
            with self.assertRaisesRegex(ValueError, "stop"):
                lr.generate_long_episode(client, 9, [], [], day=dt.date(2026, 12, 25))
        self.assertEqual(vf.call_args.kwargs["category"], "devotional")
        self.assertEqual(vf.call_args.kwargs["topic_reference"], topic_ref)

    def test_generate_long_episode_outline_guards_and_bare_array_facts(self):
        client = Mock()
        title = "Chandamama enduku merustundi?"
        good_outline = dict(title=title, chapters=["Moon", "Light", "Quiz"], queries=["Moon sunlight reflection", "Earth natural satellite"])
        quotes = [
            "The moon reflects light from the sun.",
            "Moonlight is reflected sunlight.",
            "The Moon goes around Earth.",
            "The Moon is Earth's natural satellite.",
        ]
        rows = [dict(title="Moon", body=q, href=f"https://source{i}.example/moon") for i, q in enumerate(quotes)]
        bare_facts = [dict(source=str(i), claim=q, quote=q) for i, q in enumerate(quotes)]
        bad_outlines = [
            {"title": 123, "chapters": ["A", "B", "C"], "queries": ["Moon"]},
            {"title": title, "chapters": "not-a-list", "queries": ["Moon"]},
            {"title": title, "chapters": ["A", "B", "C"], "queries": ["Moon", 99]},
        ]
        client.generate_json.side_effect = [(r, "offline") for r in bad_outlines]
        with self.assertRaisesRegex(ValueError, "No unique outline"):
            lr.generate_long_episode(client, 3, [], [])

        client.generate_json.reset_mock()
        def act_story(n):
            scenes = []
            for j in range(8):
                count = 2 if n == 1 and j == 0 else 4
                scenes.append(dict(
                    title="Moon",
                    narration=("మన చందమామ ఎలా వెలుగు ఇస్తుంది " * count).strip() + "?",
                    subtitle_tenglish=("mana moon ela velugu istundi " * count).strip() + "?",
                ))
            return dict(scenes=scenes, quiz="How does it glow?", cheat_sheet=["Sunlight", "Moonlight"])
        def act_visuals(n):
            return dict(scenes=[
                dict(id=j + 1, image_query="moon from earth",
                     visual_prompt=f"Wide view of the moon above Earth during act {n} beat {j+1}")
                for j in range(8)
            ])
        client.generate_json.side_effect = [(r, "offline") for r in [
            {"title": title, "chapters": ["A", "B", "C"], "queries": "bad"},
            good_outline,
            bare_facts,
            act_story(1), act_visuals(1),
            act_story(2), act_visuals(2),
            act_story(3), act_visuals(3),
            {"verified": True},
        ]]
        with patch("tinygenius.long_episode.ddg_text", return_value=rows):
            ep = lr.generate_long_episode(client, 3, [], [])
        self.assertEqual(ep["title"], title)
        verify_call = client.generate_json.call_args_list[2]
        self.assertEqual(verify_call.kwargs["expect_type"], (dict, list))
        self.assertEqual(verify_call.kwargs["max_tokens"], 2600)

    def test_llm_router_structural_warnings_and_tuple_expect_type(self):
        from core.shared import ai_quota as q
        from core.shared.llm_router import LLMClient, LLMConfig

        secret = "SUPER_SECRET_RAW_PAYLOAD_https://example.invalid/token=xyz"
        client = LLMClient(LLMConfig(groq_api_key="groq-test-key", gemini_api_key="gem-test-key"))

        # Tuple expect_type=(dict, list) accepts bare JSON array from Groq
        groq_list = Mock(status_code=200, ok=True)
        groq_list.json.return_value = {"choices": [{"message": {"content": '[{"a": 1}]'}, "finish_reason": "stop"}]}
        with patch.object(q, "post", return_value=groq_list):
            parsed, origin = client.generate_json("hi", expect_type=(dict, list))
        self.assertEqual(parsed, [{"a": 1}])
        self.assertTrue(origin.startswith("groq:"))

        # Wrong-type on Groq + unparseable non-truncated Gemini emit structural-only warnings (no raw text)
        groq_wrong = Mock(status_code=200, ok=True)
        groq_wrong.json.return_value = {"choices": [{"message": {"content": f'["{secret}"]'}, "finish_reason": "stop"}]}
        gem_bad = Mock(status_code=200, ok=True)
        gem_bad.json.return_value = {
            "candidates": [{
                "finishReason": "STOP",
                "content": {"parts": [{"text": f"unparseable {secret}"}]},
            }]
        }
        with patch.object(q, "post", side_effect=[groq_wrong, gem_bad]), \
             self.assertLogs("core.llm_router", level="WARNING") as logs:
            parsed, origin = client.generate_json("hi", expect_type=dict, max_tokens=1250)
        self.assertIsNone(parsed)
        self.assertEqual(origin, "none")
        self.assertEqual(client.last_json_error(), "parse_failed")
        joined = "\n".join(logs.output)
        self.assertIn("got=list", joined)
        self.assertIn("expected=dict", joined)
        self.assertIn("JSON parse failed", joined)
        self.assertNotIn(secret, joined)
        self.assertNotIn("https://", joined)

        # Gemini MAX_TOKENS is rejected (never returned as partial JSON) and emits truncation warning
        gem_trunc = Mock(status_code=200, ok=True)
        gem_trunc.json.return_value = {
            "candidates": [{
                "finishReason": "MAX_TOKENS",
                "content": {"parts": [{"text": f'{{"partial": "{secret}"'}]},
            }]
        }
        with patch.object(q, "post", side_effect=[groq_wrong, gem_trunc, gem_trunc, gem_trunc]), \
             self.assertLogs("core.llm_router", level="WARNING") as logs_trunc:
            parsed, origin = client.generate_json("hi", expect_type=dict, max_tokens=1250)
        self.assertIsNone(parsed)
        self.assertEqual(origin, "none")
        self.assertEqual(client.last_json_error(), "truncated")
        joined_trunc = "\n".join(logs_trunc.output)
        self.assertIn("finishReason=MAX_TOKENS", joined_trunc)
        self.assertNotIn(secret, joined_trunc)
        self.assertNotIn("https://", joined_trunc)

    def test_missing_json_reports_stage_and_retries_once(self):
        from core.ci.private_run import diagnostic
        client = Mock()
        outline = dict(title="Chandamama enduku merustundi?", chapters=["A", "B", "C"], queries=["Moon sunlight reflection", "Earth natural satellite"])
        client.generate_json.side_effect = [(None, "offline"), (None, "offline")]
        with self.assertRaises(ValueError) as ctx:
            lr.generate_long_episode(client, 3, [], [])
        self.assertEqual(str(ctx.exception), "Deep dive generation deferred: missing JSON (outline:empty)")
        self.assertEqual(diagnostic("ValueError: " + str(ctx.exception)),
                         {"reason": "Deep dive generation deferred: missing JSON (outline:empty)"})
        self.assertEqual(
            diagnostic("::warning::long_illustrator_fallback act=1 reason=incomplete_scene_count"),
            {"warning": "long_illustrator_fallback", "act": 1, "reason": "incomplete_scene_count"},
        )
        # Retry recovers on second call when first returns empty JSON
        client.generate_json.reset_mock()
        client.generate_json.side_effect = [(None, "offline"), (outline, "offline")]
        with patch("tinygenius.long_episode.verify_facts", side_effect=ValueError("stop")):
            with self.assertRaisesRegex(ValueError, "stop"):
                lr.generate_long_episode(client, 3, [], [])
        self.assertEqual(len(client.generate_json.call_args_list), 2)

    def run_three_days(self, ep):
        path = self.folder/"long_episodes.json"
        path.write_text('{"episodes":[]}')
        runner = Mock()
        runner.cfg.extra = {}
        runner.cfg.paths.data_dir = runner.cfg.paths.output_dir = self.folder
        runner.cfg.min_gap_minutes = 150
        runner.plugin.get_cloudflare_ledger.return_value = self.ledger
        runner.now.side_effect = lambda:self.now
        runner.load_episodes.return_value = dict(episodes=[])
        runner._uploads_done_today.return_value = 3
        runner._yt_upload_need_units.return_value = 1605
        runner.store.can_write.return_value = False
        runner._find_existing_youtube_upload.return_value = None
        runner.yt.upload_long_video.return_value = {"video_id":"offline"}
        timing = [dict(start=10*i, end=10*i+10) for i in range(24)]
        def render(ep, assets, audio, folder, **kwargs):
            master, thumb = folder/"deep_dive.mp4", folder/"thumbnail.png"
            master.touch()
            thumb.touch()
            return master,thumb
        with patch.object(lr, "generate_long_episode",return_value=ep), \
             patch.object(lh, "restore_staged_pngs_from_supabase"), \
             patch.object(lh, "upload_staged_pngs_to_supabase", side_effect=lambda store, eid, files: {
                 path.name: f"https://storage.invalid/{eid}/{path.name}" for path in files.values()
             }), \
             patch.object(lr, "LLMClient"), \
             patch.object(lr.media, "generate_cloudflare_scene_image", side_effect=self.draw) as flux, \
             patch.object(lr.media, "has_scene_visual_detail", side_effect=lambda p:p.exists()), \
             patch.object(lr, "collect_assets"), patch.object(lr,"render_long_episode",side_effect=render), \
             patch.object(lr,"synthesize_long_audio",return_value=dict(scenes_timing=timing,total_duration=240)), \
             patch.object(lh,"verify_16x9_video",return_value=(True,"ok")):
            for day in range(2):
                lr.run_long_step(runner,dry_run=False)
                runner.yt.upload_long_video.assert_not_called()
                self.now += dt.timedelta(days=1)
            result = lr.run_long_step(runner,dry_run=False)
            self.assertEqual(result["status"],"uploaded")
            self.assertEqual(flux.call_count,24)
            lr.run_long_step(runner,dry_run=False,ep_id=ep["episode_id"])
            runner.yt.upload_long_video.assert_called_once()
            self.assertTrue(lh.validate_long_catalog(path)[0])

    def test_landscape_request(self):
        with patch.object(lr.media, "_get_setting", return_value="offline"), \
             patch.object(lr.media, "call_cloudflare_flux_image",return_value=None) as request:
            lr.media.generate_cloudflare_scene_image({}, {}, self.folder/"photo.png", aspect="16:9")
            args = request.call_args.kwargs
            self.assertEqual((args["width"],args["height"]),(1344,768))
            self.assertIn("flux-2-klein-4b",args["model"])
            lr.media.generate_cloudflare_scene_image({}, {}, self.folder/"photo.png")
            args = request.call_args.kwargs
            self.assertEqual((args["width"],args["height"]),(768,1344))

    def test_audio(self):
        from tinygenius.generate_audio import SAMPLE_RATE, synthesize_long_audio
        from tinygenius import episode_generator as eg
        self.ep.update(title="Moon", **series_fields(3))
        self.ep["story_override"]["quiz_scene_id"] = 12
        def act(*args, **kwargs):
            return np.ones(64*SAMPLE_RATE, np.float32)*.1, [], "fake", "", list(range(0,65,8))
        with patch.object(eg, "_apply_voice_and_edge_tts", side_effect=act) as synth, \
             patch.object(eg, "_atempo", side_effect=AssertionError), \
             patch("tinygenius.generate_audio.build_background_music",
                   return_value=np.zeros((195*SAMPLE_RATE,2),np.float32)):
            result = synthesize_long_audio(self.ep, self.folder)
        self.assertEqual(synth.call_count,3)
        self.assertEqual(result["total_duration"],195)
        self.assertEqual(result["scenes_timing"][12]["start"],99)
        self.assertTrue(Path(result["mixed_wav_path"]).exists())

    def test_verify_facts_normalizes_www_and_mobile_hosts(self):
        from tinygenius.long_episode import _normalize_host
        self.assertEqual(_normalize_host("https://www.example.com/a"), "example.com")
        self.assertEqual(_normalize_host("https://m.example.com/b"), "example.com")
        self.assertEqual(_normalize_host("https://en.m.wikipedia.org/wiki/Moon"), "wikipedia.org")
        self.assertEqual(_normalize_host("https://en.wikipedia.org/?curid=1"), "wikipedia.org")
        rows = [
            dict(title="A", body="The Moon reflects sunlight toward Earth every night.", href="https://www.example.com/1"),
            dict(title="B", body="Lunar orbits repeat roughly every twenty seven days.", href="https://example.com/2"),
        ]
        with patch("tinygenius.long_episode.ddg_text", return_value=rows):
            with self.assertRaisesRegex(ValueError, "Not enough independent sources"):
                verify_facts({"queries": ["moon"]}, Mock())

    def test_nested_act_repairs_only_the_invalid_scene(self):
        from tinygenius.long_video.acts import normalize_act_response, _repair_field, _validate_long_act_part
        rows = [dict(narration="మన చంద్రుడు ఎలా మెరుస్తాడు", subtitle_tinglish="mana chandrudu ela merustaadu") for _ in range(8)]
        rows[2]["narration"] = "Wait!"
        part = normalize_act_response({"act_2": {"scenes": rows, "quiz_question": "Why?"}}, 2)
        _, defect = _validate_long_act_part(part, 2)
        _, _, apply = _repair_field(part, 2, defect, [])
        self.assertIsNone(_validate_long_act_part(apply({"scenes": []}), 2)[0])
        updated = apply({"scenes": [part["scenes"][0]]})
        self.assertIsNone(_validate_long_act_part(updated, 2)[1])
        self.assertEqual(updated["scenes"][3:], part["scenes"][3:])
        self.assertEqual(part["scenes"][2]["narration"], "Wait!")

    def test_generate_long_episode_retries_malformed_act_before_illustrating(self):
        client = Mock()
        title = "Chandamama enduku merustundi?"
        outline = dict(title=title, chapters=["Moon", "Light", "Quiz"], queries=["Moon sunlight reflection", "Earth natural satellite"])
        quotes = [
            "The moon reflects light from the sun.",
            "Moonlight is reflected sunlight.",
            "The Moon goes around Earth.",
            "The Moon is Earth's natural satellite.",
        ]
        rows = [dict(title="Moon", body=q, href=f"https://source{i}.example/moon") for i, q in enumerate(quotes)]
        facts = dict(facts=[dict(source=i, claim=q, quote=q) for i, q in enumerate(quotes)])
        def act_story(n, *, drop_sub=False, drop_quiz=False):
            scenes = []
            for j in range(8):
                count = 2 if n == 1 and j == 0 else 4
                sc = dict(
                    title="Moon",
                    narration=("మన చందమామ ఎలా వెలుగు ఇస్తుంది " * count).strip() + "?",
                    subtitle_tenglish=("mana moon ela velugu istundi " * count).strip() + "?",
                )
                if drop_sub and j == 0:
                    sc.pop("subtitle_tenglish")
                scenes.append(sc)
            out = dict(scenes=scenes, cheat_sheet=["Sunlight", "Moonlight"])
            if not drop_quiz:
                out["quiz"] = "How does it glow?"
            return out
        def act_visuals(n):
            return dict(scenes=[
                dict(id=j + 1, image_query="moon from earth",
                     visual_prompt=f"Wide view of the moon above Earth during act {n} beat {j+1}")
                for j in range(8)
            ])
        client.generate_json.side_effect = [(r, "offline") for r in [
            outline, facts,
            act_story(1, drop_sub=True), {"subtitle_tenglish": "mana moon ela velugu istundi"}, act_visuals(1),
            act_story(2, drop_quiz=True), {"quiz": "How does it glow?"}, act_visuals(2),
            act_story(3), act_visuals(3),
            {"verified": True},
        ]]
        with patch("tinygenius.long_episode.ddg_text", return_value=rows):
            ep = lr.generate_long_episode(client, 3, [], [])
        self.assertEqual(ep["title"], title)
        self.assertIn("scene_1_missing_subtitle_tenglish", client.generate_json.call_args_list[3].args[0])
        self.assertIn("missing_quiz", client.generate_json.call_args_list[6].args[0])
        for idx in (3, 6):
            self.assertEqual(client.generate_json.call_args_list[idx].kwargs["max_tokens"], 512)

    def test_repair_preserves_narration_and_rejects_other_defects(self):
        from tinygenius.long_episode import _repair_field, _validate_long_act_part, _validate_resumed_act
        scene = dict(narration="మన చంద్రుడు ఎలా మెరుస్తాడు", subtitle_tenglish="mana chandrudu ela merustaadu")
        part = {"scenes": [dict(scene) for _ in range(8)]}
        previous = [dict(narration="word " * 20) for _ in range(16)]
        _, _, apply = _repair_field(part, 3, "invalid_cheat_sheet", previous)
        patched = apply({"cheat_sheet": ["Light", "Moon"], "scenes": []})
        self.assertEqual(patched["scenes"], part["scenes"])
        self.assertNotIn("cheat_sheet", part)
        self.assertIsNone(_validate_long_act_part(apply({}), 3)[0])
        part["scenes"][0].pop("subtitle_tenglish")
        self.assertIsNone(_repair_field(part, 2, "scene_1_missing_subtitle_tenglish", []))
        part["scenes"][0] = dict(scene, narration="English text only")
        self.assertIsNone(_validate_long_act_part(part, 1)[0])
        for row in part["scenes"]:
            row.update(image_query="moon", visual_prompt="moon")
        self.assertIsNone(_validate_resumed_act(part, 1))

    def test_long_metadata_utf8_clips_preserving_hashtags(self):
        long_hook = "చందమామ రహస్యం " * 200  # > 5000 UTF-8 bytes
        result = build_long_upload_metadata(
            dict(title="Moon", series_key="science_mysteries", hook=long_hook, media_attributions=[]),
            story=dict(scenes=[dict(act=1), dict(act=2), dict(act=3)], chapters=["A", "B", "C"], facts=[]),
            scenes_timing=[dict(start=0), dict(start=60), dict(start=120)],
        )
        desc = result["youtube_description"]
        self.assertLessEqual(len(desc.encode("utf-8")), 4950)
        self.assertTrue(desc.endswith("#TinyGeniusTelugu #TeluguEducation #TeluguKids #Tenglish #TeluguLearning #TeluguVideos"))

    def test_long_runner_drops_dead_staged_art_and_force_rerenders(self):
        ep = dict(
            self.ep,
            title="Moon",
            critic_score=95,
            **series_fields(4),
            rendered_scene_ids=[1, 2],
            scenes_done=2,
            staged_scenes_urls={"scene_001.png": "https://bad.invalid/1", "scene_002.png": "https://bad.invalid/2"},
        )
        path = self.folder / "long_episodes.json"
        path.write_text(__import__("json").dumps({"episodes": [ep]}), encoding="utf8")
        runner = Mock()
        runner.cfg.extra = {}
        runner.cfg.paths.data_dir = runner.cfg.paths.output_dir = self.folder
        runner.cfg.min_gap_minutes = 150
        runner.cfg.setting.return_value = None
        runner.plugin.get_cloudflare_ledger.return_value = self.ledger
        runner.now.side_effect = lambda: self.now
        runner.load_episodes.return_value = dict(episodes=[])
        runner._uploads_done_today.return_value = 3
        runner._yt_upload_need_units.return_value = 1605
        runner.store.can_write.return_value = False
        with (
            patch.object(lr, "validate_story"),
            patch.object(lh, "restore_staged_pngs_from_supabase", return_value=0),
            patch.object(lr, "prep_batch", return_value="Batch checkpointed") as prep,
        ):
            r1 = lr.run_long_step(runner, ep_id=1, dry_run=False, mode="prep")
            r2 = lr.run_long_step(runner, ep_id=1, dry_run=False, mode="prep")
            r3 = lr.run_long_step(runner, ep_id=1, dry_run=False, mode="prep")
        self.assertEqual(r1, {"deferred": "Staged art restore incomplete"})
        self.assertEqual(r2, {"deferred": "Staged art restore incomplete"})
        self.assertEqual(r3["detail"], "Batch checkpointed")
        prep.assert_called_once()
        saved = __import__("json").loads(path.read_text(encoding="utf8"))["episodes"][0]
        self.assertEqual(saved["staged_scenes_urls"], {})
        self.assertEqual(saved["rendered_scene_ids"], [])

        # force=True re-renders even when status is video_ready and files exist
        folder = self.folder / "long" / "1"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "deep_dive.mp4").touch()
        (folder / "thumbnail.png").touch()
        ready_ep = dict(
            self.ep,
            title="Moon",
            critic_score=95,
            status="video_ready",
            scheduled_date=self.now.date().isoformat(),
            **series_fields(4),
            rendered_scene_ids=list(range(1, 25)),
            scenes_done=24,
            staged_scenes_urls={},
        )
        path.write_text(__import__("json").dumps({"episodes": [ready_ep]}), encoding="utf8")
        with (
            patch.object(lr, "validate_story"),
            patch.object(lr.media, "has_scene_visual_detail", return_value=True),
            patch.object(lh, "restore_staged_pngs_from_supabase", return_value=0),
            patch.object(lh, "check_cross_channel_gap", return_value=(True, "")),
            patch.object(lr, "collect_assets", return_value={}),
            patch.object(lr, "synthesize_long_audio", return_value=dict(scenes_timing=[dict(start=0, end=10)] * 24, total_duration=240)),
            patch.object(lr, "render_long_episode", return_value=(folder / "deep_dive.mp4", folder / "thumbnail.png")) as render_fn,
            patch.object(lh, "verify_16x9_video", return_value=(True, "ok")),
            patch.object(lr, "publish", return_value="Uploaded"),
        ):
            lr.run_long_step(runner, ep_id=1, dry_run=False, force=True)
        render_fn.assert_called_once()

    def test_tiny_genius_targeted_bug_regressions(self):
        from tinygenius.rendering.subtitle_timing import _map_scene_words_to_tenglish
        from tinygenius.tts_providers import GeminiTTSProvider
        from tinygenius.episode_generator import _write_word_timings, _render_scenes_for_episode
        from tinygenius import queue_planner as qp
        from tinygenius.uploaders import playlist_replenisher as pr
        from tinygenius.plugin import TinyGeniusPlugin
        from core.config import ChannelRegistry

        # P1 #5: Telugu word weight proportional to Telugu codepoint length
        mapped = _map_scene_words_to_tenglish([], "అ అంతరిక్షనౌక", fallback_start=0.0, fallback_end=10.0)
        d0 = mapped[0]["end"] - mapped[0]["start"]
        d1 = mapped[1]["end"] - mapped[1]["start"]
        self.assertGreater(d1, d0 * 4)

        # P1 #6: Gemini 2.5 strips <short pause> and passes active_voice
        prov = GeminiTTSProvider()
        prov.api_key = "test-key"
        prov.model = "gemini-2.5-flash-tts"
        prov.voice = "Callirrhoe"
        captured = {}
        def fake_post(url, payload, headers, timeout=60):
            captured["payload"] = payload
            return __import__("json").dumps({"candidates": [{"content": {"parts": [{"inlineData": {"data": "AAAA", "mimeType": "audio/pcm"}}]}}]}).encode(), "application/json"
        with patch("tinygenius.tts_providers._http_post_json", side_effect=fake_post), \
             patch("tinygenius.tts_providers._write_audio_bytes"):
            prov.synthesize_turns([{"text": "<short pause> Hello kids"}], self.folder / "out.wav", voice="Fenrir")
        self.assertNotIn("<short pause>", captured["payload"]["contents"][0]["parts"][0]["text"])
        self.assertEqual(
            captured["payload"]["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"],
            "Fenrir",
        )

        # P1 #4: _write_word_timings rewrites Telugu-remapped whisper_words.json/srt
        sc = [dict(id=1, title="S1", narration="చందమామ వెలుగు", subtitle_tenglish="chandamama velugu")]
        _write_word_timings(
            self.folder,
            [dict(word="chandamama", start=0.0, end=1.0, tenglish_mapped=True, scene_id=1)],
            sc,
            2.0,
            [0.0, 2.0],
            "telugu",
            "pause-dp-fallback",
        )
        wdoc = __import__("json").loads((self.folder / "whisper_words.json").read_text(encoding="utf-8"))
        self.assertEqual(wdoc["backend"], "pause-dp-fallback")
        self.assertIn("చందమామ", wdoc["words"][0]["word"])
        self.assertIn("చందమామ", (self.folder / "whisper_words.srt").read_text(encoding="utf-8"))

        # P2 #16: _render_scenes_for_episode forwards on_quota_exhausted=ledger.mark_exhausted
        cf_ledger = Mock()
        cf_ledger.reserve_image.return_value = True
        with patch("tinygenius.episode_generator.CUSTOM_SCENES_DIR", self.folder / "missing_custom"), \
             patch("tinygenius.episode_generator._get_cloudflare_ledger", return_value=cf_ledger), \
             patch("tinygenius.episode_generator.generate_cloudflare_scene_image", return_value=True) as cf_gen, \
             patch("tinygenius.episode_generator._readable_short_image", return_value=True):
            _render_scenes_for_episode({"episode_id": 999}, [dict(id=1, visual_prompt="sky")], self.folder / "sc_q")
        self.assertIs(cf_gen.call_args.kwargs["on_quota_exhausted"], cf_ledger.mark_exhausted)

        # P1 #10: queue_planner includes library and aligns slots with core/topics.py
        self.assertIn("library", qp.CATEGORIES)
        self.assertEqual(qp.LIBRARY_PREFERRED_SLOT, "slot_1_0730")
        self.assertEqual(qp.TECH_PREFERRED_SLOT, "slot_2_1230")
        self.assertEqual(qp.GOD_PREFERRED_SLOT, "slot_4_1630")

        # P1 #11 & P2 #18: SERIES_TRACKS has no retired slots; _recompute_dates_and_orders handles day=None
        retired = {"slot_2_1030", "slot_3_1330", "slot_6_2100"}
        self.assertFalse(any(t["slot"] in retired for t in pr.SERIES_TRACKS))
        self.assertIn("slot_1_0730", pr.SLOT_TIME_MAP)
        st = {
            "launch_start_date": "2026-12-07",
            "episodes": [
                {"episode_id": 1, "day": None, "scheduled_date": "2026-12-20", "series": "S"},
                {"episode_id": 2, "day": 2, "scheduled_date": "2026-12-01", "series": "S"},
            ],
        }
        pr._recompute_dates_and_orders(st)
        self.assertEqual(st["episodes"][1]["scheduled_date"], "2026-12-20")
        self.assertEqual(st["episodes"][0]["scheduled_date"], "2026-12-08")

        # P2 #22: apply_sunday_decisions clears stale prefilled captions when rewriting hook
        cfg = ChannelRegistry.load("tiny_genius")
        plugin = TinyGeniusPlugin(cfg)
        ep_hook = {
            "episode_id": 500,
            "status": "pending",
            "series_key": "space_cosmos",
            "title": "Mars Red",
            "takeaway": "Iron dust.",
            "hook": "Did you know Mars is red?",
            "youtube_description": "Old desc",
            "instagram_caption": "Old ig",
            "facebook_caption": "Old fb",
        }
        fake_llm = Mock()
        fake_llm.config = Mock(groq_api_key="k", gemini_api_key="")
        fake_llm.generate_json.return_value = ({"hook": "Why did Mars rust completely bright red?"}, "groq")
        with patch("tinygenius.plugin.LLMClient", return_value=fake_llm), \
             patch("tinygenius.plugin.save_brain"):
            plugin.apply_sunday_decisions([ep_hook], dry_run=False, max_pending=1, max_hook_rewrites=1)
        self.assertEqual(ep_hook["hook"], "Why did Mars rust completely bright red?")
        for k in ("youtube_description", "instagram_caption", "facebook_caption"):
            self.assertNotIn(k, ep_hook)

    def test_mascot_policy_and_assets_restored_across_tiny_genius(self):
        import copy
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock
        from tinygenius import content_brain as cb
        from tinygenius import editorial_defaults as ed
        from tinygenius import long_renderer as lr_mod
        from tinygenius import poster_generator as pg
        from tinygenius import render_video as rv
        from tinygenius.editorial_defaults import DEFAULT_BRAIN

        # Single source of truth: all 8 canonical mascot PNGs exist and are transparent RGBA.
        self.assertEqual(ed.MASCOT_DIR.parts[-3:], ("tinygenius", "assets", "mascot"))
        self.assertEqual(len(ed.MASCOT_FILES), 8)
        ok_names, asset_errors = ed.validate_mascot_assets()
        self.assertEqual(asset_errors, [])
        self.assertEqual(set(ok_names), set(ed.MASCOT_FILES))
        self.assertEqual(ed.resolve_mascot_path("eureka").name, "eureka.png")
        self.assertEqual(ed.resolve_mascot_path("quiz").name, "thinking.png")
        self.assertEqual(ed.resolve_mascot_path("space_cosmos").name, "explaining.png")
        self.assertEqual(ed.resolve_mascot_path("../secret").parent, ed.MASCOT_DIR.resolve())
        self.assertEqual(pg.MASCOT_DIR, ed.MASCOT_DIR)
        self.assertEqual(rv.MASCOT_DIR, ed.MASCOT_DIR)

        # Series 1-3 strictly False; Series 4-6 strictly True + explainer_mascot.
        self.assertEqual(cb.validate_brain(DEFAULT_BRAIN), [])
        for sk in cb.STORYTELLING_SERIES_KEYS:
            bad = copy.deepcopy(DEFAULT_BRAIN)
            bad["series_directives"][sk]["use_mascot"] = True
            self.assertTrue(any(sk in e and "use_mascot=false" in e for e in cb.validate_brain(bad)))
        for sk in cb.EXPLAINER_SERIES_KEYS:
            bad = copy.deepcopy(DEFAULT_BRAIN)
            bad["series_directives"][sk]["use_mascot"] = False
            self.assertTrue(any(sk in e and "use_mascot=true" in e for e in cb.validate_brain(bad)))
            bad_vm = copy.deepcopy(DEFAULT_BRAIN)
            bad_vm["series_directives"][sk]["visual_mode"] = "explainer_diagram"
            self.assertTrue(any(sk in e and "explainer_mascot" in e for e in cb.validate_brain(bad_vm)))

        # Helpers enforce OFF for Series 1-3 and ON with real RGBA sprite for Series 4-6.
        story_ep = {"series_key": "devotional_stories", "series": "Series 1: Devotional", "use_mascot": False}
        exp_ep = {"series_key": "science_mysteries", "series": "Series 4: Science", "use_mascot": True}
        self.assertFalse(pg._resolve_poster_mascot_enabled(story_ep))
        self.assertIsNone(pg._find_mascot_asset(story_ep))
        self.assertIsNone(rv.load_mascot(story_ep))
        self.assertTrue(pg._resolve_poster_mascot_enabled(exp_ep))
        self.assertEqual(pg._find_mascot_asset(exp_ep), ed.MASCOT_DIR / "eureka.png")
        sprite = rv.load_mascot(exp_ep)
        self.assertIsNotNone(sprite)
        self.assertEqual(sprite.shape[2], 4)

        # Visual framing critic enforces OFF on Series 1-3 and ON on Series 4-6.
        s_score, _, s_meta = cb._eval_visual_mascot_framing(story_ep, [], DEFAULT_BRAIN)
        self.assertFalse(s_meta["expected_mascot"])
        self.assertLess(s_score, 100.0)  # empty visual_idea penalty only
        e_score, e_findings, e_meta = cb._eval_visual_mascot_framing(
            exp_ep, [{"visual_prompt": "Bright kitchen steam diagram with arrows"}], DEFAULT_BRAIN
        )
        self.assertTrue(e_meta["expected_mascot"])
        self.assertEqual(e_score, 100.0, e_findings)
        bad_exp_score, bad_exp_findings, _ = cb._eval_visual_mascot_framing(
            {**exp_ep, "use_mascot": False}, [], DEFAULT_BRAIN
        )
        self.assertLess(bad_exp_score, 100.0)
        self.assertTrue(any("expected ON" in f for f in bad_exp_findings))

        # Long pipeline series_fields enforces False for 1-3 and True for 4-6.
        for n in range(1, 7):
            self.assertEqual(series_fields(n)["use_mascot"], n > 3)

        # Plugin gate enforces Series 1-3 OFF and Series 4-6 explicitly ON.
        from core.config import ChannelRegistry
        from tinygenius.plugin import TinyGeniusPlugin

        plugin = TinyGeniusPlugin(ChannelRegistry.load("tiny_genius"))
        self.assertTrue(plugin.verify_creative_gates(story_ep, {})[0])
        self.assertFalse(plugin.verify_creative_gates({**story_ep, "use_mascot": True}, {})[0])
        self.assertTrue(plugin.verify_creative_gates(exp_ep, {})[0])
        self.assertFalse(plugin.verify_creative_gates({**exp_ep, "use_mascot": False}, {})[0])

        # Poster HTML renders .lady-mascot for Series 4-6 and omits it for Series 1-3.
        exp_html = pg._poster_html(exp_ep, None)
        self.assertIn("TELUGU EXPLAINER", exp_html)
        self.assertIn('<img class="lady-mascot"', exp_html)
        self.assertIn('class="center-card has-mascot"', exp_html)
        story_html = pg._poster_html(story_ep, None)
        self.assertIn("TELUGU STORY", story_html)
        self.assertNotIn('<img class="lady-mascot"', story_html)
        self.assertNotIn('class="center-card has-mascot"', story_html)

        # Long renderer overlays real mascot for series_fields(4) and warns gracefully when missing.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art = root / "scene.png"
            import cv2
            import numpy as np

            cv2.imwrite(str(art), np.full((1080, 1920, 3), 20, np.uint8))
            ep4 = {
                **series_fields(4),
                "title": "Test Science",
                "story_override": {
                    "chapters": ["Intro"],
                    "scenes": [{"id": 1, "act": 1, "narration": "Test line", "subtitle_tenglish": "test line"}],
                    "quiz_scene_id": 99,
                    "quiz": "",
                    "cheat_sheet": ["Point"],
                },
            }
            audio = {"mixed_wav_path": str(root / "a.wav"), "scenes_timing": [{"start": 0.0, "end": 0.1, "speech_end": 0.1}]}
            fake_proc = MagicMock()
            fake_proc.__enter__.return_value = fake_proc
            fake_proc.wait.return_value = 0
            fake_page = MagicMock()
            fake_pw = MagicMock()
            fake_pw.__enter__.return_value.chromium.launch.return_value.new_page.return_value = fake_page
            with (
                patch.object(lr_mod, "generate_long_thumbnail"),
                patch.object(lr_mod, "sync_playwright", return_value=fake_pw),
                patch.object(lr_mod, "_card", return_value=np.zeros((10, 10, 4), np.uint8)),
                patch.object(lr_mod.subprocess, "Popen", return_value=fake_proc),
                patch.object(lr_mod, "_overlay", wraps=lr_mod._overlay) as overlay_spy,
            ):
                lr_mod.render_long_episode(ep4, {1: art}, audio, root / "out_ok")
            # Mascot overlay must be drawn at (1580, 750) when real mascot exists.
            self.assertTrue(any(call.args[2:4] == (1580, 750) for call in overlay_spy.call_args_list))

            buf = io.StringIO()
            with (
                patch.object(lr_mod, "generate_long_thumbnail"),
                patch.object(lr_mod, "resolve_mascot_path", return_value=None),
                patch.object(lr_mod, "sync_playwright", return_value=fake_pw),
                patch.object(lr_mod, "_card", return_value=np.zeros((10, 10, 4), np.uint8)),
                patch.object(lr_mod.subprocess, "Popen", return_value=fake_proc),
                patch.object(lr_mod, "_overlay", wraps=lr_mod._overlay) as overlay_miss_spy,
                redirect_stdout(buf),
            ):
                lr_mod.render_long_episode(ep4, {1: art}, audio, root / "out_missing")
            self.assertIn("::warning::long_mascot_missing", buf.getvalue())
            self.assertFalse(any(call.args[2:4] == (1580, 750) for call in overlay_miss_spy.call_args_list))


if __name__ == "__main__":
    unittest.main()
