"""Offline fixtures. No publishing or external model calls."""

import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.config import ChannelRegistry
from core.ci.dispatch import commands
from script_creator.agents.image_reviewer import verify, ImagePostponeError
from script_creator.agents.web_researcher import recent
from script_creator.config import (
    TINY,
    TOPIC,
    LINEAR_MODE,
    MAX_SCRIPT_REWRITES,
    MAX_PROMPT_REPAIRS,
    knowledge,
)
from script_creator.runner import run, eligible
from script_creator.state import fingerprint
from script_creator.validators.factual import supported
from script_creator.validators.script import validate as validate_script
from script_creator.validators.visual import (
    compose,
    FRAME_SUFFIX,
    TINY_PROMPT_MAX,
    ZINKER_PROMPT_MAX,
)

NOW = dt.datetime(
    2026, 12, 17, 6, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30))
)
QUOTE = "An elephant has large ears that help release body heat."
EVIDENCE = [dict(host="zoo.example", url="https://zoo.example/info", excerpt=QUOTE)]


def draft(tiny):
    if tiny:
        pairs = [
            (
                "నీళ్లన్నీ గ్లాసు లోపలే ఉన్నాయి కదా, మరి బయట ఈ చుక్కలన్నీ ఎక్కడి నుంచి వచ్చాయో తెలుసా మీకు?",
                "neellanni glaasu lopale unnaayi kadaa, mari bayata ee chukkalanni ekkadi nunchi vachaayo telusa meeku?",
                "Eye-level close view of a girl with twin braids and a yellow dress studying tiny droplets on a steel tumbler, warm kitchen window light catching each bead.",
            ),
            (
                "ఒక చిన్నారి కూడా ఇలాగే ఆశ్చర్యపోయి, తన చల్లటి నీళ్ల గ్లాసుని ఇటూ అటూ తిప్పి చూసింది.",
                "oka chinnaari koodaa ilaage aascharyapoyi, tana challati neella glaasuni itoo atoo tippi choosindi.",
                "Side view of a girl with twin braids and a yellow dress tilting a steel tumbler between her palms, curious eyes following the wet metal in morning light.",
            ),
            (
                "గ్లాసుకి ఎక్కడైనా చిన్న రంధ్రం ఉందేమో అనుకుంది. ఒక గుడ్డతో గ్లాసు బయటంతా తుడిచింది.",
                "glaasuki ekkadainaa chinna randhram undemo anukundi. oka guddatho glaasu bayatantaa tudichindi.",
                "Overhead view of small hands pressing a blue cotton cloth against a steel tumbler, a dry streak catching amber light on the wooden kitchen table.",
            ),
            (
                "తుడిచిన కాసేపటికే, గ్లాసు చుట్టూ మళ్లీ చిన్న చిన్న చుక్కలు మెరిశాయి.",
                "tudichina kaasepatike, glaasu chuttoo malli chinna chinna chukkalu merisaayi.",
                "Macro side view of fresh droplets scattered across the curved steel tumbler, blue cloth resting on the wooden table behind it, bright window reflection on each bead.",
            ),
            (
                "ఈసారి ఆ చిన్నారి ఇంకొక గ్లాసులో మామూలు నీళ్లు పోసి, పక్కనే పెట్టింది.",
                "eesaari aa chinnaari inkoka glaasulo maamoolu neellu posi, pakkane pettindi.",
                "Medium view of a girl with twin braids and a yellow dress pouring water into a second steel tumbler beside the beaded first one on the sunlit table.",
            ),
            (
                "కాసేపయ్యాక రెండింటినీ తాకి చూస్తే, చల్లటి గ్లాసు ఒక్కటే తడిగా ఉంది.",
                "kaasepayyaaka rendintinee taaki chooste, challati glaasu okkate tadigaa undi.",
                "Tabletop close view of small fingertips touching two steel tumblers, left covered in bright beads and right smooth and dry, warm light tracing both rims.",
            ),
            (
                "మన చుట్టూ ఉన్న గాలిలో నీటి ఆవిరి ఉంటుంది కదా. అది మన కంటికి కనిపించదు.",
                "mana chuttoo unna gaalilo neeti aaviri untundi kadaa. adi mana kantiki kanipinchadu.",
                "Three-quarter view of a girl with twin braids and a yellow dress holding an open palm near the wet steel tumbler, dry tumbler beyond, warm window light.",
            ),
            (
                "ఆ ఆవిరి చల్లటి గ్లాసుకి తగిలి నీటి చుక్కలుగా మారింది. ఆ చుక్కలే గ్లాసు బయట ముత్యాల్లా మెరిశాయి.",
                "aa aaviri challati glaasuki tagili neeti chukkalugaa maarindi. aa chukkale glaasu bayata mutyaallaa merisaayi.",
                "Extreme close view of two water beads touching on the cold steel tumbler, curved surfaces reflecting the golden kitchen window, dry tumbler softly blurred behind.",
            ),
        ]
        return dict(
            title="Glaasu Bayata Chukkalu",
            takeaway="Air moisture condenses on a cold glass",
            guess_prompt="Guess where the outer droplets came from?",
            cheat_sheet=["Cold glass cools air", "Hidden vapor turns wet", "Outer beads appear"],
            scenes=[
                dict(
                    id=i,
                    title=f"Beat {i}",
                    narration=line,
                    subtitle_tenglish=sub,
                    delivery="softly curious",
                    pause_after_sec=0.35 if i < 7 else 0.50,
                    image_query="cold steel glass droplets",
                    visual_prompt=visual_prompt,
                )
                for i, (line, sub, visual_prompt) in enumerate(pairs, 1)
            ],
        )
    beats = [
        (
            "Do you know why one little boy wrapped his tiffin in a towel?",
            "Silent reading",
            "softly curious",
            6.2,
            0.35,
            "Medium view of a watercolor stickman in an orange scarf wrapping a steel tiffin in a blue towel under a wooden classroom desk, brows raised in slanting morning light.",
        ),
        (
            "He wanted a quiet snack, and even a tiny clink could reach the last bench.",
            "One tiny clink",
            "sharing a secret",
            7.0,
            0.34,
            "Wide classroom view past a watercolor stickman in an orange scarf guarding a towel-wrapped steel tiffin, a watercolor stickman with round glasses reading at the sunlit last bench.",
        ),
        (
            "So he eased the lid along, just a little at a time.",
            "Easy does it",
            "slow and careful",
            5.6,
            0.38,
            "Tight overhead view of the watercolor stickman in an orange scarf sliding a steel tiffin lid sideways across a folded blue towel, morning light along the desk edge.",
        ),
        (
            "All was going beautifully until the spoon began to slip.",
            "The spoon",
            "slight lift",
            4.8,
            0.32,
            "Still life, low view beneath the classroom desk, a steel spoon balanced halfway over the tilted tiffin rim, blue towel gathered below, pale floor tiles in angled sunlight.",
        ),
        (
            "Luckily, it landed in a soft fold of the towel without a sound.",
            "Safe landing",
            "soft relief",
            6.2,
            0.40,
            "Close side view of a steel spoon nestled in a raised fold of blue towel, the watercolor stickman in an orange scarf exhaling gently behind it under the desk.",
        ),
        (
            "Now, tucked inside that tiffin was one perfectly crisp piece of papad.",
            "Just one piece",
            "quiet delight",
            5.8,
            0.36,
            "Still life, close view of one thin golden papad inside the open steel tiffin, spoon tucked in a blue towel beside it, soft light beneath the wooden desk.",
        ),
        (
            "The boy took the tiniest bite from the tiniest corner.",
            "Tiny bite",
            "almost a whisper",
            5.1,
            0.55,
            "Eye-level close view of the watercolor stickman in an orange scarf biting the corner of a golden papad, shoulders tucked behind a classroom desk in warm window light.",
        ),
        (
            "And all the way at the last bench, a little head popped up.",
            "Perfect silence",
            "warm amusement",
            6.3,
            0.42,
            "Deep classroom view past a watercolor stickman in an orange scarf holding cracked papad, a watercolor stickman with round glasses peeking over a book in golden window light.",
        ),
    ]
    return dict(
        title="The Quietest Snack",
        hook=beats[0][0],
        hook_framework="wonder_flip",
        comment_cta="Which snack would you risk during silent reading?",
        end_card_text="So much for silence",
        scenes=[
            dict(
                id=i,
                name=f"Beat {i}",
                speaker="Narrator",
                narration=line,
                on_screen_text=caption,
                delivery=delivery,
                camera_motion="zoom_punch_in" if i == 1 else ("pan_right" if i % 2 else "ken_burns_in"),
                transition="whip_pan" if i % 2 else "zoom_dissolve",
                duration_hint=dur,
                pause_after_sec=pause,
                image_prompt=img,
            )
            for i, (line, caption, delivery, dur, pause, img) in enumerate(beats, 1)
        ],
    )


