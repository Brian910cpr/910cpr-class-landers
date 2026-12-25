"""Explicitly activated V2 publication bridge; no external writes or new scheduler.

Coverage is evidence, not inferred from room hours or an inverse availability row.
Malformed occupancy closes only intersecting declared resource/instructor windows;
missing bounds close the affected resource horizon. Existing records are immutable.
"""
from copy import deepcopy
from collections import Counter
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import parse_qsl, urlsplit
from scripts.layered_selector_adapter import (aware, build_shadow, verified_canonical_demand,
    confirmed_empty_canonical, explicit_registration_denial)
from scripts.layered_scheduling_engine import encode as encode_value
import json


def encode(value):
    return json.loads(json.dumps(value, default=encode_value))

SCHEMA = "layered-publication.v2"


def active(policy):
    return policy.get("mode") == "active_local_v2"


def _private(source):
    return (str(source.get("visibility") or "").strip().lower() in {"private", "internal", "unlisted"}
            or source.get("public_direct_booking") is False)


def _identities(source):
    return {str(value) for value in (source.get("source_event_id"), source.get("external_class_id"))
            if value is not None and str(value).strip()}


def disputed_legacy_seated_route(offer, projected_sources):
    """Hold ambiguous typed legacy join actions without changing occupancy.

    Both wire destinations must identify the same seated occurrence. A duplicate
    query key is ambiguous even if its values agree. This is not an eligibility
    grant: other publication gates still apply, and untyped routes remain there.
    """
    if offer.get("offerType") != "seated_class":
        return False
    source = offer.get("sourceAvailabilityBlock") or {}
    block = str(offer.get("availabilityBlockId") or "")
    identities = {str(value) for value in (
        offer.get("session_id"), offer.get("sourceSessionId"), source.get("sessionId"),
        block.removeprefix("seated:") if block.startswith("seated:") else None)
        if value is not None and str(value).strip()}
    urls = [str(offer.get(field) or "") for field in ("registrationUrl", "appointmentUrl")]
    typed = []
    for raw in urls:
        try:
            url = urlsplit(raw)
        except ValueError:
            typed.append(None)
            continue
        if (url.scheme, url.netloc, url.path) != (
                "https", "coastalcprtraining.enrollware.com", "/enroll"):
            typed.append(None)
            continue
        targets = [value for key, value in parse_qsl(url.query, keep_blank_values=True)
                   if key.lower() in {"id", "classid", "classschedid", "class_id"}]
        typed.append([] if url.fragment else targets)
    if all(targets is None for targets in typed):
        return False
    if len(identities) != 1:
        return True
    identity = next(iter(identities))
    if typed != [[identity], [identity]] or urls[0] != urls[1]:
        return True
    for row in projected_sources:
        if identity not in _identities(row):
            continue
        if (row.get("visibility") != "public" or row.get("public_direct_booking") is False
                or explicit_registration_denial(row)):
            return True
        if (row.get("source_file") != "canonical_class_sessions"
                or row.get("explicit_canonical_provenance") is False):
            continue
        # Compare only independently known occurrence fields. The projected end
        # may be resource consumption, not instructional end; don't equate them.
        if (row.get("course_id") and offer.get("courseId")
                and str(row["course_id"]) != str(offer["courseId"])):
            return True
        if row.get("start"):
            try:
                local_start = aware(row["start"]).astimezone(ZoneInfo("America/New_York"))
            except (ValueError, TypeError, OverflowError):
                return True
            if ((offer.get("date") and local_start.date().isoformat() != offer["date"])
                    or (offer.get("startTime") and local_start.strftime("%H:%M") != offer["startTime"])):
                return True
    return False


