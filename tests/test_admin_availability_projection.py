import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import publish_admin_availability as publisher


class AdminAvailabilityProjectionTest(unittest.TestCase):
    def test_minimal_projection_preserves_intervals(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshots = root / "snapshots"
            snapshots.mkdir()
            config = root / "config.json"
            output = root / "output.json"
            start, end = "2027-01-01T10:00:00-05:00", "2027-01-01T11:00:00-05:00"
            for key, mode in (("busy", "inverse_google_calendar"), ("explicit", "explicit_availability")):
                (snapshots / (key + ".json")).write_text(json.dumps({
                    "calendar_source_id": key, "source_type": mode,
                    "generated_at": "2026-12-26T11:00:00Z", "export_status": "ok",
                    "events": [{"start": start, "end": end, "status": "confirmed",
                                "title": "SYNTHETIC_TITLE", "summary": "SYNTHETIC_SUMMARY",
                                "location": "SYNTHETIC_LOCATION",
                                "raw_properties": {"summary": "SYNTHETIC_RAW"}}]
                }), encoding="utf-8")
            config.write_text(json.dumps({"calendar_sources": [
                {"calendar_source_key": key, "active": True,
                 "calendar_mode": mode, "instructor_key": "synthetic-instructor"}
                for key, mode in (("busy", "inverse_google_calendar"),
                                  ("explicit", "explicit_availability"))
            ]}), encoding="utf-8")
            with patch.multiple(publisher, SNAPSHOT_DIR=snapshots,
                                CALENDAR_SOURCES=config, OUTPUT=output):
                self.assertEqual(publisher.main(), 0)
            raw = output.read_text(encoding="utf-8")
            self.assertNotIn("SYNTHETIC_", raw)
            result = json.loads(raw)
            self.assertEqual(len(result["events"]), 2)
            self.assertEqual({row["title"] for row in result["events"]}, {"Busy", "Calendar event"})
            for row in result["events"]:
                self.assertEqual((row["start"], row["end"], row["status"]),
                                 (start, end, "confirmed"))
                self.assertEqual(row["location"], "")
                self.assertEqual(row["instructor_key"], "synthetic-instructor")
            self.assertEqual({row["event_count"] for row in result["sources"]}, {1})


if __name__ == "__main__":
    unittest.main()