def art(count):
    return dict(
        continuity="Same warm palette",
        reveal_id=count - 1,
        scenes=[
            dict(
                id=i,
                shot=f"Close shot {i} with a playful surprised reaction in a sunny courtyard and warm light from a high window",
                query="elephant ears",
                deity="",
            )
            for i in range(1, count + 1)
        ],
    )


class Scripts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls = []
        self.scores = []
        self.bad_art = 0

    def runner(self, channel):
        with patch("core.config._load_channel_env", return_value={}):
            cfg = ChannelRegistry.load(channel)
        # These legacy journal fixtures predate the independent library serial.
        if channel == TINY:
            cfg.slots.pop("slot_2_1230")
            object.__setattr__(cfg,"daily_quota",3)
        object.__setattr__(cfg.paths, "data_dir", self.root / channel)
        cfg.paths.data_dir.mkdir()
        state = {"episodes": []}
        return SimpleNamespace(
            cfg=cfg,
            now=lambda: NOW,
            load_episodes=lambda: state,
            _sync_episode_edits=Mock(),
            save_episodes=Mock(),
        )

    def ask(self, role, instruction, data, *args):
        self.calls.append(role)
        if role == "topic critic":
            self.channel = data["channel"]
            categories = (
                ["science", "animals", "history"]
                if self.channel == TINY
                else ["school", "hostel", "friends"]
            )
            return {
                "topics": [
                    dict(
                        category=c,
                        title=t,
                        angle=t,
                        query=t,
                        source=None,
                        scores=dict.fromkeys(TOPIC, 95),
                    )
                    for c, t in zip(
                        categories,
                        [
                            "Elephant ear cooling mystery",
                            "Why dolphins leap",
                            "The old clock tower",
                        ],
                    )
                ]
            }
        if role == "fact checker":
            return dict(
                verified=True,
                facts=[
                    dict(
                        claim=QUOTE,
                        disputed=False,
                        evidence=[dict(index=0, quote=QUOTE)],
                    )
                ],
            )
        if role == "writer":
            return draft(self.channel == TINY)
        if role == "director":
            return art(len(data["story"]["scenes"]))
        raise AssertionError(f"Unexpected role in linear pipeline: {role}")

    def prepare(self, runner, **kwargs):
        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            return run(runner, ask=self.ask, **kwargs)

    def test_four_daily_then_two_days_offline(self):
        from script_creator.reserve import script_field
        from core.scripts_store import has_prepared_script

        for channel in (TINY, "zinker"):
            r = self.runner(channel)
            rows = r.load_episodes()["episodes"]
            path = r.cfg.paths.data_dir / "creator_daily.json"
            titles = []

            def make_model(_channel, _day):
                def model(role, instruction, data, *args):
                    reply = self.ask(role, instruction, data, *args)
                    if role == "topic critic":
                        if "timeless evergreen" in instruction:
                            reply["topics"] = reply["topics"][:1]
                            reply["topics"][0]["category"] = (
                                ["math", "space", "inventions"]
                                if _channel == TINY
                                else ["exams", "family", "social"]
                            )[_day % 3]
                        for topic in reply["topics"]:
                            topic["title"] = (
                                f"Puzzle{_day}{topic['category']} Mystery{_day}{topic['category']}"
                            )
                            topic["scores"] = dict.fromkeys(TOPIC, 59)
                    return reply

                return model

            with (
                patch("script_creator.agents.web_researcher.research", return_value=[]),
                patch(
                    "script_creator.agents.fact_checker.sources", return_value=EVIDENCE
                ),
            ):
                for day in range(7):
                    r.now = lambda _day=day: NOW + dt.timedelta(days=_day)
                    result = run(r, live=True, ask=make_model(channel, day))
                    self.assertEqual(len(result["approved"]), 3, result)
                    self.assertEqual(result["stocked"], int(day < 6), result)
                    self.assertEqual(len(rows), 3 * (day + 1))
                    self.assertTrue(rows[-1]["creator"]["topic_fallback"])
                    fifo = json.loads(path.read_text(encoding="utf8"))["fifo"]
                    if day < 6:
                        titles.append(fifo[-1]["data"]["topic"]["title"])
                    self.assertEqual(
                        [x["data"]["topic"]["title"] for x in fifo], titles[-6:]
                    )
                    no_calls = Mock(side_effect=AssertionError("repeat generation"))
                    self.assertFalse(run(r, live=True, ask=no_calls)["planned"])
                self.assertEqual(run(r, status=True)["reserve_days"], 2)
                last = rows[-1]
                original = last.pop(script_field(channel))
                result = run(r, live=True, ask=no_calls)
                self.assertEqual(result["restored"], [last["episode_id"]])
                self.assertEqual(last[script_field(channel)], original)
                self.assertEqual(result["reserve_count"], 6)
                for day in (7, 8):
                    r.now = lambda _day=day: NOW + dt.timedelta(days=_day)
                    outage = Mock(side_effect=TimeoutError("no response"))
                    result = run(r, live=True, ask=outage)
                    self.assertEqual(result["reserve_count"], 3 * (8 - day), result)
                    self.assertEqual(len(result["used_backups"]), 3)
                    self.assertFalse(result["deferred"])
                    self.assertTrue(
                        all(has_prepared_script(e, channel) for e in rows[-3:])
                    )
                    self.assertFalse(run(r, live=True, ask=outage)["used_backups"])
                self.assertEqual([e["title"] for e in rows[-6:]], titles[-6:])
                day = 9
                r.now = lambda _day=day: NOW + dt.timedelta(days=_day)
                self.assertEqual(len(run(r, live=True, ask=outage)["deferred"]), 3)

    def test_offline_library_refill_and_no_repeat_after_claim(self):
        from script_creator.reserve import reconcile
        from core.ci.dispatch import commands
        import shutil

        for channel in (TINY, "zinker"):
            r = self.runner(channel)
            folder = "tinygenius" if channel == TINY else "zinker"
            library = Path(__file__).resolve().parents[1] / folder / "data" / "reserve_library.json"
            shutil.copyfile(library, r.cfg.paths.data_dir / library.name)
            offline = Mock(side_effect=AssertionError("full reserve requested a model"))
            result = run(r, live=True, stock_only=True, ask=offline)
            self.assertEqual(result["reserve_count"], 6)
            self.assertEqual(result["planned"], [])
            r.save_episodes.assert_not_called()
            file = r.cfg.paths.data_dir / "creator_daily.json"
            initial = json.loads(file.read_text(encoding="utf8"))["fifo"]
            for item in initial:
                scenes = item["data"]["story"]["scenes"]
                self.assertGreaterEqual(len(scenes), 7)
                self.assertTrue(all(s.get("narration") and (s.get("visual_prompt") or s.get("image_prompt")) for s in scenes))
            journal = {"fifo": list(initial)}
            claimed = [{"creator": {"reserve_id": x["id"]}} for x in initial[:2]]
            current = reconcile(r.cfg, journal, claimed, [])
            self.assertEqual(current[:4], initial[2:])
            self.assertEqual(len({x["id"] for x in current}), 6)
            self.assertFalse(any(x in current for x in initial[:2]))
            self.assertEqual(len(reconcile(r.cfg, journal, claimed, [])), 6)
            with self.assertRaises(ValueError):
                commands({"INPUT_ACTION": "refill_reserve", "INPUT_CHANNEL": channel})
            self.assertIn("core.topics", commands({"INPUT_ACTION": "create_scripts", "INPUT_CHANNEL": channel})[0])

    def test_topic_fallback_rank_and_invalid_scores(self):
        from script_creator.agents.topic_critic import select

        topics = self.ask("topic critic", "", {"channel": TINY})["topics"]
        for topic, value in zip(topics, [68, 77, 94]):
            topic["scores"] = dict.fromkeys(TOPIC, value)
        topics.append(
            dict(topics[0], scores={}, title="Unsupported premise", category="math")
        )
        ask = Mock(return_value={"topics": topics})
        groups = select(ask, TINY, [], [], [], {}, [], 4, allow_best=True)
        self.assertEqual([g[0]["score"] for g in groups], [94, 77, 68])

    def test_writer_timeout_and_direct_recovery(self):
        from script_creator.reserve import pack

        r = self.runner(TINY)
        self.prepare(r, live=True)
        rows = r.load_episodes()["episodes"]
        path = r.cfg.paths.data_dir / "creator_daily.json"
        journal = json.loads(path.read_text(encoding="utf8"))
        journal["fifo"] = [
            pack(
                TINY,
                dict(journal["assignments"][str(i)][0], title=title),
                draft(True),
                rows[i - 1]["creator"],
            )
            for i, title in enumerate(
                ["Cooling in a desert", "Riddles of the coral reef"], 1
            )
        ]
        path.write_text(json.dumps(journal), encoding="utf8")
        r.now = lambda: NOW + dt.timedelta(days=1)
        for i, slot in enumerate(r.cfg.slots, 4):
            rows.append(
                dict(
                    episode_id=i,
                    slot=slot,
                    status="pending",
                    topic_source="llm_queue",
                    scheduled_date=r.now().date().isoformat(),
                    creator_locked=i == 6,
                )
            )

        def timeout(role, *args):
            if role == "writer":
                raise TimeoutError()
            result = self.ask(role, *args)
            if role == "topic critic":
                result["topics"][0]["title"] = "Mystery of migrating cranes"
            return result

        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            self.assertEqual(
                run(r, live=True, ep_id=4, ask=timeout)["used_backups"], [4]
            )
        no_calls = Mock(side_effect=AssertionError("recovery must be offline"))
        for eid in (6, 5, 5):
            result = run(r, live=True, recovery_only=True, ep_id=eid, ask=no_calls)
            self.assertEqual(result["reserve_count"], int(eid == 6))
        self.assertEqual(rows[3]["title"], "Cooling in a desert")
        self.assertEqual(rows[4]["title"], "Riddles of the coral reef")
        self.assertNotIn("creator", rows[5])

    def test_six_and_idempotence(self):
        for channel in (TINY, "zinker"):
            runner = self.runner(channel)
            with self.subTest(channel=channel):
                result = self.prepare(runner, live=True)
                self.assertEqual(result["approved"], [1, 2, 3], result)
                rows = runner.load_episodes()["episodes"]
                self.assertEqual(len({e["creator"]["category"] for e in rows}), 3)
                count = len(self.calls)
                self.assertFalse(self.prepare(runner, live=True)["planned"])
                self.assertEqual(count, len(self.calls))

    def test_catchup_finishes_selection_before_new_research(self):
        from script_creator.state import Deferred

        r = self.runner(TINY)
        r._is_quota_blocked = lambda e: False
        r._slot_publish_datetime = lambda *args: NOW

        def devotional_topic(role, *args):
            result = self.ask(role, *args)
            if role == "topic critic":
                result["topics"][0]["category"] = "devotional"
            elif role == "director":
                raise Deferred("director unavailable")
            return result

        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            run(r, live=True, ep_id=3, ask=devotional_topic)
        self.calls.clear()

        def finish_director(role, *args):
            result = self.ask(role, *args)
            if role == "director":
                result["scenes"][0]["deity"] = "bala_hanuman"
            return result

        with patch(
            "script_creator.agents.web_researcher.research",
            side_effect=AssertionError("existing script must run first"),
        ):
            result = run(r, live=True, catchup_slot="all", ask=finish_director)
        self.assertEqual(result["approved"], [3])
        self.assertEqual(self.calls, ["director"])
        self.assertEqual(result["stocked"], 0)

    def test_outage_with_complete_storyboard_needs_no_more_calls(self):
        runner = self.runner(TINY)
        runner._is_quota_blocked = lambda e: False
        runner._slot_publish_datetime = lambda *args: NOW
        today = NOW.date().isoformat()
        story = draft(True)
        plan = art(len(story["scenes"]))
        topic = dict(
            category="science",
            title="Elephant ear cooling mystery",
            angle="Cooling",
            query="elephant ears",
            news=None,
            score=95,
        )
        journal = dict(
            date=today,
            version=1,
            calls=10,
            approved={},
            errors={},
            rejected=[],
            assignments={"1": [topic]},
            selected={"1": dict(token="1:0", title=topic["title"], score=88)},
            progress={
                "1:0": dict(
                    stage="audit",
                    selected=True,
                    facts=[dict(claim=QUOTE, sources=[dict(quote=QUOTE)])],
                    draft=story,
                    art=plan,
                    assessment=dict(score=88, findings=[]),
                )
            },
        )
        runner.load_episodes()["episodes"].append(
            dict(
                episode_id=1,
                slot=next(iter(runner.cfg.slots)),
                status="pending",
                topic_source="llm_queue",
                scheduled_date=today,
                creator_pending=today,
            )
        )
        (runner.cfg.paths.data_dir / "creator_daily.json").write_text(
            json.dumps(journal), encoding="utf8"
        )
        offline = Mock(side_effect=AssertionError("provider retry"))
        result = run(runner, live=True, catchup_slot="all", ask=offline)
        self.assertEqual(result["approved"], [1])
        offline.assert_not_called()
        self.assertFalse(runner.load_episodes()["episodes"][0].get("creator_pending"))

    def test_future_slots_do_not_spend_early_catchup_calls(self):
        r = self.runner(TINY)
        r._is_quota_blocked = lambda e: False
        r._slot_publish_datetime = lambda *args: NOW + dt.timedelta(hours=1)
        result = run(
            r,
            live=True,
            catchup_slot="all",
            ask=Mock(side_effect=AssertionError("future slot")),
        )
        self.assertEqual(result["planned"], [])

    def test_single_pass_and_preview(self):
        self.assertTrue(LINEAR_MODE)
        self.assertEqual((MAX_SCRIPT_REWRITES, MAX_PROMPT_REPAIRS), (0, 0))
        runner = self.runner(TINY)
        result = self.prepare(runner, preview=True, ep_id=1)
        self.assertTrue(result["approved"], result)
        meta = result["approved"][0]["creator"]
        self.assertEqual(meta["revisions"], 0)
        self.assertEqual(meta["prompt_repairs"], 0)
        self.assertGreater(meta["score"], 0)
        self.assertEqual(self.calls.count("writer"), 1)
        self.assertEqual(self.calls.count("director"), 0)
        self.assertNotIn("independent senior script editor", self.calls)
        self.assertNotIn("scene prompt critic", self.calls)
        runner.save_episodes.assert_not_called()
        self.assertEqual(list(runner.cfg.paths.data_dir.iterdir()), [])

    def test_rejection_and_dry(self):
        runner = self.runner(TINY)
        self.prepare(runner)
        self.assertFalse(self.calls)

        def invalid_writer(role, *args):
            if role == "writer":
                bad = draft(True)
                bad["scenes"] = bad["scenes"][:5]
                return bad
            return self.ask(role, *args)

        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            result = run(runner, ask=invalid_writer, live=True, ep_id=1)
        self.assertIn("1", result["deferred"])
        self.assertEqual(self.calls.count("writer"), 0)
        self.assertFalse(runner.load_episodes()["episodes"])

    def test_linear_deterministic_score_and_no_critic_calls(self):
        for channel in (TINY, "zinker"):
            self.calls.clear()
            runner = self.runner(channel)
            result = self.prepare(runner, live=True, ep_id=1)
            self.assertEqual(result["approved"], [1], result)
            ep = runner.load_episodes()["episodes"][0]
            meta = ep["creator"]
            self.assertEqual((meta["revisions"], meta["prompt_repairs"]), (0, 0))
            self.assertGreater(meta["score"], 0)
            self.assertEqual(ep["critic_score"], meta["score"])
            self.assertNotIn("independent senior script editor", self.calls)
            self.assertNotIn("scene prompt critic", self.calls)
            self.assertEqual(self.calls.count("director"), 0)
            tomorrow = (NOW.date() + dt.timedelta(days=1)).isoformat()
            self.assertFalse(
                eligible(dict(ep, scheduled_date=tomorrow), channel, tomorrow)
            )

    def test_linear_graph_structure_and_legacy_resume(self):
        from langgraph.graph import END
        from script_creator.graph import editorial_graph, research_graph

        cfg = self.runner(TINY).cfg
        topic = dict(category="science", title="Fan puzzle", news=None, score=90)
        ep = dict(episode_id=1, title="Fan puzzle", series_key="science_mysteries")
        rgraph = research_graph(Mock(), TINY, NOW, {}, Mock())
        self.assertEqual(
            set(rgraph.get_graph().nodes),
            {"__start__", "research", "rank", "__end__"},
        )
        egraph = editorial_graph(Mock(), cfg, ep, topic, Mock())
        nodes = set(egraph.get_graph().nodes)
        self.assertEqual(nodes, {"__start__", "verify", "write", "direct", "__end__"})
        for removed in ("critique", "rewrite", "select", "audit"):
            self.assertNotIn(removed, nodes)

        # Legacy checkpoints resume cleanly without invoking critics/rewriters/directors.
        story = draft(True)
        plan = art(len(story["scenes"]))
        facts = [dict(claim=QUOTE, sources=[dict(quote=QUOTE)])]
        no_llm = Mock(side_effect=AssertionError("unexpected LLM call on resume"))
        g = editorial_graph(no_llm, cfg, ep, topic, Mock())
        for stage in ("critique", "rewrite", "select", "audit"):
            res = g.invoke(
                dict(stage=stage, facts=facts, draft=story, art=plan, assessment=dict(score=85))
            )
            self.assertTrue(res["job"]["scenes"])
            self.assertEqual(res["repairs"], 0)
        done = g.invoke(dict(job=story))
        self.assertEqual(done["job"], story)
        no_llm.assert_not_called()
        self.assertEqual(END, "__end__")

    def test_selected_script_survives_bad_visual_and_midnight(self):
        runner = self.runner(TINY)
        first = {"fail": True}

        def devotional_with_bad_visual(role, *args):
            result = self.ask(role, *args)
            if role == "topic critic":
                result["topics"][0]["category"] = "devotional"
            elif role == "director" and first["fail"]:
                first["fail"] = False
                # Missing deity key in devotional story fails visual.compose.
                return result
            elif role == "director":
                result["scenes"][0]["deity"] = "bala_hanuman"
            return result

        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            result = run(runner, ask=devotional_with_bad_visual, live=True, ep_id=1)
        self.assertIn("1", result["deferred"])
        self.assertFalse(result["approved"])
        runner.now = lambda: NOW + dt.timedelta(days=1)
        self.calls.clear()
        result = run(
            runner,
            ask=devotional_with_bad_visual,
            live=True,
            ep_id=1,
        )
        self.assertEqual(result["approved"], [1], result)
        self.assertEqual(self.calls, ["director"])
        self.assertEqual(len(runner.load_episodes()["episodes"]), 1)

    def test_search_engines_date_filter_and_dedupe(self):
        import sys
        from script_creator.agents.web_researcher import research

        session = Mock()
        session.get.return_value.json.return_value = {
            "hits": [
                dict(
                    title="Campus puzzle",
                    url="https://example.org/puzzle",
                    created_at=NOW.isoformat(),
                ),
                dict(
                    title="Stale news",
                    url="https://example.org/old",
                    created_at="2026-12-13T05:00:00Z",
                ),
            ]
        }

        def rss(session, url, **kwargs):
            if "bing.com" in url:
                return [
                    dict(
                        title="Moon phases",
                        url="https://example.org/moon",
                        published_at="Wed, 16 Dec 2026 10:00:00 GMT",
                        source="bing_news",
                    )
                ]
            return []

        with (
            patch.dict(sys.modules, {"ddgs": None}),
            patch("requests.Session") as make,
            patch(
                "script_creator.agents.web_researcher._fetch_google_news_rss",
                side_effect=rss,
            ),
            patch(
                "script_creator.agents.web_researcher._fetch_google_trends_rss",
                return_value=[],
            ),
        ):
            make.return_value.__enter__.return_value = session
            self.assertEqual(
                [r["publisher"] for r in research(TINY, NOW)],
                ["hn_algolia", "bing_news"],
            )

    def test_ownership(self):
        date = NOW.date().isoformat()
        ep = dict(
            status="pending",
            episode_id=7,
            title="Old",
            scheduled_date=date,
            script_override=[{}],
        )
        self.assertFalse(eligible(ep, TINY, date))
        ep["creator"] = dict(hash=fingerprint(ep), date="2026-12-16")
        self.assertTrue(eligible(ep, TINY, date))
        for change in (
            dict(title="Creator edit"),
            dict(creator_locked=True),
            dict(status="generated"),
            dict(custom_storyline="custom"),
            dict(status="uploaded"),
            dict(status="scheduled"),
        ):
            self.assertFalse(eligible({**ep, **change}, TINY, date))

    def test_visual_director_outage_retains_selected_script_for_retry(self):
        runner = self.runner(TINY)

        def model(role, *args):
            result = self.ask(role, *args)
            if role == "topic critic":
                result["topics"][0]["category"] = "devotional"
            elif role == "director":
                raise TimeoutError()
            return result

        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            result = run(runner, ask=model, live=True, ep_id=1)
        self.assertIn("1", result["deferred"])
        journal = json.loads(
            (runner.cfg.paths.data_dir / "creator_daily.json").read_text(encoding="utf8")
        )
        self.assertIn("1", journal["selected"])
        self.assertTrue(journal["progress"]["1:0"]["draft"]["scenes"])

    def test_selected_render_retry_stays_due(self):
        from core.pipeline.recovery import RecoveryMixin

        r = Mock()
        r.now.return_value = NOW
        r._episode_scheduled_date.return_value = NOW.date().isoformat()
        ep = dict(
            episode_id=7,
            creator=dict(selected=True),
            script_override=[dict(narration="Kept")],
        )
        RecoveryMixin._postpone_episode(r, ep, "Media unavailable", NOW.date())
        self.assertEqual(ep["scheduled_date"], NOW.date().isoformat())
        self.assertEqual(ep["script_override"][0]["narration"], "Kept")

    def test_old_policy_retry_is_bounded(self):
        runner = self.runner(TINY)
        self.channel = TINY
        path = runner.cfg.paths.data_dir / "creator_daily.json"
        topic = dict(
            title="Bee dance directions",
            angle="Finding flowers",
            category="animals",
            card="bee",
            news=None,
            score=84,
        )
        journal = dict(
            date=NOW.date().isoformat(),
            version=1,
            calls=24,
            progress={},
            errors={},
            approved={},
            assignments={"1": [topic]},
            refills={"1": 2},
            rejected=["1:0"],
            rejection_reasons={"1:0": "Script failed editorial gate"},
        )
        path.write_text(json.dumps(journal), encoding="utf8")
        self.scores = [79.5]
        result = run(runner, live=True, ep_id=1, ask=self.recovery_model)
        self.assertEqual(result["approved"], [1], result)
        self.assertEqual(self.calls.count("writer"), 1)
        self.assertEqual(
            json.loads(path.read_text(encoding="utf8"))["policy_retries"], ["1"]
        )
        self.assertFalse(
            run(runner, live=True, ep_id=1, ask=self.recovery_model)["planned"]
        )

    def test_verified_outage_resumes_next_day_without_research(self):
        r = self.runner(TINY)
        self.channel = TINY
        yesterday = NOW.date().isoformat()
        r.load_episodes()["episodes"].append(
            dict(
                episode_id=9,
                scheduled_date=yesterday,
                creator_pending=yesterday,
                topic_source="llm_queue",
                slot=next(iter(r.cfg.slots)),
                status="pending",
            )
        )
        topic = dict(
            card="bee",
            category="animals",
            title="A dancing bee",
            angle="Bee clues",
            score=79,
            news=None,
        )
        journal = dict(
            date=yesterday,
            version=1,
            calls=48,
            approved={},
            rejected=[],
            assignments={"9": [topic]},
            progress={
                "9:0": dict(
                    stage="verify",
                    facts=[dict(claim=QUOTE, sources=[dict(quote=QUOTE)])],
                )
            },
        )
        (r.cfg.paths.data_dir / "creator_daily.json").write_text(json.dumps(journal))
        r.now = lambda: NOW + dt.timedelta(days=1)
        result = self.prepare(r, live=True, ep_id=9)
        self.assertEqual(result["approved"], [9], result)
        self.assertNotIn("fact checker", self.calls)
        self.assertNotIn("topic critic", self.calls)

    def test_ist(self):
        self.assertTrue(recent("2026-12-15T18:30:00Z", NOW))
        self.assertFalse(recent("2026-12-15T18:29:59Z", NOW))
        self.assertFalse(recent("2026-12-17T12:00:00Z", NOW))
        self.assertFalse(recent(None, NOW))

    def test_evidence(self):
        report = self.ask("fact checker", None, None)
        self.assertTrue(supported(report, EVIDENCE))
        report["facts"][0]["disputed"] = True
        self.assertFalse(supported(report, EVIDENCE))
        self.assertFalse(supported(report, [dict(EVIDENCE[0], excerpt="unrelated")]))

    def test_deity(self):
        story = draft(True)
        plan = art(len(story["scenes"]))
        with self.assertRaises(ValueError):
            compose(TINY, "devotional", story, plan)
        plan["scenes"][0]["deity"] = "bala_hanuman"
        scene = compose(TINY, "devotional", story, plan)["scenes"][0]
        self.assertIn("simian", scene["visual_prompt"])
        self.assertTrue(scene["review_image"])

    def test_deity_bible_longest_entry_fits_without_truncating_anchor(self):
        bible = knowledge("deity_bible")
        longest_key = max(bible, key=lambda k: len(bible[k]))
        self.assertEqual(longest_key, "lakshmi")
        anchor = bible[longest_key]
        self.assertEqual(len(anchor), 554)
        story = draft(True)
        plan = art(len(story["scenes"]))
        plan["continuity"] = (
            "Same luminous golden temple courtyard with warm morning oil lamps, "
            "carved sandstone pillars, soft marigold garlands, gentle mist and sacred pond reflection"
        )
        realistic_40w_shot = (
            "Medium view of the radiant divine goddess seated calmly upon a wide open pink lotus "
            "over tranquil temple pond water while gentle golden oil lamps glow beside carved "
            "sandstone pillars and delicate marigold petals drift softly across the warm morning breeze"
        )
        self.assertGreaterEqual(len(realistic_40w_shot.split()), 38)
        plan["scenes"][0]["deity"] = longest_key
        plan["scenes"][0]["shot"] = realistic_40w_shot
        scene = compose(TINY, "devotional", story, plan)["scenes"][0]
        prompt = scene["visual_prompt"]
        self.assertLessEqual(len(prompt), TINY_PROMPT_MAX)
        self.assertTrue(prompt.startswith(anchor))
        self.assertTrue(prompt.endswith(FRAME_SUFFIX))
        self.assertTrue(scene["review_image"])

        zstory = draft(False)
        zplan = art(len(zstory["scenes"]))
        zscene = compose("zinker", "space", zstory, zplan)["scenes"][0]
        self.assertLessEqual(len(zscene["image_prompt"]), ZINKER_PROMPT_MAX)
        self.assertIn("astronaut helmets", zscene["image_prompt"])
        self.assertTrue(zscene["image_prompt"].endswith(FRAME_SUFFIX))

    def test_tiny_genius_strict_validation(self):
        validate_script(TINY, draft(True))
        # Reject wrong scene count (7 instead of 8).
        bad = draft(True)
        bad["scenes"] = bad["scenes"][:7]
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        # Reject Telugu script in subtitle_tenglish.
        bad = draft(True)
        bad["scenes"][0]["subtitle_tenglish"] = "ఏనుగు చెవులు"
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        # Reject uppercase or diacritics in subtitle_tenglish.
        bad = draft(True)
        bad["scenes"][0]["subtitle_tenglish"] = bad["scenes"][0]["subtitle_tenglish"].capitalize()
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        bad = draft(True)
        bad["scenes"][0]["subtitle_tenglish"] = bad["scenes"][0]["subtitle_tenglish"].replace("a", "ā", 1)
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        # Reject narration missing terminal punctuation.
        bad = draft(True)
        bad["scenes"][0]["narration"] = bad["scenes"][0]["narration"].rstrip(".?!")
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        # Reject out-of-range word count (< 85).
        bad = draft(True)
        for sc in bad["scenes"]:
            sc["narration"] = "ఏనుగు చెవులు."
            sc["subtitle_tenglish"] = "enugu chevulu."
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        # Reject subtitle/narration word-count delta > 2.
        bad = draft(True)
        bad["scenes"][0]["subtitle_tenglish"] = "ok."
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        # Reject visual_prompt over 260 characters.
        bad = draft(True)
        bad["scenes"][0]["visual_prompt"] = " ".join(["sunlit"] * 30) + " " + ("lantern" * 15)
        with self.assertRaises(ValueError):
            validate_script(TINY, bad)
        # Clamp pause_after_sec cleanly into [0.30, 0.55].
        clamped = draft(True)
        clamped["scenes"][0]["pause_after_sec"] = 2.0
        clamped["scenes"][1]["pause_after_sec"] = 0.05
        validate_script(TINY, clamped)
        self.assertEqual(clamped["scenes"][0]["pause_after_sec"], 0.55)
        self.assertEqual(clamped["scenes"][1]["pause_after_sec"], 0.30)

    def test_zinker_v2_schema_and_prompt_minimum(self):
        validate_script("zinker", draft(False))
        # Allow omitted speaker and default it to Narrator.
        omitted = draft(False)
        del omitted["scenes"][0]["speaker"]
        validate_script("zinker", omitted)
        self.assertEqual(omitted["scenes"][0]["speaker"], "Narrator")
        # Reject missing v2 top-level field.
        for field in ("hook", "hook_framework", "comment_cta", "end_card_text"):
            bad = draft(False)
            del bad[field]
            with self.assertRaises(ValueError):
                validate_script("zinker", bad)
        # Reject wrong scene count (7 instead of 8).
        bad = draft(False)
        bad["scenes"] = bad["scenes"][:7]
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        # Reject image_prompt shorter than 22 words or longer than 260 chars.
        bad = draft(False)
        bad["scenes"][0]["image_prompt"] = " ".join(["stickman"] * 21)
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        bad = draft(False)
        bad["scenes"][0]["image_prompt"] = " ".join(["watercolor"] * 25) + " " + ("notebook" * 5)
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        # Reject out-of-range duration_hint (must be 3.0-8.0).
        for bad_dur in (2.5, 8.5):
            bad = draft(False)
            bad["scenes"][0]["duration_hint"] = bad_dur
            with self.assertRaises(ValueError):
                validate_script("zinker", bad)
        # Reject caption exceeding 3 words or 18 chars.
        bad = draft(False)
        bad["scenes"][0]["on_screen_text"] = "one two three four"
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        bad = draft(False)
        bad["scenes"][0]["on_screen_text"] = "extraordinarilylong"
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        # Reject legacy non-Narrator speaker.
        bad = draft(False)
        bad["scenes"][0]["speaker"] = "MainDoodle"
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        # Reject sentence longer than 23 words.
        bad = draft(False)
        bad["scenes"][0]["narration"] = " ".join(["word"] * 24) + "."
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        # Reject word count below 80.
        bad = draft(False)
        for sc in bad["scenes"]:
            sc["narration"] = "The small spoon slipped quietly."
        with self.assertRaises(ValueError):
            validate_script("zinker", bad)
        # Clamp pause_after_sec cleanly into [0.30, 0.55].
        clamped = draft(False)
        clamped["scenes"][0]["pause_after_sec"] = 1.2
        clamped["scenes"][1]["pause_after_sec"] = 0.05
        validate_script("zinker", clamped)
        self.assertEqual(clamped["scenes"][0]["pause_after_sec"], 0.55)
        self.assertEqual(clamped["scenes"][1]["pause_after_sec"], 0.30)

    def test_channel_isolation_and_no_secret_leakage(self):
        tiny_runner = self.runner(TINY)
        zinker_runner = self.runner("zinker")
        self.prepare(tiny_runner, live=True, ep_id=1)
        self.prepare(zinker_runner, live=True, ep_id=1)
        tiny_ep = tiny_runner.load_episodes()["episodes"][0]
        zinker_ep = zinker_runner.load_episodes()["episodes"][0]
        self.assertEqual(tiny_ep["creator"]["category"], "science")
        self.assertEqual(zinker_ep["creator"]["category"], "school")
        self.assertNotEqual(tiny_runner.cfg.paths.data_dir, zinker_runner.cfg.paths.data_dir)
        for r in (tiny_runner, zinker_runner):
            journal_text = (r.cfg.paths.data_dir / "creator_daily.json").read_text(encoding="utf8")
            blob = journal_text + json.dumps(r.load_episodes())
            for secret_marker in ("AIza", "gsk_", "GITHUB_TOKEN", "CLIENT_SECRET", "API_KEY"):
                self.assertNotIn(secret_marker, blob)

    def test_image_failure(self):
        ep = {"creator": {"reserve": 12}}
        scene = dict(id=1, review_image=True, visual_prompt="Bala Hanuman")
        ledger = Mock()
        retry = Mock(return_value=True)
        with patch(
            "script_creator.agents.image_reviewer.inspect",
            return_value={"correct": False, "fix": "tail"},
        ):
            for _ in range(2):
                with self.assertRaises(ImagePostponeError):
                    verify(None, ep, [scene], [None], ledger, retry)
        ledger.reserve_image.assert_called_once_with(
            label="creator_retry", reserve_images=12
        )
        retry.assert_called_once()

    def test_resume_and_fill_remaining(self):
        from script_creator.state import Deferred

        runner = self.runner(TINY)

        def interrupt(role, *args):
            result = self.ask(role, *args)
            if role == "topic critic":
                result["topics"][0]["category"] = "devotional"
            elif role == "director":
                raise Deferred("director unavailable")
            return result

        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            result = run(runner, ask=interrupt, live=True, ep_id=1)
        self.assertIn("1", result["deferred"])

        def resume_model(role, *args):
            result = self.ask(role, *args)
            if role == "director":
                result["scenes"][0]["deity"] = "bala_hanuman"
            return result

        self.calls.clear()
        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            result = run(runner, ask=resume_model, live=True)
        self.assertEqual(result["approved"], [1, 2, 3], result)
        # Slot 1 resumes at director (no rewrite); writers only run for slots 2, 3 + any stocked reserve.
        self.assertEqual(self.calls.count("director"), 1)
        self.assertEqual(self.calls.count("writer"), 2 + result["stocked"])

    def test_evergreen_fallback(self):
        runner = self.runner(TINY)

        def rank(role, *args):
            result = self.ask(role, *args)
            if role == "topic critic":
                result["topics"].insert(
                    0, dict(result["topics"][0], source=0, title="Fresh discovery")
                )
            return result

        fresh = dict(
            url="https://example.org",
            title="Fresh discovery",
            excerpt=QUOTE,
            date=NOW.isoformat(),
        )
        with (
            patch(
                "script_creator.agents.web_researcher.research", return_value=[fresh]
            ),
            patch(
                "script_creator.agents.fact_checker.sources", side_effect=[[], EVIDENCE]
            ),
        ):
            result = run(runner, ask=rank, preview=True, ep_id=1)
        meta = result["approved"][0]["creator"]
        self.assertEqual(meta["category"], "science")
        self.assertIsNone(meta["source"])

    def test_staged_slots_do_not_change_backlog(self):
        runner = self.runner(TINY)
        slot = next(iter(runner.cfg.slots))
        pending = dict(
            episode_id=666,
            status="pending",
            slot=slot,
            scheduled_date=NOW.date().isoformat(),
            topic_source="llm_queue",
        )
        generated = dict(
            pending,
            episode_id=45,
            slot="slot_2_1030",
            status="generated",
            playlist_order=7,
        )
        runner.load_episodes()["episodes"].extend([generated.copy(), pending])
        result = self.prepare(runner, live=True)
        self.assertEqual(result["approved"], [666, 667, 668])
        self.assertEqual(runner.load_episodes()["episodes"][0], generated)
        self.assertEqual(pending["slot"], slot)

    def test_vision_unavailable_and_correction(self):
        ep = {"creator": {"reserve": 12}}
        scenes = [
            dict(id=i, review_image=True, visual_prompt="Bala Hanuman") for i in (1, 2)
        ]
        retry = Mock(return_value=True)
        ledger = Mock()
        with patch(
            "script_creator.agents.image_reviewer.inspect",
            side_effect=[None, {"correct": False}, {"correct": True}],
        ):
            verify(None, ep, scenes, [None, None], ledger, retry)
        self.assertEqual(ep["creator"]["images"]["1"]["status"], "unverified")
        self.assertEqual(ep["creator"]["images"]["2"]["status"], "accepted")
        retry.assert_called_once()

    def test_observed_metrics(self):
        from script_creator.metrics import observe, summary

        cfg = self.runner(TINY).cfg
        rows = [dict(episode_id=2, creator={"category": "history"})]
        item = dict(
            episode_id=2, views=300, subscribers_gained=3, published_at=NOW.isoformat()
        )
        for hours in (46, 48, 60, 168):
            item["shares"] = hours
            observe(
                cfg,
                rows,
                dict(
                    updated_at=(NOW + dt.timedelta(hours=hours)).isoformat(),
                    youtube={"videos": [item]},
                ),
            )
        result = summary(cfg)["history"]
        self.assertEqual(result["youtube_48h_shares"], 48)
        self.assertEqual(result["youtube_168h_subscriptions_per_view"], 0.01)

    def test_script_store_round_trip(self):
        from core.scripts_store import (
            hydrate_episodes_from_scripts_file,
            sync_scripts_file,
        )

        for channel in (TINY, "zinker"):
            runner = self.runner(channel)
            paths = runner.cfg.paths
            object.__setattr__(paths, "scripts_file", paths.data_dir / "scripts.json")
            self.prepare(runner, live=True)
            state = runner.load_episodes()
            sync_scripts_file(runner.cfg, state)
            self.assertEqual(
                hydrate_episodes_from_scripts_file(runner.cfg, state), [], channel
            )
            for ep in state["episodes"]:
                self.assertEqual(ep["creator"]["hash"], fingerprint(ep))

    def test_devotional_images_never_fall_back_to_stock(self):
        from tinygenius import episode_generator as renderer

        ledger = Mock()
        ledger.reserve_image.return_value = False
        ep = dict(
            episode_id=10000,
            series_key="devotional_stories",
            creator={"category": "devotional"},
        )
        scene = dict(id=1, visual_prompt="Bala Hanuman", deity="bala_hanuman")
        with (
            patch.object(renderer, "_get_cloudflare_ledger", return_value=ledger),
            patch.object(renderer, "_select_third_party_scene_ids", return_value={1}),
            patch.object(renderer, "generate_gemini_scene_image", return_value=False),
            patch.object(renderer, "fetch_third_party_visual") as stock,
        ):
            with self.assertRaises(renderer.EpisodePostponeError):
                renderer._render_scenes_for_episode(
                    ep, [scene], self.root / "test_images"
                )
            stock.assert_not_called()

    def recovery_model(self, role, instruction, data, *args):
        if role == "topic critic":
            self.channel = data["channel"]
            if not data["cards"]:
                return {"topics": []}
            choices = (
                [
                    ("bee", "animals", "How a hive sends directions without a phone"),
                    ("math", "math", "The ribbon with only one side"),
                    ("space", "space", "Borrowed light on a moonlit night"),
                ]
                if self.channel == TINY
                else [
                    ("exams", "exams", "My timetable studied harder than I did"),
                    ("orbit", "space", "The silent karaoke concert in orbit"),
                    ("social", "social", "Seventeen tabs and one missing assignment"),
                ]
            )
            return {
                "topics": [
                    dict(
                        category=c,
                        title=t,
                        angle=t,
                        query=t,
                        source=None,
                        card=k,
                        scores=dict.fromkeys(TOPIC, 91),
                    )
                    for k, c, t in choices
                    if k in data["cards"]
                ]
            }
        if role == "fact checker":
            excerpt = data["evidence"][0]["excerpt"]
            return dict(
                verified=True,
                facts=[
                    dict(
                        claim=excerpt,
                        disputed=False,
                        evidence=[dict(index=0, quote=excerpt)],
                    )
                ],
            )
        return self.ask(role, instruction, data, *args)

    def test_recover_december_slots_and_full_day_without_search(self):
        for channel in (TINY, "zinker"):
            r = self.runner(channel)
            tiny = channel == TINY
            ids = [15, 103, 102] if tiny else [31, 32, 33]
            state = r.load_episodes()
            for eid, slot in zip(ids, r.cfg.slots):
                state["episodes"].append(
                    dict(
                        episode_id=eid,
                        slot=slot,
                        status="uploaded" if eid == 31 else "pending",
                        scheduled_date=NOW.date().isoformat(),
                        topic_source="llm_queue",
                    )
                )
            reasons = {"15": "animals"} if tiny else {"32": "exams", "33": "space"}
            journal = dict(
                date=NOW.date().isoformat(),
                version=1,
                calls=1 if tiny else 3,
                errors={},
                progress={},
                approved={},
                rejected=[i + ":0" for i in reasons],
                assignments={
                    i: [dict(category=c, title="Former " + c, angle="Old")]
                    for i, c in reasons.items()
                },
            )
            path = r.cfg.paths.data_dir / "creator_daily.json"
            path.write_text(json.dumps(journal))
            with (
                patch("script_creator.agents.web_researcher.research", return_value=[]),
                patch(
                    "script_creator.agents.web_researcher.ddg_text",
                    side_effect=AssertionError("unexpected search"),
                ),
                patch(
                    "script_creator.runner.knowledge",
                    side_effect=lambda k: {} if k == "legacy_auto" else knowledge(k),
                ),
            ):
                result = run(r, live=True, ask=self.recovery_model)
                self.assertEqual(result["approved"], ids if tiny else ids[1:], result)
                last_score = next(
                    e for e in state["episodes"] if e["episode_id"] == ids[-1]
                )["creator"]["score"]
                self.assertGreater(last_score, 0)
                for ep in state["episodes"]:
                    if ep["episode_id"] == 31:
                        self.assertNotIn("creator", ep)
                        continue
                    meta = ep["creator"]
                    self.assertTrue(
                        meta["facts"][0]["sources"][0]["url"].startswith("https://")
                    )
                    if str(ep["episode_id"]) in reasons:
                        self.assertEqual(
                            meta["category"], reasons[str(ep["episode_id"])]
                        )
                self.assertFalse(run(r, live=True, ask=self.recovery_model)["planned"])
                path.unlink()
                state["episodes"].clear()
                result = run(r, live=True, ask=self.recovery_model)
                self.assertEqual(result["approved"], [1, 2, 3], result)

    def test_evidence_diagnostics(self):
        from script_creator.agents import fact_checker
        from script_creator.state import Deferred

        with patch.object(fact_checker, "sources", return_value=[]):
            with self.assertRaisesRegex(Deferred, "No usable"):
                fact_checker.check(self.ask, TINY, {})

        with patch.object(
            fact_checker,
            "sources",
            return_value=[dict(EVIDENCE[0], excerpt="wrong source")],
        ):
            with self.assertRaisesRegex(Deferred, "Invalid quotation"):
                fact_checker.check(self.ask, TINY, {})

    def test_card_index_and_exhausted_category(self):
        from script_creator.agents.fact_checker import check
        from script_creator.runner import refill
        from script_creator.state import Deferred

        topic = dict(
            card="bee", category="animals", title="Honeybee directions", angle="Dance"
        )
        ref = dict(index=0)
        ask = Mock(
            return_value=dict(
                verified=True,
                facts=[
                    dict(claim="Distance and direction", disputed=False, evidence=[ref])
                ],
            )
        )
        self.assertEqual(
            check(ask, TINY, topic)[0]["sources"][0]["quote"],
            knowledge("evergreen")["bee"]["excerpt"],
        )
        ref.update(index=1)
        with self.assertRaises(Deferred):
            check(ask, TINY, topic)
        journal = dict(
            assignments={"15": [topic]}, rejected=["15:0"], refills={"15": 1}
        )
        gap = [dict(episode_id=15)]
        self.assertEqual(
            refill(
                self.recovery_model,
                TINY,
                journal,
                gap,
                dict(used=[], titles=[], recent=[], metrics={}),
                Mock(),
            ),
            gap,
        )
        self.assertNotEqual(journal["assignments"]["15"][-1]["category"], "animals")

    def test_html_results_cannot_borrow_another_snippet(self):
        from core.shared.web_search import _via_html

        html = (
            '<a class="result__a" href="https://a.example">First</a>'
            '<a class="result__a" href="https://b.example">Second</a>'
            '<div><a class="result__snippet">Reliable <b>evidence</b> here</a></div>'
        )
        with patch("requests.post", return_value=Mock(ok=True, text=html)):
            rows = _via_html(
                "query", region="in-en", timelimit=None, max_results=3, safesearch="on"
            )
        self.assertEqual([r["body"] for r in rows], ["", "Reliable evidence here"])

    def test_recovery_only_accepts_reviewed_sourced_categories(self):
        from script_creator.agents.topic_critic import select

        cards = knowledge("evergreen")
        valid = dict(
            category="animals",
            title="The hive points the way",
            angle="Bee movement",
            query="honey bee waggle dance",
            source=None,
            card="bee",
            scores=dict.fromkeys(TOPIC, 90),
        )
        for update in (
            {"scores": dict.fromkeys(TOPIC, 59)},
            {"card": "unknown"},
            {"category": "math"},
            {"source": 0},
        ):
            ask = Mock(return_value={"topics": [{**valid, **update}]})
            self.assertFalse(select(ask, TINY, [], [], [], {}, [], 3, cards=cards))
        self.assertFalse(
            select(
                Mock(return_value={"topics": [valid]}),
                TINY,
                [],
                [valid["title"]],
                [],
                {},
                [],
                3,
                cards=cards,
            )
        )

    def test_empty_search_recovers_only_evergreen_reference(self):
        from script_creator.agents.web_researcher import sources

        topic = dict(query="Honey bee", category="animals")
        with (
            patch("script_creator.agents.web_researcher.ddg_text", return_value=[]),
            patch("requests.get") as get,
        ):
            get.return_value.json.return_value = {
                "query": {
                    "pages": [dict(title="Honey bee", lastrevid=1245, extract=QUOTE)]
                }
            }
            self.assertEqual(
                sources(topic)[0]["url"],
                "https://en.wikipedia.org/w/index.php?oldid=1245",
            )
            topic["news"] = dict(publisher="google_news", title="Bees", excerpt="Bees")
            self.assertFalse(sources(topic))
            get.assert_called_once()

    def test_expired_backlog_cache_cannot_reach_upload_without_media(self):
        from core.pipeline.execution import ExecutionMixin

        runner = Mock()
        runner.cfg.slots = {"primary": None}
        runner._is_quota_blocked.return_value = False
        runner._effective_targets.return_value = {"yt", "ig", "fb"}
        runner.plugin.resolve_media_path.return_value = self.root / "missing.mp4"
        runner.plugin.generate_episode_media.side_effect = RuntimeError(
            "entered renderer"
        )
        ep = dict(
            episode_id=50,
            slot="backlog",
            status="generated",
            instagram_url="instagram",
            facebook_url="facebook",
            storage_video_url="https://res.cloudinary.com/demo/video/upload/expired.mp4",
        )
        with patch("core.pipeline.execution.requests.get") as get:
            get.return_value = Mock(ok=False, status_code=503, content=b"", text="")
            self.assertTrue(ExecutionMixin.process_episode(runner, ep))
            runner.plugin.generate_episode_media.assert_not_called()
            get.return_value = Mock(ok=False, status_code=404)
            with self.assertRaisesRegex(RuntimeError, "entered renderer"):
                ExecutionMixin.process_episode(runner, ep)
            runner.plugin.generate_episode_media.assert_called_once_with(
                ep, force=False
            )
            runner.yt.upload_short.assert_not_called()
            self.assertNotIn("storage_video_url", ep)
            self.assertEqual(
                (ep["instagram_url"], ep["facebook_url"]), ("instagram", "facebook")
            )

    def test_dispatch(self):
        for ch in (TINY, "zinker"):
            self.assertIn(
                "--dry-run",
                commands(
                    dict(
                        INPUT_CHANNEL=ch,
                        INPUT_ACTION="create_scripts",
                        INPUT_DRY_RUN="true",
                    )
                )[0],
            )
