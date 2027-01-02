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
        self.assertEqual(len(short_tags), 8)
        self.assertIn("Everyone stared at the lunchbox.", short_desc)
        self.assertIn("#Shorts", short_tags)

        ig_cap = p._manga_ig_caption({"title": "The Last Bench Genius"}, 3, "The Sandwich Test")
        ig_tags = [w for w in ig_cap.split() if w.startswith("#")]
        self.assertEqual(len(ig_tags), 5)
        self.assertNotIn("#shorts", [t.lower() for t in ig_tags])
        self.assertIn("#ReelsIndia", ig_tags)

        long_tags = [w for w in p._MANGA_LONG_YT_HASHTAGS.split() if w.startswith("#")]
        self.assertEqual(len(long_tags), 8)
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

                def fake_post(url, data=None, _posted=posted, **kwargs):
                    _posted.append((url, dict(data or {})))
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
                runner.meta.upload_ig_reel.side_effect = lambda _cld_url=cld_url, **kw: cc.upload_instagram_reel(
                    ig_user_id="12345",
                    access_token="tok",
                    cloudinary_url=_cld_url,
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

    def test_validate_rejects_proper_names_and_titles_are_scrubbed(self):
        bad_title = script()
        bad_title["title"] = "Zink's Trick"
        with self.assertRaisesRegex(ValueError, "Character proper name not allowed"):
            s.validate(bad_title)

        bad_line = script()
        bad_line["lines"][2] = "On day 2 Rohan moved the chalk box quietly."
        with self.assertRaisesRegex(ValueError, "Character proper name not allowed"):
            s.validate(bad_line)

        v = Memory()
        season = {"title": "Zink's Last Bench", "outline": ["beat"] * 14, "cast": {}}
        state = {"episodes": [], "editions": {}}
        ep_script = script()
        ep_script["title"] = "Priya's Lunchbox"
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 25, 12)
        runner.quota.can_upload.return_value = True
        runner.quota.can_spend.return_value = True
        runner.yt.upload_short.return_value = {"video_id": "v-scrub"}
        with (
            patch.object(p, "write_story", return_value=ep_script),
            patch.object(p, "materialize", return_value=Path("short.mp4")),
        ):
            p.daily(runner, v, season, state, Path("."), Mock())
        yt_title = runner.yt.upload_short.call_args.kwargs["title"]
        self.assertEqual(find_names(yt_title), [])

        rows = [
            {
                "number": 1,
                "key": "e001",
                "day": "2026-12-14",
                "video": "v1",
                "title": "Ep1",
            }
        ]
        ed_state = {"episodes": rows, "editions": {}}
        runner.yt.upload_long_video.return_value = {"video_id": "w-scrub"}
        runner.yt.ensure_playlist_and_add.return_value = "PL1"
        with patch(
            "zinker.manga.movies.assemble",
            return_value=(Path("movie.mp4"), "desc"),
        ):
            p.editions(runner, Memory(), season, ed_state, Path("."))
        long_title = runner.yt.upload_long_video.call_args.kwargs["title"]
        self.assertEqual(find_names(long_title), [])

    def test_replenish_skips_corrupt_existing_and_catches_runtime_error(self):
        v = Memory()
        v.put("opening.json", [script()] * 14)
        v.put("e015/script.json", {"title": "Broken"})
        season = {"outline": ["beat"] * 90, "cast": {}}
        client = Mock()
        client.generate_json.return_value = (script(), "mock")
        buf = io.StringIO()
        with redirect_stdout(buf):
            s.replenish(v, season, 3, client)
        self.assertIn("manga_invalid_existing_script episode=15", buf.getvalue())
        self.assertTrue(v.get("e016/script.json"))
        self.assertTrue(v.get("e017/script.json"))
        self.assertEqual(client.generate_json.call_count, 2)

        def read_corrupt(vault, n):
            if n == 15:
                raise json.JSONDecodeError("bad", "{", 1)
            return vault.read(f"e{n:03}/script.json")

        v2 = Memory()
        v2.put("opening.json", [script()] * 14)
        buf2 = io.StringIO()
        with (
            patch.object(s, "read_story", side_effect=read_corrupt),
            redirect_stdout(buf2),
        ):
            s.replenish(v2, season, 2, Mock(generate_json=Mock(return_value=(script(), "m"))))
        self.assertIn("manga_corrupt_script episode=15", buf2.getvalue())
        self.assertTrue(v2.get("e016/script.json"))

        buf3 = io.StringIO()
        with (
            patch.object(p, "replenish", side_effect=RuntimeError("Writer unavailable")),
            redirect_stdout(buf3),
        ):
            p._replenish_after_daily(v2, season, 2, Mock())
        self.assertIn(
            "::warning::manga_replenish_deferred reason=writer_unavailable",
            buf3.getvalue(),
        )

    def test_main_sync_pages_does_not_mask_active_exception(self):
        v = Memory()
        v.put("season.json", {"title": "Pilot", "outline": ["beat"] * 90, "cast": {}})
        v.put(p.STATE, {"episodes": [], "editions": {}})
        cfg = Mock()
        cfg.get_llm_config.return_value = {}
        runner = Mock()
        runner.now.return_value = dt.datetime(2026, 12, 24, 12)
        buf = io.StringIO()
        with (
            patch("zinker.runner._build_zinker_runner", return_value=(cfg, None, runner)),
            patch.object(p, "Vault", return_value=v),
            patch.object(p, "LLMClient", return_value=Mock()),
            patch.object(p, "daily", side_effect=RuntimeError("primary failure")),
            patch.object(p, "sync_pages", side_effect=RuntimeError("sync boom")),
            patch.object(sys, "argv", ["pipeline.py", "daily", "--live"]),
            redirect_stdout(buf),
        ):
            with self.assertRaisesRegex(RuntimeError, "primary failure"):
                p.main()
        self.assertIn(
            "::warning::manga_sync_pages_failed_after_error type=RuntimeError",
            buf.getvalue(),
        )

    def test_illustrate_disables_flux1_square_fallback(self):
        from io import BytesIO
        from PIL import Image

        img_buf = BytesIO()
        Image.new("RGB", (768, 1344), (10, 20, 30)).save(img_buf, "PNG")
        cfg = Mock()
        cfg.setting.return_value = "tok"
        season = {"cast": {"boy": "student"}, "look": "manga"}
        with patch.object(
            s, "call_cloudflare_flux_image", return_value=img_buf.getvalue()
        ) as flux:
            out = s.illustrate(cfg, season, script(), 0, Path("ref.png"))
        self.assertTrue(out)
        self.assertEqual(flux.call_args.kwargs["fallback_model"], "")

    def test_playlist_charges_after_success_and_editions_retries_with_receipt(self):
        v = Memory()
        runner = Mock()
        runner.quota.can_spend.return_value = True
        runner.yt.ensure_playlist_and_add.return_value = None
        self.assertIsNone(p.playlist(runner, v, "e001", "vid1", "PL", 0))
        runner.quota.record.assert_not_called()

        runner.yt.ensure_playlist_and_add.return_value = "PL-OK"
        self.assertTrue(p.playlist(runner, v, "e001", "vid1", "PL", 0))
        runner.quota.record.assert_called_once_with(
            105, "playlist_insert", operation_id="originals-playlist-e001"
        )

        v2 = Memory()
        v2.put("part01/youtube/receipt.json", {"video_id": "w1"})
        state = {
            "episodes": [
                {"number": 1, "key": "e001", "day": "2026-12-14", "video": "v1", "title": "Ep1"}
            ],
            "editions": {},
        }
        season = {"title": "Pilot", "outline": ["beat"] * 14}
        runner2 = Mock()
        runner2.now.return_value = dt.datetime(2026, 12, 25, 12)
        runner2.quota.can_upload.return_value = False
        runner2.quota.can_spend.side_effect = lambda units, reserve=0: units == 105
        runner2.yt.ensure_playlist_and_add.return_value = "PL-W1"
        with patch("zinker.manga.movies.assemble") as asm:
            p.editions(runner2, v2, season, state, Path("."))
        asm.assert_not_called()
        runner2.yt.upload_long_video.assert_not_called()
        self.assertEqual(state["editions"]["part01"]["video"], "w1")

    def test_movies_assemble_missing_blob_raises_runtime_error(self):
        from zinker.manga import movies

        v = Memory()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(RuntimeError, "Missing short video"):
                movies.assemble(v, Path(td), [{"key": "e002", "number": 2, "title": "T"}])

            v.put("e002/short.mp4", b"mp4")
            with self.assertRaisesRegex(RuntimeError, "Missing panel artwork"):
                movies.assemble(v, Path(td), [{"key": "e002", "number": 2, "title": "T"}])

    def test_story_voice_and_brain_confession_third_person(self):
        from zinker.brain import BRAIN_FILE, DEFAULT_HOOK_FRAMEWORKS, hook_frameworks, load_brain
        from zinker.story_voice import review

        for pronoun in ("me", "us", "mine", "ours"):
            with self.subTest(pronoun=pronoun):
                self.assertIn(
                    "third person",
                    review([f"The bell saved {pronoun} right before class."]),
                )
        confession = DEFAULT_HOOK_FRAMEWORKS["confession"]
        self.assertIsNone(review([confession["example"]]))
        self.assertNotIn("First-person", confession["formula"])

        merged_confession = hook_frameworks(load_brain())["confession"]
        self.assertEqual(merged_confession["formula"], confession["formula"])
        self.assertEqual(merged_confession["example"], confession["example"])
        self.assertNotIn("First-person", merged_confession["formula"])
        self.assertIsNone(review([merged_confession["example"]]))

        if BRAIN_FILE.is_file():
            brain_data = json.loads(BRAIN_FILE.read_text(encoding="utf-8"))
            brain_confession = brain_data["hook_frameworks"]["confession"]
            self.assertEqual(brain_confession["formula"], confession["formula"])
            self.assertEqual(brain_confession["example"], confession["example"])
            self.assertNotIn("First-person", brain_confession["formula"])
            self.assertIsNone(review([brain_confession["example"]]))

    def test_insights_observe_exception_is_guarded(self):
        from zinker import insights_engine as ie

        buf = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(ie, "load_zinker_env"),
            patch.object(
                ie,
                "_collect_youtube_insights",
                return_value={"ok": False, "videos": [], "comments": [], "errors": []},
            ),
            patch.object(
                ie,
                "_collect_meta_insights",
                return_value={"ok": False, "ig_media": [], "fb_videos": [], "comments": [], "errors": []},
            ),
            patch.object(ie, "_llm_synthesize_insights", return_value=None),
            patch.object(ie, "INSIGHTS_FILE", Path(td) / "insights.json"),
            patch.object(ie, "BRAIN_FILE", Path(td) / "brain.json"),
            patch.object(ie, "EPISODES_FILE", Path(td) / "missing.json"),
            patch("script_creator.metrics.observe", side_effect=RuntimeError("db down")),
            redirect_stdout(buf),
        ):
            payload = ie.sync_zinker_insights(apply_to_queue=False, channel_cfg=Mock())
        self.assertIn("updated_at", payload)
        self.assertIn("::warning::zinker_metrics_observe_failed type=RuntimeError", buf.getvalue())

    def test_upload_guard_meta_and_long_runner_quota_and_cloudinary_filter(self):
        from core.pipeline.upload_guard import guarded
        from core.shared.quota_ledger import COST_TABLE, YouTubeQuotaLedger
        from zinker import flux_visuals as zf
        from zinker import long_runner as lr

        with tempfile.TemporaryDirectory() as td, patch.dict(
            os.environ, AI_QUOTA_STORE="local"
        ):
            ep = {"episode_id": 2}
            runner = Mock()
            runner.cfg.slug = "zinker"
            runner.now.return_value.isoformat.return_value = "2026-12-25T16:50:00+05:30"
            runner.quota = YouTubeQuotaLedger(Path(td) / "yt.json")
            upload = Mock(
                return_value={
                    "video_id": "yt123",
                    "url": "https://www.youtube.com/watch?v=yt123",
                    "thumbnail_attempted": "1",
                    "captions_attempted": "1",
                    "caption_id": "cap9",
                    "comment_id": "cmt9",
                }
            )
            wrap = guarded(runner, ep, "youtube", Mock(), upload, long=True)
            res1 = wrap(title="Long Ep", video_url="render")
            res2 = wrap(title="Long Ep", video_url="render")
            upload.assert_called_once()
            self.assertEqual(
                set(ep["upload_operations"]["youtube"]["receipt"]),
                {"video_id", "url"},
            )
            for res in (res1, res2):
                self.assertEqual(res["thumbnail_attempted"], "1")
                self.assertEqual(res["captions_attempted"], "1")
                self.assertEqual(res["caption_id"], "cap9")
                self.assertEqual(res["comment_id"], "cmt9")
                self.assertTrue(res["operation_id"])
                self.assertTrue(res["quota_day"])

            # Verify _publish_long_episode records thumbnail + caption + comment idempotently,
            # and skips comment 50u when comment_id is absent.
            state_path = Path(td) / "long.json"
            pub_ep = {
                "episode_id": 2,
                "title": "Long Ep",
                "status": "video_ready",
                "story_override": {"scenes": []},
            }
            out_dir = Path(td) / "out"
            out_dir.mkdir()
            mp4_16 = out_dir / "v16.mp4"
            mp4_9 = out_dir / "v9.mp4"
            thumb = out_dir / "thumb.png"
            srt = out_dir / "v16.srt"
            for f in (mp4_16, mp4_9, thumb, srt):
                f.write_bytes(b"data")
            pub_runner = Mock()
            pub_runner.cfg.slug = "zinker"
            pub_runner.cfg.extra = {"fb_upload_mode": "off"}
            pub_runner.cfg.made_for_kids = False
            pub_runner.cfg.has_target.side_effect = lambda t: t == "yt"
            pub_runner.now.return_value = dt.datetime(2026, 12, 25, 17, 0, tzinfo=dt.timezone.utc)
            pub_runner.quota = YouTubeQuotaLedger(Path(td) / "yt_pub.json")
            pub_runner.yt.check_youtube_config.return_value = {"ready_to_upload": True}
            pub_runner.yt.upload_long_video.return_value = {
                "video_id": "pub2",
                "url": "https://www.youtube.com/watch?v=pub2",
                "thumbnail_attempted": "1",
                "captions_attempted": "1",
                "caption_id": "cap2",
            }
            pub_runner.yt.ensure_playlist_and_add.return_value = None
            with (
                patch.object(lr, "_resolve_long_outputs", return_value=(mp4_16, mp4_9, thumb)),
                patch.object(
                    lr,
                    "build_long_episode_metadata",
                    return_value={
                        "youtube_title": "Long Ep",
                        "youtube_description": "Desc",
                        "youtube_tags": ["comedy"],
                        "youtube_comment_cta": "Comment!",
                    },
                ),
                patch.object(lr, "save_long_episodes_doc"),
                patch.object(lr, "_sync_long_episodes"),
            ):
                lr._publish_long_episode(
                    pub_runner, {"episodes": [pub_ep]}, state_path, pub_ep, force=True
                )
            calls = pub_runner.quota._today()["calls"]
            self.assertEqual(calls.get("upload"), 1)
            self.assertEqual(calls.get("thumbnail"), 1)
            self.assertEqual(calls.get("caption"), 1)
            self.assertNotIn("comment", calls)
            self.assertNotIn("playlist_insert", calls)
            self.assertEqual(
                pub_runner.yt.ensure_playlist_and_add.call_args.kwargs.get("on_quota"),
                pub_runner.quota.record,
            )
            self.assertEqual(
                pub_runner.quota.used(),
                COST_TABLE["upload"]
                + lr.READ_MARGIN_UNITS
                + COST_TABLE["thumbnail"]
                + COST_TABLE["caption"],
            )

            # Verify 404 delete-recovery inside ensure_playlist_and_add is billed strictly via
            # on_quota against live today (while a replayed prior-day upload stays on its day).
            pl_ep = {
                "episode_id": 3,
                "title": "Long Ep 3",
                "status": "video_ready",
                "story_override": {"scenes": []},
                "upload_operations": {
                    "youtube": {
                        "attempt": "yt-op-old",
                        "status": "confirmed",
                        "day": "2026-12-20",
                        "receipt": {
                            "video_id": "pub3",
                            "url": "https://www.youtube.com/watch?v=pub3",
                        },
                    }
                },
            }
            pl_runner = Mock()
            pl_runner.cfg.slug = "zinker"
            pl_runner.cfg.extra = {"fb_upload_mode": "off"}
            pl_runner.cfg.made_for_kids = False
            pl_runner.cfg.has_target.side_effect = lambda t: t == "yt"
            pl_runner.now.return_value = dt.datetime(2026, 12, 25, 17, 0, tzinfo=dt.timezone.utc)
            pl_runner.quota = YouTubeQuotaLedger(Path(td) / "yt_pl.json")
            pl_runner.yt.check_youtube_config.return_value = {"ready_to_upload": True}

            def _simulate_404_recovery(_ep, *, video_id, playlist_name, on_quota):
                on_quota(COST_TABLE["list"], "list")
                on_quota(COST_TABLE["list"], "list")
                on_quota(COST_TABLE["playlist_create"], "playlist_create")
                on_quota(COST_TABLE["playlist_insert"], "playlist_insert")
                return "PL-RECOVERED"

            pl_runner.yt.ensure_playlist_and_add.side_effect = _simulate_404_recovery
            with (
                patch.object(lr, "check_cross_channel_gap", return_value=(True, "")),
                patch.object(lr, "estimate_due_shorts_yt_units", return_value=0),
                patch.object(lr, "_resolve_long_outputs", return_value=(mp4_16, mp4_9, thumb)),
                patch.object(
                    lr,
                    "build_long_episode_metadata",
                    return_value={
                        "youtube_title": "Long Ep 3",
                        "youtube_description": "Desc",
                        "youtube_tags": ["comedy"],
                        "youtube_comment_cta": "Comment!",
                    },
                ),
                patch.object(lr, "save_long_episodes_doc"),
                patch.object(lr, "_sync_long_episodes"),
            ):
                lr._publish_long_episode(
                    pl_runner, {"episodes": [pl_ep]}, state_path, pl_ep, force=False
                )
            pl_today = pl_runner.quota._today()
            pl_runner.yt.upload_long_video.assert_not_called()
            self.assertEqual(pl_ep["youtube_playlist_id"], "PL-RECOVERED")
            self.assertEqual(pl_today["calls"].get("list"), 2)
            self.assertEqual(pl_today["calls"].get("playlist_create"), 1)
            self.assertEqual(pl_today["calls"].get("playlist_insert"), 1)
            self.assertNotIn("upload", pl_today["calls"])
            self.assertEqual(
                pl_runner.quota._data["days"]["2026-12-20"]["used"],
                COST_TABLE["upload"] + lr.READ_MARGIN_UNITS,
            )
            self.assertEqual(
                pl_runner.quota.used(),
                2 * COST_TABLE["list"]
                + COST_TABLE["playlist_create"]
                + COST_TABLE["playlist_insert"],
            )

            # Verify failure after list charges only the executed list (1u), not 51u.
            pl_fail_ep = {
                "episode_id": 4,
                "title": "Long Ep 4",
                "status": "video_ready",
                "story_override": {"scenes": []},
                "upload_operations": {
                    "youtube": {
                        "attempt": "yt-op-4",
                        "status": "confirmed",
                        "day": "2026-12-20",
                        "receipt": {
                            "video_id": "pub4",
                            "url": "https://www.youtube.com/watch?v=pub4",
                        },
                    }
                },
            }
            pl_fail_runner = Mock()
            pl_fail_runner.cfg.slug = "zinker"
            pl_fail_runner.cfg.extra = {"fb_upload_mode": "off"}
            pl_fail_runner.cfg.made_for_kids = False
            pl_fail_runner.cfg.has_target.side_effect = lambda t: t == "yt"
            pl_fail_runner.now.return_value = dt.datetime(2026, 12, 25, 17, 0, tzinfo=dt.timezone.utc)
            pl_fail_runner.quota = YouTubeQuotaLedger(Path(td) / "yt_pl_fail.json")
            pl_fail_runner.yt.check_youtube_config.return_value = {"ready_to_upload": True}

            def _simulate_list_fail(_ep, *, video_id, playlist_name, on_quota):
                on_quota(COST_TABLE["list"], "list")
                raise RuntimeError("playlist lookup failed")

            pl_fail_runner.yt.ensure_playlist_and_add.side_effect = _simulate_list_fail
            with (
                patch.object(lr, "check_cross_channel_gap", return_value=(True, "")),
                patch.object(lr, "estimate_due_shorts_yt_units", return_value=0),
                patch.object(lr, "_resolve_long_outputs", return_value=(mp4_16, mp4_9, thumb)),
                patch.object(
                    lr,
                    "build_long_episode_metadata",
                    return_value={
                        "youtube_title": "Long Ep 4",
                        "youtube_description": "Desc",
                        "youtube_tags": ["comedy"],
                        "youtube_comment_cta": "Comment!",
                    },
                ),
                patch.object(lr, "save_long_episodes_doc"),
                patch.object(lr, "_sync_long_episodes"),
            ):
                lr._publish_long_episode(
                    pl_fail_runner, {"episodes": [pl_fail_ep]}, state_path, pl_fail_ep, force=False
                )
            self.assertNotIn("youtube_playlist_id", pl_fail_ep)
            self.assertEqual(pl_fail_runner.quota.used(), COST_TABLE["list"])
            self.assertNotIn("playlist_insert", pl_fail_runner.quota._today()["calls"])

            # Verify flux_visuals accepts staged s{sid:02d}_*.png for rendered_scene_ids
            # and targets only batch_ids when max_new_images=1 (SP02 29/30 scenario).
            import numpy as np
            from PIL import Image

            cache_root = Path(td) / "cache"
            ep_cache = cache_root / "long_ep_02"
            ep_cache.mkdir(parents=True)
            arr = np.zeros((768, 1344, 3), dtype=np.uint8)
            arr[::4, :, :] = 255
            arr[:, ::4, :] = 180
            old_s1 = ep_cache / "s01_old_ai_oldhash.png"
            Image.fromarray(arr).save(old_s1)
            story = {
                "scenes": [
                    {"id": 1, "name": "open", "image_prompt": "Stickman enters room"},
                    {"id": 2, "name": "end", "image_prompt": "Stickman laughs loudly"},
                ]
            }
            generated_sids = []

            def fake_gen(task, ref_path, abort, **kw):
                generated_sids.append((task["sid"], ref_path is not None and ref_path.is_file()))
                Image.fromarray(arr).save(task["cached_png"])
                return "cloudflare_flux"

            with (
                patch.object(zf, "V2_CACHE_DIR", cache_root),
                patch.object(zf, "load_zinker_env"),
                patch.object(zf, "ensure_v2_dirs"),
                patch.object(zf, "_generate_one_scene", side_effect=fake_gen),
            ):
                imgs = zf.generate_scene_images(
                    {"episode_id": 2},
                    story,
                    Path(td) / "work",
                    target_w=1344,
                    target_h=768,
                    cache_subdir="long_ep_02",
                    max_new_images=1,
                    rendered_scene_ids={1},
                    target_scene_ids=[2],
                )
            self.assertEqual(len(imgs), 2)
            self.assertEqual(generated_sids, [(2, True)])

            # Even without scene 1 on disk, target_scene_ids=[2] generates scene 2 instead of scene 1.
            old_s1.unlink()
            generated_sids.clear()
            with (
                patch.object(zf, "V2_CACHE_DIR", cache_root),
                patch.object(zf, "load_zinker_env"),
                patch.object(zf, "ensure_v2_dirs"),
                patch.object(zf, "_generate_one_scene", side_effect=fake_gen),
            ):
                imgs2 = zf.generate_scene_images(
                    {"episode_id": 2},
                    {"scenes": [*story["scenes"], {"id": 3, "name": "third", "image_prompt": "Stickman waves"}]},
                    Path(td) / "work2",
                    target_w=1344,
                    target_h=768,
                    cache_subdir="long_ep_02",
                    max_new_images=1,
                    rendered_scene_ids={1},
                    target_scene_ids=[3],
                )
            self.assertEqual(generated_sids, [(3, False)])
            self.assertEqual([p.name for p in imgs2], ["scene_02.png", "scene_03.png"])

            # Verify _prep_one_batch does not re-upload cloudinary:// URLs and passes target/rendered ids.
            stage = Path(td) / "stage"
            stage.mkdir()
            (stage / "s01_open_ai_old.png").write_bytes(b"png1")
            (stage / "s02_end_ai_new.png").write_bytes(b"png2")
            prep_ep = {
                "episode_id": 2,
                "title": "SP02",
                "status": "rendering_day_2",
                "scenes_done": 1,
                "rendered_scene_ids": [1],
                "staged_scenes_urls": {"s01_open_ai_old.png": "cloudinary://zk/s01"},
                "max_images_per_day": 10,
                "story_override": {"scenes": [{"id": i} for i in range(1, 13)]},
            }
            prep_runner = Mock()
            prep_runner.cfg.slug = "zinker"
            prep_runner.cfg.extra = {}
            prep_runner.cfg.quotas.cloudflare_neurons_day = 10000
            prep_runner.cfg.quotas.cloudflare_neurons_per_image = 200
            prep_runner.cfg.paths.data_dir = Path(td)
            prep_runner.now.return_value = dt.datetime(2026, 12, 25, 17, 0, tzinfo=dt.timezone.utc)
            prep_runner.store.can_write.return_value = True
            with (
                patch.object(lr, "_stage_dir_for", return_value=stage),
                patch.object(lr, "restore_staged_pngs_from_supabase", return_value=0),
                patch.object(lr, "estimate_unrendered_shorts_images", return_value=0),
                patch.object(lr, "image_capacity", return_value=1),
                patch.object(lr, "can_prep_today", return_value=(True, "")),
                patch.object(lr, "_call_generate_scene_images", return_value=[]) as call_gen,
                patch.object(lr, "upload_staged_pngs_to_supabase", return_value={"s02_end_ai_new.png": "cloudinary://zk/s02"}) as up_mock,
                patch.object(lr, "save_long_episodes_doc"),
                patch.object(lr, "_sync_long_episodes"),
            ):
                lr._prep_one_batch(prep_runner, {"episodes": [prep_ep]}, state_path, prep_ep)
            self.assertEqual(call_gen.call_args.kwargs["rendered_scene_ids"], {1})
            self.assertEqual(call_gen.call_args.kwargs["target_scene_ids"], [2])
            self.assertEqual(
                [x.name for x in up_mock.call_args.args[2]],
                ["s02_end_ai_new.png"],
            )
