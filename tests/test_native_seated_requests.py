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
    def test_self_bound_intake_and_reschedule_require_native_seats(self):
        for source, start, end in [
            ("verified_email_reschedule", "2027-01-03T14:30:00Z", "2027-01-03T16:30:00Z"),
            ("confirmed_booking_intake", "2027-01-04T19:30:00Z", "2027-01-04T21:30:00Z"),
        ]:
            case = monday(source=source, start_at=start, end_at=end, max_students=6,
                          native_manual_seat_proof=True, demand_status="current",
                          external_class_id="lw-" + monday()["canonical_session_id"])
            rows, _ = project([], [case])
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["registration_url"],
                             "https://www.910cpr.com/register/checkout/?session=" + case["external_class_id"])
            self.assertEqual(rows[0]["active_registration_count"], 1)
            for change in (dict(native_manual_seat_proof=False), dict(active_registration_count=0),
                           dict(active_registration_count=6), dict(visibility="private"),
                           dict(registration_status="closed"), dict(external_class_id=""),
                           dict(location_id="offsite"), dict(workspace_projection_status="stale"),
                           dict(demand_status="stale_reconciliation")):
                self.assertEqual(project([], [dict(case, **change)])[0], [], change)

    def test_report_accepts_native_offer_without_legacy_appointment_day(self):
        from scripts.build_bls_block_schedule_pilot import render_report
        offer = dict(date="2031-01-03",displayStartTime="10:30 AM",courseName="Synthetic BLS",
            courseId="359474",appointmentUrl="/register/checkout/?session=lw-00000000-0000-4000-8000-000000000001")
        report = render_report(dict(offers=[offer],counts=dict(publicSelectableOfferCount=1,
            publicSelectableDateCount=1,publicSelectableStartTimeCount=1),availability_source_used="fixture",
            availability_fallback_used=False,horizonDays=90,minimumLeadHours=24,
            whole_block_presented_as_class=False,inputFiles={}))
        self.assertIn("not applicable",report)
        self.assertIn(offer["appointmentUrl"],report)

    def test_bound_public_anchor_keeps_exact_checkout_through_public_serializer(self):
        from scripts.block_start_time_selector import seated_class_selector_offers
        from scripts.build_bls_block_schedule_pilot import public_selector_availability_payload
        from scripts.validate_public_refresh_output import validate_selector
        from unittest.mock import patch
        from scripts import validate_public_refresh_output as validator
        source = monday(external_class_id="lw-58a5ab16-0e55-44ce-9711-a8e184621bdb")
        rows, _ = project([], [source])
        row, = rows
        offers = seated_class_selector_offers(schedule_future_payload={"sessions":rows},
            selected_courses=[], selected_course_ids={"359474"}, course_rules={})
        offer, = offers
        self.assertEqual(source["external_class_id"], offer["checkoutSessionId"])
        self.assertNotIn("session_id", offer)
        payload = dict(pageKey="bls", generatedAt="2026-12-01T00:00:00+00:00",
            validUntil="2026-12-01T00:15:00+00:00", anchor_policy={"finalized":True},
            liveAvailabilityGuard=dict(enabled=True,renderedDates=[offer["date"]],sourceBlocksUsed=[offer["availabilityBlockId"]]),
            dates=[dict(date=offer["date"],startTimes=[dict(startTime=offer["startTime"],courses=offers)])],
            counts=dict(publicSelectableDateCount=1,publicSelectableStartTimeCount=1,publicSelectableOfferCount=1))
        public = public_selector_availability_payload(payload)
        compact = public["dates"][0]["startTimes"][0]["courses"][0]
        self.assertEqual(row["registration_url"], compact["registrationUrl"])
        self.assertEqual(source["external_class_id"], compact["session_id"])
        self.assertNotIn("canonical_session_id", compact)
        with patch.object(validator, "load_json", return_value=public):
            self.assertEqual(1,validate_selector("bls",set(),{row["session_id"]:row})["offers"])
            for field, value in [("session_id","lw-00000000-0000-4000-8000-000000000001"),
                                 ("registrationUrl","https://example.invalid"),
                                 ("appointmentUrl","https://example.invalid")]:
                prior = compact[field]
                compact[field] = value
                with self.assertRaisesRegex(ValueError,"failed exact source proof"):
                    validate_selector("bls",set(),{row["session_id"]:row})
                compact[field] = prior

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
