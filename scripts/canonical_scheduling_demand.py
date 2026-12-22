from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any, Iterable
from zoneinfo import ZoneInfo


ACTIVE_REGISTRATION_STATUSES = frozenset({"registered", "confirmed", "completed"})


def load_publication_demand(root: Path) -> dict[str, Any]:
    from scripts.fetch_canonical_scheduling_demand import validate_payload
    path = root / "data/runtime/canonical_scheduling_demand.json"
    if not path.exists():
        raise ValueError("Fresh canonical scheduling demand is required before publication")
    payload = validate_payload(json.loads(path.read_text(encoding="utf-8")))
    if "non_session_sources" not in payload:
        raise ValueError("Canonical non-session classification is required before publication")
    return payload


def exclude_retired_session_sources(
    occurrences: Iterable[dict[str, Any]], payload: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    """LanderWare cancellation wins for the exact imported occurrence only."""
    values = payload.get("retired_session_sources", [])
    retired = {(str(row["external_class_id"]), _start(row)) for row in values}
    kept, removed = [], []
    for row in occurrences:
        external_id = _text(row.get("external_session_id")) or _external_class_id(row)
        start = _start(row) or _start(row.get("timing") or {})
        if start is not None and (external_id, start) in retired:
            removed.append(external_id)
        else:
            kept.append(row)
    return kept, removed


def exclude_non_session_sources(occurrences: Iterable[dict[str, Any]], payload: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Use only reviewed canonical classifications, never infer from zero demand.

    The endpoint checks the complete reviewed source identity. A different start
    in the current projection must stop publication for reconciliation.
    """
    excluded = {str(row["external_class_id"]): row for row in payload.get("non_session_sources", [])}
    occurrences, _ = exclude_retired_session_sources(occurrences, payload)
    kept, removed = [], []
    for row in occurrences:
        external_id = _text(row.get("external_session_id")) or _external_class_id(row)
        decision = excluded.get(external_id)
        if decision is None:
            kept.append(row)
            continue
        start = _start(row) or _start(row.get("timing", {}))
        if start is None or start != _start(decision):
            raise ValueError(f"Non-session source identity changed: {external_id}; reconciliation required")
        removed.append(external_id)
    return kept, removed


def _text(value: Any) -> str:
    return str(value or "").strip()


def _identity(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _text(value).casefold()).strip()


def _instant(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _external_class_id(row: dict[str, Any]) -> str:
    return _text(row.get("external_class_id") or row.get("class_id") or row.get("session_id"))


def _course_identities(row: dict[str, Any]) -> set[str]:
    values = (
        row.get("external_course_id"), row.get("course_id"), row.get("course_key"),
        row.get("external_course_key"), row.get("course_number"),
    )
    return {normalized for value in values if (normalized := _identity(value))}


def _location(row: dict[str, Any]) -> str:
    return _identity(row.get("location_name") or row.get("location_display") or row.get("location"))


def _instructor(row: dict[str, Any]) -> str:
    return _identity(
        row.get("lead_instructor_name") or row.get("instructor_name") or row.get("instructor")
    )


def _start(row: dict[str, Any]) -> datetime | None:
    return _instant(row.get("start_at") or row.get("starts_at") or row.get("start"))


def _strict_occurrence_match(demand: dict[str, Any], occurrence: dict[str, Any]) -> bool:
    demand_courses = _course_identities(demand)
    occurrence_courses = _course_identities(occurrence)
    if not demand_courses or not occurrence_courses or demand_courses.isdisjoint(occurrence_courses):
        return False
    if _start(demand) is None or _start(demand) != _start(occurrence):
        return False
    if occurrence.get("public_request_only") is True:
        return (_native_seated_request(demand) or {}).get("session_id") == occurrence.get("session_id")
    if not _location(demand) or _location(demand) != _location(occurrence):
        return False
    demand_instructor = _instructor(demand)
    return not demand_instructor or demand_instructor == _instructor(occurrence)


# Canonical course identities with reviewed website request intake.
REQUEST_COURSES = {
    "aha-bls-provider": "209806",
    "aha-bls-provider-renewal": "359474",
    "aha-heartsaver-fa-cpr-aed": "209809",
}
SHIPYARD_ID = "fd44e20f-af86-4198-ab7c-fa13dad6a7fd"
REQUEST_ZONE = ZoneInfo("America/New_York")


def _native_seated_request(demand: dict[str, Any]) -> dict[str, Any] | None:
    """Project a real class without granting a native payment route."""
    canonical_id = _text(demand.get("canonical_session_id"))
    course_key = _text(demand.get("course_key"))
    course_id = REQUEST_COURSES.get(course_key)
    count, capacity = demand.get("active_registration_count"), demand.get("max_students")
    start, end = _start(demand), _instant(demand.get("end_at"))
    if not (
        re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", canonical_id)
        and not _text(demand.get("external_class_id"))
        and demand.get("source") == "manual"
        and demand.get("registration_backend") == "landerware"
        and demand.get("session_status") in ("scheduled", "active")
        and demand.get("visibility") == "public"
        and demand.get("public_direct_booking") is not False
        and demand.get("registration_status") == "open"
        and demand.get("workspace_projection_status") == "current"
        and demand.get("demand_basis") == "canonical_active_registrations"
        and demand.get("count_available") is True
        and type(count) is int and type(capacity) is int and 1 <= count < capacity
        and course_id and demand.get("external_course_id") in (None, "", course_id)
        and demand.get("location_id") == SHIPYARD_ID and _text(demand.get("lead_instructor_name"))
        and start and end and start.tzinfo and end.tzinfo and end > start
    ):
        return None
    local_start, local_end = start.astimezone(REQUEST_ZONE), end.astimezone(REQUEST_ZONE)
    key = "-".join((course_id, local_start.isoformat(), SHIPYARD_ID))
    return {
        "session_id": "request-" + sha256(key.encode()).hexdigest(),
        "course_id": course_id, "course_key": course_key, "course_name": demand.get("course_name"),
        "start_at": local_start.isoformat(), "end_at": local_end.isoformat(),
        "location_name": "Wilmington; Shipyard Blvd",
        "lead_instructor_name": demand["lead_instructor_name"],
        "source": "canonical_seated_request",
        "public_request_only": True, "visibility": "public",
        "session_status": demand["session_status"], "registration_status": "open",
        "public_direct_booking": True,
    }


def resolve_canonical_demand(
    occurrences: Iterable[dict[str, Any]],
    demand_rows: Iterable[dict[str, Any]],
    *, include_native_requests: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Attach PII-free canonical demand to schedule occurrences, failing closed.

    Exact external class identity wins. Fallback identity is deliberately strict and
    is accepted only when exactly one occurrence matches a durable Session.
    """
    demand_rows = list(demand_rows)
    # Derived request rows from a prior publication are never live evidence.
    source_rows = [deepcopy(row) for row in occurrences if row.get("public_request_only") is not True]
    projected = [candidate for row in demand_rows if include_native_requests and (candidate := _native_seated_request(row))]
    counts = {r["session_id"]: 0 for r in projected}
    for candidate in projected:
        counts[candidate["session_id"]] += 1
    for candidate in projected:
        if counts[candidate["session_id"]] != 1:
            continue
        if any(_start(row) == _start(candidate)
               and _course_identities(row) & _course_identities(candidate) for row in source_rows):
            continue
        source_rows.append(candidate)
    for demand in demand_rows:
        external_id = _text(demand.get("external_class_id"))
        native_id = re.fullmatch(r"lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", external_id)
        if not (native_id and demand.get("source") == "landerware_event"
                and demand.get("registration_backend") == "landerware"
                and demand.get("session_status") in ("scheduled", "active")
                and demand.get("visibility") == "public"
                and demand.get("public_direct_booking") is not False
                and demand.get("registration_status") == "open"
                and demand.get("workspace_projection_status") == "current"
                and demand.get("count_available") is True):
            continue
        if any(_external_class_id(row) == external_id for row in source_rows):
            continue
        start, end = _start(demand), _instant(demand.get("end_at"))
        if not start or not end or end <= start or not demand.get("external_course_id"):
            raise ValueError("Native public occurrence has invalid timing or course")
        source_rows.append({
            "session_id": external_id, "external_class_id": external_id,
            "course_id": demand["external_course_id"], "course_name": demand.get("course_name"),
            "start_at": demand["start_at"], "end_at": demand["end_at"],
            "location_name": demand.get("location_name"),
            "lead_instructor_name": demand.get("lead_instructor_name"),
            "source": "landerware_event", "session_status": demand["session_status"],
            "registration_status": "open", "public_direct_booking": True,
            "registration_backend": "landerware",
            "registration_url": "https://www.910cpr.com/register/?session=" + external_id,
        })
    resolved = source_rows
    exact: dict[str, list[int]] = {}
    for index, occurrence in enumerate(resolved):
        # Published projections are inputs to later refreshes, never demand truth.
        for key in ("canonical_session_id", "demand_match_basis", "demand_status"):
            occurrence.pop(key, None)
        occurrence.update(active_registration_count=None, count_available=False, demand_basis="unknown", demand_status="missing_canonical_session")
        if external_id := _external_class_id(occurrence):
            exact.setdefault(external_id, []).append(index)

    # One externally identified class cannot authorize two source routes.
    # Quarantine only explicitly claimed duplicate external IDs; do not
    # discard either occurrence or infer that its physical interval is free.
    ambiguous_exact = {
        index
        for demand in demand_rows
        if (external_id := _text(demand.get("external_class_id")))
        and len(exact.get(external_id, ())) > 1
        for index in exact[external_id]
    }
    for index in ambiguous_exact:
        resolved[index].update(
            demand_status="ambiguous", visibility="unknown",
            public_direct_booking=False, registration_status="closed",
            registration_status_source="canonical_class_sessions",
        )

    audits: list[dict[str, Any]] = []
    claimed: dict[int, str] = {}
    conflicted: set[int] = set()
    for demand in demand_rows:
        canonical_id = _text(demand.get("canonical_session_id") or demand.get("session_id") or demand.get("id"))
        external_id = _text(demand.get("external_class_id"))
        match_basis = "external_class_id"
        candidates = exact.get(external_id, []) if external_id else []
        if not external_id:
            match_basis = "strict_occurrence_identity"
            candidates = [index for index, row in enumerate(resolved) if _strict_occurrence_match(demand, row)]

        if len(candidates) != 1 or candidates[0] in ambiguous_exact:
            audits.append({
                "canonical_session_id": canonical_id,
                "external_class_id": external_id or None,
                "result": "ambiguous" if candidates else "unmatched",
                "match_basis": match_basis,
                "candidate_count": len(candidates),
            })
            continue

        index = candidates[0]
        if index in claimed:
            conflicted.add(index)
            resolved[index].update(active_registration_count=None, count_available=False, demand_basis="unknown")
            resolved[index].pop("canonical_session_id", None)
            resolved[index].pop("demand_match_basis", None)
            resolved[index]["demand_status"] = "ambiguous"
            # Conflicting canonical claims cannot authorize an existing route.
            # Keep the occurrence and its physical bounds for reconciliation.
            resolved[index].update(visibility="unknown", public_direct_booking=False,
                                   registration_status="closed",
                                   registration_status_source="canonical_class_sessions")
            for prior in audits:
                if prior.get("canonical_session_id") == claimed[index]:
                    prior["result"] = "ambiguous"
            audits.append({
                "canonical_session_id": canonical_id,
                "external_class_id": external_id or None,
                "result": "ambiguous",
                "match_basis": match_basis,
                "candidate_count": 1,
                "reason": "occurrence_already_claimed_by_another_canonical_session",
            })
            continue

        claimed[index] = canonical_id
        # A legacy public iCal/Enrollware shell must not override the matched
        # canonical appointment's visibility. Keep the operational seat and
        # interval below even when this identity is not publicly joinable.
        visibility = _text(demand.get("visibility")).casefold()
        if visibility:
            resolved[index]["visibility"] = visibility
        if ((visibility and visibility != "public")
                or demand.get("public_direct_booking") is False
                or demand.get("registration_status") == "closed"):
            resolved[index]["public_direct_booking"] = False
            resolved[index]["registration_status"] = "closed"
            resolved[index]["registration_status_source"] = "canonical_class_sessions"
        # External identity survives a reschedule; it does not prove that the
        # canonical occurrence still has the current source's start time.
        if _start(demand) != _start(resolved[index]):
            resolved[index].update(
                canonical_session_id=canonical_id, demand_status="stale_anchor",
                canonical_start_at=demand.get("start_at"),
            )
            audits.append({
                "canonical_session_id": canonical_id, "external_class_id": external_id,
                "result": "stale_anchor", "match_basis": match_basis,
                "source_start_at": resolved[index].get("start_at"),
                "canonical_start_at": demand.get("start_at"),
            })
            continue
        count = demand.get("active_registration_count")
        known = isinstance(count, int) and not isinstance(count, bool) and count >= 0 and demand.get("count_available") is not False
        if index in conflicted:
            continue
        resolved[index].update({
            "canonical_session_id": canonical_id,
            "active_registration_count": count if known else None,
            "count_available": known,
            "demand_basis": "canonical_active_registrations" if known else "unknown",
            "demand_status": "current" if known else _text(demand.get("demand_status")) or "unknown",
            "demand_match_basis": match_basis,
            "consumption_start_at": demand.get("consumption_start_at"),
            "consumption_end_at": demand.get("consumption_end_at"),
            "workspace_projection_status": demand.get("workspace_projection_status"),
            "source_observed_at": demand.get("source_observed_at"),
        })
        audits.append({
            "canonical_session_id": canonical_id,
            "external_class_id": external_id or None,
            "result": "matched" if known else "unknown",
            "match_basis": match_basis,
            "candidate_count": 1,
        })
    return resolved, audits



def summarize_positive_v1_attribution(
    demand_rows: Iterable[dict[str, Any]],
    audits: Iterable[dict[str, Any]],
    *,
    raw_demand_rows: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Count positive active canonical demand absent from *legacy V1 identity*.

    This is a read-only, identity-free diagnostic. A V1 mismatch does not imply
    missing V2 physical occupancy, public joinability or permission to suppress
    an entire day. Keep it out of public selector/anchor payloads.
    """
    rows, results = list(demand_rows), list(audits)
    raw_rows = rows if raw_demand_rows is None else list(raw_demand_rows)

    def identity(row):
        return (_text(row.get("canonical_session_id") or row.get("session_id") or row.get("id")),
                _text(row.get("external_class_id")))

    matches_by_identity = {}
    occurrence_counts = {}
    for audit in results:
        matches_by_identity.setdefault(identity(audit), []).append(audit)
    for row in rows:
        key = identity(row)
        occurrence_counts[key] = occurrence_counts.get(key, 0) + 1

    split = {key: 0 for key in (
        "matched", "missing_exact_identity", "missing_strict_identity",
        "stale_start", "unknown_count", "conflict", "unaligned_audit", "other")}
    raw_scheduled = [row for row in raw_rows if row.get("session_status") in ("scheduled", "active")]
    active_flag = sum(row.get("operational_has_active_seat") is True for row in raw_scheduled)
    stale_only = sum(row.get("operational_has_stale_commitment") is True
                     and row.get("operational_has_active_seat") is not True for row in raw_scheduled)
    summary: dict[str, Any] = {
        "scope": "v1_occurrence_identity_only_not_v2_occupancy",
        "positive_active_sessions": 0,
        "positive_recorded_without_external_roster_proof": 0,
        "matched_positive": 0,
        "unmatched_positive": 0,
        "ambiguous_positive": 0,
        "other_positive": 0,
        "positive_attribution_split": split,
        "raw_operational_flags": {
            "scheduled_or_active_rows": len(raw_scheduled),
            "active_seat_rows": active_flag,
            "stale_commitment_only_rows": stale_only,
            "rows_without_either_flag": len(raw_scheduled) - active_flag - stale_only,
        },
        "audit_alignment": {
            "projection_rows_without_unique_matching_audit": sum(
                count if not key[0] or count != 1 or len(matches_by_identity.get(key, ())) != 1 else 0
                for key, count in occurrence_counts.items()),
            "orphan_audit_rows": sum(len(values) for key, values in matches_by_identity.items()
                                     if not key[0] or key not in occurrence_counts),
        },
    }
    for row in rows:
        # A canonical registered/confirmed/completed seat is operational
        # demand even when an external roster is unavailable or stale.
        # Keep that distinct from external public-seat/booking authority.
        recorded = row.get("canonical_recorded_registration_count")
        seats = row.get("active_registration_count")
        trusted_recorded = type(recorded) is int and recorded > 0
        externally_proven = (row.get("count_available") is True
                             and type(seats) is int and seats > 0)
        if (row.get("session_status") not in ("scheduled", "active")
                or not (trusted_recorded or externally_proven)):
            continue
        summary["positive_active_sessions"] += 1
        if trusted_recorded and not externally_proven:
            summary["positive_recorded_without_external_roster_proof"] += 1
        identity_key = identity(row)
        possible = matches_by_identity.get(identity_key, ())
        aligned = bool(identity_key[0] and occurrence_counts[identity_key] == 1 and len(possible) == 1)
        audit = possible[0] if aligned else {}
        result = audit.get("result")
        basis = audit.get("match_basis")
        if not aligned:
            reason = "unaligned_audit"
        elif result == "unmatched" and basis == "external_class_id":
            reason = "missing_exact_identity"
        elif result == "unmatched" and basis == "strict_occurrence_identity":
            reason = "missing_strict_identity"
        else:
            reason = {"matched": "matched", "stale_anchor": "stale_start",
                      "unknown": "unknown_count", "ambiguous": "conflict"}.get(result, "other")
        split[reason] += 1
        key = {
            "matched": "matched_positive",
            "unmatched": "unmatched_positive",
            "ambiguous": "ambiguous_positive",
        }.get(result, "other_positive")
        summary[key] += 1
    if sum(split.values()) != summary["positive_active_sessions"]:
        raise AssertionError("Positive attribution totals disagree")
    summary["v1_identity_gap_positive"] = (
        summary["unmatched_positive"] + summary["ambiguous_positive"]
        + summary["other_positive"]
    )
    return summary


def reconciliation_issues(occurrences: list[dict[str, Any]], demand_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Publish safe diagnostics and close synthesis on BOTH sides of a move."""
    resolved, _ = resolve_canonical_demand(occurrences, demand_rows)
    issues = []
    for row in resolved:
        status = row.get("demand_status")
        if status == "current":
            continue
        code = {"stale_anchor": "STALE_ANCHOR", "missing_canonical_session": "MISSING_CANONICAL_SESSION",
                "external_reconciliation_required": "MISSING_ROSTER",
                "stale_reconciliation": "STALE_ROSTER"}.get(status, "RECONCILIATION_REQUIRED")
        dates = set()
        for value in (row.get("start_at"), row.get("canonical_start_at")):
            if instant := _instant(value):
                dates.add(instant.astimezone(ZoneInfo("America/New_York")).date().isoformat())
        for day in sorted(dates):
            issues.append({"date": day, "code": code, "externalClassId": _external_class_id(row),
                           "sourceStart": row.get("start_at"), "canonicalStart": row.get("canonical_start_at"),
                           "reason": status, "blocksSynthesis": True})
    for row in demand_rows:
        if (row.get("external_class_id") and row.get("count_available") is False
                and row.get("session_status") in ("scheduled", "active")
                and not any(_external_class_id(item) == row["external_class_id"] for item in resolved)):
            start = _start(row)
            if start:
                issues.append({"date": start.astimezone(ZoneInfo("America/New_York")).date().isoformat(),
                               "code": "STALE_ROSTER" if row.get("demand_status") == "stale_reconciliation" else "MISSING_ROSTER",
                               "externalClassId": row["external_class_id"],
                               "canonicalSessionId": row.get("canonical_session_id"),
                               "reason": row.get("demand_status") or "unknown", "blocksSynthesis": True})
        if row.get("workspace_projection_status") not in (None, "current"):
            start = _start(row)
            if start:
                issues.append({"date": start.astimezone(ZoneInfo("America/New_York")).date().isoformat(),
                               "code": "MISSING_SESSION_PROJECTION" if row["workspace_projection_status"] == "missing" else "STALE_SESSION_PROJECTION",
                               "externalClassId": row.get("external_class_id"),
                               "canonicalSessionId": row.get("canonical_session_id"),
                               "reason": row["workspace_projection_status"], "blocksSynthesis": True})
    return issues
