"""PR F1 regression tests for daily_watchdog.yml, watchdog.py, and private_run.py."""

from __future__ import annotations

import datetime as dt
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from core.ci import private_run, watchdog
from core.ci.watchdog import (
    IST,
    ProbeHttpError,
    VERIFY_DELIVERY_STEP,
    _classify_run,
    _discover_workflows,
    _evaluate_day,
    _sanitize_diag_event,
    load_channel_spec,
    probe_companion_workflow,
    run_probe,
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
    event: str = "workflow_dispatch",
    conclusion: str = "success",
    status: str = "completed",
    title: str = "01 · Tiny Genius · Daily Shorts & Long",
) -> dict:
    return {
        "id": run_id,
        "event": event,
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
        if "zinker_originals.yml" in path:
            return {"workflow_runs": []} if "/runs" in path else {"state": "active"}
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


class TestDailyWatchdogWorkflow(unittest.TestCase):
    def test_installs_requests_and_pyyaml_with_constraints(self):
        wf_path = Path(".github/workflows/daily_watchdog.yml")
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        steps = wf["jobs"]["check-health"]["steps"]
        install_step = next(s for s in steps if s.get("name") == "Install watchdog dependencies")
        cmd = install_step["run"]
        self.assertIn("-c constraints-linux-py312.txt", cmd)
        self.assertIn("requests>=2.32.4,<3", cmd)
        self.assertIn("PyYAML>=6,<7", cmd)
        self.assertEqual(
            wf["permissions"],
            {"contents": "read", "actions": "read", "issues": "write"},
        )
        checkout = next(s for s in steps if s.get("name") == "Checkout repository")
        self.assertFalse(checkout["with"]["persist-credentials"])
        by_id = {s.get("id"): s for s in steps if s.get("id")}
        self.assertEqual(by_id["probe-zk"]["if"], "always()")
        summarize = next(
            s for s in steps if "summar" in str(s.get("name", "")).lower()
        )
        cleanup = next(s for s in steps if "cleanup" in str(s.get("name", "")).lower())
        self.assertEqual(summarize["if"], "always()")
        self.assertEqual(cleanup["if"], "always()")


class TestNonFailureWarningsSyncAndRoundTrip(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 26, 23, 50, tzinfo=IST)

    def test_non_failure_warnings_synced_with_private_run(self):
        self.assertEqual(
            watchdog.NON_FAILURE_WARNINGS,
            frozenset(private_run._NON_FAILURE_WARNINGS),
        )
        for name in (
            "llm_json_fail",
            "story_revision_paused",
            "script_prep_paused",
            "pipeline_outcome",
        ):
            self.assertIn(name, watchdog.NON_FAILURE_WARNINGS)

    def test_exit_zero_non_failure_events_stay_healthy(self):
        lines = [
            "::warning::llm_json_fail provider=gemini:3.5-flash-lite reason=truncated expected=dict chars=412",
            "::warning::Paused script preparation (story_revision). Saved chapters will be reused.",
            "::warning::Paused script preparation. Saved chapters will be reused.",
            json.dumps(
                {
                    "event": "pipeline_outcome",
                    "channel": "tiny_genius",
                    "slot": "slot_1_0730",
                    "target_date": "2026-12-26",
                    "action": "run_catchup",
                    "matched": 1,
                    "selected_ids": [12],
                    "skipped_reason": "already_delivered",
                }
            ),
        ]
        events = [private_run.diagnostic(line) for line in lines]
        self.assertTrue(all(ev is not None for ev in events), events)
        for ev in events:
            self.assertIsNone(_sanitize_diag_event(ev, ()))

        _, _, _, gh_json, base_http = _healthy_fixture("tiny_genius")

        def http_with_benign_diag(method, url, key, path, **kwargs):
            if "/storage/v1/object/list/" in path:
                prefix = (kwargs.get("payload") or {}).get("prefix")
                if prefix == "diagnostics/104":
                    return [{"name": "1", "id": None, "metadata": None}]
                if prefix == "diagnostics/104/1":
                    return [{"name": "core.ci.dispatch.json", "id": "d1", "metadata": {}}]
                return []
            if path.endswith("diagnostics/104/1/core.ci.dispatch.json"):
                return {"exit": 0, "events": events}
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_with_benign_diag,
        )
        self.assertEqual(res["status"], "healthy", res)
        self.assertEqual(res["diagnostics_deferrals"], [])


