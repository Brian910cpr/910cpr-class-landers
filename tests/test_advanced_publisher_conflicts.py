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

    def test_pals_first_seat_preserves_nonoverlapping_skills_consumption_edges(self):
        # Owner doctrine: the planted PALS seat wins against competing full
        # advanced choices; skills are eligible only if actual consumption fits.
        # This is the imported-choice publisher boundary, not payment proof.
        winner = offer("pals-renewal", "PALS", "pals-winner")
        source = canonical("pals-winner", end="16:00")
        rivals = [offer("acls-initial", "ACLS", "rival-a"),
                  offer("acls-renewal", "ACLS", "rival-b"),
                  offer("pals-initial", "PALS", "rival-c")]
        def skills(cid, family, identity, start, minutes):
            return dict(offer(cid, family, identity, start=start),
                        durationMinutes=45, schedulerConsumptionMinutes=minutes)
        before = skills("acls-skills", "ACLS", "before", "13:00", 60)
        after = skills("pals-skills", "PALS", "after", "16:00", 60)
        spill = skills("pals-skills", "PALS", "spill", "13:00", 75)
        result = project([winner, *rivals, before, after, spill], [source])
        self.assertCountEqual(result["offers"], [winner, before, after])
        self.assertIn("advanced_overlap_with_verified_seat",
                      result["rejectionReasonCounts"])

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

    def test_two_verified_collisions_flag_neither_erased(self):
        result = project([self.pals, self.acls], [*self.sources, canonical("legacy-a")])
        self.assertCountEqual(result["offers"], [self.pals, self.acls])
        self.assertIn(dict(date=DAY, reason="multiple_verified_advanced_seats"), result["reconciliationIssues"])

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


    def test_unverified_positive_is_hold_not_second_verified_seat(self):
        for change in (
            {"explicit_canonical_provenance": False},
            {"instructor_unassigned": True},
            {"normalization_issue": "fixture_uncertain"},
            {"source_event_id": "", "external_class_id": "winner"},
            {"count_available": True, "active_registration_count": 0,
             "native_occupied_lower_bound": True},
            {"count_available": False, "active_registration_count": 1,
             "native_occupied_lower_bound": True},
        ):
            with self.subTest(change=change):
                row = dict(canonical("winner"), **change)
                result = project([self.pals], [row, canonical("legacy-a")])
                self.assertEqual(result["offers"], [])
                self.assertIn("advanced_overlap_with_unverified_occupancy",
                              result["rejectionReasonCounts"])
                self.assertNotIn(dict(date=DAY, reason="multiple_verified_advanced_seats"),
                                 result["reconciliationIssues"])

    def test_unverified_own_alias_cannot_retain_conflicting_choice(self):
        own = dict(canonical("legacy-a"), explicit_canonical_provenance=False)
        result = project([self.pals, self.acls], [own, canonical("winner")])
        self.assertEqual(result["offers"], [])
        self.assertIn("advanced_overlap_with_verified_seat", result["rejectionReasonCounts"])
        self.assertIn("advanced_overlap_with_unverified_occupancy", result["rejectionReasonCounts"])
        self.assertNotIn(dict(date=DAY, reason="multiple_verified_advanced_seats"),
                         result["reconciliationIssues"])

    def test_independent_explicit_hold_blocks_only_intersecting_instructor(self):
        hold = dict(canonical("hold", count=None, available=False),
                    source_file="blocked_calendar", kind="hold")
        result = project([self.pals], [hold])
        self.assertEqual(result["offers"], [])
        self.assertIn("advanced_overlap_with_unverified_occupancy",
                      result["rejectionReasonCounts"])
        for other in (dict(hold, instructor="Other Instructor"),
                      dict(hold, end=f"{DAY}T14:00:00-05:00",
                           start=f"{DAY}T13:00:00-05:00")):
            self.assertEqual(project([self.pals], [other])["offers"], [self.pals])


if __name__ == "__main__":
    unittest.main()
