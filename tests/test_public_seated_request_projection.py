from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase
from scripts.public_seated_request_projection import project_seated_requests
from tests.test_public_seated_request_envelope import fixture


class RequestProjectionTests(TestCase):
    now = datetime(2031,1,2,17,30,tzinfo=timezone.utc)
    venue = {"fixture-location":"Wilmington; Shipyard Blvd"}
    courses = {"123":{"page":"/bls.html","family":"BLS","name":"Synthetic BLS"}}

    def test_local_time_and_buffers_without_checkout(self):
        payload = fixture()
        result = project_seated_requests(payload,self.now,"/bls.html",self.courses,self.venue)
        offer, = result["requestOnlyOffers"]
        self.assertEqual((offer["startTime"],offer["durationMinutes"],offer["schedulerConsumptionMinutes"]),("13:00",120,150))
        self.assertNotIn("registrationUrl",offer)
        self.assertNotIn("appointmentUrl",offer)
        self.assertNotIn("available_seats",offer)

    def test_unverified_site_or_family_does_not_open_class(self):
        self.assertEqual(project_seated_requests(fixture(),self.now,"/bls.html",self.courses,{})["requestOnlyOffers"],[])
        self.assertIsNone(project_seated_requests(fixture(),self.now,"/courses/uscg-first-aid-cpr-aed.html",self.courses,self.venue))

    def test_duplicate_exact_slot_is_not_guessed(self):
        payload=fixture()
        other=deepcopy(payload["sessions"][0])
        other["canonical_session_id"]=other["seated_request"]["canonical_session_id"]="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        payload["sessions"].append(other)
        self.assertIsNone(project_seated_requests(payload,self.now,"/bls.html",self.courses,self.venue))
