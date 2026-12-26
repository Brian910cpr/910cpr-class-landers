"""Customer-facing scheduled seats use live capacity, independent of course filters."""
import json
from pathlib import Path
import unittest
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SID = "lw-00000000-0000-4000-8000-000000000001"


class AnchorSeatBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = sync_playwright().start()
        cls.browser = cls.p.chromium.launch(channel="chrome", headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.p.stop()

    def open(self, width, remaining=9):
        ctx = self.browser.new_context(viewport={"width":width,"height":900})
        self.addCleanup(ctx.close)
        ctx.add_init_script("{const D=Date;globalThis.Date=class extends D{constructor(...a){super(...(a.length?a:['2031-01-01T12:00:00Z']));}static now(){return +new D('2031-01-01T12:00:00Z');}};}")
        course = dict(courseId="359474",courseName="AHA BLS Provider Renewal",courseFamily="BLS",
            offerType="seated_class",availabilityBlockId="seated:request-fixture",session_id=SID,
            date="2031-01-03",startTime="10:30",displayStartTime="10:30 AM",durationMinutes=120,
            location="Wilmington; Shipyard Blvd",instructor="Fixture Instructor")
        payload = dict(schemaVersion="selector-resolved-availability.v1",pageKey="bls",publicPage="docs/bls.html",
            generatedAt="2031-01-01T11:59:00Z",validUntil="2031-01-01T12:14:00Z",
            liveAvailabilityGuard=dict(enabled=True,renderedDates=[course["date"]],sourceBlocksUsed=[course["availabilityBlockId"]]),
            dates=[dict(date=course["date"],startTimes=[dict(startTime=course["startTime"],courses=[course])])])
        def serve(route):
            path = urlparse(route.request.url).path
            if path.endswith("/generic/form"):
                route.fulfill(json=dict(ok=True,selection=dict(course="359474",session=SID),
                    profile=dict(schemaVersion="native-checkout.form.v1",baseCents=7500),
                    session=dict(startsAt="2031-01-03T15:30:00Z",remainingSeats=remaining)))
            elif path == "/data/block-selector-availability/bls.json":
                route.fulfill(json=payload)
            else:
                f = ROOT / "docs" / path.lstrip("/")
                if f.is_file():
                    route.fulfill(path=str(f))
                else:
                    route.fulfill(body="")
        ctx.route("**/*",serve)
        page=ctx.new_page()
        page.goto("https://www.910cpr.com/bls.html",wait_until="networkidle")
        return page

    def test_open_anchor_is_featured_with_exact_link_on_mobile_and_desktop(self):
        for width in [390,1440]:
            with self.subTest(width=width):
                page=self.open(width)
                section=page.locator("#scheduled-seat-offers")
                section.wait_for(state="visible")
                self.assertIn("AHA BLS Provider Renewal",section.inner_text())
                self.assertIn("9 seats available",section.inner_text())
                self.assertEqual("/register/checkout/?session="+SID,section.locator("a").get_attribute("href"))
                self.assertEqual("true",page.locator('[data-course-id="209806"]').first.get_attribute("aria-pressed"))
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))

    def test_no_featured_payment_link_for_sold_out_session(self):
        page=self.open(390,remaining=0)
        self.assertTrue(page.locator("#scheduled-seat-offers").is_hidden())
        self.assertEqual(0,page.locator("#scheduled-seat-offers a").count())


if __name__ == "__main__":
    unittest.main()