def project_sources(rows, course_metadata):
    """Read-only durable projection. Unknown counts stay unknown; zero is explicit.

    Fixtures use the same normalized DTO as durable-demand ingestion. This helper
    does not reconcile source identities, infer headcounts, or write registrations.
    """
    result = []
    # Reconcile restrictive visibility by exact IDs/aliases only. Apply
    # the legacy missing-source default here too, so a second projection
    # cannot newly restrict an identity. This is a privacy/denial guard,
    # not evidence of canonical demand (checked independently below).
    private_ids = {ident for row in rows
                   if row.get("source_file", "canonical_class_sessions") == "canonical_class_sessions"
                   and _private(row)
                   for ident in _identities(row)}
    denied_ids = {ident for row in rows
                  if row.get("source_file", "canonical_class_sessions") == "canonical_class_sessions"
                  and explicit_registration_denial(row)
                  for ident in _identities(row)}
    for original in rows:
        row = deepcopy(original)
        if _identities(row) & private_ids:
            row["visibility"] = "private"
        if _identities(row) & denied_ids and not explicit_registration_denial(row):
            # A stale mirror cannot override a known exact-identity denial.
            row["registration_status"] = "closed"
        row["course_id"] = str(row.get("course_id") or row.get("courseId") or "")
        cid = row["course_id"]
        try:
            if row.get("start") and (not row.get("end") or aware(row["end"]) <= aware(row["start"])):
                meta = course_metadata.get(cid, {})
                minutes = row.get("duration_minutes") or meta.get("scheduler_consumption_minutes") or meta.get("duration_minutes")
                if isinstance(minutes, (int, float)) and minutes > 0:
                    row["end"] = (aware(row["start"]) + timedelta(minutes=minutes)).isoformat()
                    row["duration_resolution"] = "source/course metadata"
        except (ValueError, TypeError):
            row["normalization_issue"] = "invalid_source_timestamp"
        count = row.get("active_registration_count")
        if row.get("count_available") is not True or not isinstance(count, int) or isinstance(count, bool) or count < 0:
            row["count_available"] = False
            row["active_registration_count"] = None
        # Do not grant verified operational demand using the legacy default.
        row["explicit_canonical_provenance"] = (
            original.get("source_file") == "canonical_class_sessions"
            and original.get("explicit_canonical_provenance", True) is True
        )
        row.setdefault("source_file", "canonical_class_sessions")
        result.append(row)
    # Exact canonical identity contradictions cannot be resolved by input order.
    # Keep every physical interval, but withhold demand and join eligibility
    # until authoritative evidence is consistent. Legacy mirrors do not vote.
    votes = {}
    conflicts = set()
    for row in result:
        identity = str(row.get("source_event_id") or "").strip()
        if not identity:
            continue
        if row.get("canonical_demand_conflict") is True:
            conflicts.add(identity)
        if row.get("explicit_canonical_provenance") is True:
            votes.setdefault(identity, set()).add(verified_canonical_demand(row))
    conflicts.update(identity for identity, states in votes.items()
                     if states == {True, False})
    conflict_aliases = set()
    for row in result:
        if str(row.get("source_event_id") or "").strip() in conflicts:
            row["canonical_demand_conflict"] = True
            row["public_direct_booking"] = False
            conflict_aliases.update(_identities(row))
    # Apply the existing exact-alias restriction on this pass, not only
    # when a later projection notices the new explicit booking denial.
    for row in result:
        if _identities(row) & conflict_aliases:
            row["visibility"] = "private"
    return result


