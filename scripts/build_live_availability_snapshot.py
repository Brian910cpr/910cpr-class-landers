from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
AUDIT_DIR = ROOT / "data" / "audit"
CALENDAR_SOURCES_PATH = ROOT / "data" / "config" / "calendar_sources.json"
LAYERED_POLICY_PATH = ROOT / "data" / "config" / "layered_scheduling_policy.json"
PEOPLE_CATALOG_PATH = ROOT / "data" / "config" / "people_catalog.json"
COURSE_CATALOG_PATH = ROOT / "data" / "config" / "course_catalog.json"
APPOINTMENT_CONTAINERS_PATH = ROOT / "data" / "inventory" / "appointment_containers.json"
RECHECK_REQUIREMENTS_PATH = AUDIT_DIR / "live_availability_recheck_requirements.json"
SNAPSHOT_PATH = AUDIT_DIR / "live_availability_snapshot_preview.json"
REPORT_PATH = AUDIT_DIR / "live_availability_snapshot_report.md"
RUNTIME_CALENDAR_SNAPSHOT_DIR = ROOT / "data" / "runtime" / "calendar_snapshots"

LOCAL_SNAPSHOT_CANDIDATES = [
    ROOT / "data" / "calendar" / "live_calendar_events_snapshot.json",
    AUDIT_DIR / "live_calendar_events_snapshot.json",
    ROOT / "data" / "inventory" / "live_calendar_events_snapshot.json",
]

UNKNOWN = "UNKNOWN"
LOCAL_TZ = ZoneInfo("America/New_York")
DEFAULT_LOCATION_BY_KEY = {
    "shipyard": "NC - Wilmington: 4018 Shipyard Blvd @ 910CPR's Office",
}
DEFAULT_INVERSE_EXPANSION_HORIZON_DAYS = 60
DEFAULT_INVERSE_EXPANSION_MIN_GAP_MINUTES = 90
DEFAULT_SETUP_BUFFER_MINUTES = 15
DEFAULT_CLEANUP_BUFFER_MINUTES = 30
START_INCREMENT_MINUTES = 15

MODE_TO_SOURCE_TYPE = {
    "explicit_availability": "google_calendar",
    "inverse_blocking": "inverse_google_calendar",
    "blocking": "blocking_calendar",
    "occupancy": "occupancy_calendar",
}


def read_json(path: Path) -> tuple[Any | None, str | None]:
    if not path.exists():
        return None, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except json.JSONDecodeError as exc:
        return None, f"invalid_json: {exc}"
    except OSError as exc:
        return None, f"read_error: {exc}"


def clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def normalize_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", clean_text(value).lower()).strip("_")


def parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    text = clean_text(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed
    return parsed.astimezone(LOCAL_TZ).replace(tzinfo=None)


def parse_date(value: Any) -> date | None:
    text = clean_text(value)
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def int_or_default(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_hhmm(value: Any, default: time) -> time:
    text = clean_text(value)
    if text == "24:00":
        return time(23, 59, 59)
    try:
        return datetime.strptime(text, "%H:%M").time()
    except ValueError:
        return default


def ceil_to_increment(value: datetime, minutes: int = START_INCREMENT_MINUTES) -> datetime:
    discard = value.minute % minutes
    if discard == 0 and value.second == 0 and value.microsecond == 0:
        return value.replace(second=0, microsecond=0)
    rounded = value + timedelta(minutes=(minutes - discard if discard else minutes))
    return rounded.replace(second=0, microsecond=0)


def has_explicit_time(value: Any) -> bool:
    text = clean_text(value)
    if not text:
        return False
    return "T" in text or bool(re.search(r"\b\d{1,2}:\d{2}\b", text))


def raw_value_has_time(value: Any) -> bool:
    text = clean_text(value)
    if not text:
        return False
    if re.fullmatch(r"\d{8}", text):
        return False
    return "T" in text or bool(re.search(r"\b\d{1,2}:?\d{2}\b", text))


def is_all_day_event(event: dict[str, Any]) -> bool:
    if event.get("all_day") is True:
        return True
    raw_start = event.get("start_raw")
    raw_end = event.get("end_raw")
    if raw_start or raw_end:
        return not raw_value_has_time(raw_start) and not raw_value_has_time(raw_end)
    raw_properties = event.get("raw_properties")
    if isinstance(raw_properties, dict):
        dt_start = raw_properties.get("DTSTART")
        dt_end = raw_properties.get("DTEND")
        if dt_start or dt_end:
            return not raw_value_has_time(dt_start) and not raw_value_has_time(dt_end)
    return False


def is_standard_time_increment(value: datetime) -> bool:
    return value.minute % 15 == 0


def event_policy_reason_codes(source: dict[str, Any], event: dict[str, Any], start: datetime | None, end: datetime | None) -> list[str]:
    if not start or not end:
        return ["event_missing_parseable_start_or_end"]

    raw_start = event.get("start") or event.get("start_at") or event.get("start_datetime")
    raw_end = event.get("end") or event.get("end_at") or event.get("end_datetime")
    explicit_time = has_explicit_time(raw_start) and has_explicit_time(raw_end) and not is_all_day_event(event)
    all_day_allowed = bool(source.get("all_day_means_available"))
    reasons: list[str] = []

    if not explicit_time and not all_day_allowed:
        reasons.append("all_day_without_time")
    if end <= start:
        reasons.append("invalid_time_range")
    if (
        explicit_time
        and not is_blocking_event(event)
        and not bool(source.get("allow_non_standard_time_increment"))
        and (not is_standard_time_increment(start) or not is_standard_time_increment(end))
    ):
        reasons.append("non_standard_time_increment")
    return reasons


def event_time_validation(source: dict[str, Any], event: dict[str, Any]) -> tuple[datetime | None, datetime | None, str | None, list[str]]:
    raw_start = event.get("start") or event.get("start_at") or event.get("start_datetime")
    raw_end = event.get("end") or event.get("end_at") or event.get("end_datetime")
    start = parse_dt(raw_start)
    end = parse_dt(raw_end)
    reasons = event_policy_reason_codes(source, event, start, end)
    return start, end, reasons[0] if reasons else None, reasons


def calendar_sources(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("calendar_sources"), list):
        return []
    return [source for source in payload["calendar_sources"] if isinstance(source, dict)]


def people_lookup(payload: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("people"), list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    first_names: dict[str, list[dict[str, Any]]] = {}
    for person in payload["people"]:
        if not isinstance(person, dict):
            continue
        display = clean_text(person.get("display_name"))
        email = clean_text(person.get("email"))
        keys = {
            normalize_key(person.get("person_id")),
            normalize_key(display),
            normalize_key(email),
            normalize_key(email.split("@", 1)[0] if "@" in email else ""),
        }
        first = normalize_key(display.split(" ")[0]) if display else ""
        if first:
            first_names.setdefault(first, []).append(person)
        for key in keys:
            if key:
                out[key] = person
    for first, matches in first_names.items():
        if len(matches) == 1 and first not in out:
            out[first] = matches[0]
    return out


def allowed_families_for_person(person: dict[str, Any] | None, course_catalog: Any) -> list[str]:
    if not isinstance(person, dict) or not isinstance(course_catalog, dict):
        return []
    codes = {
        str(cert.get("certification_code"))
        for cert in person.get("certifications", [])
        if isinstance(cert, dict) and cert.get("certification_code")
    }
    families = set()
    for course in course_catalog.get("courses", []):
        if not isinstance(course, dict):
            continue
        reqs = {str(item) for item in course.get("required_instructor_certifications", [])}
        if codes & reqs and course.get("family"):
            families.add(str(course["family"]))
    return sorted(families)


def shortest_course_consumption_minutes(person: dict[str, Any] | None, course_catalog: Any) -> int:
    if not isinstance(course_catalog, dict):
        return DEFAULT_INVERSE_EXPANSION_MIN_GAP_MINUTES
    families = set(allowed_families_for_person(person, course_catalog))
    shortest: int | None = None
    for course in course_catalog.get("courses", []):
        if not isinstance(course, dict):
            continue
        if course.get("appointment_allowed") is not True:
            continue
        if families and str(course.get("family") or "") not in families:
            continue
        duration = course.get("duration_minutes")
        try:
            duration_minutes = int(duration)
        except (TypeError, ValueError):
            continue
        setup = int_or_default(course.get("setup_buffer_minutes"), DEFAULT_SETUP_BUFFER_MINUTES)
        cleanup = int_or_default(course.get("cleanup_buffer_minutes"), DEFAULT_CLEANUP_BUFFER_MINUTES)
        total = duration_minutes + setup + cleanup
        if shortest is None or total < shortest:
            shortest = total
    return shortest or DEFAULT_INVERSE_EXPANSION_MIN_GAP_MINUTES


def active_appointment_containers(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("containers"), list):
        return []
    return [
        container for container in payload["containers"]
        if isinstance(container, dict) and clean_text(container.get("status")).lower() == "active"
    ]


def container_matches_source(container: dict[str, Any], source: dict[str, Any], person: dict[str, Any] | None) -> bool:
    container_name = normalize_key(container.get("instructor_name"))
    source_keys = {
        normalize_key(source.get("owner_instructor_key")),
        normalize_key(source.get("instructor_key")),
    }
    if person:
        display = clean_text(person.get("display_name"))
        source_keys.add(normalize_key(display))
        if display:
            source_keys.add(normalize_key(display.split(" ")[0]))
        source_keys.add(normalize_key(person.get("person_id")))
    source_keys = {key for key in source_keys if key}
    return bool(container_name and (container_name in source_keys or any(key and key in container_name for key in source_keys)))


def appointment_container_date_ranges(source: dict[str, Any], person: dict[str, Any] | None, appointment_payload: Any,
                                      *, strict_container_owners=None) -> list[tuple[date, date, dict[str, Any]]]:
    ranges: list[tuple[date, date, dict[str, Any]]] = []
    for container in active_appointment_containers(appointment_payload):
        if strict_container_owners is not None:
            pid = (person or {}).get("person_id")
            if not pid or strict_container_owners.get(str(container.get("container_id") or "")) != pid:
                continue
        elif not container_matches_source(container, source, person):
            continue
        first = parse_date(container.get("first_valid_date"))
        last = parse_date(container.get("last_valid_date"))
        if first and last and last >= first:
            ranges.append((first, last, container))
    return ranges


def date_in_container_ranges(value: date, ranges: list[tuple[date, date, dict[str, Any]]]) -> bool:
    return any(first <= value <= last for first, last, _container in ranges)


def source_snapshot_present(snapshot_payload: Any, source_key: str) -> bool:
    if not isinstance(snapshot_payload, dict):
        return False
    events_by_source = snapshot_payload.get("events_by_source")
    if isinstance(events_by_source, dict) and source_key in events_by_source:
        return True
    if source_key in snapshot_payload:
        return True
    if isinstance(snapshot_payload.get("events"), list):
        return any(isinstance(event, dict) and event.get("calendar_source_key") == source_key for event in snapshot_payload["events"])
    return False


def subtract_intervals(open_intervals: list[tuple[datetime, datetime]], blockers: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    remaining = open_intervals
    for block_start, block_end in sorted(blockers):
        next_remaining: list[tuple[datetime, datetime]] = []
        for start, end in remaining:
            if block_end <= start or block_start >= end:
                next_remaining.append((start, end))
                continue
            if block_start > start:
                next_remaining.append((start, min(block_start, end)))
            if block_end < end:
                next_remaining.append((max(block_end, start), end))
        remaining = [(start, end) for start, end in next_remaining if end > start]
    return remaining


def make_blocking_event_block(source: dict[str, Any], event: dict[str, Any], person: dict[str, Any] | None, start: datetime, end: datetime) -> dict[str, Any]:
    location_key = source.get("default_location_key")
    source_location = clean_text(event.get("location"))
    location_name = source_location or DEFAULT_LOCATION_BY_KEY.get(str(location_key), UNKNOWN)
    return {
        "instructor_name": person.get("display_name") if person else clean_text(source.get("owner_instructor_key") or source.get("instructor_key") or UNKNOWN).title(),
        "person_id": person.get("person_id", UNKNOWN) if person else UNKNOWN,
        "start_datetime": start.isoformat(),
        "end_datetime": end.isoformat(),
        "date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "availability_status": "blocked",
        "availability_location_mode": clean_text(source.get("availability_location_mode") or "instructor_time_only") or "instructor_time_only",
        "source_location": source_location or UNKNOWN,
        "location_name": location_name,
        "allowed_course_families": [],
        "source_calendar_id": source.get("calendar_source_key", UNKNOWN),
        "source_event_id": event.get("id") or event.get("event_id") or UNKNOWN,
        "summary": clean_text(event.get("summary") or event.get("title") or UNKNOWN),
        "source_type": source_type(source),
        "reasons": [
            "read_only_preview",
            "local_calendar_snapshot",
            "inverse_calendar_blocking_event",
        ],
    }


def make_inverse_gap_block(source: dict[str, Any], person: dict[str, Any] | None, course_catalog: Any, start: datetime, end: datetime, index: int) -> dict[str, Any]:
    location_key = source.get("default_location_key")
    location_name = DEFAULT_LOCATION_BY_KEY.get(str(location_key), UNKNOWN)
    return {
        "instructor_name": person.get("display_name") if person else clean_text(source.get("owner_instructor_key") or source.get("instructor_key") or UNKNOWN).title(),
        "person_id": person.get("person_id", UNKNOWN) if person else UNKNOWN,
        "start_datetime": start.isoformat(),
        "end_datetime": end.isoformat(),
        "date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "availability_status": "available",
        "availability_location_mode": clean_text(source.get("availability_location_mode") or "instructor_time_only") or "instructor_time_only",
        "source_location": UNKNOWN,
        "location_name": location_name,
        "allowed_course_families": allowed_families_for_person(person, course_catalog),
        "source_calendar_id": source.get("calendar_source_key", UNKNOWN),
        "source_event_id": f"{source.get('calendar_source_key', UNKNOWN)}:inverse_gap:{index}",
        "source_type": source_type(source),
        "inverse_generated": True,
        "reasons": [
            "read_only_preview",
            "local_calendar_snapshot",
            "inverse_blocking_gap_expansion",
            "default_open_minus_blocking_events",
        ],
    }


def inverse_expansion_horizon(source: dict[str, Any], container_ranges: list[tuple[date, date, dict[str, Any]]]) -> tuple[datetime, datetime]:
    configured_start = parse_dt(source.get("inverse_expansion_start_datetime"))
    start = configured_start or datetime.now(LOCAL_TZ).replace(tzinfo=None)
    start = ceil_to_increment(start)
    horizon_days = int_or_default(source.get("inverse_expansion_horizon_days"), DEFAULT_INVERSE_EXPANSION_HORIZON_DAYS)
    end = start + timedelta(days=horizon_days)
    if container_ranges:
        latest_container_end = max(last for _first, last, _container in container_ranges)
        container_end = datetime.combine(latest_container_end + timedelta(days=1), time.min)
        end = min(end, container_end)
    return start, end


def expand_inverse_availability(
    source: dict[str, Any],
    events: list[dict[str, Any]],
    person: dict[str, Any] | None,
    course_catalog: Any,
    appointment_payload: Any,
    *, strict_container_owners=None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    source_key = str(source.get("calendar_source_key") or UNKNOWN)
    blocks: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    strict = strict_container_owners is not None
    container_ranges = appointment_container_date_ranges(source, person, appointment_payload,
                                                          strict_container_owners=strict_container_owners)
    invalid_inverse_owner = strict and not person
    require_container = bool(source.get("inverse_expansion_require_active_appointment_container", True))
    if invalid_inverse_owner or (require_container and not container_ranges):
        blocked.append({
            "calendar_source_key": source_key,
            "source_type": source_type(source),
            "reason_code": "no_active_appointment_container_coverage",
            "message": "Inverse availability expansion requires active appointment container coverage for this instructor.",
        })
        if not strict:
            return blocks, blocked, 0

    horizon_start, horizon_end = inverse_expansion_horizon(source, container_ranges)
    day_start_time = parse_hhmm(source.get("inverse_expansion_day_start_time"), time.min)
    day_end_text = clean_text(source.get("inverse_expansion_day_end_time") or "24:00")
    day_end_time = time.max if day_end_text == "24:00" else parse_hhmm(day_end_text, time.max)
    min_gap_minutes = int_or_default(
        source.get("inverse_expansion_min_gap_minutes"),
        shortest_course_consumption_minutes(person, course_catalog),
    )

    blocking_intervals: list[tuple[datetime, datetime]] = []
    dns_markers = 0
    for event in events:
        start, end, invalid_reason, reason_codes = event_time_validation(source, event)
        if invalid_reason or not start or not end:
            reason_code = invalid_reason or "event_missing_parseable_start_or_end"
            blocked.append({
                "calendar_source_key": source_key,
                "source_event_id": event.get("id") or event.get("event_id") or UNKNOWN,
                "source_type": source_type(source),
                "reason_code": reason_code,
                "all_reason_codes": reason_codes or [reason_code],
                "message": "Calendar event was not usable as an inverse blocking interval.",
            })
            continue
        if "dns" in event_text(event) or "do not schedule" in event_text(event):
            dns_markers += 1
        blocking_intervals.append((start, end))
        blocks.append(make_blocking_event_block(source, event, person, start, end))

    if invalid_inverse_owner or (strict and require_container and not container_ranges):
        return blocks, blocked, dns_markers  # missing routing authority cannot erase occupancy
    open_intervals: list[tuple[datetime, datetime]] = []
    cursor_day = horizon_start.date()
    while datetime.combine(cursor_day, time.min) < horizon_end:
        if not require_container or date_in_container_ranges(cursor_day, container_ranges):
            open_start = max(horizon_start, datetime.combine(cursor_day, day_start_time))
            open_end = min(horizon_end, datetime.combine(cursor_day, day_end_time))
            if day_end_text == "24:00":
                open_end = min(horizon_end, datetime.combine(cursor_day + timedelta(days=1), time.min))
            if open_end > open_start:
                open_intervals.append((open_start, open_end))
        cursor_day += timedelta(days=1)

    gaps = subtract_intervals(open_intervals, blocking_intervals)
    gap_index = 0
    for gap_start, gap_end in gaps:
        gap_start = ceil_to_increment(gap_start)
        gap_end = gap_end.replace(second=0, microsecond=0)
        if gap_end <= gap_start:
            continue
        if int((gap_end - gap_start).total_seconds() // 60) < min_gap_minutes:
            blocked.append({
                "calendar_source_key": source_key,
                "source_type": source_type(source),
                "reason_code": "inverse_gap_shorter_than_minimum_consumption",
                "message": "Inverse-generated open gap is shorter than the configured minimum course consumption window.",
                "start_datetime": gap_start.isoformat(),
                "end_datetime": gap_end.isoformat(),
            })
            continue
        gap_index += 1
        blocks.append(make_inverse_gap_block(source, person, course_catalog, gap_start, gap_end, gap_index))

    return blocks, blocked, dns_markers


def load_runtime_snapshots() -> tuple[Path | None, Any | None, dict[str, str]]:
    missing = {}
    if not RUNTIME_CALENDAR_SNAPSHOT_DIR.exists():
        missing[str(RUNTIME_CALENDAR_SNAPSHOT_DIR)] = "missing"
        return None, None, missing
    snapshot_files = sorted(RUNTIME_CALENDAR_SNAPSHOT_DIR.glob("*.json"))
    if not snapshot_files:
        missing[str(RUNTIME_CALENDAR_SNAPSHOT_DIR)] = "no_snapshot_files"
        return None, None, missing

    events_by_source: dict[str, list[dict[str, Any]]] = {}
    loaded_files = []
    source_evidence = {}
    ambiguous_exports = set()
    possible_events_by_source = {}
    for path in snapshot_files:
        payload, error = read_json(path)
        if error:
            missing[str(path)] = error
            continue
        if not isinstance(payload, dict):
            missing[str(path)] = "invalid_snapshot_shape"
            continue
        source_key = str(payload.get("calendar_source_id") or path.stem)
        raw_events = payload.get("events", [])
        if (source_key in source_evidence or not isinstance(payload.get("events"), list)
                or (isinstance(raw_events, list) and any(not isinstance(event, dict) for event in raw_events))):
            ambiguous_exports.add(source_key)
        usable_events = [event for event in raw_events if isinstance(event, dict)] if isinstance(raw_events, list) else []
        events_by_source[source_key] = usable_events
        possible_events_by_source.setdefault(source_key, []).extend(usable_events)
        source_evidence[source_key] = {key: payload.get(key) for key in
            ("generated_at", "date_range", "export_status", "warnings", "skipped", "calendar_id")}
        loaded_files.append(str(path))

    if not loaded_files:
        return None, None, missing
    return RUNTIME_CALENDAR_SNAPSHOT_DIR, {
        "snapshot_source": "runtime_calendar_snapshots",
        "snapshot_files": loaded_files,
        "source_evidence": source_evidence,
        "ambiguous_exports": sorted(ambiguous_exports),
        "ambiguous_events_by_source": {key: possible_events_by_source[key] for key in ambiguous_exports},
        "events_by_source": events_by_source,
    }, missing


def find_local_snapshot() -> tuple[Path | None, Any | None, dict[str, str]]:
    missing = {}
    runtime_path, runtime_payload, runtime_missing = load_runtime_snapshots()
    missing.update(runtime_missing)
    if runtime_payload is not None:
        return runtime_path, runtime_payload, missing

    for path in LOCAL_SNAPSHOT_CANDIDATES:
        payload, error = read_json(path)
        if error:
            missing[str(path)] = error
            continue
        return path, payload, missing
    return None, None, missing


def source_type(source: dict[str, Any]) -> str:
    mode = str(source.get("calendar_mode") or source.get("mode") or "").strip()
    return MODE_TO_SOURCE_TYPE.get(mode, mode or UNKNOWN)


def event_text(event: dict[str, Any]) -> str:
    return " ".join(clean_text(event.get(key)) for key in ("summary", "title", "description", "notes")).lower()


def is_blocking_event(event: dict[str, Any]) -> bool:
    text = event_text(event)
    return any(marker in text for marker in ("dns", "do not schedule", "adr", "employment", "personal", "unavailable", "travel"))


def is_confirmed_training_class(source: dict[str, Any], event: dict[str, Any]) -> bool:
    """Identify intentionally labeled, busy training events without guessing from course words."""
    prefixes = [
        clean_text(value).lower()
        for value in source.get("confirmed_training_class_title_prefixes", [])
        if clean_text(value)
    ]
    title = clean_text(event.get("summary") or event.get("title")).lower()
    status = clean_text(event.get("status") or "CONFIRMED").upper()
    transparency = clean_text(event.get("transparency") or event.get("transp") or "OPAQUE").upper()
    return bool(
        prefixes
        and any(title.startswith(prefix) for prefix in prefixes)
        and status == "CONFIRMED"
        and transparency != "TRANSPARENT"
    )


def confirmed_training_course(event: dict[str, Any], course_catalog: Any) -> dict[str, Any] | None:
    """Resolve a labeled class to the unique catalog course whose title fits the event."""
    if not isinstance(course_catalog, dict):
        return None
    event_tokens = set(normalize_key(event.get("summary") or event.get("title")).split("_"))
    ignored = {"confirmed", "class", "heartsaver", "course", "training", "in", "person"}
    start = parse_dt(event.get("start"))
    end = parse_dt(event.get("end"))
    event_minutes = int((end - start).total_seconds() // 60) if start and end else 0
    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for course in course_catalog.get("courses", []):
        if not isinstance(course, dict):
            continue
        title_tokens = set(normalize_key(course.get("official_title") or course.get("short_title")).split("_")) - ignored
        if not title_tokens or not title_tokens.issubset(event_tokens):
            continue
        duration = int_or_default(course.get("duration_minutes"), 0)
        candidates.append((abs(duration - event_minutes) if duration and event_minutes else 99999, -len(title_tokens), course))
    candidates.sort(key=lambda item: (item[0], item[1], clean_text(item[2].get("course_id"))))
    if not candidates or (len(candidates) > 1 and candidates[0][:2] == candidates[1][:2]):
        return None
    return candidates[0][2]


def events_for_source(snapshot_payload: Any, source_key: str) -> list[dict[str, Any]]:
    if not isinstance(snapshot_payload, dict):
        return []
    raw = snapshot_payload.get("events_by_source", {}).get(source_key)
    if raw is None:
        raw = snapshot_payload.get(source_key)
    if raw is None and isinstance(snapshot_payload.get("events"), list):
        raw = [event for event in snapshot_payload["events"] if isinstance(event, dict) and event.get("calendar_source_key") == source_key]
    return [event for event in raw if isinstance(event, dict)] if isinstance(raw, list) else []


def normalize_event_block(source: dict[str, Any], event: dict[str, Any], person: dict[str, Any] | None, course_catalog: Any) -> dict[str, Any] | None:
    start, end, invalid_reason, _reason_codes = event_time_validation(source, event)
    if invalid_reason or not start or not end:
        return None
    stype = source_type(source)
    confirmed_training_class = is_confirmed_training_class(source, event)
    matched_course = confirmed_training_course(event, course_catalog) if confirmed_training_class else None
    blocking = confirmed_training_class or is_blocking_event(event) or stype in {"blocking_calendar", "occupancy_calendar"}
    status = "blocked" if blocking else "available"
    location_key = source.get("default_location_key")
    source_location = clean_text(event.get("location"))
    location_name = source_location or DEFAULT_LOCATION_BY_KEY.get(str(location_key), UNKNOWN)
    location_mode = clean_text(source.get("availability_location_mode") or "location_specific") or "location_specific"
    return {
        "instructor_name": person.get("display_name") if person else clean_text(source.get("owner_instructor_key") or source.get("instructor_key") or UNKNOWN).title(),
        "person_id": person.get("person_id", UNKNOWN) if person else UNKNOWN,
        "start_datetime": start.isoformat(),
        "end_datetime": end.isoformat(),
        "date": start.date().isoformat(),
        "end_date": end.date().isoformat(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "availability_status": status,
        "availability_location_mode": location_mode,
        "source_location": source_location or UNKNOWN,
        "location_name": location_name,
        "allowed_course_families": [] if blocking else allowed_families_for_person(person, course_catalog),
        "source_calendar_id": source.get("calendar_source_key", UNKNOWN),
        "source_event_id": event.get("id") or event.get("event_id") or UNKNOWN,
        "summary": clean_text(event.get("summary") or event.get("title") or UNKNOWN),
        "source_type": stype,
        "confirmed_training_class": confirmed_training_class,
        "confirmed_training_course_id": clean_text(matched_course.get("course_id")) if matched_course else "",
        "confirmed_training_course_name": clean_text(matched_course.get("official_title")) if matched_course else "",
        "reasons": [
            "read_only_preview",
            "local_calendar_snapshot",
            "confirmed_training_class" if confirmed_training_class else ("blocking_marker_detected" if blocking else "offerable_calendar_window"),
        ],
    }


def build_snapshot(
    calendar_payload: Any,
    people_payload: Any,
    course_payload: Any,
    local_snapshot_payload: Any,
    appointment_payload: Any | None = None,
    *, identity_policy=None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    sources = calendar_sources(calendar_payload)
    people = people_lookup(people_payload)
    strict = identity_policy is not None
    if strict:
        strict_people, source_owners, _required = calendar_identity_inputs(calendar_payload, people_payload, identity_policy)
        configured_containers = identity_policy.get("verified_appointment_container_owners")
        strict_containers = configured_containers if isinstance(configured_containers, dict) else {}
    blocks: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    dns_markers = 0
    instructors_mapped = []
    for source in sources:
        source_key = str(source.get("calendar_source_key") or UNKNOWN)
        instructor_key = source.get("owner_instructor_key") or source.get("instructor_key")
        person = (strict_people.get(source_owners.get(source_key)) if strict
                  else people.get(normalize_key(instructor_key)))
        if person:
            instructors_mapped.append({
                "calendar_source_key": source_key,
                "person_id": person.get("person_id", UNKNOWN),
                "display_name": person.get("display_name", UNKNOWN),
            })
        events = events_for_source(local_snapshot_payload, source_key)
        if strict and isinstance(local_snapshot_payload, dict):
            alternatives = local_snapshot_payload.get("ambiguous_events_by_source", {})
            if source_key in alternatives:
                events = alternatives[source_key]  # deny coverage, retain every plausible occupied interval
        snapshot_present = source_snapshot_present(local_snapshot_payload, source_key)
        if not events and not snapshot_present:
            blocked.append({
                "calendar_source_key": source_key,
                "source_type": source_type(source),
                "reason_code": "local_calendar_snapshot_missing",
                "message": "No local/mock calendar event snapshot found for this source; no availability blocks generated.",
            })
            continue
        if source_type(source) == "inverse_google_calendar" and source.get("inverse_expansion_enabled", True) is not False:
            inverse_blocks, inverse_blocked, inverse_dns_markers = expand_inverse_availability(
                source,
                events,
                person,
                course_payload,
                appointment_payload or {},
                strict_container_owners=strict_containers if strict else None,
            )
            blocks.extend(inverse_blocks)
            blocked.extend(inverse_blocked)
            dns_markers += inverse_dns_markers
            continue
        for event in events:
            _start, _end, invalid_reason, reason_codes = event_time_validation(source, event)
            block = normalize_event_block(source, event, person, course_payload)
            if not block:
                reason_code = invalid_reason or "event_missing_parseable_start_or_end"
                messages = {
                    "event_missing_parseable_start_or_end": "Calendar event did not include parseable start/end datetimes.",
                    "invalid_time_range": "Calendar event end is not after start; no offerable availability was generated.",
                    "all_day_without_time": "Calendar event has no explicit start/end time and all_day_means_available is false; no offerable availability was generated.",
                    "non_standard_time_increment": "Calendar event start/end is not on a standard 15-minute increment and allow_non_standard_time_increment is false; no offerable availability was generated.",
                }
                blocked.append({
                    "calendar_source_key": source_key,
                    "source_event_id": event.get("id") or event.get("event_id") or UNKNOWN,
                    "source_type": source_type(source),
                    "reason_code": reason_code,
                    "all_reason_codes": reason_codes or [reason_code],
                    "message": messages.get(reason_code, "Calendar event was not usable as an availability block."),
                })
                continue
            if "dns" in event_text(event) or "do not schedule" in event_text(event):
                dns_markers += 1
            if not strict or person or block.get("availability_status") == "blocked":
                blocks.append(block)
    stats = {
        "configured_calendar_sources_found": len(sources),
        "instructors_mapped": instructors_mapped,
        "blocks_generated": len(blocks),
        "blocks_blocked": len(blocked),
        "dns_markers_found": dns_markers,
        "blocked_reason_counts": dict(Counter(item["reason_code"] for item in blocked)),
        "blocked_all_reason_counts": dict(Counter(reason for item in blocked for reason in item.get("all_reason_codes", [item["reason_code"]]))),
        "source_type_counts": dict(Counter(source_type(source) for source in sources)),
        "availability_status_counts": dict(Counter(block["availability_status"] for block in blocks)),
        "inverse_generated_availability_blocks": sum(1 for block in blocks if block.get("inverse_generated") is True),
        "inverse_blocking_event_blocks": sum(1 for block in blocks if "inverse_calendar_blocking_event" in block.get("reasons", [])),
        "confirmed_training_class_blocks": sum(1 for block in blocks if block.get("confirmed_training_class") is True),
    }
    return blocks, blocked, stats


def verified_inverse_time_probe(calendar_payload, people_payload, course_payload,
                                snapshot, identity_policy, *, now):
    """Restricted owner time geometry only. Not room, qualification or routing proof.

    This path is called only by the no-publish release probe. It has no input
    for booking containers and does not change or supply public availability.
    For now, require exactly one owned inverse source; additional calendars
    need a reviewed union of their blockers, not assumed coverage.
    """
    empty = {"status": "unverified", "windows": [], "blocks": []}
    if (not isinstance(now, datetime) or now.utcoffset() is None
            or not isinstance(identity_policy, dict) or not isinstance(snapshot, dict)):
        return empty
    owner_id = identity_policy.get("brian_person_id")
    people, owners, required = calendar_identity_inputs(calendar_payload, people_payload, identity_policy)
    if not isinstance(owner_id, str) or owner_id not in people or len(required.get(owner_id, ())) != 1:
        return empty
    key = next(iter(required[owner_id]))
    source = next((item for item in calendar_sources(calendar_payload)
                   if item.get("calendar_source_key") == key), {})
    if (owners.get(key) != owner_id or source_type(source) != "inverse_google_calendar"
            or source.get("active") is not True or source.get("inverse_expansion_enabled") is not True
            or not isinstance(source.get("calendar_id"), str) or not source["calendar_id"]
            or key in (snapshot.get("ambiguous_exports") or ())):
        return empty
    evidence = (snapshot.get("source_evidence") or {}).get(key)
    rows = (snapshot.get("events_by_source") or {}).get(key)
    if (not isinstance(evidence, dict) or evidence.get("calendar_id") != source["calendar_id"]
            or not isinstance(rows, list) or any(not isinstance(event, dict) for event in rows)):
        return empty
    # Preserve elapsed time through offset changes, including distinct
    # occurrences of the repeated local hour. Only this private proof opts in.
    def local_bound(value):
        first = value.replace(tzinfo=LOCAL_TZ, fold=0)
        second = value.replace(tzinfo=LOCAL_TZ, fold=1)
        if first.utcoffset() != second.utcoffset():
            raise ValueError("Ambiguous or nonexistent local boundary")
        return first

    def utc(value):
        if not isinstance(value, str) or not has_explicit_time(value):
            raise ValueError("Missing explicit time bound")
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = local_bound(at)
        return at.astimezone(timezone.utc)

    def event_bounds(event):
        a = utc(event.get("start") or event.get("start_at") or event.get("start_datetime"))
        b = utc(event.get("end") or event.get("end_at") or event.get("end_datetime"))
        if b <= a:
            raise ValueError("Invalid blocker interval")
        return a, b

    seed = {"availability_status": "available", "source_calendar_id": key,
            "person_id": owner_id, "location_name": None}
    try:
        proof = layered_calendar_coverage(calendar_payload, people_payload, snapshot,
            [seed], now=now, identity_policy=identity_policy, validate_exact_blocker=event_bounds)
        if len(proof) != 1:
            return empty
        start = max(now, datetime.fromisoformat(proof[0]["start"]))
        end = datetime.fromisoformat(proof[0]["end"])
        horizon = source.get("inverse_expansion_horizon_days")
        if end <= start or type(horizon) is not int or not 1 <= horizon <= 90:
            return empty
        # The course-aware engine, not calendar geometry or the retailer's
        # default minimum, decides what fits.
        start = start.astimezone(timezone.utc)
        local = start.astimezone(LOCAL_TZ)
        horizon_end = local_bound(local.replace(tzinfo=None) + timedelta(days=horizon))
        stop = min(end.astimezone(timezone.utc), horizon_end.astimezone(timezone.utc))
        day_start = datetime.strptime(source.get("inverse_expansion_day_start_time", "00:00"), "%H:%M").time()
        day_end_text = source.get("inverse_expansion_day_end_time", "24:00")
        day_end = time.min if day_end_text == "24:00" else datetime.strptime(day_end_text, "%H:%M").time()
        def boundary(day, t):
            return local_bound(datetime.combine(day, t)).astimezone(timezone.utc)

        blocks = [event_bounds(event) for event in rows]

        candidates = []
        day = local.date()
        while day <= stop.astimezone(LOCAL_TZ).date():
            a = max(start, boundary(day, day_start))
            b = min(stop, boundary(day + timedelta(days=1), time.min) if day_end_text == "24:00"
                    else boundary(day, day_end))
            if b > a:
                candidates.append((a, b))
            day += timedelta(days=1)
        windows = subtract_intervals(candidates, blocks)
        return {"status": "verified_time_only", "windows": windows, "blocks": blocks}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return empty


def render_report(stats: dict[str, Any], blocked: list[dict[str, Any]], local_snapshot_path: Path | None, missing: dict[str, str]) -> str:
    lines = [
        "# Live Availability Snapshot Preview Report",
        "",
        "This is a read-only scaffold. It did not call Google Calendar, call Enrollware, create appointments, modify public pages, write docs output, or enable Worker creation.",
        "",
        "## Summary",
        "",
        f"- Configured calendar sources found: {stats['configured_calendar_sources_found']}",
        f"- Local snapshot found: {local_snapshot_path if local_snapshot_path else 'None'}",
        f"- Instructors mapped: {len(stats['instructors_mapped'])}",
        f"- Blocks generated: {stats['blocks_generated']}",
        f"- Blocks blocked/placeheld: {stats['blocks_blocked']}",
        f"- Inverse-generated availability blocks: {stats.get('inverse_generated_availability_blocks', 0)}",
        f"- Inverse blocking event blocks: {stats.get('inverse_blocking_event_blocks', 0)}",
        f"- DNS markers found: {stats['dns_markers_found']}",
        "",
        "## Blocked Reason Counts",
        "",
    ]
    if stats.get("blocked_reason_counts"):
        lines.extend(f"- `{reason}`: {count}" for reason, count in stats["blocked_reason_counts"].items())
    else:
        lines.append("- None")
    lines.extend([
        "",
        "## Missing Calendar Source Config / Snapshots",
        "",
    ])
    if missing:
        lines.extend(f"- `{path}`: {reason}" for path, reason in sorted(missing.items()))
    else:
        lines.append("- None")
    lines.extend(["", "## Calendar Sources Blocked Or Placeholdered", ""])
    if blocked:
        lines.extend(["| Source | Type | Reason | Message |", "| --- | --- | --- | --- |"])
        for item in blocked:
            lines.append(f"| {item.get('calendar_source_key', UNKNOWN)} | {item.get('source_type', UNKNOWN)} | `{item.get('reason_code', UNKNOWN)}` | {item.get('message', '')} |")
    else:
        lines.append("- None")
    lines.extend(["", "## Instructors Mapped", ""])
    if stats["instructors_mapped"]:
        lines.extend(["| Calendar Source | Person | Person ID |", "| --- | --- | --- |"])
        for item in stats["instructors_mapped"]:
            lines.append(f"| {item['calendar_source_key']} | {item['display_name']} | `{item['person_id']}` |")
    else:
        lines.append("- None")
    lines.extend([
        "",
        "## Next Safest Step",
        "",
        "- Add a local/mock calendar event snapshot fixture and verify normalization before any live Google Calendar integration.",
        "",
    ])
    return "\n".join(lines)


def calendar_identity_inputs(calendar_payload, people_payload, identity_policy):
    from scripts.generate_dynamic_offers import scheduler_enabled_people
    from scripts.layered_instructor_identity import configured_calendar_ownership, unique_scheduler_ids
    active = scheduler_enabled_people(people_payload)
    stable = unique_scheduler_ids(active)
    people = {p["person_id"]: p for p in active if p.get("person_id") in stable}
    source_owners, required = configured_calendar_ownership(calendar_payload, active, identity_policy)
    return people, source_owners, required


def layered_calendar_coverage(calendar_payload, people_payload, snapshot_payload, blocks, *, now=None,
                              identity_policy=None, validate_exact_blocker=None):
    """Bound calendar coverage to complete successful exports, never room hours.

    Registration completeness is a separate canonical-demand publication gate.
    All configured calendars belonging to an instructor must have usable exports.
    Invalid/partially parsed events, failed exports and expired captures yield no proof.
    """
    current = now or datetime.now(LOCAL_TZ)
    people = people_lookup(people_payload)
    evidence = snapshot_payload.get("source_evidence", {})
    strict = identity_policy is not None
    if strict:
        from scripts.layered_instructor_identity import calendar_block_person_id
        strict_people, source_owners, required = calendar_identity_inputs(calendar_payload, people_payload, identity_policy)
    result = []
    for block in blocks:
        if block.get("availability_status") != "available":
            continue
        if strict:
            pid = calendar_block_person_id(block, source_owners)
            owner = strict_people.get(pid)
            sources = [source for source in calendar_sources(calendar_payload)
                       if source.get("calendar_source_key") in required.get(pid, ())]
        else:
            owner = people.get(normalize_key(block.get("person_id")))
            sources = [source for source in calendar_sources(calendar_payload)
                       if people.get(normalize_key(source.get("owner_instructor_key") or source.get("instructor_key"))) == owner]
        if not owner:
            continue
        if not sources:
            continue
        observations, starts, ends = [], [], []
        try:
            for source in sources:
                key = str(source.get("calendar_source_key") or UNKNOWN)
                item = evidence[key]
                if strict:
                    by_source = snapshot_payload.get("events_by_source")
                    if (key in snapshot_payload.get("ambiguous_exports", ())
                            or not isinstance(by_source, dict) or not isinstance(by_source.get(key), list)
                            or any(not isinstance(event, dict) for event in by_source[key])):
                        raise ValueError("missing_or_malformed_configured_source_export")
                if item.get("export_status") != "ok" or item.get("warnings") or any(count for reason, count in item.get("skipped", {}).items() if reason not in {"outside_export_window", "excluded_by_exdate", "suppressed_by_recurrence_override", "duplicate_generated_occurrence", "duplicate_explicit_event_same_uid_start"}):
                    raise ValueError("incomplete_export")
                observed = datetime.fromisoformat(item["generated_at"].replace("Z", "+00:00"))
                start = datetime.fromisoformat(item["date_range"]["start"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(item["date_range"]["end"].replace("Z", "+00:00"))
                if any(value.tzinfo is None for value in (observed, start, end)) or not timedelta(0) <= current-observed < timedelta(minutes=15) or end <= start:
                    raise ValueError("invalid_export_bounds_or_clock")
                events = events_for_source(snapshot_payload, key)
                if validate_exact_blocker is None:
                    if any(event_time_validation(source, event)[2] for event in events):
                        raise ValueError("unresolved_event")
                else:
                    for event in events:
                        validate_exact_blocker(event)
                observations.append(observed); starts.append(start); ends.append(end)
            start, end = max(starts), min(ends)
            if not any(source_type(source) == "inverse_google_calendar" for source in sources):
                # Explicit availability proves only its actual teaching interval,
                # never the empty remainder of an export's horizon.
                block_start = datetime.fromisoformat(block['start_datetime'].replace('Z', '+00:00'))
                block_end = datetime.fromisoformat(block['end_datetime'].replace('Z', '+00:00'))
                # normalize_event_block intentionally emits Eastern local-clock
                # values without tzinfo; restore that contract before comparing
                # with timezone-aware export evidence bounds.
                block_start = (block_start.replace(tzinfo=LOCAL_TZ) if block_start.tzinfo is None
                               else block_start.astimezone(LOCAL_TZ))
                block_end = (block_end.replace(tzinfo=LOCAL_TZ) if block_end.tzinfo is None
                             else block_end.astimezone(LOCAL_TZ))
                start, end = max(start, block_start), min(end, block_end)
            if end <= start:
                continue
            result.append(dict(status="known_complete", instructor=owner["display_name"],
                instructor_person_id=owner["person_id"],
                location=block["location_name"], start=start.isoformat(), end=end.isoformat(),
                observed_at=min(observations).isoformat(), valid_until=(min(observations)+timedelta(minutes=15)).isoformat(),
                freshness_minutes=15, source="configured_calendar_exports", source_ids=[source["calendar_source_key"] for source in sources]))
        except (KeyError, ValueError, TypeError):
            continue
    unique = {json.dumps(row, sort_keys=True): row for row in result}
    return list(unique.values())


def run() -> dict[str, Any]:
    calendar_payload, calendar_error = read_json(CALENDAR_SOURCES_PATH)
    people_payload, people_error = read_json(PEOPLE_CATALOG_PATH)
    course_payload, course_error = read_json(COURSE_CATALOG_PATH)
    appointment_payload, appointment_error = read_json(APPOINTMENT_CONTAINERS_PATH)
    _requirements, requirements_error = read_json(RECHECK_REQUIREMENTS_PATH)
    local_snapshot_path, local_snapshot_payload, local_snapshot_missing = find_local_snapshot()
    missing = {}
    if calendar_error:
        missing[str(CALENDAR_SOURCES_PATH)] = calendar_error
    if people_error:
        missing[str(PEOPLE_CATALOG_PATH)] = people_error
    if course_error:
        missing[str(COURSE_CATALOG_PATH)] = course_error
    if appointment_error:
        missing[str(APPOINTMENT_CONTAINERS_PATH)] = appointment_error
    if requirements_error:
        missing[str(RECHECK_REQUIREMENTS_PATH)] = requirements_error
    missing.update(local_snapshot_missing)
    policy, _policy_error = read_json(LAYERED_POLICY_PATH)
    identity_policy = (policy if isinstance(policy, dict) and policy.get("mode") == "active_local_v2"
                       and policy.get("verified_instructor_identity") is True else None)
    blocks, blocked, stats = build_snapshot(
        calendar_payload or {},
        people_payload or {},
        course_payload or {},
        local_snapshot_payload or {},
        appointment_payload or {}, identity_policy=identity_policy,
    )
    payload = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "read_only": True,
        "public_site_affected": False,
        "google_calendar_called": False,
        "enrollware_called": False,
        "appointments_created": False,
        "appointment_urls_changed": False,
        "worker_creation_enabled": False,
        "local_snapshot_path": str(local_snapshot_path) if local_snapshot_path else None,
        "stats": stats,
        "availability_blocks": blocks,
        "layered_commitment_coverage": layered_calendar_coverage(
            calendar_payload or {}, people_payload or {}, local_snapshot_payload or {}, blocks, identity_policy=identity_policy),
        "blocked_or_placeholder_sources": blocked,
    }
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    REPORT_PATH.write_text(render_report(stats, blocked, local_snapshot_path, missing), encoding="utf-8")
    return {"stats": stats, "missing": missing, "output_paths": [SNAPSHOT_PATH, REPORT_PATH]}


def main() -> int:
    result = run()
    print("Live availability snapshot scaffold complete (READ ONLY).")
    print("No Google Calendar, Enrollware, public pages, appointments, appointment URLs, or Worker settings were changed.")
    print("")
    print(f"Configured calendar sources found: {result['stats']['configured_calendar_sources_found']}")
    print(f"Blocks generated: {result['stats']['blocks_generated']}")
    print(f"Blocks blocked/placeheld: {result['stats']['blocks_blocked']}")
    print(f"Inverse-generated availability blocks: {result['stats'].get('inverse_generated_availability_blocks', 0)}")
    print(f"DNS markers found: {result['stats']['dns_markers_found']}")
    print("")
    print("Output files:")
    for path in result["output_paths"]:
        print(f"- {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
