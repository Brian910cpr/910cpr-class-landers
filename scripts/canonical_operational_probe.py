"""Read-only canonical commitments for the gated scheduler rehearsal."""
from collections import Counter
from datetime import datetime, timedelta, timezone

LIVE = {"scheduled", "active"}
OCCUPIED = {"attested_active", "stale_external_hard_only", "unverified_external_hard_only"}


# These canonical historical keys have an active, approved legacy alias to the
# class label. The exact public catalog key and numeric ID must still agree.
# Sources: historical_course_aliases, data/config/course_map.json (Initial),
# and course_catalog.json plus block_schedule_pages.json (both). Operational
# occupancy only; never an external enrollment alias or public booking route.
HISTORICAL_COURSE_KEYS = {
    "hist-course:7107a1c4f42ee0b1": ("252737", "aha_family_friends_cpr"),
    "hist-course:ece0e61a2f5e2edc": ("209806", "aha_bls_provider"),
}


def course_binding(raw, catalog):
    joined = str(raw.get("catalog_course_id") or "")
    alias = str(raw.get("external_course_id") or "")
    # Exact canonical identity, not a title match or an enrollment route.
    canonical_keys = {
        "aha-acls-provider-renewal": ("209818", "aha_acls_provider_renewal"),
        "aha-heartsaver-cpr-aed": ("344085", "aha_heartsaver_cpr_aed"),
    }
    canonical_key = canonical_keys.get(raw.get("course_key"))
    if canonical_key:
        cid, expected_key = canonical_key
        metadata = catalog.get(cid, {})
        if (metadata.get("course_key") != expected_key
                or any(value and value != cid for value in (joined, alias))):
            return None, "canonical_key_conflict"
        return cid, "verified_canonical_course_key"
    historical = HISTORICAL_COURSE_KEYS.get(raw.get("course_key"))
    if historical:
        cid, expected_key = historical
        metadata = catalog.get(cid, {}) if isinstance(catalog, dict) else {}
        if (metadata.get("course_key") != expected_key
                or any(value and value != cid for value in (joined, alias))):
            return None, "historical_key_conflict"
        return cid, "verified_historical_course_key"
    if joined in catalog:
        # A populated contradictory alias is not absence of evidence, even
        # when the alias is absent from the current selector catalog.
        if alias and alias != joined:
            return None, "joined_catalog_conflict"
        return joined, "joined_catalog_id"
    return None, "unresolved_course"


