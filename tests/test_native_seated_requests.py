import unittest
from scripts.canonical_scheduling_demand import resolve_canonical_demand, SHIPYARD_ID
from functools import partial

project = partial(resolve_canonical_demand, include_native_requests=True)
from scripts.anchor_state import promote_seated_sessions


def monday(key="aha-bls-provider-renewal", **override):
    return dict(dict(canonical_session_id="58a5ab16-0e55-44ce-9711-a8e184621bdb",
        source="manual", registration_backend="landerware", session_status="scheduled",
        registration_status="open", visibility="public", course_key=key, course_name="AHA Course",
        location_id=SHIPYARD_ID, location_name="910CPR Office - Shipyard Blvd",
        lead_instructor_name="Brian Ennis", workspace_projection_status="current",
        demand_basis="canonical_active_registrations", count_available=True,
        active_registration_count=1, max_students=12,
        start_at="2026-12-14T16:00:00Z", end_at="2026-12-14T18:00:00Z"), **override)


class NativeSeatedRequests(unittest.TestCase):
    def test_monday_public_seats_create_repeatable_request_without_payment_or_raw_id(self):
        for key, cid in [("aha-bls-provider-renewal", "359474"), ("aha-heartsaver-fa-cpr-aed", "209809")]:
            request = monday(key)
            self.assertEqual([], resolve_canonical_demand([], [request])[0])
            rows, audit = project([], [request])
            row, = rows
            self.assertEqual(cid, row["course_id"])
            self.assertEqual("2026-12-14T11:00:00-05:00", row["start_at"])
            self.assertNotIn("registration_url", row)
            self.assertNotIn(request["canonical_session_id"], row["session_id"])
            self.assertTrue(row["public_request_only"])
            self.assertEqual("matched", audit[0]["result"])
            self.assertEqual(1, len(promote_seated_sessions(rows)))
            self.assertEqual(rows, project(rows, [request])[0])

    def test_ineligible_rows_and_stale_cached_request_are_never_published(self):
        prior, _ = project([], [monday()])
        for override in [
            {"visibility": "private"}, {"visibility": "unlisted"},
            {"registration_status": "closed"}, {"session_status": "canceled"},
            {"active_registration_count": 12}, {"active_registration_count": 0},
            {"max_students": None}, {"count_available": False},
            {"workspace_projection_status": "stale"}, {"location_id": "elsewhere"},
            {"external_course_id": "209806"}, {"registration_backend": "enrollware"},
        ]:
            with self.subTest(override=override):
                self.assertEqual([], project(prior, [monday(**override)])[0])
        self.assertEqual([], project(prior, [])[0])

    def test_ambiguous_duplicate_is_not_projected(self):
        self.assertEqual([], project([], [monday(), monday(
            canonical_session_id="00a5ab16-0e55-44ce-9711-a8e184621bdb")])[0])
