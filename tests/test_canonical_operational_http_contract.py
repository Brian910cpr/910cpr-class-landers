import unittest
from pathlib import Path


class CanonicalOperationalHttpContractTests(unittest.TestCase):
    def test_http_projection_joint_contract_audits_all_relationships_without_legacy_count(self):
        import json
        import subprocess
        from datetime import date
        from scripts.fetch_canonical_scheduling_demand import validate_payload, validate_scan_coverage
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit

        root = Path(__file__).resolve().parents[1]
        common = dict(status="scheduled", registration_backend="landerware",
                      external_class_id="999999", visibility="private",
                      start_at="2030-09-14T15:15:00Z", end_at="2030-09-14T17:15:00Z",
                      consumption_end_at="2030-09-14T17:45:00Z",
                      courses={"enrollware_course_id": 359474},
                      lead_instructor_id="worker-people-fk",
                      people={"id": "worker-people-fk", "enrollware_instructor_id": "42", "active": True})
        provenance = ["manual", "owner_requested_reschedule", "gmail_confirmed_reschedule",
                      "owner_voice_fragment", "enrollware_email_confirmation", "landerware_native_checkout"]
        fixtures = [dict(common, id=str(i), registrations=[{"status": "registered", "registration_source": s}])
                    for i, s in enumerate(provenance)]
        # A backend label alone never establishes current demand gravity.
        fixtures[0].update(source="landerware_public_offer", registrations=[{"status": "registered", "registration_source": "landerware_native_checkout"}])
        fixtures[1].update(source="manual", external_class_id=None, lead_instructor_id=None, people=None)
        fixtures[2].update(source="landerware_public_offer", registrations=[{"status": "registered", "registration_source": "landerware_native_checkout"}], people={"id": "wrong", "enrollware_instructor_id": "42", "active": True})
        fixtures[3].update(registration_backend="enrollware")
        fixtures[4].update(registrations=[{"status": "active", "canceled_at": "2030-09-01T10:00:00Z"}])
        fixtures[5].update(source="landerware_public_offer", courses={"enrollware_course_id": 209806}, external_course_id="359474")
        fixtures.append(dict(common, id="6", source="manual", registrations=[{"status": "registered", "registration_source": "manual"}]))
        fixtures.append(dict(common, id="7", source="manual", external_class_id=None, registrations=[{"status": "payment_pending"}]))
        data = json.loads(subprocess.check_output(["node", "tests/helpers/canonical_demand_endpoint.cjs"],
                         cwd=root, input=json.dumps(fixtures), text=True))
        data = validate_payload(data)
        validate_scan_coverage(data, (date(2030, 9, 1), date(2030, 10, 1)))
        rows = sorted(data["sessions"], key=lambda row: int(row["canonical_session_id"]))
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(not rows[i]["count_available"] for i in (0, 2, 3, 4, 5, 6)))
        self.assertEqual(rows[6]["operational_commitment_state"], "unverified_external_hard_only")
        self.assertEqual(rows[7]["pending_payment_registration_count"], 1)
        self.assertTrue(all(row["visibility"] == "private" and "registrations" not in row for row in rows))
        people = [{"display_name": "Exact Lead", "external_ids": {"instructor_id": "42"}},
                  {"display_name": "Owner", "person_id": "configured-owner"}]
        catalog = {"359474": {"family": "BLS"}, "209806": {"family": "BLS"}}
        props = [bind_commitment({"source_event_id": r["canonical_session_id"]}, r, people, catalog,
                                 {"brian_person_id": "configured-owner"}, lambda p, c: True)
                 for r in rows]
        self.assertEqual([p["kind"] for p in props], ["paid", "paid", "hold", "hold", "hold", "hold", "hold", "hold"])
        self.assertEqual(props[1]["instructor_binding"], "qualified_owner_default")
        self.assertEqual(props[2]["instructor_binding"], "unresolved_lead")
        self.assertEqual(props[5]["gravity_disposition"], "unresolved_course")
        self.assertTrue(all(not p["public_direct_booking"] for p in props))
        partial = hard_block_audit(rows, props, [])
        self.assertFalse(partial["audit_complete"])
        self.assertEqual(partial["positive_source_rows"], 6)
        self.assertEqual(partial["occupied_without_evaluated_window"], 6)
        self.assertEqual(partial["gravity_dispositions"], {
            "candidate_not_evaluated": 2, "unresolved_lead": 1,
            "unverified_external_hard_only": 2, "unresolved_course": 1})
        complete = hard_block_audit(rows, props, [{"normalized_occupancy": [
            {"id": p["source_event_id"], "start": p["start"], "end": p["end"],
             "kind": p["kind"], "course": p["course_id"]} for p in props if p["source_event_id"] != "4"
        ]}])
        self.assertTrue(complete["audit_complete"])
        self.assertEqual(complete["pending_only_source_rows"], 1)
        self.assertEqual(complete["pending_only_seen_in_evaluated_windows"], 1)
        self.assertEqual(complete["positive_gravity_seen_in_evaluated_windows"], 2)
        for field, value, error in [
            ("operational_commitment_state", None, "endpoint contract"),
            ("consumption_end_at", "bad", "invalid consumption bounds"),
            ("canonical_session_id", None, "missing canonical identity"),
        ]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, error):
                hard_block_audit([dict(rows[0], **{field: value}), *rows[1:]], props, [])

    def test_approved_historical_course_keys_need_exact_target_and_never_infer_route(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit

        root = Path(__file__).resolve().parents[1]
        import json
        catalog = {row["course_id"]: row for row in json.loads(
            (root / "data/config/course_catalog.json").read_text(encoding="utf-8"))["courses"]}
        owner = {"person_id": "owner-from-policy", "display_name": "Owner"}
        base = {"session_status": "scheduled", "operational_commitment_state": "attested_active",
                "canonical_recorded_registration_count": 1, "visibility": "private",
                "start_at": "2030-09-14T15:15:00Z", "end_at": "2030-09-14T17:15:00Z",
                "consumption_end_at": "2030-09-14T17:45:00Z", "catalog_course_id": None,
                "external_course_id": None, "lead_instructor_id": None,
                "lead_instructor_identity": {"status": "unassigned", "catalog_external_id": None}}
        raw = [
            dict(base, canonical_session_id="family", course_key="hist-course:7107a1c4f42ee0b1"),
            dict(base, canonical_session_id="initial", course_key="hist-course:ece0e61a2f5e2edc"),
            dict(base, canonical_session_id="conflict", course_key="hist-course:7107a1c4f42ee0b1",
                 external_course_id="209806"),
            dict(base, canonical_session_id="similar-name", course_key="hist-course:unapproved",
                 course_name="AHA Family & Friends CPR"),
        ]
        projected = [bind_commitment({"source_event_id": row["canonical_session_id"]}, row, [owner],
                                     catalog, {"brian_person_id": owner["person_id"]}, lambda *_: True)
                     for row in raw]
        self.assertEqual([p["course_id"] for p in projected], ["252737", "209806", None, None])
        self.assertEqual([p["course_binding"] for p in projected], ["verified_historical_course_key",
                         "verified_historical_course_key", "historical_key_conflict", "unresolved_course"])
        self.assertTrue(all(not p["public_direct_booking"] for p in projected))
        evaluated = [{"id": p["source_event_id"], "start": p["start"], "end": p["end"],
                      "kind": p["kind"], "course": p["course_id"] if p["course_id"] == "209806" else None}
                     for p in projected]
        audit = hard_block_audit(raw, projected, [{"normalized_occupancy": evaluated}], {"209806"})
        self.assertEqual(audit["positive_source_rows"], 4)
        self.assertEqual(audit["gravity_dispositions"], {"gravity_observed": 1,
                         "outside_evaluated_course_scope": 1, "unresolved_course": 2})
        self.assertTrue(audit["audit_complete"])
        corrupted = dict(catalog, **{"252737": dict(catalog["252737"], course_key="different")})
        self.assertIsNone(bind_commitment({}, raw[0], [owner], corrupted)["course_id"])

    def test_exact_acls_renewal_key_preserves_occupancy_without_admitting_route(self):
        import json
        from scripts.canonical_operational_probe import bind_commitment
        root = Path(__file__).resolve().parents[1]
        catalog = {str(row["course_id"]): row for row in json.loads(
            (root / "data/config/course_catalog.json").read_text(encoding="utf-8"))["courses"]}
        instructor = {"person_id": "synthetic", "display_name": "Synthetic",
                      "external_ids": {"instructor_id": "42"}}
        base = {"course_key": "aha-acls-provider-renewal", "session_status": "scheduled",
                "operational_commitment_state": "attested_active", "visibility": "private",
                "start_at": "2030-09-14T15:00:00Z", "end_at": "2030-09-14T19:00:00Z",
                "consumption_end_at": "2030-09-14T19:30:00Z",
                "catalog_course_id": None, "external_course_id": None,
                "lead_instructor_id": "synthetic", "lead_instructor_identity":
                    {"status": "verified", "catalog_external_id": "42"}}
        corrupt = dict(catalog, **{"209818": dict(catalog["209818"], course_key="wrong")})
        for changes, current, expected in [
            ({}, catalog, "209818"),
            ({"catalog_course_id": "209818", "external_course_id": "209818"}, catalog, "209818"),
            ({"catalog_course_id": "209806"}, catalog, None),
            ({"external_course_id": "209806"}, catalog, None),
            ({"external_course_id": "unknown"}, catalog, None),
            ({}, corrupt, None),
            ({"course_key": "similar-title-only"}, catalog, None),
        ]:
            with self.subTest(changes=changes, expected=expected):
                result = bind_commitment({}, dict(base, **changes), [instructor], current)
                self.assertEqual(expected, result["course_id"])
                self.assertEqual("paid" if expected else "hold", result["kind"])
                self.assertEqual("2030-09-14T19:30:00+00:00", result["end"].isoformat())
                self.assertFalse(result["public_direct_booking"])

    def test_intake_label_uses_joined_shipyard_venue_with_no_room_or_route_claim(self):
        import json
        import subprocess
        from scripts.canonical_operational_probe import bind_commitment
        from scripts.generate_dynamic_offers import normalize_location_resource

        root = Path(__file__).resolve().parents[1]
        original = "910CPR,4018 Shipyard Blvd,Room B,Wilmington,NC28403"
        joined = "910CPR Office - Shipyard Blvd"
        source = {"id": "case", "status": "scheduled", "location_id": "known-fk",
                  "source_location_label": original, "locations": {"name": joined},
                  "registration_backend": "landerware", "registrations": []}
        data = json.loads(subprocess.check_output(["node", "tests/helpers/canonical_demand_endpoint.cjs"],
                         cwd=root, input=json.dumps([source]), text=True))
        row = data["sessions"][0]
        self.assertEqual(row["location_name"], original)
        self.assertEqual(row["canonical_location_name"], joined)
        location_map = json.loads((root / "data/config/location_resource_map.json").read_text())
        self.assertFalse(normalize_location_resource(original, original, location_map)[2])
        result = bind_commitment({"location": original}, row, [], {})
        self.assertTrue(normalize_location_resource(result["location"], result["location"], location_map)[2])
        self.assertNotIn("resource", result)
        self.assertFalse(result["public_direct_booking"])
        for change in [{"canonical_location_name": "Other venue"}, {"location_id": None},
                       {"location_name": "A different address"}]:
            amended = dict(row, **change)
            self.assertEqual(bind_commitment({"location": amended["location_name"]},
                             amended, [], {})["location"], amended["location_name"])

    def test_exact_joined_shipyard_intake_variants_keep_occupancy_private(self):
        import json
        from scripts.canonical_operational_probe import bind_commitment
        from scripts.generate_dynamic_offers import normalize_location_resource

        root = Path(__file__).resolve().parents[1]
        location_map = json.loads((root / "data/config/location_resource_map.json").read_text())
        joined = "910CPR Office - Shipyard Blvd"
        for label in (
            "4018 Shipyard Blvd, Wilmington",
            "4018 Shipyard Blvd, Room B, Wilmington, NC",
            "910CPR Office - Shipyard Blvd, 4018 Shipyard Blvd Room B, Wilmington, NC",
        ):
            with self.subTest(label=label):
                raw = dict(location_id="known-fk", canonical_location_name=joined,
                           location_name=label)
                self.assertFalse(normalize_location_resource(label, label, location_map)[2])
                result = bind_commitment({"location": label}, raw, [], {})
                self.assertEqual(result["location"], joined)
                self.assertTrue(normalize_location_resource(joined, joined, location_map)[2])
                self.assertNotIn("resource", result)
                self.assertFalse(result["public_direct_booking"])
                self.assertEqual(result["kind"], "hold")
                # Preserve the old-alias comparison and reject absent or conflicting joins.
                self.assertEqual(bind_commitment({"location": label}, raw, [], {},
                    {"probe_original_shipyard_alias_only": True})["location"], label)
                for change in ({"location_id": None}, {"canonical_location_name": "Other venue"},
                               {"location_name": label + " offsite"}):
                    amended = dict(raw, **change)
                    self.assertEqual(bind_commitment({"location": amended["location_name"]},
                        amended, [], {})["location"], amended["location_name"])

    def test_contradictory_consumption_bounds_keep_full_instruction_and_no_gravity(self):
        from scripts.canonical_operational_probe import bind_commitment, hard_block_audit
        base = dict(canonical_session_id="occupied", session_status="scheduled",
                    operational_commitment_state="attested_active",
                    canonical_recorded_registration_count=1,
                    start_at="2030-09-14T15:00:00Z", end_at="2030-09-14T17:00:00Z",
                    consumption_start_at="2030-09-14T15:30:00Z",
                    consumption_end_at="2030-09-14T16:30:00Z",
                    catalog_course_id="359474", lead_instructor_id="lead",
                    lead_instructor_identity={"status": "verified", "catalog_external_id": "42"})
        people = [{"display_name": "Lead", "external_ids": {"instructor_id": "42"}}]
        catalog = {"359474": {"family": "BLS"}}
        for changes, expected_start, expected_end, kind in [
            ({}, 15, 17, "hold"),
            ({"consumption_start_at": "2030-09-14T14:00:00Z"}, 14, 17, "hold"),
            ({"consumption_end_at": "2030-09-14T18:00:00Z"}, 15, 18, "hold"),
            ({"consumption_start_at": None, "consumption_end_at": None}, 15, 17, "paid"),
            ({"consumption_start_at": "2030-09-14T14:00:00Z",
              "consumption_end_at": "2030-09-14T18:00:00Z"}, 14, 18, "paid"),
        ]:
            with self.subTest(changes=changes):
                row = dict(base, **changes)
                prop = bind_commitment({"source_event_id": "occupied"}, row, people, catalog)
                self.assertEqual((prop["start"].hour, prop["end"].hour), (expected_start, expected_end))
                self.assertEqual(prop["kind"], kind)
                self.assertEqual(prop["instruction_start"].hour, 15)
                self.assertFalse(prop["public_direct_booking"])
                if kind == "hold":
                    self.assertEqual(prop["gravity_disposition"], "contradictory_consumption_bounds")
                report = {"normalized_occupancy": [{"id": "occupied", "start": prop["start"],
                          "end": prop["end"], "kind": prop["kind"], "course": prop["course_id"]}]}
                self.assertTrue(hard_block_audit([row], [prop], [report])["audit_complete"])

    def test_missing_instruction_interval_retains_hard_occupancy(self):
        from scripts.canonical_operational_probe import bind_commitment
        raw = dict(operational_commitment_state="attested_active",
                   start_at=None, end_at="2030-09-14T17:00:00Z",
                   consumption_start_at="2030-09-14T14:00:00Z",
                   consumption_end_at="2030-09-14T18:00:00Z",
                   catalog_course_id="359474", lead_instructor_id="lead",
                   lead_instructor_identity={"status": "verified", "catalog_external_id": "42"})
        people = [{"display_name": "Lead", "external_ids": {"instructor_id": "42"}}]
        row = bind_commitment({}, raw, people, {"359474": {"family": "BLS"}})
        self.assertEqual((row["start"].hour, row["end"].hour), (14, 18))
        self.assertIsNone(row["instruction_start"])
        self.assertEqual(row["kind"], "hold")
        self.assertEqual(row["gravity_disposition"], "unresolved_instruction_interval")
        self.assertFalse(row["public_direct_booking"])
