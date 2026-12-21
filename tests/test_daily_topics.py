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
                narration="ఈ light ఎలా పని చేస్తుందో తెలుసా?"
                if tiny
                else "I packed the wrong lunch again!",
                speaker="MainDoodle",
                subtitle_tenglish="Ee light ela pani chesthundo telusa?",
                image_query="light",
                image_prompt="Close up of a surprised stickman opening a lunch box near a bright classroom window",
            )
            for _ in range(8)
        ],
    )


class DailyTopics(unittest.TestCase):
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
            client.generate_json.return_value = (draft(tiny), "mock")
            topic = dict(
                title="Light",
                category=topics.SLOTS[channel][0],
                angle="Where did the light go?",
            )
            ep = topics.write_story(
                cfg, dict(episode_id=1, creator_pending="old"), topic, client
            )
            self.assertNotIn("creator_pending", ep)
            self.assertTrue(topics.has_prepared_script(ep, cfg.creative_plugin))
            client.generate_json.assert_called_once()
            if tiny:
                self.assertIn(
                    "Tenglish", client.generate_json.call_args.kwargs["system_prompt"]
                )
                self.assertEqual(ep["topic_category"], "tech")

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

        with patch("core.topics.write_story", side_effect=story) as writer:
            self.assertEqual(topics.prepare(runner, state, live=True), [])
            self.assertEqual(topics.prepare(runner, state, live=True), [])
            self.assertEqual(writer.call_count, 3)
            self.assertEqual(runner.save_episodes.call_count, 3)
            self.assertEqual(
                [e["title"] for e in state["episodes"]],
                ["inventions", "devotional", "science"],
            )
            state["episodes"][0].pop("script_override")
            state["episodes"][0]["creator_locked"] = True
            topics.prepare(runner, state, live=True)
            self.assertEqual(writer.call_count, 3)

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
                due_check.check("tiny_genius", root, "2026-12-21T07:29:00+05:30")[0]
            )
            self.assertEqual(
                due_check.check("tiny_genius", root, "2026-12-21T07:30:00+05:30")[1][
                    "reason"
                ],
                "missing_daily_topics",
            )
