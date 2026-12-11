from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase

from scripts.jan2_renewal_request_publication import apply_jan2_renewal_request


class Jan2RequestPublicationTests(TestCase):
    def setUp(self):
        self.now = datetime(2026,12,10,22,20,tzinfo=timezone.utc)
        self.day = "2027-01-02"
        primary = {
            "canonical_session_id":"77ec7c91-881f-49bb-9fe1-38b79296ba93",
            "course_id":"359474", "start_at":self.day+"T13:30:00Z",
            "end_at":self.day+"T15:30:00Z", "consumption_start_at":self.day+"T13:30:00Z",
            "consumption_end_at":self.day+"T15:30:00Z", "location_id":"mock-venue",
            "lead_instructor_name":"Fixture Instructor", "available_seats":11,
            "public_request_only":True, "public_direct_booking":False,
        }
        row = {k:primary[k] for k in ("canonical_session_id","start_at","end_at",
                                     "consumption_start_at","consumption_end_at","location_id","lead_instructor_name")}
        row.update(course_key="aha-bls-provider-renewal", location_name="910CPR Office - Shipyard Blvd",
            source="manual", public_request_course_id="359474",
            demand_basis="canonical_active_registrations", count_available=True, active_registration_count=1,
            workspace_projection_status="current", visibility="public", registration_backend="landerware",
            registration_status="open", session_status="scheduled", seated_request=primary)
        self.demand = dict(schema_version="910cpr-canonical-scheduling-demand.v1",
                           generated_at="2026-12-10T22:17:00Z",sessions=[row])
        legacy = "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=42"
        def item(day, time, course):
            return dict(date=day,startTime=time,courseId=course,offerType="dynamic_appointment",
                        availabilityBlockId=day+time+course,location="Wilmington; Shipyard Blvd",
                        registrationUrl=legacy,durationMinutes=120,courseFamily="BLS")
        offers = [item(self.day,"06:00","359474"),item(self.day,"13:00","359474"),
                  item(self.day,"13:00","209806"),item("2027-01-03","13:00","359474")]
        dates = [{"date":self.day,"startTimes":[{"startTime":"06:00","courses":offers[:1]},
                    {"startTime":"13:00","courses":offers[1:3]}]},
                 {"date":"2027-01-03","startTimes":[{"startTime":"13:00","courses":offers[3:]}]}]
        self.base = dict(pageKey="bls",publicPage="docs/bls.html",schedulingModel="layered-publication.v2",
                         generatedAt="2026-12-10T22:19:00Z",validUntil="2026-12-10T22:35:00Z",
                         offers=offers,dates=dates,liveAvailabilityGuard={"enabled":True,"renderedDates":[self.day,"2027-01-03"],
                                        "sourceBlocksUsed":[o["availabilityBlockId"] for o in offers]})

    def test_only_exact_date_and_course_change(self):
        original=deepcopy(self.base)
        out=apply_jan2_renewal_request(self.base,self.demand,self.now,[])
        self.assertEqual(self.base,original)
        selected,=[x for x in out["offers"] if x["date"]==self.day and x["courseId"]=="359474"]
        self.assertEqual(selected["startTime"],"08:30")
        self.assertNotIn("registrationUrl",selected)
        self.assertNotIn("session_id",selected)
        self.assertEqual(selected["requestProofValidUntil"],"2026-12-10T22:22:00+00:00")
        self.assertEqual(out["offers"][:2],original["offers"][-2:])
        self.assertEqual(out["dates"][1],original["dates"][1])
        self.assertEqual(out["validUntil"],original["validUntil"])

    def test_no_change_for_private_wrong_or_overridden_proof(self):
        for changes in ({"visibility":"private"},{"location_name":"Other"},
                        {"external_course_id":"359474"},{"source":"unverified"},
                        {"workspace_projection_status":"stale"},{"count_available":False}):
            with self.subTest(changes=changes):
                d=deepcopy(self.demand);d["sessions"][0].update(changes)
                self.assertIs(apply_jan2_renewal_request(self.base,d,self.now,[]),self.base)
        self.assertIs(apply_jan2_renewal_request(self.base,self.demand,self.now,
            [{"startsAt":self.day+"T13:00:00Z","endsAt":self.day+"T14:00:00Z"}]),self.base)
        self.assertIs(apply_jan2_renewal_request(self.base,self.demand,
            self.now.replace(minute=22),[]),self.base)
