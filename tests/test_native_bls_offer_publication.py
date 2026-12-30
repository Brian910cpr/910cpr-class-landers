import unittest
from datetime import datetime, timedelta, timezone
from copy import deepcopy
from unittest.mock import patch
from scripts import native_bls_offer_publication as a

NOW = datetime(2026, 12, 26, 4, 0, tzinfo=timezone.utc)
START = datetime(2026, 12, 28, 18, 0, tzinfo=timezone.utc)
WINDOW = dict(instructor_name=a.PERSON, person_id="instructor_24057895173",
              location_name=a.INTERNAL_VENUE, approved_inverse_generated=True,
              public_location_allowed=True, source_live_availability_block={
                  "sourceCalendarId":a.SOURCE, "sourceType":"inverse_google_calendar"})
GOOGLE = dict(source="configured_calendar_exports", source_ids=[a.SOURCE],
              location=a.INTERNAL_ROOM, observed_at=NOW-timedelta(minutes=3),
              valid_until=NOW+timedelta(minutes=12), start=START-timedelta(hours=1),
              end=START+timedelta(hours=3))
CANDIDATE = dict(course="359474", instructor=a.PERSON, location=a.INTERNAL_ROOM,
                 mode="free", source_ids=[], start=START, instruction_end=START+timedelta(hours=2),
                 end=START+timedelta(minutes=150), duration_minutes=150)

class NativeBlsPublication(unittest.TestCase):
    def setUp(self):
        self.window, self.candidate = deepcopy(WINDOW), deepcopy(CANDIDATE)
        self.report = dict(accepted=[self.candidate], availability_window="bounded-1",
                           valid_until=NOW+timedelta(minutes=12),
                           native_bls_google_proof=a.qualify_window(self.window, [GOOGLE], GOOGLE["start"], GOOGLE["end"], NOW))
        self.canonical = NOW - timedelta(minutes=5)

    def fields(self):
        return a.offer_fields(self.candidate, self.report, self.window, self.canonical, NOW)

    def test_room_b_and_oldest_observation_control_exact_public_lease(self):
        f = self.fields()
        self.assertIsNotNone(f)
        self.assertEqual(f["proofObservedAt"], self.canonical.isoformat())
        self.assertEqual(f["validUntil"], (NOW+timedelta(minutes=10)).isoformat())
        self.assertEqual(f["selectionId"], a.identity("359474", START))
        self.assertTrue(f["registrationUrl"].startswith("/register/checkout/?course=359474&date=2026-12-28&startTime=13%3A00"))
        self.assertNotIn("appointmentDayId", f)
        self.assertEqual(f["sourceSessionIds"], [])
        dto=dict(f, courseId="359474", instructor=a.PERSON, offerType="dynamic_appointment", scheduleRole="open_day",
                 location=a.VENUE, resource=a.VENUE, date="2026-12-28", startTime="13:00",
                 durationMinutes=120, schedulerConsumptionMinutes=150, cleanupBufferMinutes=30, setupBufferMinutes=0,
                 occupiedUntil=self.candidate["end"].isoformat(), appointmentUrl=f["registrationUrl"], availabilityBlockId="bounded-1")
        envelope=dict(generatedAt=NOW.isoformat(),validUntil=(NOW+timedelta(minutes=11)).isoformat(),
                      liveAvailabilityGuard={"enabled":True,"renderedDates":["2026-12-28"],"sourceBlocksUsed":["bounded-1"]})
        self.assertTrue(a.verify_public_offer(dto,envelope,"bls","2026-12-28","13:00"))
        for invalid in [dict(dto, sourceSessionIds=["private"]),dict(dto, location=a.INTERNAL_ROOM),
                        dict(dto, appointmentDayId="1"),dict(dto, validUntil=(NOW+timedelta(minutes=14)).isoformat()),
                        dict(dto, selectionId="native-full:"+"a"*64)]:
            self.assertFalse(a.verify_public_offer(invalid,envelope,"bls","2026-12-28","13:00"))

    def test_missing_stale_future_and_untrusted_calendar_evidence(self):
        for changed in [dict(GOOGLE, observed_at=NOW-timedelta(minutes=15)),dict(GOOGLE, observed_at=NOW+timedelta(seconds=1)),
                        dict(GOOGLE,source="legacy"),dict(GOOGLE,source_ids=["other"]),
                        dict(GOOGLE,location="Room C"),dict(GOOGLE,valid_until=NOW+timedelta(minutes=13))]:
            self.assertIsNone(a.qualify_window(self.window,[changed],GOOGLE["start"],GOOGLE["end"],NOW))
        self.canonical=NOW-timedelta(minutes=15)
        self.assertIsNone(self.fields())
        self.canonical=None
        self.assertIsNone(self.fields())
        self.canonical=NOW-timedelta(minutes=5)
        self.report.pop("native_bls_google_proof")
        self.assertIsNone(self.fields())

    def test_no_other_room_instructor_scope_or_private_edge(self):
        for changed in [dict(self.candidate, location="Room C"),dict(self.candidate, instructor="Other Person"),
                        dict(self.candidate, source_ids=["private"]),dict(self.candidate,course="209809")]:
            r = dict(self.report,accepted=[changed])
            self.assertIsNone(a.offer_fields(changed,r,self.window,self.canonical,NOW))
        self.report["accepted"]=[]
        self.assertIsNone(self.fields())