class TestLongDraftDeferredAndPinnedBuffer(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 26, 23, 50, tzinfo=IST)

    def test_long_draft_deferred_parsed_pinned_and_not_truncated(self):
        missing_line = (
            "tinygenius.long_episode.LongDraftDeferred: "
            "Deep dive generation deferred: missing JSON (act_1_story:truncated)"
        )
        ev_missing = private_run.diagnostic(missing_line)
        self.assertEqual(
            ev_missing,
            {"reason": "Deep dive generation deferred: missing JSON (act_1_story:truncated)"},
        )

        src_reason = (
            "Not enough independent sources for deep dive "
            "(ref_ok=1, queries_total=3, queries_dedup=2, raw=12, drop_non_https=1, "
            "drop_no_body=2, drop_dup_host=3, drop_syndicated=1, drop_unsafe=0, "
            "accepted=1, hosts=1, search_status=http_challenge)"
        )
        self.assertEqual(len(src_reason), 233)
        src_line = f"LongDraftDeferred: {src_reason}"
        ev_src = private_run.diagnostic(src_line)
        self.assertEqual(ev_src, {"reason": src_reason})

        # Unknown LongDraftDeferred payload collapses to exception name without leaking secrets.
        ev_secret = private_run.diagnostic(
            "tinygenius.long_episode.LongDraftDeferred: api_key=sk-SECRET123456 https://bad.invalid"
        )
        self.assertEqual(ev_secret, {"exception": "tinygenius.long_episode.LongDraftDeferred"})
        self.assertNotIn("SECRET", str(ev_secret))

        # Survive 140 trailing llm_json_fail / quota deferred warnings (> maxlen=120).
        trailing = [
            "::warning::llm_json_fail provider=groq reason=truncated expected=dict chars=100"
            if i % 2 == 0
            else "AI quota deferred"
            for i in range(140)
        ]
        collected = private_run._collect_events([src_line, *trailing], maxlen=120)
        self.assertEqual(private_run._primary_failure(collected), ("none", src_reason))
        self.assertEqual(len(collected), 121)

        # Survive watchdog._sanitize_diag_event and run_probe issues with search_status intact.
        sanitized = _sanitize_diag_event(ev_src, ())
        self.assertEqual(sanitized, src_reason)
        self.assertIn("accepted=1", sanitized)
        self.assertIn("hosts=1", sanitized)
        self.assertIn("search_status=http_challenge", sanitized)

        _, _, _, gh_json, base_http = _healthy_fixture("tiny_genius")

        def http_diag(method, url, key, path, **kwargs):
            if "/storage/v1/object/list/" in path:
                prefix = (kwargs.get("payload") or {}).get("prefix")
                if prefix == "diagnostics/104":
                    return [{"name": "1", "id": None, "metadata": None}]
                if prefix == "diagnostics/104/1":
                    return [{"name": "core.ci.long_script.json", "id": "d1", "metadata": {}}]
                return []
            if path.endswith("diagnostics/104/1/core.ci.long_script.json"):
                return {"exit": 1, "events": collected}
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_diag,
        )
        self.assertEqual(res["status"], "unhealthy")
        self.assertTrue(
            any("search_status=http_challenge" in i for i in res["issues"]),
            res["issues"],
        )


