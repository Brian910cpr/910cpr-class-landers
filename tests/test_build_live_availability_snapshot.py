from __future__ import annotations

from datetime import datetime, timedelta
import json
import tempfile
from pathlib import Path
import unittest

from scripts import build_live_availability_snapshot as snapshot
from scripts import export_calendar_snapshots as exporter


class LiveAvailabilitySnapshotTest(unittest.TestCase):
    def test_prospective_wall_clock_offer_veto_even_inside_long_positive_window(self):
        from unittest.mock import patch
        from scripts import block_start_time_selector as selector
        for day, bad_starts, good_starts in (
            ("2026-03-08", ("01:30", "02:00", "02:30"), ("00:00", "03:00")),
            ("2026-11-01", ("00:30", "01:00", "01:30"), ("00:00", "02:00")),
        ):
            for mode in ("inverse_blocking", "explicit_availability"):
                with self.subTest(day=day, mode=mode):
                    source = {
                        "calendar_source_key": "fixture", "owner_instructor_key": "fixture",
                        "mode": mode, "default_location_key": "shipyard",
                        "inverse_expansion_start_datetime": day + "T00:00:00",
                        "inverse_expansion_horizon_days": 1,
                        "inverse_expansion_min_gap_minutes": 30,
                        "inverse_expansion_require_active_appointment_container": False,
                    }
                    people = {"people": [{"person_id": "fixture", "display_name": "Fixture Instructor"}]}
                    events = [] if mode == "inverse_blocking" else [
                        {"start": day + "T00:00:00", "end": day + "T06:00:00", "summary": "Availability"}]
                    blocks, _, _ = snapshot.build_snapshot(
                        {"calendar_sources": [source]}, people, {"courses": []},
                        {"events_by_source": {"fixture": events}})
                    available = [b for b in blocks if b["availability_status"] == "available"]
                    self.assertTrue(available)
                    def offer(start, duration=30):
                        finish = datetime.fromisoformat(day + "T" + start) + timedelta(minutes=duration)
                        return {"date": day, "startTime": start, "durationMinutes": duration,
                                "schedulerConsumptionEnd": finish.strftime("%H:%M"),
                                "location": available[0]["location_name"],
                                "instructor": "Fixture Instructor", "courseName": "Synthetic BLS",
                                "courseId": "fixture", "displayDate": day, "displayStartTime": start,
                                "availabilityBlockId": "fixture", "availabilityWindow": "00:00-06:00"}
                    bad = [offer(t) for t in bad_starts] + [offer("00:00", 240)]
                    good = [offer(t) for t in good_starts]
                    # Existing commitments are not reinterpreted as prospective starts.
                    seated = {**bad[0], "offerType": "seated_class"}
                    kept, rejected, _ = selector.veto_calendar_collisions(
                        bad + good + [seated], {"availability_blocks": blocks})
                    self.assertEqual(good + [seated], kept)
                    self.assertEqual(len(bad), len(rejected))
                    self.assertTrue(all(r["reasons"] == ["ambiguous_or_nonexistent_public_consumption_window"]
                                        for r in rejected))
                    with patch.object(selector, "current_public_live_block_index", return_value={
                        "fixture": {"start": datetime.fromisoformat(day + "T00:00:00"),
                                    "end": datetime.fromisoformat(day + "T06:00:00")}}):
                        guarded = selector.apply_final_live_availability_guard(
                            {"offers": bad + good + [seated], "counts": {}})
                    self.assertEqual(good + [seated], guarded["offers"])
                    self.assertEqual(len(bad), len(guarded["liveAvailabilityGuard"]["suppressedStaleOrOrphanedOffers"]))

    def test_nonexistent_spring_wall_time_is_not_valid_calendar_evidence(self):
        for mode in ("inverse_blocking", "explicit_availability", "blocking", "occupancy"):
            source = {"calendar_source_key": "fixture", "mode": mode}
            for start, end in (
                ("2026-03-08T02:00:00", "2026-03-08T02:30:00"),
                ("2026-03-08T01:30:00", "2026-03-08T02:00:00"),
                ("2026-03-08T02:30:00", "2026-03-08T03:30:00"),
            ):
                with self.subTest(mode=mode, start=start, end=end):
                    event = {"start": start, "end": end, "summary": "TRAVEL"}
                    self.assertEqual("nonexistent_local_time",
                                     snapshot.event_time_validation(source, event)[2])
                    self.assertIsNone(snapshot.normalize_event_block(source, event, None, {}))
        # Valid aware instants crossing the transition and ordinary dates
        # must not be rejected as nonexistent endpoints.
        source = {"calendar_source_key": "fixture", "mode": "explicit_availability"}
        for start, end in (
            ("2026-03-08T06:30:00Z", "2026-03-08T07:30:00Z"),
            ("2026-03-08T03:00:00", "2026-03-08T04:00:00"),
            ("2026-03-09T02:00:00", "2026-03-09T03:00:00"),
        ):
            with self.subTest(start=start, end=end):
                event = {"start": start, "end": end, "summary": "Availability"}
                self.assertIsNone(snapshot.event_time_validation(source, event)[2])
                self.assertEqual("available", snapshot.normalize_event_block(
                    source, event, None, {})["availability_status"])

    def test_repeated_hour_hard_interval_cannot_disappear_as_reversed_wall_time(self):
        from scripts import block_start_time_selector as selector
        for mode in ("inverse_blocking", "explicit_availability", "blocking", "occupancy"):
            with self.subTest(mode=mode):
                source = {
                    "calendar_source_key": "fixture", "owner_instructor_key": "fixture",
                    "mode": mode, "default_location_key": "shipyard",
                    "inverse_expansion_start_datetime": "2026-11-01T00:00:00",
                    "inverse_expansion_horizon_days": 1,
                    "inverse_expansion_min_gap_minutes": 30,
                    "inverse_expansion_require_active_appointment_container": False,
                }
                # Actual elapsed interval: 01:45 EDT to 01:15 EST = 30 min.
                ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\nSUMMARY:TRAVEL\n"
                       "DTSTART:20261101T054500Z\nDTEND:20261101T061500Z\n"
                       "END:VEVENT\nEND:VCALENDAR\n")
                events, skipped = exporter.parse_ics_events(
                    ics, source, datetime.fromisoformat("2026-11-01T00:00:00-04:00"),
                    datetime.fromisoformat("2026-11-02T00:00:00-05:00"))
                self.assertEqual(1, len(events))
                people = {"people": [{"person_id": "fixture", "display_name": "Fixture Instructor"}]}
                blocks, _, _ = snapshot.build_snapshot(
                    {"calendar_sources": [source]}, people, {"courses": []},
                    {"events_by_source": {"fixture": events}})
                hard = [b for b in blocks if b["availability_status"] == "blocked"]
                self.assertEqual(1, len(hard))
                self.assertEqual("2026-11-01T01:00:00", hard[0]["start_datetime"])
                self.assertEqual("2026-11-01T02:00:00", hard[0]["end_datetime"])
                offer = {"date": "2026-11-01", "startTime": "01:00", "durationMinutes": 30,
                         "location": hard[0]["location_name"], "instructor": "Fixture Instructor",
                         "courseName": "Synthetic BLS"}
                adjacent = {**offer, "startTime": "02:00"}
                kept, rejected, _ = selector.veto_calendar_collisions(
                    [offer, adjacent], {"availability_blocks": blocks})
                self.assertEqual([adjacent], kept)
                self.assertEqual(["HARD_BLOCK_COLLISION"], rejected[0]["reasons"])

    def test_repeated_hour_is_not_affirmative_availability(self):
        source = {"calendar_source_key": "fixture", "mode": "explicit_availability"}
        for start, end in (
            ("2026-11-01T01:00:00-04:00", "2026-11-01T01:30:00-04:00"),
            ("2026-11-01T01:00:00-05:00", "2026-11-01T02:00:00-05:00"),
            ("2026-11-01T01:00:00", "2026-11-01T02:00:00"),
        ):
            with self.subTest(start=start, end=end):
                event = {"start": start, "end": end, "summary": "Availability"}
                self.assertEqual("ambiguous_repeated_hour_availability",
                                 snapshot.event_time_validation(source, event)[2])
                self.assertIsNone(snapshot.normalize_event_block(source, event, None, {}))
        # A clean unrelated interval remains available.
        self.assertEqual("available", snapshot.normalize_event_block(
            source, {"start": "2026-11-01T03:00:00-05:00",
                     "end": "2026-11-01T04:00:00-05:00",
                     "summary": "Availability"}, None, {})["availability_status"])

    def test_ongoing_block_survives_dst_poll_and_candidate_veto(self):
        from scripts import block_start_time_selector as selector
        for day, offset in (("20261101", "-05:00"), ("20260308", "-04:00")):
            date = f"{day[:4]}-{day[4:6]}-{day[6:]}"
            for mode in ("inverse_blocking", "explicit_availability", "blocking", "occupancy"):
                for recurrence in ("", "RRULE:FREQ=DAILY;COUNT=1\n", f"RDATE:{day}T030000\n"):
                    with self.subTest(date=date, mode=mode, recurrence=recurrence):
                        source = {
                            "calendar_source_key": "fixture", "owner_instructor_key": "fixture",
                            "mode": mode, "default_location_key": "shipyard",
                            "inverse_expansion_start_datetime": f"{date}T00:00:00",
                            "inverse_expansion_horizon_days": 1,
                            "inverse_expansion_min_gap_minutes": 30,
                            "inverse_expansion_require_active_appointment_container": False,
                        }
                        ics = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:fixture\nSUMMARY:TRAVEL\n"
                               f"DTSTART;TZID=America/New_York:{day}T030000\n"
                               f"DTEND;TZID=America/New_York:{day}T060000\n"
                               + recurrence + "END:VEVENT\nEND:VCALENDAR\n")
                        poll = datetime.fromisoformat(f"{date}T04:00:00{offset}")
                        events, skipped = exporter.parse_ics_events(
                            ics, source, poll, poll + timedelta(hours=8))
                        self.assertEqual(1, len(events))
                        self.assertEqual(0, skipped.get("outside_export_window", 0))
                        calendar = {"calendar_sources": [source]}
                        people = {"people": [{"person_id": "fixture", "display_name": "Fixture Instructor"}]}
                        packet = {"events_by_source": {"fixture": events}}
                        blocks, _, _ = snapshot.build_snapshot(calendar, people, {"courses": []}, packet)
                        hard = [b for b in blocks if b["availability_status"] == "blocked"]
                        self.assertEqual(1, len(hard))
                        self.assertEqual(f"{date}T03:00:00", hard[0]["start_datetime"])
                        self.assertEqual(f"{date}T06:00:00", hard[0]["end_datetime"])
                        offer = {"date": date, "startTime": "04:30", "durationMinutes": 60,
                                 "location": hard[0]["location_name"], "instructor": "Fixture Instructor",
                                 "courseName": "Synthetic BLS"}
                        adjacent = {**offer, "startTime": "06:00"}
                        kept, rejected, _ = selector.veto_calendar_collisions(
                            [offer, adjacent], {"availability_blocks": blocks})
                        self.assertEqual([adjacent], kept)
                        self.assertEqual(["HARD_BLOCK_COLLISION"], rejected[0]["reasons"])
                        ended, _ = exporter.parse_ics_events(
                            ics, source, poll + timedelta(hours=2), poll + timedelta(hours=8))
                        self.assertEqual([], ended)

    def test_timed_recurrence_tombstone_is_not_a_live_interval(self) -> None:
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:series
SUMMARY:HARD
DTSTART:20260701T090000
DTEND:20260701T100000
RRULE:FREQ=DAILY;COUNT=3
END:VEVENT
BEGIN:VEVENT
UID:series
RECURRENCE-ID:20260702T090000
DTSTART:20260702T090000
DTEND:20260702T100000
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
UID:independent
SUMMARY:TRAVEL
DTSTART:20260702T120000
DTEND:20260702T130000
STATUS:CONFIRMED
END:VEVENT
END:VCALENDAR
"""
        for mode in ("explicit_availability", "inverse_blocking"):
            with self.subTest(mode=mode):
                source = {
                    "calendar_source_key": "fixture",
                    "owner_instructor_key": "fixture",
                    "mode": mode,
                    "inverse_expansion_start_datetime": "2026-07-01T00:00:00",
                    "inverse_expansion_horizon_days": 3,
                    "inverse_expansion_min_gap_minutes": 30,
                    "inverse_expansion_require_active_appointment_container": False,
                }
                events, skipped = exporter.parse_ics_events(
                    ics, source, datetime(2026, 7, 1), datetime(2026, 7, 4)
                )
                self.assertEqual(1, skipped["cancelled_recurrence_override"])
                self.assertEqual(1, skipped["suppressed_by_recurrence_override"])
                self.assertEqual(3, len(events))
                self.assertFalse(any(event.get("status") == "CANCELLED" for event in events))
                calendar = {"calendar_sources": [source]}
                people = {"people": [{"person_id": "fixture", "display_name": "Fixture Instructor"}]}
                packet = {
                    "events_by_source": {"fixture": events},
                    "source_evidence": {"fixture": {
                        "export_status": "ok", "warnings": [], "skipped": skipped,
                        "generated_at": "2026-07-01T00:00:00-04:00",
                        "date_range": {"start": "2026-07-01T00:00:00-04:00",
                                       "end": "2026-07-04T00:00:00-04:00"},
                    }},
                }
                blocks, _, _ = snapshot.build_snapshot(calendar, people, {"courses": []}, packet)
                now = datetime.fromisoformat("2026-07-01T00:01:00-04:00")
                self.assertTrue(snapshot.layered_calendar_coverage(calendar, people, packet, blocks, now=now))
                packet["source_evidence"]["fixture"]["skipped"] = {
                    **skipped, "conflicting_recurrence_revisions": 1,
                }
                self.assertEqual([], snapshot.layered_calendar_coverage(calendar, people, packet, blocks, now=now))
                day = [block for block in blocks if block["date"] == "2026-07-02"]
                self.assertTrue(any(block["source_event_id"] == "independent"
                                    and block["availability_status"] == "blocked" for block in day))
                if mode == "explicit_availability":
                    self.assertFalse(any(block["availability_status"] == "available" for block in day))
                else:
                    self.assertTrue(any(block["availability_status"] == "available"
                                        and block["start_time"] <= "09:00"
                                        and block["end_time"] >= "10:00" for block in day))

    def test_conflicting_active_override_cannot_create_explicit_availability(self) -> None:
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:series
SUMMARY:HARD
DTSTART:20260701T090000
DTEND:20260701T100000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
BEGIN:VEVENT
UID:series
RECURRENCE-ID:20260702T090000
DTSTART:20260702T090000
DTEND:20260702T100000
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
UID:series
RECURRENCE-ID:20260702T090000
DTSTART:20260702T110000
DTEND:20260702T120000
STATUS:CONFIRMED
END:VEVENT
END:VCALENDAR
"""
        source = {"calendar_source_key": "fixture", "mode": "explicit_availability"}
        events, skipped = exporter.parse_ics_events(
            ics, source, datetime(2026, 7, 1), datetime(2026, 7, 3)
        )
        self.assertEqual(1, skipped["conflicting_recurrence_revisions"])
        self.assertEqual(3, len(events))
        affected = [e for e in events if e.get("recurrence_revision_conflict")]
        self.assertEqual(2, len(affected))
        self.assertTrue(any(e.get("generated_from_rrule") for e in affected))
        blocks, _, _ = snapshot.build_snapshot(
            {"calendar_sources": [source]}, {}, {"courses": []},
            {"events_by_source": {"fixture": events}},
        )
        day = [block for block in blocks if block["date"] == "2026-07-02"]
        self.assertEqual(2, len(day))
        self.assertTrue(all(b["availability_status"] == "blocked" for b in day))

    def test_runtime_conflict_evidence_survives_export_and_loader(self) -> None:
        master = """BEGIN:VEVENT
UID:series
SUMMARY:HARD
DTSTART:20260701T090000
DTEND:20260701T120000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
"""
        replacements = {
            "malformed_bounds": """RECURRENCE-ID:20260702T090000
DTSTART:20260702T130000
DTEND:invalid
STATUS:CONFIRMED
""",
            "unknown_identity_zone": """RECURRENCE-ID;TZID=Fixture/Unknown:20260702T090000
DTSTART:20260702T130000
DTEND:20260702T140000
STATUS:CANCELLED
""",
            "unknown_bounds_zone": """RECURRENCE-ID:20260702T090000
DTSTART;TZID=Fixture/Unknown:20260702T130000
DTEND;TZID=Fixture/Unknown:20260702T140000
STATUS:CONFIRMED
""",
            "invalid_rdate": None,
            "invalid_exdate": None,
            "clean": """RECURRENCE-ID;TZID=America/New_York:20260702T090000
DTSTART:20260702T130000
DTEND:20260702T140000
STATUS:CONFIRMED
""",
        }
        for mode in ("inverse_blocking", "explicit_availability"):
            for case, properties in replacements.items():
                with self.subTest(mode=mode, case=case):
                    source = {
                        "calendar_source_key": "fixture",
                        "owner_instructor_key": "fixture",
                        "mode": mode,
                        "inverse_expansion_start_datetime": "2026-07-01T00:00:00",
                        "inverse_expansion_horizon_days": 3,
                        "inverse_expansion_min_gap_minutes": 30,
                        "inverse_expansion_require_active_appointment_container": False,
                    }
                    calendar = {"calendar_sources": [source]}
                    people = {"people": [{"person_id": "fixture", "display_name": "Fixture Instructor"}]}
                    if properties is None:
                        extra = ("RDATE:20260702T090000,invalid\n" if case == "invalid_rdate"
                                 else "EXDATE:20260702T090000,invalid\n")
                        ics = "BEGIN:VCALENDAR\n" + master.replace("END:VEVENT", extra + "END:VEVENT") + "END:VCALENDAR\n"
                    else:
                        ics = ("BEGIN:VCALENDAR\n" + master
                               + "BEGIN:VEVENT\nUID:series\nSUMMARY:HARD\n"
                               + properties + "END:VEVENT\nEND:VCALENDAR\n")
                    start = datetime.fromisoformat("2026-07-01T00:00:00-04:00")
                    end = datetime.fromisoformat("2026-07-04T00:00:00-04:00")
                    events, skipped = exporter.parse_ics_events(ics, source, start, end)
                    with tempfile.TemporaryDirectory() as temp_dir:
                        original_export_dir = exporter.RUNTIME_SNAPSHOT_DIR
                        original_runtime_dir = snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR
                        try:
                            exporter.RUNTIME_SNAPSHOT_DIR = Path(temp_dir)
                            snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR = Path(temp_dir)
                            path = exporter.write_source_snapshot(
                                source, events, start, end, "ok", "fixture", [], skipped
                            )
                            # Fix observation time without changing event geometry.
                            packet = json.loads(path.read_text(encoding="utf-8"))
                            packet["generated_at"] = start.isoformat()
                            path.write_text(json.dumps(packet), encoding="utf-8")
                            _, loaded, missing = snapshot.load_runtime_snapshots()
                            self.assertEqual({}, missing)
                            self.assertEqual(skipped, loaded["source_evidence"]["fixture"]["skipped"])
                            blocks, _, _ = snapshot.build_snapshot(
                                calendar, people, {"courses": []}, loaded
                            )
                            coverage = snapshot.layered_calendar_coverage(
                                calendar, people, loaded, blocks, now=start + timedelta(minutes=1)
                            )
                            day = [b for b in blocks if b["date"] == "2026-07-02"]
                            if case == "clean":
                                self.assertTrue(coverage)
                                self.assertFalse(any(e.get("generated_from_rrule") and
                                                     e["start"].startswith("2026-07-02") for e in events))
                            else:
                                self.assertEqual([], coverage)
                                self.assertTrue(any(e.get("generated_from_rrule") and
                                                    e["start"].startswith("2026-07-02") and
                                                    e.get("recurrence_revision_conflict") for e in events))
                                self.assertTrue(any(b["availability_status"] == "blocked"
                                                    and b["start_time"] == "09:00"
                                                    and b["end_time"] == "12:00" for b in day))
                        finally:
                            exporter.RUNTIME_SNAPSHOT_DIR = original_export_dir
                            snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR = original_runtime_dir

    def test_missing_local_snapshot_creates_placeholder_blocked_source(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "amy_availability",
                "owner_instructor_key": "amy",
                "mode": "explicit_availability",
                "default_location_key": "shipyard",
            }]
        }
        people_payload = {
            "people": [{
                "person_id": "amy",
                "display_name": "Amy Arnold",
                "email": "amy@example.com",
            }]
        }

        blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, people_payload, {"courses": []}, {})

        self.assertEqual([], blocks)
        self.assertEqual(1, len(blocked))
        self.assertEqual("local_calendar_snapshot_missing", blocked[0]["reason_code"])
        self.assertEqual(1, stats["configured_calendar_sources_found"])

    def test_normalizes_offerable_event_block(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "amy_availability",
                "owner_instructor_key": "amy",
                "mode": "explicit_availability",
                "default_location_key": "shipyard",
            }]
        }
        people_payload = {
            "people": [{
                "person_id": "amy",
                "display_name": "Amy Arnold",
                "email": "amy@example.com",
                "certifications": [{"certification_code": "AHA_BLS_INSTRUCTOR"}],
            }]
        }
        course_payload = {
            "courses": [{
                "course_id": "209806",
                "family": "BLS",
                "required_instructor_certifications": ["AHA_BLS_INSTRUCTOR"],
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "amy_availability": [{
                    "id": "evt1",
                    "summary": "HARD",
                    "start": "2026-06-22T08:30:00",
                    "end": "2026-06-22T12:00:00",
                }]
            }
        }

        blocks, blocked, _ = snapshot.build_snapshot(calendar_payload, people_payload, course_payload, local_snapshot)

        self.assertEqual([], blocked)
        self.assertEqual(1, len(blocks))
        self.assertEqual("available", blocks[0]["availability_status"])
        self.assertEqual("Amy Arnold", blocks[0]["instructor_name"])
        self.assertEqual(["BLS"], blocks[0]["allowed_course_families"])
        self.assertEqual("2026-06-22T08:30:00", blocks[0]["start_datetime"])
        self.assertEqual("2026-06-22T12:00:00", blocks[0]["end_datetime"])

    def test_snapshot_from_expanded_recurring_event_contains_august_blocks(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "amy_availability",
                "owner_instructor_key": "amy",
                "mode": "explicit_availability",
                "default_location_key": "shipyard",
            }]
        }
        people_payload = {
            "people": [{
                "person_id": "amy",
                "display_name": "Amy Arnold",
                "email": "amy@example.com",
                "certifications": [{"certification_code": "AHA_BLS_INSTRUCTOR"}],
            }]
        }
        course_payload = {
            "courses": [{
                "course_id": "209806",
                "family": "BLS",
                "required_instructor_certifications": ["AHA_BLS_INSTRUCTOR"],
            }]
        }
        ics_text = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:august-recurring
