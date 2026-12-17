"""Offline fixtures. No publishing or external model calls."""

import datetime as dt
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.config import ChannelRegistry
from core.ci.dispatch import commands
from script_creator.agents.image_reviewer import verify, ImagePostponeError
from script_creator.agents.web_researcher import recent
from script_creator.config import TINY, TOPIC, RUBRIC
from script_creator.runner import run, eligible
from script_creator.state import fingerprint
from script_creator.validators.factual import supported
from script_creator.validators.visual import compose

NOW = dt.datetime(
    2026, 12, 17, 6, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30))
)
QUOTE = "An elephant has large ears that help release body heat."
EVIDENCE = [dict(host="zoo.example", url="https://zoo.example/info", excerpt=QUOTE)]


def draft(tiny):
    if tiny:
        lines = [
            "ఏనుగు చెవులు అంత పెద్దగా ఎందుకు ఉంటాయో తెలుసా?",
            "ఎండలో అది చెవులు ఇలా ఊపుతుంది.",
            "ఆ చెవుల్లో చిన్న రక్త నాళాలు ఉంటాయి.",
            "వాటిలో వెచ్చని రక్తం మెల్లగా కదులుతుంది.",
            "ఇప్పుడు ఒక్కసారి నువ్వు ఊహించి చెప్పు?",
            "గాలి తగిలితే వేడి ఏం అవుతుంది?",
            "కొంత వేడి బయటకు పోతుంది.",
            "చెవులు అలా వేడిని తగ్గించడానికి సాయం చేస్తాయి.",
            "అదే దాని చిన్న ఫ్యాన్ లాంటిది.",
            "నీ చేతికి గాలి తగిలితే ఎలా ఉంటుంది?",
        ]
    else:
        lines = [
            "Bro, where are you?",
            "Two minutes away, I swear.",
            "I can hear your fan.",
            "That's the wind outside.",
            "Then why is your pillow moving?",
            "Wait, my camera is on?",
            "Yes. So where are you?",
            "Two minutes away from getting up.",
        ]
    return dict(
        title="Fan puzzle",
        takeaway="cooling",
        guess_prompt="Guess?",
        cheat_sheet=["Ears", "Wind", "Heat"],
        scenes=[
            dict(
                id=i,
                title="Fan",
                name="Beat",
                narration=line,
                subtitle_tenglish="nee chethiki gaali thagilithe ela untundi?",
                delivery="curious",
                pause_after_sec=0.12,
                image_query="elephant ear",
                speaker="MainDoodle" if i % 2 else "CalmFriend",
                on_screen_text="WAIT",
                visual_prompt="An elephant flaps its enormous ears under the midday sun.",
                image_prompt=f"Watercolor stickman with wide open eyes turns to a ceiling fan at angle {i} by a pillow",
            )
            for i, line in enumerate(lines, 1)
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
        object.__setattr__(cfg.paths, "data_dir", self.root / channel)
        cfg.paths.data_dir.mkdir()
        state = {"episodes": []}
        return SimpleNamespace(
            cfg=cfg,
            now=lambda: NOW,
            load_episodes=lambda: state,
            _apply_studio_readback=Mock(),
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
        if role == "independent senior script editor":
            return dict(
                safe=True,
                supported=True,
                scores=dict.fromkeys(
                    RUBRIC[self.channel], self.scores.pop(0) if self.scores else 95
                ),
            )
        if role == "director":
            return art(len(data["story"]["scenes"]))
        if role == "scene prompt critic":
            score = 72 if self.bad_art else 94
            self.bad_art = max(0, self.bad_art - 1)
            return dict(
                scenes=[
                    dict(id=sc["id"], score=score, correct=True)
                    for sc in data["scenes"]
                ]
            )
        raise AssertionError(role)

    def prepare(self, runner, **kwargs):
        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            return run(runner, ask=self.ask, **kwargs)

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

    def test_revisions_and_preview(self):
        runner = self.runner(TINY)
        self.scores = [74, 83, 96]
        self.bad_art = 1
        result = self.prepare(runner, preview=True, ep_id=1)
        self.assertTrue(result["approved"], result)
        self.assertEqual(result["approved"][0]["creator"]["revisions"], 2)
        self.assertEqual(self.calls.count("director"), 2)
        runner.save_episodes.assert_not_called()
        self.assertEqual(list(runner.cfg.paths.data_dir.iterdir()), [])

    def test_rejection_and_dry(self):
        runner = self.runner(TINY)
        self.prepare(runner)
        self.assertFalse(self.calls)
        self.scores = [55] * 3
        result = self.prepare(runner, live=True, ep_id=1)
        self.assertIn("1", result["deferred"])
        self.assertEqual(self.calls.count("writer"), 3)
        self.assertFalse(runner.load_episodes()["episodes"])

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
        plan = art(10)
        with self.assertRaises(ValueError):
            compose(TINY, "devotional", draft(True), plan)
        plan["scenes"][0]["deity"] = "bala_hanuman"
        scene = compose(TINY, "devotional", draft(True), plan)["scenes"][0]
        self.assertIn("simian", scene["visual_prompt"])
        self.assertTrue(scene["review_image"])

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
            if role == "director":
                raise Deferred("director unavailable")
            return self.ask(role, *args)

        with (
            patch("script_creator.agents.web_researcher.research", return_value=[]),
            patch("script_creator.agents.fact_checker.sources", return_value=EVIDENCE),
        ):
            result = run(runner, ask=interrupt, live=True, ep_id=1)
        self.assertIn("1", result["deferred"])
        result = self.prepare(runner, live=True)
        self.assertEqual(result["approved"], [1, 2, 3], result)
        self.assertEqual(self.calls.count("writer"), 3)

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
