import unittest
from pathlib import Path

from scripts.anchor_state import promote_seated_sessions
from scripts.canonical_scheduling_demand import resolve_canonical_demand, summarize_positive_v1_attribution


def occurrence(**overrides):
    row = {
        "session_id": "enrollware-row",
        "course_id": "359474",
        "course_key": "aha_bls_renewal",
        "start_at": "2026-09-14T11:15:00-04:00",
        "end_at": "2026-09-14T13:15:00-04:00",
        "location_name": ":: Wilmington; Shipyard Blvd - B",
        "lead_instructor_name": "Brian Ennis",
        "public_direct_booking": True,
    }
    row.update(overrides)
    return row


def demand(**overrides):
    row = {
        "canonical_session_id": "durable-sep-14-bls-renewal",
        "external_class_id": None,
        "external_course_id": "359474",
        "course_key": "aha_bls_renewal",
        "start_at": "2026-09-14T11:15:00-04:00",
        "end_at": "2026-09-14T13:15:00-04:00",
        "location_name": "Wilmington Shipyard Blvd B",
        "lead_instructor_name": "Brian Ennis",
        "active_registration_count": 1,
        "demand_basis": "canonical_active_registrations",
    }
    row.update(overrides)
    return row


class CanonicalSchedulingDemandTests(unittest.TestCase):
    def test_sep_14_regression_matches_without_inventing_class_id(self):
        sessions, audit = resolve_canonical_demand([occurrence()], [demand()])
        self.assertEqual("durable-sep-14-bls-renewal", sessions[0]["canonical_session_id"])
        self.assertEqual(1, sessions[0]["active_registration_count"])
        self.assertNotIn("external_class_id", sessions[0])
        self.assertEqual("strict_occurrence_identity", audit[0]["match_basis"])
        self.assertEqual(1, len(promote_seated_sessions(sessions)))

    def test_exact_external_class_id_wins(self):
        rows = [occurrence(session_id="13800001"), occurrence(session_id="13800002")]
        sessions, audit = resolve_canonical_demand(rows, [demand(external_class_id="13800002")])
        self.assertNotIn("canonical_session_id", sessions[0])
        self.assertEqual("durable-sep-14-bls-renewal", sessions[1]["canonical_session_id"])
        self.assertEqual("external_class_id", audit[0]["match_basis"])

    def test_duplicate_exact_occurrences_cannot_keep_public_routes(self):
        first = occurrence(session_id="duplicate", visibility="public",
                           registration_url="https://example.test/first")
        second = occurrence(session_id="duplicate", visibility="public",
                            start_at="2026-09-15T11:15:00-04:00",
                            end_at="2026-09-15T13:15:00-04:00",
                            registration_url="https://example.test/second")
        exact = demand(external_class_id="duplicate", visibility="unlisted")
        fallback = demand(canonical_session_id="fallback", visibility="public")
        for claims in ([exact], [exact, fallback], [fallback, exact]):
            with self.subTest(claims=claims):
                rows, audit = resolve_canonical_demand([first, second], claims)
                self.assertEqual(2, len(rows))
                for original, row in zip((first, second), rows):
                    self.assertEqual(original["start_at"], row["start_at"])
                    self.assertEqual(original["end_at"], row["end_at"])
                    self.assertFalse(row["public_direct_booking"])
                    self.assertEqual("closed", row["registration_status"])
                    self.assertEqual("ambiguous", row["demand_status"])
                    self.assertIsNone(row["active_registration_count"])
                self.assertTrue(all(item["result"] == "ambiguous" for item in audit))

    def test_ambiguous_fallback_fails_closed(self):
        sessions, audit = resolve_canonical_demand([occurrence(session_id="a"), occurrence(session_id="b")], [demand()])
        self.assertFalse(any("canonical_session_id" in row for row in sessions))
        self.assertEqual("ambiguous", audit[0]["result"])
        self.assertEqual(2, audit[0]["candidate_count"])

    def test_add_increment_cancel_and_move_recompute_both_occurrences(self):
        old = occurrence(session_id="old", start_at="2026-09-14T11:15:00-04:00")
        new = occurrence(session_id="new", start_at="2026-09-15T11:15:00-04:00")
        first, _ = resolve_canonical_demand([old], [demand(active_registration_count=1)])
        second, _ = resolve_canonical_demand([old], [demand(active_registration_count=2)])
        cancelled, _ = resolve_canonical_demand([old], [demand(active_registration_count=0)])
        moved, _ = resolve_canonical_demand(
            [old, new],
            [demand(active_registration_count=0), demand(canonical_session_id="new-durable", start_at="2026-09-15T11:15:00-04:00")],
        )
        self.assertEqual(1, promote_seated_sessions(first)[0]["registered_count"])
        self.assertEqual(2, promote_seated_sessions(second)[0]["registered_count"])
        self.assertEqual([], promote_seated_sessions(cancelled))
        self.assertEqual(["new"], [row["session_id"] for row in promote_seated_sessions(moved)])

    def test_multiple_rows_in_same_window_do_not_all_promote(self):
        rows = [occurrence(session_id="bls"), occurrence(session_id="heartcode", course_id="210549", course_key="aha_bls_heartcode")]
        sessions, _ = resolve_canonical_demand(rows, [demand(external_class_id="bls")])
        self.assertEqual(["bls"], [row["session_id"] for row in promote_seated_sessions(sessions)])

    def test_private_and_unlisted_canonical_identity_overrides_legacy_public_route(self):
        for visibility in ("private", "unlisted", "internal"):
            with self.subTest(visibility=visibility):
                rows, audit = resolve_canonical_demand(
                    [occurrence(public_direct_booking=True, visibility="public")],
                    [demand(visibility=visibility, registration_status="open")],
                )
                row = rows[0]
                self.assertEqual(visibility, row["visibility"])
                self.assertFalse(row["public_direct_booking"])
                self.assertEqual("closed", row["registration_status"])
                self.assertEqual("canonical_class_sessions", row["registration_status_source"])
                # Privacy cannot erase the registered operational commitment.
                self.assertEqual(1, row["active_registration_count"])
                self.assertEqual("current", row["demand_status"])
                self.assertEqual("matched", audit[0]["result"])

    def test_unlisted_visibility_survives_stale_start_identity(self):
        rows, _ = resolve_canonical_demand(
            [occurrence(session_id="13800001", public_direct_booking=True)],
            [demand(external_class_id="13800001", visibility="unlisted",
                    registration_status="open", start_at="2026-09-15T11:15:00-04:00")],
        )
        row = rows[0]
        self.assertEqual("unlisted", row["visibility"])
        self.assertFalse(row["public_direct_booking"])
        self.assertEqual("closed", row["registration_status"])
        self.assertEqual("stale_anchor", row["demand_status"])

    def test_public_canonical_visibility_does_not_suppress_existing_open_route(self):
        rows, _ = resolve_canonical_demand(
            [occurrence(visibility="private", public_direct_booking=True)],
            [demand(visibility="public", registration_status="open")],
        )
        self.assertEqual("public", rows[0]["visibility"])
        self.assertTrue(rows[0]["public_direct_booking"])
        self.assertEqual(1, rows[0]["active_registration_count"])

    def test_explicit_nonjoinability_preserves_recorded_seat(self):
        rows, audit = resolve_canonical_demand(
            [occurrence(visibility="public", public_direct_booking=True)],
            [demand(visibility="public", registration_status="open",
                    public_direct_booking=False)],
        )
        self.assertFalse(rows[0]["public_direct_booking"])
        self.assertEqual("closed", rows[0]["registration_status"])
        self.assertEqual(1, rows[0]["active_registration_count"])
        self.assertEqual("matched", audit[0]["result"])

    def test_conflicting_claimants_withhold_route_in_either_order(self):
        public = demand(canonical_session_id="public-claim", external_class_id="same",
                        visibility="public", registration_status="open")
        restricted = dict(public, canonical_session_id="restricted-claim",
                          visibility="unlisted")
        for claims in ([public, restricted], [restricted, public]):
            with self.subTest(claims=claims):
                source = occurrence(session_id="same", visibility="public",
                                    public_direct_booking=True)
                rows, audit = resolve_canonical_demand([source], claims)
                self.assertEqual(1, len(rows))
                self.assertEqual(source["start_at"], rows[0]["start_at"])
                self.assertEqual(source["end_at"], rows[0]["end_at"])
                self.assertFalse(rows[0]["public_direct_booking"])
                self.assertEqual("closed", rows[0]["registration_status"])
                self.assertIsNone(rows[0]["active_registration_count"])
                self.assertFalse(rows[0]["count_available"])
                self.assertTrue(all(item["result"] == "ambiguous" for item in audit))

    def test_explicit_nonjoinability_cannot_synthesize_native_event_route(self):
        source = demand(
            external_class_id="lw-12345678-0000-4000-8000-000000000001",
            source="landerware_event", registration_backend="landerware",
            session_status="scheduled", visibility="public",
            registration_status="open", workspace_projection_status="current",
            count_available=True,
        )
        rows, _ = resolve_canonical_demand([], [source])
        self.assertEqual(1, len(rows))
        self.assertTrue(rows[0]["public_direct_booking"])
        rows, _ = resolve_canonical_demand([], [dict(source, public_direct_booking=False)])
        self.assertEqual([], rows)

    def test_audit_contains_no_participant_pii(self):
        _, audit = resolve_canonical_demand([occurrence()], [demand()])
        serialized = str(audit).lower()
        self.assertNotIn("email", serialized)
        self.assertNotIn("customer", serialized)
        self.assertNotIn("participant", serialized)

    def test_positive_private_with_no_legacy_row_is_v1_gap_not_public_anchor(self):
        private = demand(visibility="private", session_status="scheduled",
                         count_available=True, active_registration_count=1,
                         external_class_id=None)
        resolved, audit = resolve_canonical_demand([], [private])
        self.assertEqual([], resolved)
        self.assertEqual([], promote_seated_sessions(resolved))
        summary = summarize_positive_v1_attribution([private], audit)
        self.assertEqual(1, summary["positive_active_sessions"])
        self.assertEqual(1, summary["unmatched_positive"])
        self.assertEqual(1, summary["v1_identity_gap_positive"])
        self.assertEqual("v1_occurrence_identity_only_not_v2_occupancy", summary["scope"])
        self.assertNotIn(private["canonical_session_id"], str(summary))

    def test_positive_v1_audit_separates_matched_from_ambiguous(self):
        positive = demand(session_status="active", count_available=True)
        resolved, audit = resolve_canonical_demand([occurrence()], [positive])
        summary = summarize_positive_v1_attribution([positive], audit)
        self.assertEqual(1, len(promote_seated_sessions(resolved)))
        self.assertEqual(1, summary["matched_positive"])
        self.assertEqual(0, summary["v1_identity_gap_positive"])
        _, ambiguous_audit = resolve_canonical_demand(
            [occurrence(session_id="a"), occurrence(session_id="b")], [positive])
        ambiguous = summarize_positive_v1_attribution([positive], ambiguous_audit)
        self.assertEqual(1, ambiguous["ambiguous_positive"])
        self.assertEqual(1, ambiguous["v1_identity_gap_positive"])

    def test_private_recorded_seat_counts_without_external_roster_authority(self):
        private = demand(
            session_status="active", visibility="private",
            canonical_recorded_registration_count=1,
            active_registration_count=None, count_available=False,
            demand_basis="unknown",
        )
        _, audit = resolve_canonical_demand([], [private])
        summary = summarize_positive_v1_attribution([private], audit)
        self.assertEqual(1, summary["positive_active_sessions"])
        self.assertEqual(1, summary["positive_recorded_without_external_roster_proof"])
        self.assertEqual(1, summary["unmatched_positive"])
        self.assertNotIn(private["canonical_session_id"], str(summary))
        self.assertEqual(0, summarize_positive_v1_attribution(
            [dict(private, session_status="canceled")], audit)["positive_active_sessions"])
        self.assertEqual(0, summarize_positive_v1_attribution(
            [dict(private, canonical_recorded_registration_count=True)], audit)["positive_active_sessions"])

    def test_v1_audit_excludes_provisional_and_canceled_or_unproven_seats(self):
        rows = [
            demand(session_status="active", count_available=True,
                   active_registration_count=0),
            demand(session_status="canceled", count_available=True,
                   active_registration_count=1),
            demand(session_status="scheduled", count_available=False,
                   active_registration_count=1),
            demand(session_status="scheduled", count_available=True,
                   active_registration_count=True),
        ]
        summary = summarize_positive_v1_attribution(
            rows, [{"result": "unmatched"}] * len(rows))
        self.assertEqual(0, summary["positive_active_sessions"])
        self.assertEqual(0, summary["v1_identity_gap_positive"])

    def test_positive_breakdown_keys_by_exact_audit_identity_and_excludes_empty(self):
        def row(name, **overrides):
            return demand(**(dict(canonical_session_id="private-test-" + name,
                                  session_status="scheduled", active_registration_count=1,
                                  count_available=True) | overrides))
        rows = [
            row("native", visibility="private", registration_backend="landerware",
                operational_has_active_seat=True, external_class_id=None,
                start_at="2026-09-15T16:00:00Z"),
            row("exact-missing", external_class_id="missing-alias"),
            row("unknown", external_class_id="unknown-alias",
                canonical_recorded_registration_count=1, active_registration_count=None,
                count_available=False, demand_basis="unknown", operational_has_active_seat=True),
            row("stale-start", external_class_id="stale-alias", start_at="2026-09-15T16:00:00Z"),
            row("conflict", external_class_id="conflicted-alias"),
            row("empty", active_registration_count=0, operational_has_stale_commitment=True,
                start_at="2026-09-17T16:00:00Z"),
        ]
        occurrences = [occurrence(session_id=alias) for alias in
                       ("unknown-alias", "stale-alias", "conflicted-alias", "conflicted-alias")]
        resolved, audit = resolve_canonical_demand(occurrences, rows)
        result = summarize_positive_v1_attribution(rows, reversed(audit))
        self.assertEqual(result["positive_active_sessions"], 5)
        self.assertEqual(result["positive_attribution_split"], {
            "matched": 0, "missing_exact_identity": 1, "missing_strict_identity": 1,
            "stale_start": 1, "unknown_count": 1, "conflict": 1, "unaligned_audit": 0, "other": 0,
        })
        self.assertEqual(result["raw_operational_flags"], {
            "scheduled_or_active_rows": 6, "active_seat_rows": 2,
            "stale_commitment_only_rows": 1, "rows_without_either_flag": 3,
        })
        self.assertEqual(result["audit_alignment"], {
            "projection_rows_without_unique_matching_audit": 0, "orphan_audit_rows": 0,
        })
        self.assertEqual(promote_seated_sessions(resolved), [])
        self.assertNotIn("private-test-", repr(result))
        self.assertNotIn("-alias", repr(result))

    def test_unaligned_audit_does_not_invent_positive_match(self):
        item = demand(session_status="active", count_available=True)
        _, audit = resolve_canonical_demand([occurrence()], [item])
        repeated = summarize_positive_v1_attribution([item], audit * 2)
        self.assertEqual(repeated["positive_attribution_split"]["unaligned_audit"], 1)
        self.assertEqual(repeated["matched_positive"], 0)
        wrong = summarize_positive_v1_attribution([item], [dict(audit[0], external_class_id="wrong")])
        self.assertEqual(wrong["audit_alignment"], {
            "projection_rows_without_unique_matching_audit": 1, "orphan_audit_rows": 1,
        })
        self.assertEqual(wrong["positive_attribution_split"]["unaligned_audit"], 1)

    def test_actual_http_projection_passes_existing_fetcher_without_promoting_private_seats(self):
        import json
        import subprocess
        from scripts.fetch_canonical_scheduling_demand import validate_payload

        root = Path(__file__).resolve().parents[1]
        common = dict(status="scheduled", registration_backend="landerware",
                      visibility="private", registration_status="closed",
                      start_at="2030-09-14T15:15:00Z", end_at="2030-09-14T17:15:00Z",
                      consumption_end_at="2030-09-14T17:45:00Z")
        fixtures = [
            dict(common, id="manual-numeric", source="manual", external_class_id="999999",
                 registrations=[dict(status="registered", registration_source="manual")]),
            dict(common, id="native-numeric", source="landerware_public_offer", external_class_id="999998",
                 registrations=[dict(status="registered", registration_source="landerware_native_checkout")]),
            dict(common, id="local-manual", source="manual",
                 registrations=[dict(status="confirmed", registration_source="manual")]),
            dict(common, id="pending", source="manual",
                 registrations=[dict(status="payment_pending", registration_source="manual")]),
            dict(common, id="cancelled", source="manual",
                 registrations=[dict(status="registered", canceled_at="2030-09-01T10:00:00Z")]),
        ]
        packet = json.loads(subprocess.check_output(
            ["node", "tests/helpers/canonical_demand_endpoint.cjs"],
            cwd=root, input=json.dumps(fixtures), text=True))
        validated = validate_payload(packet)
        coverage = validated["scan_coverage"]
        self.assertEqual(coverage["pagination"], "exact_count_verified")
        self.assertEqual(coverage["session_count"], len(fixtures))
        rows = {row["canonical_session_id"]: row for row in validated["sessions"]}
        self.assertEqual(set(rows), {row["id"] for row in fixtures})
        self.assertEqual(rows["manual-numeric"]["operational_commitment_state"], "unverified_external_hard_only")
        self.assertEqual(rows["native-numeric"]["operational_commitment_state"], "attested_active")
        self.assertIsNone(rows["native-numeric"]["active_registration_count"])
        self.assertEqual(rows["local-manual"]["operational_commitment_state"], "attested_active")
        self.assertEqual(rows["pending"]["pending_payment_registration_count"], 1)
        self.assertEqual(rows["pending"]["operational_commitment_state"], "empty")
        self.assertEqual(rows["cancelled"]["canonical_recorded_registration_count"], 0)
        self.assertTrue(all(row["visibility"] == "private" and row["registration_status"] == "closed"
                            for row in rows.values()))
        self.assertTrue(all("registrations" not in row for row in rows.values()))

    def test_protected_projection_source_has_required_contract_and_no_customer_fields(self):
        source = (Path(__file__).resolve().parents[1] / "supabase/functions/canonical-scheduling-demand/index.ts").read_text(encoding="utf-8")
        for field in (
            "canonical_session_id", "external_class_id", "external_course_id", "course_key",
            "start_at", "end_at", "location_id", "location_name", "lead_instructor_id",
            "lead_instructor_name", "source", "session_status", "active_registration_count", "demand_basis",
        ):
            self.assertIn(field, source)
        self.assertIn('req.headers.get("x-hot-sync-admin-key")', source)
        self.assertNotIn("customers", source)
        self.assertNotIn("first_name", source)
        self.assertNotIn("last_name", source)
        # The endpoint may inspect confirmation provenance internally; forbid
        # participant contact fields, not the word "email" in internal names.
        for forbidden in ('"email"', "customer_email", "participant_email"):
            self.assertNotIn(forbidden, source)


