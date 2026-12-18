from __future__ import annotations

from datetime import datetime, timedelta
import unittest

from scripts import export_calendar_snapshots as exporter


class ExportCalendarSnapshotsTest(unittest.TestCase):
    def test_timed_dtend_recurrence_preserves_elapsed_duration_across_dst(self):
        # Both masters span a clock change, while the following occurrences
        # do not. Exact DTEND duration is not the wall-clock difference.
        for master_day, master_end, next_day, start_iso, end_iso, poll_iso in (
            ("20261101", "033000", "20261108", "2026-11-08T00:30:00-05:00",
             "2026-11-08T04:30:00-05:00", "2026-11-08T04:00:00-05:00"),
            ("20260308", "043000", "20260315", "2026-03-15T00:30:00-04:00",
             "2026-03-15T03:30:00-04:00", "2026-03-15T03:00:00-04:00"),
        ):
            for recurrence in ("RRULE:FREQ=WEEKLY;COUNT=2",
                               f"RDATE;TZID=America/New_York:{next_day}T003000"):
                for mode in ("inverse_blocking", "explicit_availability"):
                    with self.subTest(master_day=master_day, recurrence=recurrence, mode=mode):
                        ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\nSUMMARY:TRAVEL\n"
                               f"DTSTART;TZID=America/New_York:{master_day}T003000\n"
                               f"DTEND;TZID=America/New_York:{master_day}T{master_end}\n"
                               + recurrence + "\nEND:VEVENT\nEND:VCALENDAR\n")
                        source = {"calendar_source_key": "fixture", "mode": mode}
                        start, end, poll = map(datetime.fromisoformat, (start_iso, end_iso, poll_iso))
                        rows, _ = exporter.parse_ics_events(ics, source, poll, end + timedelta(hours=2))
                        self.assertEqual(1, len(rows))
                        self.assertEqual(start_iso, rows[0]["start"])
                        self.assertEqual(end_iso, rows[0]["end"])
                        rows, _ = exporter.parse_ics_events(ics, source, end, end + timedelta(hours=2))
                        self.assertEqual([], rows)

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

    def test_recurring_inverse_carry_in_and_exact_end_boundary(self):
        for properties in (
            "RRULE:FREQ=DAILY;COUNT=2",
            "RDATE:20261202T090000",
        ):
            for poll, inverse_count in (("2026-12-01T15:00:00+00:00", 2),
                                        ("2026-12-01T17:00:00+00:00", 1)):
                for mode in ("inverse_blocking", "explicit_availability"):
                    with self.subTest(properties=properties, poll=poll, mode=mode):
                        ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\nSUMMARY:HARD\n"
                               "DTSTART:20261201T090000\nDTEND:20261201T120000\n"
                               + properties + "\nEND:VEVENT\nEND:VCALENDAR\n")
                        rows, skipped = exporter.parse_ics_events(
                            ics, {"calendar_source_key": "fixture", "mode": mode},
                            datetime.fromisoformat(poll), datetime.fromisoformat("2026-12-03T00:00:00+00:00"))
                        self.assertEqual(inverse_count if mode == "inverse_blocking" else 1, len(rows))
                        if len(rows) == 2:
                            self.assertEqual("2026-12-01T09:00:00", rows[0]["start"])
                            self.assertEqual("2026-12-01T12:00:00", rows[0]["end"])

    def test_mixed_floating_and_utc_recurrence_dates_share_identity(self):
        ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\nSUMMARY:HARD\n"
               "DTSTART:20261201T090000\nDTEND:20261201T120000\n"
               "RRULE:FREQ=DAILY;COUNT=3\nRDATE:20261202T140000Z\n"
               "EXDATE:20261201T140000Z\nEND:VEVENT\nEND:VCALENDAR\n")
        for mode in ("inverse_blocking", "explicit_availability"):
            with self.subTest(mode=mode):
                rows, skipped = exporter.parse_ics_events(
                    ics, {"calendar_source_key": "fixture", "mode": mode},
                    datetime.fromisoformat("2026-12-01T00:00:00-05:00"),
                    datetime.fromisoformat("2026-12-04T00:00:00-05:00"))
                self.assertEqual(2, len(rows))
                self.assertEqual(1, skipped["excluded_by_exdate"])
                self.assertEqual(1, skipped["duplicate_generated_occurrence"])

    def test_mixed_awareness_recurring_bounds_are_uncertain_not_a_crash(self):
        ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\n"
               "DTSTART:20261201T090000\nDTEND:20261201T170000Z\n"
               "RRULE:FREQ=DAILY;COUNT=2\nEND:VEVENT\nEND:VCALENDAR\n")
        rows, skipped = exporter.parse_ics_events(
            ics, {"calendar_source_key": "fixture", "mode": "inverse_blocking"},
            datetime(2026, 12, 1), datetime(2026, 12, 4))
        self.assertEqual([], rows)
        self.assertEqual(1, skipped["recurring_mixed_bound_awareness"])

    def test_rdate_only_series_and_invalid_recurrence_values(self):
        start = datetime(2026, 7, 1)
        end = datetime(2026, 7, 5)
        for mode in ("inverse_blocking", "explicit_availability"):
            for properties, expected, reason in (
                ("RDATE:20260703T090000\nEXDATE:20260702T090000", ["01", "03"], None),
                ("RDATE:20260703T090000,invalid", ["01", "03"], "invalid_recurrence_value:RDATE"),
                ("RDATE:20260703T090000\nEXDATE:20260701T090000,invalid", ["01", "03"], "invalid_recurrence_value:EXDATE"),
                ("RDATE;TZID=Fixture/Unknown:20260703T090000", ["01"], "invalid_recurrence_value:RDATE"),
            ):
                with self.subTest(mode=mode, properties=properties):
                    ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\nSUMMARY:HARD\n"
                           "DTSTART:20260701T090000\nDTEND:20260701T120000\n"
                           + properties + "\nEND:VEVENT\nEND:VCALENDAR\n")
                    rows, skipped = exporter.parse_ics_events(
                        ics, {"calendar_source_key": "fixture", "mode": mode}, start, end
                    )
                    self.assertEqual(expected, [row["start"][8:10] for row in rows])
                    self.assertTrue(all(row["generated_from_rrule"] for row in rows))
                    if reason:
                        self.assertEqual(1, skipped[reason])
                        self.assertTrue(all(row.get("recurrence_revision_conflict") for row in rows))
                    else:
                        self.assertFalse(any(row.get("recurrence_revision_conflict") for row in rows))

    def test_unproven_carry_in_is_not_ordinary_outside_window(self):
        for mode in ("inverse_blocking", "explicit_availability"):
            for bounds in ("DTEND:invalid", "DURATION:PT48H", "DTEND:20260629T090000"):
                with self.subTest(mode=mode, bounds=bounds):
                    ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\nSUMMARY:HARD\n"
                           "DTSTART:20260630T090000\n" + bounds + "\nEND:VEVENT\nEND:VCALENDAR\n")
                    rows, skipped = exporter.parse_ics_events(
                        ics, {"calendar_source_key": "fixture", "mode": mode},
                        datetime(2026, 7, 1), datetime(2026, 7, 5)
                    )
                    self.assertEqual([], rows)
                    self.assertEqual(1, skipped["invalid_active_event_bounds"])
                    self.assertEqual(0, skipped.get("outside_export_window", 0))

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


    def test_utc_override_matches_local_start_in_split_series(self) -> None:
        source = {"calendar_source_key": "test", "mode": "inverse_blocking"}
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:prior-parent
DTSTART;TZID=America/New_York:20260819T150000
DTEND;TZID=America/New_York:20260819T173000
RRULE:FREQ=WEEKLY;UNTIL=20260820T035959Z;BYDAY=MO,TU,WE,TH,FR
END:VEVENT
BEGIN:VEVENT
UID:current-parent
DTSTART;TZID=America/New_York:20260820T150000
DTEND;TZID=America/New_York:20260820T173000
RRULE:FREQ=WEEKLY;UNTIL=20270527T035959Z;BYDAY=MO,TU,WE,TH,FR
END:VEVENT
BEGIN:VEVENT
UID:current-parent
RECURRENCE-ID:20261210T200000Z
DTSTART:20261210T223000Z
DTEND:20261210T224500Z
END:VEVENT
END:VCALENDAR
"""
        events, skipped = exporter.parse_ics_events(
            ics, source, datetime(2026, 12, 10), datetime(2026, 12, 17)
        )
        self.assertEqual(
            [
                ("2026-12-10T22:30:00+00:00", "2026-12-10T22:45:00+00:00"),
                ("2026-12-11T15:00:00-05:00", "2026-12-11T17:30:00-05:00"),
                ("2026-12-14T15:00:00-05:00", "2026-12-14T17:30:00-05:00"),
                ("2026-12-15T15:00:00-05:00", "2026-12-15T17:30:00-05:00"),
                ("2026-12-16T15:00:00-05:00", "2026-12-16T17:30:00-05:00"),
            ],
            [(event["start"], event["end"]) for event in events],
        )
        self.assertEqual(1, skipped["suppressed_by_recurrence_override"])


    def test_timezone_qualified_recurrence_exclusion_and_addition(self) -> None:
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:tz-exception
DTSTART;TZID=America/New_York:20260622T090000
DTEND;TZID=America/New_York:20260622T100000
RRULE:FREQ=DAILY;COUNT=3
EXDATE;TZID=America/New_York:20260623T090000
RDATE;TZID=America/New_York:20260625T090000
END:VEVENT
END:VCALENDAR
"""
        events, skipped = exporter.parse_ics_events(
            ics, {"calendar_source_key": "test", "mode": "explicit_availability"},
            datetime(2026, 6, 1), datetime(2026, 7, 1),
        )
        self.assertEqual(
            ["2026-06-22T09:00:00-04:00", "2026-06-24T09:00:00-04:00",
             "2026-06-25T09:00:00-04:00"],
            [event["start"] for event in events],
        )
        self.assertEqual(1, skipped["excluded_by_exdate"])

    def test_outside_window_replacement_and_startless_cancellation(self) -> None:
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:move-out
DTSTART;TZID=America/New_York:20260622T090000
DTEND;TZID=America/New_York:20260622T100000
RRULE:FREQ=DAILY;COUNT=3
END:VEVENT
BEGIN:VEVENT
UID:move-out
RECURRENCE-ID:20260623T130000Z
DTSTART:20260702T130000Z
DTEND:20260702T140000Z
END:VEVENT
BEGIN:VEVENT
UID:move-out
RECURRENCE-ID:20260624T130000Z
STATUS:CANCELLED
END:VEVENT
END:VCALENDAR
"""
        events, skipped = exporter.parse_ics_events(
            ics, {"calendar_source_key": "test", "mode": "explicit_availability"},
            datetime(2026, 6, 1), datetime(2026, 7, 1),
        )
        self.assertEqual(["2026-06-22T09:00:00-04:00"], [event["start"] for event in events])
        self.assertEqual(2, skipped["suppressed_by_recurrence_override"])


    def test_dual_active_revision_conflict_preserves_master_and_blocks_replacements(self):
        master = """BEGIN:VEVENT
