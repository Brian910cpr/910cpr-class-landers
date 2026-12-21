"""Explicitly activated V2 publication bridge; no external writes or new scheduler.

Coverage is evidence, not inferred from room hours or an inverse availability row.
Malformed occupancy closes only intersecting declared resource/instructor windows;
missing bounds close the affected resource horizon. Existing records are immutable.
"""
from copy import deepcopy
from collections import Counter
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo
from scripts.layered_selector_adapter import aware, build_shadow
from scripts.layered_scheduling_engine import encode as encode_value
import json
from urllib.parse import urlsplit, parse_qsl


def encode(value):
    return json.loads(json.dumps(value, default=encode_value))

SCHEMA = "layered-publication.v2"


def active(policy):
    return policy.get("mode") == "active_local_v2"


def _private(source):
    return str(source.get("visibility") or "").strip().lower() in {"private", "internal"}


def _identities(source):
    return {str(value) for value in (source.get("source_event_id"), source.get("external_class_id"))
            if value is not None and str(value).strip()}


def _route_restricted(source):
    return (str(source.get("visibility") or "").strip().lower()
            in {"private", "internal", "unlisted"}
            or source.get("public_direct_booking") is False)


def _seated_identity_evidence(offer):
    """Exact identities and typed legacy destinations, not time or name guesses."""
    block = offer.get("sourceAvailabilityBlock") or {}
    ids = {str(v).strip() for v in (offer.get("session_id"),
        offer.get("sourceSessionId"), block.get("sessionId")) if v is not None and str(v).strip()}
    block_id = str(offer.get("availabilityBlockId") or "")
    if block_id.startswith("seated:") and block_id[7:].strip():
        ids.add(block_id[7:].strip())
    targets = set()
    for field in ("registrationUrl", "appointmentUrl"):
        url = urlsplit(str(offer.get(field) or ""))
        if (url.scheme, url.netloc, url.path) != (
                "https", "coastalcprtraining.enrollware.com", "/enroll"):
            continue
        values = [v for k, v in parse_qsl(url.query, keep_blank_values=True)
                  if k.lower() in {"id", "classid", "classschedid", "class_id"}]
        if len(values) != 1 or not values[0].strip():
            return ids, targets, False
        targets.add(values[0])
    return ids, targets, len(targets) <= 1


def _restricted_seated_route(offer, sources, restricted_ids):
    """Contain restricted and inconsistent existing routes; no new admission."""
    if _route_restricted(offer):
        return True
    try:
        ids, targets, valid = _seated_identity_evidence(offer)
    except (AttributeError, TypeError, ValueError):
        return True
    if not valid or (ids | targets) & restricted_ids:
        return True
    canonical = [row for row in sources
                 if row.get("source_file") == "canonical_class_sessions"
                 and row.get("explicit_canonical_provenance") is not False]
    named = [row for row in canonical if ids & _identities(row)]
    if len(named) > 1:
        return True
    # A named canonical record requires affirmative visibility even when the
    # route is not a typed legacy destination. This does not admit a new route.
    if named and (str(named[0].get("visibility") or "").strip().lower() != "public"
                  or _route_restricted(named[0])):
        return True
    for target in targets:
        matched = [row for row in canonical if target in _identities(row)]
        if len(matched) > 1:
            return True
        if named and (not matched or matched[0] is not named[0]):
            # A known canonical identity cannot authorize an unrelated target.
            return True
        if matched:
            row = matched[0]
            if (str(row.get("visibility") or "").strip().lower() != "public"
                    or _route_restricted(row)):
                return True
        elif any(target in _identities(row)
                 and (str(row.get("visibility") or "").strip().lower() != "public"
                      or _route_restricted(row)) for row in sources):
            return True
        # Unrelated legacy-only routes retain their existing admission path.
        # This containment check is not positive proof of external bookability.
    return False


def project_sources(rows, course_metadata):
    """Read-only durable projection. Unknown counts stay unknown; zero is explicit.

    Fixtures use the same normalized DTO as durable-demand ingestion. This helper
    does not reconcile source identities, infer headcounts, or write registrations.
    """
    result = []
    # Reconcile privacy only by exact canonical IDs/aliases. Do not infer
    # that another appointment is private from a similar time or location.
    private_ids = {ident for row in rows
                   if row.get("source_file") == "canonical_class_sessions" and _private(row)
                   for ident in _identities(row)}
    for original in rows:
        row = deepcopy(original)
        if _identities(row) & private_ids:
            row["visibility"] = "private"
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
        row["explicit_canonical_provenance"] = (
            original.get("source_file") == "canonical_class_sessions"
            and original.get("explicit_canonical_provenance") is not False)
        row.setdefault("source_file", "canonical_class_sessions")
        result.append(row)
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
    projected.sort(key=lambda row: row.get("source_file") != "canonical_class_sessions")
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
            same_person = person == name or person in {"brian", "brian ennis"} and "brian" in name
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


