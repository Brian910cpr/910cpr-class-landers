from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
AUDIT_DIR = ROOT / "data" / "audit"
CALENDAR_SOURCES_PATH = ROOT / "data" / "config" / "calendar_sources.json"
PEOPLE_CATALOG_PATH = ROOT / "data" / "config" / "people_catalog.json"
COURSE_CATALOG_PATH = ROOT / "data" / "config" / "course_catalog.json"
APPOINTMENT_CONTAINERS_PATH = ROOT / "data" / "inventory" / "appointment_containers.json"
RECHECK_REQUIREMENTS_PATH = AUDIT_DIR / "live_availability_recheck_requirements.json"
SNAPSHOT_PATH = AUDIT_DIR / "live_availability_snapshot_preview.json"
# Runtime-only source attestation. The legacy audit snapshot is tracked;
# do not add instructor-level proof to it or to docs/data.
PRIVATE_EXPORT_PROOF_PATH = ROOT / "data" / "private" / "calendar_export_completeness.json"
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


def duplicate_calendar_source_keys(sources):
    """One export key cannot prove two configured sources or owners."""
    counts = Counter(source.get("calendar_source_key") for source in sources
                     if isinstance(source.get("calendar_source_key"), str))
    return {key for key, count in counts.items() if count > 1}


def people_alias_candidates(payload: Any) -> dict[str, list[dict[str, Any]]]:
    """Strong aliases take precedence over first-name fallbacks, never last row wins."""
    if not isinstance(payload, dict) or not isinstance(payload.get("people"), list):
        return {}
    strong, first_names = {}, {}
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
        for key in keys:
            if key:
                strong.setdefault(key, []).append(person)
        first = normalize_key(display.split(" ")[0]) if display else ""
        if first:
            first_names.setdefault(first, []).append(person)
    return {**first_names, **strong}


def people_lookup(payload: Any) -> dict[str, dict[str, Any]]:
    return {key: matches[0] for key, matches in people_alias_candidates(payload).items()
            if len(matches) == 1}


def calendar_source_ownership(sources, people_payload):
    """Return resolved owners, plausible owners, and owners with uncertain source coverage."""
    aliases = people_alias_candidates(people_payload)
    bindings, uncertain_ids = [], set()
    for source in sources:
        keys = {normalize_key(source.get(field)) for field in ("owner_instructor_key", "instructor_key")} - {""}
        matches = [aliases.get(key, []) for key in keys]
        candidates = {id(person): person for rows in matches for person in rows}
        plausible = list(candidates.values())
        owner = (plausible[0] if matches and all(len(rows) == 1 for rows in matches)
                 and len(plausible) == 1 and plausible[0].get("person_id") else None)
        if owner is None:
            uncertain_ids.update(normalize_key(person.get("person_id")) for person in plausible
                                 if person.get("person_id"))
        bindings.append((source, owner, plausible))
    return bindings, uncertain_ids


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