UID:synthetic-series
DTSTART;TZID=America/New_York:20261101T090000
DTEND;TZID=America/New_York:20261101T100000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
"""
        a = """BEGIN:VEVENT
UID:synthetic-series
RECURRENCE-ID:20261102T140000Z
DTSTART:20261102T150000Z
DTEND:20261102T160000Z
TRANSP:TRANSPARENT
END:VEVENT
"""
        b = a.replace("20261102T150000Z", "20261102T170000Z").replace("20261102T160000Z", "20261102T180000Z")
        independent = """BEGIN:VEVENT
UID:independent
DTSTART:20261102T190000Z
DTEND:20261102T200000Z
END:VEVENT
"""
        for mode in ("inverse_blocking", "explicit_availability"):
            for revisions in (a+b, b+a, a+b.replace("20261102T170000Z", "20261202T170000Z").replace("20261102T180000Z", "20261202T180000Z")):
                with self.subTest(mode=mode, revisions=revisions):
                    rows, skipped = exporter.parse_ics_events(
                        "BEGIN:VCALENDAR\n"+master+revisions+independent+"END:VCALENDAR\n",
                        {"calendar_source_key":"fixture", "mode":mode},
                        datetime(2026,11,1), datetime(2026,11,4))
                    self.assertEqual(1, skipped["conflicting_recurrence_revisions"])
                    affected = [r for r in rows if r.get("recurrence_revision_conflict")]
                    self.assertIn("2026-11-02T09:00:00-05:00", [r["start"] for r in affected])
                    self.assertIn("2026-11-02T15:00:00+00:00", [r["start"] for r in affected])
                    self.assertEqual(1, len([r for r in rows if r["event_id"] == "independent" and not r.get("recurrence_revision_conflict")]))
                    from scripts import build_live_availability_snapshot as availability
                    for event in affected:
                        block = availability.normalize_event_block({"calendar_source_key":"fixture","mode":mode}, event, None, {})
                        self.assertIsNotNone(block)
                        self.assertEqual("blocked", block["availability_status"])

    def test_identical_active_revision_is_not_conflicting(self):
        event = """BEGIN:VEVENT
