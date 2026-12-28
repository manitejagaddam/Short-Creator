"""Offline unit tests for PR C: web_search telemetry, source gate, resumable checkpoints, and private_run."""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.ci import private_run
from core.shared import web_search as ws
from core.shared.cloudflare_ledger import CloudflareNeuronLedger
from core.shared.quota_ledger import YouTubeQuotaLedger
from tinygenius import long_episode as tg_le
from tinygenius import long_runner as tg_lr
from zinker import long_runner as zk_lr


def _make_tg_act_story(act: int, *, word_mult: int = 4) -> dict:
    scenes = []
    for j in range(8):
        count = 2 if (act == 1 and j == 0) else word_mult
        scenes.append({
            "title": f"Moon beat {j + 1}",
            "narration": ("మన చందమామ ఎలా వెలుగు ఇస్తుంది " * count).strip() + "?",
            "subtitle_tenglish": ("mana moon ela velugu istundi " * count).strip() + "?",
        })
    out = {"scenes": scenes}
    if act == 2:
        out["quiz"] = "How does the moon glow?"
    if act == 3:
        out["cheat_sheet"] = ["Sunlight", "Moonlight"]
    return out


def _make_tg_act_visuals(act: int) -> dict:
    return {
        "scenes": [
            {
                "id": j + 1,
                "image_query": "moon from earth",
                "visual_prompt": f"Wide view of the moon above Earth during act {act} beat {j + 1}",
            }
            for j in range(8)
        ]
    }


def _moon_rows() -> list[dict]:
    quotes = [
        "The moon reflects light from the sun.",
        "Moonlight is reflected sunlight.",
        "The Moon goes around Earth.",
        "The Moon is Earth's natural satellite.",
    ]
    return [
        {"title": f"Moon {i}", "body": q, "href": f"https://source{i}.example/moon"}
        for i, q in enumerate(quotes)
    ]


def _moon_facts() -> dict:
    rows = _moon_rows()
    return {
        "facts": [
            {"source": i, "claim": r["body"], "quote": r["body"]}
            for i, r in enumerate(rows)
        ]
    }


def _moon_outline() -> dict:
    return {
        "title": "Chandamama enduku merustundi?",
        "chapters": ["Moon", "Light", "Quiz"],
        "queries": ["Moon sunlight reflection", "Earth natural satellite"],
    }


