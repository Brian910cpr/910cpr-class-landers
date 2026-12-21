import unittest
from datetime import datetime, timedelta, timezone
from scripts.build_live_availability_snapshot import layered_calendar_coverage, normalize_event_block, configured_instructor_export_completeness

class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,7,tzinfo=timezone.utc)
        self.config={"calendar_sources":[dict(calendar_source_key="busy",calendar_mode="inverse_blocking",owner_instructor_key="brian")]}
        self.people={"people":[dict(person_id="brian",display_name="Brian Ennis")]}
        self.blocks=[dict(person_id="brian",availability_status="available",location_name="Shipyard")]
        self.evidence=dict(generated_at=self.now.isoformat(),date_range=dict(start=self.now.isoformat(),end=(self.now+timedelta(days=90)).isoformat()),export_status="ok",warnings=[],skipped={})
        self.snapshot=dict(source_evidence={"busy":self.evidence},events_by_source={"busy":[]})
    def rows(self):
        return layered_calendar_coverage(self.config,self.people,self.snapshot,self.blocks,now=self.now)
    def test_successful_empty_calendar_has_bounded_proof(self):
        rows=self.rows();self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["valid_until"],(self.now+timedelta(minutes=15)).isoformat())
        self.assertNotIn("events",rows[0])
    def test_failed_stale_partial_and_missing_exports_never_open_time(self):
        for field,value in [("export_status","failed"),("generated_at",(self.now-timedelta(minutes=16)).isoformat()),("warnings",["partial"]),("skipped",{"unparseable":1})]:
            original=self.evidence[field];self.evidence[field]=value
            self.assertEqual(self.rows(),[],field);self.evidence[field]=original
        self.snapshot["source_evidence"]={};self.assertEqual(self.rows(),[])
    def test_all_configured_owner_calendars_required(self):
        self.config["calendar_sources"].append(dict(calendar_source_key="other",calendar_mode="blocking",owner_instructor_key="brian"))
        self.assertEqual(self.rows(),[])
    def test_invalid_event_never_opens_time(self):
        self.snapshot["events_by_source"]["busy"]=[dict(start="invalid",end="invalid")]
        self.assertEqual(self.rows(),[])

    def test_expected_exclusions_do_not_invalidate_complete_export(self):
        self.evidence["skipped"]={"outside_export_window":138,"excluded_by_exdate":2}
        self.assertEqual(len(self.rows()),1)

    def test_explicit_only_calendar_proves_only_declared_interval(self):
        self.config['calendar_sources'][0]['calendar_mode']='explicit_availability'
        start=self.now+timedelta(hours=9);end=start+timedelta(hours=3)
        self.blocks[0].update(start_datetime=start.isoformat(),end_datetime=end.isoformat())
        rows=self.rows()
        self.assertEqual(len(rows),1)
        self.assertEqual(datetime.fromisoformat(rows[0]['start']),start)
        self.assertEqual(datetime.fromisoformat(rows[0]['end']),end)
        self.evidence['export_status']='failed'
        self.assertEqual(self.rows(),[])

    def test_empty_explicit_calendar_does_not_prove_available_time(self):
        self.config['calendar_sources'][0]['calendar_mode']='explicit_availability'
        self.assertEqual(self.rows(),[])
        self.blocks=[]
        self.assertEqual(self.rows(),[])


    def test_normalized_explicit_google_event_establishes_bounded_coverage(self):
        source=dict(calendar_source_key="explicit",calendar_mode="explicit_availability",
                    owner_instructor_key="brian")
        person=self.people["people"][0]
        event=dict(start="2026-10-07T09:00:00-04:00",
                   end="2026-10-07T12:00:00-04:00",location="Shipyard")
        block=normalize_event_block(source,event,person,{"courses":[]})
        self.assertIsNotNone(block)
        self.assertIsNone(datetime.fromisoformat(block["start_datetime"]).tzinfo)
        snapshot=dict(source_evidence={"explicit":self.evidence},
                      events_by_source={"explicit":[event]})
        rows=layered_calendar_coverage({"calendar_sources":[source]},self.people,
                                       snapshot,[block],now=self.now)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["start"],"2026-10-07T09:00:00-04:00")
        self.assertEqual(rows[0]["end"],"2026-10-07T12:00:00-04:00")

    def test_export_completeness_is_independent_of_available_blocks(self):
        self.config["calendar_sources"][0]["calendar_mode"] = "explicit_availability"
        self.blocks = []
        proof = configured_instructor_export_completeness(
            self.config, self.people, self.snapshot, now=self.now)["brian"]
        self.assertEqual(proof["source_modes"], ["google_calendar"])
        self.assertEqual(proof["explicit_availability_event_count"], 0)
        self.assertEqual(self.rows(), [])
        self.config["calendar_sources"][0]["calendar_mode"] = "inverse_blocking"
        proof = configured_instructor_export_completeness(
            self.config, self.people, self.snapshot, now=self.now)["brian"]
        self.assertEqual(proof["source_modes"], ["inverse_google_calendar"])

    def test_export_completeness_requires_actual_event_envelope_and_all_sources(self):
        def proof():
            return configured_instructor_export_completeness(
                self.config, self.people, self.snapshot, now=self.now)
        self.assertIn("brian", proof())
        for bad in (None, {}, [None]):
            self.snapshot["events_by_source"]["busy"] = bad
            self.assertEqual(proof(), {})
        self.snapshot["events_by_source"]["busy"] = []
        self.config["calendar_sources"].append(
            dict(calendar_source_key="other", calendar_mode="blocking", owner_instructor_key="brian"))
        self.assertEqual(proof(), {})
        self.snapshot["events_by_source"]["other"] = []
        self.snapshot["source_evidence"]["other"] = dict(self.evidence)
        self.assertIn("brian", proof())
        self.snapshot["source_evidence"]["other"]["warnings"] = ["partial"]
        self.assertEqual(proof(), {})

    def test_teaching_coverage_rejects_missing_or_malformed_export_envelopes(self):
        for bad in (None, {}, [None], "not a list"):
            with self.subTest(events=bad):
                self.snapshot["events_by_source"]["busy"] = bad
                self.assertEqual(self.rows(), [])
        del self.snapshot["events_by_source"]["busy"]
        self.assertEqual(self.rows(), [])
        self.snapshot["events_by_source"]["busy"] = []
        self.assertEqual(len(self.rows()), 1)
        for field, bad in (("warnings", None), ("skipped", []),
                           ("skipped", {"outside_export_window": -1}),
                           ("skipped", {"outside_export_window": True}),
                           ("date_range", None), ("generated_at", 123)):
            with self.subTest(field=field, bad=bad):
                original = self.evidence[field]
                self.evidence[field] = bad
                self.assertEqual(self.rows(), [])
                self.assertEqual(configured_instructor_export_completeness(
                    self.config, self.people, self.snapshot, now=self.now), {})
                self.evidence[field] = original
        self.config["calendar_sources"][0]["calendar_mode"] = "unknown"
        self.assertEqual(self.rows(), [])

    def test_runtime_loader_does_not_certify_filtered_or_duplicate_envelopes(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from scripts.build_live_availability_snapshot import load_runtime_snapshots

        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "busy.json"
            good = dict(self.evidence, calendar_source_id="busy", events=[], event_count=0)

            def proofs(payload, duplicate=False):
                path.write_text(json.dumps(payload), encoding="utf-8")
                extra = root / "duplicate.json"
                if duplicate:
                    extra.write_text(json.dumps(good), encoding="utf-8")
                elif extra.exists():
                    extra.unlink()
                with patch("scripts.build_live_availability_snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR", root):
                    _, snapshot, _ = load_runtime_snapshots()
                return (
                    configured_instructor_export_completeness(
                        self.config, self.people, snapshot, now=self.now),
                    layered_calendar_coverage(
                        self.config, self.people, snapshot, self.blocks, now=self.now),
                )

            complete, intervals = proofs(good)
            self.assertIn("brian", complete)
            self.assertEqual(len(intervals), 1)
            absent = dict(good)
            del absent["events"]
            for bad in (absent, dict(good, events=None), dict(good, events={}),
                        dict(good, events=[None], event_count=1),
                        dict(good, events=[], event_count=1),
                        dict(good, event_count=True), dict(good, event_count=None)):
                with self.subTest(bad=bad):
                    self.assertEqual(proofs(bad), ({}, []))
            self.assertEqual(proofs(good, duplicate=True), ({}, []))


    def test_invalid_runtime_envelopes_keep_commitments_but_never_project_free_time(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from scripts.build_live_availability_snapshot import build_snapshot, load_runtime_snapshots

        busy = dict(id="busy-event", summary="Do not schedule",
                    start="2026-10-07T10:00:00-04:00", end="2026-10-07T11:00:00-04:00")
        available = dict(id="available-event", summary="Teaching",
                         start="2026-10-07T12:00:00-04:00", end="2026-10-07T15:00:00-04:00")
        good = dict(self.evidence, calendar_source_id="busy", events=[busy], event_count=1)
        empty = dict(good, events=[], event_count=0)
        self.config["calendar_sources"][0].update(
            inverse_expansion_require_active_appointment_container=False,
            inverse_expansion_start_datetime="2026-10-07T08:00:00-04:00",
            inverse_expansion_horizon_days=1)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "a.json"
            second = root / "z.json"
            def project(payload, duplicate=None):
                first.write_text(json.dumps(payload), encoding="utf-8")
                if duplicate is not None:
                    second.write_text(json.dumps(duplicate), encoding="utf-8")
                elif second.exists():
                    second.unlink()
                with patch("scripts.build_live_availability_snapshot.RUNTIME_CALENDAR_SNAPSHOT_DIR", root):
                    _, snapshot, _ = load_runtime_snapshots()
                blocks, blocked, _ = build_snapshot(self.config, self.people, {"courses": []}, snapshot)
                return snapshot, blocks, blocked

            _, blocks, _ = project(good)
            self.assertTrue(any(b["availability_status"] == "available" for b in blocks))
            for first_payload, second_payload in ((good, empty), (empty, good), (dict(good, event_count=2), None)):
                with self.subTest(first=first_payload, second=second_payload):
                    snapshot, blocks, blocked = project(first_payload, second_payload)
                    self.assertIn(busy, snapshot["events_by_source"]["busy"])
                    self.assertTrue(any(b["availability_status"] == "blocked" for b in blocks))
                    self.assertFalse(any(b["availability_status"] == "available" for b in blocks))
                    self.assertIn("invalid_event_envelope", [b["reason_code"] for b in blocked])

            self.config["calendar_sources"][0]["calendar_mode"] = "explicit_availability"
            explicit = dict(good, events=[busy, available], event_count=2)
            _, blocks, _ = project(explicit)
            self.assertTrue(any(b["availability_status"] == "available" for b in blocks))
            _, blocks, blocked = project(explicit, empty)
            self.assertTrue(any(b["availability_status"] == "blocked" for b in blocks))
            self.assertFalse(any(b["availability_status"] == "available" for b in blocks))
            self.assertIn("invalid_event_envelope", [b["reason_code"] for b in blocked])

    def test_duplicate_configured_source_never_attests_teaching_coverage(self):
        self.config["calendar_sources"].append(dict(self.config["calendar_sources"][0]))
        self.assertEqual(self.rows(), [])
        self.assertEqual(configured_instructor_export_completeness(
            self.config, self.people, self.snapshot, now=self.now), {})

    def test_run_emits_generation_bound_proof_only_to_private_sidecar(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from scripts import build_live_availability_snapshot as builder

        current = datetime.now(timezone.utc)
        self.config["calendar_sources"][0]["calendar_mode"] = "explicit_availability"
        self.evidence.update(generated_at=current.isoformat(),
            date_range=dict(start=current.isoformat(),
                            end=(current+timedelta(days=90)).isoformat()))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            audit = root / "audit"
            snapshot = audit / "snapshot.json"
            report = audit / "report.md"
            private = root / "private" / "proof.json"
            values = {builder.CALENDAR_SOURCES_PATH: self.config,
                      builder.PEOPLE_CATALOG_PATH: self.people}
            with patch.multiple(builder, AUDIT_DIR=audit, SNAPSHOT_PATH=snapshot,
                                REPORT_PATH=report, PRIVATE_EXPORT_PROOF_PATH=private), \
                    patch.object(builder, "read_json", side_effect=lambda path: (values.get(path, {}), None)), \
                    patch.object(builder, "find_local_snapshot", return_value=(None, self.snapshot, {})), \
                    patch.object(builder, "build_snapshot", return_value=([], [], {})), \
                    patch.object(builder, "render_report", return_value="synthetic"):
                builder.run()
                output = json.loads(snapshot.read_text())
                proof = json.loads(private.read_text())
                self.assertEqual(output["generated_at"], proof["generated_at"])
                self.assertNotIn("configured_instructor_export_completeness", output)
                self.assertEqual(output["layered_commitment_coverage"], [])
                self.assertEqual(proof["configured_instructor_export_completeness"]["brian"]
                                 ["explicit_availability_event_count"], 0)
                self.evidence["export_status"] = "invalid_event_envelope"
                builder.run()
                proof = json.loads(private.read_text())
                self.assertEqual(proof["generated_at"], json.loads(snapshot.read_text())["generated_at"])
                self.assertEqual(proof["configured_instructor_export_completeness"], {})

    def test_duplicate_source_key_across_owners_withholds_proof_and_free_time(self):
        from scripts.build_live_availability_snapshot import build_snapshot
        self.people["people"].append(dict(person_id="other", display_name="Other Instructor"))
        self.blocks[0].update(start_datetime="2026-10-07T09:00:00-04:00",
                              end_datetime="2026-10-07T12:00:00-04:00")
        self.blocks.append(dict(self.blocks[0], person_id="other"))
        self.config["calendar_sources"][0].update(
            calendar_mode="explicit_availability")
        self.snapshot["events_by_source"]["busy"] = [
            dict(id="positive", summary="Teaching",
                 start="2026-10-07T09:00:00-04:00", end="2026-10-07T12:00:00-04:00"),
            dict(id="negative", summary="Do not schedule",
                 start="2026-10-07T13:00:00-04:00", end="2026-10-07T14:00:00-04:00"),
        ]
        self.assertIn("brian", configured_instructor_export_completeness(
            self.config, self.people, self.snapshot, now=self.now))
        self.assertEqual(len(self.rows()), 1)
        self.config["calendar_sources"].append(dict(
            self.config["calendar_sources"][0], owner_instructor_key="other"))
        self.assertEqual(configured_instructor_export_completeness(
            self.config, self.people, self.snapshot, now=self.now), {})
        self.assertEqual(self.rows(), [])
        blocks, blocked, _ = build_snapshot(
            self.config, self.people, {"courses": []}, self.snapshot)
        self.assertFalse(any(b["availability_status"] == "available" for b in blocks))
        self.assertTrue(any(b["availability_status"] == "blocked" for b in blocks))
        self.assertIn("duplicate_configured_source_key", [b["reason_code"] for b in blocked])

    def test_inverse_calendar_preserves_commitments_without_appointment_container(self):
        from scripts.build_live_availability_snapshot import build_snapshot

        self.config["calendar_sources"][0].update(
            inverse_expansion_require_active_appointment_container=True,
            inverse_expansion_start_datetime="2026-10-07T08:00:00-04:00",
            inverse_expansion_horizon_days=1)
        event = dict(id="busy-event", summary="Do not schedule",
                     start="2026-10-07T10:00:00-04:00",
                     end="2026-10-07T11:00:00-04:00")
        self.snapshot["events_by_source"]["busy"] = [event]
        blocks, blocked, _ = build_snapshot(
            self.config, self.people, {"courses": []}, self.snapshot,
            {"containers": []})
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["availability_status"], "blocked")
        self.assertEqual(blocks[0]["person_id"], "brian")
        self.assertEqual(blocks[0]["start_datetime"], "2026-10-07T10:00:00")
        self.assertEqual(blocks[0]["end_datetime"], "2026-10-07T11:00:00")
        self.assertIn("no_active_appointment_container_coverage",
                      [b["reason_code"] for b in blocked])
        self.assertEqual(layered_calendar_coverage(
            self.config, self.people, self.snapshot, blocks, now=self.now), [])

        self.config["calendar_sources"][0]["inverse_expansion_require_active_appointment_container"] = False
        blocks, _, _ = build_snapshot(
            self.config, self.people, {"courses": []}, self.snapshot,
            {"containers": []})
        self.assertTrue(any(b["availability_status"] == "blocked" for b in blocks))
        self.assertTrue(any(b["availability_status"] == "available" for b in blocks))


    def test_ambiguous_aliases_preserve_negative_commitments_without_positive_coverage(self):
        from scripts.build_live_availability_snapshot import build_snapshot, people_lookup
        self.people = {"people": [
            dict(person_id="alpha", display_name="Alex One", email="shared@example.invalid"),
            dict(person_id="beta", display_name="Alex Two", email="shared@other.invalid"),
            dict(person_id="gamma", display_name="Independent Person"),
        ]}
        self.config["calendar_sources"] = [
            dict(calendar_source_key=key, calendar_mode="explicit_availability",
                 owner_instructor_key=owner)
            for key, owner in (("ambiguous", "shared"), ("alpha", "alpha"),
                               ("beta", "beta"), ("gamma", "gamma"))
        ]
        positive = dict(id="positive", summary="Teaching",
                        start="2026-10-07T09:00:00-04:00", end="2026-10-07T12:00:00-04:00")
        negative = dict(id="negative", summary="Do not schedule",
                        start="2026-10-07T13:00:00-04:00", end="2026-10-07T14:00:00-04:00")
        self.snapshot = dict(source_evidence={s["calendar_source_key"]: self.evidence
                                              for s in self.config["calendar_sources"]},
                             events_by_source={s["calendar_source_key"]: [positive, negative]
                                               for s in self.config["calendar_sources"]})
        for owner in ("shared", "alex"):
            self.config["calendar_sources"][0]["owner_instructor_key"] = owner
            self.assertNotIn(owner, people_lookup(self.people))
            blocks, diagnostics, _ = build_snapshot(
                self.config, self.people, {"courses": []}, self.snapshot)
            self.assertEqual({b["person_id"] for b in blocks if b["availability_status"] == "available"},
                             {"gamma"})
            self.assertEqual({b["person_id"] for b in blocks if b["source_calendar_id"] == "ambiguous"
                              and b["availability_status"] == "blocked"}, {"alpha", "beta"})
            self.assertIn("ambiguous_calendar_owner", [d["reason_code"] for d in diagnostics])
            self.assertEqual(set(configured_instructor_export_completeness(
                self.config, self.people, self.snapshot, now=self.now)), {"gamma"})
            self.assertEqual({b["instructor"] for b in layered_calendar_coverage(
                self.config, self.people, self.snapshot, blocks, now=self.now)}, {"Independent Person"})
        # Contradictory explicit keys are no more authoritative than a collision.
        self.config["calendar_sources"][0].update(owner_instructor_key="alpha", instructor_key="beta")
        blocks, _, _ = build_snapshot(self.config, self.people, {"courses": []}, self.snapshot)
        self.assertEqual({b["person_id"] for b in blocks if b["availability_status"] == "available"}, {"gamma"})
        self.assertEqual(set(configured_instructor_export_completeness(
            self.config, self.people, self.snapshot, now=self.now)), {"gamma"})
        # Consistent strong alias and canonical ID still bind normally.
        self.config["calendar_sources"][0].update(owner_instructor_key="alpha",
                                                  instructor_key="shared@example.invalid")
        self.assertEqual(set(configured_instructor_export_completeness(
            self.config, self.people, self.snapshot, now=self.now)), {"alpha", "beta", "gamma"})
