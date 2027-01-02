from copy import deepcopy
from datetime import datetime, timezone
import unittest

from scripts.build_group_instructor_windows import public_instructor_windows


class GroupInstructorWindowsTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 7, 13, tzinfo=timezone.utc)
        self.row = dict(
            instructor="private-instructor", eligible_for_group=True, instructor_qualified=True,
            calendar_complete=True, commitments_complete=True, onsite_policy_clear=True,
            program="AHA BLS Group",profile_key="group-bls-provider", canonical_course_key="aha-bls-provider",
            availability_source="qualified-group-instructor",setting="facility",duration_minutes=150,max_people=15,start="2026-12-07T19:00:00Z",
            coverage=dict(instructor="private-instructor",observed_at="2026-12-07T12:58:00Z",
                          valid_until="2026-12-07T13:06:00Z",start="2026-12-07T18:00:00Z",end="2026-12-07T22:30:00Z"),
            blockers=[])
    def window(self, *rows):
        return public_instructor_windows(rows, self.now)["windows"]
    def test_exact_eastern_four_hour_example_and_redaction(self):
        feed=public_instructor_windows([self.row],self.now)
        self.assertEqual(feed["validUntil"],"2026-12-07T13:06:00Z")
        (r,)=feed["windows"]
        self.assertEqual((r["windowStart"],r["start"],r["windowEnd"]),
                         ("2026-12-07T18:00:00Z","2026-12-07T19:00:00Z","2026-12-07T22:30:00Z"))
        self.assertNotIn("private-instructor",str(feed))
    def test_gap_and_single_minute_conflicts(self):
        for t,u in [("18:00","18:01"),("22:29","22:30"),("19:30","19:31"),("20:59","21:00")]:
            self.row["blockers"]=[dict(start=f"2026-12-07T{t}:00Z",end=f"2026-12-07T{u}:00Z",kind="cfa_pickup")]
            self.assertEqual(self.window(self.row),[])
    def test_exact_adjacency_does_not_overlap(self):
        self.row["blockers"]=[dict(start="2026-12-07T17:00:00Z",end="2026-12-07T18:00:00Z"),
                              dict(start="2026-12-07T22:30:00Z",end="2026-12-07T23:00:00Z")]
        self.assertEqual(len(self.window(self.row)),1)
    def test_no_splitting_across_two_instructors(self):
        other=deepcopy(self.row)
        self.row["coverage"]["end"]="2026-12-07T20:00:00Z"
        other["instructor"]=other["coverage"]["instructor"]="other"
        other["coverage"]["start"]="2026-12-07T20:00:00Z"
        self.assertEqual(self.window(self.row,other),[])
    def test_longer_course_needs_full_duration_plus_buffers(self):
        self.row.update(program="Group Heartsaver",profile_key="group-heartsaver",
                        canonical_course_key="aha-heartsaver-fa-cpr-aed",duration_minutes=180)
        self.assertEqual(self.window(self.row),[])
        self.row["coverage"]["end"]="2026-12-07T23:00:00Z"
        self.assertEqual(self.window(self.row)[0]["windowEnd"],"2026-12-07T23:00:00Z")
    def test_stale_unqualified_or_incomplete_does_not_offer_start(self):
        for flag in ("eligible_for_group","instructor_qualified","calendar_complete","commitments_complete","onsite_policy_clear"):
            row=deepcopy(self.row)
            row[flag]=False
            self.assertEqual(self.window(row),[])
        self.row["coverage"]["observed_at"]="2026-12-07T12:50:00Z"
        self.assertEqual(self.window(self.row),[])

    def test_group_bls_overrides_individual_duration_and_stated_capacity(self):
        for changes in ({"duration_minutes":120},{"max_people":16},{"setting":"bus"},
                        {"canonical_course_key":"aha-bls-provider-renewal"}):
            bad=dict(self.row,**changes)
            self.assertEqual(self.window(bad),[])
        self.assertEqual(self.window(dict(self.row,setting="bus",max_people=8))[0]["setting"],"bus")

    def test_advanced_requires_amy_and_six_hour_window(self):
        row=dict(self.row,program="Group ACLS",profile_key="group-acls",
                 canonical_course_key="aha-acls-provider-renewal",duration_minutes=240)
        row["coverage"]["end"]="2026-12-08T00:00:00Z"
        self.assertEqual(self.window(row),[])
        row["availability_source"]="amy-approved"
        self.assertEqual(self.window(row)[0]["windowEnd"],"2026-12-08T00:00:00Z")

    def test_family_friends_does_not_require_fake_certificate_parent(self):
        row=dict(self.row,program="Group Family & Friends CPR",profile_key="group-family-friends",
                 canonical_course_key=None,duration_minutes=90)
        self.assertEqual(self.window(row),[])
        row["native_group_program_key"]="group-family-friends"
        self.assertEqual(self.window(row)[0]["windowEnd"],"2026-12-07T22:00:00Z")

    def test_verified_group_bls_reopens_after_a_hold_and_requires_fresh_proof(self):
        self.assertEqual(len(self.window(self.row)),1)
        held=deepcopy(self.row)
        held["blockers"]=[dict(start="2026-12-07T19:00:00Z",end="2026-12-07T21:30:00Z",kind="checkout_hold")]
        self.assertEqual(self.window(held),[])
        self.assertEqual(public_instructor_windows([self.row],datetime(2026,12,7,13,6,tzinfo=timezone.utc))["windows"],[])
        renewed=deepcopy(self.row)
        renewed["coverage"].update(observed_at="2026-12-07T13:09:00Z",valid_until="2026-12-07T13:18:00Z")
        restored=public_instructor_windows([renewed],datetime(2026,12,7,13,9,tzinfo=timezone.utc))
        self.assertEqual(restored["windows"][0]["start"],"2026-12-07T19:00:00Z")