def calculate(windows, occupancy, courses, policy, resources, now, interval,
              qualified, coverage, travel_minutes=None):
    """Partition normalization errors by window, retaining all relevant occupancy.

    A bad source cannot be removed to manufacture free space. Unknown offsite
    travel for the selected instructor closes that window; other instructors can
    remain eligible if they do not share the uncertain resource.
    """
    if not active(policy):
        raise ValueError("V2 requires explicit active_local_v2 configuration")
    # Leases measure elapsed time, not Eastern wall time. During the fall-back
    # hour, ZoneInfo comparisons ignore fold when both operands share a zone.
    now = aware(now).astimezone(timezone.utc)
    metadata = {str(c["course_id"]): c for c in courses}
    projected = project_sources(occupancy, metadata)
    projected.sort(key=lambda row: (
        row.get("explicit_canonical_provenance") is not True,
        row.get("source_file") != "canonical_class_sessions",
    ))
    known_rooms = {r["resource_name"] for location in resources.get("locations", [])
                   for r in location.get("internal_resources", [])}
    reports, issues = [], []
    for index, window in enumerate(windows):
        try:
            ws, we = map(aware, interval(window))
            if we <= ws:
                raise ValueError("invalid_resource_window")
        except (ValueError, TypeError, KeyError) as error:
            issues.append(dict(reason=str(error), instructor=window.get("instructor_name"),
                resource=policy["primary_resource"], window_id=window.get("source_availability_window")))
            continue
        name = str(window.get("instructor_name") or "").casefold().strip()
        room = policy["primary_resource"]
        relevant, invalid = [], []
        for source in projected:
            person = str(source.get("instructor") or "").casefold().strip()
            same_person = person == name or (
                str(window.get("person_id")) == str(policy["brian_person_id"])
                and person in {"brian", "brian ennis"}
                and instructor_key(person) == instructor_key(name)
            )
            resource = source.get("resource") or room
            # Match build_shadow's conservative venue-only primary-room fallback
            # before filtering other instructors' occupied intervals.
            if resource not in known_rooms or resource == "Shipyard Office":
                resource = room
            same_room = resource == room and source.get("location_resolution") == "location_resource_map"
            if source.get("availability_location_mode") == "instructor_time_only":
                same_room = False
            if not same_person and not same_room and not source.get("instructor_unassigned"):
                continue
            try:
                start, end = aware(source["start"]), aware(source["end"])
                if end <= start:
                    raise ValueError("unresolved duration")
                # Keep known intervals outside the window: travel and block edges
                # may affect the boundary even without literal overlap.
                relevant.append(source)
            except (KeyError, TypeError, ValueError):
                scope = source.get("uncertainty_scope", {})
                bounded = scope.get("start") and scope.get("end")
                if bounded:
                    try:
                        bounded = aware(scope["end"]) > aware(scope["start"])
                    except (ValueError, TypeError):
                        bounded = False
                if bounded and (aware(scope["end"]) <= ws or aware(scope["start"]) >= we):
                    continue
                if bounded:
                    uncertain = dict(source, start=scope["start"], end=scope["end"],
                        kind="uncertain", resource_uncertain=same_room,
                        uncertainty_reason="unresolved_occupied_bounds")
                    relevant.append(uncertain)
                    issues.append(dict(source_id=source.get("source_event_id"),
                        reason="unresolved_occupied_bounds", start=scope["start"], end=scope["end"],
                        instructor=source.get("instructor"), resource=resource))
                    continue
                invalid.append(dict(source_id=source.get("source_event_id"),
                    reason="unresolved_occupied_bounds", resource=resource,
                    instructor=window.get("instructor_name"), start=ws.isoformat(), end=we.isoformat()))
        fresh = []
        for proof in coverage or []:
            try:
                from scripts.layered_scheduling_engine import stamp
                if proof.get("status") != "known_complete":
                    continue
                for field in ("start", "end", "observed_at", "valid_until"):
                    stamp(proof[field])  # Proof bounds must explicitly carry timezone.
                observed = aware(proof["observed_at"]).astimezone(timezone.utc)
                freshness = timedelta(minutes=proof.get("freshness_minutes", 60))
                lease = min(aware(proof["valid_until"]).astimezone(timezone.utc), observed+freshness)
                if observed > now or freshness.total_seconds() <= 0 or lease <= now:
                    continue
                fresh.append(dict(proof,valid_until=lease.isoformat()))
            except (KeyError, ValueError, TypeError):
                continue  # Invalid evidence cannot open a window.
        if invalid:
            issues.extend(invalid)
            continue
        try:
            report = build_shadow([window], relevant, courses, policy, resources, now,
                interval, qualified, lead_minutes=policy.get("lead_minutes", 1440),
                travel_minutes=travel_minutes, commitment_coverage=fresh,
                shared_room_edges=True)
            report["adapter_mode"] = "active_local_v2"
            report["availability_window"] = window.get("source_availability_window", str(index))
            # Coverage lease must survive both publication and browser rendering.
            matched = [p for p in fresh if p.get("instructor") == window["instructor_name"]
                and p.get("location") == room and aware(p["start"]) <= ws and we <= aware(p["end"])]
            report["valid_until"] = min((aware(p["valid_until"]).astimezone(timezone.utc) for p in matched), default=now)
            reports.append(report)
        except ValueError as error:
            issues.append(dict(reason=str(error), instructor=window.get("instructor_name"),
                resource=room, start=ws.isoformat(), end=we.isoformat()))
    return dict(schema=SCHEMA, reports=reports, issues=issues, projected_sources=projected,
        counts=dict(input_sources=len(occupancy), normalized_sources=len(projected),
                    input_windows=len(windows), evaluated_windows=len(reports),
                    failed_windows=len(windows)-len(reports), uncertainty_issues=len(issues)))


def instructor_key(name):
    """Existing exact publication alias; not a qualification or fuzzy identity match."""
    key = str(name or '').strip().casefold()
    return 'brian ennis' if key == 'brian' else key


