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

    def test_render_key_never_depends_on_internal_session_uuid(self):
        payload = fixture()
        original = project_seated_requests(payload,self.now,"/bls.html",self.courses,self.venue)["requestOnlyOffers"][0]
        row = payload["sessions"][0]
        old = row["canonical_session_id"]
        row["canonical_session_id"] = row["seated_request"]["canonical_session_id"] = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        changed = project_seated_requests(payload,self.now,"/bls.html",self.courses,self.venue)["requestOnlyOffers"][0]
        self.assertEqual(original, changed)
        self.assertNotIn(old, str(original))
        self.assertRegex(original["availabilityBlockId"], r"^seated:request-[0-9a-f]{64}$")

    def test_unverified_site_or_family_does_not_open_class(self):
        self.assertEqual(project_seated_requests(fixture(),self.now,"/bls.html",self.courses,{})["requestOnlyOffers"],[])
        self.assertIsNone(project_seated_requests(fixture(),self.now,"/courses/uscg-first-aid-cpr-aed.html",self.courses,self.venue))

    def test_duplicate_exact_slot_is_not_guessed(self):
        payload=fixture()
        other=deepcopy(payload["sessions"][0])
        other["canonical_session_id"]=other["seated_request"]["canonical_session_id"]="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        payload["sessions"].append(other)
        self.assertIsNone(project_seated_requests(payload,self.now,"/bls.html",self.courses,self.venue))

    def test_duplicate_venue_aliases_cannot_share_render_identity(self):
        payload = fixture()
        other = deepcopy(payload["sessions"][0])
        other["canonical_session_id"] = other["seated_request"]["canonical_session_id"] = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        other["location_id"] = other["seated_request"]["location_id"] = "alias-location"
        payload["sessions"].append(other)
        venues = dict(self.venue, **{"alias-location": ":: Wilmington; Shipyard Blvd"})
        self.assertIsNone(project_seated_requests(payload, self.now, "/bls.html", self.courses, venues))
