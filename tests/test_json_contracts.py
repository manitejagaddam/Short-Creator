"""Offline mocked regression tests for PR B JSON contracts (T2-T6)."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
import requests

from core import story_prompts, topics
from core.config import ChannelRegistry
from core.shared import ai_quota, llm_router
from core.shared.llm_router import LLMClient, LLMConfig, extract_json_payload
from core.story_review import StoryRevision
from tinygenius import llm_router as tg_llm_router
from tinygenius import long_episode, series_scripts
from script_creator.agents import image_reviewer


def _mock_resp(status_code=200, payload=None, text="", quota_ticket=None, quota_deferred=False):
    resp = requests.Response()
    resp.status_code = status_code
    if payload is not None:
        resp._content = json.dumps(payload).encode("utf-8")
    else:
        resp._content = text.encode("utf-8")
    if quota_ticket is not None:
        resp.quota_ticket = quota_ticket
    if quota_deferred:
        resp.quota_deferred = True
    return resp


def _valid_tiny_story(*, with_verse=False):
    lines = [
        ("నీళ్లన్నీ గ్లాసు లోపలే ఉన్నాయి కదా, మరి బయట ఈ చుక్కలు ఎక్కడి నుంచి వచ్చాయో తెలుసా మీకు?",
         "neellanni glaasu lopale unnaayi kadaa, mari bayata ee chukkalu ekkadi nunchi vachaayo telusa meeku?"),
        ("ఒక చిన్నారి తన చల్లటి నీళ్ల గ్లాసుని తిప్పి చూసింది.",
         "oka chinnaari tana challati neella glaasuni tippi choosindi."),
        ("గ్లాసుకి రంధ్రం ఉందేమోనని ఒక గుడ్డతో బయటంతా తుడిచింది.",
         "glaasuki randhram undemonani oka guddatho bayatantaa tudichindi."),
        ("కాసేపటికే మళ్లీ చిన్న చుక్కలు బయట మెరిశాయి.",
         "kaasepatike malli chinna chukkalu bayata merisaayi."),
        ("ఇంకొక గ్లాసులో మామూలు నీళ్లు పోసి పక్కన పెట్టింది.",
         "inkoka glaasulo maamoolu neellu posi pakkana pettindi."),
        ("రెండింటినీ తాకి చూస్తే చల్లటి గ్లాసు ఒక్కటే తడిగా ఉంది.",
         "rendintinee taaki chooste challati glaasu okkate tadigaa undi."),
        ("మన చుట్టూ ఉన్న గాలిలో నీటి ఆవిరి దాగి ఉంటుంది.",
         "mana chuttoo unna gaalilo neeti aaviri daagi untundi."),
        ("ఆ ఆవిరి చల్లటి గ్లాసుకి తగిలి ముత్యాల్లా మెరిసింది.",
         "aa aaviri challati glaasuki tagili mutyaallaa merisindi."),
    ]
    scenes = []
    for idx, (narr, sub) in enumerate(lines, 1):
        sc = {"narration": narr, "subtitle_tenglish": sub}
        if with_verse:
            sc["source_verse"] = idx
        scenes.append(sc)
    return {
        "title": "Glaasu Chukkalu",
        "scenes": scenes,
        "takeaway": "Cold surfaces turn invisible air vapour into droplets.",
        "guess_prompt": "Why did only the cold glass get wet outside?",
        "cheat_sheet": ["Air holds water vapour", "Cold glass cools it", "Drops form outside"],
    }


class JsonContractsTests(unittest.TestCase):
    def setUp(self):
        llm_router.reset_circuit_breakers()
        self.addCleanup(llm_router.reset_circuit_breakers)

    def test_t2_gemini_max_tokens_rejected_and_cascades_with_warning(self):
        client = LLMClient(
            LLMConfig(
                gemini_api_key="offline-gem-t2",
                gemini_model="gemini-3.5-flash-lite",
                gemini_cascade=("gemini-3.5-flash-lite", "gemini-3.6-flash"),
            )
        )
        truncated = _mock_resp(
            200,
            {
                "candidates": [{
                    "finishReason": "MAX_TOKENS",
                    "content": {"parts": [{"text": '{"scenes": [{"narration": "cut'}]},
                }]
            },
        )
        ok_next = _mock_resp(
            200,
            {
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": '{"scenes": [{"ok": true}]}'}]},
                }]
            },
        )
        buf = io.StringIO()
        with (
            patch.object(llm_router.ai_quota, "post", side_effect=[truncated, ok_next]) as post,
            redirect_stdout(buf),
        ):
            parsed, origin = client.generate_json("Return JSON", expect_type=dict, max_tokens=1800)
        self.assertEqual(parsed, {"scenes": [{"ok": True}]})
        self.assertEqual(origin, "gemini:gemini-3.6-flash")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(client.last_json_error(), "")
        out = buf.getvalue()
        self.assertNotIn("::warning::llm_json_fail", out)
        self.assertNotIn("cut", out)

        # When every cascade model hits MAX_TOKENS, return (None, 'none') with reason='truncated'
        buf2 = io.StringIO()
        with (
            patch.object(llm_router.ai_quota, "post", side_effect=[truncated, truncated]),
            redirect_stdout(buf2),
        ):
            parsed2, origin2 = client.generate_json("Return JSON", expect_type=dict, max_tokens=1800)
        self.assertIsNone(parsed2)
        self.assertEqual(origin2, "none")
        self.assertEqual(client.last_json_error(), "truncated")
        out2 = buf2.getvalue()
        self.assertEqual(out2.count("::warning::llm_json_fail"), 1)
        self.assertIn("::warning::llm_json_fail provider=gemini reason=truncated", out2)

    def test_t3_gemini_http_400_keeps_json_mode_for_next_model_and_refunds(self):
        client = LLMClient(
            LLMConfig(
                gemini_api_key="offline-gem-t3",
                gemini_model="gemini-3.5-flash-lite",
                gemini_cascade=("gemini-3.5-flash-lite", "gemini-3.6-flash"),
            )
        )
        bad_400_m1 = _mock_resp(400, text="unsupported mime", quota_ticket="ticket-m1-json")
        fail_500_m1 = _mock_resp(500, text="server err")
        ok_m2 = _mock_resp(
            200,
            {
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": '{"ok": 1}'}]},
                }]
            },
        )
        with (
            patch.object(llm_router.ai_quota, "post", side_effect=[bad_400_m1, fail_500_m1, ok_m2]) as post,
            patch.object(llm_router.ai_quota, "refund") as refund,
            redirect_stdout(io.StringIO()),
        ):
            parsed, origin = client.generate_json("Return JSON", expect_type=dict, max_tokens=1200)
        self.assertEqual(parsed, {"ok": 1})
        self.assertEqual(origin, "gemini:gemini-3.6-flash")
        self.assertEqual(post.call_count, 3)
        # Model 1 attempt 1 used JSON mode; attempt 2 stripped it; model 2 restored JSON mode.
        self.assertEqual(
            post.call_args_list[0].kwargs["json"]["generationConfig"].get("responseMimeType"),
            "application/json",
        )
        self.assertNotIn(
            "responseMimeType",
            post.call_args_list[1].kwargs["json"].get("generationConfig", {}),
        )
        self.assertEqual(
            post.call_args_list[2].kwargs["json"]["generationConfig"].get("responseMimeType"),
            "application/json",
        )
        refund.assert_called_once_with("ticket-m1-json")

    def test_t4_groq_response_format_400_fallback_refund_and_tpm_clamp(self):
        client = LLMClient(
            LLMConfig(
                groq_api_key="offline-groq-t4",
                gemini_api_key="offline-gem-t4",
                groq_min_interval_sec=0,
            )
        )
        bad_400 = _mock_resp(400, text="json_object unsupported", quota_ticket="ticket-groq-400")
        ok_groq = _mock_resp(
            200,
            {
                "choices": [{
                    "message": {"content": '{"scenes": []}'},
                    "finish_reason": "stop",
                }]
            },
        )
        with (
            patch.object(llm_router.ai_quota, "post", side_effect=[bad_400, ok_groq]) as post,
            patch.object(llm_router.ai_quota, "refund") as refund,
        ):
            parsed, origin = client.generate_json("Return JSON", expect_type=dict, max_tokens=1200)
        self.assertEqual(parsed, {"scenes": []})
        self.assertTrue(origin.startswith("groq:"))
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[0].kwargs["json"].get("response_format"), {"type": "json_object"})
        self.assertNotIn("response_format", post.call_args_list[1].kwargs["json"])
        refund.assert_called_once_with("ticket-groq-400")

        # Real ai_quota.post attaches resp.quota_ticket so refunds execute end-to-end.
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.dict(
                    os.environ,
                    AI_QUOTA_DB=str(Path(tmp) / "db"),
                    AI_QUOTA_STORE="sqlite",
                    AI_CHANNEL="tiny_genius",
                    AI_WORKLOAD="short",
                    AI_GEMINI_LIMITS="",
                    AI_GROQ_LIMITS="",
                ),
                patch.object(ai_quota, "tokens", return_value=7000),
                patch.object(ai_quota.requests, "post", return_value=_mock_resp(400, text="bad")) as req_post,
            ):
                resp = ai_quota.post(
                    llm_router.GROQ_API_URL,
                    json={"model": llm_router.DEFAULT_GROQ_MODEL, "messages": [], "max_tokens": 2000},
                )
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(req_post.call_args.kwargs["json"]["max_tokens"], 1000)
                self.assertIsInstance(getattr(resp, "quota_ticket", None), str)
                self.assertTrue(ai_quota.refund(resp.quota_ticket))
                remaining = ai_quota.transaction(lambda s: (s.get("events", []), False))
                self.assertEqual(remaining, [])

        # Large prompt input on Gemini clamps maxOutputTokens safely <= tpm - input_size;
        # tiny headroom skips calling Gemini and records quota_deferred.
        gem_client = LLMClient(LLMConfig(gemini_api_key="offline-gem-clamp"))
        gem_ok = _mock_resp(
            200,
            {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}]},
        )
        with (
            patch.object(llm_router.ai_quota, "tokens", return_value=6800),
            patch.object(llm_router.ai_quota, "post", return_value=gem_ok) as post,
        ):
            gem_client.generate_json("huge", expect_type=dict, max_tokens=8192)
            sent_max = post.call_args.kwargs["json"]["generationConfig"]["maxOutputTokens"]
            self.assertLessEqual(sent_max, 10000 - 6800)
            self.assertGreaterEqual(sent_max, 512)

        with (
            patch.object(llm_router.ai_quota, "tokens", return_value=9800),
            patch.object(llm_router.ai_quota, "post") as post,
            redirect_stdout(io.StringIO()),
        ):
            res, origin = gem_client.generate_json("too huge", expect_type=dict, max_tokens=2000)
        self.assertIsNone(res)
        self.assertEqual(origin, "none")
        self.assertEqual(gem_client.last_json_error(), "quota_deferred")
        post.assert_not_called()

    def test_t5_tiny_output_check_matches_validator_and_series_scripts_catches_story_revision(self):
        for prompt_text in (story_prompts.TINY_OUTPUT_CHECK, story_prompts.TINY_OUTPUT_CHECK_WITH_VERSE):
            self.assertIn("takeaway", prompt_text)
            self.assertIn("guess_prompt", prompt_text)
            self.assertIn("cheat_sheet", prompt_text)
            self.assertNotIn("Use only title and scenes", prompt_text)

        cfg = ChannelRegistry.load("tiny_genius")
        good_story = _valid_tiny_story()
        good_art = {
            "scenes": [
                {
                    "id": i,
                    "image_prompt": (
                        f"Medium view {i} of a girl holding a cold steel tumbler beside a cloth "
                        "on a sunlit wooden table with clean background."
                    ),
                }
                for i in range(1, 9)
            ]
        }
        client = Mock()
        client.generate_json.side_effect = [(good_story, "mock"), (good_art, "mock")]
        ep = topics.write_story(
            cfg,
            {"episode_id": 1},
            {"category": "science", "title": "Cold glass", "angle": "Droplets outside"},
            client,
        )
        self.assertEqual(client.generate_json.call_count, 2)
        self.assertEqual(ep["takeaway"], good_story["takeaway"])
        self.assertEqual(ep["guess_prompt"], good_story["guess_prompt"])
        self.assertEqual(ep["cheat_sheet"]["bullets"], good_story["cheat_sheet"])

        # StoryRevision pauses series_scripts cleanly with sanitized warning and no raw text leak.
        secret_msg = "RAW_LLM_SECRET_https://example.invalid/bad"
        buf = io.StringIO()
        with (
            patch.object(series_scripts, "load", return_value={}),
            patch(
                "tinygenius.story_library.upcoming",
                return_value=[{
                    "category": "devotional",
                    "title": "Test",
                    "angle": "A",
                    "chapter": {"index": 1, "arc": "sb10", "library": True},
                }],
            ),
            patch("core.topics.write_story", side_effect=StoryRevision(secret_msg)),
            redirect_stdout(buf),
        ):
            series_scripts.prepare_ahead(cfg, [], __import__("datetime").date(2026, 12, 26), Mock())
        out = buf.getvalue()
        self.assertIn("::warning::Paused script preparation (story_revision)", out)
        self.assertNotIn(secret_msg, out)
        self.assertNotIn("https://", out)

    def test_t6_empty_reject_extract_preference_image_reviewer_and_missing_claim(self):
        # generate_json_best rejects {} and [] by default, retries, and returns (None, 'none')
        fake_client = Mock()
        fake_client.generate_json.side_effect = [({}, "groq:m"), ([], "gemini:m")]
        with patch.object(tg_llm_router, "_get_client", return_value=fake_client):
            val, src = tg_llm_router.generate_json_best("hi", expect_type=(dict, list), retries=1)
        self.assertIsNone(val)
        self.assertEqual(src, "none")
        self.assertEqual(fake_client.generate_json.call_count, 2)

        # allow_empty=True preserves explicit opt-in
        fake_client.generate_json.side_effect = [({}, "groq:m")]
        with patch.object(tg_llm_router, "_get_client", return_value=fake_client):
            val_ok, src_ok = tg_llm_router.generate_json_best("hi", expect_type=dict, allow_empty=True, retries=0)
        self.assertEqual((val_ok, src_ok), ({}, "groq:m"))

        # extract_json_payload prefers sibling matching expect_type without diving inside a list
        self.assertEqual(
            extract_json_payload('Ref [1] then {"scenes": [1, 2]}', expect_type=dict),
            {"scenes": [1, 2]},
        )
        self.assertEqual(
            extract_json_payload('Here are items: [{"a": 1}]', expect_type=dict),
            [{"a": 1}],
        )
        self.assertEqual(
            extract_json_payload('Header {"meta": 1} Result: [{"b": 2}]', expect_type=list),
            [{"b": 2}],
        )

        # image_reviewer parses fenced JSON via extract_json_payload and enforces bool type
        cfg = Mock()
        cfg.get_llm_config.return_value = LLMConfig(gemini_api_key="offline-img-key")
        dummy_img = np.zeros((64, 64, 3), dtype=np.uint8)
        fenced_ok = _mock_resp(
            200,
            {
                "candidates": [{
                    "content": {"parts": [{"text": '```json\n{"correct": true, "fix": ""}\n```'}]}
                }]
            },
        )
        bad_bool = _mock_resp(
            200,
            {
                "candidates": [{
                    "content": {"parts": [{"text": '{"correct": 1, "fix": ""}'}]}
                }]
            },
        )
        with (
            patch.object(image_reviewer.cv2, "imread", return_value=dummy_img),
            patch.object(image_reviewer.ai_quota, "post", side_effect=[fenced_ok, bad_bool]),
        ):
            self.assertEqual(image_reviewer.inspect(cfg, "frame.png", "prompt"), {"correct": True, "fix": ""})
            self.assertIsNone(image_reviewer.inspect(cfg, "frame.png", "prompt"))

        # verify_facts counts missing_claim skips in retry defect without altering final regex format
        ddg_rows = [
            {"href": "https://nasa.gov/a", "title": "A", "body": "The Moon reflects sunlight toward Earth at night."},
            {"href": "https://esa.int/b", "title": "B", "body": "Orbiting satellites measure lunar surface temperatures."},
        ]
        ask = Mock(return_value={"facts": [
            {"source": 0, "quote": "The Moon reflects sunlight toward Earth at night.", "claim": ""},
            {"source": 1, "quote": "Orbiting satellites measure lunar surface temperatures."},
        ]})
        with (
            patch("tinygenius.long_episode.ddg_text", return_value=ddg_rows),
            self.assertRaisesRegex(
                ValueError,
                r"^Insufficient grounded facts \(sources=2, raw=2, bad_idx=0, mismatch=0, short=0, quotes=0, urls=0\)$",
            ),
        ):
            long_episode.verify_facts({"queries": ["moon facts"]}, ask)
        self.assertIn("missing_claim=2", ask.call_args_list[1].args[0])

        # generate_long_episode includes safe reason code from client.last_json_error()
        client = Mock()
        client.generate_json.side_effect = [(None, "none"), (None, "none")]
        client.last_json_error.return_value = "truncated"
        with self.assertRaisesRegex(
            ValueError,
            r"^Deep dive generation deferred: missing JSON \(outline:truncated\)$",
        ):
            long_episode.generate_long_episode(client, 10, [], [])

        # Unknown/raw error strings are never leaked into missing JSON exception
        client.generate_json.side_effect = [(None, "none"), (None, "none")]
        client.last_json_error.return_value = "secret_token=abc"
        with self.assertRaisesRegex(
            ValueError,
            r"^Deep dive generation deferred: missing JSON \(outline:empty\)$",
        ):
            long_episode.generate_long_episode(client, 10, [], [])


if __name__ == "__main__":
    unittest.main()
