"""Offline replay of a partially completed Tiny Genius illustration set."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from tinygenius import episode_generator as renderer


class SceneRecovery(unittest.TestCase):
    def test_simple_art_is_reused_and_only_missing_scenes_are_requested(self):
        ep = {"episode_id": 170, "series_key": "science_mysteries"}
        scenes = [
            dict(id=i, visual_prompt=f"An illustration of a cloud above {i} houses.")
            for i in range(1, 9)
        ]
        ledger = Mock()
        ledger.reserve_image.return_value = True
        missing = {3, 6}

        def draw(ep, scene, dest, **kwargs):
            if scene["id"] in missing:
                return False
            pixels = np.full((400, 225, 3), 200, np.uint8)
            cv2.circle(pixels, (112, 150), 50, (50, 150, 240), -1)
            return cv2.imwrite(str(dest), pixels)

        with (
            TemporaryDirectory() as folder,
            patch.object(renderer, "CUSTOM_SCENES_DIR", Path(folder) / "custom"),
            patch.object(renderer, "_get_cloudflare_ledger", return_value=ledger),
            patch.object(
                renderer, "generate_cloudflare_scene_image", side_effect=draw
            ) as cloud,
            patch.object(
                renderer, "generate_gemini_scene_image", return_value=False
            ) as gemini,
        ):
            root = Path(folder)
            with self.assertRaisesRegex(
                renderer.EpisodePostponeError,
                r"3: Cloudflare returned no frame.*6: Cloudflare returned no frame",
            ):
                renderer._render_scenes_for_episode(ep, scenes, root)
            self.assertEqual(len(json.loads((root / "manifest.json").read_text())), 6)
            self.assertEqual(ledger.refund_image.call_count, 2)
            self.assertEqual(gemini.call_count, 2)
            missing.clear()
            cloud.reset_mock()
            renderer._render_scenes_for_episode(ep, scenes, root)
            self.assertCountEqual(
                [call.args[1]["id"] for call in cloud.call_args_list], [3, 6]
            )
            self.assertEqual(len(json.loads((root / "manifest.json").read_text())), 8)
            cloud.reset_mock()
            renderer._render_scenes_for_episode(ep, scenes, root)
            cloud.assert_not_called()
            (root / "scene_3.png").write_bytes(b"invalid")
            renderer._render_scenes_for_episode(ep, scenes, root)
            self.assertEqual(cloud.call_count, 1)
            self.assertEqual(cloud.call_args.args[1]["id"], 3)

    def test_retry_uses_only_matching_detail_shots(self):
        from tinygenius.rendering.scene_recovery import recover_details

        scenes = [dict(id=i, image_prompt="") for i in range(1, 9)]
        scenes[0]["image_prompt"] = "Meena studies an Antarctic ozone map"
        scenes[2]["image_prompt"] = "Meena notices Antarctica on an Antarctic polar map"
        scenes[5]["image_prompt"] = "violet rays in the atmospheric band"
        scenes[6]["image_prompt"] = "atmospheric band lets violet rays reach the ice"
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for i in (1, 7):
                pixels = np.random.default_rng(i).integers(0, 255, (400, 225, 3), np.uint8)
                cv2.imwrite(str(root / f"scene_{i}.png"), pixels)
            def recover():
                return recover_details(scenes, [3, 6], {1, 7}, root, renderer._readable_short_image)
            self.assertEqual(recover(), {3: 1, 6: 7})
            scenes[2]["image_prompt"] = "unrelated shot"
            self.assertEqual(recover(), {6: 7})

    def test_blank_image_never_reaches_render(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "scene.png"
            cv2.imwrite(str(path), np.zeros((256, 128, 3), np.uint8))
            self.assertFalse(renderer._readable_short_image(path))
