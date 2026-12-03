from __future__ import annotations

import json
import ssl
import urllib.error
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

from scripts.build_sessions_current import (
    build_sessions_from_enrollware_ical,
    build_session_from_ical_event,
    decode_ical_bytes,
    enrollment_page_unavailable_reason,
    enrollware_tls_context,
    fetch_ical_text,
    fetch_enrollment_page_text,
    load_course_map,
    parse_ical_events,
)


class EnrollwareIcalImportTests(unittest.TestCase):
    def test_enrollware_context_requires_certificate_and_hostname_verification(self) -> None:
        context = enrollware_tls_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreater(context.cert_store_stats()["x509_ca"], 0)

    def test_feed_and_registration_read_use_verified_context(self) -> None:
        for reader in (fetch_ical_text, fetch_enrollment_page_text):
            with self.subTest(reader=reader.__name__):
                response = MagicMock()
                response.__enter__.return_value.read.return_value = b"verified content"
                with patch("scripts.build_sessions_current.urllib.request.urlopen", return_value=response) as fetch:
                    self.assertEqual(reader("https://www.enrollware.com/test"), "verified content")
                context = fetch.call_args.kwargs["context"]
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertTrue(context.check_hostname)

    def test_certificate_failure_is_not_retried_without_verification(self) -> None:
        failure = urllib.error.URLError(ssl.SSLCertVerificationError("expired certificate"))
        for reader in (fetch_ical_text, fetch_enrollment_page_text):
            with self.subTest(reader=reader.__name__):
                with patch("scripts.build_sessions_current.urllib.request.urlopen", side_effect=failure) as fetch:
                    with self.assertRaises(urllib.error.URLError):
                        reader("https://www.enrollware.com/test")
                self.assertEqual(fetch.call_count, 1)

    def test_feed_retry_reads_a_fresh_response_after_body_timeout(self) -> None:
        timed_out = MagicMock()
        timed_out.__enter__.return_value.read.side_effect = TimeoutError("read timed out")
        fresh = MagicMock()
        fresh.__enter__.return_value.read.return_value = b"BEGIN:VCALENDAR"
        with patch("scripts.build_sessions_current.urllib.request.urlopen", side_effect=[timed_out, fresh]) as fetch:
            with patch("scripts.build_sessions_current.time.sleep") as backoff:
                self.assertEqual(fetch_ical_text("https://www.enrollware.com/test"), "BEGIN:VCALENDAR")
        self.assertEqual([call.kwargs["timeout"] for call in fetch.call_args_list], [15, 45])
        self.assertIs(fetch.call_args_list[0].kwargs["context"], fetch.call_args_list[1].kwargs["context"])
        backoff.assert_called_once_with(1)

    def test_feed_retry_exhaustion_and_http_forbidden_fail_closed(self) -> None:
        for error, attempts in (
            (urllib.error.URLError(TimeoutError("timed out")), 2),
            (urllib.error.HTTPError("https://www.enrollware.com/test", 403, "Forbidden", {}, None), 1),
        ):
            with self.subTest(attempts=attempts):
                with patch("scripts.build_sessions_current.urllib.request.urlopen", side_effect=error) as fetch:
                    with patch("scripts.build_sessions_current.time.sleep"):
                        with self.assertRaises(urllib.error.URLError):
                            fetch_ical_text("https://www.enrollware.com/test")
                self.assertEqual(fetch.call_count, attempts)

    def test_decode_ical_bytes_preserves_cp1252_registered_mark(self) -> None:
        raw = b"SUMMARY:AHA Heartsaver\xae CPR AED Online\r\n"

        text = decode_ical_bytes(raw)

        self.assertIn("Heartsaver® CPR AED Online", text)
        self.assertNotIn("Heartsaver�", text)

    def test_enrollment_page_unavailable_reason_detects_closed_and_full_classes(self) -> None:
        self.assertEqual(
            "enrollware_registration_closed",
            enrollment_page_unavailable_reason("<html>Registration for this class is closed.</html>"),
        )
        self.assertEqual(
            "enrollware_class_full",
            enrollment_page_unavailable_reason("<html>This class is currently full.</html>"),
        )
        self.assertIsNone(enrollment_page_unavailable_reason("<html><button>Register</button></html>"))

    def test_ical_import_retains_closed_and_full_classes_with_direct_booking_disabled(self) -> None:
        ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:closed-class