class CanonicalOperationalProbeTests(unittest.TestCase):
    def test_effective_window_audit_detects_missing_block_in_second_window(self):
        from scripts.canonical_operational_probe import instant, effective_window_audit
        def ts(hour):
            return f"2026-12-08T{hour:02}:00:00Z"
        windows = [{"source_availability_window": wid, "start": ts(9), "end": ts(13),
                    "instructor_name": "Fixture Lead"} for wid in ("first", "second")]
        source = {"id": "private-fixture", "start": ts(10), "end": ts(11)}
        canon = {"private-fixture": {"instructor": "Fixture Lead"}}
        relationships = {"private-fixture": (instant(ts(10)), instant(ts(11)))}
        def report(wid, effective=True, unsafe=False):
            return {"availability_window": wid, "normalized_occupancy": [source],
                    "resource_availability": [{"instructor": "Fixture Lead", "location": "Fixture Room",
                        "start": ts(9), "end": ts(13), "blockers": [
                            {"source_id": source["id"], "start": ts(10), "end": ts(11)}] if effective else [],
                        "free": [(ts(9), ts(10)), (ts(11), ts(13))] if effective else [(ts(9), ts(13))]}],
                    "accepted": [{"start": ts(10), "end": ts(11)}] if unsafe else []}
        def audit(reports, closed=(), rows=windows):
            return effective_window_audit(relationships, canon, rows, reports, closed, "Fixture Room")
        result = audit([report("first"), report("second", False)])
        self.assertEqual(result["expected_pairs"], 2)
        self.assertEqual(result["verified_pairs"], 1)
        self.assertEqual(result["missing_effective_block_pairs"], 1)
        self.assertEqual(result["unsafe_free_or_offer_pairs"], 1)
        self.assertEqual(audit([report("first"), report("second", unsafe=True)])["verified_pairs"], 1)
        self.assertEqual(audit([report("first"), report("second")])["verified_pairs"], 2)
        self.assertEqual(audit([report("first")], [{"window_id": "second"}])["closed_pairs"], 1)
        canon["private-fixture"] = {"instructor": "Other", "availability_location_mode": "instructor_time_only"}
        self.assertEqual(audit([report("first"), report("second")])["unrelated_pairs"], 2)
        canon["private-fixture"] = {"instructor": "Other"}
        self.assertEqual(audit([report("first"), report("second")])["unresolved_applicability_pairs"], 2)
        canon["private-fixture"] = {"instructor": "Unknown", "instructor_unassigned": True}
        copied = report("second")
        copied["normalized_occupancy"] = [dict(source, id="copy", canonical_source_id=source["id"])]
        copied["resource_availability"][0]["blockers"][0]["source_id"] = "copy"
        self.assertEqual(audit([report("first"), copied])["verified_pairs"], 2)

    def test_effective_window_audit_requires_contiguous_exact_provenance_union(self):
        from scripts.canonical_operational_probe import instant, effective_window_audit
        def ts(clock):
            return f"2026-12-08T{clock}:00Z"
        key = "fixture-commitment"
        left, right = ts("10:00"), ts("11:00")
        ws, we = ts("09:00"), ts("13:00")
        windows = [{"source_availability_window": "w", "start": ws, "end": we,
                    "instructor_name": "Fixture Lead"}]
        canon = {key: {"instructor": "Fixture Lead"}}
        relations = {key: (instant(left), instant(right))}
        def block(a, b, identity=key):
            return {"source_id": identity, "start": ts(a), "end": ts(b)}
        def audit(blockers, identity=key, free=None, accepted=None):
            reports = [{"availability_window": "w",
                        "normalized_occupancy": [{"id": identity, "canonical_source_id": key,
                                                  "start": left, "end": right}],
                        "resource_availability": [{"instructor": "Fixture Lead", "location": "Fixture Room",
                            "start": ws, "end": we, "blockers": blockers,
                            "free": [(ws, left), (right, we)] if free is None else free}],
                        "accepted": [] if accepted is None else accepted}]
            return effective_window_audit(relations, canon, windows, reports, [], "Fixture Room")
        contiguous = [block("10:30", "11:00"), block("10:00", "10:30")]
        self.assertEqual(audit(contiguous)["verified_pairs"], 1)
        self.assertEqual(audit([block("09:45", "10:40"), block("10:20", "11:15")])["verified_pairs"], 1)
        for blockers in ([block("10:00", "10:29"), block("10:30", "11:00")],
                         [block("10:00", "10:30"), block("10:30", "11:00", "unrelated")]):
            self.assertEqual(audit(blockers)["missing_effective_block_pairs"], 1)
            self.assertEqual(audit(blockers)["verified_pairs"], 0)
        self.assertEqual(audit([block("10:00", "11:00", None)], identity=None)["missing_effective_block_pairs"], 1)
        self.assertEqual(audit(contiguous, free=[(ws, we)])["unsafe_free_or_offer_pairs"], 1)
        self.assertEqual(audit(contiguous, accepted=[{"start": left, "end": right}])["verified_pairs"], 0)

    def test_window_coverage_conserves_relationships_and_preserves_bookends(self):
        from scripts.canonical_operational_probe import instant, window_coverage
        def ts(hour):
            return f"2026-12-08T{hour:02}:00:00Z"
        def span(start, end):
            return (instant(ts(start)), instant(ts(end)))
        selected = [
            {"source_availability_window": "w1", "start": ts(9), "end": ts(11)},
            {"source_availability_window": "w2", "start": ts(11), "end": ts(13)},
        ]
        reports, closed = [{"availability_window": "w1"}], [{"window_id": "w2"}]
        relationships = {"bookend": span(8, 9), "unobserved": span(10, 12),
                         "closed": span(11, 12), "touches": span(13, 14)}
        result = window_coverage(relationships, {"bookend"}, selected, reports, closed)
        self.assertEqual(result, dict(engine_observed=1, evaluated_overlap_not_observed=1,
                                      closed_overlap_only=1, temporally_disjoint=1))
        with self.assertRaisesRegex(ValueError, "conserve"):
            window_coverage(relationships, set(), selected, reports, [])

    def test_missing_gravity_partition_conserves_only_unobserved_candidates(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit

        def ts(hour):
            return f"2026-12-08T{hour:02}:00:00Z"

        person = {"display_name": "Fixture Lead", "external_ids": {"instructor_id": "i1"}}
        rows = []
        projected = []
        for key, start, end in (("observed", 9, 10), ("omitted", 10, 11),
                                ("closed", 11, 12), ("disjoint", 13, 14)):
            raw = demand(canonical_session_id=key, start_at=ts(start), end_at=ts(end),
                         session_status="active", operational_commitment_state="attested_active",
                         canonical_recorded_registration_count=1, catalog_course_id="359474",
                         lead_instructor_id="fixture-assignment",
                         lead_instructor_identity={"status": "verified", "catalog_external_id": "i1"})
            rows.append(raw)
            projected.append(bind_commitment({"source_event_id": key}, raw, [person], {"359474"}))
        self.assertTrue(all(row["kind"] == "paid" and not row["public_direct_booking"]
                            for row in projected))
        selected = [
            {"source_availability_window": "open", "start": ts(9), "end": ts(11)},
            {"source_availability_window": "closed", "start": ts(11), "end": ts(13)},
        ]
        reports = [{"availability_window": "open", "normalized_occupancy": [
            {"id": "observed", "start": ts(9), "end": ts(10), "kind": "paid", "course": "359474"}
        ]}]
        audit = hard_block_audit(rows, projected, reports, {"359474"},
                                 selected=selected, closed=[{"window_id": "closed"}])
        missing = audit["missing_gravity_window_coverage"]
        self.assertEqual(missing, dict(engine_observed=0, evaluated_overlap_not_observed=1,
                                       closed_overlap_only=1, temporally_disjoint=1))
        self.assertEqual(sum(missing.values()), audit["gravity_dispositions"]["candidate_not_evaluated"])
        self.assertEqual(audit["positive_hard_rows"], 4)
        self.assertTrue(audit["global_hard_projection_verified"])
        self.assertFalse(audit["audit_complete"])

    def test_private_verified_seat_keeps_full_consumption_without_roster_or_route(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit
        raw = demand(source="confirmed_booking_intake", visibility="private",
            session_status="active", consumption_end_at="2026-09-14T13:45:00-04:00",
            lead_instructor_id="canonical-assignment", count_available=False,
            active_registration_count=None, operational_commitment_state="attested_active",
            canonical_recorded_registration_count=1, catalog_course_id="359474",
            lead_instructor_identity={"status": "verified", "catalog_external_id": "i1"})
        person = {"display_name": "Verified Lead", "external_ids": {"instructor_id": "i1"}}
        projected = bind_commitment({"source_event_id": raw["canonical_session_id"]},
                                    raw, [person], {"359474"})
        self.assertEqual(projected["kind"], "paid")
        self.assertEqual(projected["instructor"], "Verified Lead")
        self.assertEqual(projected["end"].isoformat(), "2026-09-14T17:45:00+00:00")
        self.assertFalse(projected["public_direct_booking"])
        self.assertEqual(hard_block_audit([raw], [projected], [])["gravity_dispositions"], {"candidate_not_evaluated": 1})
        with self.assertRaisesRegex(ValueError, "consumption bounds"):
            hard_block_audit([raw], [projected], [{"normalized_occupancy": [{
                "id": raw["canonical_session_id"], "start": projected["start"], "end": raw["end_at"]}]}])

    def test_pending_only_relationship_remains_hard_and_never_paid(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit
        raw = demand(session_status="scheduled", operational_commitment_state="empty",
                     canonical_recorded_registration_count=0, pending_payment_registration_count=1,
                     active_registration_count=0, count_available=True)
        key = raw["canonical_session_id"]
        projected = bind_commitment({"source_event_id": key}, raw, [], {})
        self.assertEqual(projected["kind"], "hold")
        with self.assertRaisesRegex(ValueError, "lost pending registration protection"):
            hard_block_audit([raw], [], [])
        source = {"id": key, "start": projected["start"].isoformat(),
                  "end": projected["end"].isoformat(), "kind": "hold"}
        audit = hard_block_audit([raw], [projected], [{"normalized_occupancy": [source]}])
        self.assertEqual(audit["pending_only_source_rows"], 1)
        self.assertEqual(audit["pending_only_seen_in_evaluated_windows"], 1)
        self.assertEqual(audit["positive_source_rows"], 0)
        self.assertTrue(audit["audit_complete"])
        self.assertFalse(hard_block_audit([raw], [projected], [{"normalized_occupancy": []}])["audit_complete"])
        with self.assertRaisesRegex(ValueError, "changed pending registration protection"):
            hard_block_audit([raw], [projected], [{"normalized_occupancy": [dict(source, kind="paid")]}])

    def test_exact_joined_shipyard_intake_aliases_do_not_infer_room_or_public_admission(self):
        from scripts.canonical_operational_probe import bind_commitment
        venue = "910CPR Office - Shipyard Blvd"
        for label in (
            "910CPR,4018 Shipyard Blvd,Room B,Wilmington,NC28403",
            "910CPR, 4018 Shipyard Blvd, Room B, Wilmington",
            "4018 Shipyard Blvd, Wilmington, NC",
        ):
            with self.subTest(label=label):
                raw = demand(location_id="verified-location", canonical_location_name=venue,
                             location_name=label, operational_commitment_state="attested_active")
                result = bind_commitment({"location": label}, raw, [], {})
                self.assertEqual(result["location"], venue)
                self.assertNotIn("resource", result)
                self.assertFalse(result["public_direct_booking"])
                control = bind_commitment({"location": label}, raw, [], {},
                    {"probe_original_shipyard_alias_only": True})
                expected = venue if label.startswith("910CPR,4018") else label
                self.assertEqual(control["location"], expected)
                self.assertEqual({k: v for k, v in result.items() if k != "location"},
                                 {k: v for k, v in control.items() if k != "location"})
                for conflicting in (dict(raw, location_id=None),
                                    dict(raw, canonical_location_name="Another venue"),
                                    dict(raw, location_name=label + " Annex")):
                    original = conflicting["location_name"]
                    untouched = bind_commitment({"location": original}, conflicting, [], {})
                    self.assertEqual(untouched["location"], original)

    def test_unverified_lead_and_empty_shell_are_hard_only(self):
        from scripts.canonical_operational_probe import bind_commitment
        raw = demand(session_status="scheduled", operational_commitment_state="attested_active",
                     catalog_course_id="359474",
                     lead_instructor_name="Exact-looking label",
                     lead_instructor_identity={"status": "unresolved"})
        projected = bind_commitment({}, raw, [], {"359474"})
        self.assertTrue(projected["instructor_unassigned"])
        self.assertEqual(projected["gravity_disposition"], "unresolved_lead")
        self.assertEqual(projected["kind"], "hold")
        zero = bind_commitment({}, dict(raw, operational_commitment_state="empty",
                               active_registration_count=0, count_available=True), [], {"359474"})
        self.assertEqual(zero["kind"], "hold")
        self.assertEqual(zero["gravity_disposition"], "hard_only")


class LanderWareRetirementTests(unittest.TestCase):
    def test_retirement_suppresses_exact_legacy_alias_at_actual_instant_only(self):
        from scripts.canonical_scheduling_demand import exclude_non_session_sources
        retired = {"retired_session_sources": [
            {"external_class_id": "80001", "start_at": "2026-12-07T22:30:00Z"}]}
        stale = {"session_id": "80001", "timing": {"start_at": "2026-12-07T17:30:00-05:00"}}
        different = dict(stale, session_id="80002")
        later = dict(stale, timing={"start_at": "2026-12-08T17:30:00-05:00"})
        kept, removed = exclude_non_session_sources([stale, different, later], retired)
        self.assertEqual([different, later], kept)
        self.assertEqual([], removed)  # Retirement is not a non-session classification.

    def test_exact_retirement_filters_both_occupancy_inputs_without_erasing_other_commitments(self):
        from copy import deepcopy
        from scripts.block_start_time_selector import build_occupancy

        stale = occurrence(session_id="80001", start_at="2026-12-07T17:30:00-05:00",
                           end_at="2026-12-07T18:30:00-05:00")
        different_id = dict(stale, session_id="80002")
        different_instant = dict(stale, start_at="2026-12-08T17:30:00-05:00",
                                 end_at="2026-12-08T18:30:00-05:00")
        loaded = {
            "sessions_current": {"sessions": [stale, different_id, different_instant]},
            "schedule_future": {"sessions": [stale, different_id, different_instant]},
            "canonical_demand": {
                "retired_session_sources": [{"external_class_id": "80001",
                                             "start_at": "2026-12-07T22:30:00Z"}],
                "sessions": [],
            },
        }
        original = deepcopy(loaded)
        for allow_unresolved in (False, True):
            with self.subTest(allow_unresolved=allow_unresolved):
                blocks = build_occupancy(loaded, {}, allow_unresolved=allow_unresolved)
                self.assertEqual(4, len(blocks))
                for source in ("data/sessions_current.json", "docs/data/schedule_future.json"):
                    selected = [row for row in blocks if row["source_file"] == source]
                    self.assertEqual(2, len(selected))
                    self.assertEqual({7, 8}, {row["start"].day for row in selected})
                    self.assertTrue(all(row["end"] > row["start"] for row in selected))
                    if allow_unresolved:
                        self.assertEqual({"80001", "80002"},
                                         {row["source_event_id"] for row in selected})
                self.assertEqual(original, loaded)

    def test_retirement_cannot_override_active_canonical_counterpart(self):
        from datetime import datetime
        from scripts.fetch_canonical_scheduling_demand import validate_payload, SCHEMA_VERSION
        now = datetime.fromisoformat("2026-12-02T14:00:00+00:00")
        packet = {"schema_version": SCHEMA_VERSION, "generated_at": now.isoformat(),
                  "sessions": [demand(external_class_id="80001", start_at="2026-12-07T17:30:00-05:00")],
                  "retired_session_sources": [{"external_class_id": "80001", "start_at": "2026-12-07T22:30:00Z"}]}
        with self.assertRaisesRegex(ValueError, "Conflicting LanderWare session retirement"):
            validate_payload(packet, now=now)
        packet["sessions"] = []
        self.assertEqual(packet["retired_session_sources"], validate_payload(packet, now=now)["retired_session_sources"])


if __name__ == "__main__":
    unittest.main()
