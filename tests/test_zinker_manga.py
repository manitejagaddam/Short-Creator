import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from core.shared.ai_quota import fits
from zinker.manga import pipeline as p
from zinker.manga import season as s
from zinker.manga.storage import Vault
from zinker.name_scrub import assert_nameless, find_names


class Memory:
    def __init__(self):
        self.files = {}

    def get(self, key):
        return self.files.get(key)

    def read(self, key, default=None):
        return self.files.get(key, default)

    def put(self, key, value, replace=False):
        if not replace and key in self.files:
            raise ValueError("conflict")
        self.files[key] = value

    def sign(self, key):
        return "https://example.invalid/temporary"


def script():
    return {
        "title": "School",
        "lines": [
            f"On day {i} the back row noticed another pencil moving." for i in range(8)
        ],
    }


class Originals(unittest.TestCase):
    def test_serial_and_weekend(self):
        v = Memory()
        v.put("opening.json", [script()] * 14)
        runner = Mock()
        runner.yt.upload_short.side_effect = [dict(video_id=f"y{i}") for i in range(14)]
        runner.meta.upload_ig_reel.side_effect = [
            dict(media_id=f"i{i}") for i in range(14)
        ]
        runner.yt.upload_long_video.side_effect = [
            dict(video_id=f"w{i}") for i in range(3)
        ]
        runner.yt.ensure_playlist_and_add.return_value = "pl"
        state = {"episodes": [], "editions": {}}
        season = {"title": "Pilot", "outline": ["beat"] * 14}
        client = Mock()
        with (
            patch.object(p, "materialize", return_value=Path("short.mp4")),
            patch(
                "zinker.manga.movies.assemble",
                return_value=(Path("movie.mp4"), "movie"),
            ),
        ):
            for n in range(14):
                runner.now.return_value = dt.datetime(2026, 12, 21, 12) + dt.timedelta(
                    days=n
                )
                for _ in range(2):
                    p.daily(runner, v, season, state, Path("."), client)
                    p.follow_up(runner, v, season, state)
                    p.editions(runner, v, season, state, Path("."))
                self.assertEqual(
                    len(state["editions"]), 0 if n < 6 else 1 if n < 13 else 3
                )
        self.assertEqual(runner.yt.upload_short.call_count, 14)
        self.assertEqual(runner.meta.upload_ig_reel.call_count, 14)
        self.assertEqual(runner.yt.upload_long_video.call_count, 3)
        self.assertEqual(len(state["editions"]["complete"]["sources"]), 14)
        client.generate_json.assert_not_called()

    def test_comic_pages_are_ordered_and_reusable(self):
        from io import BytesIO
        from zipfile import ZipFile

        from PIL import Image

        from zinker.manga import pages

        v = Memory()
        season = {"title": "Pilot"}
        v.put("opening.json", [script(), script()])
        v.put("storyboard.png", b"original sheet")
        rows = []
        for n in (1, 2):
            key = f"e{n:03}"
            rows.append(dict(key=key, number=n, video=f"watch-{n}"))
            for i, path in enumerate(pages.panel_paths(n)):
                buf = BytesIO()
                Image.new("RGB", (90, 160), (20 + i * 30, 60, 30)).save(buf, "PNG")
                v.put(path, buf.getvalue())
        with patch.object(s, "illustrate") as artist:
            result = pages.sync(v, season, rows, [rows])
            artist.assert_not_called()
        self.assertEqual(v.read("part01/comic.json"), result)
        self.assertEqual(result[0]["grid"], "storyboard.png")
        with Image.open(BytesIO(v.get("e002/grid.jpg"))) as grid:
            for i in range(8):
                self.assertAlmostEqual(
                    grid.getpixel((256 + i % 4 * 512, 450 + i // 4 * 910))[0],
                    20 + i * 30,
                    delta=3,
                )
        with patch.object(pages, "compose", side_effect=AssertionError("rebuilt")):
            self.assertEqual(pages.sync(v, season, rows), result)
        with tempfile.TemporaryDirectory() as d:
            output = Path(d) / "season.cbz"
            pages.export(v, result, output)
            with ZipFile(output) as z:
                self.assertEqual(z.namelist(), ["001.jpg", "002.jpg"])
                self.assertEqual(z.read("002.jpg"), v.get("e002/page.jpg"))
            v.put("e002/page.jpg", b"corrupt", replace=True)
            with self.assertRaises(ValueError):
                pages.export(v, result, output)
        with self.assertRaises(ValueError):
            pages.sync(v, season, rows[::-1])

    def test_unknown_upload_never_reposts(self):
        v = Memory()
        api = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            p.upload_once(v, "e001/youtube", api, title="Demo")
        with self.assertRaises(RuntimeError):
            p.upload_once(v, "e001/youtube", api, title="Demo")
        api.assert_called_once()

    def test_recovered_file_avoids_generation(self):
        v = Memory()
        v.put("e001/short.mp4", b"saved")
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(s, "illustrate") as generate,
        ):
            result = s.materialize(v, Mock(), {}, 1, {}, Path(temp))
            self.assertEqual(result.read_bytes(), b"saved")
            generate.assert_not_called()

    def test_artwork_resumes_at_missing_panel(self):
        v = Memory()
        for i in range(8):
            v.put(f"e001/p{i}.png", b"ref")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                s, "illustrate", side_effect=[b"1", b"2", TimeoutError, TimeoutError]
            ) as gen,
        ):
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    s.materialize(v, Mock(), {}, 2, script(), Path(tmp))
            self.assertEqual([c.args[3] for c in gen.call_args_list], [0, 1, 2, 2])

    def test_inventory_resume(self):
        v = Memory()
        v.put("opening.json", [script()] * 14)
        season = {"outline": ["episode"] * 90, "cast": {}}
        client = Mock()
        client.generate_json.return_value = (script(), "mock")
        s.replenish(v, season, 2, client)
        s.replenish(v, season, 2, client)
        self.assertEqual(client.generate_json.call_count, 2)
        self.assertTrue(v.get("e016/script.json"))

    def test_quota_and_private_storage(self):
        with patch.dict(os.environ, ZINKER_MANGA_JOB="1"):
            self.assertTrue(
                fits([], "cloudflare", "zinker", "short", "units", 6000, 10000)
            )
            self.assertFalse(
                fits([], "cloudflare", "zinker", "short", "units", 6001, 10000)
            )
        vault = Vault.__new__(Vault)
        with self.assertRaises(ValueError):
            vault.path("../other.mp4")
        self.assertTrue(
            vault.path("e001/short.mp4").startswith("zinker-originals/last-bench/s01/")
        )
        store = Mock()
        store.cfg.slug = "zinker"
        store.supabase_config.url = "https://example.invalid"
        with patch.object(Vault, "request") as api:
            api.return_value.json.return_value = {"public": True}
            with self.assertRaises(RuntimeError):
                Vault(store)

    def test_validate_normalized_duplicate_lines(self):
        story = script()
        story["lines"][1] = "The boy tapped the tin desk slowly."
        story["lines"][5] = "  the   BOY tapped the tin desk slowly!! "
        with self.assertRaises(ValueError) as ctx:
            s.validate(story)
        self.assertEqual(str(ctx.exception), "Duplicate manga line (lines 2 and 6)")

        multi = script()
        multi["lines"][0] = "A paper bird drifted past the window."
        multi["lines"][1] = "a  paper bird drifted past the window?"
        multi["lines"][4] = "The teacher set a chalk stick down."
        multi["lines"][7] = "the teacher set a chalk stick down!"
        with self.assertRaises(ValueError) as ctx:
            s.validate(multi)
        self.assertEqual(
            str(ctx.exception),
            "Duplicate manga line (2 duplicates at lines 1 and 2, 5 and 8)",
        )

    def test_validate_word_count_bounds(self):
        short = {
            "title": "Short",
            "lines": [f"Panel {i} held one neat chalk mark." for i in range(8)],
        }
        # 8 * 7 = 56 words
        with self.assertRaises(ValueError) as ctx:
            s.validate(short)
        self.assertEqual(
            str(ctx.exception), "Manga word count 56 outside 68-130 (target 85-110)"
        )

        too_long = {
            "title": "Long",
            "lines": [
                f"During period {i} the quiet robot carefully carried three heavy blue notebooks across the sunny classroom floor beside the window."
                for i in range(8)
            ],
        }
        # 8 * 20 = 160 words
        with self.assertRaises(ValueError) as ctx:
            s.validate(too_long)
        self.assertEqual(
            str(ctx.exception), "Manga word count 160 outside 68-130 (target 85-110)"
        )

    def test_validate_malformed_json_guards(self):
        for bad in (
            ["not", "a", "dict"],
            "raw text",
            {},
            {"title": "Only title"},
            {"lines": script()["lines"]},
            {"title": 123, "lines": script()["lines"]},
            {"title": "   ", "lines": script()["lines"]},
            {"title": "Bad lines", "lines": "not a list"},
            {"title": "Short list", "lines": script()["lines"][:7]},
            {"title": "Mixed lines", "lines": [*script()["lines"][:7], 42]},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    s.validate(bad)

    def test_write_story_retry_includes_previous_draft_and_defect(self):
        v = Memory()
        v.put("opening.json", [script()] * 14)
        season = {"outline": ["beat"] * 90, "cast": {"boy": "student"}}
        bad = script()
        bad["lines"][1] = "The boy tapped the tin desk slowly."
        bad["lines"][5] = "the  boy tapped the tin desk slowly!"
        bad["extra"] = "drop me"
        good = script()
        client = Mock()
        client.generate_json.side_effect = [(bad, "m1"), (good, "m2")]

        result = s.write_story(v, season, 15, client)
        self.assertEqual(result, good)
        self.assertEqual(v.read("e015/script.json"), good)
        self.assertEqual(client.generate_json.call_count, 2)

        first_req = json.loads(client.generate_json.call_args_list[0].args[0])
        second_req = json.loads(client.generate_json.call_args_list[1].args[0])
        self.assertNotIn("previous_draft", first_req)
        self.assertNotIn("revision", first_req)
        self.assertEqual(
            second_req["previous_draft"],
            {"title": bad["title"], "lines": bad["lines"]},
        )
        self.assertIn(
            "Defect: Duplicate manga line (lines 2 and 6)", second_req["revision"]
        )

    def test_write_story_retry_truncates_malformed_draft(self):
        v = Memory()
        v.put("opening.json", [script()] * 14)
        season = {"outline": ["beat"] * 90, "cast": {}}
        bad = {"title": "x" * 300, "lines": ["y" * 500 for _ in range(20)]}
        good = script()
        client = Mock()
        client.generate_json.side_effect = [(bad, "m1"), (good, "m2")]

        s.write_story(v, season, 15, client)
        second_req = json.loads(client.generate_json.call_args_list[1].args[0])
        self.assertEqual(len(second_req["previous_draft"]["title"]), 160)
        self.assertEqual(len(second_req["previous_draft"]["lines"]), 12)
        self.assertEqual(len(second_req["previous_draft"]["lines"][0]), 320)

    def test_main_daily_defers_replenish_validation_failure_with_warning(self):
        v = Memory()
        season = {"title": "Pilot", "outline": ["beat"] * 90, "cast": {}}
        state = {"episodes": [{"number": 1, "key": "e001", "day": "2026-12-24", "video": "v1", "title": "Ep1"}], "editions": {}}
        v.put("season.json", season)
        v.put(p.STATE, state)
        cfg = Mock()
        cfg.get_llm_config.return_value = {}
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 24, 12)
        buf = io.StringIO()
        with (
            patch("zinker.runner._build_zinker_runner", return_value=(cfg, None, runner)),
            patch.object(p, "Vault", return_value=v),
            patch.object(p, "LLMClient", return_value=Mock()),
            patch.object(p, "daily"),
            patch.object(p, "follow_up"),
            patch.object(
                p,
                "replenish",
                side_effect=ValueError("Duplicate manga line (lines 2 and 6)"),
            ),
            patch.object(p, "sync_pages") as sync_pages,
            patch.object(sys, "argv", ["pipeline.py", "daily", "--live"]),
            redirect_stdout(buf),
        ):
            p.main()
        self.assertIn(
            "::warning::manga_replenish_deferred reason=duplicate_line", buf.getvalue()
        )
        sync_pages.assert_called_once()
        runner.close.assert_called_once()

    def test_main_daily_still_fails_when_daily_publish_fails(self):
        v = Memory()
        v.put("season.json", {"title": "Pilot", "outline": ["beat"] * 90, "cast": {}})
        v.put(p.STATE, {"episodes": [], "editions": {}})
        cfg = Mock()
        cfg.get_llm_config.return_value = {}
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 24, 12)
        with (
            patch("zinker.runner._build_zinker_runner", return_value=(cfg, None, runner)),
            patch.object(p, "Vault", return_value=v),
            patch.object(p, "LLMClient", return_value=Mock()),
            patch.object(p, "daily", side_effect=ValueError("Today failed")),
            patch.object(p, "replenish") as repl,
            patch.object(p, "sync_pages"),
            patch.object(sys, "argv", ["pipeline.py", "daily", "--live"]),
        ):
            with self.assertRaisesRegex(ValueError, "Today failed"):
                p.main()
        repl.assert_not_called()

    def test_replenish_standalone_still_raises(self):
        v = Memory()
        v.put("opening.json", [script()] * 14)
        season = {"outline": ["beat"] * 90, "cast": {}}
        bad = {"title": "Short", "lines": [f"Panel {i} is tiny." for i in range(8)]}
        client = Mock()
        client.generate_json.return_value = (bad, "mock")
        with self.assertRaisesRegex(ValueError, "Manga word count 32 outside 68-130"):
            s.replenish(v, season, 2, client)

    def test_manga_descriptions_and_hashtags_match_option_a(self):
        short_desc = p._manga_short_description(
            {"title": "The Last Bench Genius"},
            3,
            {"title": "The Sandwich Test", "lines": ["Everyone stared at the lunchbox."]},
        )
        short_tags = [w for w in short_desc.split() if w.startswith("#")]
        self.assertEqual(len(short_tags), 5)
        self.assertIn("Everyone stared at the lunchbox.", short_desc)
        self.assertIn("#Shorts", short_tags)

        ig_cap = p._manga_ig_caption({"title": "The Last Bench Genius"}, 3, "The Sandwich Test")
        ig_tags = [w for w in ig_cap.split() if w.startswith("#")]
        self.assertEqual(len(ig_tags), 5)
        self.assertNotIn("#shorts", [t.lower() for t in ig_tags])
        self.assertIn("#ReelsIndia", ig_tags)

        long_tags = [w for w in p._MANGA_LONG_YT_HASHTAGS.split() if w.startswith("#")]
        self.assertEqual(len(long_tags), 5)
        self.assertNotIn("#shorts", [t.lower() for t in long_tags])
        self.assertGreaterEqual(len(p._MANGA_SHORT_YT_TAGS), 8)
        self.assertNotIn("shorts", " ".join(p._MANGA_LONG_YT_TAGS).lower())
        self.assertIn(p._MANGA_MAIN_PLAYLIST_URL, short_desc)
        self.assertIn("Zinker: School & College Life", ig_cap)

    def test_manga_follow_up_passes_cover_and_youtube_posts_starter_comment(self):
        v = Memory()
        v.put("e002/p0.jpg", b"jpeg-cover-bytes")
        season = {"title": "The Last Bench Genius", "outline": ["b"] * 90, "cast": {}}
        state = {"episodes": [{"number": 2, "key": "e002", "day": "2026-12-25", "video": "vid2", "title": "Test Ep"}]}
        seen = {}

        def fake_ig(**kwargs):
            seen["cover_exists"] = kwargs["cover_path"] is not None and kwargs["cover_path"].exists()
            seen["cover_bytes"] = kwargs["cover_path"].read_bytes() if kwargs["cover_path"] else None
            return {"media_id": "ig2"}

        runner = Mock()
        runner.cfg.has_target.return_value = True
        runner.meta.upload_ig_reel.side_effect = fake_ig
        runner.yt.ensure_playlist_and_add.return_value = "PL1"
        runner.quota.can_spend.return_value = True
        p.follow_up(runner, v, season, state)
        self.assertTrue(seen["cover_exists"])
        self.assertEqual(seen["cover_bytes"], b"jpeg-cover-bytes")

        runner.quota.can_upload.return_value = True
        runner.yt.upload_short.return_value = {"video_id": "vid3", "comment_id": "cmt3"}
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "s.mp4"
            mp4.write_bytes(b"mp4")
            p.youtube(v, runner, "e003", mp4, "Title", "Desc", long=False)
        yt_kwargs = runner.yt.upload_short.call_args.kwargs
        self.assertTrue(yt_kwargs["auto_comment"])
        self.assertEqual(yt_kwargs["comment_text"], p._MANGA_STARTER_COMMENT)
        runner.quota.record.assert_any_call(50, "comment", operation_id="originals-comment-e003")
        self.assertEqual(v.read("e003/youtube/receipt.json"), {"video_id": "vid3"})

    def test_youtube_missing_comment_id_does_not_charge_comment_quota(self):
        cases = (
            ("e010", {"video_id": "vid10"}),
            ("e011", {"video_id": "vid11", "comment_id": None}),
            ("e012", {"video_id": "vid12", "comment_id": ""}),
        )
        for key, payload in cases:
            with self.subTest(key=key, payload=payload):
                v = Memory()
                runner = Mock()
                runner.quota.can_upload.return_value = True
                runner.quota.can_spend.return_value = True
                runner.yt.upload_short.return_value = payload
                with tempfile.TemporaryDirectory() as td:
                    mp4 = Path(td) / "s.mp4"
                    mp4.write_bytes(b"mp4")
                    vid = p.youtube(v, runner, key, mp4, "Title", "Desc", long=False)
                self.assertEqual(vid, payload["video_id"])
                runner.quota.record.assert_called_once_with(
                    5, "upload", operation_id="originals-" + key
                )

        v = Memory()
        v.put("e013/youtube/receipt.json", {"video_id": "vid13"})
        runner = Mock()
        runner.quota.can_upload.return_value = True
        runner.quota.can_spend.return_value = True
        runner.yt.upload_short.return_value = {"video_id": "vid13", "comment_id": "cmt13"}
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "s.mp4"
            mp4.write_bytes(b"mp4")
            vid = p.youtube(v, runner, "e013", mp4, "Title", "Desc", long=False)
        self.assertEqual(vid, "vid13")
        runner.yt.upload_short.assert_not_called()
        runner.quota.record.assert_called_once_with(
            5, "upload", operation_id="originals-e013"
        )

    def test_upload_instagram_reel_cover_cloudinary_error_falls_back_to_thumb_offset(self):
        from core.shared import cloudinary_client as cc

        def _resp(payload, ok=True, status_code=200, text=""):
            r = Mock()
            r.ok = ok
            r.status_code = status_code
            r.text = text
            r.json.return_value = payload
            return r

        cases = (
            ("invalid_cloudinary_url", "not-a-cloudinary-url", None),
            (
                "cover_upload_failure",
                "cloudinary://key:secret@demo",
                RuntimeError("Cloudinary 401"),
            ),
        )
        for name, cld_url, upload_err in cases:
            with self.subTest(case=name):
                posted = []

                def fake_post(url, data=None, **kwargs):
                    posted.append((url, dict(data or {})))
                    if url.endswith("/media"):
                        return _resp({"id": "c1"})
                    if url.endswith("/media_publish"):
                        return _resp({"id": "ig-ok"})
                    raise AssertionError(f"Unexpected POST {url}")

                def fake_get(url, params=None, **kwargs):
                    if url.endswith("/c1"):
                        return _resp({"status_code": "FINISHED"})
                    if url.endswith("/ig-ok"):
                        return _resp({"permalink": "https://www.instagram.com/reel/ig-ok/"})
                    raise AssertionError(f"Unexpected GET {url}")

                v = Memory()
                v.put("e002/p0.jpg", b"jpg-bytes")
                season = {"title": "The Last Bench Genius", "outline": ["b"] * 90, "cast": {}}
                state = {
                    "episodes": [
                        {
                            "number": 2,
                            "key": "e002",
                            "day": "2026-12-25",
                            "video": "vid2",
                            "title": "Test Ep",
                        }
                    ]
                }
                runner = Mock()
                runner.cfg.has_target.return_value = True
                runner.yt.ensure_playlist_and_add.return_value = "PL1"
                runner.quota.can_spend.return_value = True
                runner.meta.upload_ig_reel.side_effect = lambda **kw: cc.upload_instagram_reel(
                    ig_user_id="12345",
                    access_token="tok",
                    cloudinary_url=cld_url,
                    poll_interval=0,
                    **kw,
                )

                with (
                    patch.object(cc.requests, "post", side_effect=fake_post),
                    patch.object(cc.requests, "get", side_effect=fake_get),
                    patch.object(cc, "upload_to_cloudinary", side_effect=upload_err) as mock_up,
                    patch.object(cc, "delete_from_cloudinary") as mock_del,
                    self.assertLogs("core.shared.cloudinary_client", level="WARNING") as logs,
                ):
                    p.follow_up(runner, v, season, state)

                if upload_err is None:
                    mock_up.assert_not_called()
                else:
                    mock_up.assert_called_once()
                mock_del.assert_not_called()
                self.assertTrue(
                    any("thumb_offset=0" in msg for msg in logs.output),
                    logs.output,
                )
                self.assertEqual(state["episodes"][0]["instagram"], "ig-ok")
                self.assertEqual(
                    v.read("e002/instagram/receipt.json"),
                    {
                        "media_id": "ig-ok",
                        "url": "https://www.instagram.com/reel/ig-ok/",
                    },
                )
                media_payload = posted[0][1]
                self.assertNotIn("cover_url", media_payload)
                self.assertEqual(media_payload["thumb_offset"], 0)

    def test_editions_preserves_long_hashtags_on_90_episode_chapter_list(self):
        v = Memory()
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 25, 12)
        runner.quota.can_upload.return_value = True
        runner.quota.can_spend.return_value = True
        runner.yt.upload_long_video.return_value = {"video_id": "movie-90"}
        runner.yt.ensure_playlist_and_add.return_value = "pl"
        rows = [
            {
                "number": i,
                "key": f"e{i:03}",
                "day": "2026-12-14",
                "video": f"v{i}",
                "title": f"Ep {i:02} {'Notebook Mystery ' * 2}With Rohan",
            }
            for i in range(1, 91)
        ]
        chapter_lines = ["Zinker Originals • The Last Bench Genius", ""] + [
            f"{i:02}:00 {r['title']}" for i, r in enumerate(rows)
        ]
        raw_chapters = "\n".join(chapter_lines)
        self.assertGreater(len(raw_chapters), 4900)
        # Matches movies.py assemble() pre-slicing to 4900 chars.
        assembled_desc = raw_chapters[:4900]
        state = {"episodes": rows, "editions": {}}
        season = {"title": "The Last Bench Genius", "outline": ["beat"] * 91}
        with patch(
            "zinker.manga.movies.assemble",
            return_value=(Path("movie.mp4"), assembled_desc),
        ):
            p.editions(runner, v, season, state, Path("."))

        runner.yt.upload_long_video.assert_called_once()
        desc = runner.yt.upload_long_video.call_args.kwargs["description"]
        self.assertLessEqual(len(desc), 4900)
        self.assertTrue(desc.endswith(f"\n\n{p._MANGA_LONG_YT_HASHTAGS}"))
        self.assertEqual(
            [w for w in desc.split() if w.startswith("#")],
            p._MANGA_LONG_YT_HASHTAGS.split(),
        )
        self.assertEqual(find_names(desc), [])
        assert_nameless({"description": desc})
        body = desc[: -(len(p._MANGA_LONG_YT_HASHTAGS) + 2)]
        last_line = body.splitlines()[-1]
        self.assertTrue(last_line.endswith("With my friend"))
        self.assertTrue(last_line.startswith(tuple(f"{i:02}:00 " for i in range(90))))

    def test_manga_descriptions_scrub_names_and_preserve_hashtags_when_long(self):
        short_desc = p._manga_short_description(
            {"title": "Zink's Last Bench"},
            3,
            {
                "title": "Rohan's Lunchbox",
                "lines": ["Priya told Zink to hide the chalk box."],
            },
        )
        self.assertIn("Zinker Originals", short_desc)
        self.assertEqual(find_names(short_desc), [])
        assert_nameless({"description": short_desc})
        self.assertTrue(short_desc.endswith(f"\n\n{p._MANGA_SHORT_YT_HASHTAGS}"))
        self.assertEqual(
            [w for w in short_desc.split() if w.startswith("#")],
            p._MANGA_SHORT_YT_HASHTAGS.split(),
        )

        long_short = p._manga_short_description(
            {"title": "Zink's Last Bench"},
            4,
            {
                "title": "Rohan's Big Plan",
                "lines": ["Priya chased Zink across the hallway. " * 150],
            },
        )
        self.assertLessEqual(len(long_short), 4900)
        self.assertEqual(find_names(long_short), [])
        assert_nameless({"description": long_short})
        self.assertTrue(long_short.endswith(f"\n\n{p._MANGA_SHORT_YT_HASHTAGS}"))
        self.assertEqual(
            [w for w in long_short.split() if w.startswith("#")],
            p._MANGA_SHORT_YT_HASHTAGS.split(),
        )

        long_title_short = p._manga_short_description(
            {"title": "Zink " * 1100},
            5,
            {"title": "Normal Title", "lines": ["A quiet bell rang."]},
        )
        self.assertLessEqual(len(long_title_short), 4900)
        self.assertEqual(find_names(long_title_short), [])
        self.assertTrue(long_title_short.endswith(f"\n\n{p._MANGA_SHORT_YT_HASHTAGS}"))

        ig_cap = p._manga_ig_caption(
            {"title": "Zink's Last Bench"}, 3, "Rohan's Lunchbox"
        )
        self.assertEqual(find_names(ig_cap), [])
        assert_nameless({"caption": ig_cap})
        self.assertTrue(ig_cap.endswith(f"\n\n{p._MANGA_IG_HASHTAGS}"))
        self.assertEqual(
            [w for w in ig_cap.split() if w.startswith("#")],
            p._MANGA_IG_HASHTAGS.split(),
        )

        long_ig = p._manga_ig_caption(
            {"title": "Zink's Last Bench"},
            4,
            "Rohan and Priya planned a prank " * 100,
        )
        self.assertLessEqual(len(long_ig), 2200)
        self.assertEqual(find_names(long_ig), [])
        assert_nameless({"caption": long_ig})
        self.assertTrue(long_ig.endswith(f"\n\n{p._MANGA_IG_HASHTAGS}"))
        self.assertEqual(
            [w for w in long_ig.split() if w.startswith("#")],
            p._MANGA_IG_HASHTAGS.split(),
        )
