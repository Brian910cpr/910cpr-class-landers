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
    def test_native_seated_provider_uses_request_only_publication(self):
        source = demand(
            canonical_session_id="12345678-0000-4000-8000-000000000001",
            external_course_id=None,
            course_key="aha-bls-provider",
            source="manual",
            registration_backend="landerware",
            session_status="scheduled",
            visibility="public",
            registration_status="open",
            workspace_projection_status="current",
            count_available=True,
            max_students=12,
            location_id="fd44e20f-af86-4198-ab7c-fa13dad6a7fd",
        )
        rows, _ = resolve_canonical_demand([], [source], include_native_requests=True)
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual("209806", row["course_id"])
        self.assertTrue(row["public_request_only"])
        self.assertNotIn("registration_url", row)
        for fields in (
            {"visibility": "private"},
            {"public_direct_booking": False},
            {"registration_status": "closed"},
            {"active_registration_count": 0},
            {"active_registration_count": 12},
            {"count_available": False},
            {"workspace_projection_status": "stale"},
            {"location_id": "different-venue"},
        ):
            with self.subTest(fields=fields):
                rows, _ = resolve_canonical_demand(
                    [], [dict(source, **fields)], include_native_requests=True
                )
                self.assertEqual([], rows)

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
        self.assertNotIn("email", source)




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
