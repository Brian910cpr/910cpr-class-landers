"""Read-only normalized selector inputs to the existing pure layered model.

Shadow adapter; never calls services, changes bookings or creates room records.
Room hours come from the owner's explicit policy; occupancy always wins.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from scripts.layered_scheduling_engine import run

ZONE = ZoneInfo("America/New_York")


def aware(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.replace(tzinfo=ZONE) if value.tzinfo is None else value.astimezone(ZONE)


def explicit_registration_denial(source):
    """A known negative status can deny joining, never grant admission."""
    return str(source.get("registration_status") or "").strip().lower() in {
        "closed", "full", "unverified", "cancelled", "canceled", "deleted",
    }


def confirmed_empty_canonical(source):
    """Explicit canonical zero cannot create gravity; retain the hard interval."""
    return (source.get("explicit_canonical_provenance",
                       source.get("source_file") == "canonical_class_sessions") is True
            and source.get("source_file") == "canonical_class_sessions"
            and source.get("count_available") is True
            and type(source.get("active_registration_count")) is int
            and source["active_registration_count"] == 0)


def verified_canonical_demand(source):
    """Positive canonical demand is independent of public joinability.

    A normalized explicit-false provenance flag takes precedence over a
    legacy default source_file. Raw, explicitly sourced DTOs are also valid.
    """
    provenance = source.get("explicit_canonical_provenance",
                            source.get("source_file") == "canonical_class_sessions")
    count = source.get("active_registration_count")
    return bool(provenance is True
                and source.get("canonical_demand_conflict") is not True
                and source.get("source_file") == "canonical_class_sessions"
                and str(source.get("source_event_id") or "").strip()
                and str(source.get("instructor") or "").strip()
                and not source.get("instructor_unassigned")
                and not source.get("normalization_issue")
                and ((source.get("count_available") is True and type(count) is int and count > 0)
                     or (source.get("count_available") is not True
                         and source.get("native_occupied_lower_bound") is True
                         and count is None)))


def build_shadow(windows, occupancy, courses, policy, resources, now,
                 window_interval, qualified, lead_minutes=1440, travel_minutes=None, commitment_coverage=None,
                 shared_room_edges=False):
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
        override = policy.get("course_duration_overrides", {}).get(cid)
        if override is not None:
            instruction, cleanup = override['instruction_minutes'], override['cleanup_minutes']
            if (type(instruction) is not int or instruction <= 0 or
                    type(cleanup) is not int or cleanup < 0 or not override.get('evidence')):
                raise ValueError('invalid evidenced course duration override: '+cid)
        family = str(course.get("course_family") or course.get("family") or "")
        semantic = str(course.get("subtype") or family).upper()
        clinical = next((f for f in ["ACLS", "PALS", "BLS"] if f in semantic.split()), family)
        fixture["courses"][cid] = dict(family=family, eligibility_family=clinical,
            kind="skills" if skills else "full", duration_minutes=instruction+cleanup,
            instruction_minutes=instruction, cleanup_minutes=cleanup,
            source_course_id=cid,
            duration_evidence=override['evidence'] if override else "owner45+15skills/120+30full; actual occupied intervals preserved",
            provider=course.get("provider") or course.get("brand"), locations=[primary])
    origins = {}
    brian_names = set()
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
    if commitment_coverage is not None:
        fixture["commitment_coverage"] = commitment_coverage
    source_keys = {}
    source_ids_at_geometry = {}
    for index, busy in enumerate(occupancy):
        if not busy.get("start") or not busy.get("end"):
            raise ValueError("unresolved occupied interval")
        start, end = aware(busy["start"]), aware(busy["end"])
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
        # Coincident intervals are not proof of identical canonical commitments.
        # Keep distinct verified IDs for operational lineage; retain the existing
        # geometry collapse for unverified/legacy mirrors and exact duplicates.
        identity = str(busy.get("source_event_id") or "").strip()
        verified = verified_canonical_demand(busy)
        seen_ids = source_ids_at_geometry.setdefault(key, set())
        if key in source_keys and (not verified or identity in seen_ids):
            continue
        # A prior unverified row with the exact same ID is not safe to duplicate
        # into the engine. Canonical/verified precedence is supplied by calculate.
        if identity and identity in seen_ids:
            continue
        if identity:
            seen_ids.add(identity)
        source_keys[key] = True
        cid = str(busy.get("course_id") or "")
        kind = busy.get("kind") or ("commitment" if "blocked" in str(busy.get("source_file")) else "planted")
        count = busy.get("active_registration_count")
        restricted = (str(busy.get("visibility") or "").strip().lower()
                      in {"private", "internal", "unlisted"}
                      or busy.get("public_direct_booking") is False
                      or explicit_registration_denial(busy))
        if busy.get("canonical_demand_conflict") is True:
            # Contradictory canonical evidence is a hard interval, not demand.
            kind, cid = "commitment", ""
        elif confirmed_empty_canonical(busy) and kind in {"paid", "seated", "planted", "commitment"}:
            # Zero is not an anchor, even if a stale source labels it paid.
            # Do not remove the physical reservation or its transition buffers.
            kind, cid = "commitment", ""
        elif restricted and kind in {"paid", "seated", "planted", "commitment"}:
            # A restricted commitment can have real demand without being joinable.
            # Require explicit canonical provenance, identity and assigned instructor.
            verified = verified_canonical_demand(busy)
            kind = "paid" if verified else "commitment"
            if not verified:
                cid = ""
        elif isinstance(count, int) and count > 0 and kind == "planted":
            kind = "paid"
        capacity = busy.get("max_students")
        if not (verified_canonical_demand(busy) and busy.get("count_available") is True
                and type(capacity) is int and capacity > 0):
            capacity = None
        fixture["sources"].append(dict(id=str(busy.get("source_event_id") or "occupied-"+str(index)),
            instructor=instructor, location=location, start=start.isoformat(), end=end.isoformat(),
            course=cid if cid in fixture["courses"] else None, kind=kind, headcount=count,
            capacity=capacity,
            evidence=busy.get("source_file"),
            seated_projection_eligible=not restricted,
            resource_uncertain=busy.get("resource_uncertain", False),
            uncertainty_reason=busy.get("uncertainty_reason"),
            adr_shift="adr" in str(busy.get("course_title") or "").casefold()))
        if busy.get("instructor_unassigned"):
            for name in fixture["capabilities"]:
                fixture["sources"].append(dict(fixture["sources"][-1],
                    id="unassigned-"+str(index)+"-"+name, instructor=name, kind="hold"))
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
                    raise ValueError("missing directional travel rule: "+left+"->"+right)
            fixture["policy"]["travel_minutes"][left+"->"+right] = gap
    report = run(fixture)
    report["adapter_mode"] = "shadow"
    report["room_hours_policy"] = policy["owner_room_hours_evidence"]
    report["manual_overlap_resources"] = sorted(manual)
    return report

