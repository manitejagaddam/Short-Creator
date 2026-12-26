"""Offline mocked tests for core.ci.watchdog (T15)."""

from __future__ import annotations

import datetime as dt
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from core.ci import watchdog
from core.ci.watchdog import (
    IST,
    ProbeHttpError,
    VERIFY_DELIVERY_STEP,
    format_summary,
    load_channel_spec,
    main as watchdog_main,
    redact_secrets,
    run_probe,
    sync_alert_issue,
)


def _iso_utc(year: int, month: int, day: int, hour_ist: int, minute_ist: int = 0) -> str:
    local = dt.datetime(year, month, day, hour_ist, minute_ist, tzinfo=IST)
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_run(
    run_id: int,
    year: int,
    month: int,
    day: int,
    hour_ist: int,
    minute_ist: int = 0,
    *,
    conclusion: str = "success",
    status: str = "completed",
    title: str = "Daily pipeline",
) -> dict:
    return {
        "id": run_id,
        "created_at": _iso_utc(year, month, day, hour_ist, minute_ist),
        "status": status,
        "conclusion": conclusion,
        "display_title": title,
    }


def _make_steps(*items: tuple[str, str]) -> dict:
    return {"jobs": [{"steps": [{"name": n, "conclusion": c} for n, c in items]}]}


def _healthy_env(channel: str = "tiny_genius") -> dict[str, str]:
    ch_url = (
        "https://tg-project.supabase.co"
        if channel == "tiny_genius"
        else "https://zk-project.supabase.co"
    )
    return {
        "GH_REPO": "manitejagaddam/tiny-genius-shorts",
        "ACCOUNTING_URL": "https://tg-project.supabase.co",
        "ACCOUNTING_KEY": "sb_secret_accounting_token_123456",
        "CHANNEL_SUPABASE_URL": ch_url,
        "CHANNEL_SUPABASE_KEY": "sb_secret_channel_token_654321",
    }


def _healthy_fixture(channel: str = "tiny_genius"):
    spec = load_channel_spec(channel)
    slot_ids = [s for s, _ in spec.slots]
    today = "2026-12-26"
    yesterday = "2026-12-25"
    runs = [
        _make_run(101, 2026, 12, 26, 23, 0, title="nightly"),
        _make_run(102, 2026, 12, 26, 22, 20, title="long_step"),
        _make_run(103, 2026, 12, 26, 19, 0, title="run_catchup"),
        _make_run(104, 2026, 12, 26, 5, 47, title="create_scripts"),
        _make_run(201, 2026, 12, 25, 23, 0, title="nightly"),
        _make_run(202, 2026, 12, 25, 22, 20, title="long_step"),
        _make_run(203, 2026, 12, 25, 19, 0, title="run_catchup"),
        _make_run(204, 2026, 12, 25, 5, 47, title="create_scripts"),
    ]
    jobs = {
        101: _make_steps(("Execute channel pipeline action", "success")),
        102: _make_steps(
            ("Confirm long video priority after saving the channel", "success")
        ),
        103: _make_steps((VERIFY_DELIVERY_STEP, "success")),
        104: _make_steps(
            ("Checkpoint Shorts before optional long and devotional preparation", "success")
        ),
        201: _make_steps(("Execute channel pipeline action", "success")),
        202: _make_steps(
            ("Confirm long video priority after saving the channel", "success")
        ),
        203: _make_steps((VERIFY_DELIVERY_STEP, "success")),
        204: _make_steps(
            ("Checkpoint Shorts before optional long and devotional preparation", "success")
        ),
    }

    def gh_json(path: str):
        if "/runs?per_page=" in path:
            return {"workflow_runs": runs if "page=1" in path else []}
        for rid, payload in jobs.items():
            if f"/runs/{rid}/jobs" in path:
                return payload
        return {"jobs": []}

    def http_json(method, url, key, path, **kwargs):
        params = kwargs.get("params") or {}
        if path == "/rest/v1/studio_config" and params.get("id") == f"eq.ready-v1-{channel}":
            return [
                {
                    "config": {
                        "days": {today: True, yesterday: True},
                        "counts": {today: spec.daily_quota, yesterday: spec.daily_quota},
                        "published_slots": {today: slot_ids, yesterday: slot_ids},
                    }
                }
            ]
        if path.endswith("/delivery.json"):
            return {
                today: spec.daily_quota,
                yesterday: spec.daily_quota,
                "slots": {today: slot_ids, yesterday: slot_ids},
            }
        if path == f"/rest/v1/{spec.config_table}" and params.get("id") == "eq.long-priority-v1":
            return [{"config": {"channel": channel, "day": today, "run": "102"}}]
        if "/storage/v1/object/list/" in path:
            return []
        raise AssertionError(f"Unexpected HTTP {method} {url}{path} {params}")

    return spec, runs, jobs, gh_json, http_json


