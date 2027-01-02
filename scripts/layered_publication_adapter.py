"""Explicitly activated V2 publication bridge; no external writes or new scheduler.

Coverage is evidence, not inferred from room hours or an inverse availability row.
Malformed occupancy closes only intersecting declared resource/instructor windows;
missing bounds close the affected resource horizon. Existing records are immutable.
"""
from copy import deepcopy
from collections import Counter
from datetime import timedelta, timezone
from scripts.layered_selector_adapter import aware, build_shadow, demand_start
from scripts.layered_scheduling_engine import encode as encode_value, MissingDirectionalTravel
import json


def encode(value):
    return json.loads(json.dumps(value, default=encode_value))

SCHEMA = "layered-publication.v2"


def active(policy):
    return policy.get("mode") == "active_local_v2"


def _source_identities(source):
    return {str(value) for value in (source.get("source_event_id"), source.get("external_class_id"))
            if value is not None and str(value).strip()}


def _nonpublic_source(source):
    return (str(source.get("visibility") or "").strip().casefold() in
            {"private", "unlisted", "internal"} or source.get("public_direct_booking") is False)


def restrict_source_aliases(rows):
    """Copy restrictions across exact aliases before any time/resource partition.

    This step deliberately leaves physical bounds and demand counts unchanged.
    """
    result = []
    rows = list(rows)
    restricted_ids = {identity for source in rows
                      if (source.get("source_file") == "canonical_class_sessions"
                          or source.get("strict_canonical_commitment"))
                      and _nonpublic_source(source)
                      for identity in _source_identities(source)}
    # Resolve exact aliases before partitioning by instructor or room. A
    # mirror chain can otherwise lose the canonical restriction at its far end.
    links = {}
    for source in rows:
        ids = _source_identities(source)
        for identity in ids:
            links.setdefault(identity, set()).update(ids)
    pending = list(restricted_ids)
    while pending:
        for alias in links.get(pending.pop(), ()):
            if alias not in restricted_ids:
                restricted_ids.add(alias)
                pending.append(alias)
    for original in rows:
        row = deepcopy(original)
        if _source_identities(row) & restricted_ids:
            row["public_direct_booking"] = False
            if not _nonpublic_source(original):
                row["visibility"] = "private"
        result.append(row)
    return result


def project_sources(rows, course_metadata):
    """Read-only durable projection. Unknown counts stay unknown; zero is explicit.

    This helper does not infer headcounts or write registrations.
    """
    result = []
    for row in restrict_source_aliases(rows):
        row["course_id"] = str(row.get("course_id") or row.get("courseId") or "")
        cid = row["course_id"]
        try:
            if (not row.get("strict_canonical_commitment") and row.get("start")
                    and (not row.get("end") or aware(row["end"]) <= aware(row["start"]))):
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
        row.setdefault("source_file", "canonical_class_sessions")
        result.append(row)
    return result