UID:duplicate
RECURRENCE-ID:20261102T140000Z
DTSTART:20261102T150000Z
DTEND:20261102T160000Z
END:VEVENT
"""
        rows, skipped = exporter.parse_ics_events(
            "BEGIN:VCALENDAR\n"+event+event+"END:VCALENDAR\n",
            {"calendar_source_key":"fixture","mode":"explicit_availability"},
            datetime(2026,11,1),datetime(2026,11,4))
        self.assertEqual(1,len(rows))
        self.assertFalse(rows[0].get("recurrence_revision_conflict",False))
        self.assertNotIn("conflicting_recurrence_revisions",skipped)

    def test_unsupported_recurrence_identity_cannot_release_master(self):
        master = """BEGIN:VEVENT
UID:series
DTSTART:20261102T140000Z
DTEND:20261102T150000Z
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
"""
        replacement = """BEGIN:VEVENT
UID:series
RECURRENCE-ID%s
DTSTART:20261102T160000Z
DTEND:20261102T170000Z
END:VEVENT
"""
        for identity in (":not-a-date",";RANGE=THISANDFUTURE:20261102T140000Z"):
            with self.subTest(identity=identity):
                rows, skipped = exporter.parse_ics_events(
                    "BEGIN:VCALENDAR\n"+master+(replacement % identity)+"END:VCALENDAR\n",
                    {"calendar_source_key":"fixture","mode":"explicit_availability"},
                    datetime(2026,11,1),datetime(2026,11,4))
                self.assertEqual(1,skipped["unresolved_recurrence_revision_identity"])
                self.assertEqual(3,len(rows))
                self.assertTrue(all(r.get("recurrence_revision_conflict") for r in rows))



    def test_conflicting_revisions_cannot_suppress_original_by_start_or_exdate(self):
        master = """BEGIN:VEVENT