class TestClassificationRecoveryAndCompanions(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 26, 23, 50, tzinfo=IST)

    def test_worker_dispatch_long_step_and_nightly_classified(self):
        long_run = _make_run(501, 2026, 12, 26, 22, 20, event="workflow_dispatch")
        self.assertEqual(
            _classify_run(long_run, [], dt.datetime(2026, 12, 26, 22, 20, tzinfo=IST))["kind"],
            "long_step",
        )
        nightly_run = _make_run(502, 2026, 12, 26, 23, 0, event="workflow_dispatch")
        self.assertEqual(
            _classify_run(nightly_run, [], dt.datetime(2026, 12, 26, 23, 0, tzinfo=IST))["kind"],
            "nightly",
        )
        nightly_step = _make_run(503, 2026, 12, 26, 14, 0, event="workflow_dispatch")
        self.assertEqual(
            _classify_run(
                nightly_step,
                [{"steps": [{"name": "Run nightly bonus", "conclusion": "success"}]}],
                dt.datetime(2026, 12, 26, 14, 0, tzinfo=IST),
            )["kind"],
            "nightly",
        )
        # Explicit non-long manual title stays "other".
        manual = _make_run(504, 2026, 12, 26, 22, 20, event="workflow_dispatch", title="sync_playlists")
        self.assertEqual(
            _classify_run(manual, [], dt.datetime(2026, 12, 26, 22, 20, tzinfo=IST))["kind"],
            "other",
        )

    def test_kind_other_never_suppresses_diagnostics_or_continue_on_error(self):
        _, runs, jobs, _, base_http = _healthy_fixture("tiny_genius")
        runs.append(_make_run(301, 2026, 12, 25, 13, 0, title="sync_playlists", conclusion="success"))
        jobs[301] = _make_steps(
            ("Execute channel pipeline action", "success"),
            ("Prepare long script within remaining quota", "failure"),
        )
        runs.append(_make_run(302, 2026, 12, 25, 14, 0, title="dry_run", conclusion="success"))
        jobs[302] = _make_steps(("Execute channel pipeline action", "success"))

        def gh_json(path: str):
            if "/runs?per_page=" in path:
                return {"workflow_runs": runs if "page=1" in path else []}
            for rid, payload in jobs.items():
                if f"/runs/{rid}/jobs" in path:
                    return payload
            return {"jobs": []}

        def http_diag(method, url, key, path, **kwargs):
            if "/storage/v1/object/list/" in path:
                prefix = (kwargs.get("payload") or {}).get("prefix")
                if prefix == "diagnostics/301":
                    return [{"name": "1", "id": None, "metadata": None}]
                if prefix == "diagnostics/301/1":
                    return [{"name": "core.ci.long_script.json", "id": "d1", "metadata": {}}]
                return []
            if path.endswith("diagnostics/301/1/core.ci.long_script.json"):
                return {"exit": 1, "events": [{"reason": "No unique outline"}]}
            return base_http(method, url, key, path, **kwargs)

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=http_diag,
        )
        self.assertEqual(res["status"], "unhealthy")
        self.assertTrue(any("continue-on-error" in i and "301" in i for i in res["issues"]), res["issues"])
        self.assertEqual(len(res["diagnostics_deferrals"]), 1)
        self.assertEqual(res["recovered_diagnostics"], [])

    def test_recovered_continue_on_error_step_suppressed_for_non_other(self):
        _, runs, jobs, _, base_http = _healthy_fixture("tiny_genius")
        jobs[204] = _make_steps(
            ("Checkpoint Shorts before optional long and devotional preparation", "success"),
            ("Prepare long script within remaining quota", "failure"),
        )
        runs.append(_make_run(205, 2026, 12, 25, 7, 47, title="create_scripts"))
        jobs[205] = _make_steps(
            ("Checkpoint Shorts before optional long and devotional preparation", "success")
        )

        def gh_json(path: str):
            if "/runs?per_page=" in path:
                return {"workflow_runs": runs if "page=1" in path else []}
            for rid, payload in jobs.items():
                if f"/runs/{rid}/jobs" in path:
                    return payload
            return {"jobs": []}

        res = run_probe(
            "tiny_genius",
            env=_healthy_env("tiny_genius"),
            now_ist=self.NOW,
            gh_json=gh_json,
            http_json=base_http,
        )
        self.assertEqual(res["status"], "healthy", res)
        self.assertEqual(
            len(res["days"]["2026-12-25"]["recovered_deferred_steps"]),
            1,
        )

    def test_zinker_originals_companion_probe(self):
        def gh_failed(path: str):
            if path.endswith("/zinker_originals.yml"):
                return {"state": "active"}
            return {
                "workflow_runs": [
                    _make_run(901, 2026, 12, 26, 11, 30, conclusion="failure", title="originals")
                ]
            }

        rep_bad = probe_companion_workflow("o/r", "zinker_originals.yml", self.NOW, gh_json=gh_failed)
        self.assertEqual(rep_bad["state"], "unhealthy")
        self.assertTrue(any("zinker_originals.yml failure" in i for i in rep_bad["issues"]))

        for label, api in (
            ("disabled", lambda p: {"state": "disabled_manually"}),
            ("no_runs", lambda p: {"state": "active"} if p.endswith(".yml") else {"workflow_runs": []}),
            ("not_found", lambda p: (_ for _ in ()).throw(ProbeHttpError(404, "missing"))),
            (
                "stale",
                lambda p: {"state": "active"}
                if p.endswith(".yml")
                else {
                    "workflow_runs": [
                        _make_run(902, 2026, 12, 20, 11, 30, conclusion="failure", title="originals")
                    ]
                },
            ),
        ):
            with self.subTest(case=label):
                rep = probe_companion_workflow("o/r", "zinker_originals.yml", self.NOW, gh_json=api)
                self.assertEqual(rep["issues"], [], rep)

        # Integrated through run_probe for zinker.
        _, _, _, base_gh, base_http = _healthy_fixture("zinker")

        def gh_with_comp_fail(path: str):
            if "zinker_originals.yml" in path:
                return gh_failed(path)
            return base_gh(path)

        res = run_probe(
            "zinker",
            env=_healthy_env("zinker"),
            now_ist=self.NOW,
            gh_json=gh_with_comp_fail,
            http_json=base_http,
        )
        self.assertEqual(res["status"], "unhealthy")
        self.assertTrue(any("zinker_originals.yml failure" in i for i in res["issues"]))

    def test_latest_of_sorts_by_parsed_timestamp_not_api_order(self):
        spec = load_channel_spec("zinker")
        slot_ids = [s for s, _ in spec.slots]
        day = dt.date(2026, 12, 25)
        # Put older failed run FIRST and newer successful run SECOND.
        day_runs = [
            {
                "id": "10",
                "date": "2026-12-25",
                "time_ist": "05:47 IST",
                "ts": "2026-12-25T05:47:00+05:30",
                "kind": "create_scripts",
                "outcome": "failure",
                "receipt_missing": False,
                "deferred_steps": [],
            },
            {
                "id": "11",
                "date": "2026-12-25",
                "time_ist": "07:47 IST",
                "ts": "2026-12-25T07:47:00+05:30",
                "kind": "create_scripts",
                "outcome": "success",
                "receipt_missing": False,
                "deferred_steps": [],
            },
            {
                "id": "12",
                "date": "2026-12-25",
                "time_ist": "22:20 IST",
                "ts": "2026-12-25T22:20:00+05:30",
                "kind": "long_step",
                "outcome": "success",
                "receipt_missing": False,
                "deferred_steps": [],
            },
        ]
        supa = {
            "supa_state": "ok",
            "channel_supa_state": "ok",
            "delivery_state": "ok",
            "long_priority_state": "ok",
            "ready_days": {"2026-12-25": True},
            "yt_counts": {"2026-12-25": 3},
            "active_yt_counts": {},
            "yt_slots": {},
            "published_slots": {"2026-12-25": slot_ids},
            "delivery_counts": {},
            "delivery_slots": {"2026-12-25": slot_ids},
            "long_priority": {"channel": "zinker", "day": "2026-12-25"},
        }
        rep, issues = _evaluate_day(spec, day, self.NOW, day_runs, supa)
        self.assertEqual(rep["latest_create_scripts"], "success")
        self.assertEqual(issues, [])

    def test_yt_exceeds_full_duplicate_and_retired_slot_guard(self):
        spec = load_channel_spec("zinker")
        slot_ids = [s for s, _ in spec.slots]
        day = dt.date(2026, 12, 25)
        day_runs = [
            {
                "id": "1",
                "date": "2026-12-25",
                "time_ist": "05:47 IST",
                "ts": "2026-12-25T05:47:00+05:30",
                "kind": "create_scripts",
                "outcome": "success",
                "receipt_missing": False,
                "deferred_steps": [],
            },
            {
                "id": "2",
                "date": "2026-12-25",
                "time_ist": "22:20 IST",
                "ts": "2026-12-25T22:20:00+05:30",
                "kind": "long_step",
                "outcome": "success",
                "receipt_missing": False,
                "deferred_steps": [],
            },
        ]
        # Duplicate + retired slot in yt_slots -> no false positive when all active slots delivered YT+IG.
        supa_dup = {
            "supa_state": "ok",
            "channel_supa_state": "ok",
            "delivery_state": "ok",
            "long_priority_state": "ok",
            "ready_days": {"2026-12-25": True},
            "yt_counts": {"2026-12-25": 5},
            "active_yt_counts": {},
            "yt_slots": {"2026-12-25": slot_ids + [slot_ids[0], "retired_1100"]},
            "published_slots": {"2026-12-25": slot_ids},
            "delivery_counts": {},
            "delivery_slots": {"2026-12-25": slot_ids},
            "long_priority": {"channel": "zinker", "day": "2026-12-25"},
        }
        _, issues_dup = _evaluate_day(spec, day, self.NOW, day_runs, supa_dup)
        self.assertEqual(issues_dup, [])

        # Retired slot in published_slots with all active slots delivered -> no false positive.
        supa_retired = dict(
            supa_dup,
            yt_slots={},
            published_slots={"2026-12-25": slot_ids + ["retired_1100"]},
            delivery_slots={"2026-12-25": slot_ids + ["retired_1100"]},
        )
        _, issues_retired = _evaluate_day(spec, day, self.NOW, day_runs, supa_retired)
        self.assertEqual(issues_retired, [])

        # Genuine missing IG on an active slot still flags partial/YT-only!
        supa_partial = dict(
            supa_dup,
            yt_slots={"2026-12-25": slot_ids},
            published_slots={"2026-12-25": slot_ids[:2]},
            delivery_slots={"2026-12-25": slot_ids[:2]},
        )
        _, issues_partial = _evaluate_day(spec, day, self.NOW, day_runs, supa_partial)
        self.assertTrue(any("partial/YT-only" in i for i in issues_partial), issues_partial)

    def test_discover_workflows_via_registry(self):
        discovered = _discover_workflows()
        self.assertEqual(
            discovered,
            {"tiny_genius": "tiny_genius_pipeline.yml", "zinker": "zinker_pipeline.yml"},
        )
        with patch.object(watchdog.ChannelRegistry, "load_all", side_effect=RuntimeError("boom")):
            self.assertEqual(
                _discover_workflows(),
                {"tiny_genius": "tiny_genius_pipeline.yml", "zinker": "zinker_pipeline.yml"},
            )


