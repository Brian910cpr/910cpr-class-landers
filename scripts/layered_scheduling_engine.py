"""Pure layered scheduling engine promoted from the validated local laboratory.

No credentials or network I/O. Production adapters must supply authoritative facts.
"""
from datetime import datetime, timedelta, timezone, time
from zoneinfo import ZoneInfo
from collections import Counter
import argparse
import json
from pathlib import Path


def stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("timestamps must include an offset")
    return result.astimezone(timezone.utc)


def minutes(value):
    return timedelta(minutes=value)


def interval_conflict(start, end, busy_start, busy_end, before_minutes=0, after_minutes=0):
    """Shared half-open collision/transition calculation; touching is permitted."""
    return not (end + minutes(before_minutes) <= busy_start
                or start >= busy_end + minutes(after_minutes))


def intersect_resource_layers(fixture):
    """Intersect explicit room and instructor intervals; retain source identities."""
    rooms, instructors = fixture.get('room_availability'), fixture.get('instructor_availability')
    if rooms is None and instructors is None:
        return fixture, []
    if rooms is None or instructors is None:
        raise ValueError('both room and instructor availability layers are required')
    windows = []
    for room in rooms:
        if room.get('capacity') != 1:
            raise ValueError('layered lab requires an explicit single-room resource; parallel capacity is unresolved')
        rs, re = stamp(room['start']), stamp(room['end'])
        if re <= rs: raise ValueError('invalid room availability')
        for instructor in instructors:
            ins, ine = stamp(instructor['start']), stamp(instructor['end'])
            if ine <= ins: raise ValueError('invalid instructor availability')
            if room['location'] not in instructor.get('locations', []): continue
            start, end = max(rs, ins), min(re, ine)
            if start < end:
                windows.append(dict(id='window-'+str(len(windows)+1), instructor=instructor['instructor'],
                    location=room['location'], start=start.isoformat(), end=end.isoformat(),
                    room_source_id=room['id'], instructor_source_id=instructor['id']))
    if not windows: raise ValueError('no room/instructor intersections; no offers')
    return {**fixture, 'availability': windows}, windows


def instructor_course_eligible(fixture, instructor, course, layered=False):
    """Owner family eligibility is separate from provider IDs and booked facts."""
    rules = fixture.get('policy', {}).get('instructor_family_eligibility', {}) if layered else {}
    name = ' '.join(instructor.casefold().split())
    rule = next((value for key, value in rules.items() if ' '.join(key.casefold().split()) == name), None)
    if rule is not None:
        if rule.get('mode') != 'all_except_families':
            raise ValueError('unsupported instructor family eligibility mode')
        meta = fixture['courses'][course]
        family = str(meta.get('eligibility_family') or meta.get('family') or '').strip().upper()
        excluded = {str(value).strip().upper() for value in rule['excluded_families']}
        return (rule.get('all_skills') is True and meta.get('kind') == 'skills') or (bool(family) and family not in excluded)
    return course in fixture['capabilities'].get(instructor, [])


class MissingDirectionalTravel(ValueError):
    """Internal failure witness; ordinary exception message remains unchanged."""
    def __init__(self, a, b, phase, source, side):
        super().__init__("missing directional travel assumption: " + a + "->" + b)
        self.phase = phase
        self.side = side
        self.source_ids = tuple(source.get("source_ids", (source.get("id"),)))
        self.source_kind = source.get("kind", "bookend")
        self.instructor = source.get("instructor")
        self.from_location = a
        self.to_location = b


