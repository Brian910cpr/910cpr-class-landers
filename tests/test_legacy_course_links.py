import unittest
from scripts.legacy_course_links import repaired_links

CFG = {
    "acls": {"output_path": "docs/acls.html", "course_options": [{"course_id": "241108"}]},
    "heartsaver": {"output_path": "docs/heartsaver.html", "course_options": [{"course_id": "209809"}]},
    "uscg-first-aid-cpr-aed": {"output_path": "docs/courses/uscg-first-aid-cpr-aed.html", "course_options": [{"course_id": "209809"}]},
}
SCENE = '''<title>Old useful ACLS title</title><meta name="robots" content="index,follow">
<p>Tuesday, December 8 at 2:00 PM</p>
<a href="/register/?session=888">Continue to Registration</a>
<a href="/register/?session=999">Register</a>
<a href="/classes/777.html">Book This Class</a>
<a href="/classes/666.html">Read the class description</a>
<a href="https://coastalcprtraining.enrollware.com/schedule#ct241108">See upcoming ACLS classes</a>
<div data-empty-link="https://coastalcprtraining.enrollware.com/schedule#ct241108"></div>
<script>const pageContext = {
 course_id: "241108",
 course_name: "AHA ACLS",
 register_url: "/register/?session=888",
 schedule_url: "https://coastalcprtraining.enrollware.com/schedule#ct241108"
};</script>'''

class TestLegacyCourseLinks(unittest.TestCase):
    def test_only_obsolete_routes_change(self):
        result = repaired_links(SCENE, CFG, {"999"})
        self.assertIn('<title>Old useful ACLS title</title>', result)
        self.assertIn('content="index,follow"', result)
        self.assertIn('Tuesday, December 8 at 2:00 PM', result)
        self.assertIn('href="/acls.html">See current dates', result)
        self.assertIn('href="/register/?session=999">Register', result)
        self.assertIn('href="/classes/666.html">Read the class description', result)
        self.assertIn('data-empty-link="/acls.html"', result)
        self.assertIn('register_url: ""', result)
        self.assertNotIn("enrollware.com", result)
        self.assertNotIn("session=888", result)
        self.assertNotIn("/classes/777.html", result)
        self.assertEqual(repaired_links(result, CFG, {"999"}), result)

    def test_known_exact_session_is_preserved(self):
        result = repaired_links(SCENE, CFG, {"888", "999", "777"})
        self.assertIn('href="/register/?session=888">Continue to Registration', result)
        self.assertIn('href="/classes/777.html">Book This Class', result)
        self.assertIn('register_url: "/register/?session=888"', result)

    def test_explicit_maritime_route_and_billing_neutral_request(self):
        sample = SCENE.replace("241108", "209809").replace("AHA ACLS", "USCG First Aid")
        sample += '<a href="mailto:brian@910cpr.com?subject=Heartsaver%20class%20request%3A%202030-01-01%2014%3A00">Request This Session</a>'
        result = repaired_links(sample, CFG, set())
        self.assertIn('href="/courses/uscg-first-aid-cpr-aed.html">See current dates', result)
        self.assertIn('>Request This Session</a>', result)

    def test_structured_offer_preserves_only_verified_checkout(self):
        ld = '<script type="application/ld+json">{"@type":"Event","name":"Legacy ACLS","offers":{"url":"https://coastalcprtraining.enrollware.com/enroll?id=888"},"sameAs":"https://coastalcprtraining.enrollware.com/enroll?id=888"}</script>'
        missing = repaired_links(SCENE + ld, CFG, set())
        self.assertNotIn('"offers"', missing)
        self.assertNotIn('"sameAs"', missing)
        self.assertIn('"name": "Legacy ACLS"', missing)
        valid = repaired_links(SCENE + ld, CFG, {"888"})
        self.assertIn('"url": "https://www.910cpr.com/register/?session=888"', valid)

    def test_native_only_structured_offer_is_not_left_on_historic_page(self):
        ld = '<script type="application/ld+json">{"@type":"Event","offers":[{"url":"/register/?session=888"},{"url":"/register/?session=999"},{"url":"/classes/777.html"}],"sameAs":["/register/?session=888","https://example.invalid/info"]}</script>'
        result = repaired_links(SCENE + ld, CFG, {"999"})
        structured = result.split('<script type="application/ld+json">', 1)[1]
        self.assertNotIn("session=888", structured)
        self.assertNotIn("/classes/777.html", structured)
        self.assertIn('"/register/?session=999"', structured)
        self.assertIn('"https://example.invalid/info"', structured)
        self.assertEqual(repaired_links(result, CFG, {"999"}), result)

    def test_ambiguous_legacy_structured_offer_cannot_be_promoted(self):
        for url in (
            "https://coastalcprtraining.enrollware.com/enroll?id=999&id=888",
            "https://coastalcprtraining.enrollware.com/enroll?id=999&id=999",
            "https://coastalcprtraining.enrollware.com/enroll?id=999&classid=888",
            "https://coastalcprtraining.enrollware.com/schedule?id=999",
            "https://coastalcprtraining.enrollware.com/enroll?id=999#old",
        ):
            with self.subTest(url=url):
                ld = '<script type="application/ld+json">{"@type":"Event","offers":{"url":"' + url + '"}}</script>'
                structured = repaired_links(SCENE + ld, CFG, {"999"}).split('<script type="application/ld+json">', 1)[1]
                self.assertNotIn('"offers"', structured)

    def test_ambiguous_native_identity_cannot_survive_as_booking_action(self):
        for url in (
            "/register/?session=999&session=",
            "/register/?session=999&session=999",
            "/register/?session=999&id=888",
            "/register/?session=999&SESSION=888",
            "/register/?session_id=999",
            "/register/?session=",
        ):
            with self.subTest(url=url):
                sample = SCENE + '<a href="' + url + '">Register</a>'
                sample += '<script type="application/ld+json">{"@type":"Event","offers":{"url":"' + url + '"}}</script>'
                result = repaired_links(sample, CFG, {"999"})
                self.assertNotIn('href="' + url + '"', result)
                self.assertNotIn('"offers"', result)
                self.assertIn('href="/register/?session=999">Register', result)
        valid = "/register/?session=999&utm_source=calendar"
        self.assertIn(valid, repaired_links(SCENE + '<a href="' + valid + '">Register</a>', CFG, {"999"}))

    def test_unrelated_structured_data_preserved_byte_for_byte(self):
        ld = '<script type="application/ld+json">{"@type":"Organization","url":"https://www.910cpr.com/"}</script>'
        self.assertTrue(repaired_links(SCENE + ld, CFG, set()).endswith(ld))

    def test_retired_and_nonclass_pages_unchanged(self):
        for page in [SCENE + "This class is not publicly listed", "<h1>Index</h1>" ]:
            self.assertEqual(repaired_links(page, CFG, set()), page)

if __name__ == "__main__":
    unittest.main()
