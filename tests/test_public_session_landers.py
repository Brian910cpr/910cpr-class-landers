from datetime import datetime, timedelta
import json
from pathlib import Path
import unittest

from scripts import build_landers


class PublicSessionLanderTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 8, 7, 12, 0, tzinfo=build_landers.TZ)

    def session(self, session_id, course_id, course_name, days=1, enrolled=0):
        return {
            "session_id": str(session_id),
            "course_id": str(course_id),
            "course_name": course_name,
            "start_at": (self.now + timedelta(days=days)).isoformat(),
            "session_status": "published",
            "registration_status": "open",
            "registration_url": f"https://coastalcprtraining.enrollware.com/enroll?id={session_id}",
            "enrolled_count": enrolled,
        }

    def test_zero_enrollment_public_session_is_direct_bookable(self):
        self.assertTrue(build_landers.is_public_direct_bookable_session(self.session(101, 1, "AHA BLS Provider")))
        self.assertTrue(build_landers.is_session_lander_candidate(self.session(101, 1, "AHA BLS Provider")))

    def test_seated_closed_session_still_gets_a_durable_lander(self):
        session = self.session(101, 1, "AHA BLS Provider", enrolled=1)
        session["registration_status"] = "full"
        session["is_full"] = True
        self.assertFalse(build_landers.is_public_direct_bookable_session(session))
        self.assertTrue(build_landers.is_session_lander_candidate(session))

    def test_explicit_nonpublic_visibility_is_not_a_lander_candidate_even_when_seated(self):
        for visibility in ("private", " Unlisted ", "INTERNAL"):
            with self.subTest(visibility=visibility):
                session = self.session(101, 1, "AHA BLS Provider", enrolled=1)
                session.update(visibility=visibility, public_direct_booking=True)
                self.assertFalse(build_landers.is_session_lander_candidate(session))
                self.assertFalse(build_landers.is_public_direct_bookable_session(session))
                self.assertFalse(build_landers.public_indexable_session(session, session["registration_url"]))
        public = self.session(102, 1, "AHA BLS Provider", enrolled=1)
        public.update(visibility="public", public_direct_booking=True)
        self.assertTrue(build_landers.is_session_lander_candidate(public))
        self.assertTrue(build_landers.public_indexable_session(public, public["registration_url"]))

    def test_historical_source_cannot_revive_privacy_tombstone(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.html"
            tombstone = '<meta name="robots" content="noindex,nofollow"><h1>This class is not publicly listed</h1>'
            path.write_text(tombstone, encoding="utf-8")
            self.assertFalse(build_landers.historical_lander_may_render(path))
            self.assertEqual(tombstone, path.read_text(encoding="utf-8"))
            path.write_text('<meta name="robots" content="noindex,follow"><h1>Current course options</h1>', encoding="utf-8")
            self.assertTrue(build_landers.historical_lander_may_render(path))

    def route_row(self, sid=101, **changes):
        row = self.session(sid, 1, "AHA BLS Provider", enrolled=1)
        row.update(location_display="::Synthetic public room",
                   end_at=(self.now + timedelta(days=1, hours=2)).isoformat(),
                   visibility="public", public_direct_booking=True)
        row.update(changes)
        return row

    def test_current_route_admission_preserves_public_and_rejects_ambiguous_or_unknown(self):
        good = self.route_row()
        self.assertEqual({"101": good}, build_landers.current_detail_routes([good], self.now))
        for rejected in (
            self.route_row(102, visibility="private"),
            self.route_row(103, registration_url=""),
            self.route_row(104, registration_url="https://coastalcprtraining.enrollware.com/enroll?id=105"),
            self.route_row(106, registration_url="https://coastalcprtraining.enrollware.com/enroll?id=106&id=107"),
            self.route_row(108, end_at=""),
            self.route_row(109, public_direct_booking=False),
            self.route_row(110, registration_status="closed"),
        ):
            with self.subTest(rejected=rejected["session_id"]):
                self.assertEqual({"101": good}, build_landers.current_detail_routes([good, rejected], self.now))
        conflicting = dict(good, visibility="unlisted")
        other = self.route_row(201)
        self.assertEqual({"201": other}, build_landers.current_detail_routes([good, conflicting, other], self.now))

    def test_successor_requires_current_matching_course_and_exact_legacy_identity(self):
        historical = self.route_row(101, replacement_session_id="102")
        target = self.route_row(102)
        routes = build_landers.current_detail_routes([target], self.now)
        self.assertEqual("/classes/102.html", build_landers.admitted_successor_url(historical, routes))
        self.assertEqual("", build_landers.admitted_successor_url(historical, {}))
        self.assertEqual("", build_landers.admitted_successor_url(historical, {"102": dict(target, course_id="9")}))
        self.assertEqual("", build_landers.admitted_successor_url(historical, {"102": dict(target, source="landerware_event")}))
        self.assertEqual("", build_landers.admitted_successor_url(dict(historical, replacement_session_id="101"), {"101": historical}))

    def test_no_schema_offer_when_registration_action_is_unavailable(self):
        schema = build_landers.make_schema("AHA BLS Provider", self.now, "Synthetic room",
            "Wilmington", "NC", "", self_url="https://www.910cpr.com/classes/101.html")
        self.assertNotIn('"offers"', schema)
        self.assertNotIn('"sameAs"', schema)
        self.assertIn('"Event"', schema)

    def test_past_real_session_is_noindex_follow(self):
        session = self.session(101, 1, "AHA BLS Provider", days=-1)
        register_url = session["registration_url"]
        status = build_landers.session_lander_status(session, register_url, build_landers.parse_dt(session["start_at"]), self.now)
        self.assertEqual("completed", status)
        self.assertEqual("noindex,follow", build_landers.robots_for_lander_status(status, register_url))

    def test_customer_facing_lifecycle_states_are_distinct(self):
        sold_out = self.session(102, 1, "AHA BLS Provider")
        sold_out["registration_status"] = "full"
        self.assertEqual(
            "sold_out",
            build_landers.session_lander_status(sold_out, sold_out["registration_url"], build_landers.parse_dt(sold_out["start_at"]), self.now),
        )

        cancelled = self.session(103, 1, "AHA BLS Provider")
        cancelled["session_status"] = "cancelled"
        self.assertEqual(
            "cancelled",
            build_landers.session_lander_status(cancelled, cancelled["registration_url"], build_landers.parse_dt(cancelled["start_at"]), self.now),
        )

        rescheduled = self.session(104, 1, "AHA BLS Provider")
        rescheduled["session_status"] = "rescheduled"
        rescheduled["replacement_session_id"] = "105"
        self.assertEqual(
            "rescheduled",
            build_landers.session_lander_status(rescheduled, rescheduled["registration_url"], build_landers.parse_dt(rescheduled["start_at"]), self.now),
        )
        self.assertEqual("/classes/105.html", build_landers.replacement_session_url(rescheduled))

    def test_schema_reflects_cancelled_and_sold_out_truth(self):
        cancelled = build_landers.make_schema(
            "AHA BLS Provider",
            self.now,
            "4018 Shipyard Blvd",
            "Wilmington",
            "NC",
            "https://coastalcprtraining.enrollware.com/enroll?id=103",
            self_url="https://www.910cpr.com/classes/103.html",
            lifecycle_status="cancelled",
        )
        self.assertIn("EventCancelled", cancelled)
        self.assertNotIn('"offers"', cancelled)

        sold_out = build_landers.make_schema(
            "AHA BLS Provider",
            self.now,
            "4018 Shipyard Blvd",
            "Wilmington",
            "NC",
            "https://coastalcprtraining.enrollware.com/enroll?id=104",
            self_url="https://www.910cpr.com/classes/104.html",
            lifecycle_status="sold_out",
        )
        self.assertIn("SoldOut", sold_out)

    def test_sidebar_has_one_next_session_for_every_other_current_course(self):
        current = self.session(101, 1, "AHA BLS Provider")
        sessions = [
            current,
            self.session(102, 1, "AHA BLS Provider", days=2),
            self.session(201, 2, "AHA ACLS Provider", days=4),
            self.session(202, 2, "AHA ACLS Provider", days=3),
            self.session(301, 3, "AHA PALS Provider", days=5),
        ]
        other = build_landers.get_other_current_courses(current, sessions, self.now)
        self.assertEqual(["202", "301"], [row["session_id"] for row in other])
        html = build_landers.render_current_courses_sidebar_html(other)
        self.assertIn('/classes/202.html', html)
        self.assertIn('/classes/301.html', html)
        self.assertNotIn('/classes/201.html', html)
        self.assertNotIn('/classes/102.html', html)

    def test_class_templates_cache_bust_the_changed_stylesheet(self):
        self.assertIn('href="{LANDER_CSS_URL}"', build_landers.TEMPLATE)
        self.assertIn("?v=", build_landers.LANDER_CSS_URL)

    def test_deterministic_lifecycle_fixtures_render_customer_truth(self):
        fixtures = json.loads(
            (Path(__file__).parent / "fixtures" / "public_session_lifecycle.json").read_text(encoding="utf-8")
        )
        expected_event = {
            "scheduled": "EventScheduled",
            "sold_out": "EventScheduled",
            "cancelled": "EventCancelled",
            "rescheduled": "EventRescheduled",
            "completed": "EventScheduled",
        }
        prohibited = ("mapped", "mapping", "inventory", "renderer", "generator", "diagnostic")
        for fixture in fixtures:
            session = self.session(fixture["id"], 1, "AHA BLS Provider", days=fixture["days"])
            session.update({key: value for key, value in fixture.items() if key not in {"id", "state", "days"}})
            status = build_landers.session_lander_status(
                session, session["registration_url"], build_landers.parse_dt(session["start_at"]), self.now
            )
            self.assertEqual(fixture["state"], status)
            presentation = build_landers.lifecycle_presentation(
                status,
                "BLS",
                "Wilmington",
                "/bls.html",
                session["registration_url"],
                build_landers.replacement_session_url(session),
                build_landers.parse_dt(session["start_at"]),
            )
            rendered = " ".join(presentation.values())
            self.assertIn('/bls.html', rendered) if status != "scheduled" and status != "rescheduled" else None
            self.assertFalse(any(term in rendered.lower() for term in prohibited))
            robots = build_landers.robots_for_lander_status(status, session["registration_url"])
            expected_robots = "noindex,nofollow" if status == "unavailable" else ("noindex,follow" if status == "completed" else "index,follow")
            self.assertEqual(expected_robots, robots)
            if status in {"unavailable", "completed"}:
                self.assertFalse(build_landers.status_is_indexable(status, session["registration_url"]))
            else:
                schema = build_landers.make_schema(
                    "AHA BLS Provider",
                    build_landers.parse_dt(session["start_at"]),
                    "4018 Shipyard Blvd",
                    "Wilmington",
                    "NC",
                    session["registration_url"],
                    self_url=f'https://www.910cpr.com/classes/{fixture["id"]}.html',
                    lifecycle_status=status,
                    successor_url=build_landers.replacement_session_url(session),
                )
                self.assertIn(expected_event[status], schema)
            if status in {"completed", "cancelled", "rescheduled", "unavailable"}:
                self.assertNotIn("Continue to Registration", rendered)

    def test_orphaned_expired_static_lander_is_retired_without_javascript(self):
        stale = '''<!doctype html><html><head>
<meta name="description" content="Book this class.">
<meta name="robots" content="index,follow">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"Event","name":"AHA Heartsaver First Aid CPR AED","startDate":"2026-08-01T17:30:00-04:00","eventStatus":"https://schema.org/EventScheduled","offers":{"@type":"Offer","url":"https://coastalcprtraining.enrollware.com/enroll?id=1","availability":"https://schema.org/InStock"}}</script>
</head><body><div class="cta-panel"><p class="cta-panel-label">Reserve your seat</p><p class="cta-panel-copy">Book now.</p><div class="cta-row"><a class="button primary" href="https://coastalcprtraining.enrollware.com/enroll?id=1">Continue to Registration</a></div></div>
<section id="upcoming-times" data-empty-link="/heartsaver.html"><h2>Latest Heartsaver class dates</h2><a href="/classes/2.html">Book This Class</a></section>
<aside class="current-courses-sidebar"><a href="/classes/3.html">Old class</a></aside>
<script>const pageContext = {is_past_session: false, register_url: "https://coastalcprtraining.enrollware.com/enroll?id=1", course_page_url: "https://coastalcprtraining.enrollware.com/schedule", class_status: "scheduled"};</script>
</body></html>'''
        retired, changed = build_landers.retire_expired_static_lander_html(stale, self.now)
        self.assertTrue(changed)
        self.assertIn('content="noindex,follow"', retired)
        self.assertIn("This class has ended", retired)
        self.assertIn('href="/heartsaver.html"', retired)
        self.assertIn('is_past_session: true', retired)
        self.assertIn('register_url: ""', retired)
        self.assertIn('class_status: "completed"', retired)
        self.assertNotIn("EventScheduled", retired)
        self.assertNotIn("Continue to Registration", retired)
        self.assertNotIn("Latest Heartsaver class dates", retired)
        self.assertNotIn("Old class", retired)


if __name__ == "__main__":
    unittest.main()
