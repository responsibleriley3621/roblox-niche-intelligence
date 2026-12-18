import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from rbx.discovery import record


class DiscoveryTest(unittest.TestCase):
    def test_identity_missing_zero_and_invalid_responses(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            t = dt.datetime(2026, 12, 17, 23, tzinfo=dt.timezone.utc)
            def save(games, hours):
                record(games, t + dt.timedelta(hours=hours), root, minimum=2)
            save({11: ("First", 500), 12: ("Second", 0)}, 0)
            save({13: ("New", 200), 11: ("Renamed", 300)}, 1)
            files = sorted(root.glob("*.jsonl"))
            self.assertEqual([json.loads(f.read_text())[1] for f in files], [[500, 0], [300, None, 200]])
            index = root / "index.json"
            saved = index.read_bytes()
            self.assertEqual(json.loads(saved)["places"], [["11","Renamed"],["12","Second"],["13","New"]])
            with self.assertRaises(ValueError):
                save({}, 2)
            with self.assertRaises(ValueError):
                save({11: ("First", 1), 12: ("Bad", -1)}, 2)
            with self.assertRaises(ValueError):
                save({11: ("First", 1), 12: ("Second", 1)}, 1)
            self.assertEqual(index.read_bytes(), saved)
            self.assertEqual(len(files[-1].read_text().splitlines()), 1)
