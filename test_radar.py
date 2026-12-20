import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from rbx import keywords, report, discovery


class RadarTest(unittest.TestCase):
    def test_search_failed_and_next_query_rotates(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Mock()
            client.search.side_effect = RuntimeError("HTTP 429")
            row = keywords.capture(Path(tmp), client)
            self.assertEqual(row["status"], "HTTP 429")
            self.assertEqual(keywords.choose([row]), keywords.QUERIES[1])
            client.search.assert_called_once_with(keywords.QUERIES[0], max_pages=1)

    def test_dedup_and_id(self):
        item = dict(rootPlaceId=42, universeId=2, name="Bus", playerCount=123)
        self.assertEqual(keywords.clean([item, item, dict(item, rootPlaceId=1, isSponsored=True),
                                         dict(item, rootPlaceId=0)]), {"42":["Bus",123]})

    def test_daily_archive_and_missing_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t = dt.datetime(2026,12,19,12,tzinfo=report.UTC)
            def run(hours, n):
                discovery.record({1:("Big game", 50000), 2:("Riser",n)},
                                 t+dt.timedelta(hours=hours), root/"rolimons", 2)
                report.generate(root,root/"reports")
                return (root/"reports/latest.md").read_text(encoding="utf8")
            first = run(0, 500)
            self.assertIn("Growth is unavailable", first)
            self.assertEqual(first, run(1, 500))
            day2 = run(24, 1100)
            self.assertIn("1 breakouts", day2)
            self.assertIn("50,000", day2)
            self.assertEqual(first, (root/"reports/2026-12-19.md").read_text(encoding="utf8"))

    def test_missing_zero_and_repeated_observations(self):
        self.assertFalse(report.breakout(None, 5000))
        self.assertFalse(report.breakout(0, 5000))
        self.assertTrue(report.breakout(500, 1000))
        rows = [(i*3600, {"1": 500 if i<24 else 1200}) for i in range(27)]
        out = report.render({"1":"Test"}, rows, [])
        self.assertIn("Too few distinct", out)

    def test_queries_available_to_ideas_and_summary(self):
        names = {str(i): f"Horror {i}" for i in range(3)}
        rows = [(1, dict.fromkeys(names, 100)), (86401, dict.fromkeys(names, 200))]
        query = dict(query="co op horror", at=86401, games={"55": ["New horror", 86]})
        text = report.render(names, rows, iter([query]))
        self.assertIn("Search also found 1", text)
        self.assertIn("1 of 1 attempts", text)
        self.assertIn("New horror", text)
