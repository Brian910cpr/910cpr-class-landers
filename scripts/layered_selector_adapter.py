"""Read-only normalized selector inputs to the existing pure layered model.

Shadow adapter; never calls services, changes bookings or creates room records.
Room hours come from the owner's explicit policy; occupancy always wins.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from scripts.layered_scheduling_engine import MissingDirectionalTravel, instructor_course_eligible, run

ZONE = ZoneInfo("America/New_York")


def aware(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.replace(tzinfo=ZONE) if value.tzinfo is None else value.astimezone(ZONE)


def demand_start(row):
    """Canonical instructional identity is independent of physical occupancy."""
    try:
        if not row.get("strict_canonical_commitment"):
            return aware(row["start"]).astimezone(timezone.utc)
        raw = row["instruction_start"]
        value = datetime.fromisoformat(raw.replace("Z", "+00:00")) if isinstance(raw, str) else raw
        if value.utcoffset() is None:
            return None
        value = value.astimezone(timezone.utc)
        lower, upper = (aware(row[k]).astimezone(timezone.utc) for k in ("start", "end"))
        return value if lower <= value < upper else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


# Only the four existing classroom course IDs are eligible for this
# strict-replay duration fallback. Course rules are merged with the local
# catalog by contextual_course; this is not availability or route authority.
ADVANCED_FULL_RULE_FAMILIES = {
    "241108": "ACLS", "209818": "ACLS", "209805": "PALS", "251496": "PALS",
}


def advanced_full_rule_profile(course):
    """Read the explicit full reservation interval, not the BLS default.

    A larger minimum than instructional duration has no proven setup/cleanup
    split here; require an explicit profile for that case. Independent calendar,
    resource and travel buffers remain mandatory in the engine.
    """
    cid = str(course.get("course_id") or "")
    family = ADVANCED_FULL_RULE_FAMILIES.get(cid)
    duration = course.get("duration_minutes")
    minimum = course.get("minimum_reservation_block_minutes")
    if (not family or course.get("course_family") != family
            or course.get("blended_classroom_skills") != "classroom"
            or course.get("delivery_type") != "IP"
            or type(duration) is not int or duration < 240
            or type(minimum) is not int or minimum != duration
            or course.get("requires_contiguous_block") is not True
            or course.get("overlapping_allowed") is not False
            or type(course.get("maximum_parallel_sessions")) is not int
            or course["maximum_parallel_sessions"] != 1):
        return None
    return dict(instruction_minutes=duration, cleanup_minutes=0,
                evidence="explicit course_consumption_rules classroom reservation interval")


def build_shadow(windows, occupancy, courses, policy, resources, now,
                 window_interval, qualified, lead_minutes=1440, travel_minutes=None, commitment_coverage=None,
                 shared_room_edges=False, *, verified_demand_only=False, repeat_occupancy=()):
    """All room assignments are explicit or conservatively use the primary room.

    The selector's existing freshness/roster/booking guards remain separate.
    ``qualified(window, course)`` uses actual identity/certification inputs.
    Unknown or venue-only occupancy reserves the primary room; Room C is never
    offered as an automatic workaround. No room overlap permission is inferred.
    """
    if policy.get("room_hours") != "24/7" or policy.get("simultaneous_classes_per_room") != 1:
        raise ValueError("explicit 24/7 single-class room policy required")
    known = {r["resource_name"] for location in resources.get("locations", [])
             for r in location.get("internal_resources", [])}
    venue_aliases = {str(value).casefold().strip() for row in resources.get("locations", [])
                     for value in [row.get("canonical_public_location"), *row.get("aliases", [])] if value}
    primary = policy["primary_resource"]
    if primary not in known:
        raise ValueError("primary room not in authoritative location map")
    manual = set(policy.get("manual_overlap_resources", []))
    if policy.get("automatic_relocation") is not False:
        raise ValueError("automatic room relocation is not authorized")
    fixture = dict(name="production-layered-shadow", now=aware(now).isoformat(),
                   courses={}, sources=[], capabilities={}, room_availability=[],
                   instructor_availability=[], commitment_coverage=[], policy={
        "cleanup_minutes": 0, "lead_minutes": lead_minutes,
        "slot_minutes": policy["slot_minutes"], "business_timezone": "America/New_York",
        "edge_grid_policy": policy["edge_grid_policy"], "location_capacity_one": True,
        "require_commitment_coverage": True,
        "paid_full_positions_per_family_day": policy["full_family_paid_positions_per_day"],
        "full_class_consolidation_scope": policy.get("full_class_consolidation_scope", "family"),
        # Strict rehearsal only: owner full-course +/- 24h rule; skills exempt.
        "full_course_repeat_gap_minutes": 1440 if verified_demand_only else 0,
        "directional_travel_on_relevant_side": verified_demand_only,
        "require_verified_seated_projection": verified_demand_only,
        "travel_minutes": {}, "instructor_family_eligibility": {},
        "automatic_travel_buffers": policy.get("automatic_travel_buffers") is not False,
        "adr_lead_minutes": int(policy.get("adr_lead_minutes", 0)),
        "shared_room_edges": shared_room_edges,
        "reject_unknown_full_family_count": commitment_coverage is not None})
    for course in courses:
        cid = str(course["course_id"])
        skills = course.get("blended_classroom_skills") == "blended" or course.get("kind") == "skills"
        instruction = policy["skills_instruction_minutes" if skills else "full_instruction_minutes"]
        cleanup = policy["skills_cleanup_minutes" if skills else "full_cleanup_minutes"]
        family = str(course.get("course_family") or course.get("family") or "")
        semantic = str(course.get("subtype") or family).upper()
        clinical = next((f for f in ["ACLS", "PALS", "BLS"] if f in semantic.split()), family)
        advanced = (family.strip().upper() in {"ACLS", "PALS"} or clinical.upper() in {"ACLS", "PALS"})
        override = policy.get("course_duration_overrides", {}).get(cid)
        # Strict protected rehearsal can consume explicit authoritative course
        # rules. Do not change ordinary publication or enable advanced routes.
        rule_profile = (advanced_full_rule_profile(course)
                        if verified_demand_only and advanced and not skills else None)
        if override is None and rule_profile is not None:
            override = rule_profile
        valid_override = (isinstance(override, dict)
            and type(override.get("instruction_minutes")) is int and override["instruction_minutes"] > 0
            and type(override.get("cleanup_minutes")) is int and override["cleanup_minutes"] >= 0
            and isinstance(override.get("evidence"), str) and bool(override["evidence"].strip()))
        if (valid_override and verified_demand_only and advanced and not skills
                and cid in ADVANCED_FULL_RULE_FAMILIES):
            minimum = rule_profile["instruction_minutes"] if rule_profile else 240
            valid_override = (override["instruction_minutes"] >= minimum
                              and override["instruction_minutes"] + override["cleanup_minutes"] >= minimum)
        if valid_override:
            instruction, cleanup = override["instruction_minutes"], override["cleanup_minutes"]
        elif override is not None and not (verified_demand_only and advanced):
            raise ValueError('invalid evidenced course duration override: '+cid)
        # The generic BLS/skills duration is never authority for a new
        # advanced course in strict rehearsal. Retain its course identity for
        # recorded physical occupancy and repeat/Anchor calculations.
        prospective_authorized = not (verified_demand_only and advanced) or valid_override
        fixture["courses"][cid] = dict(family=family, eligibility_family=clinical,
            kind="skills" if skills else "full", duration_minutes=instruction+cleanup,
            instruction_minutes=instruction, cleanup_minutes=cleanup,
            source_course_id=cid,
            prospective_duration_authorized=prospective_authorized,
            duration_evidence=(override["evidence"] if valid_override else
                "owner45+15skills/120+30full; actual occupied intervals preserved"
                if prospective_authorized else "unverified advanced prospective duration; recorded intervals only"),
            provider=course.get("provider") or course.get("brand"), locations=[primary])
    origins = {}
    brian_names = set()
    if verified_demand_only:
        fixture['window_capabilities'] = {}
    for index, window in enumerate(windows):
        if str(window.get("location_name") or "").casefold().strip() not in venue_aliases:
            raise ValueError("instructor window has no known Shipyard venue assignment")
        start, end = map(aware, window_interval(window))
        instructor = window["instructor_name"]
        wid = str(window.get("source_availability_window") or index)
        if wid in origins:
            raise ValueError("duplicate availability source identity")
        origins[wid] = window
        fixture["room_availability"].append(dict(id="room-"+wid, location=primary,
            capacity=1, start=start.isoformat(), end=end.isoformat(),
            hours_evidence=policy["owner_room_hours_evidence"]))
        fixture["instructor_availability"].append(dict(id=wid, instructor=instructor,
            locations=[primary], start=start.isoformat(), end=end.isoformat()))
        if commitment_coverage is None:
            fixture["commitment_coverage"].append(dict(status="known_complete", instructor=instructor,
            location=primary, start=start.isoformat(), end=end.isoformat(),
            basis="selected declared instructor calendar interval; separate publication guards required"))
        eligible = {str(c["course_id"]) for c in courses if qualified(window, c)
                    and (str(c["course_id"]) != "509474" or str(window.get("person_id")) == policy["brian_person_id"])}
        fixture["capabilities"].setdefault(instructor, [])
        fixture["capabilities"][instructor] = sorted(set(fixture["capabilities"][instructor]) | eligible)
        if str(window.get("person_id")) == policy["brian_person_id"]:
            brian_names.add(instructor)
            fixture["policy"]["instructor_family_eligibility"][instructor] = dict(
                mode="all_except_families", excluded_families=policy["brian_excluded_families"],
                all_skills=True)
            # The owner's explicit family rule belongs to this identified window.
            if verified_demand_only:
                eligible = {cid for cid in fixture["courses"]
                            if instructor_course_eligible(fixture, instructor, cid, True)}
        if verified_demand_only:
            fixture["window_capabilities"][wid] = sorted(eligible)
    if commitment_coverage is not None:
        fixture["commitment_coverage"] = commitment_coverage
    source_keys = set()
    gravity_identities = {}
    # Local-only identity index. Do not infer provenance from engine kind.
    transition_origins = {}
    def identities(row):
        return {str(row[key]) for key in ("source_event_id", "external_class_id")
                if row.get(key) is not None and str(row[key]).strip()}
    def alias_closure(rows, seeds):
        # Identity aliases can span multiple mirror rows. Propagate restrictive
        # evidence across the complete connected component, independent of order.
        linked = {}
        for row in rows:
            ids = identities(row)
            for ident in ids:
                linked.setdefault(ident, set()).update(ids)
        found = set(seeds)
        pending = list(found)
        while pending:
            ident = pending.pop()
            for alias in linked.get(ident, ()):
                if alias not in found:
                    found.add(alias)
                    pending.append(alias)
        return found

    canonical_ids = set()
    restricted_ids = set()
    ordered_occupancy = list(enumerate(occupancy))
    if verified_demand_only:
        for row in occupancy:
            if row.get("strict_canonical_commitment"):
                canonical_ids.update(identities(row))
            if (str(row.get("visibility") or "").strip().casefold() in {"private", "unlisted", "internal"}
                    or row.get("public_direct_booking") is False):
                restricted_ids.update(identities(row))
        canonical_ids = alias_closure(occupancy, canonical_ids)
        restricted_ids = alias_closure(occupancy, restricted_ids)
        # Canonical identity wins over a public-looking exact-geometry mirror.
        # Among noncanonical sources, independently attested demand must precede
        # generic geometry-only blockers. A public-looking alias never bypasses
        # the transitive restriction guard below.
        def source_order(pair):
            row = pair[1]
            if row.get("strict_canonical_commitment"):
                return 0
            count = row.get("active_registration_count")
            attested = (not identities(row).intersection(canonical_ids)
                and row.get("kind", "planted") in {"paid", "seated", "planted"}
                and (row.get("operational_has_active_seat") is True
                     or (row.get("count_available") is True and type(count) is int and count > 0)))
            if attested:
                return 1 if (str(row.get("visibility") or "").strip().casefold() == "public"
                             and row.get("public_direct_booking") is True) else 2
            return 3
        ordered_occupancy.sort(key=source_order)
    for index, busy in ordered_occupancy:
        if not busy.get("start") or not busy.get("end"):
            raise ValueError("unresolved occupied interval")
        start, end = aware(busy["start"]), aware(busy["end"])
        if verified_demand_only:
            # Compare and deduplicate actual instants, not repeated local clock labels.
            start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        if end <= start:
            raise ValueError("unresolved zero-duration occupancy")
        # Office is the venue/container label, not permission for a second room.
        room = busy.get("resource") if busy.get("resource") in known and busy.get("resource") != "Shipyard Office" else primary
        same_venue = bool(busy.get("location_resolution") == "location_resource_map" or room != primary)
        location = room if same_venue else str(busy.get("location") or "unknown-offsite")
        if busy.get("availability_location_mode") == "instructor_time_only":
            location = "instructor-only:" + str(busy.get("instructor") or "unassigned")
        instructor = busy.get("instructor") or "unassigned"
        if len(brian_names) == 1 and instructor.casefold().strip() in {"brian", "brian ennis"}:
            instructor = next(iter(brian_names))
        # Preserve real physical occupancy; source-provided travel buffers are
        # separate commitments and cannot move the paid block's actual edges.
        key = (instructor, location, start, end)
        if not verified_demand_only:
            if key in source_keys and not busy.get("strict_canonical_commitment"):
                continue
            source_keys.add(key)
        cid = str(busy.get("course_id") or "")
        kind = busy.get("kind") or ("commitment" if "blocked" in str(busy.get("source_file")) else "planted")
        count = busy.get("active_registration_count")
        if verified_demand_only:
            if busy.get("strict_canonical_commitment"):
                verified = busy.get("gravity_disposition") == "candidate" and demand_start(busy) is not None
            else:
                verified = not identities(busy).intersection(canonical_ids) and (
                    busy.get("operational_has_active_seat") is True or
                    (busy.get("count_available") is True and type(count) is int and count > 0))
            if kind in {"paid", "seated", "planted"}:
                # A hard interval is not necessarily a settled class. Only
                # attested demand may enter the engine's bookend/day gravity.
                kind = "paid" if verified else "commitment"
        elif ((str(busy.get("visibility") or "").strip().casefold() in {"private", "internal", "unlisted"}
               or busy.get("public_direct_booking") is False)
              and kind in {"paid", "seated", "planted"}):
            # Preserve the legacy shadow privacy guard during integration. Strict
            # verified demand above retains operational gravity independently.
            kind = "commitment"
            cid = ""
        elif isinstance(count, int) and count > 0 and kind == "planted":
            kind = "paid"
        if verified_demand_only:
            # Geometry proves a physical block, not the identity of demand.
            # Retain distinct verified commitments; deduplicate only a known
            # identity alias at the same geometry. Do not sum mirrored counts.
            has_gravity = kind in {"paid", "seated"}
            ids = identities(busy) if has_gravity else set()
            prior_ids = gravity_identities.get(key, set())
            recover_gravity = has_gravity and (
                not ids or not ids.intersection(prior_ids))
            # A distinct hard source can carry safety effects beyond its
            # physical interval. Never erase those effects on geometry alone.
            retains_hard_effect = (
                kind in {"commitment", "hold", "uncertain"}
                and (busy.get("instructor_unassigned")
                     or busy.get("resource_uncertain")
                     or "adr" in str(busy.get("course_title") or "").casefold()))
            if (key in source_keys and not busy.get("strict_canonical_commitment")
                    and not recover_gravity and not retains_hard_effect):
                continue
            source_keys.add(key)
            if has_gravity:
                gravity_identities.setdefault(key, set()).update(
                    alias_closure(occupancy, ids))
        fixture["sources"].append(dict(id=str(busy.get("source_event_id") or "occupied-"+str(index)),
            instructor=instructor, location=location, start=start.isoformat(), end=end.isoformat(),
            course=cid if cid in fixture["courses"] else None, kind=kind, headcount=count,
            evidence=busy.get("source_file"),
            resource_uncertain=busy.get("resource_uncertain", False),
            uncertainty_reason=busy.get("uncertainty_reason"),
            adr_shift="adr" in str(busy.get("course_title") or "").casefold()))
        origin = fixture["sources"][-1]
        if verified_demand_only and kind in {"paid", "seated"}:
            origin["instruction_start"] = demand_start(busy).isoformat()
        if verified_demand_only:
            # An operational Anchor is not necessarily a seated booking choice.
            # This is diagnostic eligibility only; publication separately proves the route.
            origin["seated_projection_eligible"] = bool(
                verified and kind in {"paid", "seated"} and cid in fixture["courses"]
                and str(busy.get("visibility") or "").strip().casefold() == "public"
                and busy.get("public_direct_booking") is True
                and not identities(busy).intersection(restricted_ids)
                and busy.get("instructor") and not busy.get("instructor_unassigned")
                and not busy.get("normalization_issue"))
        if verified_demand_only and busy.get("strict_canonical_commitment"):
            # In-memory provenance for the copied unassigned blocker; never a public offer.
            origin["canonical_source_id"] = origin["id"]
        if verified_demand_only:
            provenance = ("canonical_anchor" if busy.get("gravity_disposition") == "candidate"
                          else "canonical_hard_only") if busy.get("strict_canonical_commitment") else "noncanonical"
            geometry = ("explicit_instructor_time_only" if busy.get("availability_location_mode") == "instructor_time_only"
                        else "mapped_venue" if same_venue else "physical_label_unresolved" if busy.get("location")
                        else "physical_location_missing")
            transition_origins[origin["id"]] = (provenance, geometry, "original")
        if busy.get("instructor_unassigned"):
            for name in fixture["capabilities"]:
                copy = dict(origin, id="unassigned-"+str(index)+"-"+name, instructor=name, kind="hold")
                fixture["sources"].append(copy)
                if verified_demand_only:
                    transition_origins[copy["id"]] = (provenance, geometry, "unassigned_copy")
    # Separate confirmed full-course starts from physical intervals. Cache
    # lookaround must not create extra routes, room blockers or Anchor edges.
    if verified_demand_only:
        repeat_canonical_ids = set(canonical_ids)
        for row in repeat_occupancy:
            if row.get("strict_canonical_commitment"):
                repeat_canonical_ids.update(identities(row))
        repeat_canonical_ids = alias_closure(
            [*occupancy, *repeat_occupancy], repeat_canonical_ids)
        repeat_demand = []
        for row in repeat_occupancy:
            cid = str(row.get("course_id") or "")
            if (fixture["courses"].get(cid, {}).get("kind") != "full"
                    or row.get("instructor_unassigned") or not row.get("instructor")
                    or row.get("normalization_issue")):
                continue
            kind = row.get("kind") or ("commitment" if "blocked" in str(row.get("source_file")) else "planted")
            count = row.get("active_registration_count")
            verified = (row.get("gravity_disposition") == "candidate"
                        if row.get("strict_canonical_commitment") else
                        not identities(row).intersection(repeat_canonical_ids) and
                        (row.get("operational_has_active_seat") is True or
                         (row.get("count_available") is True and type(count) is int and count > 0)))
            if not verified or kind not in {"paid", "seated", "planted"}:
                continue
            try:
                start, end = aware(row["start"]), aware(row["end"])
                instruction = demand_start(row)
                if end.timestamp() <= start.timestamp() or instruction is None:
                    continue
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            instructor = str(row["instructor"]).strip().casefold()
            for name in fixture["capabilities"]:
                if (instructor == name.strip().casefold() or
                        (name in brian_names and instructor in {"brian", "brian ennis"})):
                    repeat_demand.append(dict(instructor=name, course=cid, start=instruction.isoformat()))
        fixture["repeat_demand"] = repeat_demand
    locations = ({s["location"] for s in fixture["sources"]} | {primary}
                 if fixture["policy"]["automatic_travel_buffers"] else set())
    for left in locations:
        for right in locations:
            if left == right:
                continue
            if left != primary and right != primary:
                continue  # No offered instructor interval at offsite resources.
            if left.startswith("instructor-only:") or right.startswith("instructor-only:"):
                gap = 0  # Calendar explicitly blocks instructor time, not a physical trip.
            elif left in known and right in known:
                gap = 0
            else:
                gap = (travel_minutes or {}).get(left+"->"+right)
                if gap is None:
                    if verified_demand_only:
                        continue  # The engine requires only geometrically relevant directions.
                    raise ValueError("missing directional travel rule: "+left+"->"+right)
            fixture["policy"]["travel_minutes"][left+"->"+right] = gap
    try:
        report = run(fixture)
    except MissingDirectionalTravel as error:
        if verified_demand_only:
            error.origin_categories = tuple(sorted({
                transition_origins.get(ident, ("unresolved_origin", "unresolved_geometry", "unresolved_copy"))
                for ident in error.source_ids
            }))
        raise
    report["adapter_mode"] = "shadow"
    report["room_hours_policy"] = policy["owner_room_hours_evidence"]
    report["manual_overlap_resources"] = sorted(manual)
    return report
