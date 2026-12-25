from copy import deepcopy
from datetime import datetime
import unittest

from scripts.project_group_availability import public_group_projection


P = "2026-12-20T19:00:00Z"
NOW = datetime.fromisoformat("2026-12-20T14:20:00+00:00")
PROOF = dict(state="complete", observed_at="2026-12-20T14:18:00Z",
             valid_until="2026-12-20T14:27:00Z", start="2026-12-20T17:30:00Z",
             end="2026-12-21T01:00:00Z")


class GroupProjectionTests(unittest.TestCase):
    def setUp(self):
        i = "private-instructor"
        self.key = "group-family-friends"
        self.data = dict(
            proposals=[dict(instructor=i, profile_key=self.key, setting="facility",
                            program="Group Family & Friends CPR", start=P)],
            eligibility=[dict(PROOF, instructor=i, profile_key=self.key, setting="facility",
                              qualified=True, availability_source="qualified-group-instructor",
                              native_group_program_key=self.key)],
            onsite_plans=[dict(PROOF, instructor=i, profile_key=self.key, setting="facility",
                               clear=True, start_at=P, max_people=14, lead_minutes=60,
                               cleanup_minutes=60)],
            sources=[dict(PROOF, instructor=i, kind=kind, blocks=[])
                     for kind in ("calendar", "commitments", "holds")],
        )

    def windows(self, data=None):
        return public_group_projection(self.data if data is None else data, NOW)["windows"]

    def test_minimum_window_and_private_source_redaction(self):
        feed = public_group_projection(self.data, NOW)
        r, = feed["windows"]
        self.assertEqual((r["windowStart"], r["start"], r["windowEnd"]),
                         ("2026-12-20T18:00:00Z", P, "2026-12-20T22:00:00Z"))
        self.assertEqual(r["maxPeople"], 14)
        self.assertEqual(feed["validUntil"], PROOF["valid_until"])
        self.assertNotIn("private-instructor", str(feed))

    def test_all_sources_block_then_fresh_proof_reopens(self):
        for j in range(3):
            a = deepcopy(self.data)
            a["sources"][j]["blocks"] = [{"start": "2026-12-20T21:59:00Z",
                                          "end": "2026-12-20T22:00:00Z"}]
            self.assertEqual(self.windows(a), [])
        self.assertEqual(len(self.windows()), 1)

    def test_incomplete_wrong_instructor_duplicate_or_stale_inputs(self):
        for changes in ({"state": "partial"}, {"instructor": "different"},
                        {"observed_at": "2026-12-20T14:10:00Z"},
                        {"end": "2026-12-20T21:00:00Z"}):
            a = deepcopy(self.data)
            a["sources"][1].update(changes)
            self.assertEqual(self.windows(a), [])
        self.data["sources"].append(deepcopy(self.data["sources"][0]))
        self.assertEqual(self.windows(), [])

    def test_onsite_extra_time_and_half_open_edges(self):
        self.data["onsite_plans"][0]["lead_minutes"] = 90
        block = self.data["sources"][0]["blocks"]
        block.append(dict(start="2026-12-20T17:31:00Z", end="2026-12-20T17:45:00Z"))
        self.assertEqual(self.windows(), [])
        block[0].update(start="2026-12-20T17:00:00Z", end="2026-12-20T17:30:00Z")
        self.assertEqual(len(self.windows()), 1)

    def test_longer_course_uses_canonical_profile_duration(self):
        for name in ("proposals", "eligibility", "onsite_plans"):
            self.data[name][0]["profile_key"] = "group-bls-provider"
        self.data["proposals"][0]["program"] = "Group BLS Provider"
        self.data["eligibility"][0]["canonical_course_key"] = "aha-bls-provider"
        self.data["sources"][1]["end"] = "2026-12-20T22:00:00Z"
        self.assertEqual(self.windows(), [])
        self.data["sources"][1]["end"] = "2026-12-20T22:30:00Z"
        self.assertEqual(self.windows()[0]["windowEnd"], "2026-12-20T22:30:00Z")

    def test_advanced_qualification_does_not_stand_in_for_amy_approval(self):
        for name in ("proposals", "eligibility", "onsite_plans"):
            self.data[name][0]["profile_key"] = "group-acls"
        self.data["proposals"][0]["program"] = "Group ACLS"
        self.data["eligibility"][0]["canonical_course_key"] = "aha-acls-provider-renewal"
        self.assertEqual(self.windows(), [])
        self.data["eligibility"][0]["availability_source"] = "amy-approved"
        self.assertEqual(self.windows()[0]["windowEnd"], "2026-12-21T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
