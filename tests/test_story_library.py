import copy
import datetime as dt
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tinygenius import story_library as library
from tinygenius import weekly as w
from tinygenius.devotional_series import next_topic

MONDAY = dt.date(2026, 12, 21)


def rows(total):
    episodes = []
    for i, topic in enumerate(copy.deepcopy(library.catalog()[:total])):
        item = topic["chapter"]
        item["length"] = total
        pid = f"tiny_genius/series/chapter_{item['index']:04d}/ep_{i + 1}"
        episodes.append(
            dict(
                episode_id=i + 1,
                title=topic["title"],
                status="uploaded",
                topic_reference=topic,
                youtube_url=f"watch/{i}",
                scheduled_date=str(MONDAY + dt.timedelta(days=i)),
                cloudinary_public_id=pid,
                series_cloudinary_url=url(pid),
            )
        )
    return episodes


def url(pid):
    return f"https://res.cloudinary.com/demo/video/upload/v1/{pid}.mp4"


class LibraryTests(unittest.TestCase):
    def test_private_original_compilation_after_cloud_refresh(self):
        from tinygenius.uploaders.supabase_store import _LOCAL_ONLY_EPISODE_FIELDS

        ep = rows(1)[0]
        ep.pop("series_cloudinary_url")
        ep["cloudinary_original"] = {"resource_type": "video", "format": "mp4"}
        for field in ("topic_reference", "series_cloudinary_url", "cloudinary_original",
                      "dedicated_playlist", "ig_media_id", "upload_operations"):
            self.assertIn(field, _LOCAL_ONLY_EPISODE_FIELDS)
        with tempfile.TemporaryDirectory() as folder, patch(
            "core.shared.private_media.download", return_value=b"verified"
        ) as download:
            path = Path(folder) / "source.mp4"
            w.films.fetch_clip(ep, path, None)
            download.assert_called_once_with("tiny_genius", ep["cloudinary_original"])
            self.assertEqual(path.read_bytes(), b"verified")
            ep["cloudinary_original"]["resource_type"] = "image"
            with self.assertRaises(ValueError):
                w.films.fetch_clip(ep, path, None)

    def test_chapter_boundaries_and_script_identity(self):
        topics = library.catalog()
        verses = [(str(n), f"event{n}") for n in range(1, 70)]
        with patch.object(library, "reference", return_value=verses):
            for topic, lo, hi in zip(topics, (17, 27, 56), (26, 55, 69)):
                excerpt = library.context(topic["chapter"]).splitlines()
                self.assertTrue(excerpt[0].startswith(f"{lo}."))
                self.assertTrue(excerpt[-1].startswith(f"{hi}."))
                self.assertTrue(all(lo <= int(v.split(".")[0]) <= hi for v in excerpt))
        wrong = {"10002": {"topic_reference": topics[0]}}
        self.assertIsNone(library.saved_script(wrong, topics[1]))
        for first, second in zip(topics, topics[1:124]):
            a, b = first["chapter"], second["chapter"]
            if a["source_chapter"] == b["source_chapter"]:
                self.assertEqual(a["verse_end"] + 1, b["verse_start"])
            else:
                self.assertEqual(a["source_chapter"] + 1, b["source_chapter"])

    def test_revoice_requires_all_original_stills(self):
        from PIL import Image
        from tinygenius.episode_generator import _reuse_scene_images

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            Image.new("RGB", (16, 16)).save(folder / "scene_1.png")
            _reuse_scene_images(folder, 1)
            with self.assertRaises(FileNotFoundError):
                _reuse_scene_images(folder, 2)
            (folder / "scene_1.mp4").touch()
            with self.assertRaises(ValueError):
                _reuse_scene_images(folder, 1)

    def test_scene_sources_must_belong_to_part_in_order(self):
        from core.topics import StoryRevision, check_verse_order

        excerpt = "17. burden\n18-19. appeal\n26. reassurance"
        check_verse_order([{"source_verse": i} for i in (17, 18, 18, 26)], excerpt)
        for seq in [(17, 27), (26, 17), (19,), (None,)]:
            with self.assertRaises(StoryRevision):
                check_verse_order([{"source_verse": i} for i in seq], excerpt)

    def test_devotional_language_and_art(self):
        from core.topics import StoryRevision, check_narration

        line = dict(narration="భూదేవి ఆవు రూపంలో బ్రహ్మదేవుడి దగ్గరికి వెళ్లింది.")
        check_narration([line], tiny=True, devotional=True)
        for bad in [dict(narration="భూమి cow రూపంలో వెళ్ళింది."),
                    dict(line, image_prompt="A child watching a smartphone video")]:
            with self.assertRaises(StoryRevision):
                check_narration([bad], tiny=True, devotional=True)

    def test_story_order(self):
        stories = library.catalog()
        first = [s["chapter"] for s in stories if s["chapter"]["arc"] == "sb10"]
        self.assertEqual(len(first), 124)
        self.assertEqual(
            sorted(set(c["source_chapter"] for c in first)), list(range(1, 91))
        )
        self.assertEqual(
            [c["legacy"] for c in first if c["legacy"]], list(range(1, 15))
        )
        self.assertEqual(stories[124]["chapter"]["deity"], "Dhruva")
        episodes = rows(2)
        self.assertIsNone(library.daily(episodes, MONDAY))
        self.assertEqual(
            next_topic(episodes, MONDAY, start=15)["chapter"]["deity"], "Rama"
        )
        self.assertEqual(
            library.daily(episodes, MONDAY + dt.timedelta(days=2))["chapter"][
                "segment"
            ],
            3,
        )
        episodes[1].pop("youtube_url")
        self.assertIsNone(library.daily(episodes, MONDAY + dt.timedelta(days=2)))

    def test_source_and_playlist_in_metadata(self):
        from tinygenius.metadata_builder import build_upload_metadata

        ep = rows(1)[0]
        ep.update(
            series_key="devotional_stories",
            dedicated_playlist="Sri Krishna — Daily Stories",
            series_total=124,
            playlist_order=1,
        )
        meta = build_upload_metadata(ep)
        self.assertIn(ep["topic_reference"]["url"], meta["youtube_description"])
        self.assertFalse(meta["playlist_url"])

    def test_segmentation_preserves_order(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(w, "LIMIT", 8),
            patch.object(w, "verify"),
            patch.object(w, "download"),
        ):
            folder = Path(tmp)
            clips = []
            for i in range(5):
                path = folder / f"clip{i}"
                path.write_bytes(bytes([i]) * 4)
                clips.append((path, 1))

            def join(paths, out):
                out.write_bytes(b"".join(p.read_bytes() for p in paths))

            def upload(path, cloud, public_id):
                return url(public_id), public_id

            with (
                patch.object(w.films, "assemble", side_effect=join),
                patch.object(w, "upload_to_cloudinary", side_effect=upload),
            ):
                result = w.extend({}, "sb10", clips, {}, folder)
            self.assertEqual([a["seconds"] for a in result["assets"]], [2, 2, 1])
            self.assertEqual(
                b"".join((folder / f"section{i}.mp4").read_bytes() for i in range(3)),
                b"".join(p.read_bytes() for p, _ in clips),
            )

    def test_sundays_and_missing_receipts(self):
        episodes = rows(15)
        self.assertFalse(list(w.groups(episodes, MONDAY + dt.timedelta(days=5))))
        self.assertEqual(
            [
                len(p)
                for p in next(w.groups(episodes, MONDAY + dt.timedelta(days=20)))[1]
            ],
            [7, 7, 1],
        )
        episodes[3].pop("youtube_url")
        self.assertEqual(
            [
                len(p)
                for p in next(w.groups(episodes, MONDAY + dt.timedelta(days=20)))[1]
            ],
            [3],
        )

    def test_archived_clip_without_relay_id_requires_exact_receipts(self):
        ep = rows(1)[0]
        pid = ep.pop("cloudinary_public_id")
        book = dict(
            parts=[dict(youtube_url="published", source_ids=[1], source_urls={"1": url(pid)})],
            cleanup=[1], assets=[dict(id="master")], verify_ids=["master"], retired=[],
        )
        with patch.object(w, "download"), patch.object(w, "delete_from_cloudinary") as delete:
            def cleanup():
                return w.cleanup(book, "sb10", {1: ep}, {"cloud_name": "demo"}, Path("."))
            with self.assertRaises(ValueError):
                cleanup()
            ep["instagram_url"] = "published"
            ep["cloudinary_public_id"] = "unrelated"
            with self.assertRaises(ValueError):
                cleanup()
            ep.pop("cloudinary_public_id")
            ep["series_cloudinary_url"] = url("different")
            with self.assertRaises(ValueError):
                cleanup()
            delete.assert_not_called()
            ep["series_cloudinary_url"] = url(pid)
            self.assertTrue(cleanup())
            delete.assert_called_once_with(pid, {"cloud_name": "demo"})

    def test_bad_archive_blocks_cleanup(self):
        ep = rows(1)[0]
        asset = dict(url=url("new"), id="new", sha256="invalid", seconds=2)
        book = dict(
            parts=[dict(youtube_url="published", source_ids=[1])],
            cleanup=[1],
            assets=[asset],
            verify_ids=["new"],
            retired=[],
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                w.films,
                "fetch_clip",
                side_effect=lambda ep, p, s: p.write_bytes(b"corrupt"),
            ),
            patch.object(w, "delete_from_cloudinary") as delete,
        ):
            with self.assertRaisesRegex(ValueError, "checksum"):
                w.cleanup(book, "sb10", {1: ep}, {"cloud_name": "demo"}, Path(tmp))
            delete.assert_not_called()

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed"
    )
    def test_two_week_archive_and_playlists(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = folder / "source.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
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
            bg = folder / "wide.png"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=green:s=480x270",
                    "-frames:v",
                    "1",
                    str(bg),
                ],
                check=True,
            )
            episodes = rows(14)
            runner = Mock()
            runner.cfg.paths.data_dir = folder
            runner.cfg.setting.return_value = "cloudinary://a:b@demo"
            runner.load_episodes.return_value = {"episodes": episodes}
            runner.yt.ensure_playlist_and_add.return_value = "list"
            cloud = {ep["series_cloudinary_url"]: src.read_bytes() for ep in episodes}

            def fetch(ep, p, store):
                p.write_bytes(cloud[ep["series_cloudinary_url"]])

            def upload(path, cfg, public_id):
                cloud[url(public_id)] = path.read_bytes()
                return url(public_id), public_id

            def delete(pid, cfg):
                cloud.pop(url(pid))
                return True

            def book():
                return json.loads(
                    (folder / "library_archive.json").read_text(encoding="utf8")
                )["sb10"]

            with (
                patch.object(w.films.lh, "regular_shorts_complete", return_value=True),
                patch.object(w.films, "fetch_clip", side_effect=fetch),
                patch.object(w, "upload_to_cloudinary", side_effect=upload),
                patch.object(w, "delete_from_cloudinary", side_effect=delete) as remove,
                patch.object(w, "backdrop", return_value=bg),
                patch.object(w.films, "guarded") as guard,
            ):
                guard.return_value.side_effect = [
                    {"video_id": str(i)} for i in range(3)
                ]
                runner.now.return_value = dt.datetime(2026, 12, 27, 22)
                w.run_library(runner, folder)
                self.assertEqual(len(book()["parts"]), 1)
                remove.assert_not_called()
                w.run_library(runner, folder)
                self.assertEqual(remove.call_count, 7)
                runner.now.return_value = dt.datetime(2027, 1, 3, 22)
                w.run_library(runner, folder)
                self.assertEqual(book()["complete"]["source_ids"], list(range(1, 15)))
                self.assertEqual(len(book()["assets"]), 1)
                w.run_library(runner, folder)
                w.run_library(runner, folder)
                self.assertEqual(remove.call_count, 15)
                self.assertEqual(len(cloud), 1)
                self.assertEqual(guard.call_count, 3)
                w.sync_playlists(runner)
                w.sync_playlists(runner)
                self.assertEqual(runner.yt.ensure_playlist_and_add.call_count, 3)
                self.assertEqual(
                    runner.yt.ensure_playlist_and_add.call_args.kwargs["playlist_name"],
                    "Sri Krishna — Weekly Compilations",
                )

    def test_cleanup_value_error_skips_book_without_blocking_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ep1 = rows(1)[0]
            ep2 = copy.deepcopy(ep1)
            ep2["episode_id"] = 2
            ep2["youtube_url"] = "watch/2"
            ep2["topic_reference"]["chapter"]["arc"] = "rama"
            ep2["topic_reference"]["chapter"]["deity"] = "Rama"
            archive = {
                "sb10": dict(parts=[dict(youtube_url="p1", source_ids=[1])], cleanup=[1], assets=[], verify_ids=[], retired=[]),
                "rama": dict(parts=[dict(youtube_url="p2", source_ids=[2])], cleanup=[2], assets=[], verify_ids=[], retired=[], complete=dict(youtube_url="done")),
            }
            (folder / "library_archive.json").write_text(json.dumps(archive), encoding="utf8")
            runner = Mock()
            runner.cfg.paths.data_dir = folder
            runner.cfg.has_target.return_value = True
            runner.cfg.setting.return_value = "cloudinary://a:b@demo"
            runner.load_episodes.return_value = {"episodes": [ep1, ep2]}
            runner.now.return_value = dt.datetime(2026, 12, 28, 12)
            with (
                patch.object(w, "groups", return_value=[("sb10", [[ep1]]), ("rama", [[ep2]])]),
                patch.object(w, "cleanup", side_effect=[ValueError("Retaining library clips"), False]) as cl,
            ):
                w.run_library(runner, folder)
            self.assertEqual(cl.call_count, 2)

    def test_sync_playlists_none_order_and_on_quota_callback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            ep = dict(
                episode_id=1,
                dedicated_playlist="Test Playlist",
                youtube_url="https://youtu.be/abc",
                playlist_order=None,
            )
            (folder / "episodes_status.json").write_text(json.dumps({"episodes": [ep]}), encoding="utf8")
            runner = Mock()
            runner.cfg.paths.data_dir = folder
            runner.store.can_write.return_value = False
            runner.quota.can_spend.return_value = True
            runner.yt.ensure_playlist_and_add.side_effect = RuntimeError("transient")
            w.sync_playlists(runner)
            self.assertIs(runner.yt.ensure_playlist_and_add.call_args.kwargs["on_quota"], runner.quota.record)
            runner.quota.record.assert_not_called()

            # Simulate 404 delete-recovery billing via on_quota even when no manual charge exists.
            def _simulate_recovery(*args, **kwargs):
                cb = kwargs["on_quota"]
                cb(1, "list")
                cb(1, "list")
                cb(50, "playlist_create")
                cb(50, "playlist_insert")
                return "PL123"

            runner.yt.ensure_playlist_and_add.side_effect = _simulate_recovery
            w.sync_playlists(runner)
            self.assertEqual(runner.yt.ensure_playlist_and_add.call_args.kwargs["position"], 9999)
            self.assertIs(runner.yt.ensure_playlist_and_add.call_args.kwargs["on_quota"], runner.quota.record)
            self.assertEqual(
                [call.args for call in runner.quota.record.call_args_list],
                [(1, "list"), (1, "list"), (50, "playlist_create"), (50, "playlist_insert")],
            )