def calculate(windows, occupancy, courses, policy, resources, now, interval,
              qualified, coverage, travel_minutes=None, *, strict_source_identity=False, repeat_occupancy=(),
              transition_witness=None):
    """Partition normalization errors by window, retaining all relevant occupancy.

    A bad source cannot be removed to manufacture free space. Unknown offsite
    travel for the selected instructor closes that window; other instructors can
    remain eligible if they do not share the uncertain resource.
    """
    if transition_witness is not None and not strict_source_identity:
        raise ValueError("transition witness requires strict rehearsal")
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
    reports, issues, closed_windows = [], [], []
    def close(window, reason, start=None, end=None):
        if strict_source_identity:
            closed_windows.append(dict(window_id=window.get("source_availability_window"),
                person_id=window.get("person_id"), instructor=window.get("instructor_name"),
                resource=policy["primary_resource"], start=start, end=end, reason=reason))
    for index, window in enumerate(windows):
        try:
            ws, we = map(aware, interval(window))
            if we <= ws:
                raise ValueError("invalid_resource_window")
        except (ValueError, TypeError, KeyError) as error:
            issues.append(dict(reason=str(error), instructor=window.get("instructor_name"),
                resource=policy["primary_resource"], window_id=window.get("source_availability_window")))
            close(window, "invalid_resource_window")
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
                # The restricted probe can test the older conservative horizon
                # candidate without changing the ordinary publication path.
                # This is a hypothesis, not a verified travel duration.
                if strict_source_identity and policy.get("probe_scope_distant_travel") is True:
                    durations = [v for v in (travel_minutes or {}).values()
                                 if type(v) in (int, float) and v >= 0]
                    horizon = timedelta(minutes=max(48 * 60, 24 * 60 + max(durations, default=0)))
                    if (end.astimezone(timezone.utc) < ws.astimezone(timezone.utc) - horizon
                            or start.astimezone(timezone.utc) > we.astimezone(timezone.utc) + horizon):
                        continue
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
            close(window, "unresolved_occupied_bounds", ws, we)
            continue
        try:
            report = build_shadow([window], relevant, courses, policy, resources, now,
                interval, qualified, lead_minutes=policy.get("lead_minutes", 1440),
                travel_minutes=travel_minutes, commitment_coverage=fresh,
                shared_room_edges=True, verified_demand_only=strict_source_identity,
                repeat_occupancy=project_sources(repeat_occupancy, metadata) if strict_source_identity else ())
            report["adapter_mode"] = "active_local_v2"
            report["availability_window"] = window.get("source_availability_window", str(index))
            # Coverage lease must survive both publication and browser rendering.
            matched = [p for p in fresh if p.get("instructor") == window["instructor_name"]
                and p.get("location") == room and aware(p["start"]) <= ws and we <= aware(p["end"])]
            report["valid_until"] = min((aware(p["valid_until"]).astimezone(timezone.utc) for p in matched), default=now)
            reports.append(report)
        except ValueError as error:
            if transition_witness is not None and isinstance(error, MissingDirectionalTravel):
                transition_witness(window, error)
            message = str(error)
            issues.append(dict(reason=message, instructor=window.get("instructor_name"),
                resource=room, start=ws.isoformat(), end=we.isoformat()))
            missing_route = message.startswith(("missing directional travel rule: ",
                                                "missing directional travel assumption: "))
            close(window, "missing_directional_travel_rule" if missing_route
                  else "calculation_error", ws, we)
    result = dict(schema=SCHEMA, reports=reports, issues=issues, projected_sources=projected,
        counts=dict(input_sources=len(occupancy), normalized_sources=len(projected),
                    input_windows=len(windows), evaluated_windows=len(reports),
                    failed_windows=len(windows)-len(reports), uncertainty_issues=len(issues)))
    if strict_source_identity:
        result["closed_windows"] = closed_windows
    return result


def _identities(source):
    return {str(value) for value in (source.get("source_event_id"), source.get("external_class_id"))
            if value is not None and str(value).strip()}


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


def _unique_public_clock_interval(candidate):
    """HH:MM routes cannot identify a fold or express elapsed time across DST.

    Refuse prospective routes before URL lookup or wall-clock deduplication.
    Existing seated records retain their original identities and are not changed.
    """
    points = []
    for key in ("start", "instruction_end", "end"):
        local = aware(candidate[key])
        instant = local.astimezone(timezone.utc)
        if instant.astimezone(local.tzinfo).replace(tzinfo=None) != local.replace(tzinfo=None):
            return False
        if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
            return False
        points.append(local)
    return len({point.utcoffset() for point in points}) == 1