SUMMARY:AHA BLS Provider (Initial)
DESCRIPTION:Instructors:\\nBrian Ennis (lead)
DTSTART:20260701T130000Z
DTEND:20260701T150000Z
LOCATION:NC - Wilmington: 4018 Shipyard Blvd\\; Room B @ 910CPR's Office
URL:https://coastalcprtraining.enrollware.com/enroll?id=111
END:VEVENT
BEGIN:VEVENT
UID:full-class
SUMMARY:AHA BLS Provider (Initial)
DESCRIPTION:Instructors:\\nBrian Ennis (lead)
DTSTART:20260702T130000Z
DTEND:20260702T150000Z
LOCATION:NC - Wilmington: 4018 Shipyard Blvd\\; Room B @ 910CPR's Office
URL:https://coastalcprtraining.enrollware.com/enroll?id=222
END:VEVENT
END:VCALENDAR
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "data" / "sessions_current.json"
            audit = root / "data" / "audit"
            repo_root = Path(__file__).resolve().parents[1]
            course_map = load_course_map(repo_root, "data/config/course_map.json")

            def page_for_url(url: str) -> str:
                if url.endswith("111"):
                    return "Registration for this class is closed."
                if url.endswith("222"):
                    return "This class is currently full."
                return "Register"

            with patch("scripts.build_sessions_current.fetch_ical_text", return_value=ics), patch(
                "scripts.build_sessions_current.fetch_enrollment_page_text",
                side_effect=page_for_url,
            ):
                build_sessions_from_enrollware_ical(
                    repo_root=root,
                    ical_url="https://example.test/calendar.ics",
                    output_path=output,
                    audit_dir=audit,
                    course_map=course_map,
                )

            payload = json_load(output)
            sessions = {session["session_id"]: session for session in payload["sessions"]}
            self.assertEqual({"closed-class", "full-class"}, set(sessions))
            self.assertEqual("closed", sessions["closed-class"]["status"]["registration_status"])
            self.assertEqual("full", sessions["full-class"]["status"]["registration_status"])
            self.assertIs(False, sessions["closed-class"]["status"]["public_direct_booking"])
            self.assertIs(False, sessions["full-class"]["status"]["public_direct_booking"])

    def test_unavailable_registration_filter_does_not_hard_code_stale_session_ids(self) -> None:
        source = (Path(__file__).resolve().parents[1] / "scripts" / "build_sessions_current.py").read_text(encoding="utf-8")
        self.assertNotIn("12774086", source)
        self.assertNotIn("12774096", source)

    def test_parse_ical_event_and_build_session(self) -> None:
        ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:12774257
