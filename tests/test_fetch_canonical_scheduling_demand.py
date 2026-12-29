from __future__ import annotations

import json
import io
import urllib.error
import urllib.parse
import tempfile
import unittest
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from unittest.mock import patch

from scripts import fetch_canonical_scheduling_demand as subject
from scripts import apply_anchor_policy


NOW = datetime(2026, 9, 11, 23, 0, tzinfo=timezone.utc)


def payload(**session_overrides):
    session = {
        "canonical_session_id": "session-1",
        "external_class_id": "12345",
        "active_registration_count": 2,
    }
    session.update(session_overrides)
    return {
        "schema_version": subject.SCHEMA_VERSION,
        "generated_at": "2026-09-11T22:59:00Z",
        "active_registration_statuses": ["registered", "confirmed", "completed"],
        "sessions": [session],
    }


class FetchCanonicalSchedulingDemandTests(unittest.TestCase):
    def test_http_key_accepts_latin1_unchanged_and_rejects_only_transport_problems(self):
        for key in ("test-key", "caf\u00e9-test"):
            self.assertEqual(subject.validate_admin_key(key), key)
        for key in ("test\r\nvalue", "test\x00value", "test\u2014value", " test", "test "):
            with self.assertRaises(ValueError) as error:
                subject.validate_admin_key(key)
            self.assertNotIn(key, str(error.exception))

    def test_request_owns_iso_bounds_and_does_not_append_second_question_mark(self):
        url = subject.request_url(subject.DEFAULT_URL + "?from=bad&to=bad&secret=private")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual(set(query), {"from", "to"})
        start = datetime.fromisoformat(query["from"][0])
        stop = datetime.fromisoformat(query["to"][0])
        self.assertEqual((stop - start).days, 366)

    def test_protected_dates_cover_elapsed_repeat_gap_across_dst(self):
        zone = ZoneInfo("America/New_York")
        for reference in (datetime(2026, 3, 9, 12, tzinfo=timezone.utc),
                          datetime(2026, 11, 2, 12, tzinfo=timezone.utc),
                          datetime(2025, 12, 8, 12, tzinfo=timezone.utc),
                          datetime(2026, 8, 4, 12, tzinfo=timezone.utc)):
            start, stop = subject.protected_scan_dates(reference)
            first = reference.astimezone(zone).date()
            midnight = lambda day: datetime.combine(day, time.min, zone).astimezone(timezone.utc)
            self.assertGreaterEqual(midnight(first) - midnight(start), timedelta(hours=24))
            self.assertGreaterEqual(midnight(stop) - midnight(first + timedelta(days=90)), timedelta(hours=24))
            self.assertLessEqual((stop - start).days, 94)
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(subject.request_url(subject.DEFAULT_URL, dates=(start, stop))).query)
            self.assertEqual(query, {"from": [start.isoformat()], "to": [stop.isoformat()]})

    def test_protected_coverage_requires_exact_bounds_count_and_unique_identity(self):
        dates = subject.protected_scan_dates(NOW)
        zone = ZoneInfo("America/New_York")
        value = payload()
        value["scan_coverage"] = {
            "start_at": datetime.combine(dates[0], time.min, zone).isoformat(),
            "stop_at_exclusive": datetime.combine(dates[1], time.min, zone).isoformat(),
            "session_count": 1, "pagination": "exact_count_verified",
        }
        subject.validate_scan_coverage(value, dates)
        for change in ({"pagination": "unknown"}, {"session_count": True},
                       {"session_count": 0}, {"start_at": "2026-09-11T00:00:00Z"},
                       {"stop_at_exclusive": None}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                subject.validate_scan_coverage({**value, "scan_coverage": {**value["scan_coverage"], **change}}, dates)
        with self.assertRaises(ValueError):
            subject.validate_scan_coverage(payload(), dates)
        duplicate = {**value, "sessions": value["sessions"] * 2,
                     "scan_coverage": {**value["scan_coverage"], "session_count": 2}}
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            subject.validate_scan_coverage(duplicate, dates)
        empty = {**value, "sessions": [], "scan_coverage": {**value["scan_coverage"], "session_count": 0}}
        subject.validate_scan_coverage(empty, dates)

    def test_protected_run_rejects_legacy_coverage_without_replacing_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            output, status = Path(directory) / "demand.json", Path(directory) / "status.json"
            output.write_text('{"last":"good"}', encoding="utf-8")
            with patch.object(subject, "OUTPUT", output), patch.object(subject, "STATUS_OUTPUT", status), patch.object(subject, "fetch", return_value=payload()) as fetch_mock, patch.dict(subject.os.environ, {"HOT_SYNC_ADMIN_KEY": "test-key"}, clear=True):
                self.assertEqual(subject.run(now=NOW, coverage_reference=NOW), 1)
                self.assertEqual(fetch_mock.call_args.kwargs["dates"], subject.protected_scan_dates(NOW))
            self.assertEqual(output.read_text(), '{"last":"good"}')
            self.assertFalse(json.loads(status.read_text())["success"])

    def test_staged_endpoint_is_fixed_and_requires_explicit_protected_bounds(self):
        dates = subject.protected_scan_dates(NOW)
        with self.assertRaises(ValueError):
            subject.request_url(subject.STAGED_PROBE_URL, dates=dates)
        with self.assertRaises(ValueError):
            subject.request_url(subject.STAGED_PROBE_URL, staged_probe=True)
        for url in (subject.DEFAULT_URL, subject.STAGED_PROBE_URL + "-other", "https://evil.test/functions/v1/canonical-scheduling-demand-probe"):
            with self.assertRaises(ValueError):
                subject.request_url(url, dates=dates, staged_probe=True)
        self.assertEqual(urllib.parse.urlsplit(subject.request_url(subject.STAGED_PROBE_URL, dates=dates, staged_probe=True)).path,
                         "/functions/v1/canonical-scheduling-demand-probe")

    def test_redirect_does_not_forward_admin_header(self):
        from urllib.request import Request
        req = Request(subject.DEFAULT_URL, headers={"X-Hot-Sync-Admin-Key": "synthetic"})
        self.assertIsNone(subject.NoRedirect().redirect_request(req, None, 302, "Found", {}, "https://evil.test/"))

    def test_staged_run_requires_coverage_and_ignores_environment_override(self):
        with tempfile.TemporaryDirectory() as directory:
            output, status = Path(directory) / "demand.json", Path(directory) / "status.json"
            with patch.object(subject, "OUTPUT", output), patch.object(subject, "STATUS_OUTPUT", status), patch.object(subject, "fetch", return_value=payload()) as fetch_mock, patch.dict(subject.os.environ, {"HOT_SYNC_ADMIN_KEY": "test-key", "CANONICAL_SCHEDULING_DEMAND_URL": "https://evil.test"}, clear=True):
                self.assertEqual(subject.run(now=NOW, staged_probe=True), 1)
                fetch_mock.assert_not_called()
                self.assertEqual(subject.run(now=NOW, coverage_reference=NOW, staged_probe=True), 1)
                self.assertEqual(fetch_mock.call_args.kwargs["url"], subject.STAGED_PROBE_URL)
                self.assertTrue(fetch_mock.call_args.kwargs["staged_probe"])
                self.assertFalse(output.exists())

    def test_request_rejects_credential_leaking_targets(self):
        for url in ("https://evil.test/read", subject.DEFAULT_URL.replace("https://", "https://key@"), subject.DEFAULT_URL + "#private"):
            with self.assertRaises(ValueError):
                subject.request_url(url)

    def test_safe_http_error_exposes_only_known_public_error(self):
        for body, expected in [(b'{"error":"Invalid time value","private":"roster"}', "Invalid time value"),
                               (b'{"error":"credential or private roster"}', "withheld"),
                               (b'private HTML', "withheld")]:
            error = urllib.error.HTTPError("https://key@private", 400, "private", {}, io.BytesIO(body))
            result = subject.safe_http_error(error)
            self.assertIn(expected, result)
            self.assertNotIn("roster", result)
            self.assertNotIn("key@", result)

    def test_gateway_formats_do_not_expose_private_body(self):
        for body in (b'{"message":"Invalid API key","private":"student"}',
                     b'{"msg":"Invalid API key"}',
                     b'<html><title>400 Bad Request</title>private student</html>'):
            error = urllib.error.HTTPError("https://private", 400, "private", {}, io.BytesIO(body))
            result = subject.safe_http_error(error)
            self.assertNotIn("student", result)
            self.assertNotIn("withheld", result)

    def test_http_failure_preserves_snapshot_and_redacts_status(self):
        with tempfile.TemporaryDirectory() as directory:
            output, status = Path(directory) / "demand.json", Path(directory) / "status.json"
            output.write_text('{"last":"good"}\n', encoding="utf-8")
            error = urllib.error.HTTPError("https://private", 400, "private", {}, io.BytesIO(b'{"error":"Invalid date range","key":"private"}'))
            with patch.object(subject, "OUTPUT", output), patch.object(subject, "STATUS_OUTPUT", status), patch.object(subject, "fetch", side_effect=error), patch.dict(subject.os.environ, {"HOT_SYNC_ADMIN_KEY":"private"}, clear=True):
                self.assertEqual(subject.run(now=NOW), 1)
            self.assertEqual(output.read_text(), '{"last":"good"}\n')
            result = json.loads(status.read_text())
            self.assertEqual(result["error"], "HTTP 400: Invalid date range")
            self.assertTrue(result["snapshot_preserved"])

    def test_validate_accepts_fresh_pii_free_contract(self):
        self.assertEqual(subject.validate_payload(payload(), now=NOW)["sessions"][0]["active_registration_count"], 2)

    def test_adoption_candidate_shape_does_not_change_demand_or_intervals(self):
        candidate = {
            "kind": "owner_authorized_future_listing_adoption",
            "legacy_listing_id": "98765", "source_course_number": "12345",
            "owner_directive_date": "2026-09-10",
            "shared_instructor_block": "2026-09-12T12:00:00-04:00|lead-a|room-a",
        }
        fields = dict(source="manual", registration_backend="landerware",
                      session_status="scheduled", start_at="2026-09-12T16:00:00Z",
                      consumption_end_at="2026-09-12T20:00:00Z",
                      adopted_listing_lineage=candidate, visibility="private",
                      pending_payment_registration_count=1)
        for count in (0, 1, None):
            overrides = dict(active_registration_count=count, count_available=count is not None,
                             demand_basis="unknown" if count is None else "canonical_active_registrations")
            original = payload(**fields, **overrides)
            self.assertEqual(subject.validate_payload(original, now=NOW), original)
        for change in (
            {"legacy_listing_id": "0"}, {"legacy_listing_id": "１２"},
            {"source_course_number": 12345}, {"owner_directive_date": "2026-02-30"},
            {"owner_directive_date": "2026-09-13"}, {"extra": "unapproved"},
            {"shared_instructor_block": "2026-09-12T16:00:00|lead-a|room-a"},
            {"shared_instructor_block": "2026-09-12T17:00:00Z|lead-a|room-a"},
            {"shared_instructor_block": "2026-09-12T16:00:00Z|lead-a|"},
        ):
            with self.subTest(change=change):
                original = payload(**{**fields, "adopted_listing_lineage": {**candidate, **change}})
                expected = {**original["sessions"][0], "adopted_listing_lineage": None}
                self.assertEqual(subject.validate_payload(original, now=NOW)["sessions"][0], expected)
                self.assertIsNotNone(original["sessions"][0]["adopted_listing_lineage"])
        for change in ({"source": "enrollware"}, {"registration_backend": "manual"},
                       {"session_status": "canceled"}, {"catalog_course_id": "54321"}):
            original = payload(**{**fields, **change})
            self.assertEqual(subject.validate_payload(original, now=NOW)["sessions"][0],
                             {**original["sessions"][0], "adopted_listing_lineage": None})
        duplicate = payload(**fields)
        duplicate["sessions"].append({**duplicate["sessions"][0], "canonical_session_id": "session-2",
            "adopted_listing_lineage": {**candidate,
                "shared_instructor_block": "2026-09-12T16:00:00Z|lead-b|room-b"}})
        result = subject.validate_payload(duplicate, now=NOW)
        self.assertEqual(result["sessions"],
                         [{**row, "adopted_listing_lineage": None} for row in duplicate["sessions"]])
        self.assertEqual(subject.validate_payload(result, now=NOW), result)

    def test_validate_rejects_stale_payload(self):
        stale = payload()
        stale["generated_at"] = "2026-09-11T22:00:00Z"
        with self.assertRaisesRegex(ValueError, "freshness window"):
            subject.validate_payload(stale, now=NOW)

    def test_validate_rejects_pii_like_fields(self):
        with self.assertRaisesRegex(ValueError, "PII-like field"):
            subject.validate_payload(payload(email="student@example.com"), now=NOW)

    def test_fresh_response_does_not_extend_external_roster_watermark(self):
        original = payload(freshness_minutes=60, source_observed_at="2026-09-11T21:59:00Z")
        row = subject.validate_payload(original, now=NOW)["sessions"][0]
        self.assertIsNone(row["active_registration_count"])
        self.assertFalse(row["count_available"])
        self.assertEqual(row["demand_status"], "stale_reconciliation")
        self.assertEqual(original["sessions"][0]["active_registration_count"], 2)

    def test_expired_external_watermark_cannot_retain_anchor_gravity(self):
        original = payload(
            freshness_minutes=60, source_observed_at="2026-09-11T21:59:00Z",
            registration_backend="enrollware", operational_commitment_state="attested_active",
            operational_has_active_seat=True, canonical_recorded_registration_count=2,
        )
        row = subject.validate_payload(original, now=NOW)["sessions"][0]
        self.assertEqual(row["operational_commitment_state"], "unverified_external_hard_only")
        self.assertFalse(row["operational_has_active_seat"])
        self.assertEqual(row["canonical_recorded_registration_count"], 2)
        self.assertIsNone(row["active_registration_count"])
        self.assertEqual(original["sessions"][0]["operational_commitment_state"], "attested_active")

    def test_expired_external_watermark_does_not_erase_native_commitment(self):
        original = payload(
            freshness_minutes=60, source_observed_at="2026-09-11T21:59:00Z",
            registration_backend="landerware", operational_commitment_state="attested_active",
            operational_has_active_seat=True, canonical_recorded_registration_count=2,
        )
        row = subject.validate_payload(original, now=NOW)["sessions"][0]
        self.assertEqual(row["operational_commitment_state"], "attested_active")
        self.assertTrue(row["operational_has_active_seat"])
        self.assertEqual(row["canonical_recorded_registration_count"], 2)
        self.assertIsNone(row["active_registration_count"])

    def test_already_unknown_external_count_cannot_attest_current_seat(self):
        for state in ("attested_active", "stale_external_hard_only"):
            with self.subTest(state=state):
                original = payload(
                    active_registration_count=None, count_available=False,
                    demand_basis="unknown", demand_status="stale_reconciliation",
                    registration_backend="enrollware", operational_commitment_state=state,
                    operational_has_active_seat=True, canonical_recorded_registration_count=2,
                    consumption_end_at="2026-09-12T01:00:00Z",
                )
                validated = subject.validate_payload(original, now=NOW)
                row = validated["sessions"][0]
                expected = "unverified_external_hard_only" if state == "attested_active" else state
                self.assertEqual(row["operational_commitment_state"], expected)
                self.assertFalse(row["operational_has_active_seat"])
                self.assertEqual(row["canonical_recorded_registration_count"], 2)
                self.assertEqual(row["consumption_end_at"], "2026-09-12T01:00:00Z")
                self.assertEqual(subject.validate_payload(validated, now=NOW), validated)
                self.assertTrue(original["sessions"][0]["operational_has_active_seat"])

    def test_already_unknown_external_count_preserves_native_lifecycle(self):
        original = payload(
            active_registration_count=None, count_available=False,
            demand_basis="unknown", demand_status="stale_reconciliation",
            registration_backend="landerware", operational_commitment_state="attested_active",
            operational_has_active_seat=True, canonical_recorded_registration_count=1,
        )
        self.assertEqual(subject.validate_payload(original, now=NOW), original)

    def test_zero_or_unknown_non_native_count_never_acquires_engine_gravity(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit
        from scripts.layered_selector_adapter import build_shadow

        root = Path(__file__).resolve().parents[1]
        policy = json.loads((root / "data/config/layered_scheduling_policy.json").read_text())
        resources = json.loads((root / "data/config/location_resource_map.json").read_text())
        course = {"course_id": "210549", "course_family": "BLS", "kind": "skills"}
        catalog = {"210549": course}
        owner = {"display_name": "Brian Ennis", "person_id": policy["brian_person_id"],
                 "external_ids": {"instructor_id": "42"}}
        window = {"instructor_name": "Brian Ennis", "person_id": policy["brian_person_id"],
                  "location_name": ":: Wilmington; Shipyard Blvd"}
        interval = (datetime.fromisoformat("2026-09-12T12:00:00Z"),
                    datetime.fromisoformat("2026-09-12T23:00:00Z"))
        for backend, count, expected in [
            ("enrollware", 0, "hold"), ("unknown-backend", None, "hold"),
            ("manual", None, "hold"), ("landerware", None, "paid"),
            ("manual", 1, "paid"), ("enrollware", 1, "paid"),
        ]:
            with self.subTest(backend=backend, count=count):
                packet = payload(registration_backend=backend,
                    active_registration_count=count, count_available=count is not None,
                    demand_basis="unknown" if count is None else "canonical_active_registrations",
                    operational_commitment_state="attested_active", operational_has_active_seat=True,
                    canonical_recorded_registration_count=1, session_status="scheduled",
                    visibility="private", catalog_course_id="210549",
                    lead_instructor_id="lead", lead_instructor_identity={
                        "status": "verified", "catalog_external_id": "42"},
                    start_at="2026-09-12T16:00:00Z", end_at="2026-09-12T17:00:00Z",
                    consumption_end_at="2026-09-12T17:15:00Z")
                validated = subject.validate_payload(packet, now=NOW)
                self.assertEqual(subject.validate_payload(validated, now=NOW), validated)
                row = validated["sessions"][0]
                projected = bind_commitment({"source_event_id": row["canonical_session_id"],
                    "resource": policy["primary_resource"], "location_resolution": "location_resource_map"},
                    row, [owner], catalog, policy, lambda *_: True)
                self.assertEqual(projected["kind"], expected)
                self.assertFalse(projected["public_direct_booking"])
                report = build_shadow([window], [projected], [course], policy, resources,
                    NOW, lambda _: interval, lambda *_: True, lead_minutes=0,
                    verified_demand_only=True)
                source = next(s for s in report["normalized_occupancy"]
                              if s["id"] == row["canonical_session_id"])
                self.assertEqual(source["kind"], expected)
                audit = hard_block_audit([row], [projected], [report])
                self.assertTrue(audit["audit_complete"])
                self.assertEqual(audit["positive_hard_rows"], 1)

    def test_current_external_roster_and_native_counts_remain_known(self):
        for fields in ({"freshness_minutes":60,"source_observed_at":"2026-09-11T22:01:00Z"},
                       {"freshness_minutes":None,"source_observed_at":None}):
            self.assertEqual(subject.validate_payload(payload(**fields), now=NOW)["sessions"][0]["active_registration_count"],2)

    def test_missing_external_source_watermark_stays_unknown(self):
        row=subject.validate_payload(payload(freshness_minutes=60),now=NOW)["sessions"][0]
        self.assertIsNone(row["active_registration_count"])
        self.assertEqual(row["demand_basis"],"unknown")

    def test_stable_hash_ignores_generated_at(self):
        first = payload()
        second = payload()
        second["generated_at"] = "2026-09-11T23:00:00Z"
        self.assertEqual(subject.stable_hash(first), subject.stable_hash(second))

    def test_run_atomically_publishes_valid_snapshot_and_status(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "runtime" / "demand.json"
            status = Path(directory) / "debug" / "status.json"
            with (
                patch.object(subject, "OUTPUT", output),
                patch.object(subject, "STATUS_OUTPUT", status),
                patch.object(subject, "fetch", return_value=payload()),
                patch.dict(subject.os.environ, {"HOT_SYNC_ADMIN_KEY": "test-key"}, clear=True),
            ):
                self.assertEqual(subject.run(now=NOW), 0)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["sessions"][0]["canonical_session_id"], "session-1")
            self.assertTrue(json.loads(status.read_text(encoding="utf-8"))["success"])

    def test_run_preserves_last_good_snapshot_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "runtime" / "demand.json"
            status = Path(directory) / "debug" / "status.json"
            output.parent.mkdir(parents=True)
            output.write_text('{"last":"good"}\n', encoding="utf-8")
            with (
                patch.object(subject, "OUTPUT", output),
                patch.object(subject, "STATUS_OUTPUT", status),
                patch.dict(subject.os.environ, {}, clear=True),
            ):
                self.assertEqual(subject.run(now=NOW), 1)
            self.assertEqual(output.read_text(encoding="utf-8"), '{"last":"good"}\n')
            result = json.loads(status.read_text(encoding="utf-8"))
            self.assertFalse(result["success"])
            self.assertTrue(result["snapshot_preserved"])

    def test_anchor_consumer_rejects_stale_runtime_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            demand_path = Path(directory) / "demand.json"
            stale = payload()
            stale["generated_at"] = "2020-01-01T00:00:00Z"
            demand_path.write_text(json.dumps(stale), encoding="utf-8")
            with patch.object(apply_anchor_policy, "CANONICAL_DEMAND_PATH", demand_path):
                with self.assertRaisesRegex(ValueError, "freshness window"):
                    apply_anchor_policy.sessions_with_canonical_demand([])


if __name__ == "__main__":
    unittest.main()
