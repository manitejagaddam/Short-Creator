import datetime as dt
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tinygenius import compilations as films
from tinygenius.devotional_series import art_direction, next_topic
from tinygenius.long_episode import next_regular_series

DAY = dt.date(2026, 12, 22)


def catalog(count):
    episodes = []
    for day in range(count):
        topic = next_topic(episodes, DAY + dt.timedelta(days=day))
        episodes.append(
            dict(
                episode_id=day + 1,
                topic_reference=topic,
                title=topic["title"],
                youtube_url=f"https://www.youtube.com/shorts/{day}",
                scheduled_date=(DAY + dt.timedelta(days=day)).isoformat(),
            )
        )
    return episodes


class Series(unittest.TestCase):
    def test_narrated_opening_and_resolution_do_not_require_questions(self):
        from tinygenius.content_brain import (
            _eval_open_curiosity_loop,
            _eval_zero_sec_hook,
        )

        scenes = [
            dict(
                speaker="Narrator",
                narration="మథుర నిద్రలో ఉంది. కానీ ఆ జైలులో ఇద్దరికి నిద్ర పట్టలేదు.",
            ),
            dict(speaker="Narrator", narration="చివరికి ఆ పెద్ద తలుపు దానంతట అదే తెరుచుకుంది."),
        ]
        self.assertGreaterEqual(_eval_zero_sec_hook({}, scenes, {}, [])[0], 85)
        self.assertEqual(_eval_open_curiosity_loop({}, scenes)[0], 100)
        scenes[0]["narration"] = ""
        self.assertEqual(_eval_zero_sec_hook({}, scenes, {}, [])[0], 0)

    def test_publication_drives_progress(self):
        rows = catalog(14)
        self.assertIn("newborn", art_direction(rows[0]["topic_reference"]))
        self.assertIn("cowherd", art_direction(rows[-1]["topic_reference"]))
        self.assertEqual(len({r["title"] for r in rows}), 14)
        self.assertIsNone(next_topic(rows[:4], DAY + dt.timedelta(days=3)))
        rows[3].pop("youtube_url")
        self.assertIsNone(next_topic(rows, DAY + dt.timedelta(days=20)))
        self.assertEqual(list(films.editions(rows)), [])

    def test_editions_and_regular_rotation(self):
        rows = catalog(14)
        self.assertFalse(list(films.editions(rows[:6])))
        self.assertEqual(len(list(films.editions(rows[:7]))), 1)
        self.assertEqual(len(list(films.editions(rows[:13]))), 1)
        plans = list(films.editions(reversed(rows)))
        self.assertEqual([len(p[2]) for p in plans], [7, 7, 14])
        self.assertEqual(plans[0][2] + plans[1][2], rows)
        self.assertEqual(plans[2][2], rows)
        regular = [dict(series_key="magical_math")]
        for kind in [
            "devotional_stories",
            "science_mysteries",
            "devotional_stories",
            "animals_inventions",
        ]:
            from tinygenius.long_episode import series_fields

            self.assertEqual(
                series_fields(next_regular_series(regular)[0])["series_key"], kind
            )
            regular.append(dict(series_key=kind))

    def test_weekly_arcs(self):
        rows = catalog(42)
        self.assertEqual(
            [films.chapter(e)["deity"] for e in rows],
            ["Krishna"] * 14 + ["Rama"] * 21 + ["Durga"] * 7,
        )
        self.assertIn("Raktabija", rows[-2]["title"])
        self.assertEqual(
            [len(x[2]) for x in films.editions(rows)], [7, 7, 14, 7, 7, 7, 21, 7]
        )
        self.assertFalse(
            any(k == "rama-1-complete" for k, _, _ in films.editions(rows[:34]))
        )
        self.assertEqual(len(list(films.editions(rows[:28]))), 5)

    def test_krishna_bank_and_daily_reuse(self):
        from core.runner import ChannelRegistry
        from core.topics import prepare
        from core.uploaders import MetaChannelUploader
        from tinygenius import series_scripts as bank

        cfg = ChannelRegistry.load("tiny_genius")
        saved = bank.load(cfg)
        history = []
        runner = Mock(cfg=cfg)
        from tinygenius.story_library import catalog, saved_script

        for topic in catalog():
            item = topic["chapter"]
            n = item["legacy"]
            if not n:
                continue
            day = DAY + dt.timedelta(days=item["position"] - 1)
            runner.now.return_value = dt.datetime.combine(day, dt.time(6))
            with (
                patch("core.topics.LLMClient", side_effect=AssertionError("rewritten")),
                patch("tinygenius.story_library.daily", return_value=topic),
                patch.object(bank, "load", return_value=saved),
            ):
                # An old episode number alone is insufficient evidence of a match.
                self.assertIsNone(saved_script({str(n): saved[str(n)]}, topic))
                saved[str(item["index"])] = dict(saved[str(n)], topic_reference=topic)
                self.assertIsNotNone(saved_script(saved, topic))
                self.assertEqual(
                    prepare(
                        runner, {"episodes": history}, live=True, slot="slot_1_0730"
                    ),
                    [],
                )
            ep = history[-1]
            self.assertEqual(ep["script_override"], saved[str(n)]["script_override"])
            self.assertEqual(len(ep["script_override"]), 8)
            self.assertTrue(
                all(
                    s["subtitle_tenglish"] and s["visual_prompt"] and s["narration"]
                    for s in ep["script_override"]
                )
            )
            self.assertEqual(films.chapter(ep)["index"], item["index"])
            self.assertFalse(ep["use_mascot"])
            self.assertIn(
                f"chapter_{item['index']:04d}",
                MetaChannelUploader._cloudinary_public_id(
                    runner, ep, Path("video.mp4")
                ),
            )
            ep.update(status="uploaded", youtube_url=f"video-{n}")
        self.assertEqual(len(list(films.editions(history))), 0)

    def test_prefill_resumes_once(self):
        from tinygenius import series_scripts as bank

        with tempfile.TemporaryDirectory() as d:
            cfg = Mock()
            cfg.paths.data_dir = Path(d)
            calls = []

            def write(cfg, ep, topic, client):
                i = topic["chapter"]["index"]
                if len(calls) == 5 and not client:
                    raise ValueError("Writer returned no JSON")
                calls.append(i)
                return dict(
                    topic_reference=topic, script_override=[dict(narration=str(i))]
                )

            with patch("core.topics.write_story", side_effect=write):
                bank.prepare_ahead(cfg, [], DAY, None)
                self.assertEqual(len(bank.load(cfg)), 5)
                bank.prepare_ahead(cfg, [], DAY, Mock())
                bank.prepare_ahead(cfg, [], DAY, Mock())
            self.assertEqual(calls[:6], [10001, 15, 10002, 16, 10003, 17])
            self.assertEqual(len(calls), 28)
            self.assertEqual(len(set(calls)), 28)

    def test_resume_and_skip_without_budget(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            runner = Mock()
            runner.cfg.paths.data_dir = root
            runner.cfg.made_for_kids = True
            runner.load_episodes.return_value = {"episodes": catalog(14)}
            with (
                patch.object(films.lh, "regular_shorts_complete", return_value=True),
                patch.object(films, "normalize", return_value=35),
                patch.object(films, "fetch_clip") as fetch,
                patch.object(films, "assemble"),
                patch.object(films.lh, "verify_16x9_video", return_value=(True, "")),
                patch.object(films, "guarded") as guard,
            ):
                runner.quota.can_spend.return_value = False
                films.publish_ready(runner, root)
                fetch.assert_not_called()
                runner.quota.can_spend.return_value = True
                guard.return_value.side_effect = [
                    dict(video_id=str(i)) for i in range(3)
                ]
                runner.now.return_value = dt.datetime(2026, 12, 31)
                films.publish_ready(runner, root)
                films.publish_ready(runner, root)
                self.assertEqual(fetch.call_count, 14)
                self.assertEqual(guard.call_count, 3)
                state = json.loads(
                    (root / "compilations.json").read_text(encoding="utf8")
                )
                self.assertEqual(
                    state["krishna-leela-complete"]["source_ids"], list(range(1, 15))
                )

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed"
    )
    def test_real_compilation(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            src = folder / "test.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=s=180x320:r=30:d=0.4",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=500:duration=0.4",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(src),
                ],
                check=True,
            )
            part = folder / "part.mp4"
            films.normalize(src, part)
            for count in [7, 14, 21]:
                master = folder / f"movie{count}.mp4"
                films.assemble([part] * count, master)
                ok, why = films.lh.verify_16x9_video(
                    master,
                    duration_range=(0.37 * count, 0.46 * count),
                    allowed_resolutions=((1920, 1080),),
                )
                self.assertTrue(ok, why)