class TestFourNewPrivateRunWarnings(unittest.TestCase):
    def test_parsers_and_secret_redaction(self):
        ev_paused = private_run.diagnostic(
            "::warning::Paused script preparation. Saved chapters will be reused.\n"
        )
        self.assertEqual(
            ev_paused,
            {"warning": "script_prep_paused", "reason": "Paused script preparation"},
        )

        ev_art = private_run.diagnostic(
            "::warning::long_staged_art_dropped episode_id=19 scenes=[2, 4, 7]\n"
        )
        self.assertEqual(
            ev_art,
            {
                "warning": "long_staged_art_dropped",
                "episode_id": 19,
                "scenes": [2, 4, 7],
                "reason": "long_staged_art_dropped",
            },
        )
        self.assertIsNone(
            private_run.diagnostic(
                "::warning::long_staged_art_dropped episode_id=19 scenes=[api_key=SECRET]"
            )
        )

        ev_dup_single = private_run.diagnostic(
            "::warning::duplicate_slot_row tracker=episodes_status.json date=2026-12-26 slot=slot_2_1230 ids=101,105\n"
        )
        self.assertEqual(
            ev_dup_single,
            {
                "slot": "slot_2_1230",
                "date": "2026-12-26",
                "ids": "101,105",
                "tracker": "episodes_status.json",
                "reason": "duplicate_slot_row",
            },
        )
        self.assertIsNone(_sanitize_diag_event(ev_dup_single, ()))

        ev_dup_plural = private_run.diagnostic(
            "::warning::duplicate_slot_rows slot=slot_2_1230 date=2026-12-26 ids=101,105 selected=105\n"
        )
        self.assertEqual(
            ev_dup_plural,
            {
                "slot": "slot_2_1230",
                "date": "2026-12-26",
                "ids": "101,105",
                "selected": 105,
                "reason": "duplicate_slot_rows",
            },
        )

        ev_due = private_run.diagnostic(
            "::warning::Due check failed. Continuing with full catch-up. outcome=executed channel=zinker target_date=2026-12-26\n"
        )
        self.assertEqual(
            ev_due,
            {
                "warning": "due_check_failed",
                "reason": "Due check failed",
                "outcome": "executed",
                "channel": "zinker",
                "target_date": "2026-12-26",
            },
        )

        ev_due_sec = private_run.diagnostic(
            "::warning::Due check failed: TimeoutError: api_key=sk-SECRET123 gsk_abcdef123456 AIza12345 https://evil.invalid/tok\n"
        )
        self.assertEqual(
            ev_due_sec,
            {
                "warning": "due_check_failed",
                "reason": "Due check failed",
                "error": "TimeoutError",
            },
        )
        for leak in ("sk-SECRET123", "gsk_abcdef123456", "AIza12345", "evil.invalid", "api_key"):
            self.assertNotIn(leak, json.dumps(ev_due_sec))

        # Annotations handle singular duplicate_slot_row and long_staged_art_dropped cleanly.
        buf = io.StringIO()
        with redirect_stdout(buf):
            private_run._emit_annotations("core.ci.cloud_state", 0, [ev_dup_single, ev_art])
        out = buf.getvalue()
        self.assertIn("reason=duplicate_slot_row", out)
        self.assertIn("reason=long_staged_art_dropped", out)


if __name__ == "__main__":
    unittest.main()
