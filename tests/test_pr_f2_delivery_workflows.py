"""Regression tests for PR F2: cloud_state CAS marker persistence, exact-ID verify_delivery,
dispatch_outcome sidecar, cron dow parsing, workflow hardening, and Zinker env isolation."""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml

from core.ci import cloud_state, dispatch, scheduled
from core.ci.publication_status import IST, parse_cron_last_fire, require_delivery
from core.config import ChannelConfig, ChannelPaths, ChannelRegistry, QuotaDef, SupabaseChannelSettings
from core.pipeline.execution import write_dispatch_outcome
from core.pipeline.scheduling import SchedulingMixin
from core.shared.cloudflare_ledger import DEFAULT_NEURONS_PER_IMAGE
from zinker.config import get_whisper_settings
from zinker.flux_visuals import _resolve_zinker_pixabay_key


def _make_packed_tracker(tracker_name: str, episodes: list[dict]) -> bytes:
    return cloud_state.pack(
        {tracker_name: base64.b64encode(json.dumps({"episodes": episodes}).encode()).decode()}
    )


def _fake_cfg(slug="zinker", env_prefix="ZINKER_", daily_quota=3, slots=None):
    base = Path(".")
    paths = ChannelPaths(
        root=base,
        env_file=base / ".env",
        credentials_dir=base / "creds",
        data_dir=base / "data",
        output_dir=base / "out",
        logs_dir=base / "logs",
        episodes_file=base / "episodes.json",
        playlists_file=base / "playlists.json",
        content_brain_file=base / "brain.json",
        insights_history_file=base / "insights.json",
        token_health_file=base / "token.json",
        slot_recommendations_file=base / "recs.json",
        scripts_file=base / "scripts.json",
    )
    if slots is None:
        slots = {
            "morning_0900": SimpleNamespace(key="morning_0900", time_ist="09:00", cron_utc="30 3 * * *"),
            "evening_2000": SimpleNamespace(key="evening_2000", time_ist="20:00", cron_utc="30 14 * * *"),
        }
    return ChannelConfig(
        slug=slug,
        display_name=slug,
        creative_plugin=slug,
        timezone="Asia/Kolkata",
        launch_start_date="2026-12-08",
        daily_quota=daily_quota,
        min_gap_minutes=0,
        slots=slots,
        upload_targets=("yt", "ig"),
        video_duration_range=(10.0, 90.0),
        youtube_channel_id="",
        youtube_category_id="24",
        made_for_kids=False,
        default_privacy="public",
        env_prefix=env_prefix,
        quotas=QuotaDef(),
        supabase=SupabaseChannelSettings(),
        paths=paths,
        env={},
        extra={"daily_topics": False},
    )


