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
            program="AHA BLS Group",duration_minutes=120,max_people=12,start="2026-12-07T19:00:00Z",
            coverage=dict(instructor="private-instructor",observed_at="2026-12-07T12:58:00Z",
                          valid_until="2026-12-07T13:06:00Z",start="2026-12-07T18:00:00Z",end="2026-12-07T22:00:00Z"),
            blockers=[])
    def window(self, *rows):
        return public_instructor_windows(rows, self.now)["windows"]
    def test_exact_eastern_four_hour_example_and_redaction(self):
        feed=public_instructor_windows([self.row],self.now)
        self.assertEqual(feed["validUntil"],"2026-12-07T13:06:00Z")
        (r,)=feed["windows"]
        self.assertEqual((r["windowStart"],r["start"],r["windowEnd"]),
                         ("2026-12-07T18:00:00Z","2026-12-07T19:00:00Z","2026-12-07T22:00:00Z"))
        self.assertNotIn("private-instructor",str(feed))
    def test_gap_and_single_minute_conflicts(self):
        for t,u in [("18:00","18:01"),("21:59","22:00"),("19:30","19:31"),("20:59","21:00")]:
            self.row["blockers"]=[dict(start=f"2026-12-07T{t}:00Z",end=f"2026-12-07T{u}:00Z",kind="cfa_pickup")]
            self.assertEqual(self.window(self.row),[])
    def test_exact_adjacency_does_not_overlap(self):
        self.row["blockers"]=[dict(start="2026-12-07T17:00:00Z",end="2026-12-07T18:00:00Z"),
                              dict(start="2026-12-07T22:00:00Z",end="2026-12-07T23:00:00Z")]
        self.assertEqual(len(self.window(self.row)),1)
    def test_no_splitting_across_two_instructors(self):
        other=deepcopy(self.row)
        self.row["coverage"]["end"]="2026-12-07T20:00:00Z"
        other["instructor"]=other["coverage"]["instructor"]="other"
        other["coverage"]["start"]="2026-12-07T20:00:00Z"
        self.assertEqual(self.window(self.row,other),[])
    def test_longer_course_needs_full_duration_plus_buffers(self):
        self.row["duration_minutes"]=180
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