SUMMARY:HARD
DTSTART:20260727T090000
DTEND:20260727T120000
RRULE:FREQ=WEEKLY;COUNT=3;BYDAY=MO
LOCATION:Shipyard
END:VEVENT
END:VCALENDAR
"""
        events, _skipped = exporter.parse_ics_events(
            ics_text,
            {"calendar_source_key": "amy_availability", "mode": "explicit_availability"},
            snapshot.datetime(2026, 7, 1, 0, 0, 0),
            snapshot.datetime(2026, 8, 31, 0, 0, 0),
        )
        local_snapshot = {"events_by_source": {"amy_availability": events}}

        blocks, blocked, _stats = snapshot.build_snapshot(calendar_payload, people_payload, course_payload, local_snapshot)

        self.assertEqual([], blocked)
        self.assertTrue(any(block["date"].startswith("2026-08") for block in blocks))

    def test_timezone_aware_utc_event_converts_to_local_time(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "amy_availability",
                "owner_instructor_key": "amy",
                "mode": "explicit_availability",
                "default_location_key": "shipyard",
            }]
        }
        people_payload = {
            "people": [{
                "person_id": "amy",
                "display_name": "Amy Arnold",
                "email": "amy@example.com",
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "amy_availability": [{
                    "id": "utc-event",
                    "summary": "HARD",
                    "start": "2026-06-26T18:00:00+00:00",
                    "end": "2026-06-26T22:00:00+00:00",
                }]
            }
        }

        blocks, blocked, _ = snapshot.build_snapshot(calendar_payload, people_payload, {"courses": []}, local_snapshot)

        self.assertEqual([], blocked)
        self.assertEqual(1, len(blocks))
        self.assertEqual("2026-06-26T14:00:00", blocks[0]["start_datetime"])
        self.assertEqual("2026-06-26T18:00:00", blocks[0]["end_datetime"])
        self.assertEqual("14:00", blocks[0]["start_time"])
        self.assertEqual("18:00", blocks[0]["end_time"])

    def test_inverse_blocking_empty_time_becomes_availability_inside_container(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "brian_inverse",
                "owner_instructor_key": "brian",
                "mode": "inverse_blocking",
                "availability_location_mode": "instructor_time_only",
                "default_location_key": "shipyard",
                "inverse_expansion_start_datetime": "2026-07-01T00:00:00",
                "inverse_expansion_horizon_days": 1,
                "inverse_expansion_min_gap_minutes": 90,
                "inverse_expansion_require_active_appointment_container": True,
            }]
        }
        people_payload = {
            "people": [{
                "person_id": "brian",
                "display_name": "Brian Ennis",
                "certifications": [{"certification_code": "AHA_BLS_INSTRUCTOR"}],
            }]
        }
        course_payload = {
            "courses": [{
                "course_id": "209806",
                "family": "BLS",
                "duration_minutes": 120,
                "appointment_allowed": True,
                "required_instructor_certifications": ["AHA_BLS_INSTRUCTOR"],
            }]
        }
        appointment_payload = {
            "containers": [{
                "container_id": "shipyard_brian",
                "instructor_name": "Brian",
                "first_valid_date": "2026-07-01",
                "last_valid_date": "2026-07-01",
                "status": "active",
            }]
        }
        local_snapshot = {"events_by_source": {"brian_inverse": []}}

        blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, people_payload, course_payload, local_snapshot, appointment_payload)

        self.assertEqual([], blocked)
        available = [block for block in blocks if block["availability_status"] == "available"]
        self.assertEqual(1, len(available))
        self.assertTrue(available[0]["inverse_generated"])
        self.assertEqual("2026-07-01T00:00:00", available[0]["start_datetime"])
        self.assertEqual("2026-07-02T00:00:00", available[0]["end_datetime"])
        self.assertEqual("instructor_time_only", available[0]["availability_location_mode"])
        self.assertIn("inverse_blocking_gap_expansion", available[0]["reasons"])
        self.assertEqual(1, stats["inverse_generated_availability_blocks"])

    def test_inverse_blocking_events_subtract_from_default_open_windows(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "brian_inverse",
                "owner_instructor_key": "brian",
                "mode": "inverse_blocking",
                "default_location_key": "shipyard",
                "inverse_expansion_start_datetime": "2026-07-01T00:00:00",
                "inverse_expansion_horizon_days": 1,
                "inverse_expansion_min_gap_minutes": 90,
                "inverse_expansion_require_active_appointment_container": False,
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "brian_inverse": [{
                    "id": "block1",
                    "summary": "ADR F/R Shift",
                    "start": "2026-07-01T10:00:00",
                    "end": "2026-07-01T12:00:00",
                }]
            }
        }

        blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, {}, {"courses": []}, local_snapshot)

        self.assertEqual([], blocked)
        blocked_events = [block for block in blocks if block["availability_status"] == "blocked"]
        available = [block for block in blocks if block["availability_status"] == "available"]
        self.assertEqual(1, len(blocked_events))
        self.assertEqual("block1", blocked_events[0]["source_event_id"])
        self.assertEqual(["2026-07-01T00:00:00", "2026-07-01T12:00:00"], [block["start_datetime"] for block in available])
        self.assertEqual(["2026-07-01T10:00:00", "2026-07-02T00:00:00"], [block["end_datetime"] for block in available])
        self.assertEqual(2, stats["inverse_generated_availability_blocks"])
        self.assertEqual(1, stats["inverse_blocking_event_blocks"])

    def test_visible_travel_event_is_a_blocking_event(self) -> None:
        self.assertTrue(snapshot.is_blocking_event({"summary": "TRAVEL — Shipyard to Cape Fear Academy"}))

    def test_only_confirmed_opaque_training_marker_becomes_class_anchor_block(self) -> None:
        source = {
            "calendar_source_key": "brian_primary",
            "owner_instructor_key": "brian",
            "mode": "occupancy",
            "default_location_key": "shipyard",
            "availability_location_mode": "instructor_time_only",
            "confirmed_training_class_title_prefixes": ["CONFIRMED CLASS -"],
        }
        calendar_payload = {"calendar_sources": [source]}
        people_payload = {"people": [{"person_id": "brian", "display_name": "Brian Ennis"}]}
        local_snapshot = {"events_by_source": {"brian_primary": [
            {
                "id": "confirmed-training",
                "summary": "CONFIRMED CLASS - Customer - AHA Pediatric First Aid CPR AED",
                "start": "2026-09-19T11:00:00",
                "end": "2026-09-19T14:00:00",
                "status": "CONFIRMED",
                "transparency": "OPAQUE",
            },
            {
                "id": "personal-busy",
                "summary": "Dentist",
                "start": "2026-09-20T11:00:00",
                "end": "2026-09-20T12:00:00",
                "status": "CONFIRMED",
                "transparency": "OPAQUE",
            },
        ]}}

        course_payload = {"courses": [
            {
                "course_id": "351632",
                "official_title": "AHA Heartsaver Pediatric First Aid / CPR / AED",
                "duration_minutes": 180,
            },
            {
                "course_id": "251545",
                "official_title": "AHA Heartsaver Pediatric First Aid CPR AED Online",
                "duration_minutes": 45,
            },
        ]}
        blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, people_payload, course_payload, local_snapshot)

        self.assertEqual([], blocked)
        confirmed = next(block for block in blocks if block["source_event_id"] == "confirmed-training")
        personal = next(block for block in blocks if block["source_event_id"] == "personal-busy")
        self.assertTrue(confirmed["confirmed_training_class"])
        self.assertEqual("351632", confirmed["confirmed_training_course_id"])
        self.assertEqual("blocked", confirmed["availability_status"])
        self.assertFalse(personal["confirmed_training_class"])
        self.assertEqual("blocked", personal["availability_status"])
        self.assertEqual(1, stats["confirmed_training_class_blocks"])

    def test_blocking_event_keeps_exact_nonstandard_times(self) -> None:
        source = {"allow_non_standard_time_increment": False}
        travel = {
            "summary": "TRAVEL — Shipyard to Cape Fear Academy",
            "start": "2026-08-20T14:40:00",
            "end": "2026-08-20T15:00:00",
        }
        available = {
            "summary": "HARD",
            "start": "2026-08-20T14:40:00",
            "end": "2026-08-20T15:00:00",
        }
        self.assertEqual([], snapshot.event_policy_reason_codes(source, travel, snapshot.parse_dt(travel["start"]), snapshot.parse_dt(travel["end"])))
        self.assertEqual(["non_standard_time_increment"], snapshot.event_policy_reason_codes(source, available, snapshot.parse_dt(available["start"]), snapshot.parse_dt(available["end"])))

    def test_inverse_expansion_respects_appointment_container_coverage(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "brian_inverse",
                "owner_instructor_key": "brian",
                "mode": "inverse_blocking",
                "default_location_key": "shipyard",
                "inverse_expansion_start_datetime": "2026-07-01T00:00:00",
                "inverse_expansion_horizon_days": 5,
                "inverse_expansion_min_gap_minutes": 90,
                "inverse_expansion_require_active_appointment_container": True,
            }]
        }
        people_payload = {"people": [{"person_id": "brian", "display_name": "Brian Ennis"}]}
        appointment_payload = {
            "containers": [{
                "container_id": "shipyard_brian",
                "instructor_name": "Brian",
                "first_valid_date": "2026-07-03",
                "last_valid_date": "2026-07-03",
                "status": "active",
            }]
        }
        local_snapshot = {"events_by_source": {"brian_inverse": []}}

        blocks, blocked, _stats = snapshot.build_snapshot(calendar_payload, people_payload, {"courses": []}, local_snapshot, appointment_payload)

        self.assertEqual([], blocked)
        available_dates = sorted({block["date"] for block in blocks if block["availability_status"] == "available"})
        self.assertEqual(["2026-07-03"], available_dates)

    def test_dns_marker_becomes_blocked_block(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "brian_dns",
                "owner_instructor_key": "brian",
                "mode": "inverse_blocking",
                "inverse_expansion_start_datetime": "2026-06-22T00:00:00",
                "inverse_expansion_horizon_days": 1,
                "inverse_expansion_require_active_appointment_container": False,
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "brian_dns": [{
                    "id": "dns1",
                    "summary": "DNS - personal",
                    "start": "2026-06-22T08:30:00",
                    "end": "2026-06-22T09:30:00",
                }]
            }
        }

        blocks, _blocked, stats = snapshot.build_snapshot(calendar_payload, {}, {}, local_snapshot)

        blocked_blocks = [block for block in blocks if block["availability_status"] == "blocked"]
        self.assertEqual(1, len(blocked_blocks))
        self.assertEqual("dns1", blocked_blocks[0]["source_event_id"])
        self.assertEqual(1, stats["dns_markers_found"])

    def test_zero_length_event_is_invalid_time_range_not_offerable(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "brian_inverse",
                "owner_instructor_key": "brian",
                "mode": "inverse_blocking",
                "default_location_key": "shipyard",
                "inverse_expansion_start_datetime": "2026-07-04T00:00:00",
                "inverse_expansion_horizon_days": 1,
                "inverse_expansion_require_active_appointment_container": False,
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "brian_inverse": [{
                    "id": "zero1",
                    "summary": "Available",
                    "start": "2026-07-04T00:00:00",
                    "end": "2026-07-04T00:00:00",
                }]
            }
        }

        _blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, {}, {}, local_snapshot)

        self.assertEqual(1, len(blocked))
        self.assertEqual("invalid_time_range", blocked[0]["reason_code"])
        self.assertEqual(1, stats["blocked_reason_counts"]["invalid_time_range"])

    def test_all_day_event_without_policy_is_blocked_not_offerable(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "brian_inverse",
                "owner_instructor_key": "brian",
                "mode": "inverse_blocking",
                "default_location_key": "shipyard",
                "inverse_expansion_start_datetime": "2026-07-04T00:00:00",
                "inverse_expansion_horizon_days": 1,
                "inverse_expansion_require_active_appointment_container": False,
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "brian_inverse": [{
                    "id": "allday1",
                    "summary": "Available",
                    "start": "2026-07-04",
                    "end": "2026-07-05",
                }]
            }
        }

        _blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, {}, {}, local_snapshot)

        self.assertEqual(1, len(blocked))
        self.assertEqual("all_day_without_time", blocked[0]["reason_code"])
        self.assertEqual(1, stats["blocked_reason_counts"]["all_day_without_time"])

    def test_all_day_event_with_explicit_policy_still_invalid_time_range_guarded(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "brian_inverse",
                "owner_instructor_key": "brian",
                "mode": "inverse_blocking",
                "default_location_key": "shipyard",
                "all_day_means_available": True,
                "inverse_expansion_start_datetime": "2026-07-04T00:00:00",
                "inverse_expansion_horizon_days": 1,
                "inverse_expansion_require_active_appointment_container": False,
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "brian_inverse": [{
                    "id": "allday-zero",
                    "summary": "Available",
                    "start": "2026-07-04",
                    "end": "2026-07-04",
                }]
            }
        }

        _blocks, blocked, _stats = snapshot.build_snapshot(calendar_payload, {}, {}, local_snapshot)

        self.assertEqual("invalid_time_range", blocked[0]["reason_code"])

    def test_cross_midnight_timed_explicit_event_is_ingested(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "amy_availability",
                "owner_instructor_key": "amy",
                "mode": "explicit_availability",
                "default_location_key": "shipyard",
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "amy_availability": [{
                    "id": "overnight1",
                    "summary": "Available",
                    "start": "2026-07-04T16:00:00+00:00",
                    "end": "2026-07-05T04:00:00+00:00",
                }]
            }
        }

        blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, {}, {}, local_snapshot)

        self.assertEqual([], blocked)
        self.assertEqual(1, len(blocks))
        self.assertEqual("2026-07-04", blocks[0]["date"])
        self.assertEqual("2026-07-05", blocks[0]["end_date"])
        self.assertEqual("2026-07-04T12:00:00", blocks[0]["start_datetime"])
        self.assertEqual("2026-07-05T00:00:00", blocks[0]["end_datetime"])
        self.assertNotIn("overnight_not_allowed", stats["blocked_all_reason_counts"])

    def test_cross_midnight_non_standard_increment_is_still_blocked(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "amy_availability",
                "owner_instructor_key": "amy",
                "mode": "explicit_availability",
                "default_location_key": "shipyard",
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "amy_availability": [{
                    "id": "overnight-odd",
                    "summary": "Available",
                    "start": "2026-07-04T16:01:00+00:00",
                    "end": "2026-07-05T03:59:00+00:00",
                }]
            }
        }

        blocks, blocked, stats = snapshot.build_snapshot(calendar_payload, {}, {}, local_snapshot)

        self.assertEqual([], blocks)
        self.assertEqual("non_standard_time_increment", blocked[0]["reason_code"])
        self.assertEqual(["non_standard_time_increment"], blocked[0]["all_reason_codes"])
        self.assertEqual(1, stats["blocked_all_reason_counts"]["non_standard_time_increment"])

    def test_non_standard_time_increment_is_blocked_by_default(self) -> None:
        calendar_payload = {
            "calendar_sources": [{
                "calendar_source_key": "amy_availability",
                "owner_instructor_key": "amy",
                "mode": "explicit_availability",
            }]
        }
        local_snapshot = {
            "events_by_source": {
                "amy_availability": [{
                    "id": "odd1",
                    "summary": "HARD",
                    "start": "2026-07-06T08:01:00",
                    "end": "2026-07-06T09:59:00",
                }]
            }
        }

        blocks, blocked, _stats = snapshot.build_snapshot(calendar_payload, {}, {}, local_snapshot)

        self.assertEqual([], blocks)
        self.assertEqual("non_standard_time_increment", blocked[0]["reason_code"])

    def test_runtime_snapshot_directory_is_preferred_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            original_runtime_dir = snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR
            try:
                runtime_dir = Path(temp_dir)
                snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR = runtime_dir
                (runtime_dir / "amy_availability.json").write_text(json.dumps({
                    "calendar_source_id": "amy_availability",
                    "events": [{
                        "event_id": "runtime-event",
                        "summary": "HARD",
                        "start": "2026-06-22T08:30:00",
                        "end": "2026-06-22T12:00:00",
                    }],
                }), encoding="utf-8")

                path, payload, missing = snapshot.find_local_snapshot()

                self.assertEqual(runtime_dir, path)
                self.assertEqual([], [reason for reason in missing.values() if reason != "missing"])
                self.assertEqual("runtime-event", payload["events_by_source"]["amy_availability"][0]["event_id"])
            finally:
                snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR = original_runtime_dir


if __name__ == "__main__":
    unittest.main()
