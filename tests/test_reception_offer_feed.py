from datetime import datetime, timezone
import unittest
from scripts.reception_offer_feed import build_reception_feed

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
        self.assertIn("SUMMARY:BLS Provider Renewal", out)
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

if __name__ == "__main__":
    unittest.main()
