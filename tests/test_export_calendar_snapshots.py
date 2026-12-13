from __future__ import annotations

from datetime import datetime, timedelta
import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import export_calendar_snapshots as exporter


class ExportCalendarSnapshotsTest(unittest.TestCase):
    def test_calendar_url_diagnostics_disclose_presence_only(self):
        for value in ("short-secret", "https://user:password@example.invalid/secret-token",
                      "https://example.invalid/long-private-token-at-end", "opaque-secret-token"):
            with self.subTest(value=value):
                self.assertEqual(exporter.redacted_url(value), "configured")
        self.assertEqual(exporter.redacted_url(None), exporter.UNKNOWN)

    def test_config_read_errors_disclose_category_only(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic-secret-path.json"
            path.write_bytes(b"\xff")
            self.assertEqual(exporter.read_json(path), (None, "invalid_json"))
            with patch.object(Path, "read_text", side_effect=OSError("synthetic-secret-detail")):
                self.assertEqual(exporter.read_json(path), (None, "read_error"))

    def test_invalid_response_cannot_be_mistaken_for_empty_calendar(self):
        start = datetime.fromisoformat("2026-12-13T10:00:00+00:00")
        end = start + timedelta(days=7)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        for text in ("", "<html>Sign in</html>", "BEGIN:VCALENDAR\n",
                     "BEGIN:VCALENDAR\nBEGIN:VEVENT\nEND:VCALENDAR",
                     "BEGIN:VCALENDAR\nEND:VEVENT\nEND:VCALENDAR",
                     "BEGIN:VCALENDAR\nEND:VCALENDAR\n<html>error</html>",
                     "BEGIN:VCALENDAR\nBEGIN:VCALENDAR\nEND:VCALENDAR\nEND:VCALENDAR"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                exporter.parse_ics_events(text, source, start, end)

    def test_valid_empty_and_case_insensitive_component_markers(self):
        start = datetime.fromisoformat("2026-12-13T10:00:00+00:00")
        end = start + timedelta(days=7)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        self.assertEqual(exporter.parse_ics_events(
            "BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n", source, start, end), ([], {}))
        rows, _ = exporter.parse_ics_events(
            "begin:vcalendar\nbegin:vevent\nUID:test\nDTSTART:20261214T120000Z\nDTEND:20261214T130000Z\nend:vevent\nend:vcalendar",
            source, start, end)
        self.assertEqual([r["event_id"] for r in rows], ["test"])

    def test_export_distinguishes_failed_and_empty_sources(self):
        # Exercise the real export boundary, not only the parser. A valid empty
        # source and a failed source both have zero rows, but differ in trust.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "sources.json"
            config.write_text(json.dumps({"calendar_sources": [
                {"calendar_source_key": "fixture_failed", "mode": "inverse_blocking",
                 "calendar_id": "failed@example.invalid"},
                {"calendar_source_key": "fixture_empty", "mode": "inverse_blocking",
                 "calendar_id": "empty@example.invalid"},
            ]}), encoding="utf-8")
            audit = root / "audit"
            snapshots = root / "snapshots"
            summary_path = audit / "summary.json"
            report_path = audit / "report.md"

            def fetch(url):
                if "failed" in url:
                    return "<html>synthetic error</html>"
                return "BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n"

            with patch.multiple(exporter, CALENDAR_SOURCES_PATH=config,
                                PEOPLE_CATALOG_PATH=root / "people.json",
                                PRIVATE_CALENDAR_SECRETS_PATH=root / "secrets.json",
                                RUNTIME_SNAPSHOT_DIR=snapshots, AUDIT_DIR=audit,
                                SUMMARY_PATH=summary_path, REPORT_PATH=report_path):
                summary = exporter.export_calendar_snapshots(fetcher=fetch)
            by_id = {row["calendar_source_id"]: row for row in summary["sources"]}
            self.assertEqual(by_id["fixture_failed"]["export_status"], "failed")
            self.assertEqual(by_id["fixture_empty"]["export_status"], "ok")
            self.assertEqual(summary["total_events_exported"], 0)
            self.assertEqual(json.loads(summary_path.read_text(encoding="utf-8")), summary)
            for name, status in (("fixture_failed", "failed"), ("fixture_empty", "ok")):
                snapshot = json.loads((snapshots / (name + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(snapshot["export_status"], status)
                self.assertEqual(snapshot["event_count"], 0)
                self.assertEqual(snapshot["events"], [])

    def test_cli_rejects_missing_or_empty_source_config_without_reusing_snapshot(self):
        for raw in (None, "{", "{}", '{"calendar_sources": []}'):
            with self.subTest(raw=raw), TemporaryDirectory() as tmp:
                root = Path(tmp)
                config = root / "sources.json"
                if raw is not None:
                    config.write_text(raw, encoding="utf-8")
                snapshots = root / "snapshots"
                snapshots.mkdir()
                stale = snapshots / "old.json"
                stale.write_text('{"export_status":"ok"}', encoding="utf-8")
                audit = root / "audit"
                with patch.multiple(exporter, CALENDAR_SOURCES_PATH=config,
                                    PEOPLE_CATALOG_PATH=root / "people.json",
                                    PRIVATE_CALENDAR_SECRETS_PATH=root / "secrets.json",
                                    RUNTIME_SNAPSHOT_DIR=snapshots, AUDIT_DIR=audit,
                                    SUMMARY_PATH=audit / "summary.json", REPORT_PATH=audit / "report.md"):
                    self.assertEqual(exporter.main(), 1)
                self.assertEqual(json.loads((audit / "summary.json").read_text())["calendar_sources_found"], 0)
                self.assertEqual(stale.read_text(), '{"export_status":"ok"}')

    def test_poll_after_start_keeps_inverse_block_until_exact_end(self):
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        window_start = datetime.fromisoformat("2026-11-26T15:58:18+00:00")
        window_end = datetime.fromisoformat("2026-12-01T00:00:00+00:00")
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:ongoing
DTSTART:20261126T051500Z
DTEND:20261127T220000Z
TRANSP:OPAQUE
END:VEVENT
BEGIN:VEVENT
UID:ended
DTSTART:20261126T051500Z
DTEND:20261126T155818Z
END:VEVENT
BEGIN:VEVENT
UID:future
DTSTART:20261130T160000Z
DTEND:20261130T170000Z
END:VEVENT
END:VCALENDAR
"""
        rows, details = exporter.parse_ics_events(ics, source, window_start, window_end)
        self.assertEqual({r["event_id"] for r in rows}, {"ongoing", "future"})
        self.assertEqual(rows[0]["start"], "2026-11-26T05:15:00+00:00")
        self.assertEqual(rows[0]["end"], "2026-11-27T22:00:00+00:00")
        # Explicit availability sources retain their existing start-window behavior.
        rows, _ = exporter.parse_ics_events(ics, {**source, "mode":"explicit_availability"}, window_start, window_end)
        self.assertEqual([r["event_id"] for r in rows], ["future"])

    def test_derives_public_ics_url_from_google_calendar_cid(self) -> None:
        source = {
            "calendar_source_key": "amy_availability",
            "source_url": "https://calendar.google.com/calendar/u/1?cid=test.calendar%40group.calendar.google.com",
        }

        url, url_source = exporter.ics_url_for_source(source)

        self.assertEqual("derived_public_ics", url_source)
        self.assertEqual(
            "https://calendar.google.com/calendar/ical/test.calendar%40group.calendar.google.com/public/basic.ics",
            url,
        )

    def test_derives_public_ics_url_from_explicit_calendar_id(self) -> None:
        source = {
            "calendar_source_key": "amy_availability",
            "calendar_id": "c_94724071aa31a0063fbc48be80fdc73d76e604cad5043ff088156eb97e50be97@group.calendar.google.com",
        }

        url, url_source = exporter.ics_url_for_source(source)

        self.assertEqual("derived_public_ics_from_calendar_id", url_source)
        self.assertIn("c_94724071aa31a0063fbc48be80fdc73d76e604cad5043ff088156eb97e50be97%40group.calendar.google.com", url or "")

    def test_local_secret_overrides_public_calendar_id(self) -> None:
        source = {
            "calendar_source_key": "amy_availability",
            "calendar_id": "public@example.com",
            "local_secret_key": "amy_availability.ics_url",
        }

        url, url_source = exporter.ics_url_for_source(source, {"amy_availability": {"ics_url": "https://secret.example/basic.ics"}})

        self.assertEqual("https://secret.example/basic.ics", url)
        self.assertEqual("local_secret:amy_availability.ics_url", url_source)

    def test_parse_ics_events_keeps_events_inside_export_window(self) -> None:
        window_start = datetime(2026, 6, 1, 0, 0, 0)
        window_end = window_start + timedelta(days=60)
        source = {
            "calendar_source_key": "amy_availability",
            "source_url": "https://calendar.google.com/calendar/u/1?cid=test%40group.calendar.google.com",
            "mode": "explicit_availability",
        }
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:event-1
SUMMARY:HARD
DESCRIPTION:Private details stay in JSON only.
DTSTART:20260622T083000
DTEND:20260622T120000
LOCATION:Shipyard
STATUS:CONFIRMED
TRANSP:OPAQUE
LAST-MODIFIED:20260601T120000Z
END:VEVENT
BEGIN:VEVENT
UID:event-old
SUMMARY:HARD
DTSTART:20250101T083000
DTEND:20250101T120000
END:VEVENT
END:VCALENDAR
"""

        events, skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)

        self.assertEqual(1, len(events))
        self.assertEqual("event-1", events[0]["event_id"])
        self.assertEqual("amy_availability", events[0]["calendar_source_id"])
        self.assertEqual("google_calendar", events[0]["source_type"])
        self.assertEqual("2026-06-22T08:30:00", events[0]["start"])
        self.assertEqual("OPAQUE", events[0]["transparency"])
        self.assertEqual(1, skipped["outside_export_window"])

    def test_parse_ics_events_expands_weekly_rrule_inside_export_window(self) -> None:
        window_start = datetime(2026, 6, 19, 0, 0, 0)
        window_end = window_start + timedelta(days=60)
        source = {
            "calendar_source_key": "brian_do_not_schedule",
            "mode": "inverse_blocking",
        }
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:recurring-master
SUMMARY:Jonah to LaCrosse
DTSTART:20260622T060000
DTEND:20260622T083000
RRULE:FREQ=WEEKLY;WKST=SU;UNTIL=20260818T035959Z;BYDAY=FR,MO,TH,TU,WE
LOCATION:Wilmington
END:VEVENT
END:VCALENDAR
"""

        events, skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)

        expanded = [event for event in events if event["recurrence_source"] == "recurring_expanded_instance"]
        self.assertGreater(len(expanded), 20)
        self.assertTrue(any(event["start"].startswith("2026-08-") for event in expanded))
        self.assertTrue(all(exporter.comparable_dt(window_start) <= exporter.comparable_dt(exporter.parse_ics_datetime(event["start"]) or window_start) <= exporter.comparable_dt(window_end) for event in expanded))
        self.assertTrue(all(event["generated_from_rrule"] for event in expanded))
        self.assertEqual(0, skipped.get("rrule_parse_error:ValueError", 0))

    def test_rrule_until_limits_expansion(self) -> None:
        window_start = datetime(2026, 6, 1, 0, 0, 0)
        window_end = datetime(2026, 8, 31, 0, 0, 0)
        source = {"calendar_source_key": "test", "mode": "explicit_availability"}
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:until-test
SUMMARY:HARD
DTSTART:20260622T090000
DTEND:20260622T100000
RRULE:FREQ=DAILY;UNTIL=20260624T090000
END:VEVENT
END:VCALENDAR
"""

        events, _skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)
        expanded = [event for event in events if event["recurrence_source"] == "recurring_expanded_instance"]

        self.assertEqual(["2026-06-22T09:00:00", "2026-06-23T09:00:00", "2026-06-24T09:00:00"], [event["start"] for event in expanded])

    def test_rrule_count_limits_expansion(self) -> None:
        window_start = datetime(2026, 6, 1, 0, 0, 0)
        window_end = datetime(2026, 8, 31, 0, 0, 0)
        source = {"calendar_source_key": "test", "mode": "explicit_availability"}
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:count-test
SUMMARY:HARD
DTSTART:20260622T090000
DTEND:20260622T100000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
END:VCALENDAR
"""

        events, _skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)
        expanded = [event for event in events if event["recurrence_source"] == "recurring_expanded_instance"]

        self.assertEqual(["2026-06-22T09:00:00", "2026-06-23T09:00:00"], [event["start"] for event in expanded])

    def test_exdate_suppresses_expanded_occurrence(self) -> None:
        window_start = datetime(2026, 6, 1, 0, 0, 0)
        window_end = datetime(2026, 7, 1, 0, 0, 0)
        source = {"calendar_source_key": "test", "mode": "explicit_availability"}
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:exdate-test
SUMMARY:HARD
DTSTART:20260622T090000
DTEND:20260622T100000
RRULE:FREQ=DAILY;COUNT=3
EXDATE:20260623T090000
END:VEVENT
END:VCALENDAR
"""

        events, skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)
        expanded = [event for event in events if event["recurrence_source"] == "recurring_expanded_instance"]

        self.assertEqual(["2026-06-22T09:00:00", "2026-06-24T09:00:00"], [event["start"] for event in expanded])
        self.assertEqual(1, skipped["excluded_by_exdate"])

    def test_expanded_rrule_preserves_dtstart_dtend_duration(self) -> None:
        window_start = datetime(2026, 6, 1, 0, 0, 0)
        window_end = datetime(2026, 7, 1, 0, 0, 0)
        source = {"calendar_source_key": "test", "mode": "explicit_availability"}
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:duration-test
SUMMARY:HARD
DTSTART:20260622T090000
DTEND:20260622T113000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
END:VCALENDAR
"""

        events, _skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)
        expanded = [event for event in events if event["recurrence_source"] == "recurring_expanded_instance"]

        self.assertEqual("2026-06-23T11:30:00", expanded[1]["end"])

    def test_timezone_aware_rrule_keeps_local_wall_time(self) -> None:
        window_start = datetime(2026, 6, 1, 0, 0, 0)
        window_end = datetime(2026, 7, 1, 0, 0, 0)
        source = {"calendar_source_key": "test", "mode": "explicit_availability"}
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:tz-test
SUMMARY:HARD
DTSTART;TZID=America/New_York:20260622T090000
DTEND;TZID=America/New_York:20260622T100000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
END:VCALENDAR
"""

        events, _skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)
        expanded = [event for event in events if event["recurrence_source"] == "recurring_expanded_instance"]

        self.assertTrue(expanded[0]["start"].startswith("2026-06-22T09:00:00"))
        self.assertTrue(expanded[1]["start"].startswith("2026-06-23T09:00:00"))

    def test_recurrence_id_override_suppresses_generated_base_occurrence(self) -> None:
        window_start = datetime(2026, 6, 1, 0, 0, 0)
        window_end = datetime(2026, 7, 1, 0, 0, 0)
        source = {"calendar_source_key": "test", "mode": "explicit_availability"}
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:override-test
SUMMARY:HARD
DTSTART:20260622T090000
DTEND:20260622T100000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
BEGIN:VEVENT
UID:override-test
RECURRENCE-ID:20260623T090000
SUMMARY:HARD OVERRIDE
DTSTART:20260623T130000
DTEND:20260623T140000
END:VEVENT
END:VCALENDAR
"""

        events, skipped = exporter.parse_ics_events(ics_text, source, window_start, window_end)
        expanded = [event for event in events if event["recurrence_source"] == "recurring_expanded_instance"]
        overrides = [event for event in events if event["recurrence_source"] == "overridden_instance"]

        self.assertEqual(["2026-06-22T09:00:00"], [event["start"] for event in expanded])
        self.assertEqual(["2026-06-23T13:00:00"], [event["start"] for event in overrides])
        self.assertEqual(1, skipped["suppressed_by_recurrence_override"])


if __name__ == "__main__":
    unittest.main()