SUMMARY:AHA BLS Provider (Initial)
DESCRIPTION:Instructors:\\nBrian Ennis (lead)\\n\\nDirections:\\nPublic office directions
DTSTART:20260701T130000Z
DTEND:20260701T150000Z
LOCATION:NC - Wilmington: 4018 Shipyard Blvd\\; Room B @ 910CPR's Office
URL:https://coastalcprtraining.enrollware.com/enroll?id=12774257
END:VEVENT
END:VCALENDAR
"""
        events = parse_ical_events(ics)
        self.assertEqual(len(events), 1)

        repo_root = Path(__file__).resolve().parents[1]
        course_map = load_course_map(repo_root, "data/config/course_map.json")
        session = build_session_from_ical_event(
            events[0],
            datetime(2026, 6, 22, tzinfo=ZoneInfo("America/New_York")).isoformat(),
            course_map,
        )

        self.assertIsNotNone(session)
        assert session is not None
        self.assertEqual(session["session_id"], "12774257")
        self.assertEqual(session["source"], "enrollware_ical")
        self.assertEqual(session["status"]["source_of_truth"], "enrollware_ical")
        self.assertEqual(session["commerce"]["registration_url"], "https://coastalcprtraining.enrollware.com/enroll?id=12774257")
        self.assertEqual(session["staffing"]["lead_instructor_name"], "Brian Ennis")
        self.assertEqual(session["course"]["course_id"], "209806")
        self.assertEqual(session["mapping_status"], "mapped")

    def test_folded_ical_lines_are_unfolded(self) -> None:
        ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:abc123
SUMMARY:HSI BLS and Adult First Aid | Blended Learning
DESCRIPTION:Instructors:\\nBrian Ennis (lead)\\n\\nDirections:\\nLine one
 continued line
DTSTART:20260702T120000Z
DTEND:20260702T130000Z
LOCATION:NC - Wilmington: 4018 Shipyard Blvd
URL:https://coastalcprtraining.enrollware.com/enroll?id=999999
END:VEVENT
END:VCALENDAR
"""
        events = parse_ical_events(ics)
        self.assertEqual(len(events), 1)
        self.assertIn("continued line", events[0]["description"])

    def test_zero_duration_appointment_event_infers_scheduler_consumption_end(self) -> None:
        ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:13740038
SUMMARY:AHA Heartsaver® CPR AED Online
DESCRIPTION:Instructors:\\nBrian Ennis (lead)
DTSTART:20260713T193000Z
DTEND:20260713T193000Z
LOCATION:NC - Wilmington: 4018 Shipyard Blvd\\; Room B @ 910CPR's Office
URL:https://coastalcprtraining.enrollware.com/enroll?id=13740038
END:VEVENT
END:VCALENDAR
"""
        events = parse_ical_events(ics)
        repo_root = Path(__file__).resolve().parents[1]
        course_map = load_course_map(repo_root, "data/config/course_map.json")
        session = build_session_from_ical_event(
            events[0],
            datetime(2026, 7, 9, tzinfo=ZoneInfo("America/New_York")).isoformat(),
            course_map,
        )

        self.assertIsNotNone(session)
        assert session is not None
        self.assertEqual(session["session_id"], "13740038")
        self.assertEqual(session["course"]["course_id"], "209808")
        self.assertEqual(session["start"], "2026-07-13T15:30:00-04:00")
        self.assertEqual(session["end"], "2026-07-13T17:30:00-04:00")
        self.assertEqual(
            session["timing"]["end_inference_reason"],
            "inferred_from_course_consumption_rule_for_zero_duration_ical_event",
        )
        self.assertEqual(session["timing"]["inferred_scheduler_consumption_minutes"], 120)

def json_load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

class HistoricalArcTitleTests(unittest.TestCase):
    def test_existing_arc_blended_alias_resolves_zero_duration_without_dropping_session(self):
        root=Path(__file__).resolve().parents[1]
        event=dict(uid="13880764",summary="ARC Adult CPR AED - Blended",
                   dtstart="2026-08-10T09:30:00-04:00",dtend="2026-08-10T09:30:00-04:00",
                   url="https://coastalcprtraining.enrollware.com/enroll?id=13880764")
        session=build_session_from_ical_event(event,"2026-10-07T08:00:00-04:00",load_course_map(root,"data/config/course_map.json"))
        self.assertEqual(session['session_id'],'13880764')
        self.assertEqual(session['course']['course_id'],'372258')
        self.assertEqual(session['end'],'2026-08-10T10:15:00-04:00')
        self.assertEqual(session['timing']['end_inference_reason'],'inferred_from_course_consumption_rule_for_zero_duration_ical_event')
