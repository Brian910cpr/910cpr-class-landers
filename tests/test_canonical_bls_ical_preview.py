"""Read-only witness for the staged canonical BLS calendar preview."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

SCRIPTS = str(Path(__file__).resolve().parents[1] / "scripts")
sys.path.insert(0, SCRIPTS)
try:
    from run_canonical_bls_ical_preview import FILES, hosted_run
finally:
    sys.path.remove(SCRIPTS)


class CanonicalBlsIcalPreviewTest(TestCase):
    now = datetime(2031, 1, 2, 16, tzinfo=timezone.utc)
    venue = "test-shipyard"

    def prime(self, root, *, visibility="public", fetch_ok=True):
        start = "2031-01-02T17:00:00Z"
        baseline = {"generated_at":"2031-01-02T15:59:57Z","sessions":[
            {"session_id":"existing","course_name":"Existing class",
             "start_at":"2031-01-02T20:00:00Z","end_at":"2031-01-02T21:00:00Z"}]}
        demand = {"schema_version":"910cpr-canonical-scheduling-demand.v1",
                  "generated_at":"2031-01-02T15:59:00Z","sessions":[{
                      "canonical_session_id":"synthetic","course_key":"aha-bls-provider",
                      "start_at":start,"end_at":"2031-01-02T18:50:00Z",
                      "location_id":self.venue,"lead_instructor_id":"synthetic-lead",
                      "session_status":"scheduled","visibility":visibility,"registration_status":"open",
                      "registration_backend":"landerware","workspace_projection_status":"current",
                      "demand_basis":"canonical_active_registrations","count_available":True,
                      "active_registration_count":1}]}
        material={k:v for k,v in demand.items() if k!="generated_at"}
        status={"schema_version":"910cpr-canonical-demand-fetch-status.v1",
                "observed_at":"2031-01-02T15:58:59Z","success":fetch_ok,
                "source_generated_at":demand["generated_at"],"session_count":1,
                "stable_hash":sha256(json.dumps(material,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()}
        for path,data in zip(FILES,[baseline,demand,status]):
            file=root/path
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_text(json.dumps(data),encoding="utf-8")

    def test_verified_dates_are_counted_without_writing(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            self.prime(root)
            before={p:(root/p).read_bytes() for p in FILES}
            self.assertEqual(hosted_run(root,self.now,self.venue),
                             {"status":"preview_only","events_preserved":1,"public_bls_additions":1})
            self.assertEqual(before,{p:(root/p).read_bytes() for p in FILES})
            self.assertEqual(len([p for p in root.rglob("*") if p.is_file()]),len(FILES))

    def test_private_is_not_counted_and_failed_fetch_is_not_used(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            self.prime(root,visibility="private")
            self.assertEqual(hosted_run(root,self.now,self.venue)["public_bls_additions"],0)
            self.prime(root,fetch_ok=False)
            self.assertEqual(hosted_run(root,self.now,self.venue),{"status":"unverified_source"})
            self.assertEqual(hosted_run(root,self.now,None),{"status":"venue_not_configured"})