class TestWebSearchTelemetryT8(unittest.TestCase):
    def test_html_status_classifications_and_no_secret_leak(self):
        # HTTP 202 must be http_challenge (NOT resp.ok silent empty)
        resp_202 = Mock(status_code=202, ok=True, text="<html>challenge token=SECRET123</html>", headers={"X-Tok": "HDR"})
        with patch("requests.post", return_value=resp_202):
            rows = ws._via_html("moon", region="in-en", timelimit=None, max_results=6, safesearch="on")
        meta = ws.get_last_search_meta()
        self.assertEqual(rows, [])
        self.assertEqual(meta["backend"], "html")
        self.assertEqual(meta["status"], "http_challenge")
        self.assertEqual(meta["raw"], 0)
        self.assertIsInstance(meta["elapsed_ms"], int)
        self.assertNotIn("SECRET123", json.dumps(meta))
        self.assertNotIn("HDR", json.dumps(meta))

        # HTTP 200 anomaly/challenge HTML without results -> http_challenge
        resp_anom = Mock(status_code=200, ok=True, text='<div class="anomaly-modal">https://secret.example/x</div>')
        with patch("requests.post", return_value=resp_anom):
            rows = ws._via_html("moon", region="in-en", timelimit=None, max_results=6, safesearch="on")
        self.assertEqual(rows, [])
        self.assertEqual(ws.get_last_search_meta()["status"], "http_challenge")
        self.assertNotIn("secret.example", json.dumps(ws.get_last_search_meta()))

        # HTTP 200 empty -> ok_empty
        resp_empty = Mock(status_code=200, ok=True, text="<html><body>No results</body></html>")
        with patch("requests.post", return_value=resp_empty):
            rows = ws._via_html("moon", region="in-en", timelimit=None, max_results=6, safesearch="on")
        self.assertEqual(rows, [])
        self.assertEqual(ws.get_last_search_meta()["status"], "ok_empty")

        # HTTP 200 with result -> ok_rows
        html_ok = (
            '<a class="result__a" href="https://nasa.gov/moon">Moon</a>'
            '<a class="result__snippet">The Moon orbits Earth every month.</a>'
        )
        resp_ok = Mock(status_code=200, ok=True, text=html_ok)
        with patch("requests.post", return_value=resp_ok):
            rows = ws._via_html("moon", region="in-en", timelimit=None, max_results=6, safesearch="on")
        self.assertEqual(len(rows), 1)
        self.assertEqual(ws.get_last_search_meta()["status"], "ok_rows")
        self.assertEqual(ws.get_last_search_meta()["raw"], 1)
        self.assertNotIn("nasa.gov", json.dumps(ws.get_last_search_meta()))

        # HTTP 500 -> http_error
        resp_500 = Mock(status_code=500, ok=False, text="error")
        with patch("requests.post", return_value=resp_500):
            ws._via_html("moon", region="in-en", timelimit=None, max_results=6, safesearch="on")
        self.assertEqual(ws.get_last_search_meta()["status"], "http_error")

        # Timeout -> timeout
        import requests

        with patch("requests.post", side_effect=requests.Timeout("https://secret.invalid timed out")):
            ws._via_html("moon", region="in-en", timelimit=None, max_results=6, safesearch="on")
        meta_t = ws.get_last_search_meta()
        self.assertEqual(meta_t["status"], "timeout")
        self.assertNotIn("secret.invalid", json.dumps(meta_t))

        # Generic exception -> exception
        with patch("requests.post", side_effect=RuntimeError("boom api_key=SECRET")):
            ws._via_html("moon", region="in-en", timelimit=None, max_results=6, safesearch="on")
        meta_e = ws.get_last_search_meta()
        self.assertEqual(meta_e["status"], "exception")
        self.assertNotIn("SECRET", json.dumps(meta_e))

    def test_ddg_text_falls_through_when_library_has_zero_usable_rows(self):
        unusable = [{"title": "Bad", "body": "", "href": "http://insecure.example/x"}]
        usable = [{"title": "Good", "body": "Sunlight illuminates the moon cleanly.", "href": "https://nasa.gov/moon"}]

        def lib_side_effect(*args, **kwargs):
            ws._set_last_search_meta(ws._make_search_meta("library", "ok_rows", 1, 5))
            return unusable

        def html_side_effect(*args, **kwargs):
            ws._set_last_search_meta(ws._make_search_meta("html", "ok_rows", 1, 12))
            return usable

        with patch.object(ws, "_via_library", side_effect=lib_side_effect) as lib_mock, \
             patch.object(ws, "_via_html", side_effect=html_side_effect) as html_mock:
            rows, meta = ws.ddg_text_with_meta(
                "moon",
                timelimit=None,
                accept_fn=lambda r: r["href"].startswith("https://") and bool(r["body"]),
            )
        self.assertEqual(lib_mock.call_count, 1)
        self.assertEqual(html_mock.call_count, 1)
        self.assertEqual(rows, usable)
        self.assertEqual(meta["backend"], "html")
        self.assertEqual(meta["status"], "ok_rows")

        # Library exception + HTML HTTP 202 challenge preserves http_challenge
        def html_challenge(*args, **kwargs):
            ws._set_last_search_meta(ws._make_search_meta("html", "http_challenge", 0, 9))
            return []

        with patch.object(ws, "_via_library", side_effect=RuntimeError("down")), \
             patch.object(ws, "_via_html", side_effect=html_challenge):
            rows_c, meta_c = ws.ddg_text_with_meta("moon", timelimit=None)
        self.assertEqual(rows_c, [])
        self.assertEqual(meta_c["status"], "http_challenge")

        # ddgs library import mocked for ok_empty + timeout check
        fake_mod = types.ModuleType("ddgs")

        class _FakeDDGS:
            def __init__(self, timeout=12):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def text(self, *args, **kwargs):
                return []

        fake_mod.DDGS = _FakeDDGS
        with patch.dict(sys.modules, {"ddgs": fake_mod}):
            self.assertEqual(ws._via_library("q", region="in-en", timelimit=None, max_results=3, safesearch="on"), [])
        self.assertEqual(ws.get_last_search_meta()["status"], "ok_empty")


