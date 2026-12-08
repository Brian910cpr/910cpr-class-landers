from datetime import datetime, timezone
import unittest
from scripts.reception_offer_feed import build_reception_feed
from scripts.publish_landerware_ical import build_ical

NOW = datetime(2026, 12, 1, 20, tzinfo=timezone.utc)
LABELS = {"359474": "BLS Provider Renewal"}
ROW = dict(course_id="359474", start_at="2026-12-05T14:00:00-05:00",
           end_at="2026-12-05T16:00:00-05:00", checked_at="2026-12-01T19:55:00Z",
           expires_at="2026-12-01T20:10:00Z", visibility="public", bookable=True,
           remaining_capacity=2, registration_url="https://www.910cpr.com/register/?session=12345",
           location="Wilmington; Shipyard Blvd", participant="DO NOT OUTPUT",
           description="DO NOT OUTPUT", instructor="DO NOT OUTPUT")

class ReceptionOfferTests(unittest.TestCase):
    def test_public_offer_only_and_utc(self):
        out = build_reception_feed([ROW, ROW], LABELS, NOW)
        self.assertEqual(out.count("BEGIN:VEVENT"), 1)
        self.assertIn("DTSTART:20261205T190000Z", out)
        self.assertIn("SUMMARY:OFFER: BLS Provider Renewal", out)
        self.assertNotIn("DO NOT OUTPUT", out)
        self.assertNotIn("STATUS:CONFIRMED", out)

    def test_fails_closed(self):
        for change in ({"visibility":"private"}, {"remaining_capacity":0},
                       {"bookable":False}, {"checked_at":"2026-12-01T19:40:00Z"},
                       {"expires_at":"2026-12-01T20:00:00Z"}, {"location":"Private home"},
                       {"course_id":"unknown"}, {"start_at":"2026-12-05T14:00"},
                       {"registration_url":"mailto:brian@910cpr.com"},
                       {"registration_url":"https://www.910cpr.com/register/?session=1&email=x"},
                       {"registration_url":"https://coastalcprtraining.enrollware.com/enroll?id=1"}):
            with self.subTest(change=change):
                self.assertNotIn("BEGIN:VEVENT", build_reception_feed([ROW | change], LABELS, NOW))

    def test_expiry_is_removed_and_id_stable(self):
        first = build_reception_feed([ROW], LABELS, NOW)
        second = build_reception_feed([ROW | {"remaining_capacity":1}], LABELS, NOW)
        self.assertEqual(first, second)
        self.assertNotIn("BEGIN:VEVENT", build_reception_feed([ROW | {"remaining_capacity":0}], LABELS, NOW))
        self.assertTrue(all(len(line.encode()) <= 75 for line in first.split("\r\n")))

    def test_existing_sessions_feed_preserves_anchors(self):
        payload = {"generated_at": "2026-12-01T20:00:00Z", "sessions": [
            {"session_id": "test-existing-session", "course_name": "Booked BLS class",
             "start_at": "2026-12-05T19:00:00Z", "end_at": "2026-12-05T21:00:00Z"}]}
        ordinary = build_ical(payload)
        with_offer = build_ical(payload, verified_offers=[ROW], course_labels=LABELS, now=NOW)
        with_claimed = build_ical(payload, verified_offers=[ROW | {"remaining_capacity": 0}],
                                  course_labels=LABELS, now=NOW)
        self.assertEqual(ordinary, with_claimed)
        self.assertEqual(with_offer.count("BEGIN:VCALENDAR"), 1)
        self.assertEqual(with_offer.count("BEGIN:VEVENT"), 2)
        self.assertIn("SUMMARY:Booked BLS class\r\n", with_offer)
        self.assertIn("SUMMARY:OFFER: BLS Provider Renewal\r\n", with_offer)
        self.assertEqual(with_offer.count("STATUS:CONFIRMED"), 1)
        self.assertEqual(with_offer.count("STATUS:TENTATIVE"), 1)
        self.assertIn("TRANSP:TRANSPARENT", with_offer)

if __name__ == "__main__":
    unittest.main()
