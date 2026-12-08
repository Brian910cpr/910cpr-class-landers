from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase

from scripts.public_seated_request_envelope import request_envelope


def fixture():
    base = {
        "canonical_session_id":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "start_at":"2031-01-02T18:00:00Z", "end_at":"2031-01-02T20:00:00Z",
        "consumption_start_at":"2031-01-02T17:50:00Z",
        "consumption_end_at":"2031-01-02T20:30:00Z",
        "location_id":"fixture-location", "lead_instructor_name":"Fixture Instructor",
    }
    row = dict(base, external_course_id="123", registration_backend="landerware", visibility="public",
               registration_status="open", session_status="scheduled",
               workspace_projection_status="current", count_available=True,
               demand_basis="canonical_active_registrations", active_registration_count=1)
    row["seated_request"] = dict(base, course_id="123", available_seats=3,
                                public_request_only=True, public_direct_booking=False)
    return {"schema_version":"910cpr-canonical-scheduling-demand.v1",
            "generated_at":"2031-01-02T17:25:00Z","sessions":[row]}


class SeatedRequestEnvelopeTests(TestCase):
    now = datetime(2031,1,2,17,30,tzinfo=timezone.utc)

    def test_occupied_open_scope_before_start(self):
        payload = fixture()
        before = deepcopy(payload)
        self.assertEqual(request_envelope(payload, self.now)["records"], [before["sessions"][0]["seated_request"]])
        self.assertEqual(payload, before)

    def test_rejects_expired_or_bad_scope(self):
        for patch in ({"visibility":"private"},{"active_registration_count":0},
                      {"registration_backend":"enrollware"},{"count_available":False},
                      {"workspace_projection_status":"stale"}):
            with self.subTest(patch=patch):
                payload=fixture()
                payload["sessions"][0].update(patch)
                self.assertIsNone(request_envelope(payload,self.now))
        self.assertIsNone(request_envelope(fixture(),self.now.replace(minute=40)))
        self.assertIsNone(request_envelope(fixture(),None))

    def test_no_mismatched_consumption_interval_or_unknown_fields(self):
        for patch in ({"consumption_end_at":"2031-01-02T19:59:00Z"},
                      {"ignored_note":"not serializable"},
                      {"public_direct_booking":True}):
            with self.subTest(patch=patch):
                payload=fixture()
                payload["sessions"][0]["seated_request"].update(patch)
                self.assertIsNone(request_envelope(payload,self.now))

    def test_case_variant_duplicate_identity_fails_closed(self):
        payload = fixture()
        other = deepcopy(payload["sessions"][0])
        other["canonical_session_id"] = other["seated_request"]["canonical_session_id"] = other["canonical_session_id"].upper()
        payload["sessions"].append(other)
        self.assertIsNone(request_envelope(payload, self.now))

    def test_course_identity_requires_exact_outer_evidence(self):
        for course in (None, "", "456"):
            with self.subTest(course=course):
                payload = fixture()
                payload["sessions"][0]["external_course_id"] = course
                self.assertIsNone(request_envelope(payload, self.now))

    def test_native_catalog_identity_does_not_rewrite_legacy_identity(self):
        payload = fixture()
        row = payload["sessions"][0]
        row["external_course_id"] = None
        row["public_request_course_id"] = "123"
        self.assertEqual(request_envelope(payload, self.now)["records"][0]["course_id"], "123")
        row["external_course_id"] = "456"
        self.assertIsNone(request_envelope(payload, self.now))
        row["external_course_id"] = None
        row["public_request_course_id"] = "456"
        self.assertIsNone(request_envelope(payload, self.now))

    def test_unmarked_duplicate_cannot_hide_conflicting_visibility(self):
        for reverse in (False, True):
            for variant in (False, True):
                with self.subTest(reverse=reverse, variant=variant):
                    payload = fixture()
                    other = deepcopy(payload["sessions"][0])
                    del other["seated_request"]
                    other["visibility"] = "private"
                    if variant:
                        other["canonical_session_id"] = other["canonical_session_id"].upper()
                    payload["sessions"].append(other)
                    if reverse:
                        payload["sessions"].reverse()
                    self.assertIsNone(request_envelope(payload, self.now))

    def test_unrelated_unmarked_row_does_not_suppress_request(self):
        payload = fixture()
        other = deepcopy(payload["sessions"][0])
        del other["seated_request"]
        other["canonical_session_id"] = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        other["visibility"] = "private"
        payload["sessions"].append(other)
        self.assertEqual(len(request_envelope(payload, self.now)["records"]), 1)
