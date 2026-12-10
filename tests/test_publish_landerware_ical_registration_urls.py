import unittest

from scripts.publish_landerware_ical import build_ical


class PublicCalendarLinksTest(unittest.TestCase):
    def render(self, url):
        return build_ical(
            {
                "generated_at": "2026-12-08T10:00:00Z",
                "sessions": [
                    {
                        "session_id": "example-class",
                        "start_at": "2026-12-08T15:15:00Z",
                        "end_at": "2026-12-08T17:45:00Z",
                        "course_name": "Example class",
                        "location_name": "Shipyard",
                        "registration_url": url,
                    }
                ],
            }
        )

    def test_unapproved_links_are_omitted_without_changing_event(self):
        baseline = self.render(None)
        for url in (
            "https://coastalcprtraining.enrollware.com/enroll?id=123",
            "https://910cpr.com.example.test/register/",
            "https://some-user@910cpr.com/register/",
            "http://910cpr.com/register/",
            "https://910cpr.com/register/\r\nSUMMARY:Invalid",
            "https://910cpr.com/register/ ",
            "javascript:alert(1)",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.render(url), baseline)
        self.assertIn("DTSTART:20261208T151500Z", baseline)
        self.assertIn("STATUS:CONFIRMED", baseline)

    def test_owned_https_registration_url_survives(self):
        url = "https://www.910cpr.com/register/?session=123"
        link = "URL:" + url + "\r\n"
        self.assertIn(link, self.render(url))
        self.assertEqual(self.render(url).replace(link, ""), self.render(None))


if __name__ == "__main__":
    unittest.main()
