from __future__ import annotations

import json
import hashlib
import html
import re
import ssl
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_TZ = ZoneInfo("America/New_York")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import generate_dynamic_offers
from scripts.anchor_state import anchor_promotion_reason
from scripts.apply_anchor_policy import apply_demand_projection, resolve_selector_payload
from scripts.canonical_scheduling_demand import exclude_retired_session_sources, load_publication_demand
from scripts.build_seed_appointment_url_preview import (
    active_containers,
    build_registration_url,
    matching_container,
)
from scripts.public_class_eligibility import is_public_class_location


AUDIT_DIR = ROOT / "data" / "audit"
COURSE_RULES_PATH = ROOT / "data" / "inventory" / "course_consumption_rules.json"
COURSE_CATALOG_PATH = ROOT / "data" / "config" / "course_catalog.json"
PEOPLE_CATALOG_PATH = ROOT / "data" / "config" / "people_catalog.json"
LOCATION_RESOURCE_MAP_PATH = ROOT / "data" / "config" / "location_resource_map.json"
APPOINTMENT_CONTAINERS_PATH = ROOT / "data" / "inventory" / "appointment_containers.json"
PUBLIC_LOCATION_POLICY_PATH = ROOT / "data" / "config" / "public_location_policy.json"
PUBLIC_OFFER_POLICY_PATH = ROOT / "data" / "config" / "public_offer_policy.json"
BLOCK_SCHEDULE_PAGES_PATH = ROOT / "data" / "config" / "block_schedule_pages.json"
LIVE_AVAILABILITY_PATH = AUDIT_DIR / "live_availability_snapshot_preview.json"
LEGACY_AVAILABILITY_PATH = ROOT / "data" / "inventory" / "instructor_availability.json"
SESSIONS_CURRENT_PATH = ROOT / "data" / "sessions_current.json"
SCHEDULE_FUTURE_PATH = ROOT / "docs" / "data" / "schedule_future.json"

BLS_PILOT_COURSE_IDS = ("209806", "359474", "210549")
START_STEP_MINUTES = 30
AS_OF_DATE = date(2026, 7, 2)
UNKNOWN = "UNKNOWN"
APPROVED_INVERSE_AVAILABILITY_SOURCE_CALENDAR_IDS = {"brian_do_not_schedule"}
ENROLLWARE_APPOINTMENT_TIMES_ENDPOINT = (
    "https://coastalcprtraining.enrollware.com/reg/appointment.aspx/GetAvailableAppointmentTimes"
)


class BlockSelectorInputError(RuntimeError):
    pass


