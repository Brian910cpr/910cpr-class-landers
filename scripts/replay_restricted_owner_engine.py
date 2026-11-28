"""Private, no-route replay of the same scheduler, not publication authority."""
from collections import Counter
from datetime import datetime, timedelta
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qs, urlsplit

from scripts import block_start_time_selector as selector
from scripts import build_live_availability_snapshot as calendar
from scripts.build_bls_block_schedule_pilot import public_selector_availability_payload, render_html
from scripts.layered_instructor_identity import explicit_external_crosswalk
from scripts.layered_scheduling_engine import interval_conflict
from scripts.layered_publication_adapter import apply_default_owner_occupancy, calculate, publish
from scripts.validate_layered_occupancy_projection import REQUIRED_PAGES, expected_occupancy, observed_occupancy, span

# Exact configured calendar owner key, reconciled to the active canonical person
# key and exact matching instructor catalog identifier. This is never retail authorization.
OWNER_KEY = "brian"
OWNER = "instructor_24057895173"
OWNER_EXTERNAL = "24057895173"
OWNER_DB = "1257e7b5-635b-4a0a-8bca-42ea4470a34f"
SOURCE = "brian_do_not_schedule"
CALENDAR_ID = "c_d2f947481181f460985c18b4ba5d713a67b488f408889f2483d71ef498ab2df7@group.calendar.google.com"
VENUE_ID = "fd44e20f-af86-4198-ab7c-fa13dad6a7fd"
VENUE_KEY = "shipyard"


def exact_replay_binding(calendar_config, people, policy):
    sources = [s for s in calendar.calendar_sources(calendar_config)
               if s.get("calendar_source_key") == SOURCE]
    persons = [p for p in people.get("people", []) if p.get("person_id") == OWNER]
    if (len(sources) != 1 or len(persons) != 1 or policy.get("brian_person_id") != OWNER
            or sources[0].get("owner_instructor_key") != OWNER_KEY
            or sources[0].get("calendar_id") != CALENDAR_ID
            or sources[0].get("active") is not True
            or str((persons[0].get("external_ids") or {}).get("instructor_id")) != OWNER_EXTERNAL
            or persons[0].get("assignment_mode") != "PRIMARY"
            or persons[0].get("dynamic_offer_eligible") is not True):
        return None
    if any(not isinstance(policy.get(field, {}), dict) or policy.get(field, {}).get(key, OWNER) != OWNER for field, key in
           (("calendar_source_owners", SOURCE), ("calendar_owner_person_ids", OWNER_KEY))):
        return None
    return dict(policy, verified_instructor_identity=True, require_verified_day_gravity=True,
        owner_travel_in_calendar_only=True,
        calendar_source_owners={SOURCE: OWNER}, calendar_owner_person_ids={OWNER_KEY: OWNER})


def hard_room_projection(rows, endpoint, public_venue, primary):
    # The canonical venue is known, the class's actual room is not. Reserve
    # the primary room conservatively for the interval; never promote a seat.
    members = {raw["canonical_session_id"] for raw in endpoint["sessions"]
               if raw.get("location_id") == VENUE_ID}
    return [dict(row, location=public_venue, resource=primary,
                 location_resolution="location_resource_map", public_direct_booking=False)
            if row.get("source_file") == "canonical_class_sessions"
            and row.get("source_event_id") in members else row for row in rows]


