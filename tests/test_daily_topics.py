import datetime as dt
import unittest
from unittest.mock import Mock, patch

from core import topics
from core.runner import ChannelRegistry

DAY = dt.date(2026, 12, 21)


def rows(category, day):
    for i, title in enumerate(("Example", "Technology inventions", "Ignored")):
        yield dict(
            title=title,
            body="An everyday technology explained to children. " * (i + 1),
            href=f"https://example.org/{i}",
        )


def draft(tiny):
    lines = (
        [
            "ఒక చిన్న ఊరిలో ఓ పాపకి paper బొమ్మలంటే చాలా ఇష్టం.",
            "ఒక రోజు కుందేలు బొమ్మని తయారు చేసింది.",
            "ఆ రాత్రి ఇంట్లో light పోయింది.",
            "అమ్మ చిన్న torch వెలిగించింది.",
            "గోడ మీద పెద్ద చెవులు కనిపించాయి.",
            "భయంతో పాప బొమ్మని గోడ దగ్గరికి జరిపింది.",
            "వెంటనే చెవులు చిన్నవయ్యాయి.",
            "ఆ పెద్ద కుందేలు తన బొమ్మ నీడే అని అర్థమైంది.",
        ]
        if tiny
        else [
            "In one house, even the neighbours waited for the boy's next invention.",
            "He had once fixed a fan with a spoon.",
            "Now he needed three bells and a whole Sunday.",
            "By noon the family had planned his engineering career.",
            "By four the neighbours were saving seats.",
            "At five he finally opened the door.",
            "The first uncle asked about his future.",
            "All three bells rang until the uncle changed the subject.",
        ]
    )
    return dict(
        title="Light ela vastundi?" if tiny else "The lunch swap",
        hook="Wait!",
        lesson="Always check twice",
        comment_cta="You too?",
        end_card_text="Oops",
        guess_prompt="Ela?",
        cheat_sheet=["Light", "Switch"],
        takeaway="Light",
        scenes=[
            dict(
                title="Lunch",
                narration=line,
                speaker="Narrator",
                duration_hint=5.0,
                pause_after_sec=0.60,
                subtitle_tenglish="Ee light ela pani chesthundo telusa?",
                image_query="light",
                image_prompt="Close up of a surprised stickman opening a lunch box near a bright classroom window",
            )
            for i, line in enumerate(lines)
        ],
    )


def art_draft():
    return dict(
        scenes=[
            dict(
                id=i,
                image_prompt=(
                    f"Medium view {i} of a surprised figure holding a small brass box near a bright "
                    "wooden window table in soft morning light, clean background behind the clue."
                ),
            )
            for i in range(1, 9)
        ]
    )