def appointment_container_date_ranges(source: dict[str, Any], person: dict[str, Any] | None, appointment_payload: Any) -> list[tuple[date, date, dict[str, Any]]]:
    ranges: list[tuple[date, date, dict[str, Any]]] = []
    for container in active_appointment_containers(appointment_payload):
        if not container_matches_source(container, source, person):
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
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    source_key = str(source.get("calendar_source_key") or UNKNOWN)
    blocks: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    container_ranges = appointment_container_date_ranges(source, person, appointment_payload)
    require_container = bool(source.get("inverse_expansion_require_active_appointment_container", True))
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

    # Appointment containers restrict positive openings, never observed commitments.
    if require_container and not container_ranges:
        blocked.append({
            "calendar_source_key": source_key,
            "source_type": source_type(source),
            "reason_code": "no_active_appointment_container_coverage",
            "message": "Inverse availability expansion requires active appointment container coverage for this instructor.",
        })
        return blocks, blocked, dns_markers

    horizon_start, horizon_end = inverse_expansion_horizon(source, container_ranges)
    day_start_time = parse_hhmm(source.get("inverse_expansion_day_start_time"), time.min)
    day_end_text = clean_text(source.get("inverse_expansion_day_end_time") or "24:00")
    day_end_time = time.max if day_end_text == "24:00" else parse_hhmm(day_end_text, time.max)
    min_gap_minutes = int_or_default(
        source.get("inverse_expansion_min_gap_minutes"),
        shortest_course_consumption_minutes(person, course_catalog),
    )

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
    for path in snapshot_files:
        payload, error = read_json(path)
        if error:
            missing[str(path)] = error
            continue
        if not isinstance(payload, dict):
            missing[str(path)] = "invalid_snapshot_shape"
            continue
        source_key = str(payload.get("calendar_source_id") or path.stem)
        raw_events = payload.get("events")
        duplicate_source = source_key in source_evidence
        valid_events = isinstance(raw_events, list) and all(isinstance(event, dict) for event in raw_events)
        declared_count = payload.get("event_count")
        valid_count = type(declared_count) is int and valid_events and declared_count == len(raw_events)
        # Keep the existing defensive event projection, but never certify an
        # empty/complete export after filtering malformed or ambiguous input.
        parsed_events = [event for event in raw_events if isinstance(event, dict)] if isinstance(raw_events, list) else []
        if duplicate_source:
            # An invalid duplicate cannot erase already observed commitments.
            # Keep conflicting occurrences as well as distinct events; no
            # positive availability may be projected from this envelope.
            for event in parsed_events:
                if event not in events_by_source[source_key]:
                    events_by_source[source_key].append(event)
        else:
            events_by_source[source_key] = parsed_events
        source_evidence[source_key] = {key: payload.get(key) for key in
            ("generated_at", "date_range", "export_status", "warnings", "skipped")}
        if duplicate_source or not valid_events or not valid_count:
            source_evidence[source_key]["export_status"] = "invalid_event_envelope"
        loaded_files.append(str(path))

    if not loaded_files:
        return None, None, missing
    return RUNTIME_CALENDAR_SNAPSHOT_DIR, {
        "snapshot_source": "runtime_calendar_snapshots",
        "snapshot_files": loaded_files,
        "source_evidence": source_evidence,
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
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    sources = calendar_sources(calendar_payload)
    duplicate_keys = duplicate_calendar_source_keys(sources)
    ownership, uncertain_ids = calendar_source_ownership(sources, people_payload)
    blocks: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    dns_markers = 0
    instructors_mapped = []
    for source, person, plausible in ownership:
        source_key = str(source.get("calendar_source_key") or UNKNOWN)
        uncertain_owner = person is None or normalize_key(person.get("person_id")) in uncertain_ids
        if uncertain_owner:
            blocked.append({
                "calendar_source_key": source_key,
                "source_type": source_type(source),
                "reason_code": "ambiguous_calendar_owner",
                "message": "Instructor binding is uncertain; positive availability withheld.",
            })

        def retain(block):
            if block.get("availability_status") != "blocked":
                if not invalid_envelope:
                    blocks.append(block)
                return
            if person is None and plausible:
                # Preserve negative commitments for every plausible resource;
                # never create teaching time from an ambiguous alias.
                for candidate in plausible:
                    blocks.append(dict(block, person_id=candidate.get("person_id", UNKNOWN),
                                       instructor_name=candidate.get("display_name", UNKNOWN)))
            else:
                blocks.append(block)

        if person:
            instructors_mapped.append({
                "calendar_source_key": source_key,
                "person_id": person.get("person_id", UNKNOWN),
                "display_name": person.get("display_name", UNKNOWN),
            })
        events = events_for_source(local_snapshot_payload, source_key)
        snapshot_present = source_snapshot_present(local_snapshot_payload, source_key)
        evidence = local_snapshot_payload.get("source_evidence", {}) if isinstance(local_snapshot_payload, dict) else {}
        source_evidence = evidence.get(source_key, {}) if isinstance(evidence, dict) else {}
        invalid_envelope = isinstance(source_evidence, dict) and source_evidence.get("export_status") == "invalid_event_envelope"
        if source_key in duplicate_keys:
            blocked.append({
                "calendar_source_key": source_key,
                "source_type": source_type(source),
                "reason_code": "duplicate_configured_source_key",
                "message": "Ambiguous configured source; positive availability withheld.",
            })
        if invalid_envelope:
            blocked.append({
                "calendar_source_key": source_key,
                "source_type": source_type(source),
                "reason_code": "invalid_event_envelope",
                "message": "Malformed or duplicate runtime export; positive availability withheld.",
            })
        invalid_envelope = invalid_envelope or source_key in duplicate_keys or uncertain_owner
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
            )
            for block in inverse_blocks:
                retain(block)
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
            retain(block)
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