UID:series
DTSTART:20261102T140000Z
DTEND:20261102T170000Z
RRULE:FREQ=DAILY;COUNT=2
%sEND:VEVENT
"""
        short = """BEGIN:VEVENT
UID:series
RECURRENCE-ID:20261102T140000Z
DTSTART:20261102T140000Z
DTEND:20261102T143000Z
END:VEVENT
"""
        moved = short.replace("DTSTART:20261102T140000Z", "DTSTART:20261102T180000Z").replace("DTEND:20261102T143000Z", "DTEND:20261102T190000Z")
        tombstone = """BEGIN:VEVENT
UID:series
RECURRENCE-ID:20261102T140000Z
STATUS:CANCELLED
END:VEVENT
"""
        independent = """BEGIN:VEVENT
UID:independent
DTSTART:20261102T200000Z
DTEND:20261102T210000Z
END:VEVENT
"""
        for mode in ("inverse_blocking", "explicit_availability"):
            for second in (moved, tombstone):
                for exclusion in ("", "EXDATE:20261102T140000Z\n"):
                    for revisions in (short + second, second + short):
                        with self.subTest(mode=mode, second=second, exclusion=exclusion, revisions=revisions):
                            rows, skipped = exporter.parse_ics_events(
                                "BEGIN:VCALENDAR\n" + (master % exclusion) + revisions + independent + "END:VCALENDAR\n",
                                {"calendar_source_key": "fixture", "mode": mode},
                                datetime(2026, 11, 2), datetime(2026, 11, 4))
                            self.assertEqual(1, skipped["conflicting_recurrence_revisions"])
                            original = [r for r in rows if r.get("generated_from_rrule")
                                        and r["start"] == "2026-11-02T14:00:00+00:00"]
                            self.assertEqual(1, len(original))
                            self.assertEqual("2026-11-02T17:00:00+00:00", original[0]["end"])
                            self.assertTrue(original[0]["recurrence_revision_conflict"])
                            other = [r for r in rows if r.get("generated_from_rrule")
                                     and r["start"] == "2026-11-03T14:00:00+00:00"]
                            self.assertEqual(1, len(other))
                            self.assertFalse(other[0].get("recurrence_revision_conflict", False))
                            self.assertEqual(1, len([r for r in rows if r["event_id"] == "independent"]))
        # A clean single replacement continues to suppress only its own master.
        rows, skipped = exporter.parse_ics_events(
            "BEGIN:VCALENDAR\n" + (master % "") + short + independent + "END:VCALENDAR\n",
            {"calendar_source_key": "fixture", "mode": "inverse_blocking"},
            datetime(2026, 11, 2), datetime(2026, 11, 4))
        self.assertEqual(1, skipped["suppressed_by_recurrence_override"])
        self.assertNotIn("conflicting_recurrence_revisions", skipped)
        self.assertFalse(any(r.get("generated_from_rrule") and
                             r["start"] == "2026-11-02T14:00:00+00:00" for r in rows))


    def test_invalid_active_replacement_cannot_release_original(self):
        master = "BEGIN:VEVENT\nUID:series\nDTSTART:20261102T140000Z\nDTEND:20261102T170000Z\nRRULE:FREQ=DAILY;COUNT=2\n%sEND:VEVENT\n"
        override = "BEGIN:VEVENT\nUID:series\nRECURRENCE-ID:20261102T140000Z\n%sEND:VEVENT\n"
        independent = "BEGIN:VEVENT\nUID:independent\nDTSTART:20261102T200000Z\nDTEND:20261102T210000Z\nEND:VEVENT\n"
        valid = "DTSTART:20261102T140000Z\nDTEND:20261102T143000Z\n"
        invalid = (
            "DTEND:20261102T143000Z\n",
            "DTSTART:not-a-date\nDTEND:20261102T143000Z\n",
            "DTSTART:20261102T140000Z\n",
            "DTSTART:20261102T140000Z\nDTEND:not-a-date\n",
            "DTSTART:20261102T140000Z\nDTEND:20261102T130000Z\n",
            "DTSTART:20261102T140000Z\nDTEND:20261102T140000Z\n",
        )
        for mode in ("inverse_blocking", "explicit_availability"):
            for bounds in invalid:
                for companion in ("", override % valid, override % "STATUS:CANCELLED\n"):
                    for exclusion in ("", "EXDATE:20261102T140000Z\n"):
                        with self.subTest(mode=mode, bounds=bounds, companion=companion, exclusion=exclusion):
                            rows, skipped = exporter.parse_ics_events(
                                "BEGIN:VCALENDAR\n" + (master % exclusion) + companion
                                + (override % bounds) + independent + "END:VCALENDAR\n",
                                {"calendar_source_key": "fixture", "mode": mode},
                                datetime(2026, 11, 2), datetime(2026, 11, 4))
                            self.assertEqual(1, skipped["invalid_active_recurrence_bounds"])
                            original = [r for r in rows if r.get("generated_from_rrule")
                                        and r["start"] == "2026-11-02T14:00:00+00:00"]
                            self.assertEqual(1, len(original))
                            self.assertEqual("2026-11-02T17:00:00+00:00", original[0]["end"])
                            self.assertTrue(original[0]["recurrence_revision_conflict"])
                            self.assertEqual(1, len([r for r in rows if r["event_id"] == "independent"]))
                            other = [r for r in rows if r.get("generated_from_rrule")
                                     and r["start"] == "2026-11-03T14:00:00+00:00"]
                            self.assertEqual(1, len(other))
                            self.assertFalse(other[0].get("recurrence_revision_conflict", False))
        rows, skipped = exporter.parse_ics_events(
            "BEGIN:VCALENDAR\n" + (master % "") + (override % valid) + "END:VCALENDAR\n",
            {"calendar_source_key": "fixture", "mode": "inverse_blocking"},
            datetime(2026, 11, 2), datetime(2026, 11, 4))
        self.assertNotIn("invalid_active_recurrence_bounds", skipped)
        self.assertEqual(1, skipped["suppressed_by_recurrence_override"])

if __name__ == "__main__":
    unittest.main()

