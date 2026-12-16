import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from analyze import summarize

BASE = Path(__file__).resolve().parent


class ActivationAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((BASE / "fixtures/windows.json").read_text())

    def test_hand_counted_totals_and_windows(self):
        report = summarize(BASE / "fixtures/appointments.csv", self.config)
        rows = report["windows"]
        self.assertEqual([(r["eligible"], r["activated"]) for r in rows], [(6, 3), (8, 6), (5, 3)])
        self.assertEqual([r["rate_percent"] for r in rows], [50.0, 75.0, 60.0])
        self.assertEqual(rows[2]["incomplete_observation"], 1)
        self.assertEqual(report["duplicate_input_rows"], 1)
        for row in rows:
            self.assertEqual(row["eligible"], row["activated"] + row["no_selection"] + row["no_confirmation"])

    def write_fixture(self, events, directory):
        path = Path(directory) / "events.csv"
        with path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["event_id", "entrant", "kind", "at"])
            writer.writerows(events)
        return path

    def test_boundary_and_ordering(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_fixture([
                ("c", "a", "confirm", "2026-11-03T16:00:00Z"),
                ("s", "a", "start", "2026-11-03T10:00:00Z"),
                ("s2", "a", "start", "2026-11-10T10:00:00Z"),
                ("x", "a", "select", "2026-11-03T11:00:00Z"),
                ("invalid", "b", "confirm", "2026-11-03T10:10:00Z"),
                ("s3", "b", "start", "2026-11-03T10:00:00Z"),
                ("x3", "b", "select", "2026-11-03T11:30:00Z"),
            ], directory)
            rows = summarize(path, self.config)["windows"]
        self.assertEqual((rows[0]["eligible"], rows[0]["activated"]), (2, 1))
        self.assertEqual(rows[0]["median_completion_minutes"], 360.0)
        self.assertEqual(rows[0]["no_confirmation"], 1)
        self.assertEqual(rows[1]["eligible"], 0)
        self.assertIsNone(rows[1]["rate_percent"])

    def test_conflicting_duplicates_are_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_fixture([
                ("same", "a", "start", "2026-11-03T10:00:00Z"),
                ("same", "b", "start", "2026-11-03T10:00:00Z"),
            ], directory)
            with self.assertRaisesRegex(ValueError, "Conflicting event ID"):
                summarize(path, self.config)

    def test_incomplete_window_with_early_confirmation_stays_out(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_fixture([
                ("s", "a", "start", "2026-11-21T10:00:00Z"),
                ("x", "a", "select", "2026-11-21T10:05:00Z"),
                ("c", "a", "confirm", "2026-11-21T11:30:00Z"),
            ], directory)
            row = summarize(path, self.config)["windows"][2]
        self.assertEqual((row["eligible"], row["activated"], row["incomplete_observation"]), (0, 0, 1))

    def test_csv_output_has_numeric_interval_columns(self):
        result = subprocess.run(
            [sys.executable, "-B", str(BASE / "analyze.py"), str(BASE / "fixtures/appointments.csv"),
             str(BASE / "fixtures/windows.json"), "--csv"],
            capture_output=True, text=True, check=True,
        )
        rows = list(csv.DictReader(result.stdout.splitlines()))
        self.assertEqual([row["window"] for row in rows], ["Baseline", "Reminder", "Revised reminder"])
        self.assertEqual((rows[0]["wilson_95_low"], rows[0]["wilson_95_high"]), ("18.8", "81.2"))
        self.assertNotIn("wilson_95_percent", rows[0])

    def test_overlapping_windows_are_invalid(self):
        self.config["windows"][1]["start"] = "2026-11-07T00:00:00Z"
        with self.assertRaisesRegex(ValueError, "non-overlapping"):
            summarize(BASE / "fixtures/appointments.csv", self.config)


if __name__ == "__main__":
    unittest.main()