def source_commitments(canonical):
    """Independent physical scope from raw canonical rows, not engine rows."""
    scoped = {}
    unassigned = set()
    for row in canonical["sessions"]:
        if row.get("session_status") not in {"active", "scheduled"}:
            continue
        count = row.get("active_registration_count")
        active = row.get("operational_has_active_seat") is True or (
            type(count) is int and count > 0 and row.get("count_available") is not False)
        if not active and row.get("operational_has_stale_commitment") is not True:
            continue
        ident = row.get("canonical_session_id")
        times = span(row.get("consumption_start_at") or row.get("start_at"),
                     row.get("consumption_end_at") or row.get("end_at"))
        if not ident or not times:
            raise ValueError("Raw commitment has no exact bounds or identity")
        lead = row.get("lead_instructor_id")
        role = row.get("lead_instructor_identity") or {}
        is_unassigned = ("lead_instructor_id" in row and lead is None
                         and not row.get("lead_instructor_name")
                         and role.get("status") == "unassigned")
        is_owner = (lead == OWNER_DB and role.get("status") == "verified"
                    and role.get("catalog_external_id") == OWNER_EXTERNAL
                    and role.get("verified_role") == "configured_910cpr_owner")
        if role.get("verified_role") == "configured_910cpr_owner" and not is_owner:
            raise ValueError("Raw commitment owner identity disagrees with verified crosswalk")
        if is_unassigned:
            unassigned.add(ident)
        room = row.get("location_id") == VENUE_ID
        bucket = "facility" if room else "offsite_owner" if is_owner else (
            "offsite_unassigned" if is_unassigned else "offsite_other_or_unresolved")
        fact = (times, room, is_owner, bucket)
        if ident in scoped and scoped[ident] != fact:
            raise ValueError("Conflicting raw commitment scope")
        scoped[ident] = fact
    return scoped, unassigned


def audit_consumption(candidate, raw_window, hard_spans):
    """Check the actual instruction and cleanup against independent raw bounds."""
    whole = span(candidate.get("start"), candidate.get("cleanup_end"))
    teaching = span(candidate.get("start"), candidate.get("instruction_end"))
    duration = candidate.get("duration_minutes")
    if (not whole or not teaching or teaching[1] > whole[1]
            or candidate.get("end") != candidate.get("cleanup_end")
            or type(duration) is not int
            or whole[1] - whole[0] != timedelta(minutes=duration)):
        raise ValueError("Invalid restricted candidate consumption")
    if (whole[0] < raw_window[0] or whole[1] > raw_window[1]
            or any(interval_conflict(*whole, *block) for block in hard_spans)):
        raise ValueError("Restricted scheduler consumption overlaps a proved block or exceeds a raw window")


