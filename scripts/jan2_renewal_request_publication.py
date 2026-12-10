"""Opt-in publisher for the existing Jan. 2 Renewal only. No paid route."""
from datetime import datetime
from typing import Any

from scripts.public_seated_request_envelope import ts
from scripts.public_seated_request_feed import add_seated_requests, same_run_binding


COURSE_ID = "359474"
COURSE_KEY = "aha-bls-provider-renewal"
DAY, TIME = "2027-01-02", "08:30"
START, END = ts(DAY + "T13:30:00Z"), ts(DAY + "T15:30:00Z")
PAGE = "/bls.html"
VENUE = "Wilmington; Shipyard Blvd"
CANONICAL_VENUE = "910CPR Office - Shipyard Blvd"


def apply_jan2_renewal_request(
    baseline: dict[str, Any], demand: dict[str, Any], now: datetime, closures: list[dict[str, Any]]
) -> dict[str, Any]:
    """Only augment an already-validated BLS publication with a trusted proof."""
    if baseline.get("pageKey") != "bls" or baseline.get("schedulingModel") != "layered-publication.v2":
        return baseline
    sessions = demand.get("sessions")
    if not isinstance(sessions, list) or any(not isinstance(row, dict) for row in sessions):
        return baseline
    matches = [row for row in sessions if row.get("course_key") == COURSE_KEY
               and ts(row.get("start_at")) == START and ts(row.get("end_at")) == END
               and row.get("location_name") == CANONICAL_VENUE]
    if len(matches) != 1:
        return baseline
    row = matches[0]
    if not (row.get("source") == "manual" and row.get("public_request_course_id") == COURSE_ID
            and isinstance(row.get("seated_request"), dict) and row.get("location_id")
            and not row.get("external_class_id") and not row.get("external_course_id")):
        return baseline
    # Retain every outer identity for duplicate detection, but only allow the
    # reviewed row to provide optional seated proof for this run.
    scoped = dict(demand, sessions=[
        candidate if candidate is row else {k: v for k, v in candidate.items() if k != "seated_request"}
        for candidate in sessions
    ])
    courses = {COURSE_ID: {"page": PAGE, "family": "BLS", "name": "AHA BLS Provider Renewal"}}
    venues = {row["location_id"]: VENUE}
    binding = same_run_binding(baseline, scoped, PAGE, courses, venues, closures)
    result = add_seated_requests(baseline, scoped, now, PAGE, courses, venues, closures, binding=binding)
    if not result or not any(
        day.get("date") == DAY and slot.get("startTime") == TIME and
        any(c.get("courseId") == COURSE_ID and c.get("seatedRequestProof") == "seated-request-only.v1"
            for c in slot.get("courses", []))
        for day in result["dates"] for slot in day.get("startTimes", [])
    ):
        return baseline
    for course in [*result.get("offers", []), *(c for day in result["dates"]
            for slot in day.get("startTimes", []) for c in slot.get("courses", []))]:
        if (course.get("seatedRequestProof") == "seated-request-only.v1" and course.get("courseId") == COURSE_ID
                and course.get("date") == DAY and course.get("startTime") == TIME):
            course["displayStartTime"] = "8:30 AM"
    # The new request carries its own shorter proof expiry. Do not shorten
    # the validity of any other date or course in the original BLS feed.
    result["validUntil"] = baseline["validUntil"]
    return result
