"""Read-only canonical commitments for the gated scheduler rehearsal."""
from collections import Counter
from datetime import datetime, timezone


def instant(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.astimezone(timezone.utc) if result.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def bounds(raw):
    start = instant(raw.get("consumption_start_at") or raw.get("start_at"))
    end = instant(raw.get("consumption_end_at") or raw.get("end_at"))
    return (start, end) if start and end and start < end else (None, None)


def positive(raw):
    return raw.get("session_status") in {"scheduled", "active"} and (
        raw.get("operational_has_active_seat") is True or (
            raw.get("count_available") is True and type(raw.get("active_registration_count")) is int
            and raw["active_registration_count"] > 0))


def bind_commitment(canonical, raw, people, catalog_ids):
    label = str(raw.get("lead_instructor_name") or "")
    identity = raw.get("lead_instructor_identity") or {}
    external = identity.get("catalog_external_id")
    candidates = [person for person in people
                  if str((person.get("external_ids") or {}).get("instructor_id") or "") == str(external)]
    lead = (candidates[0] if raw.get("lead_instructor_id") and external
            and identity.get("status") == "verified" and len(candidates) == 1 else None)
    instructor = str(lead.get("display_name") or "") if lead else ""
    course_claims = {str(raw[field]) for field in ("catalog_course_id", "external_course_id")
                     if raw.get(field) and str(raw[field]) in catalog_ids}
    course = next(iter(course_claims)) if len(course_claims) == 1 else None
    start, end = bounds(raw)
    is_positive = positive(raw)
    # An unresolved named lead is not an unassigned lead. Both conservatively
    # block relevant resource time; neither gets guessed owner gravity.
    role = ("explicit_catalog_lead" if instructor else
            "unassigned_no_verified_default" if identity.get("status") == "unassigned"
            and raw.get("lead_instructor_id") is None and not label else "unresolved_lead")
    gravity = bool(is_positive and start and end and instructor and course)
    canonical.update(start=start, end=end, instructor=instructor or "Unknown",
                     instructor_unassigned=not instructor, course_id=course,
                     kind="paid" if gravity else "hold",
                     strict_canonical_commitment=True,
                     gravity_disposition="candidate" if gravity else role if is_positive else "hard_only",
                     public_direct_booking=False)
    return canonical


def hard_block_audit(rows, projected, reports):
    raw = {row["canonical_session_id"]: bounds(row) for row in rows if positive(row)}
    if len(raw) != sum(positive(row) for row in rows):
        raise ValueError("Duplicate positive canonical commitment identity")
    canon = {row["source_event_id"]: row for row in projected if row.get("strict_canonical_commitment")}
    if any(key not in canon or pair != (canon[key]["start"], canon[key]["end"]) for key, pair in raw.items()):
        raise ValueError("Operational projection lost a positive canonical commitment")
    engine_seen, engine_gravity = set(), set()
    for report in reports:
        for source in report.get("normalized_occupancy", []):
            if source.get("id") in raw:
                key = source["id"]
                pair = raw[key]
                engine_seen.add(key)
                if source.get("kind") in {"paid", "seated"} and source.get("course"):
                    engine_gravity.add(key)
                if instant(source["start"]) != pair[0] or instant(source["end"]) != pair[1]:
                    raise ValueError("Operational calculation changed canonical consumption bounds")
    return {
        "positive_source_rows": len(raw),
        "positive_hard_rows": sum(pair != (None, None) for pair in raw.values()),
        "positive_seen_in_evaluated_windows": len(engine_seen),
        "positive_gravity_seen_in_evaluated_windows": len(engine_gravity),
        "gravity_dispositions": dict(Counter(canon[key]["gravity_disposition"] for key in raw)),
    }
