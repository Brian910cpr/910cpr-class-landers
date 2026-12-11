"""Staged consumer for the private verified demand envelope; no external I/O."""
import re
from datetime import datetime, timedelta

FIELDS = {
    "canonical_session_id", "course_id", "start_at", "end_at", "location_id",
    "consumption_start_at", "consumption_end_at",
    "lead_instructor_name", "available_seats", "public_request_only", "public_direct_booking",
}

def ts(value):
    if not isinstance(value, str):
        return None
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return d if d.tzinfo is not None else None
    except ValueError:
        return None

def request_envelope(payload, now):
    """Opt-in optional proof. Fail closed on unexpected or conflicting rows."""
    if not isinstance(payload, dict) or payload.get("schema_version") != "910cpr-canonical-scheduling-demand.v1":
        return None
    generated = ts(payload.get("generated_at"))
    rows = payload.get("sessions")
    if not generated or not isinstance(rows, list) or not isinstance(now, datetime) or not now.tzinfo or not (timedelta(0) <= now-generated < timedelta(minutes=15)):
        return None
    # Check outer identities before filtering optional request proofs. An unmarked
    # duplicate can contradict eligibility just as a second marked row can.
    identity_counts = {}
    for row in rows:
        if not isinstance(row, dict):
            return None
        identity = row.get("canonical_session_id")
        if isinstance(identity, str):
            key = identity.lower()
            identity_counts[key] = identity_counts.get(key, 0) + 1
    records = []
    for row in rows:
        r = row.get("seated_request")
        if r is None:
            continue
        if not isinstance(r, dict) or set(r) != FIELDS:
            return None
        identifier = r["canonical_session_id"]
        start, end = ts(r["start_at"]), ts(r["end_at"])
        used_start, used_end = ts(r["consumption_start_at"]), ts(r["consumption_end_at"])
        count = row.get("active_registration_count")
        legacy_course = row.get("external_course_id")
        approved_public_course = row.get("public_request_course_id")
        canonical_course = approved_public_course if approved_public_course is not None else legacy_course
        if (not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", identifier, flags=re.I)
            or identity_counts.get(identifier.lower()) != 1 or identifier != row.get("canonical_session_id")
            or not isinstance(r["course_id"], str) or not re.fullmatch(r"[0-9]+",r["course_id"])
            or canonical_course != r["course_id"]
            or legacy_course not in (None, "", canonical_course)
            or not start or not end or start != ts(row.get("start_at")) or end != ts(row.get("end_at")) or end <= start
            or not used_start or not used_end or used_start > start or used_end < end
            or used_start != ts(row.get("consumption_start_at")) or used_end != ts(row.get("consumption_end_at"))
            or r["location_id"] != row.get("location_id") or not r["location_id"]
            or not isinstance(r["lead_instructor_name"], str) or not r["lead_instructor_name"].strip()
            or r["lead_instructor_name"] != str(row.get("lead_instructor_name") or "").strip()
            or r["public_request_only"] is not True or r["public_direct_booking"] is not False
            or type(r["available_seats"]) is not int or r["available_seats"] < 1 or type(count) is not int or count < 1
            or row.get("count_available") is not True or row.get("demand_basis") != "canonical_active_registrations"
            or row.get("workspace_projection_status") != "current" or row.get("visibility") != "public"
            or row.get("registration_status") != "open" or row.get("registration_backend") != "landerware"
            or row.get("session_status") not in ("scheduled", "active")):
            return None
        if start > now:
            records.append(r.copy())
    return {"observedAt":payload["generated_at"],"records":records}