class TestSourceGateT8T9(unittest.TestCase):
    def test_etld_plus_one_and_syndicated_deduplication(self):
        self.assertEqual(tg_le._normalize_host("https://kids.britannica.com/a"), "britannica.com")
        self.assertEqual(tg_le._normalize_host("https://www.britannica.com/b"), "britannica.com")
        self.assertEqual(tg_le._normalize_host("https://en.m.wikipedia.org/wiki/Moon"), "wikipedia.org")
        self.assertEqual(tg_le._normalize_host("https://simple.wikipedia.org/wiki/Moon"), "wikipedia.org")
        self.assertEqual(tg_le._normalize_host("https://a.example.co.in/p"), "example.co.in")
        self.assertEqual(tg_le._normalize_host("https://b.example.co.in/q"), "example.co.in")
        self.assertEqual(tg_le._normalize_host("https://www.isro.gov.in/m"), "isro.gov.in")
        self.assertEqual(tg_le._normalize_host("https://epathshala.nic.in/m"), "epathshala.nic.in")
        self.assertEqual(tg_le._normalize_host("https://www.ox.ac.uk/x"), "ox.ac.uk")
        self.assertEqual(tg_le._normalize_host("https://www.cam.ac.uk/y"), "cam.ac.uk")

        # Sibling subdomains count as 1 source -> fails >=2 gate with sanitized counters
        sibling_rows = [
            {"title": "Brit 1", "body": "The moon shines with reflected sunlight from Earth.", "href": "https://kids.britannica.com/moon"},
            {"title": "Brit 2", "body": "Earth has one large natural satellite called the Moon.", "href": "https://www.britannica.com/moon"},
            {"title": "Bad", "body": "Insecure snippet here.", "href": "http://nasa.gov/moon"},
            {"title": "Empty", "body": "", "href": "https://example.org/empty"},
        ]

        def fake_ddg(*args, **kwargs):
            ws._set_last_search_meta(ws._make_search_meta("html", "http_challenge", 4, 15))
            return sibling_rows

        with patch("tinygenius.long_episode.ddg_text", side_effect=fake_ddg):
            with self.assertRaises(ValueError) as ctx:
                tg_le.verify_facts(
                    {"queries": ["Moon sunlight", "moon sunlight!", "Earth satellite"]},
                    Mock(),
                    category="science",
                )
        msg = str(ctx.exception)
        self.assertEqual(
            msg,
            "Not enough independent sources for deep dive "
            "(ref_ok=0, queries_total=3, queries_dedup=2, raw=8, drop_non_https=2, "
            "drop_no_body=2, drop_dup_host=3, drop_syndicated=0, drop_unsafe=0, "
            "accepted=1, hosts=1, search_status=http_challenge)",
        )
        self.assertNotIn("https://", msg)
        self.assertNotIn("britannica", msg)

        # Syndicated body across two distinct domains counts as 1 source -> drop_syndicated=1
        shared_body = (
            "The Moon is Earth's only natural satellite and orbits our planet roughly every "
            "twenty seven days while reflecting bright sunlight back toward night skies."
        )
        syndicated_rows = [
            {"title": "Src A", "body": shared_body, "href": "https://nasa.gov/moon"},
            {"title": "Src B", "body": shared_body, "href": "https://isro.gov.in/moon"},
        ]
        with patch("tinygenius.long_episode.ddg_text", return_value=syndicated_rows):
            with self.assertRaises(ValueError) as ctx2:
                tg_le.verify_facts({"queries": ["Moon orbit"]}, Mock(), category="science")
        self.assertIn("drop_syndicated=1", str(ctx2.exception))
        self.assertIn("accepted=1, hosts=1", str(ctx2.exception))

        # Educational query safety allows "Kurukshetra War" in verify_facts (while is_unsafe_headline stays strict)
        self.assertTrue(ws.is_unsafe_headline("Kurukshetra War"))
        with patch("tinygenius.long_episode.ddg_text", return_value=[]):
            with self.assertRaisesRegex(ValueError, "Not enough independent sources"):
                tg_le.verify_facts({"queries": ["Kurukshetra War history"]}, Mock(), category="devotional")

    def test_outline_rejects_duplicate_and_single_queries(self):
        client = Mock()
        bad_outlines = [
            {"title": "Moon Q1?", "chapters": ["A", "B", "C"], "queries": ["Moon"]},
            {"title": "Moon Q2?", "chapters": ["A", "B", "C"], "queries": ["Moon facts", "moon-facts!"]},
            {"title": "Moon Q3?", "chapters": ["A", "B", "C"], "queries": ["చందమామ", "Moon facts"]},
        ]
        client.generate_json.side_effect = [(o, "offline") for o in bad_outlines]
        with self.assertRaisesRegex(ValueError, "No unique outline"):
            tg_le.generate_long_episode(client, 1, [], [])

    def test_educational_safe_phrases_anchored_and_strict(self):
        safe = (
            "The Ramayana War is told in epic verses.",
            "The temple is held sacred by pilgrims.",
            "An annual festival is held in the valley.",
            "Ministers visited the royal court in old tales.",
            "A row of lamps brightened the courtyard.",
            "Agni is described as the god of fire.",
        )
        for sample in safe:
            with self.subTest(safe=sample):
                self.assertTrue(ws.is_unsafe_headline(sample))
                self.assertFalse(ws.is_unsafe_educational_text(sample, devotional=True))

        blocked = (
            "Suspect held by police near market.",
            "Supreme court blocks protest march.",
            "Minister faces row over scandal.",
            "Communal riot erupts during festival.",
            "Forest fire damages nearby village.",
            "His sudden death shocked fans.",
        )
        for sample in blocked:
            with self.subTest(blocked=sample):
                self.assertTrue(ws.is_unsafe_educational_text(sample, devotional=True))
                self.assertTrue(ws.is_unsafe_educational_text(sample, devotional=False))


