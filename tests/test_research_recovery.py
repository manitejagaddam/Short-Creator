import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.ci.watchdog import delivery_health
from core.generation import research
from tinygenius import long_episode


@patch.dict(os.environ, LONG_RESEARCH_FALLBACK="1")
class ResearchTests(unittest.TestCase):
    def test_empty_search_verified_cache_and_expiry(self):
        quotes = [
            [
                "The telescope gathers light from distant stars.",
                "Its lens forms a tiny image.",
            ],
            [
                "The Moon reflects sunlight toward Earth.",
                "The Moon orbits Earth every month.",
            ],
        ]
        rows = [
            dict(href=f"https://source{i}.org/page", body=" ".join(pair))
            for i, pair in enumerate(quotes)
        ]
        ask = Mock(
            return_value=[
                dict(source=i, quote=q, claim=q)
                for i, pair in enumerate(quotes)
                for q in pair
            ]
        )
        outline = {"queries": ["Moon telescope"]}
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(research, "CACHE", Path(tmp) / "cache.json"),
            patch.object(long_episode, "ddg_text", return_value=[]) as search,
            patch.object(research, "secondary_sources", return_value=rows) as fallback,
        ):
            self.assertEqual(len(long_episode.verify_facts(outline, ask)), 4)
            search.reset_mock()
            self.assertEqual(len(long_episode.verify_facts(outline, ask)), 4)
            search.assert_not_called()
            fallback.assert_called_once()
            entries = json.loads(research.CACHE.read_text())
            key = next(iter(entries))
            self.assertEqual(research.cached(key, entries[key]["time"] + 86400), [])

    def test_same_publisher_still_defers(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(research, "CACHE", Path(tmp) / "cache.json"),
            patch.object(long_episode, "ddg_text", return_value=[]),
            patch.object(
                research,
                "secondary_sources",
                return_value=[
                    dict(href="https://example.org/a", body="The Moon orbits Earth."),
                    dict(href="https://example.org/b", body="Sunlight reaches Earth."),
                ],
            ),
        ):
            ask = Mock()
            with self.assertRaisesRegex(ValueError, "Not enough independent"):
                long_episode.verify_facts({"queries": ["Moon"]}, ask)
            ask.assert_not_called()
            self.assertFalse(research.CACHE.exists())

    def test_redirects_and_citations(self):
        self.assertEqual(
            research.result_url(
                "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa"
            ),
            "https://example.org/a",
        )
        for bad in (
            "http://example.org",
            "https://news.google.com/a",
            "https://user@example.org",
            "https://127.0.0.1/",
            "https://example.org:9999/a",
        ):
            self.assertFalse(research.result_url(bad))

        def get(url, params=None):
            if "w/api.php" in url:
                return json.dumps(
                    {
                        "query": {
                            "pages": {
                                "1": {
                                    "fullurl": "https://en.wikipedia.org/wiki/Moon",
                                    "extract": "The Moon orbits Earth.",
                                    "extlinks": [
                                        {"*": "https://example.org/unknown"},
                                        {"*": "https://science.nasa.gov/moon/"},
                                    ],
                                }
                            }
                        }
                    }
                ).encode()
            if "science.nasa.gov" in url:
                return b"<p>The Moon reflects sunlight and travels around Earth in an orbit that changes over time.</p>"
            return b""

        with patch.object(research, "_get", side_effect=get) as fetch:
            rows = research.secondary_sources("Moon", [])
            self.assertEqual(len(rows), 2)
            self.assertFalse(
                any("example.org" in call.args[0] for call in fetch.call_args_list)
            )


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.current = dict(
            complete=False, missing_slots=[], recovering_slots=["morning"]
        )
        self.report = dict(
            target_date="today",
            previous_date="prior",
            status="unhealthy",
            days={
                "today": self.current,
                "prior": dict(complete=True, missing_slots=[]),
            },
            delivery_state="ok",
            issues=["today: slot run 42 failure"],
        )

    def test_grace_and_overdue(self):
        self.assertEqual(delivery_health(self.report)["status"], "recovering")
        self.current.update(recovering_slots=[], missing_slots=["morning"])
        self.assertEqual(delivery_health(self.report)["status"], "unhealthy")
        self.report.update(delivery_state="secrets_missing", issues=[])
        self.assertEqual(delivery_health(self.report)["status"], "degraded")

    def test_historical_and_optional(self):
        self.current.update(recovering_slots=[])
        self.report.update(
            issues=[
                "prior: slot run 42 failure",
                "today: continue-on-error step failed: Prepare long script",
                "diagnostics deferral: module=core.ci.dispatch run=42/1 exit=1",
            ],
            diagnostics_deferrals=[dict(date="prior", run_id=42, attempt=1)],
        )
        self.assertEqual(delivery_health(self.report)["status"], "warning")
        self.report["issues"].append("today: create_scripts run 93 failure")
        self.assertEqual(delivery_health(self.report)["status"], "unhealthy")
        self.current.update(complete=True)
        self.assertEqual(delivery_health(self.report)["status"], "warning")