def _advanced_session_conflict(offer, identity, sources):
    """Check imported ACLS/PALS choices against same-instructor demand and holds."""
    if str(offer.get("courseFamily") or "").strip().upper() not in {"ACLS", "PALS"}:
        return None
    instructor = instructor_key(offer.get("instructor"))
    if not instructor or instructor == "unknown":
        return None
    try:
        start = aware(f"{offer['date']}T{offer['startTime']}").astimezone(timezone.utc)
        length = int(offer.get("schedulerConsumptionMinutes") or offer.get("durationMinutes") or 0)
        if length <= 0:
            return None
        end = start + timedelta(minutes=length)
    except (KeyError, ValueError, TypeError, OverflowError):
        return None
    own_verified_seat, other_verified_seat, other_hold = False, False, False
    for row in sources:
        count = row.get("active_registration_count")
        known_positive = row.get("count_available") is True and type(count) is int and count > 0
        recorded_positive = row.get("native_occupied_lower_bound") is True
        # Retain the previous positive-occupancy guard independently of demand.
        # A contradictory or unproven positive cannot confer a verified Anchor.
        legacy_positive = (row.get("source_file") == "canonical_class_sessions"
                           and (known_positive or recorded_positive) and bool(_identities(row)))
        hard_hold = (row.get("kind") in {"commitment", "hold", "uncertain", "blocked"}
                     or row.get("resource_uncertain") is True)
        verified = verified_canonical_demand(row)
        if (not (verified or legacy_positive or hard_hold)
                or instructor_key(row.get("instructor")) != instructor):
            continue
        try:
            occupied_start, occupied_end = [aware(row[key]).astimezone(timezone.utc) for key in ("start", "end")]
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        if not (occupied_start < occupied_end and start < occupied_end and occupied_start < end):
            continue
        if identity in _identities(row):
            if verified:
                own_verified_seat = True
        elif verified:
            other_verified_seat = True
        else:
            other_hold = True
    if other_hold:
        return "advanced_overlap_with_unverified_occupancy"
    if other_verified_seat:
        return "multiple_verified_advanced_seats" if own_verified_seat else "advanced_overlap_with_verified_seat"
    return None