class DailyTopics(unittest.TestCase):
    def test_zinker_uses_one_storyteller_without_penalizing_natural_pacing(self):
        from zinker.story_engine import _normalize_v2_story, score_v2_script
        from zinker.story_voice import review

        ep = dict(episode_id=1, runtime_mode="daily_short")
        raw = draft(False)
        story = _normalize_v2_story(raw, ep, ctx={})
        report = score_v2_script(story, ep, ctx={})
        self.assertIsNone(report["voice_edit"])
        self.assertFalse(any("rapid" in f or "distinct voices" in f for f in report["findings"]))
        self.assertTrue(all(s["duration_hint"] == 5.0 for s in story["scenes"]))
        story["scenes"][2]["speaker"] = "MainDoodle"
        self.assertIn("single narrator", score_v2_script(story, ep)["voice_edit"])
        self.assertIsNone(review(["He couldn't find the keys.", "They were in his hand."]))
        self.assertIsNone(review(['He called it a "shortcut" until the bag split.', "Everyone admired the 'VIP' seat."]))
        for line in ['She called out, “Where are the keys?”', "He learned that patience matters.",
                     "The key " * 14, "And everyone burst into laughter.", 'He yelled, "Stop!"', "Boy: oops."]:
            with self.assertRaises(topics.StoryRevision):
                topics.check_narration([dict(narration=line)], tiny=False)

    def test_spoken_telugu_does_not_need_english_fillers(self):
        lines = ["ఒక రోజు చిన్నూకి ఓ సందేహం వచ్చింది.", "నీడ కూడా తన వెంటే ఎందుకు వస్తోంది?"]
        topics.check_narration([dict(narration=s) for s in lines], tiny=True)
        topics.check_narration([dict(narration="అమ్మ తన phone తీసి చూపించింది.")], tiny=True)
        for line in ["పిల్లలు staff tried, కానీ చూపు వంకరైంది.",
                     "వారు four princesను కలిశారు.", "ఆకాశం धीरे धीरे మారింది.",
                     "అప్పుడు they measured exact horizontal line without error."]:
            with self.assertRaises(topics.StoryRevision):
                topics.check_narration([dict(narration=line)], tiny=True)

    @patch("core.topics.source_rows", rows)
    def test_local_ranking_and_history(self):
        self.assertEqual(
            [x["title"] for x in topics.fetch("inventions", set(), DAY)],
            ["Technology inventions", "Example"],
        )
        self.assertEqual(
            topics.long_topic(
                "inventions",
                [dict(topic_reference=dict(title="Technology inventions"))],
                DAY,
            )["title"],
            "Ignored",
        )

    def test_one_writer_per_channel(self):
        for channel in topics.SLOTS:
            tiny = channel == topics.TINY
            cfg = ChannelRegistry.load(channel)
            client = Mock()
            art = art_draft()
            client.generate_json.side_effect = [(draft(tiny), "mock"), (art, "mock")]
            topic = dict(
                title="Light",
                category="inventions"
                if channel == topics.TINY
                else topics.SLOTS[channel][0],
                angle="Where did the light go?",
            )
            ep = topics.write_story(
                cfg, dict(episode_id=1, creator_pending="old"), topic, client
            )
            self.assertNotIn("creator_pending", ep)
            self.assertTrue(topics.has_prepared_script(ep, cfg.creative_plugin))
            self.assertEqual(client.generate_json.call_count, 2)
            story_prompt = client.generate_json.call_args_list[0].kwargs["system_prompt"]
            art_prompt = client.generate_json.call_args_list[1].kwargs["system_prompt"]
            self.assertIn("one visible instant", art_prompt)
            scenes = ep["script_override"] if tiny else ep["story_override"]["scenes"]
            self.assertIn("Medium view 8", scenes[7]["image_prompt"])
            if tiny:
                self.assertIn("Tenglish", story_prompt)
                self.assertIn("English is optional", story_prompt)
                self.assertNotIn("Use at least one familiar English word", story_prompt)
                self.assertEqual(ep["topic_category"], "tech")
            else:
                self.assertIn("plain spoken English", story_prompt)
                self.assertIn("one warm third-person narrator", story_prompt)

    @patch("core.topics.LLMClient")
    @patch("core.topics.source_rows", rows)
    def test_partial_save_and_retry(self, client):
        runner = Mock(cfg=ChannelRegistry.load("tiny_genius"))
        runner.now.return_value = dt.datetime.combine(DAY, dt.time(10))
        state = dict(episodes=[])

        def story(cfg, ep, topic, client):
            return dict(
                ep, title=topic["category"], script_override=[{}], topic_reference=topic
            )

        with (
            patch("tinygenius.series_scripts.load", return_value={}),
            patch("tinygenius.series_scripts.remember"),
            patch("core.topics.write_story", side_effect=story) as writer,
        ):
            self.assertEqual(topics.prepare(runner, state, live=True), [])
            self.assertEqual(topics.prepare(runner, state, live=True), [])
            self.assertEqual(writer.call_count, 4)
            self.assertEqual(runner.save_episodes.call_count, 4)
            self.assertEqual(
                [e["title"] for e in state["episodes"]],
                [
                    "Sri Krishna 01 | devotional",
                    "inventions",
                    "Rama 01 | devotional",
                    "science",
                ],
            )
            state["episodes"][0].pop("script_override")
            state["episodes"][0]["creator_locked"] = True
            topics.prepare(runner, state, live=True)
            self.assertEqual(writer.call_count, 4)

    @patch("core.topics.LLMClient")
    def test_failed_slot_does_not_block_others(self, client):
        runner = Mock(cfg=ChannelRegistry.load("zinker"))
        runner.now.return_value = dt.datetime.combine(DAY, dt.time(11))
        state = dict(episodes=[])

        def partial(category, day):
            if category == "school":
                raise TimeoutError
            return rows(category, day)

        def story(cfg, ep, topic, client):
            return dict(
                ep,
                title=topic["category"],
                story_override={"scenes": [{}]},
                topic_reference=topic,
            )

        with (
            patch("core.topics.source_rows", partial),
            patch("core.topics.write_story", side_effect=story),
        ):
            self.assertEqual(
                topics.prepare(runner, state, live=True), [next(iter(runner.cfg.slots))]
            )
            self.assertEqual(len(state["episodes"]), 2)

    @patch("core.topics.requests.get")
    def test_dated_feed(self, get):
        get.return_value.content = b"""<rss><channel><item><title>New planet</title>
            <pubDate>Mon, 21 Dec 2026 01:00:00 GMT</pubDate>
            <description>Scientists have found a new planet nearby.</description>
            <link>https://example.org/planet</link></item></channel></rss>"""
        self.assertEqual(
            topics.fetch("daily", set(), DAY)[0]["published"], DAY.isoformat()
        )
        self.assertFalse(topics.fetch("daily", set(), DAY + dt.timedelta(days=7)))

    def test_gate_retries_missing_slot_after_publish_time(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from core.scripts import due_check

        cfg = dict(
            extra=dict(daily_topics=True),
            paths=dict(episodes_file="episodes.json"),
            slots=dict(morning=dict(time_ist="07:30")),
        )
        with (
            TemporaryDirectory() as folder,
            patch.object(due_check, "load_channel_yaml", return_value=cfg),
            patch.object(due_check, "_has_due_supabase_reschedule", return_value=False),
        ):
            root = Path(folder)
            (root / "episodes.json").write_text('{"episodes":[]}', encoding="utf8")
            self.assertFalse(
                due_check.check("tiny_genius", root, "2026-12-21T07:09:00+05:30")[0]
            )
            self.assertEqual(
                due_check.check("tiny_genius", root, "2026-12-21T07:10:00+05:30")[1][
                    "reason"
                ],
                "missing_daily_topics",
            )
            self.assertEqual(
                due_check.check("tiny_genius", root, "2026-12-21T07:30:00+05:30")[1][
                    "reason"
                ],
                "missing_daily_topics",
            )

    def test_revision_stays_on_topic_and_preserves_dialogue(self):
        import json

        for channel in topics.SLOTS:
            tiny = channel == topics.TINY
            bad = draft(tiny)
            for i, sc in enumerate(bad["scenes"]):
                sc["narration"] = (
                    "నాకు ఈ విషయం తెలుసు "
                    if tiny
                    else "My friend frantically searches for bag "
                ) + str(i)
            good = draft(tiny)
            topic = dict(
                title="Light",
                category="inventions"
                if channel == topics.TINY
                else topics.SLOTS[channel][0],
                angle="Where did the light go?",
            )
            client = Mock()
            client.generate_json.side_effect = [
                (bad, "mock"),
                (good, "mock"),
                (art_draft(), "mock"),
            ]
            result = topics.write_story(
                ChannelRegistry.load(channel), dict(episode_id=1), topic, client
            )
            self.assertEqual(client.generate_json.call_count, 3)
            repair = json.loads(client.generate_json.call_args_list[1].args[0])
            self.assertEqual(repair["topic"], topic)
            self.assertIn("revision", repair)
            call2 = json.loads(client.generate_json.call_args_list[2].args[0])
            self.assertEqual(len(call2["scenes"]), 8)
            self.assertIn(
                "one visible instant",
                client.generate_json.call_args_list[2].kwargs["system_prompt"],
            )
            scenes = (
                result["script_override"]
                if tiny
                else result["story_override"]["scenes"]
            )
            self.assertEqual(scenes[-1]["narration"], good["scenes"][-1]["narration"])
            if not tiny:
                self.assertEqual(scenes[-2]["pause_after_sec"], 0.6)
                self.assertEqual(scenes[-2]["duration_hint"], 5.0)

    def test_repair_incomplete_and_rejected_visual(self):
        for invalid in ("short", "visual"):
            bad = draft(False)
            if invalid == "short":
                bad["scenes"] = bad["scenes"][:3]
                responses = [(bad, "mock"), (draft(False), "mock"), (art_draft(), "mock")]
                expected_calls = 3
            else:
                bad["scenes"][0]["image_prompt"] = "gunshots"
                responses = [(bad, "mock"), (art_draft(), "mock")]
                expected_calls = 2
            client = Mock()
            client.generate_json.side_effect = responses
            result = topics.write_story(
                ChannelRegistry.load("zinker"), dict(episode_id=1),
                dict(title="Exam", category="school", angle="Test"), client
            )
            self.assertEqual(len(result["story_override"]["scenes"]), 8)
            self.assertNotIn("gunshots", client.generate_json.call_args_list[-1].args[0])
            self.assertNotIn("gunshots", str(result))
            self.assertEqual(client.generate_json.call_count, expected_calls)

    def test_rejected_visual_never_reused(self):
        data = draft(False)
        data["scenes"][0].update(image_prompt="gunshots",visual_prompt="gunshots")
        topics.repair_visuals(data,False)
        self.assertNotIn("gunshots",str(data))
        self.assertIn("watercolor",data["scenes"][0]["image_prompt"])
        data["scenes"][0].update(image_prompt="gunshots",narration="Someone was shot")
        topics.repair_visuals(data,False)
        self.assertTrue(topics.is_unsafe_visual_prompt(data["scenes"][0]["image_prompt"]))

    def test_compact_tenglish_writer(self):
        good=draft(True)
        minimal={"title":good["title"],"scenes":[
            {k:s[k] for k in ("narration","subtitle_tenglish","image_prompt")} for s in good["scenes"]
        ]}
        client=Mock()
        client.generate_json.side_effect=[(None,"none"),(minimal,"mock"),(art_draft(),"mock")]
        result=topics.write_story(ChannelRegistry.load("tiny_genius"),dict(episode_id=1),
            dict(title="Light",category="inventions",angle="Where did the light go?"),client)
        self.assertEqual(result["takeaway"],good["scenes"][-1]["narration"])
        self.assertEqual(len(result["cheat_sheet"]["bullets"]),2)
        self.assertIn("Medium view 1",result["script_override"][0]["image_prompt"])
        self.assertEqual(client.generate_json.call_count,3)

    def test_revision_limit(self):
        bad = draft(False)
        for sc in bad["scenes"]:
            sc["speaker"] = "CalmFriend"
        client = Mock()
        client.generate_json.return_value = (bad, "mock")
        with self.assertRaises(topics.StoryRevision):
            topics.write_story(
                ChannelRegistry.load("zinker"),
                dict(episode_id=1),
                dict(title="Exam", category="school", angle="Test"),
                client,
            )
        self.assertEqual(client.generate_json.call_count, 3)

    def test_natural_pacing(self):
        from tinygenius.episode_generator import _short_speech_tempo

        for seconds in (39, 55, 75):
            self.assertEqual(_short_speech_tempo(seconds), 1.0)
        for channel in topics.SLOTS:
            self.assertEqual(
                ChannelRegistry.load(channel).video_duration_range[1], 90.0
            )

    def test_longer_comedy_keeps_pauses_and_last_line(self):
        import tempfile

        import numpy as np

        from zinker import audio_engine as audio

        story = draft(False)
        for i, sc in enumerate(story["scenes"], 1):
            sc["id"] = i
        clip = (
            0.12
            * np.sin(
                2 * np.pi * 220 * np.arange(8 * audio.SAMPLE_RATE) / audio.SAMPLE_RATE
            )
        ).astype(np.float32)
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(audio, "_synthesize_scene_voice", return_value="mock"),
            patch.object(audio, "_decode_to_mono_f32", return_value=clip),
            patch.object(audio, "_run_faster_whisper_on_voice", return_value=[]),
            patch.object(
                audio,
                "_apply_atempo",
                side_effect=AssertionError("Unexpected speed-up"),
            ),
        ):
            mix = audio.synthesize_v2_audio(
                dict(episode_id=1, runtime_mode="daily_short"),
                story,
                folder,
                channel_cfg=ChannelRegistry.load("zinker"),
            )
            self.assertTrue(65 < mix["duration_sec"] < 70)
            scenes = mix["scenes_timing"]
            self.assertAlmostEqual(
                scenes[-1]["start"] - scenes[-2]["speech_end"], 0.6, places=2
            )
            self.assertEqual(scenes[-1]["text"], story["scenes"][-1]["narration"])
            self.assertGreater(mix["duration_sec"], scenes[-1]["speech_end"])

    @patch("core.topics.LLMClient")
    @patch("core.topics.source_rows", rows)
    def test_duplicate_slot_rows_warn_and_select_deterministically(self, client):
        import io
        from contextlib import redirect_stdout

        runner = Mock(cfg=ChannelRegistry.load("tiny_genius"))
        runner.now.return_value = dt.datetime.combine(DAY, dt.time(10))
        today = DAY.isoformat()
        slots = list(runner.cfg.slots.keys())
        target_slot = slots[1]  # inventions (non-serial)
        other_slot = slots[3]   # daily (non-serial)
        state = dict(
            episodes=[
                dict(
                    episode_id=103,
                    slot=target_slot,
                    scheduled_date=today,
                    status="pending",
                    title="Older unscripted",
                ),
                dict(
                    episode_id=109,
                    slot=target_slot,
                    scheduled_date=today,
                    status="generated",
                    title="Already generated winner",
                    script_override=[{"narration": "ok"}],
                ),
                dict(
                    episode_id=118,
                    slot=target_slot,
                    scheduled_date=today,
                    status="pending",
                    title="Newer unscripted",
                ),
            ]
        )

        def story(cfg, ep, topic, client):
            return dict(
                ep,
                title=topic["category"],
                script_override=[{"narration": "ok"}],
                topic_reference=topic,
            )

        buf = io.StringIO()
        with (
            patch("tinygenius.series_scripts.load", return_value={}),
            patch("tinygenius.series_scripts.remember"),
            patch("core.topics.write_story", side_effect=story),
            redirect_stdout(buf),
        ):
            failures = topics.prepare(runner, state, live=True)

        self.assertEqual(failures, [])
        self.assertIn(
            f"::warning::duplicate_slot_rows slot={target_slot} date={today} "
            "ids=103,109,118 selected=109",
            buf.getvalue(),
        )
        # All 3 duplicate rows preserved; generated winner stayed intact; other slots still filled.
        self.assertEqual(
            [e["episode_id"] for e in state["episodes"] if e["slot"] == target_slot],
            [103, 109, 118],
        )
        winner = next(e for e in state["episodes"] if e["episode_id"] == 109)
        self.assertEqual(winner["title"], "Already generated winner")
        self.assertTrue(any(e["slot"] == other_slot for e in state["episodes"]))

    def test_main_reports_exact_unfilled_slot_names(self):
        runner = Mock(cfg=ChannelRegistry.load("zinker"))
        runner.load_episodes.return_value = dict(episodes=[])
        missing = ["afternoon_1430", "evening_2000"]
        with (
            patch("core.runner.ChannelRegistry.load", return_value=runner.cfg),
            patch("core.runner.ChannelRegistry.load_all", return_value={}),
            patch("core.runner._resolve_plugin_class", return_value=Mock()),
            patch("core.runner.BasePipelineRunner", return_value=runner),
            patch("core.topics.prepare", return_value=missing),
            patch("sys.argv", ["core.topics", "--channel", "zinker", "--live"]),
        ):
            with self.assertRaises(SystemExit) as ctx:
                topics.main()
        self.assertEqual(str(ctx.exception), "Unfilled slots: afternoon_1430, evening_2000")

    def test_duplicate_generated_title_uses_next_candidate(self):
        runner = Mock(cfg=ChannelRegistry.load("zinker"))
        runner.now.return_value = dt.datetime.combine(DAY, dt.time(10))
        state = dict(episodes=[dict(episode_id=1, title="An old joke", status="uploaded")])
        options = [dict(score=90, title=name, published="today") for name in ("first", "second")]
        slot = next(iter(runner.cfg.slots))
        with patch("core.topics.fetch", return_value=options), patch("core.topics.LLMClient"), patch(
            "core.topics.write_story", side_effect=[dict(title="An old joke"), dict(title="Fresh joke")]
        ) as writer:
            self.assertEqual(topics.prepare(runner, state, live=True, slot=slot), [])
            self.assertEqual(writer.call_count, 2)
            self.assertEqual(state["episodes"][-1]["title"], "Fresh joke")

    def test_prepare_falls_back_to_next_ranked_topic_when_top_fails(self):
        import io
        from contextlib import redirect_stdout

        runner = Mock(cfg=ChannelRegistry.load("zinker"))
        runner.now.return_value = dt.datetime.combine(DAY, dt.time(10))
        state = dict(episodes=[])
        attempts = []

        def fake_fetch(category, used, today):
            return [
                dict(score=95, title=f"{category} top", published="2026-12-23", summary="top"),
                dict(score=88, title=f"{category} backup", published="2026-12-23", summary="backup"),
            ]

        def fake_story(cfg, ep, topic, client):
            attempts.append(topic["title"])
            if topic["title"].endswith("top"):
                raise topics.StoryRevision("Keep story under 120 words.")
            return dict(
                ep,
                title=topic["title"],
                story_override=dict(title=topic["title"], scenes=[{"narration": "ok"}]),
                topic_reference=topic,
            )

        buf = io.StringIO()
        with (
            patch("core.topics.fetch", side_effect=fake_fetch),
            patch("core.topics.LLMClient", return_value=Mock()),
            patch("core.topics.write_story", side_effect=fake_story),
            redirect_stdout(buf),
        ):
            failures = topics.prepare(runner, state, live=True)

        self.assertEqual(failures, [])
        self.assertTrue(any(t.endswith("backup") for t in attempts))
        self.assertIn("trying fallback topic", buf.getvalue())
        self.assertEqual(len(state["episodes"]), len(runner.cfg.slots))

    def test_validate_story_call_rejects_malformed_tiny_fields_before_call_2(self):
        cfg = ChannelRegistry.load("tiny_genius")
        for field, bad_val in (
            ("takeaway", ""),
            ("takeaway", None),
            ("guess_prompt", "   "),
            ("cheat_sheet", []),
            ("cheat_sheet", "not-a-list"),
            ("cheat_sheet", ["ok", ""]),
        ):
            bad = draft(True)
            bad[field] = bad_val
            client = Mock()
            client.generate_json.side_effect = [
                (bad, "mock"),
                (draft(True), "mock"),
                (art_draft(), "mock"),
            ]
            result = topics.write_story(
                cfg,
                dict(episode_id=1),
                dict(title="Light", category="inventions", angle="Where did the light go?"),
                client,
            )
            self.assertEqual(client.generate_json.call_count, 3)
            self.assertTrue(result["takeaway"])
            self.assertTrue(result["guess_prompt"])
            self.assertTrue(result["cheat_sheet"]["bullets"])

    def test_daily_source_rows_handles_request_and_xml_errors(self):
        import requests

        with patch("core.topics.requests.get", side_effect=requests.RequestException("down")):
            self.assertEqual(list(topics.source_rows("daily", DAY)), [])
        bad_resp = Mock(content=b"<rss><broken")
        bad_resp.raise_for_status.return_value = None
        with patch("core.topics.requests.get", return_value=bad_resp):
            self.assertEqual(list(topics.source_rows("daily", DAY)), [])

    def test_resolve_launch_start_date_honors_env_and_state_override(self):
        from dataclasses import replace

        base_cfg = ChannelRegistry.load("tiny_genius")
        cfg_env = replace(base_cfg, env={**base_cfg.env, "LAUNCH_START_DATE": "2026-12-15"})
        self.assertEqual(
            topics.resolve_launch_start_date(cfg_env, {"launch_start_date": "2026-12-10"}),
            dt.date(2026, 12, 15),
        )
        cfg_no_env = replace(
            base_cfg,
            env={k: v for k, v in base_cfg.env.items() if k != "LAUNCH_START_DATE"},
        )
        self.assertEqual(
            topics.resolve_launch_start_date(cfg_no_env, {"launch_start_date": "2026-12-10"}),
            dt.date(2026, 12, 10),
        )
        self.assertEqual(
            topics.resolve_launch_start_date(cfg_no_env, {}),
            dt.date.fromisoformat(cfg_no_env.launch_start_date),
        )
