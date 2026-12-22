"""Offline checks of the actual writer and image-provider requests."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core import topics
from core.config import ChannelRegistry
from tinygenius import visual_fetcher as tg
from tinygenius.episode_generator import _scene_prompt_hash
from tinygenius.story_library import catalog
from zinker import flux_visuals as zf
from zinker.story_engine import WORLD_STYLE, _sanitize_image_prompt


class PromptTests(unittest.TestCase):
    def writer(self, channel, topic):
        client = Mock()
        client.generate_json.return_value = (None, "offline")
        with patch("tinygenius.story_library.context", return_value="17. sample"), self.assertRaises(ValueError):
            topics.write_story(ChannelRegistry.load(channel), {}, topic, client)
        return client.generate_json.call_args.kwargs["system_prompt"]

    def test_no_story_leakage(self):
        for channel, category in (("zinker", "friends"), ("tiny_genius", "science"),
                                  ("tiny_genius", "history")):
            prompt = self.writer(channel, dict(category=category, title="Test", angle="Test"))
            self.assertIn("exactly eight scenes", prompt)
            self.assertNotIn("8-10 scenes", prompt)
            self.assertNotIn("Krishna", prompt)
            self.assertIn("one visible instant", prompt)
            if category == "history":
                self.assertNotIn("Let a child", prompt)
        first, second = catalog()[:2]
        self.assertIn("Bhudevi", self.writer("tiny_genius", first))
        self.assertNotIn("Bhudevi", self.writer("tiny_genius", second))
        self.assertIn("source_verse", self.writer("tiny_genius", second))

    def test_tiny_request_and_cache_match(self):
        ep = dict(series_key="animals_inventions", topic_category="tech")
        scene = dict(image_prompt="A girl watches two gears turning.", title="Spoiler")
        expected = tg.build_scene_prompt(ep, scene)
        self.assertIn("gears", expected)
        self.assertNotIn("animal", expected)
        self.assertNotIn("Spoiler", expected)
        self.assertEqual(_scene_prompt_hash(ep, scene), _scene_prompt_hash(ep, dict(scene, title="Changed")))
        self.assertNotEqual(_scene_prompt_hash(ep, scene), _scene_prompt_hash(ep, dict(scene, image_prompt="A wheel")))
        with patch.object(tg, "_get_setting", return_value="test"), patch.object(
            tg, "call_cloudflare_flux_image", return_value=None
        ) as flux:
            tg.generate_cloudflare_scene_image(ep, scene, Path("unused"))
            self.assertEqual(flux.call_args.kwargs["prompt"], expected)
            tg.generate_cloudflare_scene_image(ep, scene, Path("unused"), aspect="16:9")
            self.assertIn("16:9", flux.call_args.kwargs["prompt"])
            self.assertEqual(flux.call_args.kwargs["width"], 1344)
        with patch.object(tg, "_get_setting", return_value="test"), patch.object(
            tg, "_get_gemini_image_ledger"
        ), patch.object(tg.ai_quota, "post", return_value=Mock(ok=False, status_code=400)) as post:
            tg.generate_gemini_scene_image(ep, scene, Path("unused"))
            self.assertEqual(post.call_args.kwargs["json"]["contents"][0]["parts"][0]["text"], expected)

    def test_legacy_and_long_prompts(self):
        scene = dict(image_prompt="A boy with an orange scarf lifts a box, Featuring round white-headed stickman doodle character, vertical 9:16 portrait framing")
        prompt, _ = zf._scene_prompt_text({}, dict(world_style=WORLD_STYLE), scene, landscape=True)
        self.assertEqual(prompt.count("scarf"), 1)
        self.assertNotIn("portrait", prompt)
        self.assertNotIn("9:16", prompt)
        self.assertIn("16:9", prompt)
        self.assertIn("lifts a box", prompt)

    def test_single_object_and_short_action(self):
        action = "Still life of a brass key"
        cleaned = _sanitize_image_prompt(action, "He was late", "Narrator", "Lost", "unrelated", [])
        self.assertEqual(cleaned, action)
        scene = dict(image_prompt=cleaned, characters=["MainDoodle", "CalmFriend"])
        prompt, _ = zf._scene_prompt_text({}, {}, scene)
        self.assertIn("brass key", prompt)
        self.assertNotIn("glasses", prompt)
        self.assertNotIn("scarf", prompt)

    def test_reserved_space_for_style_and_framing(self):
        scene = dict(image_prompt="A telescope. " + "metal tube " * 200 + " vertical 9:16 portrait")
        for prompt in (tg.build_scene_prompt({}, scene, "16:9"),
                       zf._scene_prompt_text({}, {}, scene, landscape=True)[0]):
            self.assertLessEqual(len(prompt), 950)
            self.assertIn("telescope", prompt)
            self.assertIn("16:9", prompt)
            self.assertIn("No text", prompt)
            self.assertNotIn("9:16", prompt)
