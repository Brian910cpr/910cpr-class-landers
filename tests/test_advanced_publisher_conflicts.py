import unittest
from scripts.block_start_time_selector import native_occupied_lower_bound
from scripts.layered_publication_adapter import publish
from scripts.layered_selector_adapter import aware

DAY = "2026-12-17"
NOW = aware("2026-12-05T14:00:00-05:00")
TEACHER = "Fixture Instructor"


def offer(cid, family, ident, start="14:00", instructor=TEACHER):
    return dict(courseId=cid, courseFamily=family, offerType="seated_class",
                date=DAY, displayDate=DAY, startTime=start, displayStartTime=start,
                sourceAvailabilityBlock={"sessionId": ident}, instructor=instructor,
                durationMinutes=120, schedulerConsumptionMinutes=120)


def canonical(alias, *, count=1, available=True, start="14:00", end="18:00",
              instructor=TEACHER):
    return dict(source_file="canonical_class_sessions", source_event_id="native-" + alias,
                external_class_id=alias, instructor=instructor, count_available=available,
                active_registration_count=count, start=f"{DAY}T{start}:00-05:00",
                end=f"{DAY}T{end}:00-05:00", course_id="native-course")


def project(offers, sources, page_key="pals"):
    calc = dict(reports=[], projected_sources=sources, counts={}, issues=[])
    return publish(calc, {"page_key": page_key}, [], [], NOW, lambda *_: None, lambda *_: [], offers)


class AdvancedPublisherTests(unittest.TestCase):
    def setUp(self):
        self.acls = offer("acls-renewal", "ACLS", "winner")
        self.pals = offer("pals-provider", "PALS", "legacy-a")
        self.renew = offer("pals-renewal", "PALS", "legacy-b")
        self.sources = [canonical("winner")]

    def test_filter_both_pals_variants_and_keep_exact_acls(self):
        denied = project([self.pals, self.renew], self.sources)
        self.assertEqual(denied["offers"], [])
        self.assertEqual(denied["dates"], [])
        allowed = project([self.acls], self.sources, "acls")
        self.assertEqual(allowed["offers"], [self.acls])

    def test_unknown_or_zero_count_does_not_assert_occupied(self):
        for row in (canonical("winner", count=0), canonical("winner", available=False),
                    dict(canonical("winner"), source_file="legacy")):
            self.assertEqual(project([self.pals], [row])["offers"], [self.pals])

    def test_native_manual_seat_counts_as_occupancy_even_if_external_total_unknown(self):
        snapshot = dict(source="manual", registration_backend="landerware",
                        canonical_recorded_registration_count=1)
        self.assertTrue(native_occupied_lower_bound(snapshot))
        row = dict(canonical("winner", count=None, available=False),
                   native_occupied_lower_bound=native_occupied_lower_bound(snapshot))
        self.assertEqual(project([self.pals], [row])["offers"], [])
        self.assertEqual(project([self.acls], [row])["offers"], [self.acls])
        self.assertIsNone(row["active_registration_count"])
        self.assertFalse(row["count_available"])
        for change in ({"registration_backend":"enrollware"}, {"source":"import"},
                       {"canonical_recorded_registration_count":0},
                       {"canonical_recorded_registration_count":True}):
            self.assertFalse(native_occupied_lower_bound(dict(snapshot, **change)))

    def test_two_verified_collisions_preserve_commitments_without_public_admission(self):
        from copy import deepcopy
        from itertools import permutations
        sources = [*self.sources, canonical("legacy-a")]
        original = deepcopy(sources)
        for rows in permutations(sources):
            for offers in ([self.pals, self.acls], [self.pals], [self.acls]):
                result = project(offers, list(rows))
                self.assertEqual(result["offers"], [])
                self.assertEqual(result["dates"], [])
                self.assertIn(dict(date=DAY, reason="multiple_verified_advanced_seats"), result["reconciliationIssues"])
                self.assertEqual(len(result["layeredDiagnostics"]["projected_sources"]), 2)
        self.assertEqual(sources, original)

    def test_other_instructor_or_nonoverlap_or_nonadvanced_unaffected(self):
        choices = [offer("pals", "PALS", "other", instructor="Other Instructor"),
                   offer("pals", "PALS", "adjacent", start="18:00"),
                   offer("bls", "BLS", "other-family")]
        self.assertCountEqual(project(choices, self.sources)["offers"], choices)

    def test_overlapping_skills_or_private_positive_blocks_without_public_exposure(self):
        skills = offer("pals-skills", "PALS", "skills", start="17:30")
        private = dict(canonical("private"), visibility="private")
        result = project([skills], [private])
        self.assertEqual(result["offers"], [])
        self.assertNotIn("native-private", repr(result["dates"]))


if __name__ == "__main__":
    unittest.main()
