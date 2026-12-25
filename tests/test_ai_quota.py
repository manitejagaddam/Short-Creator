"""Exercise quota boundaries without connecting to any provider or GitHub."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

from core.shared import ai_quota as q, quota_store as store
from core.shared.llm_router import LLMClient, LLMConfig

MODEL = "openai/gpt-oss-120b"
FLASH = "gemini-3.5-flash-lite"
URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    + FLASH
    + ":generateContent"
)
FLUX = "@cf/black-forest-labs/flux-2-klein-4b"


class Quotas(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(
            os.environ,
            AI_QUOTA_DB=str(self.root / "db"),
            AI_QUOTA_STORE="sqlite",
            AI_CHANNEL="tiny_genius",
            AI_WORKLOAD="short",
            AI_GEMINI_LIMITS="",
            AI_GROQ_LIMITS="",
        )
        env.start()
        self.addCleanup(env.stop)

    def rows(self):
        return q.transaction(lambda s: (s.get("events", []), False))

    def test_groq_budget_priority(self):
        now = time.time()
        state = {}

        def spend(n, work="short", channel="tiny_genius"):
            row = dict(
                at=now - 120,
                provider="groq",
                pool="groq",
                units=n,
                work=work,
                channel=channel,
                calls=1,
            )
            # Simulate many calls outside this minute with a single aggregate.
            result, _ = q.admit(state, row, q.Limits(200000, 100, 200000, 100), now)
            if result[0] == "ok":
                state["events"][-1]["at"] = now - 120
            return result[0] == "ok"

        self.assertTrue(spend(45000, "long"))
        self.assertFalse(spend(1, "long"))
        self.assertFalse(spend(1, "other"))
        self.assertTrue(spend(65000))
        self.assertTrue(spend(25000))
        self.assertFalse(spend(1))
        self.assertTrue(spend(65000, channel="zinker"))
        self.assertFalse(spend(1, channel="zinker"))

        state = {}
        self.assertTrue(spend(10000, "other"))
        self.assertFalse(spend(1, "other"))
        self.assertTrue(spend(35000, "long"))
        self.assertFalse(spend(1, "long"))

    def test_minute_and_rolling_day(self):
        now = time.time()
        row = dict(
            provider="groq",
            pool="groq",
            work="short",
            channel="zinker",
            units=4300,
            calls=1,
        )
        state = {}

        def attempt(t):
            return q.admit(state, row, q.limits("groq", MODEL), t)[0][0]

        self.assertEqual(attempt(now), "ok")
        self.assertEqual(attempt(now + 10), "minute")
        self.assertEqual(attempt(now + 61), "ok")
        self.assertEqual(attempt(now + 86401), "ok")
        self.assertEqual(len(state["events"]), 2)

    def test_groq_record_usage_and_fallback(self):
        client = LLMClient(
            LLMConfig(groq_api_key="offline-groq", gemini_api_key="offline-gemini")
        )
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            "choices": [{"message": {"content": "OK"}}],
            "usage": {
                "total_tokens": 175,
                "prompt_tokens": 100,
                "completion_tokens": 75,
            },
        }
        with (
            patch.object(q, "tokens", return_value=4000),
            patch.object(q.requests, "post", return_value=response) as post,
        ):
            self.assertEqual(client.call_groq("private", max_tokens=4000), "OK")
            self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], 4000)
            self.assertEqual(self.rows()[0]["units"], 175)
            self.assertFalse(self.rows()[0]["estimated"])
            self.assertNotIn("private", json.dumps(self.rows()))
            os.environ["AI_GROQ_LIMITS"] = '{"tpd":0}'
            response.json.return_value = {
                "candidates": [{"content": {"parts": [{"text": "{}"}]}}],
                "usageMetadata": {"promptTokenCount": 20, "totalTokenCount": 45},
            }
            _, origin = client.generate_json("test")
            self.assertTrue(origin.startswith("gemini:"), origin)
            self.assertEqual(post.call_count, 2)
            self.assertEqual(self.rows()[1]["units"], 45)

    def test_no_transport_if_store_broken_or_paid(self):
        with (
            patch.object(q, "transaction", side_effect=OSError),
            patch.object(q, "tokens", return_value=80),
            patch.object(q.requests, "post") as post,
        ):
            self.assertFalse(q.post(URL, json={}).ok)
            self.assertFalse(
                q.post(URL.replace(FLASH, "gemini-2.5-flash-image"), json={}).ok
            )
            post.assert_not_called()

    def test_timeout_retains_reservation(self):
        with (
            patch.object(q, "tokens", return_value=100),
            patch.object(q.requests, "post", side_effect=TimeoutError),
        ):
            with self.assertRaises(TimeoutError):
                q.post(URL, json={})
        self.assertEqual(self.rows()[0]["units"], 4196)
        self.assertTrue(self.rows()[0]["estimated"])

    def test_gemini_model_caps_and_tts(self):
        os.environ["AI_GEMINI_LIMITS"] = json.dumps({FLASH: dict(rpd=2, tpm=40000)})
        self.assertTrue(q.reserve("gemini", FLASH, 200))
        self.assertTrue(q.reserve("gemini", FLASH, 200))
        self.assertFalse(q.reserve("gemini", FLASH, 200))
        with patch.object(q, "tokens", return_value=300):
            ticket = q.gemini_ticket("interactions", dict(model="gemini-3.8-flash-tts"))
        self.assertTrue(ticket)
        q.settle(
            ticket, {"usage": {"total_input_tokens": 40, "total_output_tokens": 270}}
        )
        self.assertEqual(self.rows()[-1]["units"], 310)

    def test_resets_and_cooldown(self):
        now = datetime.fromisoformat("2026-12-17T07:59:50+00:00").timestamp()
        self.assertFalse(q.active(dict(provider="gemini", at=now), now + 20))
        self.assertTrue(q.active(dict(provider="cloudflare", at=now), now + 20))
        self.assertFalse(q.active(dict(provider="cloudflare", at=now), now + 17 * 3600))
        ticket = q.reserve("gemini", FLASH, 100)
        q.settle(ticket, {}, 429)
        self.assertFalse(q.reserve("gemini", FLASH, 100))

    def test_cloudflare_accounts_and_concurrency(self):
        with ThreadPoolExecutor(8) as pool:
            results = list(
                pool.map(lambda _: q.image("shared", FLUX, 768, 1344), range(54))
            )
        self.assertEqual(sum(bool(x) for x in results), 50)
        os.environ["AI_CHANNEL"] = "zinker"
        self.assertFalse(q.image("shared", FLUX, 768, 1344))
        self.assertTrue(q.image("separate", FLUX, 768, 1344))
        self.assertNotIn("shared", json.dumps(self.rows()))

    def test_rollout_day_prior_neurons_expire_at_utc_midnight(self):
        now = datetime.fromisoformat("2026-12-17T23:59:50+00:00").timestamp()
        state = {"opening": {"utc_day": "2026-12-17", "neurons": 9900}}
        row = dict(
            provider="cloudflare",
            pool="cloudflare:a",
            model=FLUX,
            channel="zinker",
            work="short",
            units=200,
            calls=1,
        )
        self.assertFalse(q.admit(state, row, q.limits("cloudflare", FLUX), now)[1])
        self.assertTrue(q.admit(state, row, q.limits("cloudflare", FLUX), now + 15)[1])

    def test_long_deferred_until_shorts_rendered(self):
        @q.workload("long")
        def generate():
            return q.image("test", FLUX, 1344, 768)

        with patch.object(q, "shorts_ready", return_value=False):
            self.assertFalse(generate())
            self.assertTrue(q.image("test", FLUX, 768, 1344))
        with patch.object(q, "shorts_ready", return_value=True):
            self.assertTrue(generate())
        self.assertEqual([r["work"] for r in self.rows()], ["short", "long"])

    def test_remote_writers_reconcile(self):
        remote = self.root / "remote.git"

        def git(*args):
            subprocess.run(
                ["git", *args], env=os.environ.copy(), check=True, capture_output=True
            )

        git("init", "--bare", str(remote))
        roots = [self.root / "a", self.root / "b"]
        for root in roots:
            git("clone", str(remote), str(root))

        def write(root):
            def add(state):
                state.setdefault("events", []).append(root.name)
                return True, True

            return store._remote(root, add)

        with ThreadPoolExecutor(2) as pool:
            self.assertTrue(all(pool.map(write, roots)))
        state = store._remote(roots[0], lambda s: (s, False))
        self.assertEqual(sorted(state["events"]), ["a", "b"])
        self.assertFalse((roots[0] / "usage.json").exists())
        with (
            patch.object(store, "ROOT", roots[0]),
            patch.dict(os.environ, AI_QUOTA_STORE="github"),
        ):
            store.transaction(lambda s: (s.update(events=[]), True))
            ticket = q.reserve("groq", MODEL, 5000)
            self.assertTrue(ticket)
            q.settle(ticket, {"usage": {"prompt_tokens": 390, "completion_tokens": 90}})
        stored = store._remote(roots[1], lambda s: (s, False))
        self.assertEqual(stored["events"][0]["units"], 480)

    def test_seven_primary_slots_exclude_backlog_and_duplicates(self):
        from core.ci.dispatch import defer_long_prep

        now = time.time()
        day = datetime.fromtimestamp(now, q.ZoneInfo("Asia/Kolkata")).date().isoformat()

        def save(path, slots):
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(
                    {
                        "episodes": [
                            dict(scheduled_date=day, slot=slot, status="generated")
                            for slot in slots
                        ]
                    }
                )
            )

        tg = ["slot_1_0730", "slot_1_0730", "slot_2_1030", "slot_4_1630"]
        save("tinygenius/data/episodes_status.json", tg)
        save(
            "zinker/data/stickman_episodes.json",
            ["morning_0900", "afternoon_1430", "evening_2000"],
        )
        with patch.object(store, "ROOT", self.root):
            self.assertTrue(defer_long_prep(["--long-step", "--live"]))
            target = self.root / "tinygenius/data/episodes_status.json"
            receipts = [
                dict(
                    status="uploaded",
                    youtube_url=f"https://youtu.be/{i}",
                    last_uploaded_at=day + "T16:00:00+05:30",
                )
                for i in range(4)
            ]
            target.write_text(json.dumps(dict(episodes=receipts[:2] + [receipts[0]])))
            self.assertTrue(defer_long_prep(["--long-step", "--live"]))
            target.write_text(json.dumps(dict(episodes=receipts)))
            self.assertFalse(defer_long_prep(["--long-step", "--live"]))
            self.assertFalse(defer_long_prep(["--long-step", "--dry-run"]))
            self.assertFalse(defer_long_prep(["--long-publish", "--live"]))
            save("tinygenius/data/episodes_status.json", tg + ["slot_2_1230","slot_5_1900"])
            self.assertFalse(defer_long_prep(["--long-prep", "--live"]))

    def test_long_script_retries_minute_limit_but_never_daily_exhaustion(self):
        with patch.object(q, "transaction", side_effect=[("minute", 5), ("daily units", 0)]) as tx, \
                patch.object(q.time, "sleep") as sleep, patch.dict(os.environ, AI_WORKLOAD="long_script"):
            self.assertIsNone(q.reserve("groq", MODEL, 500))
            sleep.assert_called_once_with(5)
            self.assertEqual(tx.call_count, 2)

    def test_midnight_grace_expires_at_cloudflare_reset(self):
        def ready(stamp):
            return q.shorts_ready(datetime.fromisoformat("2026-12-18T" + stamp + "+05:30").timestamp())

        with patch.object(q, "_shorts_ready_on", side_effect=lambda day: day == "2026-12-17"):
            self.assertTrue(ready("00:00"))
            self.assertTrue(ready("02:19"))
            self.assertTrue(ready("05:29:59"))
            self.assertFalse(ready("05:30"))
            self.assertFalse(ready("21:30"))
        with patch.object(q, "_shorts_ready_on", return_value=False):
            self.assertFalse(ready("02:19"))

    def test_retry_and_cloudflare_transport(self):
        from core.shared import cloudflare_flux
        from PIL import Image

        ref = self.root / "reference.png"
        Image.new("RGB", (1080, 1920)).save(ref)
        response = Mock(status_code=200, headers={}, content=b"a" * 8192)
        with patch.object(q.requests, "post", return_value=response) as send:
            self.assertTrue(
                cloudflare_flux.call_cloudflare_flux_image(
                    account_id="one",
                    api_token="offline",
                    prompt="test",
                    ref_image_path=ref,
                    model=FLUX,
                )
            )
            self.assertEqual(self.rows()[0]["units"], 221)
            with (
                patch.object(q, "shorts_ready", return_value=False),
                patch.dict(os.environ, AI_WORKLOAD="long"),
            ):
                self.assertIsNone(
                    cloudflare_flux.call_cloudflare_flux_image(
                        account_id="one", api_token="offline", prompt="test", model=FLUX
                    )
                )
            send.assert_called_once()

    def test_separate_groq_and_gemini_keys_do_not_share_pools(self):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            "choices": [{"message": {"content": "{}"}}],
            "usage": {"total_tokens": 500, "prompt_tokens": 300, "completion_tokens": 200},
        }
        with (
            patch.object(q, "tokens", return_value=500),
            patch.object(q.requests, "post", return_value=response),
            patch.dict(os.environ, AI_GROQ_LIMITS='{"rpd":1,"tpd":200000}', AI_CHANNEL="tiny_genius"),
        ):
            self.assertTrue(
                q.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": "Bearer tg-groq-key"},
                    json={"model": MODEL, "max_tokens": 600, "messages": []},
                ).ok
            )
            # Same key hits rpd=1 immediately.
            self.assertFalse(
                q.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": "Bearer tg-groq-key"},
                    json={"model": MODEL, "max_tokens": 600, "messages": []},
                ).ok
            )
            # Separate Zinker key gets its own independent hashed pool.
            with patch.dict(os.environ, AI_CHANNEL="zinker"):
                self.assertTrue(
                    q.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": "Bearer zk-groq-key"},
                        json={"model": MODEL, "max_tokens": 600, "messages": []},
                    ).ok
                )
        pools = {r["pool"] for r in self.rows()}
        self.assertEqual(len(pools), 2)
        self.assertNotIn("tg-groq-key", json.dumps(self.rows()))
        self.assertNotIn("zk-groq-key", json.dumps(self.rows()))

        # Separate Gemini keys also isolate pools per model + key hash.
        with (
            patch.dict(os.environ, AI_GEMINI_LIMITS=json.dumps({FLASH: dict(rpd=1, tpm=40000)}), AI_CHANNEL="tiny_genius"),
            patch.object(q, "tokens", return_value=200),
        ):
            self.assertTrue(q.gemini_ticket(URL, {}, account="tg-gem-key"))
            self.assertFalse(q.gemini_ticket(URL, {}, account="tg-gem-key"))
            with patch.dict(os.environ, AI_CHANNEL="zinker"):
                self.assertTrue(q.gemini_ticket(URL, {}, account="zk-gem-key"))

        # Dedicated single-channel keyed pool lets Shorts spend 100% (no 40% holdback for other channel).
        now = time.time()
        dedicated_row = dict(provider="groq", pool="groq:onlytg", work="short", channel="tiny_genius", units=190000, calls=1)
        self.assertTrue(q.admit({}, dedicated_row, q.Limits(200000, 100, 200000, 100), now)[0][0] == "ok")