def publish(calculation, page_config, courses, windows, now, url_for, public_reasons,
            seated_offers=()):
    """Translate accepted calculations to the existing URL/feed/renderer contract."""
    from scripts.apply_anchor_policy import _rebuild_dates
    now = aware(now).astimezone(timezone.utc)
    catalog = {str(c["course_id"]): c for c in courses}
    origins = {str(w.get("source_availability_window", i)): w for i, w in enumerate(windows)}
    accepted, rejected = [], []
    def diagnostic(candidate):
        row = encode(candidate)
        start = aware(candidate["start"])
        course = catalog.get(candidate["course"], {})
        row.update(date=start.date().isoformat(), startTime=start.strftime("%H:%M"),
            courseId=candidate["course"], courseFamily=course.get("course_family") or course.get("family"),
            courseName=course.get("clean_course_name") or course.get("short_title") or candidate["course"])
        return row
    for report in calculation["reports"]:
        rejected.extend(diagnostic(candidate) for candidate in report["rejected"])
        for candidate in report["accepted"]:
            course = catalog[candidate["course"]]
            start, end = aware(candidate["start"]), aware(candidate["end"])
            window = origins[report["availability_window"]]
            day_id, container_id, url, blocker = url_for(window, start, candidate["course"])
            reasons = list(public_reasons(start, course))
            allowed_families = set(window.get("allowed_course_families", []))
            if allowed_families and (course.get("course_family") or course.get("family")) not in allowed_families:
                reasons.append("course_family_not_allowed_by_availability")
            if window.get("public_location_allowed") is False:
                reasons.append("location_not_allowed_by_public_policy")
            if blocker: reasons.append(blocker)
            if not url: reasons.append("missing_owned_appointment_url")
            if report["valid_until"] <= now: reasons.append("expired_coverage_proof")
            if reasons:
                rejected.append(dict(diagnostic(candidate), reasons=reasons))
                continue
            instruction = int((candidate["instruction_end"]-candidate["start"]).total_seconds()/60)
            accepted.append(dict(courseId=candidate["course"], courseName=course.get("schedule_page_option", {}).get("display_label") or course.get("clean_course_name") or course.get("short_title") or candidate["course"],
                courseFamily=course.get("course_family") or course.get("family"),
                deliveryMode=course.get("blended_classroom_skills") or course.get("delivery_type") or "classroom",
                date=start.date().isoformat(), startTime=start.strftime("%H:%M"),
                displayDate=start.strftime("%A, %B %d, %Y"), displayStartTime=start.strftime("%I:%M %p").lstrip("0"),
                durationMinutes=instruction, schedulerConsumptionMinutes=candidate["duration_minutes"],
                schedulerConsumptionEnd=end.strftime("%H:%M"), occupiedUntil=end.isoformat(),
                setupBufferMinutes=0, cleanupBufferMinutes=candidate["duration_minutes"]-instruction,
                instructor=candidate["instructor"], location=window.get("location_name"),
                resource=candidate["location"], appointmentDayId=day_id, matchedContainerId=container_id,
                appointmentUrl=url, registrationUrl=url, availabilityBlockId=report["availability_window"],
                availabilityWindow=report["availability_window"], sourceAvailabilityBlock=window.get("source_live_availability_block", {}),
                offerType="dynamic_appointment", scheduleRole="barnacle" if candidate["mode"]=="barnacle" else "open_day",
                sourceSessionIds=candidate["source_ids"], edgeIds=candidate["edge_ids"],
                validUntil=report["valid_until"].isoformat(), publicSelectable=True))
    # Never retire a source record. Confirmed-zero booking choices are retired
    # only from this projection; their occupied interval remains in calculation.
    counts = {}
    private_ids = {identity for source in calculation["projected_sources"] if _private(source)
                   for identity in _identities(source)}
    for source in calculation["projected_sources"]:
        for identity in [source.get("source_event_id"), source.get("external_class_id")]:
            if identity is not None and str(identity) not in counts:
                counts[str(identity)] = source
    # Exact, canonical, known-full seats deny join actions independently of
    # the engine. Never infer spare seats from unknown or malformed capacity.
    full_ids = {identity for row in calculation["projected_sources"]
                if verified_canonical_demand(row) and row.get("count_available") is True
                and type(row.get("max_students")) is int and row["max_students"] > 0
                and type(row.get("active_registration_count")) is int
                and row["active_registration_count"] >= row["max_students"]
                for identity in _identities(row)}
    denied_ids = {identity for row in calculation["projected_sources"]
                  if explicit_registration_denial(row) for identity in _identities(row)}
    advanced_issues = set()
    withheld_seated = []
    for original in seated_offers:
        identity = str(original.get("session_id") or original.get("sourceSessionId") or original.get("sourceAvailabilityBlock", {}).get("sessionId"))
        source = counts.get(identity)
        # Any explicit exact source identity can carry a negative admission
        # restriction. A stale primary alias must not mask a restricted
        # secondary identity; this does not positively authorize any route.
        block = str(original.get("availabilityBlockId") or "")
        identities = {str(value) for value in (
            original.get("session_id"), original.get("sourceSessionId"),
            (original.get("sourceAvailabilityBlock") or {}).get("sessionId"),
            block.removeprefix("seated:") if block.startswith("seated:") else None)
            if value is not None and str(value).strip()}
        if _private(original) or identities & private_ids:
            rejected.append(dict(original, reasons=["private_occupancy_not_public_anchor"]))
        elif identities & full_ids:
            rejected.append(dict(original, reasons=["known_full_existing_booking_choice_retired"]))
        elif explicit_registration_denial(original) or identities & denied_ids:
            rejected.append(dict(original, reasons=["closed_existing_booking_choice_retired"]))
        elif source and source.get("count_available") is True and source.get("active_registration_count") == 0:
            rejected.append(dict(original, reasons=["confirmed_zero_existing_booking_choice_retired"]))
        else:
            conflict = _advanced_session_conflict(original, identity, calculation["projected_sources"])
            if conflict in {"advanced_overlap_with_verified_seat",
                            "advanced_overlap_with_unverified_occupancy"}:
                rejected.append(dict(original, reasons=[conflict]))
                continue
            if conflict == "multiple_verified_advanced_seats":
                advanced_issues.add(original["date"])
            if disputed_legacy_seated_route(original, calculation["projected_sources"]):
                # Keep the same operational day gravity as before; only the
                # unverified customer-facing choice is withheld.
                withheld_seated.append(original)
                rejected.append(dict(original, reasons=["unverified_legacy_seated_route"]))
                continue
            accepted.append(deepcopy(original))
    # Exact-course consolidation is based on verified operational demand,
    # not a retained public row. Scope it to the source instructor, including
    # restricted sessions, without changing shared-resource conflict checks.
    day_anchors = set()
    for source in calculation["projected_sources"]:
        if (verified_canonical_demand(source) and source.get("course_id")
                and source.get("start") and source.get("end")
                and aware(source["end"]) > aware(source["start"])):
            day_anchors.add((aware(source["start"]).date().isoformat(),
                             instructor_key(source["instructor"]),
                             str(source["course_id"])))
    # Verified demand creates instructor-specific gravity even when the
    # session is restricted or has no legacy course ID. A split availability
    # window cannot reset a real Anchor. Keep the existing conservative
    # public-unknown gate pending its separate source/coverage validation.
    anchored_days = set()
    for source in calculation['projected_sources']:
        verified = verified_canonical_demand(source)
        legacy_guard = (not _private(source) and not confirmed_empty_canonical(source)
                        and source.get('course_id'))
        if ((verified or legacy_guard) and source.get('start') and source.get('end')
                and not source.get('normalization_issue')
                and aware(source['end']) > aware(source['start'])):
            anchored_days.add((aware(source['start']).date().isoformat(),
                               instructor_key(source.get('instructor'))))
    for offer in [*accepted, *withheld_seated]:
        if offer.get('offerType') == 'seated_class':
            identity = str(offer.get("session_id") or offer.get("sourceSessionId")
                           or offer.get("sourceAvailabilityBlock", {}).get("sessionId"))
            source = counts.get(identity)
            # Verified canonical assignment takes precedence over a stale or
            # omitted instructor on a retained public projection. Its day
            # gravity is already recorded above; never introduce a wildcard.
            if source and verified_canonical_demand(source):
                continue
            anchored_days.add((offer['date'], instructor_key(offer.get('instructor'))))
    # A verified regular BLS seat anchors its exact course. A distinct regular
    # course can attach to its proven edge; detached offers remain suppressed.
    # The protected canonical feed may omit a legacy course ID.
    regular_bls_ids = frozenset(("209806", "359474"))
    regular_bls_keys = frozenset(("aha-bls-provider", "aha-bls-provider-renewal"))
    eastern = ZoneInfo("America/New_York")
    regular_bls_key_ids = {"aha-bls-provider": "209806",
                           "aha-bls-provider-renewal": "359474"}
    seated_regular_bls = {}
    for source in calculation["projected_sources"]:
        if not (verified_canonical_demand(source)
                and (source.get("course_key") in regular_bls_keys
                     or str(source.get("course_id")) in regular_bls_ids)
                and source.get("start") and source.get("end")
                and aware(source["end"]) > aware(source["start"])):
            continue
        cid = str(source.get("course_id") or "")
        keyed = regular_bls_key_ids.get(source.get("course_key"))
        # Conflicting identifiers are not proof of a distinct course.
        exact = (keyed or cid) if not (keyed and cid and keyed != cid) else None
        day = aware(source["start"]).astimezone(eastern).date().isoformat()
        key = (day, instructor_key(source["instructor"]))
        seated_regular_bls.setdefault(key, []).append(
            (exact, str(source["source_event_id"])))

    def distinct_regular_bookend(offer, anchors):
        # Only engine-accepted, attached alternatives can pass this gate.
        # Unknown/conflicting exact identity and same-course demand fail closed.
        cid = str(offer["courseId"])
        if not anchors or any(exact not in regular_bls_ids or exact == cid
                              for exact, _ in anchors):
            return False
        return (offer.get("scheduleRole") == "barnacle"
                and bool(offer.get("edgeIds"))
                and bool(set(offer.get("sourceSessionIds") or ())
                         & {identity for _, identity in anchors}))
    retained = []
    for offer in accepted:
        course = catalog.get(str(offer['courseId']), {})
        skills_edge = offer.get('scheduleRole') == 'barnacle' and (
            course.get('kind') == 'skills' or course.get('blended_classroom_skills') == 'blended')
        # A retained skills seat occupies its actual interval; it does not consume
        # the whole day's eligible skills edges. Calculation already checks each
        # candidate's 45-minute instruction plus 15-minute cleanup and conflicts.
        if (offer.get("offerType") == "dynamic_appointment"
                and str(offer["courseId"]) in regular_bls_ids
                and (offer["date"], instructor_key(offer.get("instructor"))) in seated_regular_bls
                and not distinct_regular_bookend(offer, seated_regular_bls[
                    (offer["date"], instructor_key(offer.get("instructor")))])
                and not skills_edge):
            rejected.append(dict(offer, reasons=["existing_regular_bls_family_anchor"]))
        elif offer.get('offerType') != 'seated_class' and (offer['date'], instructor_key(offer.get('instructor')), str(offer['courseId'])) in day_anchors and not skills_edge:
            rejected.append(dict(offer, reasons=['existing_course_day_anchor']))
        elif offer.get('scheduleRole') == 'open_day' and (
                (offer['date'], instructor_key(offer.get('instructor'))) in anchored_days or
                (offer['date'], '') in anchored_days):
            rejected.append(dict(offer, reasons=['anchored_day_requires_attached_offer']))
        else:
            retained.append(offer)
    accepted = retained
    seen = set(); unique=[]
    for offer in accepted:
        key = (offer["date"],offer["startTime"],offer["courseId"],offer.get("instructor"),offer.get("offerType"))
        if key not in seen: unique.append(offer);seen.add(key)
    payload=dict(generatedAt=now.isoformat(), pageKey=page_config["page_key"], pageConfig=page_config,
        publicPage=page_config.get("output_path", ""), pilot="block_start_time_selector", readOnlyDataBuild=True,
        schedulingModel=SCHEMA, offers=unique, dates=[], counts={}, inputFiles={},
        whole_block_presented_as_class=False, availability_source_used="explicit_layered_coverage",
        availability_fallback_used=False, horizonDays=0, minimumLeadHours=0,
        rejectedCourseStartTimes=rejected, rejectionReasonCounts=dict(Counter(reason for row in rejected for reason in row.get("reasons",[]))),
        reconciliationIssues=[*calculation["issues"], *(
            dict(date=day, reason="multiple_verified_advanced_seats") for day in sorted(advanced_issues))],
        layeredDiagnostics=encode(calculation),
        proof=dict(whole_block_presented_as_class=False, availability_windows_are_not_rendered_as_class_times=True))
    _rebuild_dates(payload,unique)
    payload["counts"].update(calculation["counts"])
    return finalize(payload, now)