def instant(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.astimezone(timezone.utc) if result.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def bounds(raw):
    instruction_start = instant(raw.get("start_at"))
    instruction_end = instant(raw.get("end_at"))
    start = instant(raw.get("consumption_start_at") or raw.get("start_at"))
    end = instant(raw.get("consumption_end_at") or raw.get("end_at"))
    if not start or not end or start >= end:
        return None, None
    # Keep the entire independently recorded instructional interval even if
    # populated consumption bounds contradict it. Never invent a duration.
    if instruction_start and instruction_end and instruction_start < instruction_end:
        start = min(start, instruction_start)
        end = max(end, instruction_end)
    return start, end


def contradictory_bounds(raw):
    instruction_start = instant(raw.get("start_at"))
    instruction_end = instant(raw.get("end_at"))
    start = instant(raw.get("consumption_start_at") or raw.get("start_at"))
    end = instant(raw.get("consumption_end_at") or raw.get("end_at"))
    return bool(instruction_start and instruction_end and instruction_start < instruction_end
                and start and end and (start > instruction_start or end < instruction_end))


# Verified class-to-location FK and original source label describe the same
# Shipyard venue. Use the joined venue label for conservative blocking only;
# neither the label nor the default proves a resource assignment.
SHIPYARD_JOINED_LABEL = "910cpr office - shipyard blvd"
SHIPYARD_INTAKE_LABELS = frozenset({
    "910cpr,4018 shipyard blvd,room b,wilmington,nc28403",
    "910cpr, 4018 shipyard blvd, room b, wilmington",
    "4018 shipyard blvd, wilmington, nc",
    "4018 shipyard blvd, room b, wilmington, nc",
    "4018 shipyard blvd, wilmington",
    "910cpr office - shipyard blvd, 4018 shipyard blvd room b, wilmington, nc",
})


def bind_commitment(canonical, raw, people, catalog, policy=None, qualified=None):
    identity = raw.get("lead_instructor_identity") or {}
    external = identity.get("catalog_external_id")
    candidates = [person for person in people
                  if str((person.get("external_ids") or {}).get("instructor_id") or "") == str(external)]
    lead = (candidates[0] if raw.get("lead_instructor_id") and external
            and identity.get("status") == "verified" and len(candidates) == 1 else None)
    course, course_evidence = course_binding(raw, catalog)
    state = raw.get("operational_commitment_state")
    unassigned = (identity.get("status") == "unassigned" and raw.get("lead_instructor_id") is None
                  and not raw.get("lead_instructor_name"))
    binding = "explicit_catalog_lead" if lead else "unresolved_lead"
    if unassigned:
        binding = "unassigned_no_verified_default"
        owner_id = (policy or {}).get("brian_person_id")
        owners = [p for p in people if owner_id and p.get("person_id") == owner_id]
        if (state == "attested_active" and len(owners) == 1
                and course and qualified and qualified(owners[0], catalog[course])
                and str(catalog[course].get("course_family") or catalog[course].get("family") or "")
                not in (policy or {}).get("brian_excluded_families", [])):
            lead, binding = owners[0], "qualified_owner_default"
    instructor = str(lead.get("display_name") or "").strip() if lead else ""
    start, end = bounds(raw)
    conflict = contradictory_bounds(raw)
    instruction_start = instant(raw.get("start_at"))
    instruction_end = instant(raw.get("end_at"))
    valid_instruction = bool(start and end and instruction_start and instruction_end
                             and start <= instruction_start < instruction_end <= end)
    gravity = bool(state == "attested_active" and valid_instruction and instructor and course and not conflict)
    disposition = (
        "candidate" if gravity else "contradictory_consumption_bounds" if conflict else
        state if state in OCCUPIED - {"attested_active"} else
        "unresolved_instruction_interval" if state == "attested_active" and not valid_instruction else
        "unresolved_course" if state == "attested_active" and not course else
        binding if state == "attested_active" else "hard_only"
    )
    joined_location = str(raw.get("canonical_location_name") or "").strip()
    raw_location = str(raw.get("location_name") or "").strip()
    labels = ({"910cpr,4018 shipyard blvd,room b,wilmington,nc28403"}
              if (policy or {}).get("probe_original_shipyard_alias_only") is True
              else SHIPYARD_INTAKE_LABELS)
    if (raw.get("location_id") and joined_location.casefold() == SHIPYARD_JOINED_LABEL
            and raw_location.casefold() in labels):
        canonical["location"] = joined_location
    canonical.update(start=start, end=end,
                     instruction_start=instruction_start if valid_instruction else None,
                     instructor=instructor or "Unknown",
                     source_lead_unassigned=unassigned,
                     instructor_unassigned=not instructor, course_id=course,
                     kind="paid" if gravity else "hold", strict_canonical_commitment=True,
                     gravity_disposition=disposition, instructor_binding=binding, course_binding=course_evidence,
                     public_direct_booking=False)
    return canonical


def window_coverage(relationships, observed, selected, reports, closed):
    """Classify every commitment by actual selected-window geometry, without exporting IDs."""
    def index(rows, field):
        keys = [row.get(field) for row in rows]
        if any(not isinstance(key, str) or not key.strip() for key in keys) or len(set(keys)) != len(keys):
            raise ValueError("Invalid availability identity in window coverage")
        return set(keys)

    selected_ids = index(selected, "source_availability_window")
    evaluated_ids = index(reports, "availability_window")
    closed_ids = index(closed, "window_id")
    if evaluated_ids & closed_ids or evaluated_ids | closed_ids != selected_ids:
        raise ValueError("Availability coverage dispositions do not conserve selected windows")
    ranges = {"evaluated": [], "closed": []}
    for row in selected:
        start, end = instant(row.get("start")), instant(row.get("end"))
        if start is None or end is None or start >= end:
            raise ValueError("Invalid selected availability bounds in window coverage")
        group = "closed" if row["source_availability_window"] in closed_ids else "evaluated"
        ranges[group].append((start, end))

    result = dict(engine_observed=0, evaluated_overlap_not_observed=0,
                  closed_overlap_only=0, temporally_disjoint=0)
    for key, (start, end) in relationships.items():
        if key in observed:
            # Engine observations may legitimately include travel bookends.
            result["engine_observed"] += 1
        elif any(left < end and right > start for left, right in ranges["evaluated"]):
            result["evaluated_overlap_not_observed"] += 1
        elif any(left < end and right > start for left, right in ranges["closed"]):
            result["closed_overlap_only"] += 1
        else:
            result["temporally_disjoint"] += 1
    return result


def missing_horizon_coverage(relationships, observed, horizon):
    """Count unseen rows relative to the actual selector horizon, never disclose identities.

    A padded source scan can legitimately contain rows outside the selected horizon.
    This diagnostic does not establish lead/qualification coverage or pass a release gate.
    """
    first, last = map(instant, horizon)
    if first is None or last is None or first >= last:
        raise ValueError("Invalid selector horizon")
    result = dict(before_horizon=0, after_horizon=0, intersects_horizon=0)
    for key, (start, end) in relationships.items():
        if key in observed:
            continue
        if end <= first:
            result["before_horizon"] += 1
        elif start >= last:
            result["after_horizon"] += 1
        else:
            result["intersects_horizon"] += 1
    return result


def effective_window_audit(relationships, canon, selected, reports, closed, primary_resource):
    """Check physical overlap per selected window, not global source presence.

    Scope is the strict nonpublishing rehearsal only. This proves the recorded
    interval, not the correctness of extra travel or qualification policy.
    """
    result = dict(expected_pairs=0, verified_pairs=0, missing_effective_block_pairs=0,
                  unsafe_free_or_offer_pairs=0, closed_pairs=0,
                  unresolved_applicability_pairs=0, unrelated_pairs=0)
    by_window = {r["availability_window"]: r for r in reports}
    closed_ids = {r["window_id"] for r in closed}
    def name(value):
        return str(value or "").strip().casefold()
    def overlap(a, b, c, d):
        return a < d and c < b
    def interval(row):
        a, b = instant(row.get("start")), instant(row.get("end"))
        return (a, b) if a and b and a < b else None

    for window in selected:
        wid = window["source_availability_window"]
        ws, we = instant(window["start"]), instant(window["end"])
        instructor = name(window.get("instructor_name"))
        report = by_window.get(wid)
        for key, (start, end) in relationships.items():
            if not overlap(ws, we, start, end):
                continue
            source = canon[key]
            person = name(source.get("instructor"))
            same_person = bool(person and person == instructor)
            owner_alias = {person, instructor} <= {"brian", "brian ennis"}
            unknown_person = source.get("instructor_unassigned") is True or not person or person in {"unknown", "unassigned"}
            instructor_only = source.get("availability_location_mode") == "instructor_time_only"
            mapped_room = source.get("location_resolution") == "location_resource_map"
            same_room = not instructor_only and mapped_room and source.get("resource") in {None, "", primary_resource, "Shipyard Office"}
            if not (same_person or owner_alias or unknown_person or same_room):
                if not instructor_only and not mapped_room:
                    # Unresolved physical location must not be certified disjoint.
                    result["unresolved_applicability_pairs"] += 1
                else:
                    result["unrelated_pairs"] += 1
                continue
            result["expected_pairs"] += 1
            if wid in closed_ids:
                result["closed_pairs"] += 1
                continue
            left, right = max(ws, start), min(we, end)
            geometry = [] if report is None else [
                row for row in report.get("resource_availability", [])
                if name(row.get("instructor")) == instructor and row.get("location") == primary_resource
                and interval(row) == (ws, we)]
            identities = set()
            if report:
                for row in report.get("normalized_occupancy", []):
                    if ((row.get("id") == key or row.get("canonical_source_id") == key)
                            and interval(row) == (start, end)):
                        identity = row.get("id")
                        if isinstance(identity, str) and identity.strip():
                            identities.add(identity)
            if len(geometry) != 1:
                result["missing_effective_block_pairs"] += 1
                continue
            physical = geometry[0]
            # A union of contiguous, exact-provenance blocker segments can
            # cover the physical interval. Never bridge a gap or borrow
            # coverage from unrelated commitments.
            segments = []
            for blocker in physical.get("blockers", []):
                pair = interval(blocker)
                if blocker.get("source_id") in identities and pair:
                    a, b = max(left, pair[0]), min(right, pair[1])
                    if a < b:
                        segments.append((a, b))
            cursor = left
            for a, b in sorted(segments):
                if a > cursor:
                    break
                cursor = max(cursor, b)
            effective = cursor >= right
            unsafe = False
            for free in physical.get("free", []):
                a, b = map(instant, free) if isinstance(free, (tuple, list)) and len(free) == 2 else (None, None)
                if not a or not b or a >= b or overlap(a, b, left, right):
                    unsafe = True
            if not isinstance(physical.get("free"), list):
                unsafe = True
            for candidate in report.get("accepted", []):
                pair = interval(candidate)
                if pair is None or overlap(*pair, left, right):
                    unsafe = True
            if not isinstance(report.get("accepted"), list):
                unsafe = True
            if not effective:
                result["missing_effective_block_pairs"] += 1
            if unsafe:
                result["unsafe_free_or_offer_pairs"] += 1
            if effective and not unsafe:
                result["verified_pairs"] += 1
    return result


def padded_repeat_candidate_audit(rows, canon, observed, reports, courses, scope, horizon):
    """Independently check actual generated candidates against padded full-course starts.

    Zero candidates is unresolved, not evidence of no dependency. This is a
    diagnostic subset of the protected audit, not a release admission rule.
    """
    first, last = map(instant, horizon)
    if first is None or last is None or first >= last or scope not in {"course", "family"}:
        raise ValueError("Invalid padded repeat audit configuration")
    meta = {str(c["course_id"]): c for c in courses}
    def full_scope(cid):
        course = meta.get(str(cid))
        if not course or course.get("blended_classroom_skills") == "blended" or course.get("kind") == "skills":
            return None
        return str(cid) if scope == "course" else str(course.get("course_family") or course.get("family") or "") or None
    def person(value):
        name = str(value or "").strip().casefold()
        return "brian ennis" if name in {"brian", "brian ennis"} else name
    def key(candidate):
        return (str(candidate.get("course")), person(candidate.get("instructor")),
                candidate.get("location"), instant(candidate.get("start")), instant(candidate.get("end")))
    result = dict(padded_rows=0, rows_with_verified_candidate_pairs=0,
                  rows_with_unresolved_candidate_pairs=0, rows_without_generated_candidate=0,
                  expected_pairs=0, verified_pairs=0, unresolved_pairs=0)
    for ident, (left, right) in rows.items():
        if ident in observed or (left < last and right > first):
            continue
        source = canon[ident]
        group = full_scope(source.get("course_id"))
        instruction = instant(source.get("instruction_start"))
        instructor = person(source.get("instructor"))
        if source.get("gravity_disposition") != "candidate" or not group or not instruction or not instructor:
            continue
        result["padded_rows"] += 1
        expected = verified = 0
        for report in reports:
            accepted = {key(c) for c in report.get("accepted", [])}
            rejected = {key(c): c for c in report.get("rejected", [])}
            for candidate in report.get("candidates", []):
                cid, who, _, start, end = key(candidate)
                if (who != instructor or full_scope(cid) != group or not start
                        or abs(start - instruction) >= timedelta(hours=24)):
                    continue
                expected += 1
                match = rejected.get(key(candidate))
                if (end and end > start and match and key(candidate) not in accepted
                        and "full_course_repeat_gap" in match.get("reasons", [])):
                    verified += 1
        result["expected_pairs"] += expected
        result["verified_pairs"] += verified
        result["unresolved_pairs"] += expected - verified
        disposition = ("rows_without_generated_candidate" if not expected else
                       "rows_with_verified_candidate_pairs" if expected == verified else
                       "rows_with_unresolved_candidate_pairs")
        result[disposition] += 1
    return result


def hard_block_audit(rows, projected, reports, scoped_courses=None, *, selected=None, closed=None, primary_resource=None, horizon=None, repeat_courses=None, repeat_scope=None):
    # Compare an independent relationship count to the endpoint's classified
    # state. A legacy count/flag cannot silently shrink the denominator.
    live = [r for r in rows if r.get("session_status") in LIVE]
    if any(not r.get("canonical_session_id") for r in live):
        raise ValueError("Live operational row is missing canonical identity")
    if len({r["canonical_session_id"] for r in live}) != len(live):
        raise ValueError("Duplicate canonical commitment identity")
    raw = {}
    pending_only = {}
    for row in live:
        count = row.get("canonical_recorded_registration_count")
        state = row.get("operational_commitment_state")
        if type(count) is not int or count < 0 or (
                count > 0 and state not in OCCUPIED) or (count == 0 and state != "empty"):
            raise ValueError("Operational endpoint contract missing or disagrees with relationship count")
        pending = row.get("pending_payment_registration_count")
        if pending is not None and (type(pending) is not int or pending < 0):
            raise ValueError("Invalid pending registration relationship count")
        if pending and count == 0:
            pair = bounds(row)
            if pair == (None, None):
                raise ValueError("Pending registration has invalid consumption bounds")
            pending_only[row["canonical_session_id"]] = pair
        if count > 0:
            pair = bounds(row)
            if pair == (None, None):
                raise ValueError("Occupied relationship has invalid consumption bounds")
            raw[row["canonical_session_id"]] = pair
    canonical_projections = [row for row in projected if row.get("strict_canonical_commitment")]
    canon = {row["source_event_id"]: row for row in canonical_projections}
    if len(canon) != len(canonical_projections):
        raise ValueError("Duplicate projected canonical relationship")
    if any(row.get("public_direct_booking") is not False for row in canonical_projections):
        raise ValueError("Operational projection allowed public admission")
    if any(key not in canon or pair != (canon[key]["start"], canon[key]["end"]) for key, pair in raw.items()):
        raise ValueError("Operational projection lost an occupied canonical relationship")
    # Pending-only relationships are not paid demand. Until independently
    # proven expired, keep their complete physical interval and reject any
    # rehearsal that silently drops them or converts them into paid gravity.
    if any(key not in canon or pair != (canon[key]["start"], canon[key]["end"])
           or canon[key].get("kind") != "hold" for key, pair in pending_only.items()):
        raise ValueError("Operational projection lost pending registration protection")
    engine_seen, engine_gravity, pending_seen = set(), set(), set()
    for report in reports:
        for source in report.get("normalized_occupancy", []):
            key = source.get("id")
            if key in pending_only:
                pair = pending_only[key]
                if (instant(source["start"]) != pair[0] or instant(source["end"]) != pair[1]
                        or source.get("kind") != "hold"):
                    raise ValueError("Operational calculation changed pending registration protection")
                pending_seen.add(key)
            if key not in raw:
                continue
            pair = raw[key]
            engine_seen.add(key)
            if source.get("kind") in {"paid", "seated"} and source.get("course"):
                engine_gravity.add(key)
            if instant(source["start"]) != pair[0] or instant(source["end"]) != pair[1]:
                raise ValueError("Operational calculation changed canonical consumption bounds")
    declared_candidates = {key for key in raw if canon[key]["gravity_disposition"] == "candidate"}
    candidates = {key for key in declared_candidates if scoped_courses is None
                  or canon[key]["course_id"] in scoped_courses}
    if engine_gravity - candidates:
        raise ValueError("A hard-only relationship acquired demand gravity")
    dispositions = Counter(canon[key]["gravity_disposition"] for key in raw)
    dispositions.pop("candidate", None)
    dispositions.update({"outside_evaluated_course_scope": len(declared_candidates - candidates),
                         "gravity_observed": len(engine_gravity),
                         "candidate_not_evaluated": len(candidates - engine_gravity)})
    coverage = {}
    if selected is not None:
        coverage = {
            "occupied_window_coverage": window_coverage(raw, engine_seen, selected, reports, closed or []),
            "pending_window_coverage": window_coverage(pending_only, pending_seen, selected, reports, closed or []),
            # Temporal diagnostics only; disjoint or closed does not establish
            # complete horizon, qualification, or release coverage.
            "missing_gravity_window_coverage": window_coverage(
                {key: raw[key] for key in candidates - engine_gravity},
                set(), selected, reports, closed or []),
        }
    if horizon is not None:
        coverage.update({
            "missing_occupied_horizon_coverage": missing_horizon_coverage(raw, engine_seen, horizon),
            "missing_pending_horizon_coverage": missing_horizon_coverage(pending_only, pending_seen, horizon),
            "missing_gravity_horizon_coverage": missing_horizon_coverage(
                {key: raw[key] for key in candidates}, engine_gravity, horizon),
        })
    if horizon is not None and repeat_courses is not None:
        coverage["padded_repeat_candidate_audit"] = padded_repeat_candidate_audit(
            {key: raw[key] for key in candidates}, canon, engine_gravity,
            reports, repeat_courses, repeat_scope, horizon)
    effective = {}
    if selected is not None and primary_resource is not None:
        effective = effective_window_audit(raw | pending_only, canon, selected, reports, closed or [], primary_resource)
        coverage["effective_window_coverage"] = effective
    geometry_complete = not effective or (effective["expected_pairs"] == effective["verified_pairs"]
                         and effective["unresolved_applicability_pairs"] == 0)
    return {
        **coverage,
        "pending_only_source_rows": len(pending_only),
        "pending_only_seen_in_evaluated_windows": len(pending_seen),
        "positive_source_rows": len(raw),
        "positive_hard_rows": len(raw),
        "global_hard_projection_verified": True,
        "positive_seen_in_evaluated_windows": len(engine_seen),
        "positive_gravity_seen_in_evaluated_windows": len(engine_gravity),
        "occupied_without_evaluated_window": len(set(raw) - engine_seen),
        "occupied_course_bindings": dict(Counter(canon[key]["course_binding"] for key in raw)),
        "audit_complete": bool(reports) and engine_seen == set(raw) and candidates == engine_gravity
                          and pending_seen == set(pending_only) and geometry_complete,
        "gravity_dispositions": {key: n for key, n in dispositions.items() if n},
    }
