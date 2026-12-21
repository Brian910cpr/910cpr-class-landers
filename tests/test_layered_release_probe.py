import json,tempfile,unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from scripts import run_layered_release_probe as probe

class ProbeTests(unittest.TestCase):
    def test_duration_generation_gate_summary_is_distinct_and_public_safe(self):
        reports = [
            {"withheld_prospective_duration_courses": ["a", "a", "private-id"],
             "accepted": [], "rejected": []},
            {"withheld_prospective_duration_courses": ["a", "b"]},
            {"withheld_prospective_duration_courses": []},
            {},
            {"withheld_prospective_duration_courses": ["b", None]},
        ]
        summary = probe.calculation_summary(
            {"layeredDiagnostics": {"reports": reports}}, configured_course_ids=["a", "b", "c"])
        self.assertEqual(summary["pre_route_rejected"], 0)
        self.assertEqual(summary["prospective_generation"], {
            "reports_with_unverified_duration_by_course": {"a": 2, "b": 1, "c": 0},
            "reports_without_valid_duration_gate_evidence": 2,
            "unknown_course_report_pairs": 1,
        })
        self.assertNotIn("private-id", json.dumps(summary))

    def test_legacy_rehearsal_occupancy_binds_each_source_before_aggregation(self):
        from scripts import block_start_time_selector as selector
        from scripts import generate_dynamic_offers as normalizer
        rows = [
            {"session_id": "fixture-a", "course_id": "a", "course_name": "Synthetic A",
             "start_at": "2031-01-02T12:00:00Z", "end_at": "2031-01-02T13:00:00Z",
             "count_available": True, "active_registration_count": 1},
            {"session_id": "fixture-b", "course_id": "b", "course_name": "Synthetic B",
             "start_at": "2031-01-02T14:00:00Z", "end_at": "2031-01-02T16:00:00Z",
             "count_available": True, "active_registration_count": 2},
        ]
        loaded = {"sessions_current": {"sessions": rows},
                  "schedule_future": {"sessions": []},
                  "canonical_demand": {"sessions": []},
                  "live_availability_snapshot": {"availability_blocks": []}}
        original = normalizer.normalize_occupancy
        def reverse_batch(payload, source):
            return list(reversed(original(payload, source)))
        with patch.object(normalizer, "normalize_occupancy", side_effect=reverse_batch):
            blocks = selector.build_occupancy(loaded, {}, allow_unresolved=True)
        self.assertEqual([(b["source_event_id"], b["course_title"],
                           b["active_registration_count"]) for b in blocks],
                         [("fixture-a", "Synthetic A", 1), ("fixture-b", "Synthetic B", 2)])
        with patch.object(normalizer, "normalize_occupancy", return_value=[]):
            with self.assertRaisesRegex(selector.BlockSelectorInputError, "source row"):
                selector.build_occupancy(loaded, {}, allow_unresolved=True)

    def test_exact_canonical_heartsaver_cpr_aed_key_binding(self):
        from scripts.canonical_operational_probe import course_binding
        catalog = {"344085": {"course_key": "aha_heartsaver_cpr_aed"},
                   "209809": {"course_key": "aha_heartsaver_fa_cpr_aed"}}
        raw = {"course_key": "aha-heartsaver-cpr-aed",
               "catalog_course_id": None, "external_course_id": "344085"}
        self.assertEqual(course_binding(raw, catalog),
                         ("344085", "verified_canonical_course_key"))
        self.assertEqual(course_binding(dict(raw, external_course_id=None), catalog),
                         ("344085", "verified_canonical_course_key"))
        for field in ("catalog_course_id", "external_course_id"):
            self.assertEqual(course_binding(dict(raw, **{field: "209809"}), catalog),
                             (None, "canonical_key_conflict"))
        self.assertEqual(course_binding(raw, {}), (None, "canonical_key_conflict"))
        self.assertEqual(course_binding(raw, {"344085": {"course_key": "wrong"}}),
                         (None, "canonical_key_conflict"))
        self.assertEqual(course_binding(dict(raw, course_key="unknown"), catalog),
                         (None, "unresolved_course"))

    def test_joined_catalog_binding_rejects_unknown_conflicting_alias(self):
        from scripts.canonical_operational_probe import course_binding
        catalog = {"209806": {"course_key": "aha_bls_provider"},
                   "359474": {"course_key": "aha_bls_provider_renewal"}}
        raw = {"course_key": "aha-bls-provider", "catalog_course_id": "209806"}
        for alias in (None, "", "209806"):
            with self.subTest(alias=alias):
                self.assertEqual(course_binding(dict(raw, external_course_id=alias), catalog),
                                 ("209806", "joined_catalog_id"))
        for alias in ("359474", "999999", "unrecognized"):
            with self.subTest(alias=alias):
                self.assertEqual(course_binding(dict(raw, external_course_id=alias), catalog),
                                 (None, "joined_catalog_conflict"))

    def test_padded_repeat_candidate_audit_checks_actual_rejection_not_absence(self):
        from scripts.canonical_operational_probe import padded_repeat_candidate_audit
        def dt(day, hour):
            return datetime(2026, 12, day, hour, tzinfo=timezone.utc)
        rows = {"private-fixture": (dt(6, 20), dt(6, 22))}
        canon = {"private-fixture": {"gravity_disposition": "candidate",
                 "course_id": "a", "instruction_start": dt(6, 20), "instructor": "Brian"}}
        courses = [{"course_id": "a", "family": "BLS"}, {"course_id": "b", "family": "BLS"},
                   {"course_id": "s", "family": "BLS", "kind": "skills"}]
        candidate = {"course": "b", "instructor": "Brian Ennis", "location": "room",
                     "start": dt(7, 19), "end": dt(7, 20), "reasons": ["full_course_repeat_gap"]}
        edge = dict(candidate, start=dt(7, 20), end=dt(7, 21))
        skills = dict(candidate, course="s")
        def audit(reports, scope="family"):
            return padded_repeat_candidate_audit(rows, canon, set(), reports, courses,
                                                 scope, (dt(7, 0), dt(8, 0)))
        report = {"candidates": [candidate, edge, skills], "rejected": [candidate], "accepted": [edge, skills]}
        result = audit([report])
        self.assertEqual(result["expected_pairs"], 1)
        self.assertEqual(result["verified_pairs"], 1)
        self.assertEqual(result["rows_with_verified_candidate_pairs"], 1)
        self.assertEqual(audit([report], "course")["rows_without_generated_candidate"], 1)
        self.assertEqual(audit([])["rows_without_generated_candidate"], 1)
        unsafe = dict(report, accepted=[candidate])
        self.assertEqual(audit([unsafe])["unresolved_pairs"], 1)
        self.assertEqual(audit([unsafe])["rows_with_unresolved_candidate_pairs"], 1)
        result["private-fixture"] = 999
        summary = probe.operational_summary({"canonicalOperationalAudit": {"padded_repeat_candidate_audit": result}})
        self.assertNotIn("private-fixture", json.dumps(summary))
        self.assertFalse(summary["all_occupied_seen_by_engine"])


    def test_gravity_summary_conserves_sparse_counter_and_does_not_publish_identity(self):
        audit = {"positive_source_rows": 3, "gravity_dispositions": {
            "gravity_observed": 1, "unresolved_lead": 1, "unresolved_instruction_interval": 1}}
        summary = probe.operational_summary({"canonicalOperationalAudit": audit})
        self.assertTrue(summary["gravity_partition_verified"])
        self.assertEqual(summary["gravity_dispositions"]["candidate_not_evaluated"], 0)
        self.assertEqual(summary["gravity_dispositions"]["unresolved_instruction_interval"], 1)
        self.assertEqual(sum(summary["gravity_dispositions"].values()), 3)
        for bad in ({"gravity_observed": 2}, {"gravity_observed": True},
                    {"gravity_observed": -1}, {"gravity_observed": "3"},
                    {"gravity_observed": 3, "private-fixture-identity": 0}):
            audit["gravity_dispositions"] = bad
            summary = probe.operational_summary({"canonicalOperationalAudit": audit})
            self.assertFalse(summary["gravity_partition_verified"])
            self.assertNotIn("private-fixture-identity", json.dumps(summary))
        del audit["gravity_dispositions"]
        summary = probe.operational_summary({"canonicalOperationalAudit": audit})
        self.assertFalse(summary["gravity_partition_verified"])
        self.assertNotIn("gravity_dispositions", summary)
        audit.update(positive_source_rows=0, gravity_dispositions={})
        self.assertTrue(probe.operational_summary(
            {"canonicalOperationalAudit": audit})["gravity_partition_verified"])

    def test_missing_gravity_coverage_summary_exports_only_known_counts(self):
        audit = {"missing_gravity_window_coverage": {
            "engine_observed": 0, "evaluated_overlap_not_observed": 1,
            "closed_overlap_only": 1, "temporally_disjoint": 1, "fixture-private-id": 999}}
        summary = probe.operational_summary({"canonicalOperationalAudit": audit})
        self.assertEqual(summary["missing_gravity_window_coverage"], {
            "engine_observed": 0, "evaluated_overlap_not_observed": 1,
            "closed_overlap_only": 1, "temporally_disjoint": 1})
        self.assertNotIn("fixture-private-id", json.dumps(summary))
        self.assertFalse(summary["all_occupied_seen_by_engine"])

    def test_missing_horizon_partition_uses_local_boundaries_and_exports_only_counts(self):
        from datetime import timedelta
        from scripts.layered_day_cache import selector_horizon
        from scripts.canonical_operational_probe import missing_horizon_coverage
        first, last = selector_horizon(datetime(2026, 12, 7, 16, tzinfo=timezone.utc))
        first, last = first.astimezone(timezone.utc), last.astimezone(timezone.utc)
        hour = timedelta(hours=1)
        rows = {"before": (first-hour, first), "after": (last, last+hour),
                "cross_start": (first-hour, first+hour), "cross_end": (last-hour, last+hour),
                "seen": (first, first+hour)}
        counts = missing_horizon_coverage(rows, {"seen"}, (first, last))
        self.assertEqual(counts, {"before_horizon": 1, "after_horizon": 1, "intersects_horizon": 2})
        with self.assertRaises(ValueError):
            missing_horizon_coverage(rows, set(), (last, first))
        audit = {"missing_occupied_horizon_coverage": dict(counts, private_fixture=999)}
        summary = probe.operational_summary({"canonicalOperationalAudit": audit})
        self.assertEqual(summary["missing_occupied_horizon_coverage"], counts)
        self.assertNotIn("private_fixture", json.dumps(summary))
        self.assertFalse(summary["all_occupied_seen_by_engine"])

    def test_failed_calculation_restores_shadow_policy_and_records_no_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            policy=root/'data/config/layered_scheduling_policy.json';policy.parent.mkdir(parents=True)
            original=b'{"mode":"shadow"}';policy.write_bytes(original)
            snap=root/'data/audit/live_availability_snapshot_preview.json';snap.parent.mkdir(parents=True);snap.write_text('{"layered_commitment_coverage":[]}')
            canonical=root/'data/runtime/canonical_scheduling_demand.json';canonical.parent.mkdir(parents=True);canonical.write_text('{"sessions":[]}')
            def fail(key):
                self.assertIsInstance(key,dict)
                self.assertEqual(json.loads(policy.read_bytes())["mode"],"active_local_v2")
                raise ValueError("invalid source")
            with patch.object(probe,'ROOT',root),patch.object(probe,'load_block_schedule_page_configs',return_value={'bls':{}}),patch.object(probe,'build_block_schedule_page',side_effect=fail):
                with self.assertRaises(ValueError):probe.run()
            self.assertEqual(policy.read_bytes(),original)
            result=json.loads((root/'data/runtime/audit_previews/v2_release_probe/proof.json').read_text())
            self.assertFalse(result['published']);self.assertNotIn('calculation_completed',result)

    def test_proof_contains_counts_only_and_writes_no_source_previews(self):
        private = 'private-customer-id@fixture.test'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / 'data/config/layered_scheduling_policy.json'
            policy.parent.mkdir(parents=True)
            policy.write_text('{"mode":"shadow"}')
            snap = root / 'data/audit/live_availability_snapshot_preview.json'
            snap.parent.mkdir(parents=True)
            snap.write_text(json.dumps({'layered_commitment_coverage':[private]}))
            canonical = root / 'data/runtime/canonical_scheduling_demand.json'
            canonical.parent.mkdir(parents=True)
            canonical.write_text(json.dumps({'sessions':[{'private':private}], 'generated_at':private}))
            payload = {
                'counts': {'input_windows': 9, 'evaluated_windows': 9, 'instructor_id':private},
                'reconciliationIssues': [{'reason': 'missing route for ' + private}],
                'synthesisBlockedDates': [{private: 'date'}],
                'rejectionReasonCounts': {private: 1},
            }
            feed = {'dates':[{'date': '2026-12-01', 'startTimes':[
                {'startTime': '21:00', 'courses':[{'courseId':private}]}]}]}
            with patch.object(probe, 'ROOT', root), \
                 patch.object(probe, 'load_block_schedule_page_configs',
                              return_value={key:{} for key in probe.FAMILIES}), \
                 patch.object(probe, 'build_block_schedule_page', return_value=payload), \
                 patch.object(probe, 'apply_final_live_availability_guard', return_value=payload), \
                 patch.object(probe, 'public_selector_availability_payload', return_value=feed):
                probe.run()
            proof = root / 'data/runtime/audit_previews/v2_release_probe/proof.json'
            self.assertEqual([path.name for path in proof.parent.iterdir()], ['proof.json'])
            result = json.loads(proof.read_text())
            self.assertNotIn(private, proof.read_text())
            self.assertNotIn('21:00', proof.read_text())
            self.assertFalse(result['release_passed'])
            self.assertTrue(result['calculation_completed'])
            self.assertTrue(result['all_configured_families_evaluated'])
            self.assertEqual(result['pages']['bls'], {
                'input_windows':9,'evaluated_windows':9,
                'reconciliation_issue_count':1,'rendered_choice_count':1,
                'calculation': {'available': False}})

    def test_operational_diagnostic_never_exports_raw_witness_or_customer_choices(self):
        private = 'private-fixture-session-P7'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / 'data/config/layered_scheduling_policy.json'
            policy.parent.mkdir(parents=True)
            policy.write_text('{"mode":"shadow"}')
            snap = root / 'data/audit/live_availability_snapshot_preview.json'
            snap.parent.mkdir(parents=True)
            snap.write_text('{"layered_commitment_coverage":[]}')
            canonical = root / 'data/runtime/canonical_scheduling_demand.json'
            canonical.parent.mkdir(parents=True)
            canonical.write_text(json.dumps({'sessions':[{'id':private}]}))
            payload = {
                'offers': [], 'counts': {'input_windows': 1, 'evaluated_windows': 1},
                'canonicalOperationalAudit': {
                    'positive_source_rows': 2, 'positive_hard_rows': 2,
                    'positive_seen_in_evaluated_windows': 1,
                    'occupied_without_evaluated_window': 1, 'audit_complete': False,
                    'global_hard_projection_verified': True, private: private,
                },
            }
            with patch.object(probe, 'ROOT', root), \
                 patch.object(probe, 'load_block_schedule_page_configs', return_value={'bls': {}}), \
                 patch.object(probe, 'build_block_schedule_page', return_value=payload) as builder, \
                 patch.object(probe, 'apply_final_live_availability_guard', return_value=payload), \
                 patch.object(probe, 'public_selector_availability_payload', return_value={'dates': []}):
                probe.run(operational=True)
                from types import SimpleNamespace
                callback = builder.call_args.kwargs['transition_witness']
                self.assertTrue(callable(callback))
                builder.assert_called_once_with({}, canonical_operational_probe=True,
                                                operational_route_shadow=True, transition_witness=callback)
                # Exercise the callback during the next run; repeating one window
                # must not inflate the census or serialize arbitrary source fields.
                def build(config, **kwargs):
                    witness = kwargs['transition_witness']
                    window = {'source_availability_window': private, 'person_id': private,
                              'instructor_name': private, 'start': 'private-start', 'end': 'private-end'}
                    error = SimpleNamespace(phase='resource_free', source_kind='commitment',
                                            side='after', instructor=private,
                                            origin_categories=(('canonical_hard_only', 'physical_label_unresolved', 'unassigned_copy'),))
                    witness(window, error)
                    witness(window, error)
                    witness(window, SimpleNamespace(phase=private, source_kind=private,
                                                    side=private, instructor='another-private'))
                    return payload
                builder.side_effect = build
                probe.run(operational=True)
                census = json.loads((root / 'data/runtime/audit_previews/v2_release_probe/proof.json').read_text())['transition_witness_census']
                self.assertEqual(census, {'distinct_windows': 1, 'multi_category_windows': 1,
                    'category_window_counts': {'resource_free/commitment/after/window_owner': 1,
                                               'other/other/other/other_owner': 1}})
                proof = root / 'data/runtime/audit_previews/v2_release_probe/proof.json'
                self.assertNotIn(private, proof.read_text())
                result = json.loads(proof.read_text())
                self.assertEqual(result['transition_origin_census']['category_window_counts'],
                    {'canonical_hard_only/physical_label_unresolved/unassigned_copy': 1,
                     'unresolved_origin/unresolved_geometry/unresolved_copy': 1})
                self.assertEqual(result['transition_joint_census'], {
                    'distinct_windows': 1, 'multi_category_windows': 1,
                    'category_window_counts': {
                        'resource_free/commitment/after/window_owner/canonical_hard_only/physical_label_unresolved/unassigned_copy': 1,
                        'other/other/other/other_owner/unresolved_origin/unresolved_geometry/unresolved_copy': 1,
                    }})
                self.assertFalse(result['release_passed'])
                self.assertFalse(result['all_configured_families_evaluated'])
                self.assertTrue(result['pages']['bls']['operational']['global_hard_projection_verified'])
                self.assertFalse(result['pages']['bls']['operational']['all_occupied_seen_by_engine'])
                payload['offers'] = [{'id':private}]
                with self.assertRaisesRegex(RuntimeError, 'emitted a customer choice'):
                    probe.run(operational=True)
                self.assertNotIn(private, proof.read_text())
                self.assertEqual(json.loads(proof.read_text())['pages'], {})
                self.assertEqual(json.loads(policy.read_bytes())['mode'], 'shadow')

    def test_protected_travel_failure_census_is_deduplicated_and_private(self):
        secret = "private-fixture-person"
        venue = "fixture-primary"
        alias = "fixture-offsite"
        other = "private-other"
        def row(i, person):
            return {"window_id": str(i) + secret, "person_id": person,
                    "instructor": secret, "start": "start" + str(i), "end": "end" + str(i),
                    "reason": "missing_directional_travel_rule"}
        a, b, c, d = row(1, secret), row(2, other), row(3, secret), row(4, secret)
        def issue(row, reason):
            return {key: row[key] for key in ("instructor", "start", "end")} | {"reason": reason}
        diagnostics = {"closed_windows": [a, a, b, c, d], "issues": [
            issue(a, "missing directional travel rule: " + venue + "->" + alias),
            issue(b, "missing directional travel assumption: " + alias + "->" + venue),
            issue(c, "missing directional travel assumption: " + venue + "->unknown-offsite"),
            issue(c, "missing directional travel rule: " + venue + "->" + alias),
        ]}
        result = probe.travel_failure_census(diagnostics, {"primary_resource": venue},
            {"person_id": secret, "rules": [{"match_any": [alias]}]})
        self.assertEqual(result["windows"], 4)
        self.assertEqual(result["stage"], {"adapter_preflight": 1, "engine_transition": 1,
                                          "ambiguous": 1, "unmatched": 1})
        self.assertEqual(result["owner"]["configured_owner"], 3)
        self.assertEqual(result["owner"]["other_owner"], 1)
        self.assertEqual(result["direction"]["from_primary"], 1)
        self.assertEqual(result["direction"]["to_primary"], 1)
        self.assertEqual(result["offsite_endpoint"]["exact_configured_alias"], 2)
        for value in (secret, other, alias, venue, "start1", "end2"):
            self.assertNotIn(value, json.dumps(result))
        for category in ("stage", "owner", "direction", "offsite_endpoint"):
            self.assertEqual(sum(result[category].values()), result["windows"])
        self.assertIsNone(probe.travel_failure_census({}, {}, None))

    def test_pre_route_counts_and_closures_do_not_export_source_fields(self):
        private = "fixture-private-source"
        payload = {"layeredDiagnostics": {
            "counts": {"failed_windows": 2, private: 123},
            "reports": [{"accepted": [{"id": private}, {"route": private}],
                         "rejected": [{"id": private}]}],
            "closed_windows": [{"reason": "missing_directional_travel_rule", "id": private},
                               {"reason": private}],
        }}
        summary = probe.calculation_summary(payload)
        self.assertEqual(summary["pre_route_accepted"], 2)
        self.assertEqual(summary["pre_route_rejected"], 1)
        self.assertEqual(summary["failed_windows"], 2)
        self.assertEqual(summary["classified_closed_windows"]["missing_directional_travel_rule"], 1)
        self.assertEqual(summary["classified_closed_windows"]["other"], 1)
        self.assertNotIn(private, json.dumps(summary))
        del payload["layeredDiagnostics"]["closed_windows"]
        self.assertIsNone(probe.calculation_summary(payload)["classified_closed_windows"])

    def test_pre_route_rejection_reasons_are_fixed_and_deduplicated_per_candidate(self):
        secret = "private-fixture-identifier"
        reports = [{"rejected": [
            {"reasons": ["conflict_or_transition:" + secret,
                         "conflict_or_transition:another-" + secret,
                         "commitment_coverage_unknown:" + secret, "lead_time"]},
            {"reasons": ["instructor_not_qualified", secret, {"private": secret}]},
            {"reasons": []},
            {"reasons": "invalid-" + secret},
        ]}]
        summary = probe.calculation_summary({"layeredDiagnostics": {"reports": reports}})
        counts = summary["pre_route_rejection_reason_candidate_counts"]
        self.assertEqual(summary["pre_route_rejected"], 4)
        self.assertEqual(counts["conflict_or_transition"], 1)
        self.assertEqual(counts["commitment_coverage_unknown"], 1)
        self.assertEqual(counts["lead_time"], 1)
        self.assertEqual(counts["instructor_not_qualified"], 1)
        self.assertEqual(counts["other"], 1)
        self.assertEqual(counts["missing_reason"], 2)
        self.assertNotIn(secret, json.dumps(summary))
        self.assertEqual(set(counts), set(probe.REJECTION_REASONS) | {"other", "missing_reason"})


    def test_per_course_rejections_conserve_rows_and_never_export_unknown_ids(self):
        secret = "private-source-id"
        reports = [{"accepted": [{"course": "241108"}, {"course": secret}],
                    "rejected": [{"course": "209818", "reasons": ["instructor_not_qualified"]},
                                 {"course": "209818", "reasons": ["conflict_or_transition:" + secret]},
                                 {"course": secret, "reasons": [secret]}]}]
        summary = probe.calculation_summary({"layeredDiagnostics": {"reports": reports}},
                                            configured_course_ids=["241108", "209818", "209811"])
        detail = summary["pre_route_by_course"]
        self.assertEqual(detail["by_course"]["241108"]["accepted"], 1)
        self.assertEqual(detail["by_course"]["209818"]["rejected"], 2)
        self.assertEqual(detail["by_course"]["209818"]["reasons"]["instructor_not_qualified"], 1)
        self.assertEqual(detail["by_course"]["209818"]["reasons"]["conflict_or_transition"], 1)
        self.assertEqual(detail["by_course"]["209811"]["rejected"], 0)
        for stage in ("accepted", "rejected"):
            self.assertEqual(sum(row[stage] for row in detail["by_course"].values()) +
                             detail["unknown_course_rows"][stage], summary["pre_route_" + stage])
        self.assertNotIn(secret, json.dumps(detail))

    def test_unique_geometry_counts_distinguish_edges_and_do_not_export_identities(self):
        private = "private-fixture-anchor"
        base = {"course": "fixture-course", "instructor": "fixture-instructor",
                "location": "fixture-room", "start": "2026-12-01T15:00:00Z"}
        left = dict(base, mode="barnacle", edge_ids=["left"], source_ids=[private])
        right = dict(base, mode="barnacle", edge_ids=["right"], source_ids=[private])
        free = dict(base, mode="free", start="2026-12-02T10:30:00-05:00")
        later = dict(base, mode="free", start="2026-12-05T15:00:00Z")
        report = {"accepted": [left, free, later, {"course": private}],
                  "edges": [{"id": "left", "side": "left"}]}
        other = {"accepted": [dict(right, start="2026-12-01T10:00:00-05:00")],
                 "edges": [{"id": "right", "side": "right"}]}
        diag = {"reports": [report, other], "projected_sources": [
            {"source_event_id": private, "visibility": "private",
             "gravity_disposition": "candidate"}]}
        result = probe.geometry_summary(diag, datetime(2026,12,1,12,tzinfo=timezone.utc))
        self.assertEqual(result["all"]["unique_geometries"], 3)
        self.assertEqual(result["all"]["barnacle"], 1)
        self.assertEqual(result["all"]["before_anchor"], 1)
        self.assertEqual(result["all"]["after_anchor"], 1)
        self.assertEqual(result["all"]["private_anchor_linked"], 1)
        self.assertEqual(result["all"]["free_grid"], 2)
        self.assertEqual(result["next_three_local_days"]["unique_geometries"], 2)
        self.assertEqual(result["malformed_candidate_rows"], 1)
        self.assertNotIn("fixture", json.dumps(result))

    def test_route_shadow_counts_only_and_never_admits_urls(self):
        from scripts.block_start_time_selector import route_shadow_counts
        secret = "private-source-fixture"
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        courses = [dict(course_id=cid, course_family="BLS") for cid in
                   ("509474", "101", "102", "103", "104", "105")]
        windows = [dict(source_availability_window=secret)]
        rows = [dict(course=c["course_id"], start=now, source_ids=[secret])
                for c in courses]
        calculation = {"reports": [
            {"availability_window": secret, "valid_until": "2026-12-02T00:00:00Z",
             "accepted": rows + [dict(course=secret, start=now)]},
            {"availability_window": secret, "valid_until": now,
             "accepted": [rows[0]]}]}
        def route(w, s, cid):
            if cid == "102":
                return None, None, None, secret
            if cid == "105":
                return None, None, None, None
            return 123, secret, "https://fixture.invalid/" + secret, None
        def policy(s, c):
            return {"103": [secret], "104": ["native_reservation_not_configured"]}.get(c["course_id"], [])
        summary = route_shadow_counts(calculation, courses, windows, now, route, policy)
        expected = {"509474": "native_route_shaped_unproven", "101": "legacy_route_only",
                    "102": "container_unresolved", "103": "public_policy",
                    "104": "native_disabled", "105": "other_route_unresolved"}
        for cid, stage in expected.items():
            self.assertEqual(summary["by_course"][cid][stage], 1)
        self.assertEqual(summary["by_course"]["509474"]["expired_coverage"], 1)
        self.assertEqual(summary["unknown_course_rows"], 1)
        self.assertEqual(sum(sum(row.values()) for row in summary["by_course"].values()), 7)
        self.assertEqual(summary["policy_reason_candidate_counts"]["103"]["other"], 1)
        self.assertEqual(summary["policy_reason_candidate_counts"]["104"]["native_reservation_not_configured"], 1)
        self.assertNotIn(secret, json.dumps(summary))
        self.assertNotIn("https://", json.dumps(summary))

    def test_paired_probe_preserves_both_reports_after_one_mode_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'data/config/source.json'
            source.parent.mkdir(parents=True)
            source.write_text('{}')
            calls = []
            def calculate(**kwargs):
                calls.append(kwargs)
                output = root / 'data/runtime/audit_previews/v2_release_probe'
                (output / kwargs['proof_name']).write_text('{}')
                if not kwargs['operational']:
                    raise ValueError('fixture private failure')
            with patch.object(probe, 'ROOT', root), patch.object(probe, 'run', side_effect=calculate):
                with self.assertRaisesRegex(RuntimeError, 'incomplete'):
                    probe.run_paired()
            self.assertEqual([c['operational'] for c in calls], [False, True])
            self.assertEqual(calls[0]['reference_time'], calls[1]['reference_time'])
            self.assertEqual([c['proof_name'] for c in calls], ['ordinary.json', 'operational.json'])
            proof = root / 'data/runtime/audit_previews/v2_release_probe/paired.json'
            result = json.loads(proof.read_text())
            self.assertFalse(result['release_passed'])
            self.assertFalse(result['modes']['ordinary']['calculation_completed'])
            self.assertTrue(result['modes']['operational']['calculation_completed'])
            self.assertNotIn('fixture private failure', proof.read_text())

    def test_paired_probe_refuses_comparison_when_source_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'data/config/source.json'
            source.parent.mkdir(parents=True)
            source.write_text('{}')
            def mutate(**kwargs):
                source.write_text('{"changed": true}')
            with patch.object(probe, 'ROOT', root), patch.object(probe, 'run', side_effect=mutate) as builder:
                with self.assertRaisesRegex(RuntimeError, 'input mutation'):
                    probe.run_paired()
                self.assertEqual(builder.call_count, 1)
            proof = root / 'data/runtime/audit_previews/v2_release_probe/paired.json'
            self.assertFalse(json.loads(proof.read_text())['modes']['ordinary']['inputs_unchanged'])


    def test_paired_probe_refuses_changed_rebuilt_schedule(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            schedule = root / 'docs/data/schedule_future.json'
            schedule.parent.mkdir(parents=True)
            schedule.write_text('{"sessions": []}')
            def mutate(**kwargs):
                schedule.write_text('{"sessions": [{"id": "fixture"}]}')
            with patch.object(probe, 'ROOT', root), patch.object(probe, 'run', side_effect=mutate) as builder:
                with self.assertRaisesRegex(RuntimeError, 'input mutation'):
                    probe.run_paired()
                self.assertEqual(builder.call_count, 1)
            proof = root / 'data/runtime/audit_previews/v2_release_probe/paired.json'
            result = json.loads(proof.read_text())
            self.assertFalse(result['modes']['ordinary']['inputs_unchanged'])
            self.assertFalse(result['modes']['operational']['calculation_completed'])
            self.assertNotIn('fixture', proof.read_text())

    def test_protected_pair_rejects_missing_coverage_before_calculation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet = root / 'data/runtime/canonical_scheduling_demand.json'
            packet.parent.mkdir(parents=True)
            reference = datetime.now(timezone.utc)
            packet.write_text(json.dumps({
                'schema_version': '910cpr-canonical-scheduling-demand.v1',
                'generated_at': reference.isoformat(), 'sessions': [],
            }))
            with patch.object(probe, 'ROOT', root), patch.object(probe, 'run') as builder:
                with self.assertRaisesRegex(ValueError, 'Missing verified canonical scan coverage'):
                    probe.run_paired(coverage_reference=reference)
                builder.assert_not_called()

    def test_protected_pair_uses_verified_fetch_reference_in_both_modes(self):
        from datetime import time
        from zoneinfo import ZoneInfo
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet = root / 'data/runtime/canonical_scheduling_demand.json'
            packet.parent.mkdir(parents=True)
            reference = datetime.now(timezone.utc)
            start, stop = probe.protected_scan_dates(reference)
            def utc_midnight(day):
                return datetime.combine(day, time.min, ZoneInfo('America/New_York')).astimezone(timezone.utc).isoformat()
            packet.write_text(json.dumps({
                'schema_version': '910cpr-canonical-scheduling-demand.v1',
                'generated_at': reference.isoformat(), 'sessions': [],
                'scan_coverage': {'pagination': 'exact_count_verified',
                    'start_at': utc_midnight(start), 'stop_at_exclusive': utc_midnight(stop),
                    'session_count': 0},
            }))
            def calculate(**kwargs):
                output = root / 'data/runtime/audit_previews/v2_release_probe'
                (output / kwargs['proof_name']).write_text('{}')
            with patch.object(probe, 'ROOT', root), patch.object(probe, 'run', side_effect=calculate) as builder:
                probe.run_paired(coverage_reference=reference)
                self.assertEqual(builder.call_count, 2)
                self.assertTrue(all(call.kwargs['reference_time'] == reference for call in builder.call_args_list))

    def test_paired_probe_cannot_report_complete_for_missing_family(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / 'data/config/layered_scheduling_policy.json'
            policy.parent.mkdir(parents=True)
            policy.write_text('{"mode":"shadow"}')
            snapshot = root / 'data/audit/live_availability_snapshot_preview.json'
            snapshot.parent.mkdir(parents=True)
            snapshot.write_text('{}')
            packet = root / 'data/runtime/canonical_scheduling_demand.json'
            packet.parent.mkdir(parents=True)
            packet.write_text('{"sessions":[]}')
            configs = {key: {} for key in probe.FAMILIES if key != 'acls'}
            with (
                patch.object(probe, 'ROOT', root),
                patch.object(probe, 'load_block_schedule_page_configs', return_value=configs),
                patch.object(probe, 'build_block_schedule_page') as builder,
            ):
                with self.assertRaisesRegex(RuntimeError, 'incomplete'):
                    probe.run_paired()
                builder.assert_not_called()
            output = root / 'data/runtime/audit_previews/v2_release_probe'
            pair = json.loads((output / 'paired.json').read_text())
            for mode in ('ordinary', 'operational'):
                self.assertFalse(pair['modes'][mode]['calculation_completed'])
                self.assertTrue(pair['modes'][mode]['proof_present'])
                self.assertEqual(json.loads((output / (mode + '.json')).read_text())['pages'], {})
            self.assertEqual(json.loads(policy.read_text())['mode'], 'shadow')

    def test_invalid_protected_coverage_removes_previous_run_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / 'data/runtime/audit_previews/v2_release_probe'
            output.mkdir(parents=True)
            for name in ('ordinary.json', 'operational.json', 'paired.json'):
                (output / name).write_text('{"calculation_completed":true}')
            packet = root / 'data/runtime/canonical_scheduling_demand.json'
            reference = datetime.now(timezone.utc)
            packet.write_text(json.dumps({
                'schema_version': '910cpr-canonical-scheduling-demand.v1',
                'generated_at': reference.isoformat(), 'sessions': [],
            }))
            with patch.object(probe, 'ROOT', root), patch.object(probe, 'run') as builder:
                with self.assertRaisesRegex(ValueError, 'Missing verified canonical scan coverage'):
                    probe.run_paired(coverage_reference=reference)
                builder.assert_not_called()
            self.assertEqual(list(output.iterdir()), [])

    def test_alias_comparison_counts_exact_recovery_and_flags_replaced_closure(self):
        old = {f: {"directional": {"private-a", "private-b"},
                   "closed": {"private-a", "private-b"}, "geometry": {"existing"},
                   "hard": True} for f in probe.FAMILIES}
        new = {f: {"directional": set(), "closed": {"private-b"},
                   "geometry": {"existing", "recovered"}, "hard": True} for f in probe.FAMILIES}
        evidence = probe.compare_alias_evidence(old, new)
        self.assertFalse(evidence["conserved"])
        for entry in evidence["families"].values():
            self.assertEqual(entry["directional_recovered"], 1)
            self.assertEqual(entry["directional_still_closed"], 1)
            self.assertEqual(entry["added_pre_route_geometries"], 1)
        self.assertNotIn("private-", repr(evidence))
        for row in new.values():
            row["closed"] = set()
        self.assertTrue(probe.compare_alias_evidence(old, new)["conserved"])
        new["bls"]["geometry"] = set()
        self.assertFalse(probe.compare_alias_evidence(old, new)["conserved"])
        with self.assertRaises(ValueError):
            probe.run(original_shipyard_alias_only=True)

    def test_scoped_travel_comparison_is_opt_in_and_uses_same_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'data/config/source.json'
            source.parent.mkdir(parents=True)
            source.write_text('{}')
            def calculate(**kwargs):
                output = root / 'data/runtime/audit_previews/v2_release_probe'
                (output / kwargs['proof_name']).write_text('{}')
            with patch.object(probe, 'ROOT', root), patch.object(probe, 'run', side_effect=calculate) as builder:
                probe.run_paired(compare_scoped_travel=True)
                calls = [c.kwargs for c in builder.call_args_list]
            self.assertEqual([c['proof_name'] for c in calls],
                             ['ordinary.json', 'operational.json', 'scoped_travel.json'])
            self.assertEqual([c.get('scoped_travel', False) for c in calls], [False, False, True])
            self.assertEqual(len({c['reference_time'] for c in calls}), 1)
            self.assertTrue(calls[-1]['operational'])
        with self.assertRaisesRegex(ValueError, 'restricted'):
            probe.run(scoped_travel=True)