def publish(calculation, page_config, courses, windows, now, url_for, public_reasons,
            seated_offers=(), *, verified_demand_only=False, seated_route_verified=None):
    """Translate accepted calculations to the existing URL/feed/renderer contract."""
    from scripts.apply_anchor_policy import _rebuild_dates
    now = aware(now).astimezone(timezone.utc)
    catalog = {str(c["course_id"]): c for c in courses}
    origins = {str(w.get("source_availability_window", i)): w for i, w in enumerate(windows)}
    accepted, rejected = [], []
    window_generation_reasons = Counter()
    def diagnostic(candidate):
        row = encode(candidate)
        start = aware(candidate["start"])
        course = catalog.get(candidate["course"], {})
        row.update(date=start.date().isoformat(), startTime=start.strftime("%H:%M"),
            courseId=candidate["course"], courseFamily=course.get("course_family") or course.get("family"),
            courseName=course.get("clean_course_name") or course.get("short_title") or candidate["course"])
        return row
    for report in calculation["reports"]:
        window_generation_reasons.update(report.get("window_generation_reasons", {}))
        rejected.extend(diagnostic(candidate) for candidate in report["rejected"])
        for candidate in report["accepted"]:
            course = catalog[candidate["course"]]
            start, end = aware(candidate["start"]), aware(candidate["end"])
            if not _unique_public_clock_interval(candidate):
                rejected.append(dict(diagnostic(candidate), reasons=["unrepresentable_public_clock_interval"]))
                continue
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
    nonpublic_identities = set()
    sources = calculation["projected_sources"]
    def source_identities(row):
        return {str(row[k]) for k in ("source_event_id", "external_class_id")
                if row.get(k) is not None and str(row[k]).strip()}
    canonical_ids = set()
    ambiguous_ids = set()
    if verified_demand_only:
        # Publication must honor the same transitive identity boundary as
        # the strict occupancy adapter, not just the first matching DTO.
        links = {}
        for source in sources:
            ids = source_identities(source)
            for identity in ids:
                links.setdefault(identity, set()).update(ids)
        components = {}
        for identity in links:
            if identity in components:
                continue
            component, pending = {identity}, [identity]
            while pending:
                for alias in links[pending.pop()] - component:
                    component.add(alias)
                    pending.append(alias)
            for alias in component:
                components[alias] = frozenset(component)
        def component_for(source):
            ids = source_identities(source)
            return components[next(iter(ids))] if ids else frozenset()
        def authority_signature(source):
            def instant(key):
                try:
                    return aware(source[key]).astimezone(timezone.utc).isoformat()
                except (KeyError, TypeError, ValueError, AttributeError):
                    return None
            instructor = str(source.get("instructor") or "").strip().casefold()
            if instructor == "brian":
                instructor = "brian ennis"
            return (source.get("gravity_disposition"), demand_start(source),
                    str(source.get("course_id") or ""), instructor,
                    instant("start"), instant("end"),
                    str(source.get("resource") or "").strip().casefold(),
                    str(source.get("location_resolution") or "").strip().casefold(),
                    str(source.get("availability_location_mode") or "").strip().casefold(),
                    bool(source.get("resource_uncertain")),
                    bool(source.get("instructor_unassigned")),
                    bool(source.get("normalization_issue")))
        authoritative = {}
        for source in sources:
            component = component_for(source)
            if _nonpublic_source(source):
                nonpublic_identities.update(component)
            if source.get("strict_canonical_commitment") and component:
                canonical_ids.update(component)
                authoritative.setdefault(component, set()).add(authority_signature(source))
        for component, signatures in authoritative.items():
            if len(signatures) > 1:
                ambiguous_ids.update(component)
        sources = sorted(sources, key=lambda row: not row.get("strict_canonical_commitment"))
    def verified(source):
        if not source or source_identities(source).intersection(ambiguous_ids):
            return False
        if source.get("strict_canonical_commitment"):
            return source.get("gravity_disposition") == "candidate" and demand_start(source) is not None
        if source_identities(source).intersection(canonical_ids):
            return False
        count = source.get("active_registration_count")
        return (source.get("operational_has_active_seat") is True or
                (source.get("count_available") is True and type(count) is int and count > 0))
    def strict_seated_conflict(source):
        """Verified joinability is separate from physical resource contention."""
        def person(row):
            key = str(row.get("instructor") or "").strip().casefold()
            return "brian ennis" if key == "brian" else key

        def room(row):
            if (row.get("location_resolution") != "location_resource_map"
                    or row.get("availability_location_mode") == "instructor_time_only"):
                return ""
            return str(row.get("resource") or "").strip().casefold()

        own_component = component_for(source)
        for other in sources:
            if component_for(other) & own_component:
                continue
            # Ambiguity prevents public admission, not physical protection.
            # Keep every authoritative candidate's occupied bounds when two
            # aliases disagree; neither is a reliable public booking choice.
            disputed_occupied = (
                other.get("strict_canonical_commitment")
                and bool(source_identities(other) & ambiguous_ids)
                and other.get("gravity_disposition") == "candidate"
                and demand_start(other) is not None
            )
            # Canonical hard-only rows are emitted as holds by bind_commitment.
            # They protect physical capacity without creating demand gravity.
            # Restrict this gate to that explicit contract, not arbitrary zero
            # counts or unclassified native choice rows.
            hard_commitment = (
                other.get("strict_canonical_commitment") is True
                and other.get("kind") == "hold"
                and bool(other.get("gravity_disposition"))
                and other.get("gravity_disposition") != "candidate"
            )
            if not verified(other) and not disputed_occupied and not hard_commitment:
                continue
            same_person = bool(person(source)) and person(source) == person(other)
            same_room = bool(room(source)) and room(source) == room(other)
            # An explicitly occupied, unresolved lead cannot certify an
            # independent instructor. Likewise an uncertain physical room
            # cannot certify independent capacity. Neither is a demand anchor.
            unresolved_person = hard_commitment and (
                other.get("instructor_unassigned") is True
                or person(other) in {"", "unknown", "unassigned"})
            unresolved_room = hard_commitment and (
                other.get("availability_location_mode") != "instructor_time_only"
                and (other.get("resource_uncertain") is True or not room(other)))
            if not (same_person or same_room or unresolved_person or unresolved_room):
                continue
            def occupied_interval(row):
                try:
                    left, right = (aware(row[key]).astimezone(timezone.utc)
                                   for key in ("start", "end"))
                    if left < right:
                        return left, right
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                    pass
                return None
            own = occupied_interval(source)
            theirs = occupied_interval(other)
            if theirs is None and hard_commitment:
                scope = other.get("uncertainty_scope")
                if isinstance(scope, dict):
                    theirs = occupied_interval(scope)
            if own is None or theirs is None:
                return True
            if own[0] < theirs[1] and theirs[0] < own[1]:
                return True
        return False

    def matched_source(offer):
        identity = (offer.get("session_id") or offer.get("sourceSessionId")
                    or offer.get("sourceAvailabilityBlock", {}).get("sessionId"))
        return counts.get(str(identity))
    for source in sources:
        # Multiple canonical/legacy representations can share an external
        # container ID. First-match lookup is useful for seat evidence, but
        # must never let a public-looking mirror hide a later private source.
        identities = [source.get("source_event_id"), source.get("external_class_id")]
        restricted = str(source.get("visibility") or "").strip().casefold() in {
            "private", "unlisted", "internal"}
        for identity in identities:
            if identity is not None:
                key = str(identity)
                if key not in counts:
                    counts[key] = source
                if restricted or source.get("public_direct_booking") is False:
                    nonpublic_identities.add(key)
    advanced_issues = set()
    for original in seated_offers:
        identity = (original.get("session_id") or original.get("sourceSessionId")
                    or original.get("sourceAvailabilityBlock", {}).get("sessionId"))
        source = counts.get(str(identity))
        # An explicitly nonpublic canonical session can occupy an instructor
        # without ever becoming a joinable public legacy booking choice.
        # The most restrictive visibility wins across every identity match,
        # not merely the first source DTO selected for seat lookup.
        visibility = {str(v).strip().casefold() for v in (
            original.get("visibility"), (source or {}).get("visibility"))}
        if (visibility.intersection({"private", "unlisted", "internal"})
                or str(identity) in nonpublic_identities):
            rejected.append(dict(original, reasons=["nonpublic_occupied_not_joinable"]))
        elif source and source.get("count_available") is True and source.get("active_registration_count") == 0:
            rejected.append(dict(original, reasons=["confirmed_zero_existing_booking_choice_retired"]))
        elif verified_demand_only:
            # The restricted rehearsal has no hosted route authority by default.
            # A paid operational interval is not itself public admission.
            reason = None
            if not verified(source):
                reason = "seated_demand_not_verified"
            elif (str(source.get("visibility") or "").strip().casefold() != "public"
                    or source.get("public_direct_booking") is not True):
                reason = "seated_public_joinability_not_verified"
            else:
                try:
                    start = aware(demand_start(source))
                    exact = (str(original.get("courseId")) == str(source.get("course_id"))
                             and original.get("date") == start.date().isoformat()
                             and original.get("startTime") == start.strftime("%H:%M")
                             and bool(original.get("instructor"))
                             and str(original["instructor"]).strip().casefold() ==
                                 str(source.get("instructor") or "").strip().casefold()
                             and not source.get("instructor_unassigned"))
                except (KeyError, TypeError, ValueError, AttributeError):
                    exact = False
                if not exact:
                    reason = "seated_source_geometry_mismatch"
                elif strict_seated_conflict(source):
                    reason = "seated_verified_resource_conflict"
                elif (not original.get("registrationUrl") or seated_route_verified is None
                      or seated_route_verified(source, original) is not True):
                    reason = "seated_hosted_route_not_verified"
            if reason:
                # An unverified listing may itself describe a private session.
                rejected.append(dict(reasons=[reason]))
            else:
                accepted.append(deepcopy(original))
        else:
            conflict = _advanced_session_conflict(original, str(identity), calculation["projected_sources"])
            if conflict == "advanced_overlap_with_verified_seat":
                rejected.append(dict(original, reasons=[conflict]))
                continue
            if conflict == "multiple_verified_advanced_seats":
                advanced_issues.add(original["date"])
                # Preserve both source commitments, but neither may admit
                # another public seat until the collision is reconciled.
                rejected.append(dict(reasons=[conflict]))
                continue
            accepted.append(deepcopy(original))
    # Every retained existing class is that exact course's day anchor,
    # including when its roster count is unknown. Consolidate across separate
    # Google availability gaps without suppressing different course formats.
    def instructor_key(name):
        key = str(name or '').strip().casefold()
        return 'brian ennis' if key == 'brian' else key
    def course_day(offer):
        key = (offer['date'], str(offer['courseId']))
        return key + (instructor_key(offer.get('instructor')),) if verified_demand_only else key
    day_anchors = {course_day(o) for o in accepted
                   if o.get('offerType') == 'seated_class' and
                   (not verified_demand_only or (o.get('instructor') and verified(matched_source(o))))}
    # Class occupancy comes from every program, not just the page's selected
    # courses. A second calendar gap does not reset an instructor's anchored day.
    anchored_days = set()
    for source in calculation['projected_sources']:
        if ((verified(source) and source.get('instructor') and not source.get('instructor_unassigned')
                if verified_demand_only else (source.get('course_id') and not _nonpublic_source(source)))
                and source.get('start') and source.get('end') and
                not source.get('normalization_issue') and aware(source['end']) > aware(source['start'])):
            identity_start = demand_start(source) if verified_demand_only else aware(source['start'])
            if identity_start is not None:
                anchored_days.add((aware(identity_start).date().isoformat(),
                                   instructor_key(source.get('instructor'))))
    for offer in accepted:
        if offer.get('offerType') == 'seated_class' and (not verified_demand_only or
                (offer.get('instructor') and verified(matched_source(offer)))):
            anchored_days.add((offer['date'], instructor_key(offer.get('instructor'))))
    retained = []
    for offer in accepted:
        course = catalog.get(str(offer['courseId']), {})
        skills_edge = offer.get('scheduleRole') == 'barnacle' and (
            course.get('kind') == 'skills' or course.get('blended_classroom_skills') == 'blended')
        # A retained skills seat occupies its actual interval; it does not consume
        # the whole day's eligible skills edges. Calculation already checks each
        # candidate's 45-minute instruction plus 15-minute cleanup and conflicts.
        if offer.get('offerType') != 'seated_class' and course_day(offer) in day_anchors and not skills_edge:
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
        windowGenerationReasonCounts=dict(window_generation_reasons),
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
    safe = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        reasons = row.get("reasons") or []
        # A private occupied appointment must not be discoverable through the
        # rejection diagnostic's otherwise useful course/date/start fields.
        # Keep only its aggregate reason; source geometry remains internal.
        if "nonpublic_occupied_not_joinable" in reasons:
            safe.append({"reasons": ["nonpublic_occupied_not_joinable"]})
        else:
            safe.append({key: value for key, value in row.items()
                         if key in PUBLIC_REJECTION_DIAGNOSTIC_FIELDS})
    return safe


