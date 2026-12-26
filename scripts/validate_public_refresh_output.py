from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, parse_qs
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any
from scripts.canonical_scheduling_demand import load_publication_demand, resolve_canonical_demand


ROOT = Path(__file__).resolve().parents[1]
SCHEDULE_PATH = ROOT / "docs" / "data" / "schedule_future.json"
CURRENT_SESSIONS_PATH = ROOT / "data" / "sessions_current.json"
ADMIN_SCHEDULE_PATH = ROOT / "docs" / "data" / "admin_schedule.json"
SELECTOR_DIR = ROOT / "docs" / "data" / "block-selector-availability"
REQUIRED_SELECTORS = ("bls", "heartsaver", "acls", "pals")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def session_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("sessions", "classes", "events"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return []


def is_durable_admin_session(row: dict[str, Any]) -> bool:
    source = str(row.get("source") or "").strip().lower()
    native = (source == "landerware_event"
        and row.get("registration_backend") == "landerware"
        and str(row.get("session_id") or "").startswith("lw-")
        and row.get("count_available") is True
        and row.get("workspace_projection_status") == "current")
    return native or (bool(row.get("hot_sync")) and source.startswith("hot_sync"))


def validate_admin_reconciliation(current_payload: Any, admin_payload: Any) -> set[str]:
    hot_sync_source = (admin_payload.get("sources") or {}).get("hot_sync", {}) if isinstance(admin_payload, dict) else {}
    require(hot_sync_source.get("available") is True, "admin schedule was not reconciled with authoritative HOT_SYNC")
    current_ids = {
        str(row.get("session_id") or row.get("sessionId") or row.get("id") or "")
        for row in session_rows(current_payload)
        if row.get("session_id") or row.get("sessionId") or row.get("id")
    }
    admin_rows = session_rows(admin_payload)
    invalid_stale_ids = {
        str(row.get("session_id") or row.get("sessionId") or row.get("id") or "")
        for row in admin_rows
        if (row.get("session_id") or row.get("sessionId") or row.get("id"))
        and str(row.get("session_id") or row.get("sessionId") or row.get("id")) not in current_ids
        and not is_durable_admin_session(row)
    }
    require(not invalid_stale_ids, f"admin schedule contains stale sessions: {sorted(invalid_stale_ids)[:10]}")

    durable_lineages: list[str] = []
    for row in admin_rows:
        if not is_durable_admin_session(row):
            continue
        session_id = str(row.get("copied_from_session_id") or row.get("session_id") or "").strip()
        while session_id.startswith("manual-copy-"):
            session_id = session_id.removeprefix("manual-copy-")
        durable_lineages.append(session_id)
    duplicate_lineages = {lineage for lineage in durable_lineages if durable_lineages.count(lineage) > 1}
    require(not duplicate_lineages, f"admin schedule contains duplicate durable sessions: {sorted(duplicate_lineages)[:10]}")
    return {
        str(row.get("session_id") or row.get("sessionId") or row.get("id"))
        for row in admin_rows
        if row.get("session_id") or row.get("sessionId") or row.get("id")
    }


def validate_selector_lease(payload: dict, page_key: str) -> None:
    expiry = datetime.fromisoformat(str(payload.get("validUntil") or "").replace("Z", "+00:00"))
    require(expiry.tzinfo is not None, f"{page_key}: publication expiry lacks timezone")
    # Existing classes survive expired offer leases in both V2 finalization
    # and the browser. Only calculated offers depend on that availability proof.
    calculated = any(course.get('offerType') != 'seated_class'
                     for day in payload.get('dates', [])
                     for slot in day.get('startTimes', [])
                     for course in slot.get('courses', []))
    if calculated:
        require(expiry > datetime.now(timezone.utc), f"{page_key}: expired publication")


def request_publication_proofs(root: Path, rows: list[dict], demand: dict | None = None) -> dict[str, dict]:
    demand = demand if demand is not None else load_publication_demand(root)
    with_requests, _ = resolve_canonical_demand(rows, demand["sessions"], include_native_requests=True)
    return {row["session_id"]: row for row in with_requests
            if row.get("public_request_only") is True and row.get("count_available") is True}


def explicit_advanced_orphans(rows: list[dict[str, Any]]) -> set[tuple[str, str]]:
    """Only uniquely reconciled legacy alternatives with explicit orphan status.

    This does not change unknown occupancy or infer zero enrollment.
    """
    by_identity: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        sid = str(row.get("session_id") or "").strip()
        cid = str(row.get("course_id") or "").strip()
        if sid and cid in {"241108", "209818", "209805", "251496"}:
            by_identity.setdefault((sid, cid), []).append(row)
    return {key for key, matches in by_identity.items()
            if len(matches) == 1
            and str(matches[0].get("demand_status") or "").strip() == "missing_canonical_session"
            and not str(matches[0].get("canonical_session_id") or "").strip()}


def validate_selector(page_key: str, public_session_ids: set[str],
                      seated_requests: dict[str, dict] | None = None,
                      advanced_orphans: set[tuple[str, str]] | None = None) -> dict[str, int]:
    path = SELECTOR_DIR / f"{page_key}.json"
    payload = load_json(path)
    require(payload.get("schemaVersion") == "selector-resolved-availability.v1", f"{page_key}: invalid schema")
    require((payload.get("anchor_policy") or {}).get("finalized") is True, f"{page_key}: selector has not passed final policy")
    validate_selector_lease(payload, page_key)
    blocked = set(payload.get("synthesisBlockedDates", []))
    occupied = set(payload.get("occupiedDates", []))
    dates = payload.get("dates")
    require(isinstance(dates, list), f"{page_key}: dates must be a list")

    date_count = len(dates)
    start_count = 0
    offer_count = 0
    for day in dates:
        require(isinstance(day, dict) and day.get("date"), f"{page_key}: date row lacks date")
        starts = day.get("startTimes")
        require(isinstance(starts, list), f"{page_key}: startTimes must be a list")
        start_count += len(starts)
        for slot in starts:
            require(slot.get("startTime"), f"{page_key}: slot lacks startTime")
            courses = slot.get("courses")
            require(isinstance(courses, list) and courses, f"{page_key}: slot has no courses")
            offer_count += len(courses)
            for course in courses:
                for field in ("courseId", "courseName", "startTime", "location"):
                    require(course.get(field) not in (None, ""), f"{page_key}: offer lacks {field}")
                # Public compact selectors must never carry internal source/edge
                # provenance, even when the offer itself is a valid public route.
                # Internal pipeline DTOs retain this trace before serialization.
                if course.get("authority") == "native-full-course.v2":
                    from scripts.native_bls_offer_publication import verify_public_offer
                    require(verify_public_offer(course, payload, page_key, day["date"], slot["startTime"]),
                            f"{page_key}: invalid native full-course public proof")
                    require(day["date"] not in blocked and day["date"] not in occupied,
                            f"{page_key}: native open-day offer on occupied or unverified date")
                    continue
                require(not any(field in course for field in ("sourceSessionIds", "edgeIds")),
                        f"{page_key}: public offer leaks internal source trace")
                if course.get("authority") == "native-bls-skills-seated.v1":
                    from scripts.bls_skills_seated_overlay import overlay_bls_skills_seated
                    guard = payload.get("liveAvailabilityGuard") or {}
                    owner_path = ROOT / "data/runtime/canonical_scheduling_demand.json"
                    require(page_key == "bls" and owner_path.is_file(), "BLS Skills seated proof missing")
                    approved = overlay_bls_skills_seated(
                        {"pageKey": "bls", "dates": [], "liveAvailabilityGuard": {
                            "enabled": True, "renderedDates": [], "sourceBlocksUsed": []
                        }}, load_json(owner_path), enabled=True)
                    matches = [r for d in approved["dates"] for s in d["startTimes"] for r in s["courses"]
                               if r["date"] == day["date"] and r["startTime"] == slot["startTime"]]
                    fields = ("courseId", "courseName", "courseFamily", "deliveryMode", "offerType", "session_id",
                              "date", "startTime", "durationMinutes", "cleanupBufferMinutes", "setupBufferMinutes",
                              "schedulerConsumptionMinutes", "occupiedUntil", "validUntil", "location", "resource",
                              "instructor", "availabilityBlockId", "authority")
                    require(len(matches) == 1 and all(course.get(k) == matches[0].get(k) for k in fields)
                            and guard.get("enabled") is True and day["date"] in guard.get("renderedDates", [])
                            and course.get("availabilityBlockId") in guard.get("sourceBlocksUsed", [])
                            and not course.get("appointmentUrl") and not course.get("registrationUrl"),
                            "BLS Skills seated row lacks exact canonical proof")
                    continue
                if course.get("offerType") == "seated_class":
                    # Public selector payloads are intentionally compact: they retain
                    # the seated identity as availabilityBlockId="seated:<session_id>"
                    # and expose the registration destination as appointmentUrl.
                    source_block = course.get("sourceAvailabilityBlock") or {}
                    session_id = str(source_block.get("sessionId") or "").strip()
                    block_id = str(course.get("availabilityBlockId") or "").strip()
                    if not session_id and block_id.startswith("seated:"):
                        session_id = block_id.removeprefix("seated:").strip()
                    require(session_id, f"{page_key}: seated offer lacks session identity")
                    if page_key in {"acls", "pals"}:
                        require((session_id, str(course.get("courseId") or "").strip()) not in (advanced_orphans or set()),
                                f"{page_key}: explicit advanced orphan cannot be a seated offer")
                    registration_url = course.get("registrationUrl") or course.get("appointmentUrl")
                    if seated_requests is None and session_id.startswith("request-"):
                        seated_requests = request_publication_proofs(ROOT, session_rows(load_json(SCHEDULE_PATH)))
                    if request := (seated_requests or {}).get(session_id):
                        expected_page = {"209806": "bls", "359474": "bls", "209809": "heartsaver"}.get(request["course_id"])
                        start = datetime.fromisoformat(request["start_at"])
                        end = datetime.fromisoformat(request["end_at"])
                        guard = payload.get("liveAvailabilityGuard") or {}
                        require(
                            expected_page == page_key
                            and (registration_url or "") == request.get("registration_url", "")
                            and (course.get("session_id") or "") == request.get("native_checkout_session_id", "")
                            and (not course.get("appointmentUrl") or course["appointmentUrl"] == registration_url)
                            and block_id == f"seated:{session_id}"
                            and day["date"] == course.get("date") == start.date().isoformat()
                            and slot["startTime"] == course.get("startTime") == start.strftime("%H:%M")
                            and str(course.get("courseId")) == request["course_id"]
                            and course.get("location") == request["location_name"]
                            and course.get("instructor") == request["lead_instructor_name"]
                            and course.get("durationMinutes") == int((end - start).total_seconds() // 60)
                            and guard.get("enabled") is True
                            and day["date"] in guard.get("renderedDates", [])
                            and block_id in guard.get("sourceBlocksUsed", []),
                            f"{page_key}: seated request failed exact source proof",
                        )
                    else:
                        require(session_id in public_session_ids, f"{page_key}: stale seated session {session_id}")
                        require(registration_url, f"{page_key}: seated session {session_id} lacks registration URL")
                else:
                    require(day["date"] not in blocked, f"{page_key}: synthetic offer on unreconciled date {day['date']}")
                    require(day["date"] not in occupied or (
                        (course.get("schedule_role") or course.get("scheduleRole")) == "barnacle" and course.get("attached_to_session_id")
                    ), f"{page_key}: orphan synthetic offer on occupied date {day['date']}")
                    # matchedContainerId is an internal planning field and is omitted
                    # from the compact public selector contract.
                    if str(course.get('courseId')) == '509474':
                        validate_native_skills_offer(course, page_key, day['date'], slot['startTime'])
                    else:
                        for field in ("appointmentDayId", "appointmentUrl", "availabilityBlockId"):
                            require(course.get(field) not in (None, ""), f"{page_key}: dynamic offer lacks {field}")

    counts = payload.get("counts") or {}
    require(counts.get("publicSelectableDateCount") == date_count, f"{page_key}: date count mismatch")
    require(counts.get("publicSelectableStartTimeCount") == start_count, f"{page_key}: start count mismatch")
    require(counts.get("publicSelectableOfferCount") == offer_count, f"{page_key}: offer count mismatch")
    # A correctly closed feed must replace stale inventory even when it has no offers.
    return {"dates": date_count, "starts": start_count, "offers": offer_count}


def validate_native_skills_offer(course: dict, page_key: str, day: str, clock: str) -> None:
    """Native skills use a leased canonical selection, never an Enrollware container."""
    require(page_key in {'heartsaver', 'arc', 'hsi'}, 'native skills: invalid page context')
    require(course.get('publicSelectable') is True, 'native skills: not selectable')
    for key, value in {'durationMinutes':45, 'schedulerConsumptionMinutes':60,
                       'cleanupBufferMinutes':15, 'setupBufferMinutes':0}.items():
        require(type(course.get(key)) is int and course[key] == value, 'native skills: invalid '+key)
    # This validates the compact public DTO after presentation redaction.
    # Internal room identity is validated before serialization and must not leak here.
    require(course.get('instructor') == 'Brian Ennis' and
            course.get('resource') == 'Wilmington; Shipyard Blvd' and
            course.get('location') == 'Wilmington; Shipyard Blvd', 'native skills: invalid resource or instructor')
    # A compact native skills offer needs its public block identity but must not
    # expose the internal sourceSessionIds/edgeIds removed by the public serializer.
    require(bool(course.get('availabilityBlockId')),
            'native skills: missing availability block identity')
    require(course.get('date') == day and course.get('startTime') == clock, 'native skills: inconsistent date or time')
    lease = datetime.fromisoformat(str(course.get('validUntil') or '').replace('Z', '+00:00'))
    require(lease.tzinfo is not None and lease > datetime.now(timezone.utc), 'native skills: expired lease')
    start = datetime.fromisoformat(day+'T'+clock).replace(tzinfo=ZoneInfo('America/New_York')).astimezone(timezone.utc)
    end = datetime.fromisoformat(str(course.get('occupiedUntil') or '').replace('Z', '+00:00'))
    require(end.tzinfo is not None and end == start+timedelta(minutes=60), 'native skills: invalid occupied interval')
    url = urlsplit(str(course.get('registrationUrl') or course.get('appointmentUrl') or ''))
    query = parse_qs(url.query)
    require(not url.scheme and not url.netloc and not url.fragment and url.path == '/register/skills-session/',
            'native skills: invalid native destination')
    # The owned route retains its canonical source-location identity even
    # though the public DTO uses the approved customer-facing venue label.
    for key, value in {'course':'509474', 'date':day, 'startTime':clock,
                       'instructor':course['instructor'], 'location':':: Wilmington; Shipyard Blvd'}.items():
        require(query.get(key) == [value], 'native skills: mismatched URL '+key)
    require(not course.get('appointmentDayId') and 'appointmentDayId' not in query,
            'native skills: unexpected Enrollware container')


def validate_non_session_publication(root: Path, demand: dict[str, Any]) -> None:
    ids = {str(row["external_class_id"]) for row in demand.get("non_session_sources", [])}
    for name in ("schedule_future.json", "admin_schedule.json"):
        rows = session_rows(load_json(root / "docs/data" / name))
        leaked = ids & {str(row.get("external_session_id") or row.get("session_id")) for row in rows}
        require(not leaked, f"{name}: classified non-sessions were published: {sorted(leaked)}")
    calendar = (root / "docs/data/landerware.ics").read_text(encoding="utf-8")
    for external_id in ids:
        require(not (root / "docs/classes" / f"{external_id}.html").exists(), f"Classified non-session page remains: {external_id}")
        require(f"-{external_id}@" not in calendar, f"Classified non-session calendar block remains: {external_id}")


def validate_public_demand(rows: list[dict[str, Any]], demand: dict[str, Any]) -> None:
    """Fail closed on roster *counts* without freezing fresh occupancy.

    The public schedule and selector blockers must stay current even when the
    canonical participant projection is temporarily stale or incomplete. Unknown
    demand may therefore publish only as unknown: it must not carry an
    authoritative registration count or promote an Anchor. Enrollware remains the
    registration destination for these seated classes and enforces its own seat
    availability.
    """
    resolved, _ = resolve_canonical_demand(rows, demand["sessions"])
    unknown: list[str] = []
    unsafe_counts: list[str] = []

    for published, current in zip(rows, resolved):
        if current.get("count_available") is True:
            continue

        session_id = str(
            current.get("session_id")
            or published.get("session_id")
            or published.get("external_session_id")
            or "unknown"
        )
        status = str(current.get("demand_status") or "unknown")
        unknown.append(f"{session_id}: {status}")

        published_count = published.get("active_registration_count")
        published_basis = str(published.get("demand_basis") or "").strip()
        published_available = published.get("count_available")
        if (
            published_count is not None
            or published_available is True
            or published_basis == "canonical_active_registrations"
        ):
            unsafe_counts.append(f"{session_id}: {status}")

    require(
        not unsafe_counts,
        "Refusing publication because unknown canonical demand is still exposed "
        "as an authoritative registration count for: "
        + "; ".join(unsafe_counts),
    )

    if unknown:
        print(
            "::warning title=Canonical demand unavailable::"
            "Publishing fresh occupied-session timing with participant counts "
            "failed closed for: "
            + "; ".join(unknown)
        )


def main() -> int:
    schedule = load_json(SCHEDULE_PATH)
    rows = session_rows(schedule)
    require(rows, "schedule_future.json contains no public sessions")
    public_session_ids = {
        str(row.get("session_id") or row.get("sessionId") or row.get("id") or "")
        for row in rows
        if row.get("session_id") or row.get("sessionId") or row.get("id")
    }

    admin_ids = validate_admin_reconciliation(load_json(CURRENT_SESSIONS_PATH), load_json(ADMIN_SCHEDULE_PATH))
    demand = load_publication_demand(ROOT)
    validate_public_demand(rows, demand)
    validate_non_session_publication(ROOT, demand)

    seated_requests = request_publication_proofs(ROOT, rows, demand)
    advanced_orphans = explicit_advanced_orphans(rows)
    results = {page_key: validate_selector(page_key, public_session_ids, seated_requests, advanced_orphans)
               for page_key in REQUIRED_SELECTORS}
    print(f"Validated public sessions: {len(public_session_ids)}")
    print(f"Validated admin sessions: {len(admin_ids)}")
    for page_key, counts in results.items():
        print(f"{page_key}: dates={counts['dates']} starts={counts['starts']} offers={counts['offers']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