def _advanced_session_conflict(offer, identity, sources):
    """Check imported ACLS/PALS choices against verified same-instructor seats."""
    if str(offer.get("courseFamily") or "").strip().upper() not in {"ACLS", "PALS"}:
        return None
    instructor = str(offer.get("instructor") or "").strip().casefold()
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
    own_verified_seat, other_verified_seat = False, False
    for row in sources:
        count = row.get("active_registration_count")
        known_positive = row.get("count_available") is True and type(count) is int and count > 0
        recorded_positive = row.get("native_occupied_lower_bound") is True
        if (row.get("source_file") != "canonical_class_sessions"
                or not (known_positive or recorded_positive) or not _identities(row)
                or str(row.get("instructor") or "").strip().casefold() != instructor):
            continue
        try:
            occupied_start, occupied_end = [aware(row[key]).astimezone(timezone.utc) for key in ("start", "end")]
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        if not (occupied_start < occupied_end and start < occupied_end and occupied_start < end):
            continue
        if identity in _identities(row):
            own_verified_seat = True
        else:
            other_verified_seat = True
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
    restricted_route_ids = {identity for source in calculation["projected_sources"]
                            if _route_restricted(source) for identity in _identities(source)}
    for source in calculation["projected_sources"]:
        for identity in [source.get("source_event_id"), source.get("external_class_id")]:
            if identity is not None and str(identity) not in counts:
                counts[str(identity)] = source
    advanced_issues = set()
    for original in seated_offers:
        identity = str(original.get("session_id") or original.get("sourceSessionId") or original.get("sourceAvailabilityBlock", {}).get("sessionId"))
        source = counts.get(identity)
        if _private(original) or identity in private_ids:
            rejected.append(dict(original, reasons=["private_occupancy_not_public_anchor"]))
        elif source and source.get("count_available") is True and source.get("active_registration_count") == 0:
            rejected.append(dict(original, reasons=["confirmed_zero_existing_booking_choice_retired"]))
        else:
            conflict = _advanced_session_conflict(original, identity, calculation["projected_sources"])
            if conflict == "advanced_overlap_with_verified_seat":
                rejected.append(dict(original, reasons=[conflict]))
                continue
            if conflict == "multiple_verified_advanced_seats":
                advanced_issues.add(original["date"])
            accepted.append(deepcopy(original))
    # Every retained existing class is that exact course's day anchor,
    # including when its roster count is unknown. Consolidate across separate
    # Google availability gaps without suppressing different course formats.
    day_anchors = {(o['date'], str(o['courseId'])) for o in accepted
                   if o.get('offerType') == 'seated_class'}
    def instructor_key(name):
        key = str(name or '').strip().casefold()
        return 'brian ennis' if key == 'brian' else key
    # Public/unknown course occupancy still preserves existing anchor policy.
    # A verified private commitment has already blocked its actual interval.
    anchored_days = set()
    for source in calculation['projected_sources']:
        if (not _private(source) and source.get('course_id') and source.get('start') and source.get('end') and
                not source.get('normalization_issue') and aware(source['end']) > aware(source['start'])):
            anchored_days.add((aware(source['start']).date().isoformat(),
                               instructor_key(source.get('instructor'))))
    for offer in accepted:
        if offer.get('offerType') == 'seated_class':
            anchored_days.add((offer['date'], instructor_key(offer.get('instructor'))))
    # A verified BLS Initial or Renewal seat anchors only its exact course.
    # The protected canonical feed may omit a legacy course ID.
    regular_bls_courses = {
        "aha-bls-provider": "209806",
        "aha-bls-provider-renewal": "359474",
    }
    eastern = ZoneInfo("America/New_York")
    seated_regular_bls = {
        (aware(source["start"]).astimezone(eastern).date().isoformat(),
         instructor_key(source["instructor"]),
         regular_bls_courses.get(source.get("course_key"), str(source.get("course_id"))))
        for source in calculation["projected_sources"]
        if source.get("source_file") == "canonical_class_sessions"
        and (source.get("course_key") in regular_bls_courses
             or str(source.get("course_id")) in regular_bls_courses.values())
        and str(source.get("visibility", "")).casefold() == "public"
        and not _private(source)
        and not source.get("instructor_unassigned")
        and instructor_key(source.get("instructor"))
        and source.get("count_available") is True
        and type(source.get("active_registration_count")) is int
        and source["active_registration_count"] > 0
        and source.get("start") and source.get("end")
        and not source.get("normalization_issue")
        and aware(source["end"]) > aware(source["start"])
    }
    retained = []
    for offer in accepted:
        course = catalog.get(str(offer['courseId']), {})
        skills_edge = offer.get('scheduleRole') == 'barnacle' and (
            course.get('kind') == 'skills' or course.get('blended_classroom_skills') == 'blended')
        # A retained skills seat occupies its actual interval; it does not consume
        # the whole day's eligible skills edges. Calculation already checks each
        # candidate's 45-minute instruction plus 15-minute cleanup and conflicts.
        if (offer.get("offerType") == "dynamic_appointment"
                and (offer["date"], instructor_key(offer.get("instructor")),
                     str(offer["courseId"])) in seated_regular_bls
                and not skills_edge):
            rejected.append(dict(offer, reasons=["existing_course_day_anchor"]))
        elif offer.get('offerType') != 'seated_class' and (offer['date'], str(offer['courseId'])) in day_anchors and not skills_edge:
            rejected.append(dict(offer, reasons=['existing_course_day_anchor']))
        elif offer.get('scheduleRole') == 'open_day' and (
                (offer['date'], instructor_key(offer.get('instructor'))) in anchored_days or
                (offer['date'], '') in anchored_days):
            rejected.append(dict(offer, reasons=['anchored_day_requires_attached_offer']))
        else:
            retained.append(offer)
    # Withholding an existing registration route is not permission to release
    # its prior consolidation hold. Apply the additional containment at the
    # publication boundary, after the incumbent day-anchor rules have run.
    accepted = []
    for offer in retained:
        if (offer.get("offerType") == "seated_class"
                and _restricted_seated_route(offer, calculation["projected_sources"], restricted_route_ids)):
            rejected.append(dict(offer, reasons=["private_occupancy_not_public_anchor"]))
        else:
            accepted.append(offer)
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
    return [{key: value for key, value in row.items()
             if key in PUBLIC_REJECTION_DIAGNOSTIC_FIELDS}
            for row in rows if isinstance(row, dict)]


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