class RenderedRouteAudit(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.unsafe = False

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key not in {"href", "action", "formaction", "src", "data-checkout-url", "data-registration-url"} or not value:
                continue
            url = urlsplit(value)
            host = url.hostname or ""
            path = url.path.lower().rstrip("/")
            if ((host == "enrollware.com" or host.endswith(".enrollware.com")
                 or host in {"checkout.stripe.com", "buy.stripe.com", "invoice.stripe.com"})
                    or (path == "/register" and ("session" in parse_qs(url.query) or url.query))
                    or re.match(r"^/classes/([0-9]+|[0-9a-f-]{36})[.]html$", path)):
                self.unsafe = True


def check_restricted_render(page, feed, html, private_ids):
    audit = RenderedRouteAudit()
    audit.feed(html)
    serialized = json.dumps(feed, ensure_ascii=False)
    if (page["offers"] or audit.unsafe or any(slot.get("courses") for day in feed.get("dates", [])
            for slot in day.get("startTimes", [])) or not html
            or any(re.search(r"(?<![A-Za-z0-9-])"+re.escape(ident)+r"(?![A-Za-z0-9-])",
                             html+"\n"+serialized) for ident in private_ids if ident)):
        raise ValueError("Restricted renderer disclosed an identity or booking route")


def replay(calendar_config, people_payload, course_payload, rules_payload, resources,
           public_policy, live_snapshot, runtime, canonical, configs, policy, now,
           *, sessions_current=None, schedule_future=None):
    result = {"status": "unverified", "pages": {}}
    policy = exact_replay_binding(calendar_config, people_payload, policy)
    if policy is None or not REQUIRED_PAGES.issubset(configs):
        return result
    raw = calendar.verified_inverse_time_probe(calendar_config, people_payload, course_payload,
                                               runtime, policy, now=now)
    if raw["status"] != "verified_time_only" or not raw["windows"]:
        return result
    primary = policy["primary_resource"]
    venues = [v for v in resources.get("locations", []) if v.get("location_key") == VENUE_KEY
              and any(r.get("resource_name") == primary for r in v.get("internal_resources", []))]
    if len(venues) != 1:
        return result
    venue = venues[0]["canonical_public_location"]
    person = next(p for p in people_payload["people"] if p.get("person_id") == OWNER)
    name = person["display_name"]
    catalog, rules = selector.courses_by_id(course_payload), selector.course_rules_by_id(rules_payload)
    people = selector.generate_dynamic_offers.scheduler_enabled_people(people_payload)
    external = explicit_external_crosswalk(people, policy.get("instructor_external_crosswalk"))
    # Preserve all other loaded calendar and booking blockers alongside exact
    # raw owner windows; do not reconstruct class facts from time similarity.
    busy = selector.build_occupancy(dict(location_resource_map=resources,
        live_availability_snapshot=live_snapshot, sessions_current=sessions_current or {},
        schedule_future=schedule_future or {}, canonical_demand=canonical), rules, True,
        known_catalog_ids=catalog, strict_instructor_crosswalk=external,
        strict_calendar_source_owners={SOURCE: OWNER}, strict_owner_person_id=OWNER)
    busy = hard_room_projection(busy, canonical, venue, primary)
    busy += [dict(start=a, end=b, instructor=name, instructor_unassigned=False,
        effective_instructor_person_id=OWNER, availability_location_mode="instructor_time_only",
        source_file="restricted_exact_calendar_blocked", source_event_id="restricted-busy-"+str(i))
        for i, (a,b) in enumerate(raw["blocks"])]
    evidence = runtime["source_evidence"][SOURCE]
    observed = datetime.fromisoformat(evidence["generated_at"].replace("Z", "+00:00"))
    proof = {"status": "known_complete", "instructor_person_id": OWNER, "instructor": name,
        "location": primary, "start": evidence["date_range"]["start"], "end": evidence["date_range"]["end"],
        "observed_at": observed.isoformat(), "valid_until": (observed + timedelta(minutes=15)).isoformat(),
        "freshness_minutes": 15}
    def qualified(window, course):
        return selector.has_required_cert(person, course)
    def owner_qualified(cid):
        if cid not in catalog or cid not in rules:
            return False
        course = selector.contextual_course(cid, {}, catalog, rules)
        semantic = str(course.get("subtype") or course.get("course_family") or "").upper().split()
        return qualified(None, course) and (course.get("kind") == "skills" or
            course.get("blended_classroom_skills") == "blended" or
            not set(semantic).intersection(policy.get("brian_excluded_families", [])))
    busy = apply_default_owner_occupancy(busy, name, primary, now, [proof], owner_qualified,
                                         owner_person_id=OWNER, strict_identity=True)
    windows = [dict(instructor_name=name, person_id=OWNER, location_name=venue,
                    start_datetime=a.isoformat(), end_datetime=b.isoformat(),
                    source_availability_window="restricted-"+str(i), visibility="internal",
                    public_selectable=False, public_location_allowed=False)
               for i,(a,b) in enumerate(raw["windows"])]
    # Capacity and routes remain outside this private proof. Every render must
    # suppress every candidate, even if the engine found a legal teaching slot.
    policy["lead_minutes"] = int(public_policy.get("minimum_lead_hours") or 0) * 60
    expected = expected_occupancy(canonical)
    scope, unassigned = source_commitments(canonical)
    if set(scope) != set(expected) or any(expected[k][1] != fact[0] for k, fact in scope.items()):
        raise ValueError("Independent raw occupancy differs from endpoint accounting")
    rows_by_id = {row.get("source_event_id"): row for row in busy
                  if row.get("source_file") == "canonical_class_sessions"}
    disposition = Counter()
    for ident, (_, room, is_owner, bucket) in scope.items():
        row = rows_by_id.get(ident, {})
        if (room and row.get("resource") != primary
                or is_owner and row.get("effective_instructor_person_id") != OWNER
                or bucket.startswith("offsite_") and row.get("resource") == primary):
            raise ValueError("Raw commitment was projected to the wrong resource or person")
        if ident in unassigned:
            if row.get("effective_instructor_basis") == "owner_default_verified_coverage":
                reason = "verified_owner_default"
            elif bucket == "offsite_unassigned":
                reason = "offsite_lead_unresolved"
            elif not owner_qualified(str(row.get("course_id") or "")):
                reason = "qualification_or_course_unresolved"
            else:
                reason = "held_no_owner_default"
            disposition[reason] += 1
    hard_spans = [bounds for bounds, room, owner, bucket in scope.values()
                  if room or owner or bucket == "offsite_unassigned"]
    oracle_spans = hard_spans + list(raw["blocks"])
    window_by_id = {"restricted-"+str(i): bounds for i, bounds in enumerate(raw["windows"])}
    private_ids = {str(row[key]) for row in canonical["sessions"]
                   if row.get("visibility") in {"private", "internal", "unlisted"}
                   for key in ("canonical_session_id", "external_class_id") if row.get(key)}
    hard_window_ids = {"restricted-"+str(i) for i,(a,b) in enumerate(raw["windows"])
                       if any(interval_conflict(a, b, c, d) for c,d in hard_spans)}
    for key in sorted(REQUIRED_PAGES):
        config = configs[key]
        options = {str(row["course_id"]): row for row in config.get("course_options", [])
                   if isinstance(row, dict) and row.get("course_id")}
        courses = [selector.contextual_course(str(cid), options.get(str(cid), {}), catalog, rules)
                   for cid in config["allowed_course_ids"]]
        eligible = [course for course in courses if qualified(None, course)]
        outcome = calculate(windows, busy, eligible, policy, resources, now,
            selector.layered_window_instants, qualified, [proof], policy.get("travel_minutes", {}))
        if observed_occupancy(outcome["projected_sources"]) != expected:
            raise ValueError("Restricted replay lost canonical occupancy")
        reports = outcome["reports"]
        touched = {row[0] for report in reports for row in report["canonical_window_input"]}
        accepted = [row for report in reports for row in report["accepted"]]
        for report in reports:
            for row in report["accepted"]:
                audit_consumption(row, window_by_id[report["availability_window"]], oracle_spans)
        roles = Counter(str(row["mode"]) for row in accepted)
        page = publish(outcome, config, courses, windows, now,
            lambda *_: (None, None, None, "unverified_appointment_container_owner"),
            lambda *_: (), (), require_verified_day_gravity=True, strict_instructor_identity=True)
        feed = public_selector_availability_payload(page)
        html = render_html(page)
        check_restricted_render(page, feed, html, private_ids)
        issue_counts = Counter()
        for issue in outcome["issues"]:
            reason = str(issue.get("reason", ""))
            category = ("unverified_offsite_travel" if reason.startswith("missing directional travel")
                        else reason if reason in {"unresolved_occupied_bounds", "invalid_resource_window"}
                        else "other_closed")
            issue_counts[category] += 1
        result["pages"][key] = {"windows_evaluated": len(reports),
            "windows_failed": len(windows)-len(reports),
            "occupied_inputs_seen": len(touched.intersection(expected)),
            "engine_candidate_count": sum(roles.values()),
            "clear_windows_with_candidates": sum(bool(r["accepted"]) and
                r["availability_window"] not in hard_window_ids for r in reports),
            "occupied_windows_with_candidates": sum(bool(r["accepted"]) and
                r["availability_window"] in hard_window_ids for r in reports),
            "closed_issue_counts": dict(issue_counts),
            "renderer_route_count": 0}
    result["status"] = "restricted_replayed"
    result["window_count"] = len(windows)
    result["raw_calendar_block_count"] = len(raw["blocks"])
    result["windows_overlapping_proved_hard_bounds"] = len(hard_window_ids)
    result["canonical_occupied_count"] = len(expected)
    result["unassigned_disposition"] = dict(disposition)
    result["owner_defaults_applied"] = sum(r.get("effective_instructor_basis") ==
                                           "owner_default_verified_coverage" for r in busy)
    return result
