from __future__ import annotations

import unittest
from unittest.mock import patch

from scripts import build_slug_hubs


class PediatricLegacyInquiryTest(unittest.TestCase):
    page = {"slug": "heartsaver"}
    tab = {
        "id": "hs-pediatric-bl",
        "label": "Pediatric First Aid",
        "full_schedule_url": "/heartsaver.html",
        "full_schedule_label": "Heartsaver",
    }
    offer = {
        "hub_slug": "heartsaver",
        "tab_ids": ["hs-pediatric-bl"],
        "course_id": "251545",
        "course_title": "AHA Heartsaver Pediatric First Aid CPR AED Online",
        "start_datetime": "2026-12-11T08:30:00-05:00",
        "end_datetime": "2026-12-11T09:15:00-05:00",
        "appointment_registration_url": (
            "https://coastalcprtraining.enrollware.com/enroll?"
            "appointmentDayId=260843&startTime=8%3A30%20AM&courseId=251545"
        ),
    }

    def test_legacy_offers_leave_one_honest_inquiry(self):
        body = build_slug_hubs.render_tab_panel(
            self.page, self.tab, [], active=False, group_mode=False,
            appointment_seed_offers=[self.offer, self.offer],
        )
        self.assertNotIn("enrollware.com", body)
        self.assertNotIn("08:30", body)
        self.assertNotIn("Book This Class", body)
        self.assertNotIn("more dates available", body)
        self.assertIn('data-inquiry-only="true"', body)
        self.assertEqual(body.count("mailto:brian@910cpr.com"), 1)
        self.assertIn("not%20a%20reservation", body)

    def test_existing_verified_options_are_not_filtered_by_legacy_course_id(self):
        native_session = {
            "start_at": "2026-12-12T07:30:00-05:00",
            "registration_url": "/register/?session=verified",
        }
        with patch.object(build_slug_hubs, "render_curated_offers_section", return_value=""), patch.object(
            build_slug_hubs, "render_inventory_section", return_value="VERIFIED INVENTORY"
        ) as inventory:
            body = build_slug_hubs.render_tab_panel(
                self.page, self.tab, [native_session], active=False, group_mode=False,
                appointment_seed_offers=[self.offer],
            )
        self.assertEqual(inventory.call_args.args[2], [native_session])
        self.assertIn("VERIFIED INVENTORY", body)
        self.assertNotIn("data-inquiry-only", body)
        self.assertNotIn("enrollware.com", body)

    def test_other_tabs_do_not_switch_to_the_pediatric_inquiry(self):
        with patch.object(build_slug_hubs, "render_empty_state", return_value="EXISTING EMPTY STATE"):
            body = build_slug_hubs.render_tab_panel(
                self.page, {**self.tab, "id": "hs-pediatric-ip"}, [], active=False, group_mode=False
            )
        self.assertIn("EXISTING EMPTY STATE", body)
        self.assertNotIn("data-inquiry-only", body)
        self.assertNotIn("Online + Skills", body)