class TestResumableCheckpointsT7(unittest.TestCase):
    def test_tg_resumes_at_act_1_act_3_and_audit_without_rerunning_ddg_or_verify(self):
        now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
        saved_drafts = []

        # 1) Fail at act_1_story after outline + verify_facts succeed
        client1 = Mock()
        client1.last_json_error.return_value = "truncated"
        client1.generate_json.side_effect = [
            (_moon_outline(), "offline"),
            (_moon_facts(), "offline"),
            (None, "none"),
            (None, "none"),
        ]
        with patch("tinygenius.long_episode.ddg_text", return_value=_moon_rows()) as ddg_mock:
            with self.assertRaises(tg_le.LongDraftDeferred) as ctx:
                tg_le.generate_long_episode(
                    client1,
                    7,
                    [],
                    [],
                    on_checkpoint=lambda d: saved_drafts.append(d),
                    now=now,
                )
        self.assertEqual(ddg_mock.call_count, 2)
        self.assertTrue(ctx.exception.has_verified_facts)
        self.assertIn("missing JSON (act_1_story:truncated)", str(ctx.exception))
        draft1 = saved_drafts[-1]
        self.assertEqual(draft1["status"], "drafting")
        self.assertEqual(len(draft1["facts"]), 4)
        self.assertEqual(draft1["acts"], {})

        # 2) Resume from draft1: completes act 1 & 2, fails at act 3 -> ZERO DDG / verify_facts calls
        client2 = Mock()
        client2.last_json_error.return_value = "parse_failed"
        client2.generate_json.side_effect = [
            (_make_tg_act_story(1), "offline"),
            (_make_tg_act_visuals(1), "offline"),
            (_make_tg_act_story(2), "offline"),
            (_make_tg_act_visuals(2), "offline"),
            (None, "none"),
            (None, "none"),
        ]
        with patch("tinygenius.long_episode.ddg_text") as ddg_resume:
            with self.assertRaises(tg_le.LongDraftDeferred) as ctx2:
                tg_le.generate_long_episode(
                    client2,
                    7,
                    [],
                    [],
                    draft=draft1,
                    on_checkpoint=lambda d: saved_drafts.append(d),
                    now=now + dt.timedelta(minutes=10),
                )
        ddg_resume.assert_not_called()
        draft2 = saved_drafts[-1]
        self.assertEqual(set(draft2["acts"].keys()), {"1", "2"})
        self.assertIn("missing JSON (act_3_story:parse_failed)", str(ctx2.exception))

        # 3) Resume from draft2: completes act 3, audit=False MUST block script_ready
        client3 = Mock()
        client3.generate_json.side_effect = [
            (_make_tg_act_story(3), "offline"),
            (_make_tg_act_visuals(3), "offline"),
            ({"verified": False}, "offline"),
        ]
        with patch("tinygenius.long_episode.ddg_text") as ddg_audit:
            with self.assertRaises(tg_le.LongDraftDeferred) as ctx3:
                tg_le.generate_long_episode(
                    client3,
                    7,
                    [],
                    [],
                    draft=draft2,
                    on_checkpoint=lambda d: saved_drafts.append(d),
                    now=now + dt.timedelta(minutes=20),
                )
        ddg_audit.assert_not_called()
        draft3 = saved_drafts[-1]
        self.assertEqual(set(draft3["acts"].keys()), {"1", "2", "3"})
        self.assertEqual(str(ctx3.exception), "Fact review failed")

        # 4) Resume from draft3: runs ONLY audit=True -> promotes to script_ready cleanly
        client4 = Mock()
        client4.generate_json.side_effect = [({"verified": True}, "offline")]
        with patch("tinygenius.long_episode.ddg_text") as ddg_final:
            ep = tg_le.generate_long_episode(
                client4,
                7,
                [],
                [],
                draft=draft3,
                now=now + dt.timedelta(minutes=30),
            )
        ddg_final.assert_not_called()
        self.assertEqual(client4.generate_json.call_count, 1)
        self.assertEqual(ep["status"], "script_ready")
        self.assertNotIn("acts", ep)
        self.assertNotIn("draft_created_at", ep)
        self.assertEqual(len(ep["story_override"]["scenes"]), 24)

        # 5) Expired draft (>48h TTL) is discarded and regenerates from scratch
        expired = {**draft3, "draft_created_at": (now - dt.timedelta(hours=49)).isoformat()}
        client5 = Mock()
        client5.generate_json.side_effect = [
            (_moon_outline(), "offline"),
            (_moon_facts(), "offline"),
            (_make_tg_act_story(1), "offline"),
            (_make_tg_act_visuals(1), "offline"),
            (_make_tg_act_story(2), "offline"),
            (_make_tg_act_visuals(2), "offline"),
            (_make_tg_act_story(3), "offline"),
            (_make_tg_act_visuals(3), "offline"),
            ({"verified": True}, "offline"),
        ]
        with patch("tinygenius.long_episode.ddg_text", return_value=_moon_rows()) as ddg_exp:
            ep_exp = tg_le.generate_long_episode(client5, 8, [], [], draft=expired, now=now)
        self.assertEqual(ddg_exp.call_count, 2)
        self.assertEqual(ep_exp["status"], "script_ready")

    def test_tg_long_runner_cooldown_rotation_retry_cap_and_protected_statuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            data_path.write_text('{"episodes":[]}', encoding="utf-8")
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            ledger = CloudflareNeuronLedger(folder / "cf.json", neurons_per_image=200, now_fn=lambda: now)
            store = Mock()
            store.can_write.return_value = True
            runner = SimpleNamespace(
                now=lambda: now,
                load_episodes=lambda **kw: {"episodes": []},
                _uploads_done_today=lambda _: 0,
                _yt_upload_need_units=lambda: 1605,
                quota=YouTubeQuotaLedger(folder / "yt.json", now_fn=lambda: now),
                plugin=SimpleNamespace(get_cloudflare_ledger=lambda: ledger),
                store=store,
                redact=lambda s: s,
                cfg=SimpleNamespace(
                    extra={"long_max_images_per_day": 8},
                    paths=SimpleNamespace(data_dir=folder, output_dir=folder / "out"),
                    get_llm_config=lambda: object(),
                ),
            )

            # First deferral (no verified facts) records sanitized cooldown record
            with patch(
                "tinygenius.long_runner.generate_long_episode",
                side_effect=tg_le.LongDraftDeferred(
                    "Not enough independent sources for deep dive",
                    draft=None,
                    reason_code="not_enough_sources",
                    has_verified_facts=False,
                    topic_title="Blocked Moon Topic",
                ),
            ):
                with self.assertRaisesRegex(ValueError, "Not enough independent sources"):
                    tg_lr.run_long_step(runner, dry_run=False, mode="script")

            state = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertEqual(len(state["deferred_topics"]), 1)
            rec = state["deferred_topics"][0]
            self.assertEqual(rec["topic_key"], "blocked moon topic")
            self.assertEqual(rec["target_date"], "2026-12-26")
            self.assertEqual(rec["reason_code"], "not_enough_sources")
            self.assertEqual(rec["attempts"], 1)

            # Second run forwards active same-day cooled-down topic keys and persists verified draft
            verified_draft = {
                "episode_id": 1,
                "status": "drafting",
                "title": "Moon?",
                "topic_reference": {"title": "Moon"},
                "outline": _moon_outline(),
                "facts": _moon_facts()["facts"],
                "acts": {},
                "draft_created_at": now.isoformat(),
            }
            seen_kwargs = {}

            def defer_with_draft(*args, **kwargs):
                seen_kwargs.update(kwargs)
                raise tg_le.LongDraftDeferred(
                    "Deep dive generation deferred: missing JSON (act_1_story:truncated)",
                    draft=verified_draft,
                    reason_code="missing_json_act_1_story:truncated",
                    has_verified_facts=True,
                )

            with patch("tinygenius.long_runner.generate_long_episode", side_effect=defer_with_draft):
                with self.assertRaisesRegex(ValueError, "act_1_story:truncated"):
                    tg_lr.run_long_step(runner, dry_run=False, mode="script")

            self.assertEqual(seen_kwargs.get("excluded_topic_keys"), ["blocked moon topic"])

            state = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertEqual(state["episodes"][0]["status"], "drafting")
            self.assertEqual(state["episodes"][0]["draft_attempts"], 1)

            # Reach daily retry cap cleanly without calling generate_long_episode again
            state["episodes"][0]["draft_attempts"] = 3
            data_path.write_text(json.dumps(state), encoding="utf-8")
            with patch("tinygenius.long_runner.generate_long_episode") as gen_mock:
                res = tg_lr.run_long_step(runner, dry_run=False, mode="script")
            self.assertEqual(res["deferred"], "draft_daily_retry_cap")
            gen_mock.assert_not_called()

            # Protected statuses are never overwritten
            for protected in ("uploaded", "scheduled", "generated"):
                data_path.write_text(
                    json.dumps({"episodes": [{"episode_id": 9, "status": protected, "title": "Keep"}]}),
                    encoding="utf-8",
                )
                out = tg_lr.run_long_step(runner, ep_id=9, dry_run=False, mode="script")
                self.assertEqual(out["status"], protected)

            # Only a fresh, unverified topic can rotate, once per invocation.
            data_path.write_text('{"episodes":[]}', encoding="utf-8")
            def missing_sources(title):
                return tg_le.LongDraftDeferred(
                    "Not enough independent sources", draft=None, has_verified_facts=False,
                    reason_code="not_enough_sources", topic_title=title,
                )
            with patch.dict("os.environ", {"LONG_RESEARCH_FALLBACK": "1"}), patch(
                "tinygenius.long_runner.generate_long_episode",
                side_effect=[missing_sources("Moon tides"), missing_sources("Mars orbit")],
            ) as generate:
                with self.assertRaisesRegex(ValueError, "Not enough independent sources"):
                    tg_lr.run_long_step(runner, dry_run=False, mode="script")
                self.assertEqual(generate.call_count, 2)
                self.assertIn("Moon tides", generate.call_args.kwargs["excluded_topic_keys"])
                self.assertEqual(len(json.loads(data_path.read_text())["deferred_topics"]), 2)

            # TARGET_DATE env overrides runner.now().date() for cooldown scoping
            data_path.write_text('{"episodes":[]}', encoding="utf-8")
            with patch.dict("os.environ", {"TARGET_DATE": "2026-12-25"}), \
                 patch(
                     "tinygenius.long_runner.generate_long_episode",
                     side_effect=tg_le.LongDraftDeferred(
                         "Not enough independent sources for deep dive",
                         draft=None,
                         reason_code="not_enough_sources",
                         has_verified_facts=False,
                         topic_title="Env Date Topic",
                     ),
                 ):
                with self.assertRaisesRegex(ValueError, "Not enough independent sources"):
                    tg_lr.run_long_step(runner, dry_run=False, mode="script")
            env_state = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertEqual(env_state["deferred_topics"][0]["target_date"], "2026-12-25")

    def test_zinker_resumable_draft_checkpoints_and_protects_completed(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            data_path = folder / "long_episodes.json"
            data_path.write_text('{"episodes":[]}', encoding="utf-8")
            now = dt.datetime(2026, 12, 26, 10, 0, tzinfo=dt.timezone.utc)
            runner = SimpleNamespace(
                now=lambda: now,
                repo_root=folder,
                store=Mock(can_write=lambda: False),
                quota=YouTubeQuotaLedger(folder / "yt.json", now_fn=lambda: now),
                cfg=SimpleNamespace(
                    slug="zinker",
                    extra={"long_max_images_per_day": 12},
                    paths=SimpleNamespace(data_dir=folder, output_dir=folder / "out"),
                    quotas=SimpleNamespace(cloudflare_neurons_day=10000, cloudflare_neurons_per_image=200),
                ),
            )
            bible = {"title": "Exam Mixup", "hook": "Wrong paper.", "hook_framework": "rule_of_three_twist"}
            fake_scenes = [{"id": i, "narration": f"Line {i}", "image_prompt": "Wide stickman view " * 4} for i in range(1, 9)]
            state = {"episodes": []}
            ep = {
                "episode_id": 5,
                "title": "Exam Mixup",
                "status": "drafting",
                "draft_created_at": now.isoformat(),
                "draft_story_bible": bible,
                "draft_acts": {"act1": {"scenes": fake_scenes, "raw": {}}},
            }
            state["episodes"].append(ep)

            from zinker import long_episode as zle

            with patch.object(zle, "_resolve_llm_client", return_value=object()), \
                 patch.object(zle, "_client_can_call_llm", return_value=True), \
                 patch.object(zk_lr, "generate_long_story_bible") as bible_mock, \
                 patch.object(zle, "_expand_act_scenes", side_effect=[
                     (fake_scenes, {}),
                     RuntimeError("act3_timeout"),
                 ]):
                with self.assertRaisesRegex(RuntimeError, "act3_timeout"):
                    zk_lr._generate_story_with_checkpoint(runner, state, data_path, ep, {})

            bible_mock.assert_not_called()
            self.assertEqual(ep["status"], "drafting")
            self.assertEqual(set(ep["draft_acts"].keys()), {"act1", "act2"})
            persisted = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertEqual(persisted["episodes"][0]["status"], "drafting")
            self.assertEqual(persisted["episodes"][0]["draft_last_stage"], "act_act2")

            # run_long_publish skips drafting episodes
            pub_res = zk_lr.run_long_publish(runner, dry_run=True)
            self.assertEqual(pub_res["matched"], 0)

            # Protected episodes are never mutated in run_long_step
            for protected in ("uploaded", "scheduled", "generated"):
                data_path.write_text(
                    json.dumps({"episodes": [{"episode_id": 12, "status": protected, "title": "Done"}]}),
                    encoding="utf-8",
                )
                step_res = zk_lr.run_long_step(runner, ep_id=12, dry_run=False, script_only=True)
                self.assertEqual(step_res["status"], protected)


class TestPrivateRunParsingAndRedaction(unittest.TestCase):
    def test_parsers_redaction_and_sanitized_object_key(self):
        # Widened missing JSON (<stage>:<reason>)
        self.assertEqual(
            private_run.diagnostic("ValueError: Deep dive generation deferred: missing JSON (act_1_story:truncated)\n"),
            {"reason": "Deep dive generation deferred: missing JSON (act_1_story:truncated)"},
        )
        self.assertEqual(
            private_run.diagnostic("ValueError: Deep dive generation deferred: missing JSON (verify_facts:http_400)\n"),
            {"reason": "Deep dive generation deferred: missing JSON (verify_facts:http_400)"},
        )

        # Full 12-field Not enough independent sources counter string kept intact (no 128-char chop)
        src_msg = (
            "Not enough independent sources for deep dive "
            "(ref_ok=1, queries_total=3, queries_dedup=2, raw=12, drop_non_https=1, "
            "drop_no_body=2, drop_dup_host=3, drop_syndicated=1, drop_unsafe=0, "
            "accepted=1, hosts=1, search_status=http_challenge)"
        )
        ev_src = private_run.diagnostic(f"ValueError: {src_msg}\n")
        self.assertEqual(ev_src, {"reason": src_msg})
        self.assertEqual(private_run._primary_failure([ev_src]), ("none", src_msg))

        # Secret/malformed counter string collapses safely
        bad_src = private_run.diagnostic(
            "ValueError: Not enough independent sources for deep dive (ref_ok=1, api_key=SECRET123 https://bad.invalid)\n"
        )
        self.assertEqual(bad_src, {"reason": "Not enough independent sources for deep dive"})
        self.assertNotIn("SECRET123", str(bad_src))
        self.assertNotIn("bad.invalid", str(bad_src))

        # llm_json_fail allowlisted and excluded from primary failure
        ev_llm = private_run.diagnostic(
            "::warning::llm_json_fail provider=gemini:3.5-flash-lite reason=truncated expected=dict chars=421\n"
        )
        self.assertEqual(
            ev_llm,
            {
                "warning": "llm_json_fail",
                "provider": "gemini:3.5-flash-lite",
                "reason": "truncated",
                "expected": "dict",
                "chars": 421,
            },
        )
        self.assertIsNone(
            private_run.diagnostic("::warning::llm_json_fail provider=groq reason=api_key=SECRET expected=dict chars=1")
        )

        # Paused script preparation (story_revision)
        ev_paused = private_run.diagnostic(
            "::warning::Paused script preparation (story_revision). Saved chapters will be reused.\n"
        )
        self.assertEqual(
            ev_paused,
            {"warning": "story_revision_paused", "reason": "Paused script preparation (story_revision)"},
        )

        # StoryRevision: known prefix mapped; secret payload redacted to "validation"
        self.assertEqual(
            private_run.diagnostic("StoryRevision: Keep the narrator outside the story.\n"),
            {"exception": "StoryRevision", "reason": "first_person_narrator"},
        )
        ev_sr_sec = private_run.diagnostic("core.story_review.StoryRevision: Bearer sk-proj-SECRET123456\n")
        self.assertEqual(ev_sr_sec, {"exception": "StoryRevision", "reason": "validation"})
        self.assertNotIn("SECRET", str(ev_sr_sec))

        # Exit-0 pipeline_outcome JSONL allowlists safe fields and drops secrets/raw text
        outcome_line = json.dumps({
            "event": "pipeline_outcome",
            "channel": "zinker",
            "slot": "evening_2000",
            "target_date": "2026-12-26",
            "action": "run_catchup",
            "matched": 0,
            "selected_ids": [54, "bad"],
            "skipped_reason": "already_delivered",
            "platforms": {"youtube": False, "instagram": False, "leak": "x"},
            "api_key": "SUPER_SECRET",
            "title": "Do not leak",
            "url": "https://private.invalid/token",
        })
        ev_out = private_run.diagnostic(outcome_line)
        self.assertEqual(
            ev_out,
            {
                "warning": "pipeline_outcome",
                "channel": "zinker",
                "slot": "evening_2000",
                "target_date": "2026-12-26",
                "action": "run_catchup",
                "matched": 0,
                "selected_ids": [54],
                "skipped_reason": "already_delivered",
                "platforms": {"youtube": False, "instagram": False},
            },
        )
        for leak in ("SUPER_SECRET", "Do not leak", "private.invalid", "leak"):
            self.assertNotIn(leak, json.dumps(ev_out))

        # All non-failure warnings never mask real failures or turn exit 0 into failure
        self.assertEqual(
            private_run._primary_failure([ev_llm, ev_paused, ev_out]),
            ("none", "nonzero_exit"),
        )

        # Sanitized Supabase object key in main()
        fake_conn = Mock()
        fake_stdout = io.StringIO(outcome_line + "\n")
        fake_proc = Mock(stdout=fake_stdout, returncode=0)
        fake_proc.__enter__ = lambda s: s
        fake_proc.__exit__ = lambda s, *a: False
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with patch.dict(
                "os.environ",
                {
                    "AI_CHANNEL": "zinker",
                    "GITHUB_RUN_ID": "99",
                    "GITHUB_RUN_ATTEMPT": "1",
                    "GITHUB_STEP_SUMMARY": str(summary),
                },
            ), \
                 patch.object(sys, "argv", ["private_run.py", "bad/../../module!"]), \
                 patch("subprocess.Popen", return_value=fake_proc), \
                 patch.object(private_run, "connection", return_value=fake_conn), \
                 redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as se:
                    private_run.main()
            self.assertEqual(se.exception.code, 0)
            saved_key = fake_conn.object.call_args.args[0]
            self.assertEqual(saved_key, "diagnostics/99/1/unknown.json")
            self.assertNotIn("bad/", saved_key)
            self.assertIn("Outcome:", summary.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
