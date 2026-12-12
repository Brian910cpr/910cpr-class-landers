"""Regression: legacy ACLS/PALS alternatives are not confirmed classes."""
import unittest

from scripts.block_start_time_selector import seated_class_selector_offers


def source(course, status, **extra):
    return {
        "course_id": course,
        "session_id": f"fixture-{course}",
        "start_at": "2026-12-22T14:00:00-05:00",
        "end_at": "2026-12-22T18:00:00-05:00",
        "session_status": "active",
        "registration_status": "open",
        "registration_url": "https://legacy.example.test/registration",
        "demand_status": status,
        **extra,
    }


def visible(*rows):
    return seated_class_selector_offers(
        schedule_future_payload={"sessions": list(rows)},
        selected_courses=[],
        selected_course_ids={row["course_id"] for row in rows},
        course_rules={},
    )


class AdvancedSeatedOffersTest(unittest.TestCase):
    def test_unmatched_advanced_rows_are_not_scheduled_classes(self):
        orphans = [source(course, "missing_canonical_session")
                   for course in ("241108", "209818", "209805", "251496")]
        self.assertEqual(visible(*orphans), [])

    def test_existing_seat_without_a_published_count_is_preserved(self):
        actual = source(
            "209818", "external_reconciliation_required",
            canonical_session_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            start_at="2026-12-17T14:00:00-05:00",
            end_at="2026-12-17T18:00:00-05:00",
            count_available=False,
            public_request_only=True,
            registration_url=None,
        )
        result = visible(actual)
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]["date"], result[0]["startTime"]), ("2026-12-17", "14:00"))
        self.assertEqual(result[0]["registrationUrl"], "")

    def test_reconciled_unknown_count_with_legacy_metadata_survives_orphan_filter(self):
        # Preserve a real canonical identity even when its seat count is
        # unknown. The shared public action resolver, not this DTO, controls
        # admission to registration or a request-only action.
        actual = source(
            "209818", "external_reconciliation_required",
            canonical_session_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            count_available=False,
        )
        orphan = source("241108", "missing_canonical_session")
        result = visible(actual, orphan)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["courseId"], "209818")
        self.assertEqual(result[0]["offerType"], "seated_class")
        self.assertEqual(result[0]["registrationUrl"], actual["registration_url"])

    def test_unrelated_bls_source_is_unchanged(self):
        self.assertEqual(len(visible(source("359474", "missing_canonical_session"))), 1)

    def test_closed_advanced_record_stays_hidden(self):
        row = source("209818", "external_reconciliation_required",
                     canonical_session_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                     registration_status="closed")
        self.assertEqual(visible(row), [])


if __name__ == "__main__":
    unittest.main()
