from __future__ import annotations

import json
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from scripts import build_bls_block_schedule_pilot
from scripts import build_deployed_selector_pages
from scripts import block_start_time_selector

ROOT = Path(__file__).resolve().parents[1]
PILOT_REPORT_PATH = ROOT / "data" / "audit" / "bls_block_schedule_pilot.json"


def artifact_offers(artifact):
    out = []
    for day in artifact.get("dates", []):
        for slot in day.get("startTimes", []):
            out.extend(slot.get("courses", []))
    return out


class BlockStartTimeSelectorTests(unittest.TestCase):
    def test_builder_projects_same_canonical_packet_in_both_modes(self):
        class StopAfterProjection(Exception):
            pass

        for rehearsal, replay in ((False, False), (True, False), (False, True)):
            with self.subTest(rehearsal=rehearsal, replay=replay):
                canonical = {"sessions": [{"canonical_session_id": "synthetic"}],
                             "non_session_sources": []}
                source_rows = [{"session_id": "synthetic-source"}]
                schedule = {"sessions": source_rows}
                def read_input(path):
                    return schedule if path == block_start_time_selector.SCHEDULE_FUTURE_PATH else {}
                with patch.object(block_start_time_selector, "require_current_live_availability_snapshot", return_value={}), \
                     patch.object(block_start_time_selector, "read_required_json", side_effect=read_input), \
                     patch.object(block_start_time_selector, "load_publication_demand", return_value=canonical) as load, \
                     patch.object(block_start_time_selector, "apply_demand_projection", return_value=([], [])) as project, \
                     patch.object(block_start_time_selector, "course_rules_by_id", side_effect=StopAfterProjection):
                    with self.assertRaises(StopAfterProjection):
                        block_start_time_selector.build_block_schedule_page(
                            {"page_key": "bls", "allowed_course_ids": ["359474"]},
                            canonical_operational_probe=rehearsal,
                            protected_operational_replay=replay,
                            seated_route_verified=(lambda *_: False) if replay else None)
                load.assert_called_once()
                project.assert_called_once()
                self.assertIs(project.call_args.args[0], source_rows)
                self.assertIs(project.call_args.args[1], canonical)

    def test_protected_operational_replay_requires_explicit_isolated_verifier(self):
        config = {"page_key": "bls", "allowed_course_ids": ["359474"]}
        verifier = lambda *_: False
        invalid_modes = (
            {"protected_operational_replay": True},
            {"seated_route_verified": verifier},
            {"protected_operational_replay": True, "seated_route_verified": "not callable"},
            {"protected_operational_replay": True, "canonical_operational_probe": True,
             "seated_route_verified": verifier},
            {"protected_operational_replay": True, "operational_route_shadow": True,
             "seated_route_verified": verifier},
            {"protected_operational_replay": True, "transition_witness": {},
             "seated_route_verified": verifier},
        )
        with patch.object(block_start_time_selector, "require_current_live_availability_snapshot") as snapshot:
            for kwargs in invalid_modes:
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(block_start_time_selector.BlockSelectorInputError):
                        block_start_time_selector.build_block_schedule_page(config, **kwargs)
            snapshot.assert_not_called()

    def test_protected_final_guard_rejects_missing_or_changed_canonical_generation(self):
        original = {"sessions": [{"canonical_session_id": "synthetic", "active_registration_count": 1}],
                    "non_session_sources": []}
        changed = {"sessions": [{"canonical_session_id": "synthetic", "active_registration_count": 2}],
                   "non_session_sources": []}
        fingerprint = block_start_time_selector.canonical_packet_fingerprint(original)
        payload = {"protectedOperationalReplayOnly": True,
                   "protectedCanonicalPacketFingerprint": fingerprint,
                   "offers": [{"offerType": "seated_class", "date": "2026-07-04"},
                              {"offerType": "appointment", "date": "2026-07-04"}]}
        with patch.object(block_start_time_selector, "current_public_live_block_index") as live:
            with patch.object(block_start_time_selector, "load_publication_demand", return_value=changed):
                with self.assertRaisesRegex(block_start_time_selector.BlockSelectorInputError,
                                            "canonical generation changed or missing"):
                    block_start_time_selector.apply_final_live_availability_guard(payload)
            with self.assertRaisesRegex(block_start_time_selector.BlockSelectorInputError,
                                        "canonical generation changed or missing"):
                block_start_time_selector.apply_final_live_availability_guard(
                    {"protectedOperationalReplayOnly": True, "offers": payload["offers"]})
            live.assert_not_called()
        # Integrity control only: the actual publisher/verifier must independently
        # prove route admission. A matching source hash alone is not sufficient.
        seated = {"offerType": "seated_class", "date": "2026-07-04",
                  "registrationUrl": "https://example.invalid/verified-fixture"}
        admitted = dict(payload, offers=[seated], dates=[])
        admitted["protectedPublishedOfferFingerprint"] = (
            block_start_time_selector.protected_replay_offer_fingerprint(admitted))
        with patch.object(block_start_time_selector, "load_publication_demand",
                          return_value=dict(reversed(list(original.items())))), \
             patch.object(block_start_time_selector, "current_public_live_block_index", return_value={}) as live:
            for altered in (
                dict(admitted, protectedPublishedOfferFingerprint=None),
                dict(admitted, offers=[dict(seated, registrationUrl="https://example.invalid/other")]),
                dict(admitted, offers=[seated, dict(seated, date="2026-07-05")]),
                dict(admitted, dates=[{"date": "2026-07-05"}]),
            ):
                with self.assertRaisesRegex(block_start_time_selector.BlockSelectorInputError,
                                            "publisher output changed or missing"):
                    block_start_time_selector.apply_final_live_availability_guard(altered)
            live.assert_not_called()
            guarded = block_start_time_selector.apply_final_live_availability_guard(admitted)
            self.assertEqual([seated], guarded["offers"])
            # Ordinary seated listings retain the existing legacy guard behavior.
            ordinary = block_start_time_selector.apply_final_live_availability_guard({"offers": [seated]})
            self.assertEqual([seated], ordinary["offers"])

    def test_protected_replay_writer_refuses_before_any_io(self):
        from tempfile import TemporaryDirectory

        payload = {"protectedOperationalReplayOnly": True}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "output"
            with patch.object(build_bls_block_schedule_pilot, "apply_final_live_availability_guard") as guard, \
                 patch.object(build_bls_block_schedule_pilot, "selector_availability_path") as availability:
                with self.assertRaisesRegex(block_start_time_selector.BlockSelectorInputError,
                                            "Protected operational replay cannot be written"):
                    build_bls_block_schedule_pilot.write_page_outputs(
                        payload, target / "report.json", target / "report.md", target / "index.html")
            guard.assert_not_called()
            availability.assert_not_called()
            self.assertEqual(list(root.iterdir()), [])

    def test_existing_inventory_unknown_enrollment_is_visible_across_families(self):
        fixtures = [
            ("13850189", "359474", "BLS", "2026-08-10T13:00:00-04:00", "AHA BLS Provider Renewal"),
            ("13895945", "359474", "BLS", "2026-08-10T15:00:00-04:00", "AHA BLS Provider Renewal"),
            ("13889121", "209806", "BLS", "2026-08-11T08:00:00-04:00", "AHA BLS Provider Initial"),
            ("13865036", "359474", "BLS", "2026-08-11T19:00:00-04:00", "AHA BLS Provider Renewal"),
            ("acls-existing", "241108", "ACLS", "2026-08-12T14:00:00-04:00", "AHA ACLS Provider Initial"),
            ("arc-existing", "248288", "ARC", "2026-08-13T09:00:00-04:00", "ARC BLS"),
        ]
        schedule = {"sessions": [{
            "session_id": session_id,
            "course_id": course_id,
            "course_name": title,
            "mapped_family": family,
            "start_at": start,
            "end_at": (datetime.fromisoformat(start) + timedelta(hours=2)).isoformat(),
            "location_name": ":: Wilmington; Shipyard Blvd - B",
            "lead_instructor_name": "Brian Ennis",
            "registration_url": f"https://coastalcprtraining.enrollware.com/enroll?id={session_id}",
            "registration_status": "open",
            "public_direct_booking": True,
            "registered_count": None,
            "enrolled_count": None,
            "available_seats": None,
            "is_full": None,
        } for session_id, course_id, family, start, title in fixtures]}
        courses = [{"course_id": course_id, "course_family": family} for _, course_id, family, _, _ in fixtures]
        rules = {course_id: {"duration_minutes": 120, "scheduler_consumption_minutes": 120} for _, course_id, _, _, _ in fixtures}

        offers = block_start_time_selector.seated_class_selector_offers(
            schedule_future_payload=schedule,
            selected_courses=courses,
            selected_course_ids={item[1] for item in fixtures},
            course_rules=rules,
            minimum_enrollment=99,
        )

        self.assertEqual([item[0] for item in fixtures], [offer["sourceAvailabilityBlock"]["sessionId"] for offer in offers])
        self.assertTrue(all(offer["offerType"] == "seated_class" for offer in offers))

        # Explicit nonpublic visibility must narrow the actual selector, not
        # just the predicate. Missing legacy visibility remains compatible.
        for visibility in ("private", "unlisted", "internal", "unknown"):
            with self.subTest(visibility=visibility):
                restricted = {"sessions": [
                    dict(row, visibility=visibility) if i == 0 else row
                    for i, row in enumerate(schedule["sessions"])
                ]}
                narrowed = block_start_time_selector.seated_class_selector_offers(
                    schedule_future_payload=restricted,
                    selected_courses=courses,
                    selected_course_ids={item[1] for item in fixtures},
                    course_rules=rules,
                    minimum_enrollment=99,
                )
                self.assertEqual(offers[1:], narrowed)

    def test_existing_inventory_still_honors_explicit_hard_registration_blocks(self):
        base = {"public_direct_booking": True, "registration_status": "open", "session_status": "active", "is_full": None}
        self.assertTrue(block_start_time_selector.public_direct_bookable_session(base))
        self.assertFalse(block_start_time_selector.public_direct_bookable_session({**base, "registration_status": "full"}))
        self.assertFalse(block_start_time_selector.public_direct_bookable_session({**base, "is_full": True}))
        self.assertFalse(block_start_time_selector.public_direct_bookable_session({**base, "session_status": "cancelled"}))
        self.assertFalse(block_start_time_selector.public_direct_bookable_session({**base, "public_direct_booking": False}))
        self.assertTrue(block_start_time_selector.public_direct_bookable_session({**base, "visibility": " Public "}))
        for visibility in ("private", " UNLISTED ", "internal", "unknown"):
            with self.subTest(visibility=visibility):
                self.assertFalse(block_start_time_selector.public_direct_bookable_session({**base, "visibility": visibility}))

    def test_production_selector_has_no_fit_only_debug_bypass(self):
        self.assertFalse(hasattr(block_start_time_selector, "PUBLIC_OFFER_FIT_ONLY_DEBUG"))
        self.assertEqual(
            "INSUFFICIENT_CONTIGUOUS_TIME",
            block_start_time_selector.diagnostic_rejection_reason(["INSUFFICIENT_CONTIGUOUS_TIME"]),
        )
        self.assertEqual(
            "OUTSIDE_ALLOWED_OPERATING_HOURS",
            block_start_time_selector.diagnostic_rejection_reason(["outside_public_dynamic_hours"]),
        )

    def test_live_enrollware_calendar_suppresses_disappeared_appointment_offer(self):
        payload = {
            "offers": [
                {
                    "date": "2026-07-19",
                    "displayDate": "Sunday, July 19, 2026",
                    "startTime": "08:00",
                    "displayStartTime": "8:00 AM",
                    "courseId": "210549",
                    "courseName": "AHA HeartCode BLS",
                    "appointmentDayId": 260698,
                    "matchedContainerId": "shipyard_brian_continuous_20260621_20270430",
                    "appointmentUrl": "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=260698&startTime=8%3A00%20AM&courseId=210549",
                    "offerType": "appointment",
                }
            ],
            "dates": [],
            "counts": {},
        }

        guarded = block_start_time_selector.apply_final_enrollware_appointment_guard(
            payload,
            fetch_urls=lambda **_kwargs: set(),
        )

        self.assertEqual([], guarded["offers"])
        self.assertEqual(1, guarded["counts"]["suppressedByEnrollwareAppointmentCalendarCount"])
        self.assertEqual(
            "not_advertised_by_live_enrollware_appointment_calendar",
            guarded["enrollwareAppointmentGuard"]["suppressedOffers"][0]["reason"],
        )

    def test_live_enrollware_calendar_retains_advertised_appointment_offer(self):
        url = "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=260698&startTime=8%3A00%20AM&courseId=210549"
        payload = {
            "offers": [
                {
                    "date": "2026-07-19",
                    "displayDate": "Sunday, July 19, 2026",
                    "startTime": "08:00",
                    "displayStartTime": "8:00 AM",
                    "courseId": "210549",
                    "courseName": "AHA HeartCode BLS",
                    "appointmentDayId": 260698,
                    "matchedContainerId": "shipyard_brian_continuous_20260621_20270430",
                    "appointmentUrl": url,
                    "offerType": "appointment",
                }
            ],
            "dates": [],
            "counts": {},
        }

        guarded = block_start_time_selector.apply_final_enrollware_appointment_guard(
            payload,
            fetch_urls=lambda **_kwargs: {url},
        )

        self.assertEqual(1, len(guarded["offers"]))
        self.assertEqual(0, guarded["counts"]["suppressedByEnrollwareAppointmentCalendarCount"])

    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(PILOT_REPORT_PATH.read_text(encoding="utf-8"))

    def test_enrolled_bls_session_becomes_same_day_consolidation_anchor(self):
        schedule = {"sessions": [
            {
                "session_id": "51221",
                "course_id": "210549",
                "start_at": "2026-07-18T08:00:00-04:00",
                "lead_instructor_name": "Brian Ennis",
                "location_name": ":: Wilmington; Shipyard Blvd - B",
                "active_registration_count": 1, "demand_basis": "canonical_active_registrations",
            },
            {
                "session_id": "empty-class",
                "course_id": "209806",
                "start_at": "2026-07-18T14:30:00-04:00",
                "lead_instructor_name": "Brian Ennis",
                "location_name": ":: Wilmington; Shipyard Blvd - B",
                "active_registration_count": 0, "demand_basis": "canonical_active_registrations",
            },
        ]}
        anchors = block_start_time_selector.seated_family_anchors(
            schedule_future_payload=schedule,
            selected_course_ids=set(block_start_time_selector.BLS_PILOT_COURSE_IDS),
            minimum_enrollment=1,
            location_resource_map={},
        )

        self.assertEqual(["51221"], [anchor["sessionId"] for anchor in anchors])
        match = block_start_time_selector.matching_same_day_anchor(
            anchors,
            day=datetime(2026, 7, 18).date(),
            instructor="Brian Ennis",
            location=":: Wilmington; Shipyard Blvd - B",
            location_resource_map={},
        )
        self.assertIsNotNone(match)
        self.assertEqual("08:00", match["startTime"])

    def test_bls_uses_global_scheduled_day_consolidation_and_keeps_seated_classes(self):
        config = block_start_time_selector.load_block_schedule_page_configs()["bls"]
        self.assertIs(config["consolidate_after_seated_family_anchor"], False)
        self.assertIs(config["include_seated_classes"], True)
        self.assertEqual(0, config["seated_class_minimum_enrollment"])

    def test_zero_enrollment_scheduled_class_does_not_create_an_anchor(self):
        schedule = {"sessions": [{
            "session_id": "open-zero-seat-class",
            "course_id": "209809",
            "start_at": "2026-08-14T12:00:00-04:00",
            "lead_instructor_name": "Brian Ennis",
            "location_name": ":: Wilmington; Shipyard Blvd - B",
            "registered_count": 0,
            "registration_status": "open",
            "public_direct_booking": True,
        }]}
        anchors = block_start_time_selector.seated_family_anchors(
            schedule_future_payload=schedule,
            selected_course_ids=set(),
            minimum_enrollment=0,
            location_resource_map={},
        )
        self.assertEqual([], anchors)

    def test_paid_heartsaver_seat_suppresses_same_group_but_keeps_other_barnacles_and_class(self):
        schedule = {"sessions": [{
            "session_id": "heartsaver-pediatric-aug-29",
            "course_id": "351632",
            "course_name": "AHA Heartsaver Pediatric First Aid CPR AED",
            "start_at": "2026-08-29T14:00:00-04:00",
            "end_at": "2026-08-29T16:30:00-04:00",
            "lead_instructor_name": "Brian Ennis",
            "location_name": ":: Wilmington; Shipyard Blvd - B",
            "active_registration_count": 1, "demand_basis": "canonical_active_registrations",
            "registration_status": "open",
            "public_direct_booking": True,
            "registration_url": "https://coastalcprtraining.enrollware.com/enroll?id=heartsaver-pediatric-aug-29",
            "mapped_family": "Heartsaver",
        }]}
        anchors = block_start_time_selector.seated_family_anchors(
            schedule_future_payload=schedule,
            selected_course_ids=set(),
            minimum_enrollment=0,
            location_resource_map={},
        )
        dynamic_offers = [{
            "date": day,
            "startTime": start,
            "courseId": course_id,
            "instructor": "Brian Ennis",
            "location": ":: Wilmington; Shipyard Blvd - B",
            "offerType": "appointment",
        } for day, start, course_id in (
            ("2026-08-29", "14:30", "251545"),
            ("2026-08-29", "17:00", "251545"),
            ("2026-08-29", "17:00", "344085"),
            ("2026-08-30", "14:30", "251545"),
        )]
        groups = {
            "351632": "heartsaver:pediatric", "251545": "heartsaver:pediatric",
            "344085": "heartsaver:cpr-aed",
        }
        remaining_dynamic = [
            offer for offer in dynamic_offers
            if not block_start_time_selector.scheduled_day_anchor_for_offer(
                anchors, offer, location_resource_map={}, consolidation_groups=groups
            )
        ]
        seated = block_start_time_selector.seated_class_selector_offers(
            schedule_future_payload=schedule,
            selected_courses=[{"course_id": "351632", "course_family": "Heartsaver"}],
            selected_course_ids={"351632"},
            course_rules={"351632": {"duration_minutes": 150, "scheduler_consumption_minutes": 150}},
        )
        public_offers = remaining_dynamic + seated

        self.assertEqual([("2026-08-29", "17:00", "344085"), ("2026-08-30", "14:30", "251545")], [
            (offer["date"], offer["startTime"], offer["courseId"]) for offer in remaining_dynamic
        ])
        self.assertEqual([("2026-08-29", "17:00", "appointment"), ("2026-08-29", "14:00", "seated_class")], [
            (offer["date"], offer["startTime"], offer["offerType"]) for offer in public_offers
            if offer["date"] == "2026-08-29"
        ])
        self.assertTrue(seated[0]["publicSelectable"])

    def test_confirmed_calendar_training_is_anchor_but_personal_busy_event_is_not(self):
        live_snapshot = {"availability_blocks": [
            {
                "source_event_id": "confirmed-training",
                "start_datetime": "2026-09-19T11:00:00-04:00",
                "availability_status": "blocked",
                "confirmed_training_class": True,
                "confirmed_training_course_id": "351632",
                "instructor_name": "Brian Ennis",
                "location_name": "Little Leaps",
                "availability_location_mode": "instructor_time_only",
            },
            {
                "source_event_id": "personal-busy",
                "start_datetime": "2026-09-20T11:00:00-04:00",
                "availability_status": "blocked",
                "confirmed_training_class": False,
                "instructor_name": "Brian Ennis",
                "location_name": "Personal",
                "availability_location_mode": "instructor_time_only",
            },
        ]}
        anchors = block_start_time_selector.confirmed_calendar_training_anchors(live_snapshot)
        self.assertEqual(["confirmed-training"], [anchor["sessionId"] for anchor in anchors])
        same_day_offer = {
            "date": "2026-09-19", "startTime": "15:00", "courseId": "251545", "instructor": "Brian Ennis",
            "location": ":: Wilmington; Shipyard Blvd - B",
        }
        different_course_offer = {**same_day_offer, "courseId": "344085"}
        personal_day_offer = {**same_day_offer, "date": "2026-09-20"}
        groups = {
            "351632": "heartsaver:pediatric", "251545": "heartsaver:pediatric",
            "344085": "heartsaver:cpr-aed",
        }
        self.assertIsNotNone(block_start_time_selector.scheduled_day_anchor_for_offer(
            anchors, same_day_offer, location_resource_map={}, consolidation_groups=groups
        ))
        self.assertIsNone(block_start_time_selector.scheduled_day_anchor_for_offer(
            anchors, different_course_offer, location_resource_map={}, consolidation_groups=groups
        ))
        self.assertIsNone(block_start_time_selector.scheduled_day_anchor_for_offer(
            anchors, personal_day_offer, location_resource_map={}, consolidation_groups=groups
        ))

        seated = block_start_time_selector.seated_family_anchors(
            schedule_future_payload={"sessions": [{
                "session_id": "seated", "course_id": "351632",
                "start_at": "2026-09-21T14:00:00-04:00", "lead_instructor_name": "Brian Ennis",
                "location_name": ":: Wilmington; Shipyard Blvd - B",
                "active_registration_count": 1, "demand_basis": "canonical_active_registrations",
            }]},
            selected_course_ids=set(), minimum_enrollment=0, location_resource_map={},
        )
        self.assertEqual(["seated"], [anchor["sessionId"] for anchor in seated])

    def test_scheduled_anchor_is_deferred_to_barnacle_policy_not_hard_rejected(self):
        scheduled = {"sessionId": "paid-class", "date": "2026-09-07"}
        self.assertEqual([], block_start_time_selector.anchor_rejection_reasons(
            same_day_anchor=None,
            scheduled_day_anchor=scheduled,
            shared_cooldown_anchor=None,
        ))
        self.assertEqual(
            ["shared_board_course_booked_within_cooldown"],
            block_start_time_selector.anchor_rejection_reasons(
                same_day_anchor=scheduled,
                scheduled_day_anchor=scheduled,
                shared_cooldown_anchor=scheduled,
            ),
        )

    def test_august_29_30_31_real_feeds_keep_only_fitting_cross_group_barnacles(self):
        feed_dir = block_start_time_selector.ROOT / "docs" / "data" / "block-selector-availability"
        schedule = json.loads((block_start_time_selector.SCHEDULE_FUTURE_PATH).read_text(encoding="utf-8"))
        anchors = {
            day: {(str(item.get("course_id")), str(item.get("start_at"))[11:16]) for item in schedule["sessions"] if str(item.get("start_at", "")).startswith(day)}
            for day in ("2026-08-29", "2026-08-30", "2026-08-31")
        }
        self.assertEqual({("209806", "09:30"), ("351632", "11:30")}, anchors["2026-08-29"])
        self.assertEqual({("209806", "14:00")}, anchors["2026-08-30"])
        self.assertEqual({("209811", "13:00"), ("209818", "14:00")}, anchors["2026-08-31"])

        def starts(feed_name, day, course_id):
            payload = json.loads((feed_dir / f"{feed_name}.json").read_text(encoding="utf-8"))
            date_row = next(item for item in payload["dates"] if item["date"] == day)
            return [slot["startTime"] for slot in date_row["startTimes"] if any(course["courseId"] == course_id for course in slot["courses"])]

        self.assertEqual(["11:30"], starts("heartsaver", "2026-08-29", "351632"))
        self.assertEqual([], starts("heartsaver", "2026-08-29", "251545"))
        self.assertEqual(["17:00", "17:30", "18:00", "18:30", "19:00"], starts("heartsaver", "2026-08-29", "344085"))
        self.assertEqual(["14:00"], starts("bls", "2026-08-30", "209806"))
        self.assertTrue(starts("bls", "2026-08-30", "210549"))
        self.assertTrue(starts("heartsaver", "2026-08-31", "351632"))

    def test_shared_board_cooldown_suppresses_booking_day_and_following_six_days(self):
        anchors = [{"date": "2026-07-20", "startTime": "09:00", "sessionId": "arc-booking"}]
        for offset in range(7):
            match = block_start_time_selector.matching_shared_cooldown_anchor(
                anchors,
                day=datetime(2026, 7, 20).date() + timedelta(days=offset),
                cooldown_days=6,
            )
            self.assertEqual("arc-booking", match["sessionId"])
        self.assertIsNone(
            block_start_time_selector.matching_shared_cooldown_anchor(
                anchors,
                day=datetime(2026, 7, 27).date(),
                cooldown_days=6,
            )
        )

    def test_arc_config_uses_one_board_for_three_courses_with_six_day_cooldown(self):
        config = block_start_time_selector.load_block_schedule_page_configs()["arc"]
        self.assertEqual(["248288", "372258", "369209"], config["allowed_course_ids"])
        self.assertEqual(6, config["shared_cooldown_days_after_booking"])
        self.assertEqual("372258", config["default_course_id"])
        self.assertEqual("/images/Logo_Vertical-Red-Cross-LTP.jpg", config["header_credential"]["image_url"])
        self.assertEqual("American Red Cross Licensed Training Provider", config["header_credential"]["title"])
        images = {option["course_id"]: option["image_url"] for option in config["course_options"]}
        self.assertEqual("/images/arc-in-person-training.png", images["248288"])
        self.assertEqual("/images/arc-blended-training.png", images["372258"])
        self.assertEqual("/images/arc-in-person-training.png", images["369209"])
        self.assertTrue(all(option["image_fit"] == "cover" for option in config["course_options"]))
        self.assertIs(config["include_seated_classes"], True)

    def test_uses_live_availability_when_present(self):
        self.assertEqual(self.payload["availability_source_used"], "live_availability_snapshot")
        self.assertFalse(self.payload["availability_fallback_used"])

    def test_bls_offers_are_current_live_traced_when_present(self):
        course_ids = {offer["courseId"] for offer in self.payload["offers"]}
        self.assertLessEqual(course_ids, set(block_start_time_selector.BLS_PILOT_COURSE_IDS))
        self.assertEqual(
            self.payload["counts"]["publicSelectableOfferCount"],
            len(self.payload["offers"]),
        )
        for offer in self.payload["offers"]:
            self.assertTrue(offer.get("availabilityBlockId"))
            self.assertTrue(offer.get("sourceAvailabilityBlock"))

    def test_public_starts_use_allowed_quarter_hour_boundaries(self):
        for offer in self.payload["offers"]:
            hour, minute = [int(part) for part in offer["startTime"].split(":")]
            self.assertGreaterEqual((hour, minute), (0, 0))
            self.assertLessEqual((hour, minute), (23, 45))
            self.assertIn(minute, {0, 15, 30, 45})

    def test_production_policy_allows_overnight_starts_without_bypassing_other_rules(self):
        policy = json.loads(block_start_time_selector.PUBLIC_OFFER_POLICY_PATH.read_text(encoding="utf-8"))
        reference = datetime(2026, 7, 1, 12, 0)
        for start_time in ("00:00", "02:15", "23:45"):
            start = datetime.fromisoformat(f"2026-07-10T{start_time}")
            reasons = block_start_time_selector.public_policy_reasons(
                start,
                "209806",
                "BLS",
                policy,
                {"209806"},
                reference_now=reference,
            )
            self.assertNotIn("outside_public_dynamic_hours", reasons)
            self.assertEqual([], reasons)

    def test_appointment_urls_include_required_query_params(self):
        for offer in self.payload["offers"][:25]:
            parsed = urlparse(offer["appointmentUrl"])
            query = parse_qs(parsed.query)
            self.assertEqual(parsed.scheme, "https")
            self.assertEqual(parsed.netloc, "coastalcprtraining.enrollware.com")
            self.assertIn("appointmentDayId", query)
            self.assertIn("startTime", query)
            self.assertEqual(query.get("courseId"), [offer["courseId"]])

    def test_whole_block_is_not_presented_as_class(self):
        self.assertFalse(self.payload["whole_block_presented_as_class"])
        self.assertFalse(self.payload["counts"]["wholeBlockPresentedAsClass"])
        visible_labels = set(self.payload["proof"]["visibleStartLabels"])
        for window in self.payload["proof"]["availabilityWindowsThatGeneratedOffers"]:
            self.assertNotIn(window, visible_labels)

    def test_rendered_html_loads_shell_without_actionable_static_times(self):
        html = build_bls_block_schedule_pilot.render_html(self.payload)
        self.assertIn("GTM-PQS8DCBH", html)
        self.assertIn("googletagmanager.com/gtm.js", html)
        self.assertIn("googletagmanager.com/ns.html", html)
        self.assertEqual(html.count("LanderWareMotion?.progress"), 4)
        self.assertNotIn("LanderWareMotion?.connect(button", html)
        self.assertIn("grid-template-columns: 44px minmax(0, 1fr)", html)
        self.assertIn("BLS Certification Classes", html)
        self.assertIn("Register", html)
        self.assertIn("Checking current class times…", html)
        self.assertIn("const embeddedScheduleDates = []", html)
        self.assertIn("let scheduleDates = embeddedScheduleDates", html)
        self.assertIn("fetch(availabilityUrl, { cache: 'no-store' })", html)
        self.assertIn("selector-resolved-availability.v1", html)
        self.assertNotIn("coastalcprtraining.enrollware.com/enroll?appointmentDayId", html)
        self.assertIn("Need BLS ASAP? Show all AHA BLS options", html)

        self.assertIn("const courseOptions =", html)
        self.assertIn("const optionGroups =", html)
        self.assertIn("let compareMode = false", html)
        self.assertIn("function courseIdFromDeepLink()", html)
        self.assertIn("new URLSearchParams(window.location.search)", html)
        self.assertIn("function showAllFromDeepLink()", html)
        self.assertIn("function publicDeliveryBucket", html)
        self.assertIn("deliveryLabel(course.deliveryMode)", html)
        self.assertNotIn('name="delivery-filter"', html)
        self.assertNotIn("Delivery type", html)
        self.assertNotIn('data-delivery-option="all"', html)
        self.assertNotIn('value="online-skills"> Online + Skills', html)
        self.assertNotIn('value="blended"> Blended', html)
        self.assertNotIn('value="skills-session"> HeartCode/Skills', html)
        self.assertIn("showAllOptions", html)
        self.assertIn("Show all certification options", html)
        self.assertIn("function activeCourseIds()", html)
        self.assertIn("Back to All Courses", html)
        self.assertIn("Instructor-led classes are completed entirely in person.", html)
        self.assertIn("HeartCode BLS begins online and is completed with an in-person skills session.", html)
        self.assertIn('aria-label="Previous course options"', html)
        self.assertIn('aria-label="More course options"', html)
        self.assertIn("function updateCourseRailControls()", html)
        self.assertIn("function scrollCourseRail(direction)", html)
        self.assertIn("rail.classList.toggle('has-overflow', hasOverflow)", html)
        self.assertIn("const tolerance = 4", html)
        self.assertIn("const endTolerance = Math.max(tolerance, Math.min(24, list.clientWidth * 0.06))", html)
        self.assertIn("previous.disabled = !hasOverflow || atStart", html)
        self.assertIn("next.disabled = !hasOverflow || atEnd", html)
        self.assertIn("course.imageUrl", html)
        self.assertIn("deliveryBadge", html)
        self.assertNotIn("12:00 AM-6:00 PM", html)
        self.assertNotIn("12:00 AM\u20136:00 PM", html)
        self.assertNotIn("Calendy", html)
        self.assertNotIn("shotgun", html.lower())

    def test_core_selector_promises_same_day_ecards_and_flexible_hours(self):
        html = build_bls_block_schedule_pilot.render_html(self.payload)
        self.assertIn("Same-day eCards", html)
        self.assertIn("issues your eCard the same day", html)
        self.assertIn("evening, and overnight appointments", html)

    def test_shared_motion_progresses_once_on_mobile_and_respects_reduced_motion(self):
        script = (ROOT / "docs" / "assets" / "interaction-motion.js").read_text(encoding="utf-8")
        self.assertIn("function progress(source, destination)", script)
        self.assertIn("matchMedia('(max-width: 820px)')", script)
        self.assertIn("window.scrollTo({ top, behavior: reduced() ? 'auto' : 'smooth' })", script)
        self.assertNotIn("addEventListener('resize'", script)

    def test_compare_mode_data_model_groups_bls_family_generically(self):
        html = build_bls_block_schedule_pilot.render_html(self.payload)
        self.assertIn('"family": "BLS"', html)
        self.assertIn('"209806"', html)
        self.assertIn('"359474"', html)
        self.assertIn('"210549"', html)
        self.assertIn("Object.values(optionGroups).find", html)
        self.assertIn("optionGroups[selected.family]?.courseIds", html)
    def test_standard_production_policy_applies_lead_time_across_course_families(self):
        reference = datetime(2026, 7, 20, 10, 0)
        policy = {
            "minimum_lead_hours": 24,
            "maximum_days_out": 180,
            "allowed_start_minutes": ["00", "30"],
            "dynamic_public_start_time_window": {
                "enabled": True,
                "earliest_start": "08:00",
                "latest_start": "19:00",
            },
        }
        for course_id, family in (
            ("209806", "BLS"), ("241108", "ACLS"), ("209805", "PALS"),
            ("344085", "Heartsaver"), ("445670", "HSI"), ("248288", "ARC"),
        ):
            with self.subTest(course_id=course_id, family=family):
                self.assertEqual([], block_start_time_selector.public_policy_reasons(
                    reference + timedelta(hours=24), course_id, family, policy, {course_id}, reference_now=reference
                ))
                self.assertIn("inside_minimum_lead_time", block_start_time_selector.public_policy_reasons(
                    reference + timedelta(hours=23, minutes=30), course_id, family, policy, {course_id}, reference_now=reference
                ))


    def test_rendered_register_cards_hide_debug_details(self):
        html = build_bls_block_schedule_pilot.render_html(self.payload)
        self.assertIn("Times shown are start times.", html)
        self.assertIn("course.location", html)
        self.assertNotIn("appointmentDayId $", html)
        self.assertNotIn("courseId $", html)
        self.assertNotIn("durationMinutes} min", html)
        self.assertIn("className = 'course-card'", html)
        self.assertIn("className = 'selected-summary'", html)
        self.assertIn("className = 'start-group'", html)
        self.assertIn("className = 'month-nav'", html)
        self.assertIn('id="date-list" class="month-stack"', html)
        self.assertIn('class="selector-shell"', html)
        self.assertIn('class="panel course-selector-panel"', html)
        self.assertIn('class="selector-grid"', html)
        self.assertNotIn('class="pilot-grid"', html)

    def test_schedule_ui_greys_past_dates_and_times_without_removing_data(self):
        html = build_bls_block_schedule_pilot.render_html(self.payload)
        self.assertIn("const scheduleTimezone = 'America/New_York'", html)
        self.assertIn('src="/assets/resolved-selector-availability.js?v=20260907.1"', html)
        self.assertIn("ResolvedSelectorAvailability.businessNow(scheduleTimezone)", html)
        self.assertIn("ResolvedSelectorAvailability.filterDatesByCourse", html)
        self.assertIn("ResolvedSelectorAvailability.selectableStartTimes", html)
        self.assertIn("function isPastStart(day, slot, now = businessNow())", html)
        self.assertIn("function isSelectableDate(day, now = businessNow())", html)
        self.assertIn("button.classList.add('is-past')", html)
        self.assertIn("button.disabled = disabled", html)
        self.assertIn("button.setAttribute('aria-disabled', String(disabled))", html)
        self.assertIn("not bookable; past date or no future ' + scheduleTimezone + ' start times", html)
        self.assertIn("not bookable; past ' + scheduleTimezone + ' start time", html)
        self.assertIn("selectedStart = selectableStartTimes(available)[0]?.startTime || ''", html)
        self.assertIn("if (!slot || isPastStart(day, slot) || !slot.courses.length)", html)
        self.assertIn("let scheduleDates = embeddedScheduleDates", html)
        self.assertIn("availabilityReady()", html)
        self.assertIn("renderAvailabilityPlaceholder", html)
        self.assertIn("Current class times are temporarily unavailable.", html)
        self.assertIn("course.appointmentUrl", html)

    def test_availability_artifact_keeps_future_enrollware_urls_unchanged(self):
        payload = {
            **self.payload,
            "pageKey": "test-page",
            "publicPage": "docs/test-page.html",
            "dates": [{
                "date": "2099-08-01",
                "displayDate": "Saturday, August 1, 2099",
                "startTimes": [{
                    "startTime": "14:30",
                    "displayStartTime": "2:30 PM",
                    "courses": [{
                        "courseId": "209806",
                        "courseName": "AHA BLS Provider",
                        "family": "BLS",
                        "deliveryMode": "in-person",
                        "displayStartTime": "2:30 PM",
                        "durationMinutes": 120,
                        "appointmentDayId": 260683,
                        "appointmentUrl": "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=260683&startTime=2%3A30%20PM&courseId=209806",
                        "location": "NC - Wilmington: 4018 Shipyard Blvd @ 910CPR's Office",
                    }],
                }],
            }],
            "offers": [{
                "date": "2099-08-01",
                "displayDate": "Saturday, August 1, 2099",
                "startTime": "14:30",
                "displayStartTime": "2:30 PM",
                "courseId": "209806",
                "courseName": "AHA BLS Provider",
                "courseFamily": "BLS",
                "deliveryMode": "in-person",
                "durationMinutes": 120,
                "appointmentDayId": 260683,
                "appointmentUrl": "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=260683&startTime=2%3A30%20PM&courseId=209806",
                "location": ":: Wilmington; Shipyard Blvd",
                "availabilityBlockId": "test-block",
                "sourceAvailabilityBlock": {"sourceAvailabilityBlockId": "test-block"},
                "schedulerConsumptionEnd": "16:30",
                "publicSelectable": True,
            }],
        }
        html = build_bls_block_schedule_pilot.render_html(payload)
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(payload)
        self.assertNotIn(
            "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=260683&startTime=2%3A30%20PM&courseId=209806",
            html,
        )
        self.assertIn(
            "https://coastalcprtraining.enrollware.com/enroll?appointmentDayId=260683&startTime=2%3A30%20PM&courseId=209806",
            json.dumps(artifact, ensure_ascii=False),
        )
        self.assertNotIn("offers", artifact)

    def test_config_driven_heartsaver_page_generates_valid_schedule(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["heartsaver"])
        self.assertEqual(payload["publicPage"], "docs/heartsaver.html")
        course_ids = {offer["courseId"] for offer in payload["offers"]}
        self.assertLessEqual(course_ids, {"344085", "209808", "209809", "329495", "351632", "251545"})
        html = build_bls_block_schedule_pilot.render_html(payload)
        self.assertIn("Heartsaver CPR, AED &amp; First Aid Classes", html)
        self.assertIn("Choose the class that fits your needs, then select a date and time.", html)
        self.assertIn("In-person classes are completed entirely at our Wilmington training center.", html)
        self.assertIn("Online + Skills classes begin with an online course, followed by a shorter in-person skills session.", html)
        self.assertNotIn('id="compare-toggle"', html)
        self.assertIn('"variant": "cpr-aed"', html)
        self.assertIn('"first-aid-cpr-aed"', html)
        self.assertIn('"pediatric-first-aid-cpr-aed"', html)
        self.assertIn("courseIdFromDeepLink() || selectedCourseId", html)
        self.assertIn("showAllOptions = showAllFromDeepLink()", html)
        self.assertIn("No matching times are currently available.", html)
        self.assertNotIn("Try All delivery types.", html)
        self.assertIn("delivery-badge", html)
        self.assertIn("course-delivery", html)
        self.assertNotIn("Delivery type", html)
        self.assertNotIn('name="delivery-filter"', html)
        self.assertNotIn('data-delivery-option="all"', html)
        self.assertNotIn('value="online-skills"> Online + Skills', html)
        self.assertNotIn('value="blended"> Blended', html)
        self.assertNotIn('value="skills-session"> HeartCode/Skills', html)
        self.assertIn("Course details", html)
        self.assertIn("topics_covered", html)
        self.assertNotIn("Full course page", html)
        self.assertIn("selected-summary", html)
        self.assertIn("start-grid", html)
        self.assertIn("day-timeline", html)
        self.assertIn("day-star", html)
        self.assertIn("is-anchor", html)
        self.assertNotIn('id="show-all-toggle"', html)
        self.assertIn("const groupCourseOptions = true", html)
        self.assertIn("course-family-grid", html)
        self.assertIn('"familyLabel": "CPR AED"', html)
        self.assertIn('"familyLabel": "First Aid CPR AED"', html)
        self.assertIn('"familyLabel": "Pediatric First Aid CPR AED"', html)
        self.assertIn('"optionLabel": "Blended — Online + In-person Skills"', html)
        self.assertIn('"price": 70', html)
        self.assertIn('"price": 80', html)
        self.assertIn('"price": 95', html)
        self.assertIn('type="application/ld+json"', html)
        self.assertIn('"priceCurrency": "USD"', html)
        self.assertIn("course-price", html)
        self.assertIn('/assets/interaction-motion.js?v=20260809.1', html)
        self.assertIn('"deliveryMode": "in-person"', html)
        self.assertIn('"deliveryMode": "blended"', html)
        self.assertIn('"imageUrl": "/images/HS-CPR-AED.jpeg"', html)
        self.assertNotIn('"recommended": false', html)
        self.assertIn('"209808"', html)
        self.assertIn('"329495"', html)
        self.assertIn('"351632"', html)
        self.assertNotIn("coastalcprtraining.enrollware.com/enroll?appointmentDayId", html)
        self.assertNotIn("appointmentDayId $", html)
        self.assertNotIn("courseId $", html)

    def test_shared_schedule_role_visual_language_is_semantic_and_compact(self):
        html = build_bls_block_schedule_pilot.render_html(self.payload)
        self.assertIn(".start-grid button.is-seated", html)
        self.assertIn(".start-grid button.is-anchor", html)
        self.assertIn(".start-grid button.is-barnacle", html)
        self.assertIn(".course.is-seated", html)
        self.assertIn(".course.is-anchor", html)
        self.assertIn(".course.is-barnacle", html)
        self.assertNotIn("Scheduled · Anchor", html)
        self.assertNotIn("Attached · Barnacle", html)
        self.assertIn("★ Scheduled class", html)
        self.assertNotIn("scheduled class; anchor", html)
        self.assertNotIn("barnacle; attached opportunity around an anchor", html)
        self.assertIn("course.offerType === 'seated_class'", html)
        self.assertIn("course.schedule_role || course.scheduleRole", html)

    def test_heartsaver_cpr_aed_public_ids_exclude_fire_department_partner_course(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        heartsaver = configs["heartsaver"]
        options_by_variant = {option.get("variant"): option for option in heartsaver["course_options"]}
        self.assertEqual(options_by_variant["cpr-aed"]["course_id"], "344085")
        self.assertEqual(options_by_variant["cpr-aed-online"]["course_id"], "209808")
        configured_ids = {option["course_id"] for option in heartsaver["course_options"]}
        self.assertNotIn("460465", configured_ids)
        self.assertIn("Fire Department/public-safety partner", heartsaver["course_id_notes"]["460465"])

        payload = block_start_time_selector.build_block_schedule_page(heartsaver)
        public_ids = {offer["courseId"] for offer in payload["offers"]}
        self.assertIn("344085", public_ids)
        self.assertIn("209808", public_ids)
        self.assertNotIn("460465", public_ids)
        html = build_bls_block_schedule_pilot.render_html(payload)
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(payload)
        artifact_json = json.dumps(artifact, ensure_ascii=False)
        self.assertIn("courseId=344085", artifact_json)
        self.assertIn("courseId=209808", artifact_json)
        self.assertNotIn("coastalcprtraining.enrollware.com/enroll?appointmentDayId", html)
        self.assertNotIn("courseId=460465", html)

    def test_stacked_provider_pages_keep_prices_and_online_choice(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        expected = {
            "bls": [("209806", 75), ("359474", 75), ("210549", 55)],
            "acls": [("241108", 225), ("209818", 225), ("209811", 100)],
            "pals": [("209805", 275), ("251496", 225), ("209812", 100)],
            "uscg_first_aid_cpr_aed": [("209809", 95), ("329495", 95)],
        }
        for page_key, rows in expected.items():
            config = configs[page_key]
            self.assertTrue(config["group_course_options"])
            self.assertEqual(
                [(item["course_id"], item["price"]) for item in config["course_options"]],
                rows,
            )
            payload = block_start_time_selector.build_block_schedule_page(config)
            html = build_bls_block_schedule_pilot.render_html(payload)
            self.assertIn("const groupCourseOptions = true", html)
            self.assertTrue(
                "Online + In-person Skills" in html or "Skills Session Only" in html
            )
            self.assertIn('type="application/ld+json"', html)
            self.assertIn("course-price", html)
        for page_key in ("bls", "acls", "pals"):
            options = configs[page_key]["course_options"]
            skills = next(item for item in options if item["variant"] == "heartcode")
            self.assertIn("skills-session", skills["family_group"])
            self.assertIn("Skills Session Only", skills["family_label"])
            self.assertIn("purchased and completed", skills["clarification"])
    def test_heartsaver_artifact_excludes_newly_conflicting_pediatric_offer(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["heartsaver"])
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(payload)
        conflicting = [
            offer for offer in artifact_offers(artifact)
            if offer.get("date") == "2026-07-13"
            and offer.get("startTime") == "15:30"
            and str(offer.get("courseId")) == "251545"
        ]
        self.assertEqual([], conflicting)

    def test_family_cpr_config_uses_authoritative_course_id_and_duration(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        self.assertIn("family_cpr", configs)
        family = configs["family_cpr"]
        self.assertEqual(family["output_path"], "docs/family-cpr.html")
        self.assertIs(family.get("render_html"), True)
        self.assertEqual([option["course_id"] for option in family["course_options"]], ["252737"])

        rules = block_start_time_selector.course_rules_by_id(
            block_start_time_selector.read_required_json(block_start_time_selector.COURSE_RULES_PATH)
        )
        self.assertIn("252737", rules)
        self.assertEqual(120, rules["252737"]["duration_minutes"])
        self.assertEqual(120, rules["252737"]["minimum_reservation_block_minutes"])
        self.assertEqual(120, rules["252737"]["scheduler_consumption_minutes"])
        self.assertTrue(rules["252737"]["appointment_eligible"])
        self.assertFalse(rules["252737"]["anchor_eligible"])

    def test_family_cpr_enters_normal_public_offer_generation(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["family_cpr"])
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(payload)
        offers = artifact_offers(artifact)
        self.assertGreater(len(offers), 0)
        self.assertEqual({"252737"}, {str(offer.get("courseId")) for offer in offers})
        self.assertTrue(all("courseId=252737" in str(offer.get("appointmentUrl")) for offer in offers))
        self.assertTrue(all(str(offer.get("location") or "").strip().startswith("::") for offer in offers))
        self.assertNotIn("Registration for this class is closed", json.dumps(artifact, ensure_ascii=False))

    def test_family_cpr_offers_are_unique_and_non_overlapping(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["family_cpr"])
        loaded = {
            "live_availability_snapshot": block_start_time_selector.read_required_json(block_start_time_selector.LIVE_AVAILABILITY_PATH),
            "location_resource_map": block_start_time_selector.read_required_json(block_start_time_selector.LOCATION_RESOURCE_MAP_PATH),
            "sessions_current": block_start_time_selector.read_required_json(block_start_time_selector.SESSIONS_CURRENT_PATH),
        }
        rules = block_start_time_selector.course_rules_by_id(
            block_start_time_selector.read_required_json(block_start_time_selector.COURSE_RULES_PATH)
        )
        occupancy = block_start_time_selector.build_occupancy(loaded, rules)
        occupancy_index = block_start_time_selector.generate_dynamic_offers.occupancy_by_date(occupancy)
        seen = set()
        for offer in payload["offers"]:
            key = (
                offer["courseId"],
                offer["date"],
                offer["startTime"],
                offer["instructor"],
                offer["location"],
            )
            self.assertNotIn(key, seen)
            seen.add(key)
            start = datetime.fromisoformat(f"{offer['date']}T{offer['startTime']}:00")
            end = datetime.fromisoformat(f"{offer['date']}T{offer['schedulerConsumptionEnd']}:00")
            conflict, reason = block_start_time_selector.generate_dynamic_offers.has_conflict(
                start,
                end,
                block_start_time_selector.generate_dynamic_offers.occupancy_candidates(occupancy_index, start, end),
                offer["location"],
                {"display_name": offer["instructor"]},
            )
            self.assertFalse(conflict, reason)

    def test_family_cpr_artifact_excludes_past_and_minimum_lead_offers(self):
        artifact = json.loads((ROOT / "docs" / "data" / "block-selector-availability" / "family_cpr.json").read_text(encoding="utf-8"))
        offers = artifact_offers(artifact)
        self.assertGreater(len(offers), 0)
        reference = block_start_time_selector.selector_reference_datetime()
        cutoff = reference + block_start_time_selector.timedelta(hours=24)
        for offer in offers:
            with self.subTest(date=offer.get("date"), start=offer.get("startTime")):
                start = datetime.fromisoformat(f"{offer['date']}T{offer['startTime']}:00")
                self.assertGreaterEqual(start, cutoff)
                self.assertEqual("252737", offer.get("courseId"))
                self.assertIn("courseId=252737", offer.get("appointmentUrl", ""))

    def test_public_artifact_uses_only_public_double_colon_locations(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        for page_key in ("bls", "heartsaver", "acls", "pals", "uscg_first_aid_cpr_aed", "hsi", "family_cpr"):
            with self.subTest(page_key=page_key):
                payload = block_start_time_selector.build_block_schedule_page(configs[page_key])
                artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(payload)
                self.assertEqual("selector-resolved-availability.v1", artifact["schemaVersion"])
                for offer in artifact_offers(artifact):
                    self.assertTrue(
                        str(offer.get("location") or "").strip().startswith("::"),
                        f"{page_key} exposed non-public location: {offer.get('location')}",
                    )

    def test_acls_and_pals_are_deployed_selector_pages(self):
        self.assertIn("acls", build_deployed_selector_pages.DEPLOYED_SELECTOR_PAGE_KEYS)
        self.assertIn("pals", build_deployed_selector_pages.DEPLOYED_SELECTOR_PAGE_KEYS)
        self.assertIn("hsi", build_deployed_selector_pages.DEPLOYED_SELECTOR_PAGE_KEYS)
        configs = block_start_time_selector.load_block_schedule_page_configs()
        self.assertEqual(configs["acls"]["output_path"], "docs/acls.html")
        self.assertEqual(configs["pals"]["output_path"], "docs/pals.html")
        self.assertEqual(configs["hsi"]["output_path"], "docs/hsi.html")
        self.assertEqual(configs["acls"]["legacy_schedule_path"], "docs/acls-schedule.html")
        self.assertEqual(configs["pals"]["legacy_schedule_path"], "docs/pals-schedule.html")
        self.assertEqual(configs["hsi"]["legacy_schedule_path"], "docs/hsi-schedule.html")

    def test_acls_selector_shell_and_artifact_support_all_variants_without_static_times(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["acls"])
        guarded = block_start_time_selector.apply_final_live_availability_guard(payload)
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(guarded)
        html = build_bls_block_schedule_pilot.render_html(guarded)
        course_ids = {option["course_id"] for option in configs["acls"]["course_options"]}
        self.assertEqual(course_ids, {"241108", "209818", "209811"})
        self.assertIn("AHA ACLS Provider (Initial)", html)
        self.assertIn("AHA ACLS Provider (Renewal)", html)
        self.assertIn("AHA ACLS HeartCode", html)
        self.assertIn("Checking current class times…", html)
        self.assertIn("const embeddedScheduleDates = []", html)
        self.assertIn("fetch(availabilityUrl, { cache: 'no-store' })", html)
        self.assertIn("Current class times are temporarily unavailable.", html)
        self.assertNotIn("coastalcprtraining.enrollware.com/enroll?appointmentDayId", html)
        offers = artifact_offers(artifact)
        self.assertEqual("selector-resolved-availability.v1", artifact["schemaVersion"])
        self.assertEqual(7, sum(1 for offer in offers if offer.get("courseId") == "241108"))
        self.assertEqual(7, sum(1 for offer in offers if offer.get("courseId") == "209818"))
        self.assertEqual(0, sum(1 for offer in offers if offer.get("courseId") == "209811"))
        self.assertEqual({"seated_class"}, {offer.get("offerType") for offer in offers})
        self.assertNotIn("12774086", json.dumps(artifact, ensure_ascii=False))
        self.assertNotIn("12774096", json.dumps(artifact, ensure_ascii=False))

    def test_pals_selector_shell_and_artifact_support_all_variants_without_static_times(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["pals"])
        guarded = block_start_time_selector.apply_final_live_availability_guard(payload)
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(guarded)
        html = build_bls_block_schedule_pilot.render_html(guarded)
        course_ids = {option["course_id"] for option in configs["pals"]["course_options"]}
        self.assertEqual(course_ids, {"209805", "251496", "209812"})
        self.assertIn("AHA PALS Provider", html)
        self.assertIn("AHA PALS Renewal", html)
        self.assertIn("AHA PALS HeartCode", html)
        self.assertIn("Checking current class times…", html)
        self.assertIn("const embeddedScheduleDates = []", html)
        self.assertNotIn("coastalcprtraining.enrollware.com/enroll?appointmentDayId", html)
        offers = artifact_offers(artifact)
        self.assertEqual(7, sum(1 for offer in offers if offer.get("courseId") == "209805"))
        self.assertEqual(7, sum(1 for offer in offers if offer.get("courseId") == "251496"))
        self.assertEqual(0, sum(1 for offer in offers if offer.get("courseId") == "209812"))
        self.assertEqual({"seated_class"}, {offer.get("offerType") for offer in offers})

    def test_hsi_selector_shell_uses_resolved_authority_without_static_times(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["hsi"])
        guarded = block_start_time_selector.apply_final_live_availability_guard(payload)
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(guarded)
        html = build_bls_block_schedule_pilot.render_html(guarded)
        self.assertEqual("selector-resolved-availability.v1", artifact["schemaVersion"])
        self.assertEqual("hsi", artifact["pageKey"])
        self.assertIn("HSI BLS Challenge", html)
        self.assertIn("HSI BLS + Adult First Aid", html)
        self.assertIn("function focusDeepLinkedElement()", html)
        self.assertIn("window.addEventListener('hashchange'", html)
        self.assertIn("Checking current class times…", html)
        self.assertIn("fetch(availabilityUrl, { cache: 'no-store' })", html)
        self.assertIn("HSI CPR, First Aid &amp; BLS Classes", html)
        self.assertIn("Choose the HSI class that fits your requirement, then select a date and time.", html)
        self.assertIn('"courseId": "445670"', html)
        self.assertIn('"deliveryMode": "blended"', html)
        self.assertIn('"deliveryBadge": "BLENDED"', html)
        self.assertIn("Complete the assigned online coursework first, then attend the in-person skills session.", html)
        self.assertIn('<div class="delivery-help-label">BLENDED LEARNING</div>', html)
        self.assertIn("Complete the course at our Wilmington training center.", html)
        self.assertNotIn("REQUEST OPTIONS", html)
        self.assertNotIn("Other options", html)
        self.assertNotIn("validated public instant booking", html)
        self.assertNotIn("request action", html)
        self.assertNotIn("instructor review", html)
        self.assertNotIn("not connected to instant online booking", html)
        self.assertNotIn("unsupported formats", html)
        self.assertNotIn("Combined HSI BLS and Adult First Aid option completed in person.", html)
        self.assertNotIn("coastalcprtraining.enrollware.com/enroll?appointmentDayId", html)
        offers = artifact_offers(artifact)
        self.assertGreater(len(offers), 0)
        self.assertLessEqual({offer["courseId"] for offer in offers}, {"463743", "445670"})
        self.assertFalse([offer for offer in offers if not str(offer.get("location", "")).startswith("::")])

    def test_hsi_bls_adult_first_aid_delivery_labels_are_consistent(self):
        config = json.loads((ROOT / "data" / "config" / "block_schedule_pages.json").read_text(encoding="utf-8"))
        hsi_options = config["pages"]["hsi"]["course_options"]
        option = next(item for item in hsi_options if item["course_id"] == "445670")
        challenge = next(item for item in hsi_options if item["course_id"] == "463743")
        self.assertEqual("HSI BLS + Adult First Aid", option["display_label"])
        self.assertEqual("blended", option["delivery_mode"])
        self.assertEqual("BLENDED", option["delivery_badge"])
        self.assertNotIn("completed in person", option["clarification"].lower())
        self.assertIn("online coursework", option["clarification"].lower())
        self.assertEqual("in-person", challenge["delivery_mode"])
        self.assertEqual("IN-PERSON", challenge["delivery_badge"])

        catalog = json.loads((ROOT / "data" / "config" / "course_catalog.json").read_text(encoding="utf-8"))
        course = next(item for item in catalog["courses"] if item["course_id"] == "445670")
        self.assertEqual("HSI BLS and Adult First Aid | Blended Learning", course["official_title"])
        self.assertEqual("BL", course["delivery_type"])
        self.assertEqual("blended", course["blended_classroom_skills"])

        artifact = json.loads((ROOT / "docs" / "data" / "block-selector-availability" / "hsi.json").read_text(encoding="utf-8"))
        hsi_offers = [offer for offer in artifact_offers(artifact) if offer["courseId"] == "445670"]
        self.assertGreater(len(hsi_offers), 0)
        self.assertEqual({"blended"}, {offer["deliveryMode"] for offer in hsi_offers})

    def test_hsi_hub_no_longer_embeds_static_dynamic_appointment_times(self):
        html = (ROOT / "docs" / "hsi.html").read_text(encoding="utf-8")
        self.assertIn("HSI BLS Challenge", html)
        self.assertIn("HSI BLS + Adult First Aid", html)
        self.assertIn('"deliveryMode": "blended"', html)
        self.assertIn('"deliveryBadge": "BLENDED"', html)
        self.assertIn('<div class="delivery-help-label">BLENDED LEARNING</div>', html)
        self.assertNotIn("REQUEST OPTIONS", html)
        self.assertNotIn("Other options", html)
        self.assertNotIn("validated public instant booking", html)
        self.assertNotIn("request action", html)
        self.assertNotIn("instructor review", html)
        self.assertNotIn("not connected to instant online booking", html)
        self.assertNotIn("unsupported formats", html)
        self.assertNotIn("Combined HSI BLS and Adult First Aid option completed in person.", html)
        self.assertNotIn("slug-appointment-option", html)
        self.assertNotIn("appointmentDayId=", html)
        self.assertIn("Checking current class times…", html)
        self.assertNotIn("Schedule Pilot", html)
        self.assertNotIn("public-selectable offers", html.lower())

    def test_normalized_occupancy_binds_duration_and_restrictions_to_exact_occurrence(self):
        start = "2027-01-14T14:00:00-05:00"
        end = "2027-01-14T15:00:00-05:00"
        common = dict(start_at=start, end_at=end, location_name="Fixture room",
                      lead_instructor_name="Fixture instructor")
        known = dict(common, session_id="external-a", canonical_session_id="canonical-a",
                     course_id="a", course_name="Unrecognized imported title",
                     count_available=True, active_registration_count=0,
                     demand_status="current", demand_basis="canonical_active_registrations",
                     visibility="unlisted", public_direct_booking=False)
        unknown = dict(common, session_id="external-b", canonical_session_id="canonical-a",
                       course_id="b", course_name="Another unrecognized title",
                       count_available=False, active_registration_count=None,
                       demand_status="stale_anchor")
        rules = {"a": dict(clean_course_name="Course A", duration_minutes=120,
                          setup_buffer_minutes=0, cleanup_buffer_minutes=30,
                          scheduler_consumption_minutes=150)}
        for rows in ([known, unknown], [unknown, known]):
            blocks = block_start_time_selector.build_occupancy({
                "canonical_demand": {"sessions": []},
                "sessions_current": {"sessions": rows},
                "schedule_future": {"sessions": rows},
                "live_availability_snapshot": {"availability_blocks": []},
            }, rules, allow_unresolved=True)
            self.assertEqual(4, len(blocks))
            for block in blocks:
                if block["external_class_id"] == "external-a":
                    self.assertEqual("canonical-a", block["source_event_id"])
                    self.assertEqual("a", block["course_id"])
                    self.assertEqual("16:30", block["end"].strftime("%H:%M"))
                    self.assertEqual("unlisted", block["visibility"])
                    self.assertIs(block["public_direct_booking"], False)
                    self.assertEqual(0, block["active_registration_count"])
                else:
                    self.assertEqual("external-b", block["source_event_id"])
                    self.assertEqual("b", block["course_id"])
                    self.assertEqual("15:00", block["end"].strftime("%H:%M"))
                    self.assertIs(block["count_available"], False)
                    self.assertIsNone(block["active_registration_count"])

    def test_canonical_occupancy_keeps_instruction_and_consumption_bounds(self):
        for consumption_start, consumption_end, expected_start, expected_end in [
            ("12:30", "13:30", "12:00", "14:00"),
            ("11:30", "14:30", "11:30", "14:30"),
            ("11:30", "13:30", "11:30", "14:00"),
            ("12:30", "14:30", "12:00", "14:30"),
            (None, None, "12:00", "14:00"),
        ]:
            with self.subTest(start=consumption_start, end=consumption_end):
                def at(value):
                    return f"2026-07-04T{value}:00-04:00" if value else None
                row = {
                    "canonical_session_id": "fixture-occupied",
                    "session_status": "scheduled",
                    "visibility": "unlisted",
                    "active_registration_count": 1,
                    "count_available": True,
                    "start_at": at("12:00"),
                    "end_at": at("14:00"),
                    "consumption_start_at": at(consumption_start),
                    "consumption_end_at": at(consumption_end),
                }
                blocks = block_start_time_selector.build_occupancy({
                    "canonical_demand": {"sessions": [row]},
                    "sessions_current": {"sessions": []},
                    "schedule_future": {"sessions": []},
                    "live_availability_snapshot": {"availability_blocks": []},
                }, {})
                self.assertEqual(1, len(blocks))
                self.assertEqual("fixture-occupied", blocks[0]["source_event_id"])
                self.assertEqual("unlisted", blocks[0]["visibility"])
                self.assertEqual(1, blocks[0]["active_registration_count"])
                self.assertEqual(expected_start, blocks[0]["start"].strftime("%H:%M"))
                self.assertEqual(expected_end, blocks[0]["end"].strftime("%H:%M"))

    def test_blocked_calendar_interval_occupancy_rejects_hsi_overlap_boundaries(self):
        live_payload = {
            "availability_blocks": [{
                "availability_status": "blocked",
                "instructor_name": "Brian Ennis",
                "person_id": "instructor_24057895173",
                "date": "2026-07-04",
                "end_date": "2026-07-04",
                "start_datetime": "2026-07-04T15:00:00-04:00",
                "end_datetime": "2026-07-04T21:00:00-04:00",
                "start_time": "15:00",
                "end_time": "21:00",
                "location_name": "NC - Wilmington: 4018 Shipyard Blvd @ 910CPR's Office",
                "source_calendar_id": "brian_do_not_schedule",
                "source_event_id": "blocked-3-to-9",
                "source_type": "google_calendar_block",
            }]
        }
        occupancy = block_start_time_selector.build_occupancy(
            {
                "sessions_current": {"sessions": []},
                "schedule_future": {"sessions": []},
                "live_availability_snapshot": live_payload,
                "location_resource_map": block_start_time_selector.read_required_json(block_start_time_selector.LOCATION_RESOURCE_MAP_PATH),
            },
            {},
        )
        person = {"display_name": "Brian Ennis"}
        location = ":: Wilmington; Shipyard Blvd"

        def conflict(start_hour: int, start_minute: int, end_hour: int, end_minute: int) -> bool:
            start = datetime(2026, 7, 4, start_hour, start_minute)
            end = datetime(2026, 7, 4, end_hour, end_minute)
            return block_start_time_selector.generate_dynamic_offers.has_conflict(start, end, occupancy, location, person)[0]

        self.assertFalse(conflict(13, 30, 15, 0))
        self.assertTrue(conflict(14, 30, 15, 15))
        self.assertTrue(conflict(14, 0, 22, 0))
        self.assertTrue(conflict(17, 45, 19, 15))
        self.assertTrue(conflict(18, 0, 19, 30))
        self.assertTrue(conflict(18, 15, 19, 45))
        self.assertTrue(conflict(20, 45, 21, 15))
        self.assertFalse(conflict(21, 0, 22, 30))

    def test_offsite_events_are_not_silently_expanded_with_travel_time(self):
        occupancy = block_start_time_selector.build_occupancy(
            {
                "sessions_current": {"sessions": []},
                "schedule_future": {"sessions": []},
                "location_resource_map": block_start_time_selector.read_required_json(block_start_time_selector.LOCATION_RESOURCE_MAP_PATH),
                "live_availability_snapshot": {
                    "availability_blocks": [{
                        "availability_status": "blocked",
                        "start_datetime": "2026-08-16T14:00:00",
                        "end_datetime": "2026-08-16T16:00:00",
                        "instructor_name": "Brian Ennis",
                        "location_name": "Cape Fear Academy, 3900 College Rd",
                        "summary": "CFA Pickup",
                    }],
                },
            },
            {},
        )
        self.assertEqual(1, len(occupancy))
        self.assertNotIn("instructor_conflict_start", occupancy[0])
        self.assertNotIn("instructor_conflict_end", occupancy[0])
        self.assertNotIn("travel_before_minutes", occupancy[0])

    def test_travel_buffer_blocks_brian_but_not_shipyard_room_for_another_instructor(self):
        block = {
            "start": datetime(2026, 8, 16, 14, 0),
            "end": datetime(2026, 8, 16, 16, 0),
            "instructor_conflict_start": datetime(2026, 8, 16, 13, 0),
            "instructor_conflict_end": datetime(2026, 8, 16, 17, 0),
            "instructor": "Brian Ennis",
            "location": "Freya's Haus",
            "course_title": "Family & Friends CPR",
            "source_file": "data/sessions_current.json",
        }
        start = datetime(2026, 8, 16, 16, 30)
        end = datetime(2026, 8, 16, 17, 0)
        self.assertTrue(block_start_time_selector.generate_dynamic_offers.has_conflict(
            start, end, [block], ":: Wilmington; Shipyard Blvd", {"display_name": "Brian Ennis"}
        )[0])
        self.assertFalse(block_start_time_selector.generate_dynamic_offers.has_conflict(
            start, end, [block], ":: Wilmington; Shipyard Blvd", {"display_name": "Nick Tripp"}
        )[0])

    def test_closed_full_classes_remain_occupancy_but_not_direct_selector_offers(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        payload = block_start_time_selector.build_block_schedule_page(configs["acls"])
        artifact = build_bls_block_schedule_pilot.public_selector_availability_payload(
            block_start_time_selector.apply_final_live_availability_guard(payload)
        )
        artifact_json = json.dumps(artifact, ensure_ascii=False)
        self.assertNotIn("12774086", artifact_json)
        self.assertNotIn("12774096", artifact_json)
        occupancy = block_start_time_selector.build_occupancy(
            {
                "sessions_current": block_start_time_selector.read_required_json(block_start_time_selector.SESSIONS_CURRENT_PATH),
                "schedule_future": block_start_time_selector.read_required_json(block_start_time_selector.SCHEDULE_FUTURE_PATH),
                "location_resource_map": block_start_time_selector.read_required_json(block_start_time_selector.LOCATION_RESOURCE_MAP_PATH),
            },
            block_start_time_selector.course_rules_by_id(
                block_start_time_selector.read_required_json(block_start_time_selector.COURSE_RULES_PATH)
            ),
        )
        occupancy_text = json.dumps(occupancy, default=str, ensure_ascii=False)
        self.assertIn("AHA ACLS HeartCode", occupancy_text)

    def test_acls_and_pals_hub_schedule_links_target_real_selector_pages(self):
        slug_hubs = json.loads((ROOT / "data" / "config" / "slug_hubs.json").read_text(encoding="utf-8"))
        configs = block_start_time_selector.load_block_schedule_page_configs()
        expected_targets = {
            "acls": "/acls.html",
            "pals": "/pals.html",
        }
        for slug, expected in expected_targets.items():
            with self.subTest(slug=slug):
                page = next(item for item in slug_hubs["pages"] if item["slug"] == slug)
                urls = {
                    tab.get("full_schedule_url")
                    for tab in page.get("tabs", [])
                    if tab.get("full_schedule_url")
                }
                self.assertEqual({expected}, urls)
                self.assertEqual(configs[slug]["output_path"], f"docs/{expected.lstrip('/')}")

    def test_promoted_family_pages_and_legacy_schedule_redirects(self):
        redirects = {
            "bls": "/bls.html",
            "acls": "/acls.html",
            "pals": "/pals.html",
            "hsi": "/hsi.html",
            "heartsaver": "/heartsaver.html",
            "arc": "/arc.html",
        }
        for slug, target in redirects.items():
            with self.subTest(slug=slug):
                canonical = (ROOT / "docs" / f"{slug}.html").read_text(encoding="utf-8")
                redirect = (ROOT / "docs" / f"{slug}-schedule.html").read_text(encoding="utf-8")
                if slug == "arc":
                    self.assertNotIn("selector-shell", canonical)
                    self.assertIn("Scheduling assistance available", canonical)
                else:
                    self.assertIn("selector-shell", canonical)
                    self.assertIn("const embeddedScheduleDates = []", canonical)
                    self.assertIn("Checking current class times…", canonical)
                    self.assertNotIn("Browse upcoming class times here", canonical)
                    self.assertNotIn("appointmentDayId=", canonical)
                    self.assertIn("Back to All Courses", canonical)
                    self.assertNotIn("Pilot", canonical)
                    self.assertNotIn("public-selectable offers", canonical.lower())
                self.assertIn(f'var target = "{target}";', redirect)
                self.assertIn("window.location.replace(target + query + hash)", redirect)
                self.assertIn('name="robots" content="noindex"', redirect)

    def test_uscg_cover_page_uses_only_aha_heartsaver_first_aid_cpr_aed_inventory(self):
        configs = block_start_time_selector.load_block_schedule_page_configs()
        uscg = configs["uscg_first_aid_cpr_aed"]
        configured_ids = {option["course_id"] for option in uscg["course_options"]}
        self.assertEqual(configured_ids, {"209809", "329495"})
        excluded_ids = {"344085", "209808", "351632", "251545", "460465", "248288", "248287", "445670", "463743"}
        self.assertTrue(configured_ids.isdisjoint(excluded_ids))
        self.assertFalse(uscg["compare_mode"]["enabled"])
        self.assertIn("Fire Department/public-safety partner", uscg["course_id_notes"]["460465"])

        payload = block_start_time_selector.build_block_schedule_page(uscg)
        self.assertEqual(payload["publicPage"], "docs/courses/uscg-first-aid-cpr-aed.html")
        public_ids = {offer["courseId"] for offer in payload["offers"]}
        self.assertLessEqual(public_ids, configured_ids)
        html = build_bls_block_schedule_pilot.render_html(payload)
        self.assertIn("USCG-Approved First Aid / CPR / AED", html)
        self.assertIn("AHA Heartsaver First Aid CPR AED Total", html)
        self.assertIn("AMERHA-216", html)
        self.assertIn("captain", html)
        self.assertIn("OUPV", html)
        self.assertIn("Master", html)
        self.assertIn("Merchant Mariner Credential", html)
        self.assertIn("online learning plus an in-person skills session", html)
        self.assertNotIn("fully online", html.lower())
        self.assertNotIn("Need First Aid or CPR ASAP", html)
        self.assertNotIn('id="compare-toggle"', html)
        self.assertNotIn('id="show-all-toggle"', html)
        self.assertNotIn("courseId=344085", html)
        self.assertNotIn("courseId=209808", html)
        self.assertNotIn("courseId=351632", html)
        self.assertNotIn("courseId=251545", html)
        self.assertNotIn("courseId=460465", html)
        self.assertNotIn("coastalcprtraining.enrollware.com/enroll?appointmentDayId", html)
        artifact_json = json.dumps(build_bls_block_schedule_pilot.public_selector_availability_payload(payload), ensure_ascii=False)
        if payload["offers"]:
            self.assertIn("courseId=209809", artifact_json)
            self.assertIn("courseId=329495", artifact_json)

    def test_canonical_family_pages_use_customer_facing_selector_template(self):
        pages = ["bls", "acls", "pals", "hsi", "heartsaver"]
        for slug in pages:
            with self.subTest(slug=slug):
                html = (ROOT / "docs" / f"{slug}.html").read_text(encoding="utf-8")
                self.assertIn("Back to All Courses", html)
                self.assertIn('aria-label="Previous course options"', html)
                self.assertIn('aria-label="More course options"', html)
                self.assertIn("function updateCourseRailControls()", html)
                self.assertIn("function scrollCourseRail(direction)", html)
                self.assertIn("rail.classList.toggle('has-overflow', hasOverflow)", html)
                self.assertIn("course.imageUrl", html)
                self.assertNotIn("Schedule Pilot", html)
                self.assertNotIn("Pilot proof", html)
                self.assertNotIn("whole availability blocks", html)
                self.assertNotIn("public-selectable offers", html.lower())
                self.assertNotIn("Public-selectable offers", html)
                self.assertNotIn("offer count", html.lower())
                self.assertNotIn("schedule authority", html.lower())
                self.assertNotIn("artifact", html.lower())

    def test_course_rail_controls_have_accessible_labels_and_overflow_logic(self):
        html = build_bls_block_schedule_pilot.render_html(self.payload)
        self.assertIn('data-course-rail-prev aria-label="Previous course options"', html)
        self.assertIn('data-course-rail-next aria-label="More course options"', html)
        self.assertIn("courseRailList.addEventListener('scroll', updateCourseRailControls", html)
        self.assertIn("rail.classList.toggle('has-overflow', hasOverflow)", html)
        self.assertIn("const tolerance = 4", html)
        self.assertIn("const endTolerance = Math.max(tolerance, Math.min(24, list.clientWidth * 0.06))", html)
        self.assertIn("const atStart = list.scrollLeft <= tolerance", html)
        self.assertIn("const atEnd = list.scrollLeft >= maxScroll - endTolerance", html)
        self.assertIn("previous.disabled = !hasOverflow || atStart", html)
        self.assertIn("next.disabled = !hasOverflow || atEnd", html)
        self.assertIn("scheduleCourseRailUpdate()", html)
        self.assertIn(".course-rail:not(.has-overflow) .rail-arrow", html)
        self.assertIn("list.scrollTo({ left: target, behavior: 'smooth' })", html)
        self.assertIn("padding: 0 52px", html)
        self.assertIn("padding: 0 0 10px", html)
        self.assertIn("top: 56px", html)
        self.assertIn("height: 118px", html)
        self.assertIn("object-fit: contain", html)
        self.assertIn("object-position: center", html)

    def test_final_live_guard_suppresses_july_4_stale_offer_without_live_block(self):
        stale_payload = {
            "pageConfig": {"allowed_course_ids": ["209806"]},
            "counts": {
                "publicSelectableOfferCount": 1,
                "publicSelectableDateCount": 1,
                "publicSelectableStartTimeCount": 1,
                "rejectedOfferCount": 0,
                "wholeBlockPresentedAsClass": False,
            },
            "proof": {"visibleStartLabels": ["8:00 AM"], "availabilityWindowsThatGeneratedOffers": ["08:00-12:00"]},
            "offers": [{
                "date": "2026-07-04",
                "displayDate": "Saturday, July 4, 2026",
                "startTime": "08:00",
                "displayStartTime": "8:00 AM",
                "courseId": "209806",
                "courseName": "AHA BLS Provider",
                "availabilityBlockId": "stale-july-4-block",
                "availabilityWindow": "08:00-12:00",
                "schedulerConsumptionEnd": "10:30",
            }],
            "dates": [{
                "date": "2026-07-04",
                "displayDate": "Saturday, July 4, 2026",
                "startTimes": [{
                    "startTime": "08:00",
                    "displayStartTime": "8:00 AM",
                    "courses": [],
                }],
            }],
        }
        original = block_start_time_selector.current_public_live_block_index
        block_start_time_selector.current_public_live_block_index = lambda: {
            "current-july-5-block": {
                "start": datetime(2026, 7, 5, 8, 0),
                "end": datetime(2026, 7, 5, 12, 0),
                "block": {},
            }
        }
        try:
            guarded = block_start_time_selector.apply_final_live_availability_guard(stale_payload)
        finally:
            block_start_time_selector.current_public_live_block_index = original
        self.assertEqual(guarded["offers"], [])
        self.assertEqual(guarded["dates"], [])
        self.assertEqual(guarded["counts"]["publicSelectableOfferCount"], 0)
        self.assertEqual(guarded["liveAvailabilityGuard"]["suppressedDates"], ["2026-07-04"])
        self.assertEqual(
            guarded["liveAvailabilityGuard"]["suppressedStaleOrOrphanedOffers"][0]["reason"],
            "source_availability_block_missing_from_current_live_snapshot",
        )

    def test_public_live_windows_allow_approved_inverse_sources_only(self):
        live_payload = {
            "generated_at": "2026-07-02T12:00:00-04:00",
            "availability_blocks": [
                {
                    "availability_status": "available",
                    "inverse_generated": True,
                    "source_calendar_id": "brian_do_not_schedule",
                    "source_event_id": "approved-gap",
                    "instructor_name": "Brian Ennis",
                    "person_id": "instructor_24057895173",
                    "date": "2026-07-04",
                    "end_date": "2026-07-04",
                    "start_datetime": "2026-07-04T08:00:00",
                    "end_datetime": "2026-07-04T12:00:00",
                    "start_time": "08:00",
                    "end_time": "12:00",
                    "location_name": "NC - Wilmington: 4018 Shipyard Blvd @ 910CPR's Office",
                    "allowed_course_families": ["BLS"],
                    "source_type": "inverse_google_calendar",
                },
                {
                    "availability_status": "available",
                    "inverse_generated": True,
                    "source_calendar_id": "unapproved_calendar",
                    "source_event_id": "unapproved-gap",
                    "instructor_name": "Brian Ennis",
                    "person_id": "instructor_24057895173",
                    "date": "2026-07-05",
                    "end_date": "2026-07-05",
                    "start_datetime": "2026-07-05T08:00:00",
                    "end_datetime": "2026-07-05T12:00:00",
                    "start_time": "08:00",
                    "end_time": "12:00",
                    "location_name": "NC - Wilmington: 4018 Shipyard Blvd @ 910CPR's Office",
                    "allowed_course_families": ["BLS"],
                    "source_type": "inverse_google_calendar",
                },
            ],
        }
        windows, stats = block_start_time_selector.selected_public_page_live_windows(live_payload, {})
        self.assertEqual([window["source_availability_window"] for window in windows], ["approved-gap"])
        self.assertEqual(stats["approved_inverse_blocks_used_count"], 1)
        self.assertEqual(stats["unapproved_inverse_blocks_suppressed_count"], 1)
        self.assertEqual(
            stats["suppressed_available_blocks"][0]["reason"],
            "inverse_generated_availability_source_not_approved_for_public_page",
        )

    def test_missing_live_calendar_snapshot_fails_closed(self):
        original_path = block_start_time_selector.LIVE_AVAILABILITY_PATH
        block_start_time_selector.LIVE_AVAILABILITY_PATH = ROOT / "data" / "audit" / "missing_live_snapshot_for_test.json"
        try:
            with self.assertRaises(block_start_time_selector.BlockSelectorInputError):
                block_start_time_selector.require_current_live_availability_snapshot()
        finally:
            block_start_time_selector.LIVE_AVAILABILITY_PATH = original_path

    def test_stale_live_calendar_snapshot_fails_closed(self):
        with self.assertRaises(block_start_time_selector.BlockSelectorInputError):
            original_read = block_start_time_selector.read_required_json
            block_start_time_selector.read_required_json = lambda _path: {
                "generated_at": "2026-07-01T23:59:00-04:00",
                "availability_blocks": [],
            }
            try:
                block_start_time_selector.require_current_live_availability_snapshot()
            finally:
                block_start_time_selector.read_required_json = original_read

    def test_malformed_blocked_calendar_occupancy_fails_closed(self):
        malformed = {
            "availability_blocks": [{
                "availability_status": "blocked",
                "source_event_id": "malformed-block",
                "instructor_name": "Brian Ennis",
                "location_name": "NC - Wilmington: 4018 Shipyard Blvd @ 910CPR's Office",
                "date": "2026-07-04",
                "start_time": "not-a-time",
                "end_time": "21:00",
            }]
        }
        with self.assertRaises(block_start_time_selector.BlockSelectorInputError):
            block_start_time_selector.normalize_live_calendar_block_occupancy(malformed)

    def test_blocked_calendar_occupancy_without_instructor_or_location_fails_closed(self):
        unsafe = {
            "availability_blocks": [{
                "availability_status": "blocked",
                "source_event_id": "unknown-resource-block",
                "start_datetime": "2026-07-04T15:00:00-04:00",
                "end_datetime": "2026-07-04T21:00:00-04:00",
            }]
        }
        with self.assertRaises(block_start_time_selector.BlockSelectorInputError):
            block_start_time_selector.normalize_live_calendar_block_occupancy(unsafe)

    def test_valid_fresh_occupancy_allows_non_conflicting_hsi_offer(self):
        live_payload = {
            "availability_blocks": [{
                "availability_status": "blocked",
                "source_event_id": "valid-block",
                "instructor_name": "Brian Ennis",
                "location_name": "NC - Wilmington: 4018 Shipyard Blvd @ 910CPR's Office",
                "start_datetime": "2026-07-04T15:00:00-04:00",
                "end_datetime": "2026-07-04T21:00:00-04:00",
            }]
        }
        occupancy = block_start_time_selector.build_occupancy(
            {
                "sessions_current": {"sessions": []},
                "schedule_future": {"sessions": []},
                "live_availability_snapshot": live_payload,
                "location_resource_map": block_start_time_selector.read_required_json(block_start_time_selector.LOCATION_RESOURCE_MAP_PATH),
            },
            {},
        )
        conflict, reason = block_start_time_selector.generate_dynamic_offers.has_conflict(
            datetime(2026, 7, 4, 21, 0),
            datetime(2026, 7, 4, 21, 45),
            occupancy,
            ":: Wilmington; Shipyard Blvd",
            {"display_name": "Brian Ennis"},
        )
        self.assertFalse(conflict, reason)


if __name__ == "__main__":
    unittest.main()
