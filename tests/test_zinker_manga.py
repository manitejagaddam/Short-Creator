import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.shared.ai_quota import fits
from zinker.manga import pipeline as p
from zinker.manga import season as s
from zinker.manga.storage import Vault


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