def _validated_calendar_export_bounds(sources, snapshot_payload, current):
    """Shared export validation; bounds prove export coverage, not teaching time."""
    evidence = snapshot_payload.get("source_evidence")
    envelopes = snapshot_payload.get("events_by_source")
    if not isinstance(evidence, dict) or not isinstance(envelopes, dict):
        raise ValueError("missing_export_envelope")
    observations, starts, ends = [], [], []
    seen_keys = set()
    for source in sources:
        key = source.get("calendar_source_key")
        if not isinstance(key, str) or not key.strip() or key in seen_keys:
            raise ValueError("invalid_or_duplicate_source_key")
        seen_keys.add(key)
        events = envelopes.get(key)
        if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
            raise ValueError("malformed_event_envelope")
        item = evidence[key]
        if not isinstance(item, dict) or not isinstance(item.get("warnings"), list) or not isinstance(item.get("skipped"), dict):
            raise ValueError("malformed_export_evidence")
        if any(type(count) is not int or count < 0 for count in item["skipped"].values()):
            raise ValueError("malformed_export_counts")
        if source_type(source) not in MODE_TO_SOURCE_TYPE.values():
            raise ValueError("unknown_source_mode")
        if item.get("export_status") != "ok" or item.get("warnings") or any(count for reason, count in item.get("skipped", {}).items() if reason not in {"outside_export_window", "excluded_by_exdate", "suppressed_by_recurrence_override", "duplicate_generated_occurrence", "duplicate_explicit_event_same_uid_start"}):
            raise ValueError("incomplete_export")
        observed = datetime.fromisoformat(item["generated_at"].replace("Z", "+00:00"))
        start = datetime.fromisoformat(item["date_range"]["start"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(item["date_range"]["end"].replace("Z", "+00:00"))
        if any(value.tzinfo is None for value in (observed, start, end)) or not timedelta(0) <= current-observed < timedelta(minutes=15) or end <= start:
            raise ValueError("invalid_export_bounds_or_clock")
        if any(event_time_validation(source, event)[2] for event in events):
            raise ValueError("unresolved_event")
        observations.append(observed); starts.append(start); ends.append(end)
    start, end = max(starts), min(ends)
    if end <= start:
        raise ValueError("nonoverlapping_exports")
    return start, end, min(observations)


def configured_instructor_export_completeness(calendar_payload, people_payload, snapshot_payload, *, now=None):
    """Private producer seam, independent of generated available blocks.

    A complete export with zero explicit events is not an availability window.
    This is not family-level admission proof and must not be published directly.
    """
    current = now or datetime.now(LOCAL_TZ)
    groups = {}
    configured_sources = calendar_sources(calendar_payload)
    duplicate_keys = duplicate_calendar_source_keys(configured_sources)
    ownership, uncertain_ids = calendar_source_ownership(configured_sources, people_payload)
    for source, owner, _plausible in ownership:
        if owner and normalize_key(owner.get("person_id")) not in uncertain_ids:
            groups.setdefault(owner["person_id"], []).append(source)
    result = {}
    if not isinstance(snapshot_payload, dict):
        return result
    envelopes = snapshot_payload.get("events_by_source")
    if not isinstance(envelopes, dict):
        return result
    for person_id, sources in groups.items():
        try:
            keys = [source["calendar_source_key"] for source in sources]
            if any(key in duplicate_keys for key in keys) or len(set(keys)) != len(keys) or any(
                not isinstance(envelopes.get(key), list)
                or any(not isinstance(event, dict) for event in envelopes[key])
                for key in keys
            ):
                continue
            modes = [source_type(source) for source in sources]
            if any(mode not in MODE_TO_SOURCE_TYPE.values() for mode in modes):
                continue
            start, end, observed = _validated_calendar_export_bounds(sources, snapshot_payload, current)
            result[person_id] = dict(
                status="export_complete",
                start=start.isoformat(), end=end.isoformat(),
                observed_at=observed.isoformat(),
                valid_until=(observed+timedelta(minutes=15)).isoformat(),
                source_modes=sorted(modes),
                explicit_availability_event_count=sum(
                    len(envelopes[key]) for key, mode in zip(keys, modes) if mode == "google_calendar"
                ),
            )
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return result


def layered_calendar_coverage(calendar_payload, people_payload, snapshot_payload, blocks, *, now=None):
    """Bound calendar coverage to complete successful exports, never room hours.

    Registration completeness is a separate canonical-demand publication gate.
    All configured calendars belonging to an instructor must have usable exports.
    Invalid/partially parsed events, failed exports and expired captures yield no proof.
    """
    current = now or datetime.now(LOCAL_TZ)
    people = people_lookup(people_payload)
    result = []
    configured_sources = calendar_sources(calendar_payload)
    duplicate_keys = duplicate_calendar_source_keys(configured_sources)
    ownership, uncertain_ids = calendar_source_ownership(configured_sources, people_payload)
    for block in blocks:
        if block.get("availability_status") != "available":
            continue
        owner = people.get(normalize_key(block.get("person_id")))
        if not owner or normalize_key(owner.get("person_id")) in uncertain_ids:
            continue
        sources = [source for source, resolved, _plausible in ownership if resolved is owner]
        if not sources:
            continue
        try:
            if any(source.get("calendar_source_key") in duplicate_keys for source in sources):
                continue
            start, end, observed = _validated_calendar_export_bounds(sources, snapshot_payload, current)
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
                location=block["location_name"], start=start.isoformat(), end=end.isoformat(),
                observed_at=observed.isoformat(), valid_until=(observed+timedelta(minutes=15)).isoformat(),
                freshness_minutes=15, source="configured_calendar_exports", source_ids=[source["calendar_source_key"] for source in sources]))
        except (KeyError, ValueError, TypeError, AttributeError):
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
    blocks, blocked, stats = build_snapshot(
        calendar_payload or {},
        people_payload or {},
        course_payload or {},
        local_snapshot_payload or {},
        appointment_payload or {},
    )
    captured_at = datetime.now(LOCAL_TZ)
    payload = {
        "generated_at": captured_at.isoformat(),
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
            calendar_payload or {}, people_payload or {}, local_snapshot_payload or {}, blocks,
            now=captured_at),
        "blocked_or_placeholder_sources": blocked,
    }
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    REPORT_PATH.write_text(render_report(stats, blocked, local_snapshot_path, missing), encoding="utf-8")
    # The downstream consumer must match generated_at to this exact snapshot
    # and verify qualification, commitments and routing before publishing any
    # aggregate family proof. Missing/failed inputs yield no positive claim.
    private_proof = {
        "generated_at": payload["generated_at"],
        "configured_instructor_export_completeness": configured_instructor_export_completeness(
            calendar_payload or {}, people_payload or {}, local_snapshot_payload or {},
            now=captured_at),
    }
    PRIVATE_EXPORT_PROOF_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_proof = PRIVATE_EXPORT_PROOF_PATH.with_suffix(".tmp")
    temporary_proof.write_text(json.dumps(private_proof, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary_proof.replace(PRIVATE_EXPORT_PROOF_PATH)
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