class WatchdogTests(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 26, 23, 50, tzinfo=IST)

    def test_load_channel_spec_reads_yaml_dynamically(self):
        tg = load_channel_spec("tiny_genius")
        zk = load_channel_spec("zinker")
        self.assertEqual(len(tg.slots), 4)
        self.assertEqual(tg.daily_quota, 4)
        self.assertEqual(tg.config_table, "studio_config")
        self.assertEqual(len(zk.slots), 3)
        self.assertEqual(zk.daily_quota, 3)
        self.assertEqual(zk.config_table, "zinker_config")
        self.assertIn("ig", tg.upload_targets)
        self.assertIn("ig", zk.upload_targets)

    def test_healthy_both_days_dual_receipts(self):
        for channel in ("tiny_genius", "zinker"):
            with self.subTest(channel=channel):
                _, _, _, gh_json, http_json = _healthy_fixture(channel)
                res = run_probe(
                    channel,
                    env=_healthy_env(channel),
                    now_ist=self.NOW,
                    gh_json=gh_json,
                    http_json=http_json,
                )
                self.assertEqual(res["status"], "healthy", res)
                self.assertTrue(res["healthy"])
                self.assertEqual(res["issues"], [])
                self.assertEqual(res["checked_dates"], ["2026-12-26", "2026-12-25"])

    def test_yt_only_receipt_flagged_unhealthy(self):
        spec, _, _, gh_json, base_http = _healthy_fixture("tiny_genius")
        slot_ids = [s for s, _ in spec.slots]

        def http_json(method, url, key, path, **kwargs):
            if path == "/rest/v1/studio_config":
                return [
                    {
                        "config": {
                            "days": {"2026-12-26": True, "2026-12-25": True},
                            # YT-only counts look full (4/4), but IG receipt missing for today!
                            "counts": {"2026-12-26": 4, "2026-12-25": 4},
                            "published_slots": {"2026-12-26": slot_ids[:2], "2026-12-25": slot_ids},
                        }
                    }
                ]
            if path.endswith("/delivery.json"):
                return {
                    "2026-12-26": 4,
                    "2026-12-25": 4,
                    "slots": {"2026-12-26": slot_ids[:2], "2026-12-25": slot_ids},
                }
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_json,
        )
        self.assertEqual(res["status"], "unhealthy")
        self.assertFalse(res["healthy"])
        self.assertTrue(any("partial/YT-only" in i for i in res["issues"]), res["issues"])

    def test_continue_on_error_deferral_via_diagnostics_and_step(self):
        _, _, jobs, gh_json, base_http = _healthy_fixture("tiny_genius")

        def http_with_diag(method, url, key, path, **kwargs):
            if "/storage/v1/object/list/" in path:
                prefix = (kwargs.get("payload") or {}).get("prefix")
                if prefix == "diagnostics/104":
                    return [{"name": "1", "id": None, "metadata": None}]
                if prefix == "diagnostics/104/1":
                    return [
                        {"name": "core.ci.long_script.json", "id": "obj-1", "metadata": {}},
                        {"name": "benign.json", "id": "obj-2", "metadata": {}},
                    ]
                return []
            if path.endswith("diagnostics/104/1/core.ci.long_script.json"):
                return {
                    "exit": 1,
                    "events": [{"reason": "Insufficient grounded facts"}],
                }
            if path.endswith("diagnostics/104/1/benign.json"):
                return {
                    "exit": 0,
                    "events": [{"warning": "long_illustrator_fallback", "reason": "timeout"}],
                }
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_with_diag,
        )
        self.assertEqual(res["status"], "unhealthy")
        self.assertEqual(len(res["diagnostics_deferrals"]), 1)
        self.assertTrue(
            any("core.ci.long_script" in i and "Insufficient grounded facts" in i for i in res["issues"]),
            res["issues"],
        )

        # Also catch continue-on-error step failure even when job conclusion is success.
        jobs[104] = _make_steps(
            ("Checkpoint Shorts before optional long and devotional preparation", "success"),
            ("Prepare long script within remaining quota", "failure"),
        )
        res2 = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=base_http,
        )
        self.assertEqual(res2["status"], "unhealthy")
        self.assertTrue(any("continue-on-error" in i for i in res2["issues"]), res2["issues"])

    def test_failed_long_nightly_slot_receipt_missing_cancelled_timed_out(self):
        cases = (
            ("failed_long_step", 102, "failure", None, "long_step failure"),
            ("failed_nightly", 101, "failure", None, "nightly failure"),
            ("failed_slot", 103, "failure", None, "slot run failure"),
            (
                "receipt_missing",
                103,
                "failure",
                _make_steps((VERIFY_DELIVERY_STEP, "failure")),
                "receipt_missing",
            ),
            ("cancelled", 103, "cancelled", None, "cancelled"),
            ("timed_out", 102, "timed_out", None, "timed_out"),
        )
        for name, run_id, conclusion, job_override, needle in cases:
            with self.subTest(case=name):
                _, runs, jobs, gh_json, http_json = _healthy_fixture("tiny_genius")
                for run in runs:
                    if run["id"] == run_id:
                        run["conclusion"] = conclusion
                if job_override is not None:
                    jobs[run_id] = job_override
                res = run_probe(
                    "tiny_genius",
                    env=_healthy_env("tiny_genius"),
                    now_ist=self.NOW,
                    gh_json=gh_json,
                    http_json=http_json,
                )
                self.assertEqual(res["status"], "unhealthy", res)
                self.assertTrue(any(needle in i for i in res["issues"]), res["issues"])

    def test_midnight_lag_checks_yesterday_and_ready_none(self):
        midnight = dt.datetime(2026, 12, 26, 0, 15, tzinfo=IST)
        spec, runs, jobs, _, base_http = _healthy_fixture("tiny_genius")
        slot_ids = [s for s, _ in spec.slots]
        # No runs yet for today (00:15 IST); yesterday exists with ready=None.
        y_runs = [r for r in runs if r["id"] >= 200]

        def gh_json(path: str):
            if "/runs?per_page=" in path:
                return {"workflow_runs": y_runs}
            for rid, payload in jobs.items():
                if f"/runs/{rid}/jobs" in path:
                    return payload
            return {"jobs": []}

        def http_json(method, url, key, path, **kwargs):
            if path == "/rest/v1/studio_config":
                return [
                    {
                        "config": {
                            "days": {"2026-12-26": None, "2026-12-25": None},
                            "counts": {"2026-12-25": 4},
                            "published_slots": {"2026-12-25": slot_ids},
                        }
                    }
                ]
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=midnight,
            gh_json=gh_json,
            http_json=http_json,
        )
        self.assertEqual(res["status"], "unhealthy")
        self.assertTrue(
            any("2026-12-25" in i and "readiness is None" in i for i in res["issues"]),
            res["issues"],
        )
        self.assertFalse(
            any("2026-12-26: daily Shorts readiness" in i for i in res["issues"]),
            res["issues"],
        )

    def test_pagination_reads_page_two(self):
        _, runs, jobs, _, http_json = _healthy_fixture("tiny_genius")
        # Push target_date & yesterday off page 1 with 100 future/newer entries.
        filler = [_make_run(9000 + i, 2026, 12, 27, 1, i % 60) for i in range(100)]
        for run in runs:
            if run["id"] == 204:
                run["conclusion"] = "failure"

        def gh_json(path: str):
            if path.endswith("&page=1"):
                return {"workflow_runs": filler}
            if path.endswith("&page=2"):
                return {"workflow_runs": runs}
            for rid, payload in jobs.items():
                if f"/runs/{rid}/jobs" in path:
                    return payload
            return {"workflow_runs": []}

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_json,
        )
        self.assertGreaterEqual(res["pages_fetched"], 2)
        self.assertEqual(res["status"], "unhealthy")
        self.assertTrue(any("2026-12-25: create_scripts failure" in i for i in res["issues"]))

    def test_degraded_never_reports_healthy_or_closes_issue(self):
        _, _, _, gh_json, http_json = _healthy_fixture("zinker")
        res = run_probe(
            "zinker",
            env={"GH_REPO": "manitejagaddam/tiny-genius-shorts"},
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_json,
        )
        self.assertEqual(res["status"], "degraded")
        self.assertFalse(res["healthy"])

        healthy_tg = dict(res, channel="tiny_genius", status="healthy", healthy=True, degraded_reasons=[])
        cmds = []

        def fake_runner(cmd):
            cmds.append(cmd)
            if cmd[:3] == ["gh", "issue", "list"]:
                return json.dumps([{"number": 42, "title": watchdog.ALERT_ISSUE_TITLE}])
            raise AssertionError(f"Must not modify/close issue when degraded: {cmd}")

        summary = format_summary([healthy_tg, res], run_url="https://github.com/o/r/actions/runs/1")
        self.assertIn("**degraded**", summary)
        state, code = sync_alert_issue(
            [healthy_tg, res],
            summary,
            repo="o/r",
            runner=fake_runner,
        )
        self.assertEqual((state, code), ("degraded", 0))
        self.assertEqual(len(cmds), 1)

        # Unhealthy returns exit code 1 and updates existing issue.
        bad = dict(res, status="unhealthy", healthy=False, issues=["boom"])
        update_cmds = []

        def fake_update(cmd):
            update_cmds.append(cmd)
            if cmd[:3] == ["gh", "issue", "list"]:
                return json.dumps([{"number": 42, "title": watchdog.ALERT_ISSUE_TITLE}])
            return ""

        state2, code2 = sync_alert_issue([healthy_tg, bad], summary, repo="o/r", runner=fake_update)
        self.assertEqual((state2, code2), ("unhealthy", 1))
        self.assertTrue(any(c[:4] == ["gh", "issue", "edit", "42"] for c in update_cmds))

    def test_404_graceful_vs_auth_and_5xx_errors_not_swallowed(self):
        _, _, _, gh_json, base_http = _healthy_fixture("zinker")

        def http_404(method, url, key, path, **kwargs):
            if path.endswith("/delivery.json") or "long-priority-v1" in str(kwargs.get("params")):
                raise ProbeHttpError(404, "missing")
            if "/storage/v1/object/list/" in path:
                raise ProbeHttpError(404, "missing")
            return base_http(method, url, key, path, **kwargs)

        res_404 = run_probe(
            "zinker",
            env=_healthy_env("zinker"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_404,
        )
        self.assertEqual(res_404["status"], "degraded")
        self.assertEqual(res_404["delivery_state"], "missing")
        self.assertEqual(res_404["long_priority_state"], "missing")

        for code in (401, 403, 500):
            with self.subTest(http_code=code):
                def http_err(method, url, key, path, _code=code, **kwargs):
                    if path.endswith("/delivery.json"):
                        raise ProbeHttpError(_code, "delivery.json")
                    return base_http(method, url, key, path, **kwargs)

                res_err = run_probe(
                    "zinker",
                    env=_healthy_env("zinker"),
                    now_ist=self.NOW,
                    gh_json=gh_json,
                    http_json=http_err,
                )
                self.assertEqual(res_err["status"], "unhealthy")
                self.assertTrue(any(f"HTTP {code}" in i for i in res_err["issues"]))

    def test_secret_redaction_and_strict_channel_isolation(self):
        secret = "sb_secret_super_sensitive_999999"
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.sig123456"
        redacted = redact_secrets(
            f"failed https://secret-proj.supabase.co/rest?apikey={secret} Bearer {jwt} ghp_1234567890abcdef",
            extra_secrets=(secret,),
        )
        for leaked in (secret, jwt, "secret-proj.supabase.co", "ghp_1234567890abcdef"):
            self.assertNotIn(leaked, redacted)

        # Cross-channel URL collision rejected for Zinker.
        _, _, _, gh_json, base_http = _healthy_fixture("zinker")
        bad_env = _healthy_env("zinker")
        bad_env["CHANNEL_SUPABASE_URL"] = bad_env["ACCOUNTING_URL"]
        res_iso = run_probe(
            "zinker",
            env=bad_env,
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=base_http,
        )
        self.assertEqual(res_iso["status"], "unhealthy")
        self.assertEqual(res_iso["channel_supa_state"], "cross_channel_error")
        self.assertNotIn(bad_env["ACCOUNTING_KEY"], json.dumps(res_iso))
        self.assertNotIn(bad_env["ACCOUNTING_URL"], json.dumps(res_iso))

        # Cross-channel long-priority-v1 marker rejected.
        def http_mismatch(method, url, key, path, **kwargs):
            if "long-priority-v1" in str(kwargs.get("params")):
                return [{"config": {"channel": "tiny_genius", "day": "2026-12-26", "run": "102"}}]
            return base_http(method, url, key, path, **kwargs)

        res_lp = run_probe(
            "zinker",
            env=_healthy_env("zinker"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_mismatch,
        )
        self.assertEqual(res_lp["status"], "unhealthy")
        self.assertEqual(res_lp["long_priority_state"], "cross_channel_error")

    def test_cli_exits_1_when_unhealthy(self):
        fake_report = {
            "channel": "tiny_genius",
            "status": "unhealthy",
            "issues": ["2026-12-26: receipt_missing"],
        }
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "watchdog_tiny_genius.json"
            buf = io.StringIO()
            with (
                patch.object(watchdog, "run_probe", return_value=fake_report),
                redirect_stdout(buf),
            ):
                code = watchdog_main(["--channel", "tiny_genius", "--out", str(out_path)])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), fake_report)

    def test_dead_google_search_disabled_without_quota_call(self):
        from tinygenius.queue_planner import _grounded_web_search
        from zinker.daily_context import _grounded_via_rest

        class FakeCfg:
            gemini_api_key = "fake-key"

        class FakeClient:
            config = FakeCfg()

            def gemini_model_cascade(self):
                return ["gemini-3.5-flash-lite"]

        with patch("core.shared.ai_quota.post", side_effect=AssertionError("must not call ai_quota.post")):
            self.assertEqual(_grounded_web_search(FakeCfg(), dt.date(2026, 12, 26)), [])
            self.assertEqual(_grounded_via_rest(FakeClient(), "prompt"), "")

    def test_recovered_diagnostics_do_not_stick_unhealthy_for_48h(self):
        _, runs, jobs, _, base_http = _healthy_fixture("tiny_genius")
        # Yesterday had a failed attempt on run 204 (05:47) followed by a clean
        # retry run 205 (07:47) for create_scripts.
        runs.append(_make_run(205, 2026, 12, 25, 7, 47, title="create_scripts"))
        jobs[205] = _make_steps(
            ("Checkpoint Shorts before optional long and devotional preparation", "success")
        )

        def gh_json(path: str):
            if "/runs?per_page=" in path:
                return {"workflow_runs": runs if path.endswith("&page=1") else []}
            for rid, payload in jobs.items():
                if f"/runs/{rid}/jobs" in path:
                    return payload
            return {"jobs": []}

        def http_recovered(method, url, key, path, **kwargs):
            if "/storage/v1/object/list/" in path:
                prefix = (kwargs.get("payload") or {}).get("prefix")
                if prefix == "diagnostics/204":
                    return [{"name": "1", "id": None, "metadata": None}]
                if prefix == "diagnostics/204/1":
                    return [{"name": "core.ci.long_script.json", "id": "o1", "metadata": {}}]
                return []
            if path.endswith("diagnostics/204/1/core.ci.long_script.json"):
                return {"exit": 1, "events": [{"reason": "Insufficient grounded facts"}]}
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_recovered,
        )
        self.assertEqual(res["status"], "healthy", res)
        self.assertEqual(res["diagnostics_deferrals"], [])
        self.assertEqual(len(res["recovered_diagnostics"]), 1)

        # In-run retry (attempt 2 exit=0) clears attempt 1 exit=1 on the same run.
        def http_in_run_retry(method, url, key, path, **kwargs):
            if "/storage/v1/object/list/" in path:
                prefix = (kwargs.get("payload") or {}).get("prefix")
                if prefix == "diagnostics/104":
                    return [
                        {"name": "1", "id": None, "metadata": None},
                        {"name": "2", "id": None, "metadata": None},
                    ]
                if prefix in ("diagnostics/104/1", "diagnostics/104/2"):
                    return [{"name": "core.ci.long_script.json", "id": "ox", "metadata": {}}]
                return []
            if path.endswith("diagnostics/104/1/core.ci.long_script.json"):
                return {"exit": 1, "events": [{"reason": "Insufficient grounded facts"}]}
            if path.endswith("diagnostics/104/2/core.ci.long_script.json"):
                return {"exit": 0, "events": []}
            return base_http(method, url, key, path, **kwargs)

        res2 = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_in_run_retry,
        )
        self.assertEqual(res2["status"], "healthy", res2)
        self.assertEqual(res2["diagnostics_deferrals"], [])

    def test_missing_or_blank_long_priority_flagged_past_2300(self):
        for case_name, lp_resp, needle in (
            ("blank_day", [{"config": {"channel": "tiny_genius", "day": "", "run": "102"}}], "latest=blank"),
            ("missing_row", [], "long-priority-v1 missing"),
        ):
            with self.subTest(case=case_name):
                _, runs, jobs, _, base_http = _healthy_fixture("tiny_genius")
                # Remove today's long_step success so long-priority-v1 must confirm it.
                runs = [r for r in runs if r["id"] != 102]

                def gh_json(path: str, _runs=runs, _jobs=jobs):
                    if "/runs?per_page=" in path:
                        return {"workflow_runs": _runs if path.endswith("&page=1") else []}
                    for rid, payload in _jobs.items():
                        if f"/runs/{rid}/jobs" in path:
                            return payload
                    return {"jobs": []}

                def http_json(method, url, key, path, _lp=lp_resp, _base_http=base_http, **kwargs):
                    if "long-priority-v1" in str(kwargs.get("params")):
                        return _lp
                    return _base_http(method, url, key, path, **kwargs)

                res = run_probe(
                    "tiny_genius",
                    env=_healthy_env("tiny_genius"),
                    now_ist=self.NOW,
                    gh_json=gh_json,
                    http_json=http_json,
                )
                self.assertEqual(res["status"], "unhealthy", res)
                self.assertTrue(any(needle in i for i in res["issues"]), res["issues"])

    def test_sync_alert_issue_skips_create_when_list_fails(self):
        bad = {"channel": "tiny_genius", "status": "unhealthy", "issues": ["boom"]}
        cmds = []

        def failing_list(cmd):
            cmds.append(cmd)
            if cmd[:3] == ["gh", "issue", "list"]:
                raise RuntimeError("transient gh outage")
            raise AssertionError(f"Must not create duplicate issue: {cmd}")

        state, code = sync_alert_issue([bad], "body", repo="o/r", runner=failing_list)
        self.assertEqual((state, code), ("unhealthy", 1))
        self.assertEqual(len(cmds), 1)

    def test_classify_run_time_window_only_for_schedule_and_yesterday_yt_gt_full(self):
        # Manual dispatch at 22:20 IST must NOT be misclassified as long_step.
        dispatch_run = _make_run(500, 2026, 12, 26, 22, 20, title="preflight")
        dispatch_run["event"] = "workflow_dispatch"
        classified_manual = watchdog._classify_run(
            dispatch_run, [], dt.datetime(2026, 12, 26, 22, 20, tzinfo=IST)
        )
        self.assertEqual(classified_manual["kind"], "other")

        sched_run = dict(dispatch_run, event="schedule")
        classified_sched = watchdog._classify_run(
            sched_run, [], dt.datetime(2026, 12, 26, 22, 20, tzinfo=IST)
        )
        self.assertEqual(classified_sched["kind"], "long_step")

        # Yesterday with full YT+IG slots count == quota (e.g. bonus/extra YT upload)
        # still flags yt_count > full_count!
        spec, _, _, gh_json, base_http = _healthy_fixture("zinker")
        slot_ids = [s for s, _ in spec.slots]

        def http_yt_gt_full(method, url, key, path, **kwargs):
            if path == "/rest/v1/studio_config":
                return [
                    {
                        "config": {
                            "days": {"2026-12-26": True, "2026-12-25": True},
                            "counts": {"2026-12-26": 3, "2026-12-25": 4},
                            "published_slots": {"2026-12-26": slot_ids, "2026-12-25": slot_ids},
                        }
                    }
                ]
            if path.endswith("/delivery.json"):
                return {
                    "2026-12-26": 3,
                    "2026-12-25": 4,
                    "slots": {"2026-12-26": slot_ids, "2026-12-25": slot_ids},
                }
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "zinker",
            env=_healthy_env("zinker"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_yt_gt_full,
        )
        self.assertEqual(res["status"], "unhealthy", res)
        self.assertTrue(
            any("2026-12-25" in i and "partial/YT-only" in i for i in res["issues"]),
            res["issues"],
        )


if __name__ == "__main__":
    unittest.main()
