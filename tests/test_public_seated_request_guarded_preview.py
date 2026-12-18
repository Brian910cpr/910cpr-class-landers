from copy import deepcopy
from datetime import datetime, timezone
from unittest import TestCase

from scripts.public_seated_request_guarded_preview import build_guarded_preview, project_private_freebusy
from tests.test_public_seated_request_envelope import fixture


class GuardedHeartsaverPreview(TestCase):
    def setUp(self):
        self.now = datetime(2031, 1, 2, 17, 29, tzinfo=timezone.utc)
        self.payload = fixture()
        self.payload["seated_request_preview_profile"] = "heartsaver-shipyard-v1"
        row = self.payload["sessions"][0]
        row.update(external_course_id=None, public_request_course_id="209809")
        row["seated_request"]["course_id"] = "209809"
        self.session = row["canonical_session_id"]
        later = {"date":"2031-01-02", "startTime":"16:00", "courseId":"209809",
                 "durationMinutes":120, "offerType":"dynamic_appointment",
                 "location":"Wilmington; Shipyard Blvd", "availabilityBlockId":"later"}
        self.base = {"publicPage":"docs/heartsaver.html", "generatedAt":"2031-01-02T17:25:00Z",
                     "validUntil":"2031-01-02T17:35:00Z", "offers":[later],
                     "dates":[{"date":later["date"], "startTimes":[{"startTime":"16:00","courses":[later]}]}],
                     "liveAvailabilityGuard":{"enabled":True,"renderedDates":[later["date"]],"sourceBlocksUsed":["later"]}}
        self.policy = {"209809":{"page":"/heartsaver.html","family":"HEARTSAVER","name":"Heartsaver"}}
        self.venue = {"fixture-location":"Wilmington; Shipyard Blvd"}
        self.scope = {"enabled":True,"calendar_revision":"fixture-revision","required_source_keys":("lead","site")}
        one = {"complete":True,"revision":"fixture-revision",
               "observed_at":"2031-01-02T17:26:00Z","valid_until":"2031-01-02T17:31:00Z",
               "covers_from":"2031-01-02T17:50:00Z","covers_until":"2031-01-02T20:30:00Z",
               "busy":[],"private_marker":"private-busy-info"}
        self.snapshots = [dict(one, source_key=key, busy=[]) for key in ("lead","site")]

    def apply(self, snapshots=None):
        return build_guarded_preview(self.base,self.payload,self.now,self.policy,self.venue,[],
            scope=self.scope,observations={self.session:self.snapshots if snapshots is None else snapshots})

    def test_clear_complete_exact_scope_projects_request_only(self):
        before=deepcopy(self.base)
        result=self.apply()
        self.assertEqual([o["startTime"] for o in result["offers"]],["13:00"])
        self.assertNotIn("registrationUrl",result["offers"][0])
        self.assertNotIn("private-busy-info",str(result))
        self.assertNotIn(self.session,str(result))
        self.assertEqual(self.base,before)

    def test_cleanup_overlap_blocks_but_exact_boundary_does_not(self):
        self.snapshots[1]["busy"]=[{"start":"2031-01-02T20:15:00Z","end":"2031-01-02T20:31:00Z"}]
        self.assertIsNone(self.apply())
        self.snapshots[1]["busy"]=[{"start":"2031-01-02T20:30:00Z","end":"2031-01-02T20:31:00Z"}]
        self.assertIsNotNone(self.apply())

    def test_missing_source_wrong_revision_and_short_coverage_fail_closed(self):
        self.assertIsNone(self.apply(self.snapshots[:1]))
        for patch in ({"source_key":"lead"}, {"revision":"stale"},
                      {"valid_until":"2031-01-02T17:29:59Z"},
                      {"covers_until":"2031-01-02T20:29:59Z"}, {"complete":False}):
            snaps=deepcopy(self.snapshots)
            snaps[1].update(patch)
            self.assertIsNone(self.apply(snaps))
        self.scope["enabled"]=False
        self.assertIsNone(self.apply())

    def test_busy_adapter_verifies_all_exact_sources_without_returning_ids(self):
        sources={"lead-private@example.test":"lead","site-private@example.test":"site"}
        these={"revision":"fixture-revision","observed_at":"2031-01-02T17:26:00Z",
               "valid_until":"2031-01-02T17:31:00Z","covers_from":"2031-01-02T17:50:00Z",
               "covers_until":"2031-01-02T20:30:00Z"}
        records=[{"calendar_id":cid,"busy":[],"errors":None} for cid in sources]
        good=project_private_freebusy({"calendars":records},sources,**these)
        self.assertEqual([x["source_key"] for x in good],["lead","site"])
        self.assertNotIn("private@example.test",str(good))
        self.assertIsNotNone(self.apply(good))
        for wrong in (
            [records[0]], [records[0],records[0]],
            [records[0],dict(records[1],errors=[{"reason":"forbidden"}])],
            [records[0],dict(records[1],calendar_id="unknown@example.test")],
            [records[0],dict(records[1],busy=[{"start":"bad","end":"bad"}])],
        ):
            self.assertIsNone(project_private_freebusy({"calendars":wrong},sources,**these))

    def test_operator_rehearsal_reports_only_public_date_time_and_mode(self):
        from scripts.preview_heartsaver_request_readback import summarize
        inputs={"checked_at":self.now.isoformat(),"baseline":self.base,"demand":self.payload,
                "course_policy":self.policy,"venue_policy":self.venue,"closures":[],
                "scope":dict(self.scope,required_source_keys=list(self.scope["required_source_keys"])),
                "observations":{self.session:self.snapshots}}
        expected={"status":"preview_only","matching_requests":[
            {"date":"2031-01-02","start":"13:00","mode":"email_request"}]}
        for compact in (False, True):
            with self.subTest(compact=compact):
                baseline=deepcopy(self.base)
                if compact:
                    baseline.pop("offers")
                    for day in baseline["dates"]:
                        for slot in day["startTimes"]:
                            for row in slot["courses"]:
                                row.pop("date", None)
                                row.pop("startTime", None)
                inputs["baseline"]=baseline
                inputs["observations"]={self.session:self.snapshots}
                before=deepcopy(inputs)
                self.assertEqual(summarize(inputs),expected)
                self.assertEqual(inputs,before)
                inputs["observations"]={}
                self.assertEqual(summarize(inputs),{"status":"preserved_baseline","matching_requests":[]})