class TestPrF2DeliveryWorkflows(unittest.TestCase):
    # ------------------------------------------------------------------
    # HIGH #5: cloud_state.save() persists marker before publish_counter()
    # ------------------------------------------------------------------
    def test_high5_save_persists_marker_before_publish_counter_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "zinker" / "data"
            data_dir.mkdir(parents=True)
            for fname in ("scripts.json", "long_episodes.json", "playlists.json", "content_brain.json"):
                (data_dir / fname).write_text('{"episodes":[]}', encoding="utf8")
            tracker_path = data_dir / "stickman_episodes.json"
            legacy_rows = [
                {"episode_id": 1, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
                {"episode_id": 2, "scheduled_date": "2026-12-20", "slot": "evening_2000"},
            ]
            tracker_path.write_text(json.dumps({"episodes": legacy_rows}), encoding="utf8")

            marker_path = root / "cloud-state.json"
            initial_marker = {
                "rev": "r1",
                "current": {"keys": ["state/old/0000.bin"], "sha256": "old"},
                "baseline_duplicate_slots": {"stickman_episodes.json": [["2026-12-20", "evening_2000"]]},
            }
            marker_path.write_text(json.dumps(initial_marker), encoding="utf8")

            # Stateful fake DB that enforces CAS revision check just like Supabase.
            state_row = {"rev": "r1", "current": initial_marker["current"]}
            db = Mock(channel="zinker", folder="zinker", tracker="stickman_episodes.json")

            def fake_put_blob(base, data):
                return {"keys": [f"{base}/0000.bin"], "sha256": f"sha-{len(data)}-{base}"}

            def fake_set(name, value, revision=None):
                if revision != state_row["rev"]:
                    return None
                next_rev = "r2" if state_row["rev"] == "r1" else "r3"
                state_row.clear()
                state_row.update(dict(value, rev=next_rev))
                return next_rev

            db.put_blob.side_effect = fake_put_blob
            db.set.side_effect = fake_set
            db.read.side_effect = lambda name: dict(state_row)

            # First save: DB commits rev=r2, then publish_counter fails with HTTP 500.
            with (
                patch.object(
                    cloud_state,
                    "publish_counter",
                    side_effect=RuntimeError("Cloud state PATCH failed: HTTP 500"),
                ),
                self.assertRaisesRegex(RuntimeError, "HTTP 500"),
            ):
                cloud_state.save(
                    db,
                    root,
                    json.loads(marker_path.read_text(encoding="utf8")),
                    target_date="2026-12-25",
                    marker_path=marker_path,
                )

            # Marker file MUST already hold rev=r2 and baseline_duplicate_slots.
            persisted = json.loads(marker_path.read_text(encoding="utf8"))
            self.assertEqual(persisted["rev"], "r2")
            self.assertEqual(
                persisted["baseline_duplicate_slots"]["stickman_episodes.json"],
                [["2026-12-20", "evening_2000"]],
            )

            # Second save modifies tracker (preserving legacy dupe only) and succeeds with NO Snapshot conflict.
            tracker_path.write_text(
                json.dumps(
                    {
                        "episodes": legacy_rows
                        + [{"episode_id": 3, "scheduled_date": "2026-12-25", "slot": "evening_2000"}]
                    }
                ),
                encoding="utf8",
            )
            with patch.object(cloud_state, "publish_counter"):
                after = cloud_state.save(
                    db,
                    root,
                    persisted,
                    target_date="2026-12-25",
                    marker_path=marker_path,
                )
            self.assertEqual(after["rev"], "r3")
            self.assertEqual(json.loads(marker_path.read_text(encoding="utf8"))["rev"], "r3")

    # ------------------------------------------------------------------
    # HIGH #7: exact selected_ids, quota_exhausted_race, day-less ep run_slot
    # ------------------------------------------------------------------
    def test_high7_verify_delivery_rejects_false_green_on_selected_id(self):
        target = dt.date(2026, 12, 25)
        ep1_ok = {
            "episode_id": 1,
            "slot": "morning_0900",
            "scheduled_date": "2026-12-25",
            "status": "uploaded",
            "youtube_url": "https://youtu.be/ep1",
            "youtube_uploaded_at": "2026-12-25T09:10:00+05:30",
            "ig_media_id": "ig1",
        }
        ep2_failed = {
            "episode_id": 2,
            "slot": "evening_2000",
            "scheduled_date": "2026-12-25",
            "status": "generated",
        }
        db = Mock(channel="zinker", tracker="stickman_episodes.json")
        db.read.return_value = {"current": {"keys": ["k1"]}}
        db.blob.return_value = _make_packed_tracker("stickman_episodes.json", [ep1_ok, ep2_failed])

        with tempfile.TemporaryDirectory() as tmp:
            outcome_file = Path(tmp) / "dispatch_outcome.json"
            summary = Path(tmp) / "summary.md"
            write_dispatch_outcome(
                {
                    "channel": "zinker",
                    "mode": "catch_up",
                    "target_date": "2026-12-25",
                    "slot": "all",
                    "matched": 1,
                    "processed": 1,
                    "selected_ids": [2],
                    "skipped_reason": "",
                    "platforms": {"youtube": False, "instagram": False, "facebook": False},
                    "secret_url": "https://example.invalid/should-not-persist",
                },
                env={"DISPATCH_OUTCOME_PATH": str(outcome_file)},
            )
            saved_raw = outcome_file.read_text(encoding="utf8")
            self.assertNotIn("secret_url", saved_raw)
            self.assertNotIn("example.invalid", saved_raw)

            with (
                patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}),
                self.assertRaisesRegex(RuntimeError, r"outcome=receipt_missing.*episode_id=2"),
            ):
                cloud_state.verify_delivery(
                    db,
                    "all",
                    "",
                    target_date=target,
                    outcome_path=outcome_file,
                )
            self.assertIn("receipt_missing", summary.read_text(encoding="utf8"))

    def test_high7_quota_exhausted_race_and_bogus_quota_skip(self):
        target = dt.date(2026, 12, 25)
        full_rows = [
            {
                "episode_id": idx,
                "slot": f"slot_{idx}",
                "scheduled_date": "2026-12-25",
                "status": "uploaded",
                "youtube_url": f"https://youtu.be/zk{idx}",
                "youtube_uploaded_at": f"2026-12-25T{idx + 8:02d}:10:00+05:30",
                "ig_media_id": f"ig{idx}",
            }
            for idx in (1, 2, 3)
        ]
        db = Mock(channel="zinker", tracker="stickman_episodes.json")
        db.read.return_value = {"current": {"keys": ["k1"]}}
        db.blob.return_value = _make_packed_tracker("stickman_episodes.json", full_rows)

        with tempfile.TemporaryDirectory() as tmp:
            outcome_file = Path(tmp) / "dispatch_outcome.json"
            summary = Path(tmp) / "summary.md"
            write_dispatch_outcome(
                {
                    "channel": "zinker",
                    "mode": "catch_up",
                    "target_date": "2026-12-25",
                    "slot": "evening_2000",
                    "matched": 0,
                    "processed": 0,
                    "selected_ids": [],
                    "skipped_reason": "daily_quota_reached",
                },
                env={"DISPATCH_OUTCOME_PATH": str(outcome_file)},
            )
            buf = io.StringIO()
            with (
                patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}),
                redirect_stdout(buf),
            ):
                res = cloud_state.verify_delivery(
                    db, "evening_2000", "", target_date=target, outcome_path=outcome_file
                )
            self.assertEqual(res["outcome"], "quota_exhausted_race")
            self.assertIn("::warning::verify-delivery quota_exhausted_race", buf.getvalue())
            self.assertIn("quota_exhausted_race", summary.read_text(encoding="utf8"))

            # Bogus daily_quota_reached when only 1/3 delivered MUST still fail receipt_missing.
            db.blob.return_value = _make_packed_tracker("stickman_episodes.json", full_rows[:1])
            with self.assertRaisesRegex(RuntimeError, "outcome=receipt_missing"):
                cloud_state.verify_delivery(
                    db, "evening_2000", "", target_date=target, outcome_path=outcome_file
                )

    def test_high7_dayless_ep_only_run_slot_prior_date_delivered(self):
        target = dt.date(2026, 12, 25)
        yesterday_ok = {
            "episode_id": 42,
            "slot": "evening_2000",
            "scheduled_date": "2026-12-24",
            "status": "uploaded",
            "youtube_url": "https://youtu.be/ep42",
            "youtube_uploaded_at": "2026-12-24T20:10:00+05:30",
            "ig_media_id": "ig42",
        }
        yesterday_partial = dict(yesterday_ok, episode_id=43, ig_media_id="")
        db = Mock(channel="zinker", tracker="stickman_episodes.json")
        db.read.return_value = {"current": {"keys": ["k1"]}}
        db.blob.return_value = _make_packed_tracker(
            "stickman_episodes.json", [yesterday_ok, yesterday_partial]
        )

        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
                res = cloud_state.verify_delivery(
                    db,
                    "evening_2000",
                    "42",
                    target_date=target,
                    action="run_slot",
                    day="",
                    date="",
                    selected_ids=[42],
                    skipped_reason="",
                )
            self.assertEqual(res["outcome"], "already_delivered_prior_date")
            self.assertEqual(res["delivered_date"], "2026-12-24")

            # Direct require_delivery without allow_prior_date_for_ep stays strictly date-scoped.
            with self.assertRaisesRegex(RuntimeError, "outcome=receipt_missing"):
                require_delivery([yesterday_ok], target, "evening_2000", "42")

            # Yesterday partial episode (missing IG) still fails loudly.
            with self.assertRaisesRegex(RuntimeError, r"Missing platform receipt\(s\): instagram"):
                cloud_state.verify_delivery(
                    db,
                    "evening_2000",
                    "43",
                    target_date=target,
                    action="run_slot",
                    day="",
                    date="",
                    selected_ids=[43],
                    skipped_reason="",
                )

    def test_high7_scheduling_writes_sidecar_and_dispatch_clears_stale(self):
        class _DummyRunner(SchedulingMixin):
            def __init__(self, episodes):
                self.cfg = _fake_cfg("zinker", "ZINKER_", daily_quota=1)
                self._episodes = episodes
                self._min_gap_override = None
                self._last_upload_at = None

            def now(self):
                return dt.datetime(2026, 12, 25, 20, 10, tzinfo=IST)

            def load_episodes(self):
                return {"episodes": self._episodes}

            def _sync_episode_edits(self, state, dry_run=False):
                return None

            def _is_quota_blocked(self, ep):
                return False

            def _process_episodes_safely(self, state, selected, **kw):
                return len(selected), False

            def log_event(self, *a, **kw):
                return {}

            def flush_events(self):
                return 0

        uploaded_row = {
            "episode_id": 1,
            "slot": "morning_0900",
            "scheduled_date": "2026-12-25",
            "status": "uploaded",
            "youtube_url": "https://youtu.be/ep1",
            "youtube_uploaded_at": "2026-12-25T09:05:00+05:30",
            "ig_media_id": "ig1",
        }
        with tempfile.TemporaryDirectory() as tmp:
            outcome_file = Path(tmp) / "dispatch_outcome.json"
            with patch.dict(os.environ, {"RUNNER_TEMP": tmp}, clear=False):
                os.environ.pop("DISPATCH_OUTCOME_PATH", None)
                # dry_run must NOT write sidecar
                _DummyRunner([uploaded_row]).run_catchup(target_date="2026-12-25", dry_run=True)
                self.assertFalse(outcome_file.exists())

                # Live early-exit daily_quota_reached writes sidecar cleanly
                _DummyRunner([uploaded_row]).run_catchup(target_date="2026-12-25", slot="evening_2000")
                data = json.loads(outcome_file.read_text(encoding="utf8"))
                self.assertEqual(data["skipped_reason"], "daily_quota_reached")
                self.assertEqual(data["selected_ids"], [])

                # dispatch.main clears stale sidecar before invoking run_catchup
                seen_exists = []
                with (
                    patch.dict(
                        os.environ,
                        {
                            "INPUT_CHANNEL": "zinker",
                            "INPUT_ACTION": "run_catchup",
                            "TARGET_DATE": "2026-12-25",
                            "RUNNER_TEMP": tmp,
                        },
                    ),
                    patch.object(
                        dispatch.subprocess,
                        "run",
                        side_effect=lambda *a, **kw: seen_exists.append(outcome_file.exists()),
                    ),
                ):
                    dispatch.main()
                self.assertEqual(seen_exists, [False])

    def test_dispatch_date_flags_for_regenerate_and_create_scripts(self):
        regen = dispatch.commands(
            {
                "INPUT_CHANNEL": "zinker",
                "INPUT_ACTION": "regenerate_ep",
                "INPUT_EP": "9",
                "TARGET_DATE": "2026-12-25",
            }
        )[0]
        self.assertIn("--date", regen)
        self.assertEqual(regen[regen.index("--date") + 1], "2026-12-25")

        with patch.object(dispatch, "_topics_accepts_date", return_value=True):
            cs_yes = dispatch.commands(
                {"INPUT_CHANNEL": "zinker", "INPUT_ACTION": "create_scripts", "TARGET_DATE": "2026-12-25"}
            )[0]
            self.assertIn("--date", cs_yes)
            self.assertEqual(cs_yes[cs_yes.index("--date") + 1], "2026-12-25")

        with patch.object(dispatch, "_topics_accepts_date", return_value=False):
            cs_no = dispatch.commands(
                {"INPUT_CHANNEL": "zinker", "INPUT_ACTION": "create_scripts", "TARGET_DATE": "2026-12-25"}
            )[0]
            self.assertNotIn("--date", cs_no)

    # ------------------------------------------------------------------
    # M7 / M8 / LOW workflow assertions & scheduled.py alignment
    # ------------------------------------------------------------------
    def test_workflows_m7_m8_and_low_fixes(self):
        wf = yaml.safe_load(Path(".github/workflows/_channel_pipeline.yml").read_text(encoding="utf8"))
        steps = {s.get("name"): s for s in wf["jobs"]["run-pipeline"]["steps"]}

        verify_step = steps["Verify both platform receipts for the requested Short"]
        self.assertIn("!cancelled() &&", verify_step["if"])
        self.assertNotIn("always()", verify_step["if"])
        for env_key in ("INPUT_ACTION", "INPUT_DAY", "INPUT_DATE", "DISPATCH_OUTCOME_PATH"):
            self.assertIn(env_key, verify_step["env"])

        exec_step = steps["Execute channel pipeline action"]
        self.assertIn("DISPATCH_OUTCOME_PATH", exec_step["env"])

        ckpt_step = steps["Checkpoint Shorts before optional long and devotional preparation"]
        self.assertIn("TARGET_DATE", ckpt_step["env"])
        self.assertIn("INPUT_SCHEDULE", ckpt_step["env"])
        self.assertEqual(ckpt_step["env"]["TARGET_DATE"], steps["Save private runtime even after partial execution"]["env"]["TARGET_DATE"])

        for name in (
            "Scrub temporary secrets before private recovery",
            "Save private runtime even after partial execution",
            "Archive images on Cloudinary and preserve private Supabase receipts",
        ):
            self.assertIn("always()", steps[name]["if"])

        orig = yaml.safe_load(Path(".github/workflows/zinker_originals.yml").read_text(encoding="utf8"))
        orig_steps = {s.get("name", ""): s for s in orig["jobs"]["originals"]["steps"]}
        self.assertNotIn('if [ "$MODE" = check ]', orig_steps["Run Supabase-backed serial"]["run"])
        self.assertIn("TARGET_DATE", orig_steps["Save private runtime"]["env"])
        self.assertNotIn("INPUT_SCHEDULE", orig_steps["Save private runtime"]["env"])
        self.assertEqual(orig["jobs"]["originals"]["env"]["MODE"], "${{ inputs.mode }}")

        mig = yaml.safe_load(Path(".github/workflows/migrate_legacy_artifacts.yml").read_text(encoding="utf8"))
        for job_name in ("inspect", "migrate"):
            jsteps = mig["jobs"][job_name]["steps"]
            py_idx = next(i for i, s in enumerate(jsteps) if s.get("uses") == "actions/setup-python@v7")
            self.assertEqual(str(jsteps[py_idx]["with"]["python-version"]), "3.12")
            pip_idx = next(i for i, s in enumerate(jsteps) if "constraints-linux-py312.txt" in s.get("run", ""))
            self.assertLess(py_idx, pip_idx)

    def test_scheduled_defer_long_prep_aligned_with_dispatch(self):
        with (
            patch.dict(os.environ, {"INPUT_CHANNEL": "zinker", "TARGET_DATE": "2026-12-25"}),
            patch.object(scheduled, "scheduled_calls", return_value=[["-m", "zinker.runner", "--long-step", "--live"]]),
            patch.object(scheduled, "defer_long_prep", return_value=True),
            patch.object(scheduled, "prepare_long_script") as prep,
            patch.object(scheduled, "report") as rep,
        ):
            scheduled.main("long_step")
        prep.assert_called_once_with("zinker", target_date="2026-12-25")
        self.assertEqual(rep.call_args_list[0].args[:2], ("long_step", "deferred_to_next_slot"))
        self.assertEqual(rep.call_args_list[1].args[:2], ("Long script checkpoint", "executed"))

    # ------------------------------------------------------------------
    # M9: Sunday dow crons and bounded skew_seconds
    # ------------------------------------------------------------------
    def test_m9_parse_cron_last_fire_dow_and_skew_clamp(self):
        wed = dt.datetime(2026, 12, 30, 12, 0, tzinfo=dt.timezone.utc)
        for expr, expected in (
            ("0 0 * * 0", dt.datetime(2026, 12, 27, 0, 0, tzinfo=dt.timezone.utc)),
            ("55 15 * * 0", dt.datetime(2026, 12, 27, 15, 55, tzinfo=dt.timezone.utc)),
            ("40 17 * * 0", dt.datetime(2026, 12, 27, 17, 40, tzinfo=dt.timezone.utc)),
            ("40 17 * * 7", dt.datetime(2026, 12, 27, 17, 40, tzinfo=dt.timezone.utc)),
            ("0 9 * * 0,2", dt.datetime(2026, 12, 29, 9, 0, tzinfo=dt.timezone.utc)),
        ):
            fire_utc, fire_ist_date, lag = parse_cron_last_fire(expr, now=wed)
            self.assertEqual(fire_utc, expected, expr)
            self.assertEqual(fire_ist_date, expected.astimezone(IST).date(), expr)
            self.assertGreaterEqual(lag, 0)

        self.assertIsNone(parse_cron_last_fire("40 17 * * 8"))
        self.assertIsNone(parse_cron_last_fire("*/5 17 * * *"))

        # Huge skew_seconds is clamped to 120s so a delayed 13:30 fire at 13:35 doesn't snap to 14:30.
        delayed_now = dt.datetime(2026, 12, 25, 13, 35, tzinfo=dt.timezone.utc)
        fire_utc, _, lag = parse_cron_last_fire("30 13,14 * * *", now=delayed_now, skew_seconds=3600)
        self.assertEqual(fire_utc, dt.datetime(2026, 12, 25, 13, 30, tzinfo=dt.timezone.utc))
        self.assertEqual(lag, 5)

    # ------------------------------------------------------------------
    # M11 / M12: Cloudflare neuron constant & Zinker prefix isolation
    # ------------------------------------------------------------------
    def test_m11_m12_neurons_and_zinker_env_isolation(self):
        self.assertEqual(DEFAULT_NEURONS_PER_IMAGE, 200)
        self.assertEqual(ChannelRegistry.load("tiny_genius").quotas.cloudflare_neurons_per_image, 200)
        self.assertEqual(ChannelRegistry.load("zinker").quotas.cloudflare_neurons_per_image, 200)

        # Unprefixed PIXABAY_API_KEY and unprefixed channel_cfg must be ignored.
        unprefixed_cfg = SimpleNamespace(env_prefix="", setting=lambda k, d="": "tg-leak" if k == "PIXABAY_API_KEY" else d)
        with patch.dict(os.environ, {"PIXABAY_API_KEY": "tg-px-leak", "ZINKER_PIXABAY_API_KEY": ""}, clear=False):
            self.assertEqual(_resolve_zinker_pixabay_key(), "")
            self.assertEqual(_resolve_zinker_pixabay_key(channel_cfg=unprefixed_cfg), "")
        with patch.dict(os.environ, {"PIXABAY_API_KEY": "tg-px-leak", "ZINKER_PIXABAY_API_KEY": "zk-px-ok"}, clear=False):
            self.assertEqual(_resolve_zinker_pixabay_key(), "zk-px-ok")

        # Unprefixed WHISPER_* env vars must be ignored by zinker.config.get_whisper_settings().
        with (
            patch("zinker.config.load_zinker_env"),
            patch.dict(
                os.environ,
                {
                    "WHISPER_BACKEND": "bad-backend",
                    "WHISPER_MODEL_SIZE": "large-v3",
                    "WHISPER_DEVICE": "cuda",
                    "WHISPER_COMPUTE_TYPE": "float16",
                    "ZINKER_WHISPER_BACKEND": "",
                    "ZINKER_WHISPER_MODEL_SIZE": "",
                    "ZINKER_WHISPER_DEVICE": "",
                    "ZINKER_WHISPER_COMPUTE_TYPE": "",
                },
                clear=False,
            ),
        ):
            self.assertEqual(
                get_whisper_settings(),
                {
                    "backend": "faster-whisper",
                    "model_size": "base",
                    "device": "auto",
                    "compute_type": "int8",
                },
            )
        with (
            patch("zinker.config.load_zinker_env"),
            patch.dict(
                os.environ,
                {
                    "WHISPER_BACKEND": "bad-backend",
                    "ZINKER_WHISPER_MODEL_SIZE": "small",
                },
                clear=False,
            ),
        ):
            settings = get_whisper_settings()
            self.assertEqual(settings["backend"], "faster-whisper")
            self.assertEqual(settings["model_size"], "small")


if __name__ == "__main__":
    unittest.main()
