from __future__ import annotations

from datetime import datetime, timedelta
import unittest

from scripts import export_calendar_snapshots as exporter


class ExportCalendarSnapshotsTest(unittest.TestCase):
    def test_empty_calendar_is_distinct_from_invalid_response(self):
        start = datetime.fromisoformat("2026-11-26T15:58:18+00:00")
        end = start + timedelta(days=10)
        for mode in ("inverse_blocking", "explicit_availability"):
            source = {"calendar_source_key": "fixture", "mode": mode}
            with self.subTest(mode=mode, case="empty"):
                self.assertEqual(([], {}), exporter.parse_ics_events(
                    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", source, start, end))
            with self.subTest(mode=mode, case="lowercase markers"):
                rows, _ = exporter.parse_ics_events(
                    "begin:vcalendar\nbegin:vevent\nUID:case\nDTSTART:20261127T090000Z\nDTEND:20261127T100000Z\nend:vevent\nend:vcalendar",
                    source, start, end)
                self.assertEqual(["case"], [row["event_id"] for row in rows])
            for payload in (
                "",
                "<html>Service unavailable</html>",
                "not a calendar",
                "BEGIN:VCALENDAR\nBEGIN:VEVENT\nEND:VEVENT",
                "BEGIN:VCALENDAR\nBEGIN:VEVENT\nEND:VCALENDAR",
                "BEGIN:VCALENDAR\nEND:VEVENT\nEND:VCALENDAR",
                "BEGIN:VCALENDAR\nBEGIN:VEVENT\nBEGIN:VEVENT\nEND:VEVENT\nEND:VEVENT\nEND:VCALENDAR",
                "BEGIN:VCALENDAR\nEND:VCALENDAR\nBEGIN:VCALENDAR\nEND:VCALENDAR",
            ):
                with self.subTest(mode=mode, payload=payload):
                    with self.assertRaises(ValueError):
                        exporter.parse_ics_events(payload, source, start, end)

    def test_parseable_envelope_with_lost_events_is_incomplete(self):
        start = datetime.fromisoformat("2026-11-26T00:00:00+00:00")
        end = start + timedelta(days=10)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        known = "BEGIN:VEVENT\nUID:known\nDTSTART:20261127T090000Z\nDTEND:20261127T100000Z\nEND:VEVENT\n"
        for invalid in (
            "BEGIN:VEVENT\nUID:missing-start\nEND:VEVENT\n",
            "BEGIN:VEVENT\nUID:bad-rule\nDTSTART:20261128T090000Z\nDTEND:20261128T100000Z\nRRULE:FREQ=INVALID\nEND:VEVENT\n",
            "BEGIN:VEVENT\nUID:missing-end\nDTSTART:20261128T090000Z\nRRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT\n",
        ):
            with self.subTest(invalid=invalid):
                events, skipped = exporter.parse_ics_events(
                    "BEGIN:VCALENDAR\n" + known + invalid + "END:VCALENDAR\n",
                    source, start, end)
                self.assertEqual(["known"], [row["event_id"] for row in events])
                self.assertTrue(exporter.incomplete_event_coverage(skipped))
        self.assertFalse(exporter.incomplete_event_coverage({}))
        self.assertFalse(exporter.incomplete_event_coverage({
            "outside_export_window": 1, "excluded_by_exdate": 2,
            "suppressed_by_recurrence_override": 1,
            "duplicate_generated_occurrence": 1,
        }))

    def test_inverse_orphan_override_retains_known_blocks_but_holds_free_time(self):
        start = datetime.fromisoformat("2026-11-26T00:00:00+00:00")
        end = start + timedelta(days=7)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        master = (
            "BEGIN:VEVENT\nUID:series\nDTSTART:20261101T090000Z\n"
            "DTEND:20261101T113000Z\nRRULE:FREQ=DAILY\nEND:VEVENT\n"
        )
        override = (
            "BEGIN:VEVENT\nUID:series\nRECURRENCE-ID:20261127T090000Z\n"
            "DTSTART:20261127T100000Z\nDTEND:20261127T123000Z\n"
            "STATUS:CONFIRMED\nEND:VEVENT\n"
        )
        standalone = (
            "BEGIN:VEVENT\nUID:standalone\nDTSTART:20261128T150000Z\n"
            "DTEND:20261128T160000Z\nEND:VEVENT\n"
        )
        def parse(body, mode="inverse_blocking"):
            return exporter.parse_ics_events(
                "BEGIN:VCALENDAR\n" + body + "END:VCALENDAR\n",
                {**source, "mode": mode}, start, end)
        rows, skipped = parse(override + standalone)
        self.assertEqual(2, len(rows))
        self.assertEqual(1, skipped["inverse_orphan_recurrence_override"])
        self.assertTrue(exporter.incomplete_event_coverage(skipped))
        # A master outside the window is still a valid source of recurrence.
        rows, skipped = parse(override + standalone + master)
        self.assertEqual(8, len(rows))
        self.assertFalse(exporter.incomplete_event_coverage(skipped))
        self.assertIn("2026-11-27T10:00:00+00:00", [r["start"] for r in rows])
        self.assertNotIn("2026-11-27T09:00:00+00:00", [r["start"] for r in rows])
        # Historical detached exceptions and explicit availability do not
        # trigger this narrowly scoped inverse-calendar coverage guard.
        for body, mode in (
            (override.replace("20261127", "20261102") + standalone, "inverse_blocking"),
            (override + standalone, "explicit_availability"),
            (standalone, "inverse_blocking"),
        ):
            _, skipped = parse(body, mode)
            self.assertFalse(exporter.incomplete_event_coverage(skipped))
        moved = override.replace("DTSTART:20261127", "DTSTART:20261210").replace(
            "DTEND:20261127", "DTEND:20261210")
        rows, skipped = parse(moved + standalone)
        self.assertEqual(1, len(rows))
        self.assertTrue(exporter.incomplete_event_coverage(skipped))

    def test_failed_export_cannot_create_inverse_free_time(self):
        from scripts import build_live_availability_snapshot as snapshot
        source = {
            "calendar_source_key": "fixture",
            "owner_instructor_key": "fixture",
            "mode": "inverse_blocking",
            "default_location_key": "shipyard",
            "inverse_expansion_start_datetime": "2026-07-01T00:00:00",
            "inverse_expansion_horizon_days": 1,
            "inverse_expansion_min_gap_minutes": 90,
            "inverse_expansion_require_active_appointment_container": False,
        }
        for status, events, expected_available, expected_blocked in (
            ("ok", [], 1, 0),
            ("failed", [], 0, 0),
            ("failed", [{"id": "known-block", "summary": "unavailable",
                         "start": "2026-07-01T10:00:00", "end": "2026-07-01T12:00:00"}], 0, 1),
        ):
            with self.subTest(status=status, events=len(events)):
                blocks, reasons, _ = snapshot.build_snapshot(
                    {"calendar_sources": [source]}, {}, {"courses": []},
                    {"events_by_source": {"fixture": events},
                     "source_evidence": {"fixture": {"export_status": status}}})
                self.assertEqual(expected_available, sum(b["availability_status"] == "available" for b in blocks))
                self.assertEqual(expected_blocked, sum(b["availability_status"] == "blocked" for b in blocks))
                if status == "failed":
                    self.assertIn("calendar_export_incomplete", [r["reason_code"] for r in reasons])

    def test_inverse_invalid_geometry_cannot_infer_free_time_even_if_export_ok(self):
        from scripts import build_live_availability_snapshot as snapshot
        source = {
            "calendar_source_key": "fixture", "owner_instructor_key": "fixture",
            "mode": "inverse_blocking", "default_location_key": "shipyard",
            "inverse_expansion_start_datetime": "2026-07-01T00:00:00",
            "inverse_expansion_horizon_days": 1,
            "inverse_expansion_min_gap_minutes": 90,
            "inverse_expansion_require_active_appointment_container": False,
        }
        known = {"id": "known", "summary": "unavailable",
                 "start": "2026-07-01T10:00:00", "end": "2026-07-01T12:00:00"}
        for invalid in (
            {"id": "missing-end", "start": "2026-07-01T13:00:00"},
            {"id": "bad-end", "start": "2026-07-01T13:00:00", "end": "invalid"},
            {"id": "reversed", "start": "2026-07-01T13:00:00", "end": "2026-07-01T12:00:00"},
        ):
            with self.subTest(invalid=invalid):
                blocks, reasons, _ = snapshot.build_snapshot(
                    {"calendar_sources": [source]}, {}, {"courses": []},
                    {"events_by_source": {"fixture": [known, invalid]},
                     "source_evidence": {"fixture": {"export_status": "ok"}}})
                self.assertEqual(["known"], [b["source_event_id"] for b in blocks])
                self.assertTrue(all(b["availability_status"] == "blocked" for b in blocks))
                self.assertIn("inverse_event_geometry_incomplete", [r["reason_code"] for r in reasons])

    def test_balanced_timezone_and_alarm_components(self):
        start = datetime.fromisoformat("2026-11-26T00:00:00+00:00")
        end = start + timedelta(days=10)
        ics = """BEGIN:VCALENDAR
BEGIN:VTIMEZONE
TZID:America/New_York
BEGIN:STANDARD
DTSTART:20261101T020000
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:fixture
DTSTART:20261127T090000Z
DTEND:20261127T100000Z
BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT10M
END:VALARM
END:VEVENT
END:VCALENDAR
"""
        rows, _ = exporter.parse_ics_events(ics, {"calendar_source_key": "fixture", "mode": "inverse_blocking"}, start, end)
        self.assertEqual(["fixture"], [row["event_id"] for row in rows])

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

    def test_prewindow_unknown_end_cannot_establish_inverse_coverage(self):
        start = datetime.fromisoformat("2026-11-26T10:00:00+00:00")
        end = start + timedelta(days=2)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        known = "BEGIN:VEVENT\nUID:known\nDTSTART:20261127T090000Z\nDTEND:20261127T100000Z\nEND:VEVENT\n"
        for invalid in ("", "DTEND:invalid\n", "DTEND:20261126T040000Z\n",
                        "DTEND;TZID=Not/AZone:20261126T120000\n"):
            with self.subTest(invalid=invalid):
                rows, skipped = exporter.parse_ics_events(
                    "BEGIN:VCALENDAR\n" + known + "BEGIN:VEVENT\nUID:unknown\n"
                    "DTSTART:20261126T050000Z\n" + invalid + "END:VEVENT\nEND:VCALENDAR\n",
                    source, start, end)
                self.assertEqual(["known"], [r["event_id"] for r in rows])
                self.assertEqual(1, skipped["prewindow_inverse_geometry_incomplete"])
                self.assertTrue(exporter.incomplete_event_coverage(skipped))
        for valid in ("DTEND:20261126T100000Z\n", "STATUS:CANCELLED\n"):
            rows, skipped = exporter.parse_ics_events(
                "BEGIN:VCALENDAR\n" + known + "BEGIN:VEVENT\nUID:ended\n"
                "DTSTART:20261126T050000Z\n" + valid + "END:VEVENT\nEND:VCALENDAR\n",
                source, start, end)
            self.assertEqual(["known"], [r["event_id"] for r in rows])
            self.assertFalse(exporter.incomplete_event_coverage(skipped))

    def test_unknown_timezone_is_not_assumed_local(self):
        self.assertIsNone(exporter.parse_ics_datetime("20261127T090000", {"TZID": "Not/AZone"}))
        self.assertEqual("2026-11-27T09:00:00-05:00", exporter.ics_datetime_to_iso(
            "20261127T090000", {"TZID": "America/New_York"}))
        self.assertEqual("2026-11-27T00:00:00", exporter.ics_datetime_to_iso("20261127", {"VALUE": "DATE"}))
        start = datetime.fromisoformat("2026-11-26T00:00:00+00:00")
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        for prop in ("DTSTART;TZID=Not/AZone:20261127T090000\nDTEND:20261127T100000Z\n",
                     "DTSTART:20261127T090000Z\nDTEND:20261127T100000Z\n"
                     "RECURRENCE-ID;TZID=Not/AZone:20261127T090000\n"):
            rows, skipped = exporter.parse_ics_events(
                "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:bad-zone\n" + prop + "END:VEVENT\nEND:VCALENDAR\n",
                source, start, start + timedelta(days=2))
            self.assertTrue(exporter.incomplete_event_coverage(skipped))

    def test_recurring_inverse_block_preserves_interval_across_poll_start(self):
        start = datetime.fromisoformat("2026-11-26T10:00:00+00:00")
        end = start + timedelta(days=1)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:ongoing-repeat
DTSTART:20261125T090000Z
DTEND:20261125T120000Z
RRULE:FREQ=DAILY;COUNT=3
END:VEVENT
BEGIN:VEVENT
UID:ended-repeat
DTSTART:20261125T080000Z
DTEND:20261125T100000Z
RRULE:FREQ=DAILY;COUNT=3
END:VEVENT
END:VCALENDAR
"""
        rows, skipped = exporter.parse_ics_events(ics, source, start, end)
        self.assertIn("2026-11-26T09:00:00+00:00", [r["start"] for r in rows])
        self.assertNotIn("2026-11-26T08:00:00+00:00", [r["start"] for r in rows])
        self.assertFalse(exporter.incomplete_event_coverage(skipped))
        explicit, _ = exporter.parse_ics_events(ics, {**source, "mode": "explicit_availability"}, start, end)
        self.assertTrue(explicit)
        self.assertTrue(all(exporter.comparable_dt(datetime.fromisoformat(r["start"])) >= exporter.comparable_dt(start) for r in explicit))

    def test_rdate_only_master_and_timezone_exclusion(self):
        start = datetime.fromisoformat("2026-11-26T00:00:00+00:00")
        end = start + timedelta(days=4)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:dates
DTSTART;TZID=America/New_York:20261120T090000
DTEND;TZID=America/New_York:20261120T100000
RDATE;TZID=America/New_York:20261127T090000,20261128T090000
EXDATE;TZID=America/New_York:20261127T090000
END:VEVENT
END:VCALENDAR
"""
        rows, skipped = exporter.parse_ics_events(ics, source, start, end)
        self.assertEqual(["2026-11-28T09:00:00-05:00"], [r["start"] for r in rows])
        self.assertFalse(exporter.incomplete_event_coverage(skipped))

    def test_malformed_recurrence_values_preserve_known_intervals_and_fail_coverage(self):
        start = datetime.fromisoformat("2026-11-26T00:00:00+00:00")
        end = start + timedelta(days=4)
        source = {"calendar_source_key": "fixture", "mode": "inverse_blocking"}
        for recurrence in ("RDATE:bad,20261128T090000Z",
                           "EXDATE:bad",
                           "RDATE;TZID=Not/AZone:20261128T090000",
                           "RECURRENCE-ID:bad"):
            with self.subTest(recurrence=recurrence):
                ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:known\n"
                       "DTSTART:20261127T090000Z\nDTEND:20261127T100000Z\n"
                       + recurrence + "\nEND:VEVENT\nEND:VCALENDAR\n")
                rows, skipped = exporter.parse_ics_events(ics, source, start, end)
                self.assertIn("2026-11-27T09:00:00+00:00", [r["start"] for r in rows])
                self.assertTrue(exporter.incomplete_event_coverage(skipped))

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

    def test_moved_override_outside_window_suppresses_original_instant(self):
        start = datetime.fromisoformat("2026-11-27T00:00:00+00:00")
        end = start + timedelta(days=2)
        source = {"calendar_source_key": "fixture", "mode": "explicit_availability"}
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:moved
DTSTART;TZID=America/New_York:20261127T090000
DTEND;TZID=America/New_York:20261127T100000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
BEGIN:VEVENT
UID:moved
RECURRENCE-ID:20261127T140000Z
DTSTART:20261210T140000Z
DTEND:20261210T150000Z
END:VEVENT
END:VCALENDAR
"""
        rows, skipped = exporter.parse_ics_events(ics, source, start, end)
        self.assertEqual(["2026-11-28T09:00:00-05:00"], [r["start"] for r in rows])
        self.assertEqual(1, skipped["suppressed_by_recurrence_override"])
        self.assertFalse(exporter.incomplete_event_coverage(skipped))

    def test_recurrence_keys_match_instant_not_wall_time(self):
        key = exporter.recurrence_key
        self.assertEqual(key("same", datetime.fromisoformat("2026-11-27T09:00:00-05:00")),
                         key("same", datetime.fromisoformat("2026-11-27T14:00:00+00:00")))
        self.assertNotEqual(key("same", datetime.fromisoformat("2026-11-27T09:00:00")),
                            key("same", datetime.fromisoformat("2026-11-27T09:00:00+00:00")))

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

