"""Offline checks of the actual writer and image-provider requests."""

import json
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

    def test_category_direction(self):
        from zinker.story_voice import MODE_DIRECTION, review

        for channel, categories in topics.CATEGORIES.items():
            for category, mode in categories.items():
                with self.subTest(category=category):
                    prompt = self.writer(channel, dict(category=category, title="Test", angle="Test"))
                    if channel == "zinker":
                        self.assertIn(MODE_DIRECTION[mode], prompt)
                    else:
                        self.assertIn(topics.TINY_DIRECTION[category], prompt)
                        if category == "devotional":
                            self.assertNotIn("Let a child", prompt)
        self.assertIn("third person", review(["I hid the keys."]))
        self.assertIsNone(review(["His shortcut worked."]))

    @patch("core.shared.llm_router.ai_quota.post")
    def test_writer_provider_and_revision_consistency(self, post):
        from core.shared.llm_router import LLMClient, LLMConfig

        client = LLMClient(LLMConfig(groq_api_key="offline-test", gemini_api_key="offline-test",
                                     groq_min_interval_sec=0))
        groq = Mock(ok=True)
        groq.json.return_value = {"choices": [{"message": {"content": "invalid"}, "finish_reason": "stop"}]}
        gemini = Mock(ok=True)
        gemini.json.return_value = {"candidates": [{"content": {"parts": [{"text": '{"scenes": []}'}]}}]}
        post.side_effect = [groq, gemini] * 3
        topic = dict(category="friends", title="Lost keys", angle="A borrowed key", score=42, url="unused")
        with self.assertRaises(ValueError):
            topics.write_story(ChannelRegistry.load("zinker"), {}, topic, client)
        bodies = [call.kwargs["json"] for call in post.call_args_list]
        self.assertEqual(len(bodies), 6)
        for idx, (writer, fallback) in enumerate(
            (bodies[i : i + 2] for i in range(0, len(bodies), 2))
        ):
            system, user = writer["messages"]
            self.assertEqual(system, bodies[0]["messages"][0])
            self.assertEqual(system["content"], fallback["systemInstruction"]["parts"][0]["text"])
            self.assertEqual(user["content"], fallback["contents"][0]["parts"][0]["text"])
            request = json.loads(user["content"])
            self.assertEqual(request["mode"], "cringe_tease")
            self.assertEqual(set(request["topic"]), {"category", "title", "angle"})
            self.assertEqual("revision" in request, idx > 0)

    def test_two_stage_story_and_illustrator_chain(self):
        from core.story_prompts import VOICE_EXAMPLE_TINY_DEVOTIONAL

        good_story = {
            "title": "Glaasu Chukkalu",
            "scenes": [
                {
                    "narration": line,
                    "subtitle_tenglish": sub,
                }
                for line, sub in [
                    ("నీళ్లన్నీ గ్లాసు లోపలే ఉన్నాయి కదా, మరి బయట ఈ చుక్కలు ఎక్కడి నుంచి వచ్చాయో తెలుసా మీకు?", "neellanni glaasu lopale unnaayi kadaa, mari bayata ee chukkalu ekkadi nunchi vachaayo telusa meeku?"),
                    ("ఒక చిన్నారి తన చల్లటి నీళ్ల గ్లాసుని తిప్పి చూసింది.", "oka chinnaari tana challati neella glaasuni tippi choosindi."),
                    ("గ్లాసుకి రంధ్రం ఉందేమోనని ఒక గుడ్డతో బయటంతా తుడిచింది.", "glaasuki randhram undemonani oka guddatho bayatantaa tudichindi."),
                    ("కాసేపటికే మళ్లీ చిన్న చుక్కలు బయట మెరిశాయి.", "kaasepatike malli chinna chukkalu bayata merisaayi."),
                    ("ఇంకొక గ్లాసులో మామూలు నీళ్లు పోసి పక్కన పెట్టింది.", "inkoka glaasulo maamoolu neellu posi pakkana pettindi."),
                    ("రెండింటినీ తాకి చూస్తే చల్లటి గ్లాసు ఒక్కటే తడిగా ఉంది.", "rendintinee taaki chooste challati glaasu okkate tadigaa undi."),
                    ("మన చుట్టూ ఉన్న గాలిలో నీటి ఆవిరి దాగి ఉంటుంది.", "mana chuttoo unna gaalilo neeti aaviri daagi untundi."),
                    ("ఆ ఆవిరి చల్లటి గ్లాసుకి తగిలి ముత్యాల్లా మెరిసింది.", "aa aaviri challati glaasuki tagili mutyaallaa merisindi."),
                ]
            ],
        }
        good_art = {
            "scenes": [
                {
                    "id": i,
                    "image_prompt": f"Wide view {i} of a girl in a yellow dress examining a steel tumbler on a wooden table in warm morning kitchen light.",
                }
                for i in range(1, 9)
            ]
        }
        client = Mock()
        client.generate_json.side_effect = [(good_story, "mock1"), (good_art, "mock2")]
        ep = topics.write_story(
            ChannelRegistry.load("tiny_genius"),
            {"episode_id": 1},
            {"category": "science", "title": "Cold glass", "angle": "Drops outside"},
            client,
        )
        self.assertEqual(client.generate_json.call_count, 2)
        c1_req = json.loads(client.generate_json.call_args_list[0].args[0])
        c2_req = json.loads(client.generate_json.call_args_list[1].args[0])
        c2_sys = client.generate_json.call_args_list[1].kwargs["system_prompt"]
        # Call 1 example carries narration only (zero image_prompt, zero Krishna leakage).
        self.assertIn("voice_example_do_not_copy_plot", c1_req)
        self.assertNotEqual(c1_req["voice_example_do_not_copy_plot"], VOICE_EXAMPLE_TINY_DEVOTIONAL)
        self.assertTrue(all("image_prompt" not in ex for ex in c1_req["voice_example_do_not_copy_plot"]))
        # Call 2 receives all 8 locked lines and merges image prompts without altering narration.
        self.assertEqual(len(c2_req["scenes"]), 8)
        self.assertIn("one visible instant", c2_sys)
        self.assertEqual(ep["script_override"][0]["narration"], good_story["scenes"][0]["narration"])
        self.assertIn("Wide view 8", ep["script_override"][7]["visual_prompt"])

        # Call 2 failure falls back gracefully to deterministic repair_visuals without losing story.
        client_fb = Mock()
        client_fb.generate_json.side_effect = [(json.loads(json.dumps(good_story)), "mock1"), (None, "down"), (None, "down")]
        ep_fb = topics.write_story(
            ChannelRegistry.load("tiny_genius"),
            {"episode_id": 2},
            {"category": "science", "title": "Cold glass 2", "angle": "Drops"},
            client_fb,
        )
        self.assertEqual(client_fb.generate_json.call_count, 3)
        self.assertEqual(len(ep_fb["script_override"]), 8)
        self.assertTrue(all(len(s["image_prompt"]) <= 260 for s in ep_fb["script_override"]))

        # Pre-birth Krishna sb10 ch1 seg1 must NOT include the devotional Krishna example.
        first = catalog()[0]
        self.assertIsNone(topics._select_voice_example(True, "devotional", first["chapter"], first["title"]))

        # Out-of-order Call 2 IDs (8..1) map each prompt back to its true scene (1..8).
        rev_art = {"scenes": list(reversed(good_art["scenes"]))}
        client_rev = Mock()
        client_rev.generate_json.side_effect = [(json.loads(json.dumps(good_story)), "mock1"), (rev_art, "mock2")]
        ep_rev = topics.write_story(
            ChannelRegistry.load("tiny_genius"),
            {"episode_id": 3},
            {"category": "science", "title": "Cold glass 3", "angle": "Drops"},
            client_rev,
        )
        self.assertIn("Wide view 1", ep_rev["script_override"][0]["image_prompt"])
        self.assertIn("Wide view 8", ep_rev["script_override"][7]["image_prompt"])

        # Duplicate Call 2 IDs trigger retry rather than silently misaligning prompts.
        dup_art = {"scenes": [dict(r, id=1 if idx == 1 else r["id"]) for idx, r in enumerate(good_art["scenes"])]}
        client_dup = Mock()
        client_dup.generate_json.side_effect = [
            (json.loads(json.dumps(good_story)), "mock1"),
            (dup_art, "mock2"),
            (good_art, "mock2"),
        ]
        ep_dup = topics.write_story(
            ChannelRegistry.load("tiny_genius"),
            {"episode_id": 4},
            {"category": "science", "title": "Cold glass 4", "angle": "Drops"},
            client_dup,
        )
        self.assertEqual(client_dup.generate_json.call_count, 3)
        self.assertIn("duplicate_scene_id_1", client_dup.generate_json.call_args_list[2].args[0])
        self.assertIn("Wide view 8", ep_dup["script_override"][7]["image_prompt"])

        # Devotional Call 2 containing "school" retries cleanly instead of crashing _assemble_story().
        bad_dev_art = {
            "scenes": [
                dict(r, image_prompt="A quiet school courtyard with warm morning lamps.")
                if r["id"] == 3 else r
                for r in good_art["scenes"]
            ]
        }
        client_dev = Mock()
        client_dev.generate_json.side_effect = [
            (json.loads(json.dumps(good_story)), "mock1"),
            (bad_dev_art, "mock2"),
            (good_art, "mock2"),
        ]
        dev_topic = {
            "category": "devotional",
            "title": "Deepam Katha",
            "angle": "Warm evening lamp",
            "chapter": {"deity": "Rama", "appearance": "a calm prince in yellow silk", "position": 1, "length": 10, "arc": "rama", "title": "Deepam", "beat": "Evening prayer"},
        }
        ep_dev = topics.write_story(
            ChannelRegistry.load("tiny_genius"),
            {"episode_id": 5},
            dev_topic,
            client_dev,
        )
        self.assertEqual(client_dev.generate_json.call_count, 3)
        self.assertIn("forbidden_devotional_prop_scene_3", client_dev.generate_json.call_args_list[2].args[0])
        self.assertNotIn("school", ep_dev["script_override"][2]["image_prompt"].lower())

        # Call 2 double-failure on benign "He held his breath." yields safe <= 260-char fallback.
        benign_story = {
            "title": "Quiet Pause",
            "scenes": [
                {"narration": line}
                for line in [
                    "He checked the loose shelf before opening the latch.",
                    "He held his breath.",
                    "The door creaked half an inch wider than before.",
                    "His shoe tapped the top step with a sharp squeak.",
                    "A tin lid rolled softly across the quiet floor.",
                    "He froze by the broom until the hum faded out.",
                    "The hallway lamp flickered warm gold over the wall.",
                    "He burst out laughing when the cat blinked back.",
                ]
            ],
        }
        client_zk_fb = Mock()
        client_zk_fb.generate_json.side_effect = [(benign_story, "mock1"), (None, "down"), (None, "down")]
        ep_zk_fb = topics.write_story(
            ChannelRegistry.load("zinker"),
            {"episode_id": 6},
            {"category": "everyday", "title": "Quiet Pause", "angle": "Late-night snack"},
            client_zk_fb,
        )
        self.assertEqual(client_zk_fb.generate_json.call_count, 3)
        held_prompt = ep_zk_fb["story_override"]["scenes"][1]["image_prompt"]
        self.assertTrue(held_prompt.strip())
        self.assertLessEqual(len(held_prompt), 260)
        self.assertFalse(topics.is_unsafe_visual_prompt(held_prompt))

        # Word merely ending in "-కానీ" is not falsely rejected; standalone "కానీ." still is.
        topics.check_narration([{"narration": "ఆమె పేరు మస్కానీ."}], tiny=True)
        with self.assertRaises(topics.StoryRevision):
            topics.check_narration([{"narration": "ఆమె అలా ఆగింది కానీ."}], tiny=True)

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

    def test_serial_style_and_two_person_costumes(self):
        ep = {"topic_reference": {"chapter": {"arc": "sb10", "deity": "Krishna"}}}
        prompt = tg.build_scene_prompt(ep, {"image_prompt": "A lamp glows in the doorway."})
        self.assertIn("devotional", prompt)
        self.assertNotIn("Krishna", prompt)
        scene = dict(image_prompt="Two friends lift a box together, one wearing an orange scarf.",
                     characters=["MainDoodle", "CalmFriend"])
        prompt, _ = zf._scene_prompt_text({}, {}, scene)
        self.assertEqual(prompt.count("scarf"), 1)
        self.assertEqual(prompt.count("glasses"), 1)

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