def finalize(payload, now=None):
    """Shared V2 finalizer: enforce leases without reapplying V1 date suppression."""
    from scripts.apply_anchor_policy import _rebuild_dates
    from datetime import datetime, timezone
    now=aware(now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    result=deepcopy(payload)
    original=result.get("offers", [])
    def deadline(value):
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None
        except (ValueError, TypeError, OverflowError):
            return None

    kept=[]
    for offer in original:
        if offer.get("offerType")=="seated_class":
            kept.append(offer)
            continue
        expires = deadline(offer.get("validUntil"))
        if expires is not None and expires > now:
            kept.append(offer)
        else:
            result.setdefault("rejectedCourseStartTimes", []).append(dict(offer,reasons=["expired_or_missing_scoped_lease"]))
    result["anchor_policy"] = dict(mode=SCHEMA,finalized=True)
    from scripts.public_registration_closures import apply_closures
    result = apply_closures(_rebuild_dates(result,kept))[0]
    # The aggregate is a freshness hint, not permission to extend any offer.
    # Compute it from surviving scoped leases as UTC instants.
    expirations = (deadline(o.get("validUntil")) for o in result.get("offers", [])
                   if o.get("offerType") != "seated_class")
    result["validUntil"] = max((v for v in expirations if v is not None), default=now).isoformat()
    # Redact after the closure filter, which may add rejected seated rows.
    result["rejectedCourseStartTimes"] = public_rejection_diagnostics(
        result.get("rejectedCourseStartTimes", []))
    return result
