"""Regression checks for per-render memory bounds."""

import unittest
from pathlib import Path
from unittest.mock import patch

from zinker.long_renderer import _caption_reader, _scene_reader


class RenderCacheTests(unittest.TestCase):
    @patch("zinker.long_renderer._load_scene_bgr", side_effect=lambda *_: object())
    def test_transition_reuses_next_scene_then_evicts_previous(self, load):
        paths = [Path(f"scene_{i}.png") for i in range(24)]
        read = _scene_reader(paths)
        first = read(0)
        for index in range(len(paths) - 1):
            current, following = read(index), read(index + 1)
            self.assertIs(current, read(index))
            self.assertIs(following, read(index + 1))
            self.assertEqual(read.cache_info().currsize, 2)
        self.assertEqual(load.call_count, len(paths))
        self.assertIsNot(first, read(0))
        self.assertIsNot(read(0), _scene_reader(paths)(0))

    @patch(
        "zinker.long_renderer._render_karaoke_card_rgba",
        side_effect=lambda *_: object(),
    )
    def test_only_active_caption_retained(self, render):
        chunks = [{"words": ["one", "two"]}, {"words": ["three"]}]
        read = _caption_reader(chunks)
        render.assert_not_called()
        for chunk, word in [(0, 0), (0, 1), (1, 0)]:
            self.assertIs(read(chunk, word), read(chunk, word))
            render.assert_called_with(chunks[chunk]["words"], word)
            self.assertEqual(read.cache_info().currsize, 1)
        self.assertEqual(render.call_count, 3)

    def test_overlay_cache_preserves_pixels_across_changes(self):
        import numpy as np
        from zinker.long_renderer import _composite_card

        rng = np.random.default_rng(20)
        frame = rng.integers(256, size=(120, 180, 3), dtype=np.uint8)
        cache = {}
        for _ in range(2):
            card = rng.integers(256, size=(64, 120, 4), dtype=np.uint8)
            for scale, opacity in [
                (1, 1),
                (1, 1),
                (0.88, 1),
                (0.88, 1),
                (0.88, 0.5),
                (0.88, 1),
            ]:
                reference, cached = frame.copy(), frame.copy()
                options = {"scale": scale, "opacity": opacity}
                _composite_card(reference, card, 40, 32, **options)
                _composite_card(cached, card, 40, 32, cache=cache, **options)
                np.testing.assert_array_equal(reference, cached)
                self.assertEqual(len(cache), 1)