def run(fixture):
    fixture, layered_windows = intersect_resource_layers(fixture)
    courses = fixture["courses"]
    for key, meta in courses.items():
        if meta["duration_minutes"] <= 0:
            raise ValueError("invalid course duration: " + key)
    policy = fixture.get("policy", {})
    cleanup = policy.get("cleanup_minutes", 0)
    use_travel = policy.get("automatic_travel_buffers") is not False
    travel = policy.get("travel_minutes", {}) if use_travel else {}
    adr_lead = 0 if use_travel else int(policy.get("adr_lead_minutes", 0))
    if adr_lead < 0:
        raise ValueError("ADR lead must not be negative")
    if cleanup < 0 or any(value < 0 for value in travel.values()):
        raise ValueError("cleanup and travel must be nonnegative")
    def transition(a, b, phase, source, side):
        if a == b or not use_travel:
            return cleanup
        key = a + "->" + b
        if key not in travel:
            raise MissingDirectionalTravel(a, b, phase, source, side)
        return cleanup + travel[key]

    # Durable facts are explicit inputs, never removed merely because a refresh omits them.
    # Phase A does not implement a database or synchronizer. Revocation must be explicit.
    revoked = set(fixture.get('revoked_source_ids', []))
    durable = {s['id']: s for s in fixture.get('durable_sources', [])}
    if len(durable) != len(fixture.get('durable_sources', [])):
        raise ValueError('duplicate durable source id')
    if not revoked <= set(durable):
        raise ValueError('revocation has no durable source')
    sources = {key: value for key, value in durable.items() if key not in revoked}
    incoming_ids = set()
    for source in fixture.get('sources', []):
        if source['id'] in incoming_ids:
            raise ValueError('duplicate source id: ' + source['id'])
        incoming_ids.add(source['id'])
        if source['id'] in revoked:
            raise ValueError('revoked source still present: ' + source['id'])
        if source['id'] in sources and source != sources[source['id']]:
            raise ValueError('conflicting durable source: ' + source['id'])
        sources[source['id']] = source
    if policy.get('require_commitment_coverage'):
        for index, window in enumerate(fixture['availability']):
            ws, we = stamp(window['start']), stamp(window['end'])
            complete = any(row.get('status') == 'known_complete'
                           and row.get('instructor') == window['instructor']
                           and row.get('location') == window['location']
                           and stamp(row['start']) <= ws and we <= stamp(row['end'])
                           for row in fixture.get('commitment_coverage', []))
            if not complete:
                ident = 'uncertain-coverage-window-' + str(index)
                if ident in sources:
                    raise ValueError('reserved coverage source id')
                sources[ident] = {'id': ident, 'kind': 'uncertain', 'start': window['start'],
                                  'end': window['end'], 'instructor': window['instructor'],
                                  'location': window['location'],
                                  'uncertainty_reason': 'commitment_coverage_not_established'}
    occupied, ignored = [], []
    for source in sources.values():
        if source.get("kind") not in {"paid", "seated", "planted", "hold", "commitment", "uncertain"}:
            ignored.append({"source_id": source["id"], "reason": "not_explicit_work_commitment"})
            continue
        start, end = stamp(source["start"]), stamp(source.get("end", source["start"]))
        raw_end = end
        duration_source = "source_interval"
        if end <= start:
            duration = source.get("duration_minutes") or courses.get(source.get("course"), {}).get("duration_minutes")
            if not duration or duration <= 0:
                raise ValueError("unresolved occupancy duration: " + source["id"])
            end = start + minutes(duration)
            duration_source = "source_metadata" if source.get("duration_minutes") else "course_metadata"
        if source.get('adr_shift'):
            start -= minutes(adr_lead)
            zone = ZoneInfo(source.get('timezone', 'America/New_York'))
            local_end = end.astimezone(zone)
            if stamp(source["start"]).astimezone(zone).date() != local_end.date():
                end = max(end, datetime.combine(local_end.date(), time(9), zone))
                duration_source = 'ADR_approved_holdover_until_09:00'
        occupied.append({**source, "start": start, "end": end, "raw_end": raw_end,
                         "headcount": source.get("headcount"), "duration_source": duration_source})
    occupied.sort(key=lambda x: (x["instructor"], x["start"], x["id"]))
    blocks, merge_decisions = [], []
    for item in occupied:
        if item["kind"] not in {"paid", "seated", "planted"}:
            continue
        previous = blocks[-1] if blocks else None
        merge = (previous and previous["instructor"] == item["instructor"]
                 and previous["end_location"] == item["location"]
                 and item["start"] <= previous["end"] + minutes(cleanup))
        if merge:
            interruptions = [busy["id"] for busy in occupied
                             if busy["instructor"] == item["instructor"]
                             and busy["id"] not in previous["source_ids"] + [item["id"]]
                             and (busy["kind"] in {"hold", "commitment"}
                                  or busy["location"] != item["location"])
                             and busy["start"] < item["start"] and busy["end"] > previous["end"]]
            if interruptions:
                merge = False
                merge_decisions.append({"previous_block": previous["id"], "next_source": item["id"],
                                        "merged": False, "reason": "intervening_commitment", "source_ids": interruptions})
            else:
                merge_decisions.append({"previous_block": previous["id"], "next_source": item["id"],
                                        "merged": True, "reason": "same_location_within_cleanup"})
        if merge:
            previous["source_ids"].append(item["id"])
            if item["end"] > previous["end"]:
                previous["end"], previous["end_location"] = item["end"], item["location"]
        else:
            blocks.append({"id": "block-" + item["id"], "instructor": item["instructor"],
                           "start": item["start"], "end": item["end"],
                           "start_location": item["location"], "end_location": item["location"],
                           "source_ids": [item["id"]]})
    def affects(busy, instructor, location):
        return (busy['instructor'] == instructor
                or (policy.get('location_capacity_one', False) and busy['location'] == location
                    and (busy.get('kind') != 'uncertain' or busy.get('resource_uncertain', False))))

    def buffers(busy, instructor, location, phase):
        if busy['instructor'] != instructor:
            return cleanup, cleanup  # Shared room; another instructor's commute is not ours.
        return (transition(location, busy['location'], phase, busy, 'before'),
                transition(busy['location'], location, phase, busy, 'after'))

    directional = policy.get('directional_travel_on_relevant_side', False)

    def relevant_buffers(busy, instructor, location, start, end, phase):
        if not directional or busy['instructor'] != instructor:
            return buffers(busy, instructor, location, phase)
        # An occupied interval's side outside the window cannot expose any
        # free time inside it. Do not require a route on that side.
        before = transition(location, busy['location'], phase, busy, 'before') if start < busy['start'] else 0
        after = transition(busy['location'], location, phase, busy, 'after') if busy['end'] < end else 0
        return before, after

    # Calculate resource free time first, independently of course selection or gravity.
    resource_availability = []
    for window in fixture['availability']:
        ws, we = stamp(window['start']), stamp(window['end'])
        if we <= ws:
            raise ValueError('availability must be a positive interval')
        intervals, blockers = [(ws, we)], []
        for busy in occupied:
            if not affects(busy, window['instructor'], window['location']):
                continue
            before, after = relevant_buffers(busy, window['instructor'], window['location'], ws, we, 'resource_free')
            left, right = busy['start'] - minutes(before), busy['end'] + minutes(after)
            if left < we and right > ws:
                blockers.append({'source_id': busy['id'], 'start': left, 'end': right,
                                 'kind': busy['kind'], 'reason': busy.get('uncertainty_reason', 'occupied_with_transition')})
            revised = []
            for a, b in intervals:
                if right <= a or left >= b:
                    revised.append((a, b))
                else:
                    if a < left: revised.append((a, left))
                    if right < b: revised.append((right, b))
            intervals = revised
        resource_availability.append({'instructor': window['instructor'], 'location': window['location'],
                                      'start': ws, 'end': we, 'free': intervals, 'blockers': blockers})

    grid = policy.get('slot_minutes')
    if grid is not None and (not isinstance(grid, int) or grid <= 0 or 60 % grid):
        raise ValueError('invalid slot grid')
    candidates, edges, free_intervals = [], [], []
    window_generation_reasons = Counter()
    withheld_duration_courses = sorted(key for key, meta in courses.items()
                                      if meta.get("prospective_duration_authorized") is False)
    def candidate(course, start, instructor, location, origin):
        candidates.append({"id": "candidate-" + str(len(candidates) + 1), "course": course,
                           "family": courses[course]["family"], "start": start,
                           "provider": courses[course].get("provider"),
                           "source_course_id": courses[course].get("source_course_id"),
                           "duration_minutes": courses[course]["duration_minutes"],
                           "instruction_end": start + minutes(courses[course].get("instruction_minutes", courses[course]["duration_minutes"])),
                           "cleanup_end": start + minutes(courses[course]["duration_minutes"]),
                           "duration_evidence": courses[course].get("duration_evidence", "configurable_fixture_assumption"),
                           "end": start + minutes(courses[course]["duration_minutes"]),
                           "instructor": instructor, "location": location,
                           "edge_ids": [origin["edge_id"]] if "edge_id" in origin else [], **origin})
    for index, window in enumerate(fixture["availability"]):
        ws, we = stamp(window["start"]), stamp(window["end"])
        if we <= ws:
            raise ValueError("availability must be a positive interval")
        instructor, location = window["instructor"], window["location"]
        # Layer intersections normalize instants to UTC; cohort dates must use
        # the configured business calendar rather than the normalized offset.
        local_zone = (ZoneInfo(policy["business_timezone"]) if policy.get("business_timezone")
                      else datetime.fromisoformat(window["start"].replace("Z", "+00:00")).tzinfo)
        first_day = ws.astimezone(local_zone).date()
        last_day = (we - timedelta(microseconds=1)).astimezone(local_zone).date()
        # Physical blocks can cross midnight or combine adjacent occupied
        # sessions. In the verified path, gravity belongs to instructional
        # starts, not setup/cleanup dates or the span of a merged block.
        strict_gravity = bool(layered_windows and (
            policy.get('canonical_instruction_gravity') or
            policy.get('require_verified_seated_projection')))
        window_days = [first_day + timedelta(days=n)
                       for n in range((last_day - first_day).days + 1)]
        def block_days(block):
            if strict_gravity:
                return {stamp(sources[source_id]["instruction_start"]).astimezone(local_zone).date()
                        for source_id in block["source_ids"]
                        if sources[source_id].get("instruction_start")}
            return {day for day in window_days
                    if block["start"].astimezone(local_zone).date() <= day
                    <= (block["end"] - timedelta(microseconds=1)).astimezone(local_zone).date()}
        days_by_block = {block["id"]: block_days(block) for block in blocks}
        relevant = [b for b in blocks if (b["instructor"] == instructor or (policy.get("shared_room_edges")
                        and b["start_location"] == location and b["end_location"] == location
                        and b["start"] <= we and b["end"] >= ws))
                    and days_by_block[b["id"]].intersection(window_days)
                    and (strict_gravity or not layered_windows or policy.get('shared_room_edges')
                         or (b['start'] < we and b['end'] > ws))]
        # Scope starts without clipping physical occupancy or requiring a
        # course to finish before midnight. A clear day retains its grid.
        scoped_days = bool(layered_windows and relevant and (strict_gravity or first_day != last_day))
        gravity_days = {day for block in relevant for day in days_by_block[block["id"]]
                        if day in window_days}
        if relevant:
            # Record the generation decision separately from rejected starts.
            # A physically free interval on an anchored instructor's day does
            # not enter the ordinary free-grid scan; no fictitious candidates.
            if (any(b['instructor'] == instructor for b in relevant)
                    and resource_availability[index]['free']):
                window_generation_reasons['anchored_day_requires_attached_offer'] += 1
            for block in relevant:
                for side in ("left", "right"):
                    edge = {"id": block["id"] + "-" + side, "block_id": block["id"],
                            "side": side, "time": block["start" if side == "left" else "end"],
                            "source_ids": block["source_ids"]}
                    if edge not in edges:
                        edges.append(edge)
                    for course, meta in courses.items():
                        if meta.get("prospective_duration_authorized") is False:
                            window_generation_reasons["prospective_duration_unverified"] += 1
                            continue
                        boundary_location = block["start_location" if side == "left" else "end_location"]
                        if directional:
                            # Nonnegative travel cannot rescue these impossible
                            # edges. Avoid requiring a route for them.
                            if side == "left" and edge["time"] - minutes(meta["duration_minutes"]) < ws:
                                continue
                            if side == "right" and edge["time"] + minutes(meta["duration_minutes"]) > we:
                                continue
                        gap = (cleanup if directional and block["instructor"] != instructor
                               else transition(location, boundary_location, "bookend", block, side) if side == "left"
                               else transition(boundary_location, location, "bookend", block, side))
                        start = edge["time"] - minutes(gap + meta["duration_minutes"]) if side == "left" else edge["time"] + minutes(gap)
                        if directional and not (ws <= start and start + minutes(meta["duration_minutes"]) <= we):
                            continue
                        if scoped_days and start.astimezone(local_zone).date() not in (
                                days_by_block[block["id"]] if strict_gravity else gravity_days):
                            continue
                        candidate(course, start, instructor, location,
                                  {"mode": "barnacle", "edge_id": edge["id"], "source_ids": edge["source_ids"]})
        if not relevant or scoped_days:
            intervals = resource_availability[index]['free']
            for a, b in intervals:
                # Explicit V2 grid governs clear qualified windows; retain legacy lab cadence.
                step = grid if layered_windows and grid is not None else (
                    60 if b - a >= minutes(policy.get("wide_threshold_minutes", 180)) else 30)
                if scoped_days:
                    start_spans = []
                    for day in window_days:
                        if day in gravity_days:
                            continue
                        day_start = datetime.combine(day, time.min, local_zone).astimezone(timezone.utc)
                        next_day = datetime.combine(day + timedelta(days=1), time.min, local_zone).astimezone(timezone.utc)
                        left, right = max(a, day_start), min(b, next_day)
                        if left < right:
                            start_spans.append((left, right))
                else:
                    start_spans = [(a, b)]
                for left, right in start_spans:
                    interval = {"start": left, "end": b, "step_minutes": step,
                                "instructor": instructor, "location": location}
                    if scoped_days:
                        interval["start_before"] = right
                    free_intervals.append(interval)
                    for course, meta in courses.items():
                        if meta.get("prospective_duration_authorized") is False:
                            window_generation_reasons["prospective_duration_unverified"] += 1
                            continue
                        course_step = meta.get('display_step_minutes', step) if layered_windows else step
                        if course_step <= 0: raise ValueError('invalid course display step')
                        start = left
                        if grid:
                            remainder = start.timestamp() % (grid * 60)
                            if remainder: start += timedelta(seconds=grid * 60 - remainder)
                        while start < right and start + minutes(meta["duration_minutes"]) <= b:
                            candidate(course, start, instructor, location, {"mode": "free", "source_ids": []})
                            start += minutes(course_step)
    unique = {}
    for c in candidates:
        key = (c["course"], c["start"], c["instructor"], c["location"])
        if key in unique:
            unique[key]["edge_ids"] = sorted(set(unique[key]["edge_ids"] + c["edge_ids"]))
            unique[key]["source_ids"] = sorted(set(unique[key]["source_ids"] + c["source_ids"]))
        else:
            unique[key] = c
    candidates = list(unique.values())
    accepted, rejected = [], []
    now = stamp(fixture["now"])
    family_counts = Counter(); seating_positions = {}; uncertain_full = []; uncertain_family_groups = set()
    consolidation_scope = policy.get('full_class_consolidation_scope', 'family')
    if consolidation_scope not in {'family', 'course'}:
        raise ValueError('invalid full class consolidation scope')
    def consolidation_identity(course_id):
        return course_id if consolidation_scope == 'course' else courses[course_id]['family']
    repeat_minutes = policy.get('full_course_repeat_gap_minutes', 0)
    if type(repeat_minutes) is not int or repeat_minutes < 0:
        raise ValueError('invalid full-course repeat gap')
    paid_full_starts = {}
    zone = ZoneInfo(policy['business_timezone']) if policy.get('business_timezone') else datetime.fromisoformat(fixture['availability'][0]['start'].replace('Z', '+00:00')).tzinfo
    if repeat_minutes:
        for demand in fixture.get('repeat_demand', []):
            cid = demand['course']
            if courses.get(cid, {}).get('kind') != 'full':
                raise ValueError('repeat demand requires a known full course')
            paid_full_starts.setdefault((demand['instructor'], consolidation_identity(cid)), set()).add(stamp(demand['start']))
    for busy in occupied:
        meta = courses.get(busy.get('course'), {})
        if meta.get('kind') != 'full': continue
        if busy.get('kind') not in {'paid', 'seated'}:
            uncertain_full.append({'source_id': busy['id'], 'kind': busy['kind'], 'headcount': busy.get('headcount')})
            if busy.get('kind') == 'planted' and busy.get('headcount') is None:
                uncertain_family_groups.add((busy['instructor'], busy['start'].astimezone(zone).date().isoformat(), consolidation_identity(busy['course'])))
            continue
        instruction = stamp(busy["instruction_start"]) if busy.get("instruction_start") else busy["start"]
        group = (busy['instructor'], instruction.astimezone(zone).date().isoformat(), consolidation_identity(busy['course']))
        seating_positions.setdefault(group, {}).setdefault((instruction, busy['location']), []).append(busy['id'])
        paid_full_starts.setdefault((busy['instructor'], consolidation_identity(busy['course'])), set()).add(instruction)
    for group, positions in seating_positions.items(): family_counts[group] = len(positions)
    for c in sorted(candidates, key=lambda x: (x["start"], x["course"])):
        reasons = []
        meta = courses[c["course"]]
        if (c["mode"] == "barnacle" and meta["kind"] == "skills"
                and meta["duration_minutes"] > policy.get("short_skills_edge_max_minutes", 60)):
            reasons.append("short_skills_duration_exceeds_limit")
        window_capabilities = fixture.get("window_capabilities")
        if layered_windows and window_capabilities is not None:
            # One and the same declared instructor window must support the
            # complete interval AND the course. Do not union qualifications
            # across different dates or disjoint/overlapping windows.
            eligible = any(w["instructor"] == c["instructor"]
                           and w["location"] == c["location"]
                           and stamp(w["start"]) <= c["start"]
                           and c["end"] <= stamp(w["end"])
                           and c["course"] in window_capabilities.get(w["instructor_source_id"], ())
                           for w in layered_windows)
        else:
            eligible = instructor_course_eligible(fixture, c["instructor"], c["course"], bool(layered_windows))
        if not eligible:
            reasons.append("instructor_not_qualified")
        if c["location"] not in meta.get("locations", [c["location"]]):
            reasons.append("course_location_not_allowed")
        if not any(w["instructor"] == c["instructor"] and w["location"] == c["location"]
                   and stamp(w["start"]) <= c["start"] and c["end"] <= stamp(w["end"])
                   for w in fixture["availability"]):
            reasons.append("outside_explicit_availability")
        if c["start"] < now + minutes(policy.get("lead_minutes", 0)):
            reasons.append("lead_time")
        if grid and c['start'].timestamp() % (grid * 60) and not (layered_windows and c['mode']=='barnacle' and policy.get('edge_grid_policy')=='exact_existing_boundary'):
            reasons.append('off_grid_start')
        for busy in occupied:
            if not affects(busy, c['instructor'], c['location']):
                continue
            if directional:
                # Physical overlap is already a conflict; only an actually
                # preceding or following interval requires a transition.
                if c["end"] <= busy["start"]:
                    before, _ = relevant_buffers(busy, c['instructor'], c['location'], c["start"], c["end"], "final_candidate")
                    conflict = c["end"] + minutes(before) > busy["start"]
                elif c["start"] >= busy["end"]:
                    _, after = relevant_buffers(busy, c['instructor'], c['location'], c["start"], c["end"], "final_candidate")
                    conflict = c["start"] < busy["end"] + minutes(after)
                else:
                    conflict = True
            else:
                before, after = buffers(busy, c['instructor'], c['location'], 'final_candidate')
                conflict = interval_conflict(c["start"], c["end"], busy["start"], busy["end"], before, after)
            if conflict:
                reasons.append("conflict_or_transition:" + busy["id"])
                if busy['kind'] == 'uncertain':
                    reasons.append('commitment_coverage_unknown:' + busy['id'])
        # Only real paid/seated full classes consume the allowance; offers never do.
        day = c["start"].astimezone(zone).date().isoformat()
        key = (c["instructor"], day, consolidation_identity(c['course']))
        if meta["kind"] == "full" and family_counts[key] >= policy.get("paid_full_positions_per_family_day", 1):
            reasons.append("full_course_already_paid_seated" if consolidation_scope == 'course' else "full_family_already_paid_seated")
        # The owner rule is elapsed time, not a calendar-day boundary. Only
        # confirmed full-course demand counts; hypothetical offers do not.
        if meta["kind"] == "full" and repeat_minutes and any(
                abs(c["start"] - start) < minutes(repeat_minutes)
                for start in paid_full_starts.get((c["instructor"], consolidation_identity(c["course"])), ())):
            reasons.append("full_course_repeat_gap")
        if meta["kind"] == "full" and policy.get("reject_unknown_full_family_count") and key in uncertain_family_groups:
            reasons.append("full_course_count_unknown" if consolidation_scope == 'course' else "full_family_count_unknown")
        c["reasons"] = reasons
        if reasons:
            rejected.append(c)
        else:
            accepted.append(c)
    seated = []
    for busy in occupied:
        if busy['kind'] not in {'paid', 'seated'}: continue
        # An explicit restriction is binding even when strict route admission
        # is disabled. Internal instructional gravity cannot grant a seat.
        if (busy.get('seated_projection_eligible') is False or
                (policy.get('require_verified_seated_projection')
                 and busy.get('seated_projection_eligible') is not True)):
            continue
        capacity, count = busy.get('capacity'), busy.get('headcount')
        remaining = max(0, capacity-count) if isinstance(capacity,int) and isinstance(count,int) else None
        if remaining == 0: continue
        seated.append(dict(source_id=busy['id'], course=busy.get('course'), start=stamp(busy["instruction_start"]) if busy.get("instruction_start") else busy['start'],
            end=busy['raw_end'] if busy['raw_end']>busy['start'] else busy['end'],
            occupied_end=busy['end'], instructor=busy['instructor'], location=busy['location'],
            remaining_seats=remaining, seats_status='known' if remaining is not None else 'unknown', mode='existing_seated'))
    return {"layered_windows": layered_windows, "seated_offers": seated,
            "customer_options": seated + accepted, "durable_source_ids": sorted(set(durable) - revoked), "resource_availability": resource_availability,
            "family_seating_diagnostics": {"gap_waits_enabled": False, "uncertain_full_commitments": uncertain_full, "duplicate_paid_positions": [{"instructor": g[0], "date": g[1], "family": g[2], "source_ids": [ident for ids in positions.values() for ident in ids]} for g, positions in seating_positions.items() if len(positions)>1]}, "fixture": fixture["name"], "source_truth": list(sources.values()),
            "ignored_sources": ignored, "normalized_occupancy": occupied, "blocks": blocks,
            "edges": edges, "merge_decisions": merge_decisions, "free_intervals": free_intervals, "candidates": candidates,
            "accepted": accepted, "rejected": rejected,
            "window_generation_reasons": dict(window_generation_reasons),
            "withheld_prospective_duration_courses": withheld_duration_courses,
            "counts": {"sources": len(sources), "occupied": len(occupied),
                       "blocks": len(blocks), "candidates": len(candidates), "public_offers": len(accepted),
                       "rejected": len(rejected)},
            "rejection_reasons": dict(Counter(r for c in rejected for r in c["reasons"]))}


def encode(value):
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    fixtures = json.loads(args.fixtures.read_text(encoding="utf-8"))
    reports = [run(f) for f in fixtures]
    for report in reports:
        print(report["fixture"], json.dumps(report["counts"]), json.dumps(report["rejection_reasons"]))
        for c in report["accepted"]:
            print("  OFFER", c["course"], c["start"].isoformat(), c["mode"], c.get("edge_id", ""))
    if args.output:
        args.output.write_text(json.dumps(reports, default=encode, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
