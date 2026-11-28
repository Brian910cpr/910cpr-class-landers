"""Restricted time authority is independent of retail routing."""
import copy
from datetime import datetime
import unittest

from scripts.build_live_availability_snapshot import build_snapshot, verified_inverse_time_probe


class VerifiedInverseTimeProbeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.fromisoformat("2026-11-28T12:00:00+00:00")
        self.source = dict(calendar_source_key="inverse", calendar_id="inverse-fixture@example.test",
            owner_instructor_key="brian", calendar_mode="inverse_blocking", active=True,
            inverse_expansion_enabled=True, inverse_expansion_require_active_appointment_container=True,
            inverse_expansion_horizon_days=4, inverse_expansion_min_gap_minutes=90,
            inverse_expansion_start_datetime="2026-11-28T07:00:00", default_location_key="shipyard",
            availability_location_mode="instructor_time_only")
        self.calendar = {"calendar_sources": [self.source]}
        self.policy = dict(brian_person_id="verified-person", calendar_source_owners={"inverse": "verified-person"},
                           calendar_owner_person_ids={"brian": "verified-person"})
        self.people = {"people": [dict(person_id="verified-person", display_name="Test Owner",
                                      assignment_mode="PRIMARY", dynamic_offer_eligible=True)]}
        self.courses = {"courses": []}
        self.snapshot = dict(events_by_source={"inverse": [
            dict(id="carry-in", start="2026-11-27T23:00:00-05:00", end="2026-11-28T08:00:00-05:00"),
            dict(id="separate-block", start="2026-11-29T12:00:00-05:00", end="2026-11-29T14:00:00-05:00"),
        ]}, source_evidence={"inverse": dict(calendar_id=self.source["calendar_id"], export_status="ok", warnings=[],
             skipped={}, generated_at=self.now.isoformat(),
             date_range=dict(start="2026-11-28T00:00:00-05:00", end="2026-11-30T10:00:00-05:00"))})

    def probe(self, policy=None, snapshot=None):
        return verified_inverse_time_probe(self.calendar, self.people, self.courses,
            self.snapshot if snapshot is None else snapshot, self.policy if policy is None else policy, now=self.now)

    def test_no_routing_keeps_internal_clear_time_and_existing_blocks(self):
        got = self.probe()
        self.assertEqual(got["status"], "verified_time_only")
        self.assertEqual(len(got["blocks"]), 2)
        self.assertEqual(got["windows"][0][0].isoformat(), "2026-11-28T13:00:00+00:00")
        self.assertEqual(got["windows"][-1][1].isoformat(), "2026-11-30T15:00:00+00:00")
        self.assertTrue(all(a >= d or b <= c for a, b in got["windows"] for c, d in got["blocks"]))
        public = build_snapshot(self.calendar, self.people, self.courses, self.snapshot, {}, identity_policy=self.policy)[0]
        self.assertEqual([row["availability_status"] for row in public], ["blocked", "blocked"])
        self.assertTrue(self.source["inverse_expansion_require_active_appointment_container"])

    def test_partial_route_never_limits_internal_time(self):
        partial = {"containers": [dict(container_id="fixture-route", status="active",
                    first_valid_date="2026-11-28", last_valid_date="2026-11-28")]}
        policy = dict(self.policy, verified_appointment_container_owners={"fixture-route": "verified-person"})
        got = self.probe()
        self.assertEqual(got, self.probe(policy))
        public = build_snapshot(self.calendar, self.people, self.courses, self.snapshot, partial, identity_policy=policy)[0]
        available = [row for row in public if row["availability_status"] == "available"]
        self.assertEqual(len(available), 1)
        self.assertEqual(available[0]["end_datetime"], "2026-11-29T00:00:00")

    def test_missing_wrong_or_stale_evidence_never_opens_time(self):
        self.assertEqual(self.probe({})["windows"], [])
        for fault in ("stale", "wrong-id", "ambiguous", "malformed", "missing"):
            with self.subTest(fault=fault):
                snapshot = copy.deepcopy(self.snapshot)
                evidence = snapshot["source_evidence"]["inverse"]
                if fault == "stale":
                    evidence["generated_at"] = "2026-11-28T11:45:00+00:00"
                elif fault == "wrong-id":
                    evidence["calendar_id"] = "different@example.test"
                elif fault == "ambiguous":
                    snapshot["ambiguous_exports"] = ["inverse"]
                elif fault == "malformed":
                    snapshot["events_by_source"]["inverse"].append({"start": "invalid"})
                else:
                    snapshot["events_by_source"].clear()
                self.assertEqual(self.probe(snapshot=snapshot)["windows"], [])

    def test_exact_59_60_75_minute_bookends_are_not_pre_filtered(self):
        def event(a, b, i):
            return dict(id=str(i), start="2026-11-28T"+a+"-05:00", end="2026-11-28T"+b+"-05:00")
        # The 75-minute final interval is bounded by the export, not an event.
        self.snapshot["events_by_source"]["inverse"] = [
            event("06:30:00", "07:01:30", 1),
            event("08:00:30", "08:15:30", 2),
            event("09:15:30", "09:45:30", 3),
        ]
        self.snapshot["source_evidence"]["inverse"]["date_range"]["end"] = "2026-11-28T11:00:30-05:00"
        got = self.probe()
        self.assertEqual([int((b-a).total_seconds()) for a, b in got["windows"]],
                         [59*60, 60*60, 75*60])
        self.assertEqual(got["windows"][1][0].isoformat(), "2026-11-28T13:15:30+00:00")
        self.assertEqual(got["windows"][-1][1].isoformat(), "2026-11-28T16:00:30+00:00")

    def test_fall_back_uses_elapsed_time_and_preserves_distinct_instants(self):
        self.now = datetime.fromisoformat("2026-11-01T04:00:00+00:00")
        evidence = self.snapshot["source_evidence"]["inverse"]
        evidence["generated_at"] = self.now.isoformat()
        evidence["date_range"] = dict(start=self.now.isoformat(), end="2026-11-01T08:00:00+00:00")
        self.snapshot["events_by_source"]["inverse"] = [dict(id="fold",
            start="2026-11-01T01:10:00-04:00", end="2026-11-01T01:10:00-05:00")]
        got = self.probe()
        self.assertEqual(got["status"], "verified_time_only")
        self.assertEqual([(b-a).total_seconds() for a, b in got["windows"]], [4200, 6600])
        self.assertEqual([(b-a).total_seconds() for a, b in got["blocks"]], [3600])
        self.snapshot["events_by_source"]["inverse"][0]["start"] = "2026-11-01T01:10:00"
        self.assertEqual(self.probe()["status"], "unverified")

    def test_course_engine_distinguishes_59_60_and_75_minutes(self):
        from scripts.layered_selector_adapter import build_shadow
        from tests.test_layered_selector_adapter import POLICY, RES, B, P
        courses = [dict(course_id="skills", course_family="BLS", kind="skills"),
                   dict(course_id="full", course_family="BLS", kind="full")]
        for duration in (59, 60, 75):
            with self.subTest(duration=duration):
                from datetime import timedelta
                window_start = self.now.replace(hour=15)
                end = window_start + timedelta(minutes=duration)
                self.snapshot["events_by_source"]["inverse"] = [dict(
                    id="prefix", start=self.now.isoformat(), end=window_start.isoformat())]
                self.snapshot["source_evidence"]["inverse"]["date_range"]["end"] = end.isoformat()
                got = self.probe()
                self.assertEqual(got["windows"], [(window_start, end)])
                window = dict(instructor_name=B, person_id=P, location_name="Shipyard")
                result = build_shadow([window], [], courses, POLICY, RES, self.now,
                    lambda _: got["windows"][0], lambda *_: True, lead_minutes=0)
                self.assertEqual({row["course"] for row in result["accepted"]},
                                 {"skills"} if duration >= 60 else set())