def read_required_json(path: Path) -> Any:
    if not path.exists():
        raise BlockSelectorInputError(f"Required real input is missing: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BlockSelectorInputError(f"Required real input is invalid JSON: {path} ({exc})") from exc


def clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def normalize_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", clean_text(value).lower()).strip("_")


def parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (parsed.astimezone(PUBLIC_TZ) if parsed.tzinfo else parsed).replace(tzinfo=None)
    except ValueError:
        return None


def selector_reference_datetime(now: datetime | None = None) -> datetime:
    return (now or datetime.now(PUBLIC_TZ)).astimezone(PUBLIC_TZ).replace(tzinfo=None)


def display_time(value: datetime) -> str:
    return value.strftime("%I:%M %p").lstrip("0")


def display_date(value: str) -> str:
    parsed = date.fromisoformat(value)
    return parsed.strftime("%A, %B %-d, %Y") if sys.platform != "win32" else parsed.strftime("%A, %B %#d, %Y")


def course_rules_by_id(payload: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
        raise BlockSelectorInputError(f"{COURSE_RULES_PATH} must contain a rules list")
    defaults = payload.get("defaults", {}) if isinstance(payload.get("defaults"), dict) else {}
    rules: dict[str, dict[str, Any]] = {}
    for raw_rule in payload["rules"]:
        if not isinstance(raw_rule, dict):
            continue
        rule = {**defaults, **raw_rule}
        course_id = clean_text(rule.get("course_id"))
        if not course_id:
            continue
        duration = int(rule.get("duration_minutes") or 0)
        setup = int(rule.get("setup_buffer_minutes") or 0)
        cleanup = int(rule.get("cleanup_buffer_minutes") or 0)
        minimum = int(rule.get("minimum_reservation_block_minutes") or 0)
        rules[course_id] = {
            **rule,
            "course_id": course_id,
            "duration_minutes": duration,
            "setup_buffer_minutes": setup,
            "cleanup_buffer_minutes": cleanup,
            "scheduler_consumption_minutes": max(duration + setup + cleanup, minimum),
            "minimum_reservation_block_minutes": minimum,
        }
    return rules


def courses_by_id(payload: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("courses"), list):
        raise BlockSelectorInputError(f"{COURSE_CATALOG_PATH} must contain a courses list")
    return {
        str(course.get("course_id")): course
        for course in payload["courses"]
        if isinstance(course, dict) and course.get("course_id")
    }


def people_lookup(payload: Any) -> dict[str, dict[str, Any]]:
    people = generate_dynamic_offers.scheduler_enabled_people(payload)
    return generate_dynamic_offers.people_lookup(people)


def load_selected_windows(loaded: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    windows, stats = generate_dynamic_offers.selected_availability_windows(loaded)
    if not windows:
        raise BlockSelectorInputError("No Google Calendar instructor availability blocks were found; legacy fallback is disabled")
    return windows, stats


def live_snapshot_generated_at(payload: dict[str, Any]) -> datetime | None:
    generated_at = payload.get("generated_at") or payload.get("generatedAt")
    return parse_dt(generated_at)


def require_current_live_availability_snapshot() -> dict[str, Any]:
    payload = read_required_json(LIVE_AVAILABILITY_PATH)
    if not isinstance(payload, dict):
        raise BlockSelectorInputError(f"{LIVE_AVAILABILITY_PATH} must contain a JSON object")
    generated_at = live_snapshot_generated_at(payload)
    if not generated_at:
        raise BlockSelectorInputError(f"{LIVE_AVAILABILITY_PATH} is missing a valid generated_at timestamp")
    if generated_at.date() < AS_OF_DATE:
        raise BlockSelectorInputError(
            f"{LIVE_AVAILABILITY_PATH} is stale: generated_at={generated_at.isoformat()} "
            f"is before required as-of date {AS_OF_DATE.isoformat()}. "
            "Run python -m scripts.export_calendar_snapshots and python -m scripts.build_live_availability_snapshot."
        )
    return payload


def live_snapshot_block_id(window: dict[str, Any], index: int) -> str:
    return clean_text(window.get("source_event_id") or window.get("source_availability_window") or f"live_availability_snapshot[{index}]")


def selected_public_page_live_windows(live_payload: dict[str, Any], location_resource_map: Any, *, strict_source_identity=False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_blocks = generate_dynamic_offers.availability_windows(live_payload)
    selected: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    approved_inverse_used: list[dict[str, Any]] = []
    seen_source_ids = set()
    for index, window in enumerate(raw_blocks, start=1):
        if not generate_dynamic_offers.valid_available_window(window):
            # In restricted proof, malformed eligible source rows are missing
            # evidence, not a smaller denominator. Ordinary publication is unchanged.
            if (strict_source_identity and window.get("availability_status") == "available"
                    and window.get("source_type") in {"google_calendar", "inverse_google_calendar"}
                    and (window.get("inverse_generated") is not True or clean_text(window.get("source_calendar_id"))
                         in APPROVED_INVERSE_AVAILABILITY_SOURCE_CALENDAR_IDS)):
                raise BlockSelectorInputError("Invalid eligible raw availability window bounds")
            continue
        block_id = live_snapshot_block_id(window, index)
        if window.get('source_type') not in {'google_calendar', 'inverse_google_calendar'}:
            suppressed.append({'sourceAvailabilityBlockId': block_id,
                               'reason': 'instructor_availability_requires_google_calendar'})
            continue
        source_calendar_id = clean_text(window.get("source_calendar_id"))
        inverse_generated = window.get("inverse_generated") is True
        if inverse_generated and source_calendar_id not in APPROVED_INVERSE_AVAILABILITY_SOURCE_CALENDAR_IDS:
            suppressed.append({
                "date": window.get("date"),
                "startTime": window.get("start_time"),
                "endTime": window.get("end_time"),
                "sourceAvailabilityBlockId": block_id,
                "sourceCalendarId": source_calendar_id,
                "reason": "inverse_generated_availability_source_not_approved_for_public_page",
            })
            continue
        if inverse_generated:
            approved_inverse_used.append({
                "date": window.get("date"),
                "startTime": window.get("start_time"),
                "endTime": window.get("end_time"),
                "sourceAvailabilityBlockId": block_id,
                "sourceCalendarId": source_calendar_id,
                "reason": "approved_inverse_generated_availability_source",
            })
        if strict_source_identity:
            source_id = clean_text(window.get("source_event_id") or window.get("source_availability_window"))
            if not source_id or source_id in seen_source_ids:
                raise BlockSelectorInputError("Missing or duplicate eligible availability source identity")
            seen_source_ids.add(source_id)
            block_id = source_id
        normalized = generate_dynamic_offers.normalize_live_availability_window(window, index, location_resource_map)
        normalized["source_availability_window"] = block_id
        normalized["approved_inverse_generated"] = inverse_generated
        normalized["source_live_availability_block"] = {
            "sourceAvailabilityBlockId": block_id,
            "date": window.get("date"),
            "startDateTime": window.get("start_datetime"),
            "endDateTime": window.get("end_datetime"),
            "instructor": window.get("instructor_name"),
            "location": window.get("location_name"),
            "sourceCalendarId": window.get("source_calendar_id"),
            "sourceType": window.get("source_type"),
            "inverseGenerated": inverse_generated,
            "approvedInverseGenerated": inverse_generated,
        }
        selected.append(normalized)
    stats = {
        "availability_source_used": "live_availability_snapshot",
        "availability_fallback_used": False,
        "available_blocks_read": len(selected),
        "live_available_blocks_read": len(selected),
        "legacy_available_blocks_read": 0,
        "availability_source_reason": "strict_current_live_snapshot_public_page",
        "suppressed_available_blocks_read": len(suppressed),
        "suppressed_available_block_dates": sorted({str(item["date"]) for item in suppressed if item.get("date")}),
        "suppressed_available_blocks": suppressed[:500],
        "approved_inverse_blocks_used": approved_inverse_used[:500],
        "approved_inverse_blocks_used_count": len(approved_inverse_used),
        "unapproved_inverse_blocks_suppressed_count": len(suppressed),
        "approved_inverse_source_calendar_ids": sorted(APPROVED_INVERSE_AVAILABILITY_SOURCE_CALENDAR_IDS),
    }
    return selected, stats


def current_public_live_block_index() -> dict[str, dict[str, Any]]:
    location_resource_map = read_required_json(LOCATION_RESOURCE_MAP_PATH)
    live_payload = require_current_live_availability_snapshot()
    windows, _stats = selected_public_page_live_windows(live_payload, location_resource_map)
    out: dict[str, dict[str, Any]] = {}
    for window in windows:
        block_id = clean_text(window.get("source_availability_window"))
        if not block_id:
            continue
        start, end = window_datetimes(window)
        out[block_id] = {
            "block": window,
            "start": start,
            "end": end,
        }
    return out


def rebuild_payload_dates(payload: dict[str, Any]) -> list[dict[str, Any]]:
    page_config = payload.get("pageConfig", {})
    allowed_course_ids = [
        clean_text(item)
        for item in page_config.get("allowed_course_ids", [])
        if clean_text(item)
    ]
    if not allowed_course_ids:
        allowed_course_ids = sorted({clean_text(offer.get("courseId")) for offer in payload.get("offers", []) if clean_text(offer.get("courseId"))})
    grouped_dates: dict[str, dict[str, Any]] = {}
    for offer in payload.get("offers", []):
        date_group = grouped_dates.setdefault(
            offer["date"],
            {"date": offer["date"], "displayDate": offer["displayDate"], "startTimes": {}},
        )
        start_group = date_group["startTimes"].setdefault(
            offer["startTime"],
            {"startTime": offer["startTime"], "displayStartTime": offer["displayStartTime"], "courses": []},
        )
        start_group["courses"].append(offer)

    dates = []
    for date_group in grouped_dates.values():
        start_times = []
        for start_group in date_group["startTimes"].values():
            start_group["courses"].sort(
                key=lambda item: (
                    allowed_course_ids.index(item["courseId"]) if item["courseId"] in allowed_course_ids else 999,
                    item["courseName"],
                )
            )
            start_times.append(start_group)
        start_times.sort(key=lambda item: item["startTime"])
        dates.append({**date_group, "startTimes": start_times})
    dates.sort(key=lambda item: item["date"])
    return dates


def canonical_packet_fingerprint(packet: dict[str, Any]) -> str:
    """Bind protected replay to the exact validated canonical source generation."""
    return hashlib.sha256(json.dumps(packet, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode("utf-8")).hexdigest()


def protected_replay_offer_fingerprint(payload: dict[str, Any]) -> str:
    """Detect changes to the in-memory publisher result, not hosted route authority."""
    return canonical_packet_fingerprint({"offers": payload.get("offers", []),
                                         "dates": payload.get("dates", [])})


def apply_final_live_availability_guard(payload: dict[str, Any]) -> dict[str, Any]:
    if payload.get("protectedOperationalReplayOnly"):
        expected = payload.get("protectedCanonicalPacketFingerprint")
        if not expected or canonical_packet_fingerprint(load_publication_demand(ROOT)) != expected:
            # Reject the entire replay, including seated and nonseated routes.
            # Do not turn an inconsistent input into an empty publishable artifact.
            raise BlockSelectorInputError("Protected replay canonical generation changed or missing")
        admitted = payload.get("protectedPublishedOfferFingerprint")
        if not admitted or protected_replay_offer_fingerprint(payload) != admitted:
            raise BlockSelectorInputError("Protected replay publisher output changed or missing")
    live_blocks = current_public_live_block_index()
    kept: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    for offer in payload.get("offers", []):
        if clean_text(offer.get("offerType")) == "seated_class":
            kept.append(offer)
            continue
        block_id = clean_text(offer.get("availabilityBlockId"))
        block = live_blocks.get(block_id)
        start = parse_dt(f"{offer.get('date')}T{offer.get('startTime')}")
        consumption_end = parse_dt(offer.get("occupiedUntil")) if offer.get("occupiedUntil") else parse_dt(f"{offer.get('date')}T{offer.get('schedulerConsumptionEnd')}")
        reason = ""
        if not block:
            reason = "source_availability_block_missing_from_current_live_snapshot"
        elif not start or not consumption_end:
            reason = "invalid_offer_consumption_window"
        elif start < block["start"] or consumption_end > block["end"]:
            reason = "offer_consumption_window_no_longer_fits_current_live_block"
        if reason:
            suppressed.append({
                "date": offer.get("date"),
                "startTime": offer.get("startTime"),
                "courseId": offer.get("courseId"),
                "courseName": offer.get("courseName"),
                "sourceAvailabilityBlockId": block_id,
                "availabilityWindow": offer.get("availabilityWindow"),
                "reason": reason,
            })
        else:
            kept.append(offer)

    if not suppressed:
        payload.setdefault("liveAvailabilityGuard", {})
        payload["liveAvailabilityGuard"].update({
            "enabled": True,
            "renderedDates": sorted({offer["date"] for offer in kept}),
            "sourceBlocksUsed": sorted({clean_text(offer.get("availabilityBlockId")) for offer in kept if clean_text(offer.get("availabilityBlockId"))}),
            "suppressedStaleOrOrphanedOffers": [],
            "suppressedDates": [],
        })
        return payload

    payload = {**payload, "offers": kept}
    payload["dates"] = rebuild_payload_dates(payload)
    counts = {**payload["counts"]}
    counts["publicSelectableOfferCount"] = len(kept)
    counts["publicSelectableDateCount"] = len(payload["dates"])
    counts["publicSelectableStartTimeCount"] = sum(len(item["startTimes"]) for item in payload["dates"])
    counts["suppressedStaleOrOrphanedOfferCount"] = len(suppressed)
    payload["counts"] = counts
    payload["liveAvailabilityGuard"] = {
        **payload.get("liveAvailabilityGuard", {}),
        "enabled": True,
        "renderedDates": sorted({offer["date"] for offer in kept}),
        "sourceBlocksUsed": sorted({clean_text(offer.get("availabilityBlockId")) for offer in kept if clean_text(offer.get("availabilityBlockId"))}),
        "suppressedStaleOrOrphanedOffers": suppressed[:1000],
        "suppressedDates": sorted({str(item["date"]) for item in suppressed if item.get("date")}),
    }
    payload["proof"] = {
        **payload.get("proof", {}),
        "visibleStartLabels": sorted({offer["displayStartTime"] for offer in kept})[:20],
        "availabilityWindowsThatGeneratedOffers": sorted({offer["availabilityWindow"] for offer in kept}),
    }
    return payload


def fetch_enrollware_appointment_urls(*, date_token: str, location_id: str, course_id: str) -> set[str]:
    """Return the appointment URLs Enrollware currently advertises for one course/day."""
    body = json.dumps({"date": date_token, "locationId": location_id, "courseId": course_id}).encode("utf-8")
    request = urllib.request.Request(
        ENROLLWARE_APPOINTMENT_TIMES_ENDPOINT,
        data=body,
        headers={
            "User-Agent": "910CPR-Lander-Build/1.0 (+https://www.910cpr.com)",
            "Content-Type": "application/json; charset=utf-8",
        },
        method="POST",
    )
    try:
        response = urllib.request.urlopen(request, timeout=30)
    except urllib.error.URLError as exc:
        # Enrollware's tenant certificate has intermittently presented an expired
        # chain while the browser endpoint remains usable. Match the existing iCal
        # importer's narrow SSL-only fallback; do not bypass other network errors.
        if not isinstance(getattr(exc, "reason", None), ssl.SSLError):
            raise
        response = urllib.request.urlopen(request, timeout=30, context=ssl._create_unverified_context())
    with response:
        decoded = json.loads(response.read().decode("utf-8", errors="replace"))
    html_blob = html.unescape(str(decoded.get("d") or ""))
    return {
        html.unescape(url)
        for url in re.findall(
            r"href=['\"](https://coastalcprtraining\.enrollware\.com/enroll\?appointmentDayId[^'\"]+)['\"]",
            html_blob,
        )
    }


def appointment_offer_tuple(url: str) -> tuple[str, str, str]:
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return (
        clean_text((query.get("appointmentDayId") or [""])[0]),
        clean_text((query.get("startTime") or [""])[0]).upper(),
        clean_text((query.get("courseId") or [""])[0]),
    )


def apply_final_enrollware_appointment_guard(
    payload: dict[str, Any],
    *,
    fetch_urls=fetch_enrollware_appointment_urls,
) -> dict[str, Any]:
    """Suppress dynamic offers that are absent from Enrollware's live highlighted calendar."""
    containers = {
        clean_text(item.get("container_id")): item
        for item in active_containers(read_required_json(APPOINTMENT_CONTAINERS_PATH))
    }
    dynamic = [offer for offer in payload.get("offers", []) if clean_text(offer.get("offerType")) != "seated_class"]
    available: dict[tuple[str, str, str], set[tuple[str, str, str]]] = {}
    probes: list[dict[str, Any]] = []
    for offer in dynamic:
        container = containers.get(clean_text(offer.get("matchedContainerId")))
        location_id = clean_text((container or {}).get("location_id"))
        course_id = clean_text(offer.get("courseId"))
        day = date.fromisoformat(str(offer.get("date")))
        key = (day.strftime("%m%d%y"), location_id, course_id)
        if key in available:
            continue
        if not location_id:
            raise BlockSelectorInputError(
                f"Offer container is missing Enrollware location_id: {offer.get('matchedContainerId')}"
            )
        urls = fetch_urls(date_token=key[0], location_id=location_id, course_id=course_id)
        available[key] = {appointment_offer_tuple(url) for url in urls}
        probes.append({
            "date": day.isoformat(),
            "locationId": location_id,
            "courseId": course_id,
            "availableAppointmentCount": len(urls),
        })

    kept: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    for offer in payload.get("offers", []):
        if clean_text(offer.get("offerType")) == "seated_class":
            kept.append(offer)
            continue
        container = containers[clean_text(offer.get("matchedContainerId"))]
        day = date.fromisoformat(str(offer.get("date")))
        key = (day.strftime("%m%d%y"), clean_text(container.get("location_id")), clean_text(offer.get("courseId")))
        offer_tuple = appointment_offer_tuple(clean_text(offer.get("appointmentUrl")))
        if offer_tuple in available[key]:
            kept.append(offer)
        else:
            suppressed.append({
                "date": offer.get("date"),
                "startTime": offer.get("startTime"),
                "courseId": offer.get("courseId"),
                "appointmentDayId": offer.get("appointmentDayId"),
                "reason": "not_advertised_by_live_enrollware_appointment_calendar",
            })

    guarded = {**payload, "offers": kept}
    guarded["dates"] = rebuild_payload_dates(guarded)
    counts = {**guarded.get("counts", {})}
    counts["publicSelectableOfferCount"] = len(kept)
    counts["publicSelectableDateCount"] = len(guarded["dates"])
    counts["publicSelectableStartTimeCount"] = sum(len(item["startTimes"]) for item in guarded["dates"])
    counts["suppressedByEnrollwareAppointmentCalendarCount"] = len(suppressed)
    guarded["counts"] = counts
    guarded["enrollwareAppointmentGuard"] = {
        "enabled": True,
        "endpoint": ENROLLWARE_APPOINTMENT_TIMES_ENDPOINT,
        "probes": probes,
        "suppressedOffers": suppressed[:1000],
        "suppressedDates": sorted({str(item["date"]) for item in suppressed}),
    }
    return guarded


def window_datetimes(window: dict[str, Any]) -> tuple[datetime, datetime]:
    start, end, _source = generate_dynamic_offers.availability_window_datetimes(window)
    if not start or not end or end <= start:
        raise BlockSelectorInputError(f"Invalid availability window datetime shape: {window}")
    return start, end


def public_location_allowed(location: str, policy: dict[str, Any]) -> bool:
    return is_public_class_location(location)


def public_policy_reasons(
    start: datetime,
    course_id: str,
    course_family: str,
    policy: dict[str, Any],
    pilot_allowed_course_ids: set[str] | None = None,
    reference_now: datetime | None = None,
) -> list[str]:
    reasons: list[str] = []
    reference = reference_now or selector_reference_datetime()
    # V1 wall-clock inputs and V2 offset-bearing instants share Eastern policy.
    if start.tzinfo is not None:
        start = start.astimezone(PUBLIC_TZ).replace(tzinfo=None)
    if reference.tzinfo is not None:
        reference = reference.astimezone(PUBLIC_TZ).replace(tzinfo=None)
    enabled_ids = {str(item) for item in policy.get("enabled_course_ids", [])}
    disabled_ids = {str(item) for item in policy.get("disabled_course_ids", [])}
    enabled_families = {str(item) for item in policy.get("enabled_course_families", [])}
    disabled_families = {str(item) for item in policy.get("disabled_course_families", [])}
    pilot_allowed = course_id in (pilot_allowed_course_ids or set())
    explicit = course_id in enabled_ids or pilot_allowed
    if course_id in disabled_ids:
        reasons.append("course_id_disabled_by_public_offer_policy")
    if enabled_ids and course_id not in enabled_ids and not pilot_allowed:
        reasons.append("course_id_not_enabled_by_public_offer_policy")
    if disabled_families and course_family in disabled_families and not explicit:
        reasons.append("course_family_disabled_by_public_offer_policy")
    if enabled_families and course_family not in enabled_families and not explicit:
        reasons.append("course_family_not_enabled_by_public_offer_policy")
    allowed_minutes = {str(item) for item in policy.get("allowed_start_minutes", [])}
    if allowed_minutes and start.strftime("%M") not in allowed_minutes:
        reasons.append("start_minute_not_allowed_by_public_offer_policy")
    window = policy.get("dynamic_public_start_time_window", {})
    if isinstance(window, dict) and window.get("enabled") is True:
        earliest = time.fromisoformat(str(window.get("earliest_start")))
        latest = time.fromisoformat(str(window.get("latest_start")))
        current = start.time().replace(second=0, microsecond=0)
        if current < earliest or current > latest:
            reasons.append("outside_public_dynamic_hours")
    minimum_lead_hours = int(policy.get("minimum_lead_hours") or 0)
    if start < reference:
        reasons.append("starts_before_current_time")
    elif minimum_lead_hours and start < reference + timedelta(hours=minimum_lead_hours):
        reasons.append("inside_minimum_lead_time")
    maximum_days_out = int(policy.get("maximum_days_out") or 0)
    if maximum_days_out and start.date() > reference.date() + timedelta(days=maximum_days_out):
        reasons.append("outside_maximum_days_out")
    return reasons


def diagnostic_rejection_reason(reasons: list[str]) -> str:
    """Return the temporary fit-only audit's stable, operator-facing reason."""
    if not reasons:
        return "ELIGIBLE"
    direct = {
        "INSUFFICIENT_CONTIGUOUS_TIME",
        "REAL_CLASS_COLLISION",
        "REAL_CALENDAR_BLOCK",
    }
    for reason in reasons:
        if reason in direct:
            return reason
    if "outside_public_dynamic_hours" in reasons:
        return "OUTSIDE_ALLOWED_OPERATING_HOURS"
    location_or_qualification = {
        "course_not_appointment_eligible",
        "course_family_not_allowed_by_availability",
        "missing_scheduler_enabled_person",
        "instructor_lacks_required_certification",
        "location_not_allowed_by_public_policy",
        "no_matching_appointment_container",
        "missing_appointment_day_id",
    }
    if any(reason in location_or_qualification or "container" in reason for reason in reasons):
        return "LOCATION_OR_QUALIFICATION_IMPOSSIBLE"
    return reasons[0]


def candidate_starts(start: datetime, end: datetime) -> list[datetime]:
    values: list[datetime] = []
    cursor = start
    while cursor < end:
        values.append(cursor)
        cursor += timedelta(minutes=START_STEP_MINUTES)
    return values


def has_required_cert(person: dict[str, Any], course: dict[str, Any]) -> bool:
    if str(course.get("course_id")) == "509474":
        return person.get("person_id") == "instructor_24057895173"
    requirements = {
        str(code).strip()
        for code in course.get("required_instructor_certifications", [])
        if clean_text(code) and str(code).strip() != UNKNOWN
    }
    if not requirements:
        return False
    return bool(generate_dynamic_offers.person_certification_codes(person).intersection(requirements))


def session_course_id(session: dict[str, Any]) -> str:
    course = session.get("course")
    if isinstance(course, dict):
        for key in ("course_id", "course_number", "courseId"):
            value = clean_text(course.get(key))
            if value:
                return value
    for key in ("course_id", "course_number", "courseId"):
        value = clean_text(session.get(key))
        if value:
            return value
    return ""


def occupancy_duration_overrides(payload: Any, course_rules: dict[str, dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("sessions"), list):
        return {}
    overrides: dict[tuple[str, str], dict[str, Any]] = {}
    for session in payload["sessions"]:
        if not isinstance(session, dict):
            continue
        start = parse_dt(session.get("start_at") or session.get("start") or session.get("start_datetime"))
        end = parse_dt(session.get("end_at") or session.get("end") or session.get("end_datetime"))
        course_id = session_course_id(session)
        rule = course_rules.get(course_id)
        if not start or not rule:
            continue
        canonical_end = parse_dt(session.get("consumption_end_at"))
        minimum_end = start + timedelta(minutes=int(rule["scheduler_consumption_minutes"]))
        required_end = max(value for value in (end, canonical_end, minimum_end) if value is not None)
        if end and end >= required_end:
            continue
        overrides[(start.isoformat(), course_id)] = {
            "end": required_end,
            "course_id": course_id,
            "duration_rule_key": course_id,
            "duration_rule_source": str(COURSE_RULES_PATH),
            "duration_minutes": rule["duration_minutes"],
            "setup_buffer_minutes": rule["setup_buffer_minutes"],
            "cleanup_buffer_minutes": rule["cleanup_buffer_minutes"],
            "scheduler_consumption_minutes": rule["scheduler_consumption_minutes"],
            "duration_resolution": "course_id",
        }
    return overrides


def apply_occupancy_duration_rules(
    occupancy: list[dict[str, Any]],
    payload: Any,
    course_rules: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    overrides = occupancy_duration_overrides(payload, course_rules)
    if not overrides:
        return occupancy
    for block in occupancy:
        start = block.get("start")
        if not start:
            continue
        course_id = ""
        title = clean_text(block.get("course_title"))
        for candidate_id, rule in course_rules.items():
            if title == clean_text(rule.get("clean_course_name")):
                course_id = candidate_id
                break
        override = overrides.get((start.isoformat(), course_id))
        if not override:
            # Some imported titles include encoding artifacts. Match by start and
            # let the original session course id supply the rule when available.
            matching = [item for (start_key, _course_id), item in overrides.items() if start_key == start.isoformat()]
            override = matching[0] if len(matching) == 1 else None
        if override and (not block.get("end") or block["end"] < override["end"]):
            block["end"] = override["end"]
            block["course_id"] = override["course_id"]
            block["duration_rule_key"] = override["duration_rule_key"]
            block["duration_rule_source"] = override["duration_rule_source"]
            block["duration_resolution"] = override["duration_resolution"]
            block["scheduler_consumption_minutes"] = override["scheduler_consumption_minutes"]
    return occupancy


def normalize_live_calendar_block_occupancy(payload: Any, allow_unresolved: bool = False) -> list[dict[str, Any]]:
    """Treat authoritative blocked live-calendar windows as hard occupancy."""

    out: list[dict[str, Any]] = []
    for index, block in enumerate(generate_dynamic_offers.availability_windows(payload), start=1):
        if block.get("availability_status") != "blocked":
            continue
        start, end, _source = generate_dynamic_offers.availability_window_datetimes(block)
        if (not start or not end) and not allow_unresolved:
            raise BlockSelectorInputError(
                "Blocked live-calendar occupancy has an invalid interval: "
                f"source_event_id={clean_text(block.get('source_event_id') or f'blocked[{index}]')}"
            )
        instructor = clean_text(block.get("instructor_name") or UNKNOWN)
        location = clean_text(block.get("location_name") or block.get("source_location") or UNKNOWN)
        if instructor == UNKNOWN and location == UNKNOWN and not allow_unresolved:
            raise BlockSelectorInputError(
                "Blocked live-calendar occupancy is missing both instructor and location: "
                f"source_event_id={clean_text(block.get('source_event_id') or f'blocked[{index}]')}"
            )
        out.append({
            "start": start,
            "end": end,
            "location": location,
            "instructor": instructor,
            "course_title": clean_text(block.get("summary") or block.get("source_type") or "Authoritative calendar block"),
            "source_file": f"live_availability_snapshot.blocked[{index}]",
            "source_calendar_id": clean_text(block.get("source_calendar_id") or UNKNOWN),
            "availability_location_mode": block.get("availability_location_mode"),
            "instructor_unassigned": instructor == UNKNOWN,
            "source_event_id": clean_text(block.get("source_event_id") or UNKNOWN),
        })
    return out


def native_occupied_lower_bound(session: dict[str, Any]) -> bool:
    """A local recorded seat proves occupancy, not the entire external roster."""
    count = session.get("canonical_recorded_registration_count")
    return (session.get("registration_backend") == "landerware"
            and session.get("source") == "manual"
            and type(count) is int and count > 0)


def build_occupancy(loaded: dict[str, Any], course_rules: dict[str, dict[str, Any]], allow_unresolved: bool = False,
                    *, canonical_operational_probe=False, operational_policy=None) -> list[dict[str, Any]]:
    location_resource_map = loaded.get("location_resource_map")
    def without_retired(snapshot):
        if not isinstance(snapshot, dict):
            return snapshot
        rows, _ = exclude_retired_session_sources(
            snapshot.get("sessions", []), loaded.get("canonical_demand", {}))
        return dict(snapshot, sessions=rows)

    raw_current = without_retired(loaded.get("sessions_current"))
    raw_future = without_retired(loaded.get("schedule_future"))
    def normalized_source(payload, source_file):
        if not allow_unresolved:
            return apply_occupancy_duration_rules(
                generate_dynamic_offers.normalize_occupancy(payload, source_file),
                payload, course_rules)
        # Attach source metadata before aggregation; do not infer row identity
        # from the ordering or cardinality of a batch normalization.
        bound = []
        raw = payload.get("sessions", []) if isinstance(payload, dict) else []
        for session in raw:
            if not isinstance(session, dict):
                continue
            normalized = generate_dynamic_offers.normalize_occupancy(
                {"sessions": [session]}, source_file)
            if len(normalized) != 1:
                raise BlockSelectorInputError("Cannot bind normalized occupancy to its source row")
            block = normalized[0]
            # Resolve duration on this exact occurrence only. A sibling at the
            # same clock time must never donate its duration or course identity.
            apply_occupancy_duration_rules([block], {"sessions": [session]}, course_rules)
            external_id = session.get("external_class_id") or session.get("session_id")
            # Only the current, reconciled canonical match can bind the mirror.
            # Stale/ambiguous occurrence matches retain independent occupancy.
            canonical_id = (session.get("canonical_session_id")
                            if session.get("demand_status") == "current"
                            and session.get("count_available") is True else None)
            block.update(source_event_id=canonical_id or session.get("session_id") or session.get("id"),
                course_id=session_course_id(session), external_class_id=external_id,
                count_available=session.get("count_available") is True,
                active_registration_count=session.get("active_registration_count"),
                uncertainty_scope=session.get("uncertainty_scope", {}))
            # Preserve restrictions across exact aliases, including the current
            # and future normalized copies. Do not infer public permission.
            for key in ("visibility", "public_direct_booking", "demand_status", "demand_basis"):
                if key in session:
                    block[key] = session[key]
            bound.append(block)
        return bound

    sessions_current = normalized_source(raw_current, "data/sessions_current.json")
    schedule_future = normalized_source(raw_future, "docs/data/schedule_future.json")
    calendar_blocks = normalize_live_calendar_block_occupancy(loaded.get("live_availability_snapshot"), allow_unresolved)
    canonical = []
    for session in loaded.get("canonical_demand", {}).get("sessions", []):
        if session.get("session_status") not in ("scheduled", "active", "completed"):
            continue
        start = parse_dt(session.get("consumption_start_at") or session.get("start_at"))
        end = parse_dt(session.get("consumption_end_at") or session.get("end_at"))
        instruction_start = parse_dt(session.get("start_at"))
        instruction_end = parse_dt(session.get("end_at"))
        # A valid consumption window cannot erase any independently recorded
        # instructional time. Keep the existing invalid-window handling below.
        if (start and end and start < end and instruction_start and instruction_end
                and instruction_start < instruction_end):
            start = min(start, instruction_start)
            end = max(end, instruction_end)
        if (not start or not end or end <= start) and not allow_unresolved:
            raise BlockSelectorInputError("Canonical session has an invalid occupied window")
        canonical.append({
            "start": start, "end": end,
            "location": session.get("location_name") or UNKNOWN,
            "instructor": session.get("lead_instructor_name") or UNKNOWN,
            "course_title": session.get("course_name") or "Canonical class",
            "source_file": "canonical_class_sessions",
            "source_event_id": session.get("canonical_session_id"),
            "external_class_id": session.get("external_class_id"),
            "course_id": session.get("course_id") or session.get("external_course_id"),
            "uncertainty_scope": session.get("uncertainty_scope", {}),
            "instructor_unassigned": not session.get("lead_instructor_name"),
            "visibility": session.get("visibility"),
            "count_available": session.get("count_available") is True,
            "active_registration_count": session.get("active_registration_count"),
            "native_occupied_lower_bound": native_occupied_lower_bound(session),
        })
    if canonical_operational_probe:
        from scripts.canonical_operational_probe import bind_commitment
        people = [p for p in loaded["people_catalog"]["people"] if isinstance(p, dict)]
        raw = {session["canonical_session_id"]: session
               for session in loaded["canonical_demand"]["sessions"]}
        if len(raw) != len(loaded["canonical_demand"]["sessions"]):
            raise BlockSelectorInputError("Duplicate canonical session identity in operational rehearsal")
        catalog = courses_by_id(loaded["course_catalog"])
        canonical = [bind_commitment(row, raw[row["source_event_id"]], people, catalog,
                                     operational_policy, has_required_cert)
                     for row in canonical]
    occupancy = sessions_current + schedule_future + calendar_blocks + canonical
    for block in occupancy:
        canonical, resource, normalized = generate_dynamic_offers.normalize_location_resource(
            block.get("location"),
            block.get("location"),
            location_resource_map,
        )
        if normalized:
            block["raw_location"] = block.get("location")
            block["location"] = canonical
            block["resource"] = resource
            block["location_resolution"] = "location_resource_map"
    return occupancy


def public_direct_bookable_session(session: dict[str, Any]) -> bool:
    registration_status = clean_text(session.get("registration_status") or "open").lower()
    session_status = clean_text(session.get("session_status") or "active").lower()
    visibility = clean_text(session.get("visibility") or "").casefold()
    return (
        (not visibility or visibility == "public")
        and session.get("public_direct_booking") is not False
        and registration_status not in {"closed", "full", "unverified", "cancelled", "canceled", "deleted"}
        and session_status not in {"cancelled", "canceled", "deleted"}
        and session.get("is_full") is not True
    )


def session_enrollment_count(session: dict[str, Any]) -> int | None:
    value = session.get("active_registration_count")
    if session.get("demand_basis") == "canonical_active_registrations" and session.get("count_available") is not False:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def seated_family_anchors(
    *,
    schedule_future_payload: Any,
    selected_course_ids: set[str],
    minimum_enrollment: int,
    location_resource_map: Any,
) -> list[dict[str, Any]]:
    """Return real, enrolled same-family sessions that should consolidate a day."""
    if not isinstance(schedule_future_payload, dict) or not isinstance(schedule_future_payload.get("sessions"), list):
        return []
    anchors: list[dict[str, Any]] = []
    for session in schedule_future_payload["sessions"]:
        if not isinstance(session, dict):
            continue
        if selected_course_ids and clean_text(session.get("course_id")) not in selected_course_ids:
            continue
        basis = anchor_promotion_reason(session)
        count = session_enrollment_count(session)
        if not basis or (basis == "canonical_active_registration" and (count is None or count < max(1, minimum_enrollment))):
            continue
        start = parse_dt(session.get("start_at"))
        if not start:
            continue
        instructor = clean_text(session.get("lead_instructor_name") or session.get("instructor"))
        location = clean_text(session.get("location_name") or session.get("location_display"))
        canonical_location, _resource, _normalized = generate_dynamic_offers.normalize_location_resource(
            location,
            location,
            location_resource_map,
        )
        anchors.append({
            "date": start.date().isoformat(),
            "startTime": start.strftime("%H:%M"),
            "sessionId": clean_text(session.get("session_id")),
            "courseId": clean_text(session.get("course_id")),
            "instructorKey": normalize_key(instructor),
            "locationKey": normalize_key(canonical_location or location),
            "enrollmentCount": session_enrollment_count(session),
        })
    return anchors


def confirmed_calendar_training_anchors(live_availability_payload: Any) -> list[dict[str, Any]]:
    """Promote positively classified calendar training events into day anchors."""
    if not isinstance(live_availability_payload, dict):
        return []
    raw_blocks = live_availability_payload.get("availability_blocks")
    if not isinstance(raw_blocks, list):
        return []
    anchors = []
    for block in raw_blocks:
        if not isinstance(block, dict) or block.get("confirmed_training_class") is not True:
            continue
        start = parse_dt(block.get("start_datetime"))
        if not start or block.get("availability_status") != "blocked":
            continue
        anchors.append({
            "date": start.date().isoformat(),
            "startTime": start.strftime("%H:%M"),
            "sessionId": clean_text(block.get("source_event_id")),
            "courseId": "",
            "resolvedCourseId": clean_text(block.get("confirmed_training_course_id")),
            "instructorKey": normalize_key(block.get("instructor_name")),
            "locationKey": normalize_key(block.get("location_name")),
            "matchAnyLocation": clean_text(block.get("availability_location_mode")) == "instructor_time_only",
            "enrollmentCount": 0,
            "anchorSource": "confirmed_google_calendar_training_class",
        })
    return anchors


def matching_same_day_anchor(
    anchors: list[dict[str, Any]],
    *,
    day: date,
    instructor: str,
    location: str,
    location_resource_map: Any,
    offer_course_id: str = "",
    consolidation_groups: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    canonical_location, _resource, _normalized = generate_dynamic_offers.normalize_location_resource(
        location,
        location,
        location_resource_map,
    )
    instructor_key = normalize_key(instructor)
    location_key = normalize_key(canonical_location or location)
    groups = consolidation_groups or {}
    offer_group = groups.get(clean_text(offer_course_id), clean_text(offer_course_id))
    matches = [
        anchor for anchor in anchors
        if anchor["date"] == day.isoformat()
        and anchor["instructorKey"] == instructor_key
        and (anchor.get("matchAnyLocation") is True or anchor["locationKey"] == location_key)
        and (
            not offer_group
            or groups.get(
                clean_text(anchor.get("resolvedCourseId") or anchor.get("courseId")),
                clean_text(anchor.get("resolvedCourseId") or anchor.get("courseId")),
            ) == offer_group
        )
    ]
    return min(matches, key=lambda item: item["startTime"]) if matches else None


def scheduled_day_anchor_for_offer(
    anchors: list[dict[str, Any]],
    offer: dict[str, Any],
    *,
    location_resource_map: Any,
    consolidation_groups: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Return the real class that suppresses a speculative offer on its day."""
    offer_day = date.fromisoformat(str(offer["date"]))
    return matching_same_day_anchor(
        anchors,
        day=offer_day,
        instructor=clean_text(offer.get("instructor")),
        location=clean_text(offer.get("location")),
        location_resource_map=location_resource_map,
        offer_course_id=clean_text(offer.get("courseId") or offer.get("course_id")),
        consolidation_groups=consolidation_groups,
    )


def anchor_rejection_reasons(
    *,
    same_day_anchor: dict[str, Any] | None,
    scheduled_day_anchor: dict[str, Any] | None,
    shared_cooldown_anchor: dict[str, Any] | None,
) -> list[str]:
    """Return only anchor rules that must remove a candidate before role resolution.

    A scheduled same-family class is diagnostic input, not an irreversible
    rejection. Legal candidates must reach ``apply_anchor_policy`` so it can
    select the nearest pre/post barnacles around that seated class.
    """
    reasons: list[str] = []
    if shared_cooldown_anchor:
        reasons.append("shared_board_course_booked_within_cooldown")
    return reasons


def course_consolidation_groups(page_configs: dict[str, dict[str, Any]]) -> dict[str, str]:
    groups: dict[str, str] = {}
    for page in page_configs.values():
        page_key = normalize_key(page.get("page_key"))
        for option in page.get("course_options", []):
            if not isinstance(option, dict):
                continue
            course_id = clean_text(option.get("course_id"))
            family_group = normalize_key(option.get("family_group")) or course_id
            if course_id:
                groups.setdefault(course_id, f"{page_key}:{family_group}")
    return groups


def matching_shared_cooldown_anchor(
    anchors: list[dict[str, Any]],
    *,
    day: date,
    cooldown_days: int,
) -> dict[str, Any] | None:
    """Return a booked board course that suppresses dynamic offers through day + cooldown_days."""
    if cooldown_days < 0:
        return None
    matches = []
    for anchor in anchors:
        anchor_day = date.fromisoformat(anchor["date"])
        days_after_booking = (day - anchor_day).days
        if 0 <= days_after_booking <= cooldown_days:
            matches.append(anchor)
    return max(matches, key=lambda item: (item["date"], item["startTime"])) if matches else None


def seated_class_selector_offers(
    *,
    schedule_future_payload: Any,
    selected_courses: list[dict[str, Any]],
    selected_course_ids: set[str],
    course_rules: dict[str, dict[str, Any]],
    minimum_enrollment: int = 0,
) -> list[dict[str, Any]]:
    if not isinstance(schedule_future_payload, dict) or not isinstance(schedule_future_payload.get("sessions"), list):
        return []
    courses_by_id = {str(course.get("course_id")): course for course in selected_courses}
    offers: list[dict[str, Any]] = []
    for session in schedule_future_payload["sessions"]:
        if not isinstance(session, dict):
            continue
        course_id = clean_text(session.get("course_id"))
        if course_id not in selected_course_ids or not public_direct_bookable_session(session):
            continue
        # The Dockmaster never mistakes a blank passenger count for an empty
        # vessel. Enrollment thresholds govern new-offer consolidation; they
        # cannot erase an existing committed class from the public manifest.
        start = parse_dt(session.get("start_at"))
        end = parse_dt(session.get("end_at"))
        if not start or not end:
            continue
        course = courses_by_id.get(course_id, {})
        rule = course_rules.get(course_id, {})
        if course_id == "509474" and native_reservation_reasons(course):
            continue
        scheduler_minutes = int(rule.get("scheduler_consumption_minutes") or max(1, int((end - start).total_seconds() // 60)))
        consumption_end = max(end, start + timedelta(minutes=scheduler_minutes),
                              parse_dt(session.get("consumption_end_at")) or end)
        scheduler_minutes = int((consumption_end - start).total_seconds() // 60)
        registration_url = clean_text(session.get("registration_url"))
        if not registration_url:
            continue
        offers.append({
            "date": start.date().isoformat(),
            "displayDate": display_date(start.date().isoformat()),
            "startTime": start.strftime("%H:%M"),
            "displayStartTime": display_time(start),
            "courseId": course_id,
            "courseName": clean_text(session.get("course_name") or course.get("clean_course_name") or course.get("short_title") or course_id),
            "courseFamily": clean_text(course.get("course_family") or course.get("family") or session.get("mapped_family") or ""),
            "certifyingBody": clean_text(course.get("brand") or course.get("provider") or session.get("certifying_body") or UNKNOWN),
            "deliveryMode": clean_text(course.get("blended_classroom_skills") or course.get("delivery_type") or session.get("delivery_mode") or UNKNOWN),
            "durationMinutes": int(rule.get("duration_minutes") or max(1, int((end - start).total_seconds() // 60))),
            "setupBufferMinutes": int(rule.get("setup_buffer_minutes") or 0),
            "cleanupBufferMinutes": int(rule.get("cleanup_buffer_minutes") or 0),
            "schedulerConsumptionMinutes": scheduler_minutes,
            "schedulerConsumptionEnd": consumption_end.strftime("%H:%M"),
            "appointmentDayId": None,
            "matchedContainerId": None,
            "appointmentUrl": registration_url,
            "registrationUrl": registration_url,
            "availabilityBlockId": f"seated:{clean_text(session.get('session_id'))}",
            "availabilityWindow": "seated-class",
            "sourceAvailabilityBlock": {
                "source": "docs/data/schedule_future.json",
                "sessionId": clean_text(session.get("session_id")),
                "registrationStatus": clean_text(session.get("registration_status") or "open"),
                "publicDirectBooking": session.get("public_direct_booking") is not False,
            },
            "instructor": clean_text(session.get("lead_instructor_name") or UNKNOWN),
            "location": clean_text(session.get("location_name") or session.get("location_display") or UNKNOWN),
            "offerType": "seated_class",
            "publicSelectable": True,
            **({"session_id": clean_text(session.get("session_id")),
                "resource": ":: Wilmington; Shipyard Blvd - B",
                "sourceSessionIds": [clean_text(session.get("session_id"))],
                "occupiedUntil": consumption_end.replace(tzinfo=PUBLIC_TZ).isoformat()}
               if course_id == "509474" else {}),
        })
    return offers


def veto_calendar_collisions(offers: list[dict[str, Any]], live_payload: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep source classes intact, but do not sell a start against a hard block."""
    blocks = normalize_live_calendar_block_occupancy(live_payload)
    kept, rejected, issues = [], [], []
    for offer in offers:
        start = parse_dt(f"{offer['date']}T{offer['startTime']}")
        end = start + timedelta(minutes=int(offer.get("schedulerConsumptionMinutes") or offer.get("durationMinutes") or 0))
        conflict, reason = generate_dynamic_offers.has_conflict(
            start, end, blocks, clean_text(offer.get("location")),
            {"display_name": clean_text(offer.get("instructor"))})
        if conflict:
            rejected.append({**offer, "reasons": ["HARD_BLOCK_COLLISION"], "conflictReason": reason})
            issues.append({"date": offer["date"], "code": "HARD_BLOCK_COLLISION", "blocksSynthesis": True,
                           "reason": f"{offer['startTime']} {offer['courseName']}: public booking suppressed by an authoritative busy block"})
        else:
            kept.append(offer)
    return kept, rejected, issues


def find_url(
    window: dict[str, Any],
    start: datetime,
    course_id: str,
    containers: list[dict[str, Any]],
    location_resource_map: Any,
) -> tuple[int | None, str | None, str | None, str | None]:
    if course_id == "509474":
        # Native date review has no Enrollware transfer or claimed reservation.
        from urllib.parse import urlencode
        query = urlencode({"course": course_id, "date": start.date().isoformat(),
            "startTime": start.strftime("%H:%M"), "location": window.get("location_name") or "",
            "instructor": window.get("instructor_name") or ""})
        return None, None, "/register/skills-session/?" + query, None
    seed = {
        "date": start.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "appointment_display_start": start.isoformat(),
        "course_id": course_id,
        "instructor_display_name": window.get("instructor_name"),
        "location": window.get("location_name"),
    }
    container, appointment_day_id, reason = matching_container(seed, containers, start.date(), location_resource_map)
    if not container or appointment_day_id is None:
        return appointment_day_id, None, None, reason
    return (
        appointment_day_id,
        str(container.get("container_id") or UNKNOWN),
        build_registration_url(appointment_day_id, start.time(), course_id),
        None,
    )


def build_bls_pilot_schedule() -> dict[str, Any]:
    return build_block_schedule_page(load_block_schedule_page_configs()["bls"])


def load_block_schedule_page_configs() -> dict[str, dict[str, Any]]:
    payload = read_required_json(BLOCK_SCHEDULE_PAGES_PATH)
    pages = payload.get("pages") if isinstance(payload, dict) else None
    if not isinstance(pages, dict):
        raise BlockSelectorInputError(f"{BLOCK_SCHEDULE_PAGES_PATH} must contain a pages object")
    normalized: dict[str, dict[str, Any]] = {}
    for key, page in pages.items():
        if not isinstance(page, dict):
            continue
        page_key = normalize_key(page.get("page_key") or key)
        course_options = page.get("course_options")
        if not page_key or not isinstance(course_options, list) or not course_options:
            raise BlockSelectorInputError(f"Block schedule page {key} must define course_options")
        allowed_course_ids = []
        for option in course_options:
            if not isinstance(option, dict) or not clean_text(option.get("course_id")):
                raise BlockSelectorInputError(f"Block schedule page {key} has an invalid course option")
            allowed_course_ids.append(clean_text(option["course_id"]))
        normalized[page_key] = {
            **page,
            "page_key": page_key,
            "allowed_course_ids": allowed_course_ids,
        }
    return normalized


def native_reservation_reasons(course):
    if course.get("schedule_page_option", {}).get("native_registration_path"):
        # The service independently checks canonical readiness at atomic claim.
        path = ROOT / "data/config/native_skills_activation.json"
        try:
            activation = json.loads(path.read_text(encoding="utf-8"))
            verified = parse_dt(activation.get("canonicalVerifiedAt"))
            now = selector_reference_datetime()
            ready = (activation.get("schemaVersion") == "native-skills-activation.v1"
                and activation.get("enabled") is True and bool(activation.get("evidence"))
                and verified is not None and verified <= now)
        except (OSError, ValueError, TypeError):
            ready = False
        return [] if ready else ["native_reservation_not_configured"]
    return []


def contextual_course(course_id, option, catalog, rules):
    """Reuse the selected provider's established skills qualification/family policy."""
    course = {**catalog[course_id], **rules[course_id]}
    template_id = option.get("scheduling_template_course_id")
    if template_id:
        if template_id not in catalog or template_id not in rules:
            raise BlockSelectorInputError("missing scheduling template: " + template_id)
        template = {**catalog[template_id], **rules[template_id]}
        for field in ("family", "course_family", "provider", "brand", "required_instructor_certifications",
                      "occupancy_pool", "compatible_with", "default_capacity", "maximum_parallel_sessions",
                      "max_public_candidates_per_block", "public_priority", "economic_priority",
                      "brand_mix_weight", "escalation_tier", "suppresses_when_empty",
                      "can_ride_existing_momentum", "minimum_anchor_strength"):
            if field in template:
                course[field] = template[field]
    if str(course_id) == "509474":
        course["default_capacity"] = 2
    return {**course, "schedule_page_option": option}


def route_shadow_counts(calculation, courses, windows, reference_now, url_for, public_reasons):
    """Read-only disposition of accepted rows; route shape never means admission.

    Count rows, not unique geometries. Only selected public course IDs and
    fixed status names leave this function. Never pass its result to publish.
    """
    catalog = {str(c["course_id"]): c for c in courses}
    origins = {str(w.get("source_availability_window", i)): w for i, w in enumerate(windows)}
    stages = ("expired_coverage", "native_disabled", "public_policy", "container_unresolved",
              "legacy_route_only", "native_route_shaped_unproven", "other_route_unresolved")
    totals = {cid: dict.fromkeys(stages, 0) for cid in catalog}
    unknown_course_rows = 0
    policy_vocabulary = ("course_id_disabled_by_public_offer_policy", "course_id_not_enabled_by_public_offer_policy",
        "course_family_disabled_by_public_offer_policy", "course_family_not_enabled_by_public_offer_policy",
        "start_minute_not_allowed_by_public_offer_policy", "outside_public_dynamic_hours",
        "starts_before_current_time", "inside_minimum_lead_time", "outside_maximum_days_out",
        "native_reservation_not_configured", "course_not_appointment_eligible", "family_not_allowed",
        "location_not_allowed", "other")
    policy_counts = {cid: dict.fromkeys(policy_vocabulary, 0) for cid in catalog}
    from scripts.layered_selector_adapter import aware
    for report in calculation["reports"]:
        window = origins[str(report["availability_window"])]
        for candidate in report["accepted"]:
            cid = candidate["course"]
            if cid not in catalog:
                unknown_course_rows += 1
                continue
            course = catalog[cid]
            start = aware(candidate["start"])
            reasons = list(public_reasons(start, course))
            families = set(window.get("allowed_course_families", []))
            if families and (course.get("course_family") or course.get("family")) not in families:
                reasons.append("family_not_allowed")
            if window.get("public_location_allowed") is False:
                reasons.append("location_not_allowed")
            for reason in {r if r in policy_vocabulary else "other" for r in reasons}:
                policy_counts[cid][reason] += 1
            if aware(report["valid_until"]) <= aware(reference_now):
                stage = "expired_coverage"
            elif "native_reservation_not_configured" in reasons:
                stage = "native_disabled"
            elif reasons:
                stage = "public_policy"
            else:
                _, _, url, blocker = url_for(window, start, cid)
                if blocker:
                    stage = "container_unresolved"
                elif not url:
                    stage = "other_route_unresolved"
                elif cid == "509474":
                    stage = "native_route_shaped_unproven"
                else:
                    # find_url only constructs legacy container URLs otherwise.
                    stage = "legacy_route_only"
            totals[cid][stage] += 1
    return {"basis": "accepted_rows_before_day_collapse", "by_course": totals,
            "unknown_course_rows": unknown_course_rows,
            "policy_reason_candidate_counts": policy_counts}


def build_block_schedule_page(page_config: dict[str, Any], *, canonical_operational_probe=False, probe_reference_time=None, operational_route_shadow=False, transition_witness=None, protected_operational_replay=False, seated_route_verified=None) -> dict[str, Any]:
    # In-memory test seam only; production defaults and no-route rehearsal
    # remain unchanged. Never use the replay result as a published artifact.
    if protected_operational_replay and canonical_operational_probe:
        raise BlockSelectorInputError("Protected route replay and no-route probe are mutually exclusive")
    if protected_operational_replay and not callable(seated_route_verified):
        raise BlockSelectorInputError("Protected route replay requires an explicit seated route verifier")
    if seated_route_verified is not None and not protected_operational_replay:
        raise BlockSelectorInputError("Seated route verifier is restricted to protected replay")
    canonical_operational_input = canonical_operational_probe or protected_operational_replay
    if transition_witness is not None and not canonical_operational_probe:
        raise BlockSelectorInputError('Transition witness requires the nonpublishing operational rehearsal')
    if operational_route_shadow and not canonical_operational_probe:
        raise BlockSelectorInputError("Route shadow requires the nonpublishing operational rehearsal")
    page_key = normalize_key(page_config.get("page_key"))
    if not page_key:
        raise BlockSelectorInputError("Block schedule page config is missing page_key")
    allowed_course_ids = [clean_text(item) for item in page_config.get("allowed_course_ids", []) if clean_text(item)]
    if not allowed_course_ids:
        raise BlockSelectorInputError(f"Block schedule page {page_key} has no allowed course IDs")

    live_availability_snapshot = require_current_live_availability_snapshot()
    loaded = {
        "live_availability_snapshot": live_availability_snapshot,
        "location_resource_map": read_required_json(LOCATION_RESOURCE_MAP_PATH),
        "course_catalog": read_required_json(COURSE_CATALOG_PATH),
        "people_catalog": read_required_json(PEOPLE_CATALOG_PATH),
        "sessions_current": read_required_json(SESSIONS_CURRENT_PATH),
        "schedule_future": read_required_json(SCHEDULE_FUTURE_PATH),
        "canonical_demand": load_publication_demand(ROOT),
    }
    protected_packet_fingerprint = (canonical_packet_fingerprint(loaded["canonical_demand"])
                                    if protected_operational_replay else None)
    # Projection and occupancy must consume the same validated canonical packet.
    # A concurrent refresh must not substitute a second generation mid-build.
    loaded["schedule_future"]["sessions"], _demand_audit = apply_demand_projection(
        loaded["schedule_future"].get("sessions", []), loaded["canonical_demand"])
    course_rules = course_rules_by_id(read_required_json(COURSE_RULES_PATH))
    course_catalog = courses_by_id(loaded["course_catalog"])
    people = people_lookup(loaded["people_catalog"])
    public_location_policy = read_required_json(PUBLIC_LOCATION_POLICY_PATH)
    public_offer_policy = read_required_json(PUBLIC_OFFER_POLICY_PATH)
    if not canonical_operational_probe:
        loaded["appointment_containers"] = read_required_json(APPOINTMENT_CONTAINERS_PATH)
        containers = active_containers(loaded["appointment_containers"])
        if not containers:
            raise BlockSelectorInputError(f"{APPOINTMENT_CONTAINERS_PATH} has no active appointment containers")
    windows, availability_stats = selected_public_page_live_windows(live_availability_snapshot, loaded["location_resource_map"],
        strict_source_identity=canonical_operational_input)
    layered_policy_path = ROOT / "data" / "config" / "layered_scheduling_policy.json"
    layered_policy = read_required_json(layered_policy_path) if layered_policy_path.exists() else {}
    from scripts.layered_publication_adapter import active as layered_active
    if canonical_operational_input and not layered_active(layered_policy):
        raise BlockSelectorInputError("Canonical rehearsal requires V2; never fall through to publication")
    occupancy = build_occupancy(loaded, course_rules, allow_unresolved=layered_active(layered_policy),
                                canonical_operational_probe=canonical_operational_input, operational_policy=layered_policy)
    occupancy_index = generate_dynamic_offers.occupancy_by_date(occupancy) if not layered_active(layered_policy) else {}
    reference_now = (selector_reference_datetime() if probe_reference_time is None
                     else selector_reference_datetime(probe_reference_time))
    selected_courses: list[dict[str, Any]] = []
    config_course_options = {
        clean_text(option.get("course_id")): option
        for option in page_config.get("course_options", [])
        if isinstance(option, dict) and clean_text(option.get("course_id"))
    }
    for course_id in allowed_course_ids:
        if course_id not in course_rules:
            raise BlockSelectorInputError(f"Block schedule page {page_key} course {course_id} is missing from {COURSE_RULES_PATH}")
        if course_id not in course_catalog:
            raise BlockSelectorInputError(f"Block schedule page {page_key} course {course_id} is missing from {COURSE_CATALOG_PATH}")
        selected_courses.append(contextual_course(course_id,
            config_course_options.get(course_id, {}), course_catalog, course_rules))

    # V2 remains opt-in. Room hours alone never establish calendar coverage.
    if layered_active(layered_policy):
        from scripts.layered_publication_adapter import publish
        from scripts.layered_day_cache import cached_calculate, selector_horizon
        venue_aliases = {str(value).casefold().strip()
            for venue in loaded["location_resource_map"].get("locations", [])
            if any(resource.get("resource_name") == layered_policy["primary_resource"]
                   for resource in venue.get("internal_resources", []))
            for value in [venue.get("canonical_public_location"), *venue.get("aliases", [])] if value}
        coverage = [dict(proof, location=layered_policy["primary_resource"])
            if str(proof.get("location") or "").casefold().strip() in venue_aliases else dict(proof)
            for proof in live_availability_snapshot.get("layered_commitment_coverage", [])]
        windows = [dict(w, public_location_allowed=public_location_allowed(
            clean_text(w.get("location_name")), public_location_policy)) for w in windows]
        effective_layered_policy = dict(layered_policy,
            lead_minutes=int(public_offer_policy.get("minimum_lead_hours") or 0) * 60)
        calculation = cached_calculate(windows, occupancy, selected_courses, effective_layered_policy,
            loaded["location_resource_map"], reference_now, window_datetimes,
            lambda window, course: bool(people.get(normalize_key(window.get("person_id")))
                and has_required_cert(people[normalize_key(window.get("person_id"))], course)),
            coverage, layered_policy.get("travel_minutes", {}),
            cache_dir=ROOT / ('data/runtime/operational_probe_cache' if canonical_operational_probe
                            else 'data/runtime/protected_operational_replay_cache' if protected_operational_replay
                            else 'data/runtime/layered_day_cache') / page_key,
            horizon_days=90, strict_source_identity=canonical_operational_input,
            transition_witness=transition_witness)
        windows = calculation.pop('selected_windows')
        def layered_public_reasons(start, course):
            reasons = public_policy_reasons(start, str(course["course_id"]),
                str(course.get("course_family") or course.get("family") or ""),
                public_offer_policy, set(allowed_course_ids), reference_now=reference_now)
            reasons.extend(native_reservation_reasons(course))
            if course.get("appointment_eligible") is not True or course.get("appointment_allowed") is not True:
                reasons.append("course_not_appointment_eligible")
            return reasons
        if canonical_operational_probe:
            from scripts.canonical_operational_probe import hard_block_audit
            result = publish(calculation, page_config, selected_courses, windows, reference_now,
                lambda *_: (None, None, None, "operational_rehearsal_no_routes"), lambda *_: (), (),
                verified_demand_only=True)
            if operational_route_shadow:
                # Diagnostic only: use the same local route construction and policy,
                # but never admit a route or serialize a URL into the proof.
                shadow_containers = active_containers(read_required_json(APPOINTMENT_CONTAINERS_PATH))
                result["operationalRouteShadow"] = route_shadow_counts(
                    calculation, selected_courses, windows, reference_now,
                    lambda window, start, cid: find_url(window, start, cid, shadow_containers,
                        loaded["location_resource_map"]), layered_public_reasons)
            result["canonicalOperationalAudit"] = hard_block_audit(loaded["canonical_demand"]["sessions"],
                calculation["projected_sources"], calculation["reports"], set(allowed_course_ids),
                selected=windows, closed=calculation["closed_windows"],
                primary_resource=effective_layered_policy["primary_resource"],
                horizon=selector_horizon(reference_now, 90), repeat_courses=selected_courses,
                repeat_scope=effective_layered_policy.get("full_class_consolidation_scope", "family"))
            if result.get("offers"):
                raise BlockSelectorInputError("Operational rehearsal must not produce offers")
        else:
            # Route admission is intentionally outside the canonical occupancy rehearsal.
            seated = seated_class_selector_offers(
                schedule_future_payload=loaded.get("schedule_future"), selected_courses=selected_courses,
                selected_course_ids=set(allowed_course_ids), course_rules=course_rules,
                minimum_enrollment=0) if page_config.get("include_seated_classes", True) else []
            result = publish(calculation, page_config, selected_courses, windows, reference_now,
                lambda window, start, cid: find_url(window, start, cid, containers, loaded["location_resource_map"]),
                layered_public_reasons, seated, verified_demand_only=protected_operational_replay,
                seated_route_verified=seated_route_verified)
            if protected_operational_replay:
                if canonical_packet_fingerprint(loaded["canonical_demand"]) != protected_packet_fingerprint:
                    raise BlockSelectorInputError("Protected replay mutated its canonical source packet")
                result["protectedOperationalReplayOnly"] = True
                result["protectedCanonicalPacketFingerprint"] = protected_packet_fingerprint
                result["protectedPublishedOfferFingerprint"] = protected_replay_offer_fingerprint(result)
        result["inputFiles"] = {"liveAvailabilitySnapshot": str(LIVE_AVAILABILITY_PATH),
            "courseConsumptionRules": str(COURSE_RULES_PATH), "layeredPolicy": str(layered_policy_path)}
        result["horizonDays"] = 90
        result["minimumLeadHours"] = int(public_offer_policy.get("minimum_lead_hours") or 0)
        return result

    # V1-only consolidation is not an input to the V2 calculation.
    consolidation_groups = course_consolidation_groups(load_block_schedule_page_configs())
    anchor_minimum_enrollment = max(1, int(page_config.get("same_day_anchor_minimum_enrollment") or 1))
    same_day_anchors = seated_family_anchors(
        schedule_future_payload=loaded.get("schedule_future"),
        selected_course_ids=set(allowed_course_ids),
        minimum_enrollment=anchor_minimum_enrollment,
        location_resource_map=loaded["location_resource_map"],
    ) if page_config.get("consolidate_after_seated_family_anchor") is True else []
    scheduled_day_anchors = seated_family_anchors(
        schedule_future_payload=loaded.get("schedule_future"),
        selected_course_ids=set(),
        minimum_enrollment=0,
        location_resource_map=loaded["location_resource_map"],
    )
    scheduled_day_anchors.extend(confirmed_calendar_training_anchors(live_availability_snapshot))
    shared_cooldown_days = int(page_config.get("shared_cooldown_days_after_booking") or 0)
    shared_cooldown_anchors = seated_family_anchors(
        schedule_future_payload=loaded.get("schedule_future"),
        selected_course_ids=set(allowed_course_ids),
        minimum_enrollment=max(1, int(page_config.get("shared_cooldown_minimum_enrollment") or 1)),
        location_resource_map=loaded["location_resource_map"],
    ) if shared_cooldown_days > 0 else []

    rejections: list[dict[str, Any]] = []
    rejection_counts_by_date: dict[str, Counter[str]] = defaultdict(Counter)
    blocks_seen = 0
    public_blocks_seen = 0
    offers: list[dict[str, Any]] = []
    for window_index, window in enumerate(sorted(windows, key=lambda item: (str(item.get("date")), str(item.get("start_time")))), start=1):
        blocks_seen += 1
        window_start, window_end = window_datetimes(window)
        location = clean_text(window.get("location_name") or UNKNOWN)
        instructor_name = clean_text(window.get("instructor_name") or UNKNOWN)
        person = people.get(normalize_key(window.get("person_id"))) or people.get(normalize_key(instructor_name))
        allowed_families = {str(item).strip() for item in window.get("allowed_course_families", [])}
        block_public_ok = public_location_allowed(location, public_location_policy)
        if block_public_ok:
            public_blocks_seen += 1
        for start in candidate_starts(window_start, window_end):
            for course in selected_courses:
                course_id = str(course["course_id"])
                course_family = str(course.get("course_family") or course.get("family") or "")
                required_duration_minutes = int(course["duration_minutes"])
                consumption_minutes = int(course["scheduler_consumption_minutes"])
                consumption_end = start + timedelta(minutes=consumption_minutes)
                context = {
                    "date": start.date().isoformat(),
                    "startTime": start.strftime("%H:%M"),
                    "displayStartTime": display_time(start),
                    "courseId": course_id,
                    "courseName": clean_text(
                        course.get("schedule_page_option", {}).get("display_label")
                        or course.get("clean_course_name")
                        or course.get("short_title")
                        or course_id
                    ),
                    "availabilityBlockId": clean_text(window.get("source_availability_window") or f"availability[{window_index}]"),
                    "availabilityWindow": f"{window_start.strftime('%H:%M')}-{window_end.strftime('%H:%M')}",
                    "sourceAvailabilityBlock": window.get("source_live_availability_block", {}),
                    "instructor": instructor_name,
                    "location": location,
                    "candidate_date": start.date().isoformat(),
                    "candidate_start": start.strftime("%H:%M"),
                    "course_id": course_id,
                    "required_duration_minutes": required_duration_minutes,
                    "open_window_start": window_start.strftime("%H:%M"),
                    "open_window_end": window_end.strftime("%H:%M"),
                }
                reasons: list[str] = []
                if course.get("appointment_eligible") is not True or course.get("appointment_allowed") is not True:
                    reasons.append("course_not_appointment_eligible")
                if allowed_families and course_family not in allowed_families:
                    reasons.append("course_family_not_allowed_by_availability")
                if not person:
                    reasons.append("missing_scheduler_enabled_person")
                elif not has_required_cert(person, course):
                    reasons.append("instructor_lacks_required_certification")
                if consumption_end > window_end:
                    reasons.append("INSUFFICIENT_CONTIGUOUS_TIME")
                if not block_public_ok:
                    reasons.append("location_not_allowed_by_public_policy")
                conflict, conflict_reason = generate_dynamic_offers.has_conflict(
                    start,
                    consumption_end,
                    generate_dynamic_offers.occupancy_candidates(occupancy_index, start, consumption_end),
                    location,
                    person or {},
                )
                if conflict:
                    reasons.append(
                        "REAL_CALENDAR_BLOCK"
                        if "live_availability_snapshot.blocked" in clean_text(conflict_reason)
                        else "REAL_CLASS_COLLISION"
                    )
                same_day_anchor = matching_same_day_anchor(
                    same_day_anchors,
                    day=start.date(),
                    instructor=instructor_name,
                    location=location,
                    location_resource_map=loaded["location_resource_map"],
                    offer_course_id=course_id,
                    consolidation_groups=consolidation_groups,
                )
                scheduled_day_anchor = scheduled_day_anchor_for_offer(
                    scheduled_day_anchors,
                    context,
                    location_resource_map=loaded["location_resource_map"],
                    consolidation_groups=consolidation_groups,
                )
                shared_cooldown_anchor = matching_shared_cooldown_anchor(
                    shared_cooldown_anchors,
                    day=start.date(),
                    cooldown_days=shared_cooldown_days,
                )
                reasons.extend(anchor_rejection_reasons(
                    same_day_anchor=same_day_anchor,
                    scheduled_day_anchor=scheduled_day_anchor,
                    shared_cooldown_anchor=shared_cooldown_anchor,
                ))
                appointment_day_id, container_id, url, url_blocker = find_url(
                    window,
                    start,
                    course_id,
                    containers,
                    loaded["location_resource_map"],
                )
                if url_blocker:
                    reasons.append(url_blocker)
                public_reasons = public_policy_reasons(
                    start,
                    course_id,
                    course_family,
                    public_offer_policy,
                    set(allowed_course_ids),
                    reference_now=reference_now,
                )
                public_reasons.extend(native_reservation_reasons(course))
                if reasons or public_reasons:
                    diagnostic_reasons = reasons + public_reasons
                    rejection_counts_by_date[context["date"]].update(reasons + public_reasons)
                    rejections.append({
                        **context,
                        "appointmentDayId": appointment_day_id,
                        "reasons": diagnostic_reasons,
                        "rejection_reason": diagnostic_rejection_reason(diagnostic_reasons),
                        "conflictReason": conflict_reason,
                        "sameDayFamilyAnchor": same_day_anchor,
                        "scheduledDayAnchor": scheduled_day_anchor,
                        "sharedCooldownAnchor": shared_cooldown_anchor,
                    })
                    continue
                offers.append({
                    **context,
                    "displayDate": display_date(start.date().isoformat()),
                    "courseFamily": course_family,
                    "certifyingBody": clean_text(course.get("brand") or course.get("provider") or page_config.get("certifying_body") or UNKNOWN),
                    "deliveryMode": clean_text(course.get("blended_classroom_skills") or course.get("delivery_type") or UNKNOWN),
                    "durationMinutes": course["duration_minutes"],
                    "setupBufferMinutes": course["setup_buffer_minutes"],
                    "cleanupBufferMinutes": course["cleanup_buffer_minutes"],
                    "schedulerConsumptionMinutes": consumption_minutes,
                    "schedulerConsumptionEnd": consumption_end.strftime("%H:%M"),
                    "appointmentDayId": appointment_day_id,
                    "matchedContainerId": container_id,
                    "appointmentUrl": url,
                    "publicSelectable": True,
                })

    offers.sort(key=lambda item: (str(item["date"]), str(item["startTime"]), str(item["courseId"])))

    # Dynamic availability has already passed its optimization gates above.
    # Existing inventory enters afterward and is subject only to hard public
    # eligibility, for every configured course family.
    if page_config.get("include_seated_classes", True) is True:
        offers.extend(
            seated_class_selector_offers(
                schedule_future_payload=loaded.get("schedule_future"),
                selected_courses=selected_courses,
                selected_course_ids=set(allowed_course_ids),
                course_rules=course_rules,
                minimum_enrollment=int(page_config.get("seated_class_minimum_enrollment") or 0),
            )
        )

    offers, hard_rejections, hard_issues = veto_calendar_collisions(offers, live_availability_snapshot)
    rejections.extend(hard_rejections)
    grouped_dates: dict[str, dict[str, Any]] = {}
    for offer in offers:
        date_group = grouped_dates.setdefault(
            offer["date"],
            {"date": offer["date"], "displayDate": offer["displayDate"], "startTimes": {}},
        )
        start_group = date_group["startTimes"].setdefault(
            offer["startTime"],
            {"startTime": offer["startTime"], "displayStartTime": offer["displayStartTime"], "courses": []},
        )
        start_group["courses"].append(offer)

    dates = []
    for date_group in grouped_dates.values():
        start_times = []
        for start_group in date_group["startTimes"].values():
            start_group["courses"].sort(key=lambda item: (allowed_course_ids.index(item["courseId"]) if item["courseId"] in allowed_course_ids else 999, item["courseName"]))
            start_times.append(start_group)
        start_times.sort(key=lambda item: item["startTime"])
        dates.append({**date_group, "startTimes": start_times})
    dates.sort(key=lambda item: item["date"])

    rejected_counts = Counter(reason for item in rejections for reason in item["reasons"])
    block_windows = {offer["availabilityWindow"] for offer in offers}
    source_generated_at = live_snapshot_generated_at(live_availability_snapshot)
    payload = {
        "generatedAt": source_generated_at.isoformat() if source_generated_at else AS_OF_DATE.isoformat(),
        "pilot": "block_start_time_selector",
        "pageKey": page_key,
        "pageConfig": page_config,
        "readOnlyDataBuild": True,
        "publicPage": clean_text(page_config.get("output_path") or ""),
        "asOfDate": reference_now.date().isoformat(),
        "availability_source_used": availability_stats["availability_source_used"],
        "availability_fallback_used": availability_stats["availability_fallback_used"],
        "availabilitySource": availability_stats,
        "whole_block_presented_as_class": False,
        "horizonDays": int(public_offer_policy.get("maximum_days_out") or 0),
        "minimumLeadHours": int(public_offer_policy.get("minimum_lead_hours") or 0),
        "configuredMinimumLeadHours": int(public_offer_policy.get("minimum_lead_hours") or 0),
        "publicOfferEligibilityMode": "STANDARD",
        "inputFiles": {
            "liveAvailabilitySnapshot": str(LIVE_AVAILABILITY_PATH),
            "courseConsumptionRules": str(COURSE_RULES_PATH),
            "courseCatalog": str(COURSE_CATALOG_PATH),
            "peopleCatalog": str(PEOPLE_CATALOG_PATH),
            "publicOfferPolicy": str(PUBLIC_OFFER_POLICY_PATH),
            "publicLocationPolicy": str(PUBLIC_LOCATION_POLICY_PATH),
            "appointmentContainers": str(APPOINTMENT_CONTAINERS_PATH),
            "sessionsCurrent": str(SESSIONS_CURRENT_PATH),
            "scheduleFuture": str(SCHEDULE_FUTURE_PATH),
            "blockSchedulePages": str(BLOCK_SCHEDULE_PAGES_PATH),
        },
        "counts": {
            "availabilityBlocksFound": availability_stats["available_blocks_read"],
            "availabilityBlocksEvaluated": blocks_seen,
            "publicLocationBlocksEvaluated": public_blocks_seen,
            "publicSelectableOfferCount": len(offers),
            "publicSelectableDateCount": len(dates),
            "publicSelectableStartTimeCount": sum(len(item["startTimes"]) for item in dates),
            "rejectedOfferCount": len(rejections),
            "suppressedStaleOrOrphanedOfferCount": 0,
            "wholeBlockPresentedAsClass": False,
        },
        "liveAvailabilityGuard": {
            "enabled": True,
            "liveAvailabilitySnapshot": str(LIVE_AVAILABILITY_PATH),
            "renderedDates": sorted(grouped_dates),
            "sourceBlocksUsed": sorted(
                {
                    offer["availabilityBlockId"]
                    for offer in offers
                    if clean_text(offer.get("availabilityBlockId"))
                }
            ),
            "approvedInverseSourceCalendarIds": availability_stats.get("approved_inverse_source_calendar_ids", []),
            "approvedInverseBlocksUsed": availability_stats.get("approved_inverse_blocks_used", []),
            "approvedInverseBlocksUsedCount": availability_stats.get("approved_inverse_blocks_used_count", 0),
            "unapprovedInverseBlocksSuppressedCount": availability_stats.get("unapproved_inverse_blocks_suppressed_count", 0),
            "suppressedAvailableBlocks": availability_stats.get("suppressed_available_blocks", []),
            "suppressedAvailableBlockDates": availability_stats.get("suppressed_available_block_dates", []),
            "suppressedStaleOrOrphanedOffers": [],
            "suppressedDates": [],
        },
        "proof": {
            "whole_block_presented_as_class": False,
            "availability_windows_are_not_rendered_as_class_times": True,
            "availabilityWindowsThatGeneratedOffers": sorted(block_windows),
            "visibleStartLabels": sorted({offer["displayStartTime"] for offer in offers})[:20],
        },
        "dates": dates,
        "offers": offers,
        "rejectedCourseStartTimes": rejections,
        "reconciliationIssues": hard_issues,
        "rejectionReasonCounts": dict(rejected_counts.most_common()),
    }
    return resolve_selector_payload(payload)