# Customer-facing rejection reports must not retain raw source offers.
# Rejected seated links and expired appointment DTOs can contain private
# registration URLs, rosters, internal source references and customer metadata.
PUBLIC_REJECTION_DIAGNOSTIC_FIELDS = frozenset({
    "date", "startTime", "courseId", "courseFamily", "courseName",
    "offerType", "scheduleRole", "reasons",
})


def public_rejection_diagnostics(rows):
    diagnostics = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        private_reasons = [reason for reason in row.get("reasons", [])
                           if reason in {"private_occupancy_not_public_anchor", "unverified_legacy_seated_route"}]
        if private_reasons:
            # Nonpublic or unresolved identities must not disclose geometry.
            diagnostics.append({"reasons": private_reasons})
        else:
            diagnostics.append({key: value for key, value in row.items()
                                if key in PUBLIC_REJECTION_DIAGNOSTIC_FIELDS})
    return diagnostics


def finalize(payload, now=None):
    """Shared V2 finalizer: enforce leases without reapplying V1 date suppression."""
    from scripts.apply_anchor_policy import _rebuild_dates
    from datetime import datetime, timezone
    now=aware(now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    result=deepcopy(payload)
    original=result.get("offers", [])
    kept=[]
    for offer in original:
        if offer.get("offerType")=="seated_class":
            kept.append(offer)
        elif offer.get("validUntil") and aware(offer["validUntil"]) > now:
            kept.append(offer)
        else:
            result.setdefault("rejectedCourseStartTimes", []).append(dict(offer,reasons=["expired_or_missing_scoped_lease"]))
    result["validUntil"] = max((o["validUntil"] for o in kept if o.get("offerType")!="seated_class"),default=now.isoformat())
    result["anchor_policy"] = dict(mode=SCHEMA,finalized=True)
    from scripts.public_registration_closures import apply_closures
    result = apply_closures(_rebuild_dates(result,kept))[0]
    # Redact after the closure filter, which may add rejected seated rows.
    result["rejectedCourseStartTimes"] = public_rejection_diagnostics(
        result.get("rejectedCourseStartTimes", []))
    return result
