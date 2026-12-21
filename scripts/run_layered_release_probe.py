"""Dry-run the existing V2 producer; export aggregate diagnostics, never release."""
import argparse
import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path

from scripts.block_start_time_selector import (
    apply_final_live_availability_guard, build_block_schedule_page,
    load_block_schedule_page_configs,
)
from scripts.build_bls_block_schedule_pilot import public_selector_availability_payload
from scripts.fetch_canonical_scheduling_demand import (
    _parse_instant, protected_scan_dates, validate_payload, validate_scan_coverage,
)

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = frozenset({"bls", "acls", "pals", "heartsaver", "arc", "hsi", "family_cpr", "uscg_first_aid_cpr_aed"})


def count(value):
    return value if type(value) is int and value >= 0 else None


def summarize(payload, feed):
    counts = payload.get("counts", {})
    return {
        "input_windows": count(counts.get("input_windows")),
        "evaluated_windows": count(counts.get("evaluated_windows")),
        "reconciliation_issue_count": len(payload.get("reconciliationIssues", [])),
        "rendered_choice_count": sum(len(slot.get("courses", []))
                                     for day in feed.get("dates", [])
                                     for slot in day.get("startTimes", [])),
    }


# Fixed vocabulary from the scheduling engine. Never copy dynamic IDs or unknown
# labels into the uploadable proof. Counts are per candidate per reason, not a
# partition: a candidate can have more than one rejection reason.
REJECTION_REASONS = (
    "short_skills_duration_exceeds_limit", "instructor_not_qualified",
    "course_location_not_allowed", "outside_explicit_availability",
    "lead_time", "off_grid_start", "conflict_or_transition",
    "commitment_coverage_unknown", "full_course_already_paid_seated",
    "full_family_already_paid_seated", "full_course_repeat_gap",
    "full_course_count_unknown", "full_family_count_unknown",
)


def classify_rejections(reports):
    counts = dict.fromkeys((*REJECTION_REASONS, "other", "missing_reason"), 0)
    for report in reports:
        for candidate in report.get("rejected", []):
            reasons = candidate.get("reasons")
            categories = set()
            if not isinstance(reasons, list) or not reasons:
                categories.add("missing_reason")
            else:
                for reason in reasons:
                    if isinstance(reason, str) and reason in REJECTION_REASONS:
                        categories.add(reason)
                    elif isinstance(reason, str) and reason.startswith("conflict_or_transition:"):
                        categories.add("conflict_or_transition")
                    elif isinstance(reason, str) and reason.startswith("commitment_coverage_unknown:"):
                        categories.add("commitment_coverage_unknown")
                    else:
                        categories.add("other")
            for category in categories:
                counts[category] += 1
    return counts



def geometry_summary(diagnostics, reference_time):
    """Count distinct accepted geometries, never disclose the geometry itself."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    zone = ZoneInfo("America/New_York")
    first = reference_time.astimezone(zone).date() if reference_time else None
    private_anchors = {
        str(row["source_event_id"]) for row in diagnostics.get("projected_sources", [])
        if row.get("source_event_id") is not None
        and row.get("gravity_disposition") == "candidate"
        and (str(row.get("visibility") or "").casefold() in {"private", "unlisted", "internal"}
             or row.get("public_direct_booking") is False)
    }
    geometries = {}
    malformed = 0
    for report in diagnostics.get("reports", []):
        edges = {edge.get("id"): edge.get("side") for edge in report.get("edges", [])}
        for candidate in report.get("accepted", []):
            try:
                start = _parse_instant(candidate["start"])
                if start.tzinfo is None:
                    raise ValueError("unscoped start")
                start = start.astimezone(timezone.utc)
                if any(not isinstance(candidate.get(key), str) or not candidate[key].strip()
                       for key in ("course", "instructor", "location")):
                    raise ValueError("missing geometry")
                key = (candidate["course"], candidate["instructor"].strip().casefold(),
                       candidate["location"], start)
            except (KeyError, ValueError, TypeError, AttributeError):
                malformed += 1
                continue
            tags = geometries.setdefault(key, set())
            if candidate.get("mode") == "free":
                tags.add("free_grid" if start.astimezone(zone).minute in (0, 30)
                         and start.second == start.microsecond == 0 else "free_off_grid")
            elif candidate.get("mode") == "barnacle":
                tags.add("barnacle")
                sides = {edges.get(edge) for edge in candidate.get("edge_ids", [])}
                if "left" in sides:
                    tags.add("before_anchor")
                if "right" in sides:
                    tags.add("after_anchor")
                if not sides.intersection({"left", "right"}):
                    tags.add("unknown_edge")
                if private_anchors.intersection(map(str, candidate.get("source_ids", []))):
                    tags.add("private_anchor_linked")
            else:
                tags.add("unknown_mode")
    vocabulary = ("free_grid", "free_off_grid", "barnacle", "before_anchor",
                  "after_anchor", "unknown_edge", "private_anchor_linked", "unknown_mode")

    def aggregate(items):
        tags = list(items)
        return {"unique_geometries": len(tags),
                **{tag: sum(tag in value for value in tags) for tag in vocabulary},
                "mixed_free_and_barnacle": sum("barnacle" in value and
                    bool(value.intersection({"free_grid", "free_off_grid"})) for value in tags)}

    return {"all": aggregate(geometries.values()),
            "next_three_local_days": None if first is None else aggregate(
                value for key, value in geometries.items()
                if first <= key[-1].astimezone(zone).date() < first + timedelta(days=3)),
            "malformed_candidate_rows": malformed}


def course_rejection_summary(reports, configured_course_ids):
    """Aggregate only explicitly configured public course IDs; never export unknown keys."""
    allowed = {str(cid) for cid in configured_course_ids}
    by_course = {cid: {"accepted": 0, "rejected": 0,
                       "reasons": dict.fromkeys((*REJECTION_REASONS, "other", "missing_reason"), 0)}
                 for cid in sorted(allowed)}
    unknown = {"accepted": 0, "rejected": 0}
    for report in reports:
        for stage in ("accepted", "rejected"):
            for candidate in report.get(stage, []):
                cid = candidate.get("course")
                if not isinstance(cid, str) or cid not in by_course:
                    unknown[stage] += 1
                    continue
                row = by_course[cid]
                row[stage] += 1
                if stage == "rejected":
                    for reason, count in classify_rejections([{"rejected": [candidate]}]).items():
                        row["reasons"][reason] += count
    return {"by_course": by_course, "unknown_course_rows": unknown}


def prospective_generation_summary(reports, configured_course_ids):
    """Count generation gates separately from rejected generated candidates.

    Only configured course IDs and fixed reason keys leave the protected probe.
    Report counts are not unique dates, windows, or offers.
    """
    counts = dict.fromkeys(sorted({str(cid) for cid in configured_course_ids}), 0)
    missing = 0
    unknown = 0
    for report in reports:
        withheld = report.get("withheld_prospective_duration_courses")
        if not isinstance(withheld, list) or any(not isinstance(cid, str) for cid in withheld):
            missing += 1
            continue
        for cid in set(withheld):
            if cid in counts:
                counts[cid] += 1
            else:
                unknown += 1
    return {"reports_with_unverified_duration_by_course": counts,
            "reports_without_valid_duration_gate_evidence": missing,
            "unknown_course_report_pairs": unknown}


def calculation_summary(payload, reference_time=None, configured_course_ids=()):
    """Fixed-schema counts only: no raw source, route, date or identity."""
    diagnostics = payload.get("layeredDiagnostics")
    if not isinstance(diagnostics, dict):
        return {"available": False}
    reports = diagnostics.get("reports", [])
    closures = diagnostics.get("closed_windows")
    allowed_reasons = ("missing_directional_travel_rule", "unresolved_occupied_bounds",
                       "invalid_resource_window", "calculation_error")
    closed = None if closures is None else {
        reason: sum(row.get("reason") == reason for row in closures)
        for reason in allowed_reasons
    }
    if closed is not None:
        closed["other"] = len(closures) - sum(closed.values())
    return {
        "available": True,
        "pre_route_accepted": sum(len(report.get("accepted", [])) for report in reports),
        "accepted_geometry": geometry_summary(diagnostics, reference_time),
        "pre_route_rejected": sum(len(report.get("rejected", [])) for report in reports),
        "pre_route_rejection_reason_candidate_counts": classify_rejections(reports),
        "pre_route_by_course": course_rejection_summary(reports, configured_course_ids),
        "prospective_generation": prospective_generation_summary(reports, configured_course_ids),
        "failed_windows": count(diagnostics.get("counts", {}).get("failed_windows")),
        "classified_closed_windows": closed,
    }


def travel_failure_census(diagnostics, policy, rules):
    """Classify actual failed windows without exporting any route or person values.

    This is a protected observation only: matching an alias is not authority to
    open a window or infer an instructor's travel duration.
    """
    closures = diagnostics.get("closed_windows")
    if not isinstance(closures, list):
        return None
    stages = ("adapter_preflight", "engine_transition", "unmatched", "ambiguous")
    owners = ("configured_owner", "other_owner", "unknown_owner")
    endpoints = ("exact_configured_alias", "possible_configured_alias",
                 "same_venue", "instructor_only", "unknown", "ambiguous",
                 "unresolved")
    counts = {"stage": dict.fromkeys(stages, 0),
              "owner": dict.fromkeys(owners, 0),
              "offsite_endpoint": dict.fromkeys(endpoints, 0),
              "direction": dict.fromkeys(("to_primary", "from_primary", "unresolved"), 0),
              "windows": 0, "configured_rule_file_available": isinstance(rules, dict)}
    rules = rules if isinstance(rules, dict) else {}
    owner = rules.get("person_id")
    aliases = []
    for rule in rules.get("rules", []):
        if not isinstance(rule, dict):
            continue
        values = [rule.get("location_key"), *rule.get("match_any", [])]
        aliases.append({str(value).strip().casefold() for value in values if value})
    primary = policy.get("primary_resource")
    prefixes = {"missing directional travel rule: ": "adapter_preflight",
                "missing directional travel assumption: ": "engine_transition"}

    def bounds(row):
        return tuple(row.get(k) for k in ("instructor", "start", "end"))

    issues = {}
    for issue in diagnostics.get("issues", []):
        if not isinstance(issue, dict):
            continue
        reason = issue.get("reason")
        if isinstance(reason, str) and any(reason.startswith(p) for p in prefixes):
            key = bounds(issue)
            if all(isinstance(v, str) and v for v in key):
                issues.setdefault(key, set()).add(reason)

    def endpoint_category(value):
        value = value.strip().casefold()
        if value.startswith("instructor-only:"):
            return "instructor_only"
        if not value or value in ("unknown", "unknown-offsite", "unassigned"):
            return "unknown"
        exact = [group for group in aliases if value in group]
        partial = [group for group in aliases if any(alias in value for alias in group)]
        if len(exact) == 1:
            return "exact_configured_alias"
        if len(exact) > 1 or len(partial) > 1:
            return "ambiguous"
        if len(partial) == 1:
            return "possible_configured_alias"
        if primary and value == str(primary).strip().casefold():
            return "same_venue"
        return "unresolved"

    seen = set()
    for row in closures:
        if not isinstance(row, dict) or row.get("reason") != "missing_directional_travel_rule":
            continue
        ident = tuple(row.get(k) for k in ("window_id", "person_id", "start", "end"))
        if all(isinstance(v, str) and v for v in ident):
            if ident in seen:
                continue
            seen.add(ident)
        counts["windows"] += 1
        person = row.get("person_id")
        owner_kind = ("unknown_owner" if not person or not owner else
                      "configured_owner" if person == owner else "other_owner")
        counts["owner"][owner_kind] += 1
        matches = issues.get(bounds(row), set())
        stage, direction, endpoint = "unmatched", "unresolved", "unresolved"
        if len(matches) > 1:
            stage = "ambiguous"
        elif len(matches) == 1:
            reason = next(iter(matches))
            prefix = next(p for p in prefixes if reason.startswith(p))
            stage = prefixes[prefix]
            pair = reason[len(prefix):].split("->")
            if len(pair) == 2 and primary:
                left, right = pair
                if left == primary and right != primary:
                    direction, endpoint = "from_primary", endpoint_category(right)
                elif right == primary and left != primary:
                    direction, endpoint = "to_primary", endpoint_category(left)
                elif left == primary and right == primary:
                    endpoint = "same_venue"
        counts["stage"][stage] += 1
        counts["direction"][direction] += 1
        counts["offsite_endpoint"][endpoint] += 1
    return counts


def operational_summary(payload):
    audit = payload["canonicalOperationalAudit"]
    coverage_keys = ("engine_observed", "evaluated_overlap_not_observed",
                     "closed_overlap_only", "temporally_disjoint")
    coverage = {
        field: {key: count(audit[field].get(key)) for key in coverage_keys}
        for field in ("occupied_window_coverage", "pending_window_coverage",
                      "missing_gravity_window_coverage")
        if isinstance(audit.get(field), dict)
    }
    horizon_keys = ("before_horizon", "after_horizon", "intersects_horizon")
    for field in ("missing_occupied_horizon_coverage", "missing_pending_horizon_coverage",
                  "missing_gravity_horizon_coverage"):
        if isinstance(audit.get(field), dict):
            coverage[field] = {key: count(audit[field].get(key)) for key in horizon_keys}
    effective_keys = ("expected_pairs", "verified_pairs", "missing_effective_block_pairs",
                      "unsafe_free_or_offer_pairs", "closed_pairs",
                      "unresolved_applicability_pairs", "unrelated_pairs")
    if isinstance(audit.get("effective_window_coverage"), dict):
        coverage["effective_window_coverage"] = {key: count(audit["effective_window_coverage"].get(key))
                                                  for key in effective_keys}
    repeat_keys = ("padded_rows", "rows_with_verified_candidate_pairs",
                   "rows_with_unresolved_candidate_pairs", "rows_without_generated_candidate",
                   "expected_pairs", "verified_pairs", "unresolved_pairs")
    if isinstance(audit.get("padded_repeat_candidate_audit"), dict):
        coverage["padded_repeat_candidate_audit"] = {
            key: count(audit["padded_repeat_candidate_audit"].get(key)) for key in repeat_keys}
    # The producer emits a sparse counter. Missing report is not zero.
    gravity_keys = ("contradictory_consumption_bounds",
                    "stale_external_hard_only",
                    "unverified_external_hard_only",
                    "unresolved_course",
                    "unresolved_instruction_interval",
                    "unresolved_lead",
                    "unassigned_no_verified_default",
                    "hard_only",
                    "outside_evaluated_course_scope",
                    "gravity_observed",
                    "candidate_not_evaluated")
    gravity = audit.get("gravity_dispositions")
    positive = count(audit.get("positive_source_rows"))
    if isinstance(gravity, dict):
        safe_gravity = {key: count(gravity.get(key, 0)) for key in gravity_keys}
        coverage["gravity_dispositions"] = safe_gravity
        coverage["gravity_partition_verified"] = (
            set(gravity) <= set(gravity_keys)
            and all(value is not None for value in safe_gravity.values())
            and positive is not None
            and sum(safe_gravity.values()) == positive
        )
    else:
        coverage["gravity_partition_verified"] = False
    return coverage | {
        # Never serialize dict keys or source values supplied by the engine.
        field: count(audit.get(field)) for field in (
            "pending_only_source_rows", "pending_only_seen_in_evaluated_windows",
            "positive_source_rows", "positive_hard_rows",
            "positive_seen_in_evaluated_windows",
            "positive_gravity_seen_in_evaluated_windows",
            "occupied_without_evaluated_window",
        )
    } | {"all_occupied_seen_by_engine": audit.get("audit_complete") is True,
         "global_hard_projection_verified": audit.get("global_hard_projection_verified") is True}


def compare_alias_evidence(before, after):
    """Compare exact identities in memory; return only aggregate differences."""
    if set(before) != FAMILIES or set(after) != FAMILIES:
        raise ValueError("Incomplete alias comparison")
    summary = {}
    for family in sorted(FAMILIES):
        old, new = before[family], after[family]
        removed = old["directional"] - new["directional"]
        summary[family] = {
            "directional_recovered": len(removed - new["closed"]),
            "directional_still_closed": len(removed & new["closed"]),
            "new_closed_windows": len(new["closed"] - old["closed"]),
            "lost_pre_route_geometries": len(old["geometry"] - new["geometry"]),
            "added_pre_route_geometries": len(new["geometry"] - old["geometry"]),
            "hard_projection_verified": old["hard"] is True and new["hard"] is True,
        }
    return {"families": summary, "conserved": all(
        item["hard_projection_verified"] and not item["new_closed_windows"]
        and not item["lost_pre_route_geometries"] and not item["directional_still_closed"]
        for item in summary.values())}


def run(*, operational=False, reference_time=None, proof_name='proof.json', require_all_families=False,
        scoped_travel=False, original_shipyard_alias_only=False, alias_evidence=None):
    if (scoped_travel or original_shipyard_alias_only or alias_evidence is not None) and not operational:
        raise ValueError("Travel comparison is restricted to the nonpublishing operational probe")
    output = ROOT / "data/runtime/audit_previews/v2_release_probe"
    output.mkdir(parents=True, exist_ok=True)
    policy_path = ROOT / "data/config/layered_scheduling_policy.json"
    original = policy_path.read_bytes()
    policy = json.loads(original)
    policy["mode"] = "active_local_v2"
    policy.pop("probe_original_shipyard_alias_only", None)
    if original_shipyard_alias_only:
        policy["probe_original_shipyard_alias_only"] = True
    if scoped_travel:
        policy["probe_scope_distant_travel"] = True
    else:
        policy.pop("probe_scope_distant_travel", None)
    result = dict(observed_at=datetime.now(timezone.utc).isoformat(), published=False,
                  release_passed=False, phase="operational_diagnostic" if operational else "diagnostic_only", pages={})
    if scoped_travel:
        result["scoped_travel_hypothesis"] = True
    closure_sets = {}
    # Raw identities stay local; export bounded categorical counts only.
    witnesses = {}
    origin_witnesses = {}
    joint_witnesses = {}
    def window_identity(window_id, person_id, start, end):
        def instant(value):
            try:
                return _parse_instant(value).astimezone(timezone.utc).isoformat()
            except (TypeError, ValueError, AttributeError):
                return str(value)
        return (window_id, person_id, instant(start), instant(end))
    def observe(window, error):
        identity = window_identity(window.get('source_availability_window'), window.get('person_id'),
                                   window.get('start'), window.get('end'))
        phase = error.phase if error.phase in ('resource_free', 'bookend', 'final_candidate') else 'other'
        kind = error.source_kind if error.source_kind in ('paid', 'seated', 'planted', 'hold', 'commitment', 'uncertain', 'bookend') else 'other'
        side = error.side if error.side in ('before', 'after') else 'other'
        owner = 'unknown' if not error.instructor else ('window_owner' if error.instructor == window.get('instructor_name') else 'other_owner')
        witnesses.setdefault(identity, set()).add((phase, kind, side, owner))
        allowed = (
            {'canonical_anchor', 'canonical_hard_only', 'noncanonical', 'unresolved_origin'},
            {'explicit_instructor_time_only', 'mapped_venue', 'physical_label_unresolved',
             'physical_location_missing', 'unresolved_geometry'},
            {'original', 'unassigned_copy', 'unresolved_copy'},
        )
        for category in getattr(error, 'origin_categories', ()) or (('unresolved_origin', 'unresolved_geometry', 'unresolved_copy'),):
            if len(category) != 3 or any(value not in permitted for value, permitted in zip(category, allowed)):
                category = ('unresolved_origin', 'unresolved_geometry', 'unresolved_copy')
            origin_witnesses.setdefault(identity, set()).add(tuple(category))
            # Correlate on the actual exception, not a Cartesian join of per-window sets.
            joint_witnesses.setdefault(identity, set()).add((phase, kind, side, owner, *category))
    try:
        rules_path = ROOT / "data/config/travel_time_rules.json"
        travel_rules = json.loads(rules_path.read_text()) if operational and rules_path.is_file() else None
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        snapshot = json.loads((ROOT / "data/audit/live_availability_snapshot_preview.json").read_text())
        result["calendar_coverage_count"] = len(snapshot.get("layered_commitment_coverage", []))
        canonical_path = ROOT / "data/runtime/canonical_scheduling_demand.json"
        packet = canonical_path.read_bytes()
        canonical = json.loads(packet)
        result["canonical_session_count"] = len(canonical.get("sessions", []))
        configs = load_block_schedule_page_configs()
        if not set(configs).issubset(FAMILIES):
            raise ValueError("Unexpected probe family key")
        if require_all_families and set(configs) != FAMILIES:
            raise ValueError("Missing required probe family configuration")
        builder_kwargs = {} if reference_time is None else {'probe_reference_time': reference_time}
        if reference_time is not None:
            result['reference_time'] = reference_time.isoformat()
        for key, config in sorted(configs.items()):
            if operational and canonical_path.read_bytes() != packet:
                raise RuntimeError("Canonical packet changed during operational calculation")
            if operational:
                raw = build_block_schedule_page(config, canonical_operational_probe=True,
                    operational_route_shadow=True, transition_witness=observe, **builder_kwargs)
                if raw.get("offers"):
                    raise RuntimeError("Operational calculation emitted a customer choice")
            else:
                raw = build_block_schedule_page(config, **builder_kwargs)
            payload = apply_final_live_availability_guard(raw)
            page = summarize(payload, public_selector_availability_payload(payload))
            page["calculation"] = calculation_summary(raw, reference_time, config.get("allowed_course_ids", ()))
            if operational:
                if page["rendered_choice_count"]:
                    raise RuntimeError("Operational calculation rendered a customer choice")
                page["operational"] = operational_summary(raw)
                diagnostics = raw.get("layeredDiagnostics", {})
                page["travel_failure_census"] = travel_failure_census(diagnostics, policy, travel_rules)
                closures = diagnostics.get("closed_windows")
                if isinstance(closures, list):
                    # Internal identity comparison only; never serialize keys or bounds.
                    closure_sets[key] = {window_identity(
                        row.get("window_id"), row.get("person_id"), row.get("start"), row.get("end")
                    ) for row in closures
                        if row.get("reason") == "missing_directional_travel_rule"}
                if alias_evidence is not None:
                    if not isinstance(closures, list) or key not in closure_sets:
                        raise ValueError("Missing exact alias closure evidence")
                    geometry = set()
                    for report in diagnostics.get("reports", []):
                        for candidate in report.get("accepted", []):
                            geometry.add((candidate["course"], candidate["instructor"],
                                candidate["location"], _parse_instant(candidate["start"]).astimezone(timezone.utc),
                                _parse_instant(candidate["end"]).astimezone(timezone.utc)))
                    alias_evidence[key] = {
                        "directional": closure_sets[key],
                        "closed": {window_identity(row.get("window_id"), row.get("person_id"),
                            row.get("start"), row.get("end")) for row in closures},
                        "geometry": geometry,
                        "hard": raw.get("canonicalOperationalAudit", {}).get("global_hard_projection_verified"),
                    }
                if "operationalRouteShadow" in raw:
                    page["route_shadow"] = raw["operationalRouteShadow"]
            result["pages"][key] = page
        if operational and canonical_path.read_bytes() != packet:
            raise RuntimeError("Canonical packet changed during operational calculation")
        if operational and set(closure_sets) == set(configs) and closure_sets:
            sets = list(closure_sets.values())
            result["shared_travel_window_counts"] = {
                "distinct": len(set.union(*sets)),
                "common_to_every_family": len(set.intersection(*sets)),
                "sum_family_counts": sum(map(len, sets)),
            }
        if operational:
            counts = {}
            for categories in witnesses.values():
                for category in categories:
                    key = '/'.join(category)
                    counts[key] = counts.get(key, 0) + 1
            result['transition_witness_census'] = {
                'distinct_windows': len(witnesses), 'category_window_counts': counts,
                'multi_category_windows': sum(len(v) > 1 for v in witnesses.values())}
            origin_counts = {}
            for categories in origin_witnesses.values():
                for category in categories:
                    key = '/'.join(category)
                    origin_counts[key] = origin_counts.get(key, 0) + 1
            result['transition_origin_census'] = {
                'category_window_counts': origin_counts,
                'multi_category_windows': sum(len(v) > 1 for v in origin_witnesses.values()),
            }
            joint_counts = {}
            for categories in joint_witnesses.values():
                for category in categories:
                    key = '/'.join(category)
                    joint_counts[key] = joint_counts.get(key, 0) + 1
            result['transition_joint_census'] = {
                'distinct_windows': len(joint_witnesses),
                'category_window_counts': joint_counts,
                'multi_category_windows': sum(len(v) > 1 for v in joint_witnesses.values()),
            }
            if closure_sets and set(closure_sets) == set(configs):
                closed = set.union(*closure_sets.values())
                result['transition_joint_census'].update(
                    matched_closed_windows=len(closed & set(joint_witnesses)),
                    closed_without_witness=len(closed - set(joint_witnesses)),
                    witness_without_closure=len(set(joint_witnesses) - closed))
                result['transition_origin_census'].update(
                    matched_closed_windows=len(closed & set(origin_witnesses)),
                    closed_without_witness=len(closed - set(origin_witnesses)),
                    witness_without_closure=len(set(origin_witnesses) - closed))
        result["calculation_completed"] = bool(result["pages"])
        result["all_configured_families_evaluated"] = set(result["pages"]) == FAMILIES
    finally:
        policy_path.write_bytes(original)
        (output / proof_name).write_text(json.dumps(result, indent=2), encoding="utf-8")
    if not result.get("calculation_completed"):
        raise RuntimeError("No family diagnostics calculated")


def input_fingerprint():
    """Compare local inputs without exporting filenames, hashes, or raw data."""
    data = ROOT / "data"
    excluded = ("runtime/audit_previews/v2_release_probe/",
                "runtime/layered_day_cache/", "runtime/operational_probe_cache/")
    digest = hashlib.sha256()
    # The selector reads the rebuilt schedule from docs/data, not data/.
    # Include that tree too; a changed public projection invalidates the pair.
    for directory in (data, ROOT / "docs" / "data"):
        for path in sorted(directory.rglob("*")):
            relative = path.relative_to(directory).as_posix()
            if path.is_file() and not (directory == data and relative.startswith(excluded)):
                digest.update(path.relative_to(ROOT).as_posix().encode())
                digest.update(b"\0")
                digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.digest()


def run_paired(*, coverage_reference=None, compare_scoped_travel=False, compare_shipyard_aliases=False):
    """Both modes use one selector clock and the same fetched, immutable inputs."""
    reference = coverage_reference if coverage_reference is not None else datetime.now(timezone.utc)
    output = ROOT / "data/runtime/audit_previews/v2_release_probe"
    output.mkdir(parents=True, exist_ok=True)
    # Never upload an earlier run as evidence if the current source gate fails.
    for name in ("ordinary.json", "operational.json", "scoped_travel.json", "original_shipyard_alias.json", "paired.json"):
        (output / name).unlink(missing_ok=True)
    if coverage_reference is not None:
        # Recheck at the point of consumption, not just the earlier network fetch.
        # The packet is fingerprinted below and must remain identical for both modes.
        packet = json.loads((ROOT / "data/runtime/canonical_scheduling_demand.json").read_text())
        validate_scan_coverage(validate_payload(packet), protected_scan_dates(reference))
    baseline = input_fingerprint()
    dispositions = {}
    modes = [(False, "ordinary"), (True, "operational")]
    if compare_scoped_travel:
        modes.append((True, "scoped_travel"))
    if compare_shipyard_aliases:
        modes.append((True, "original_shipyard_alias"))
    alias_evidence = {"operational": {}, "original_shipyard_alias": {}}
    for operational, name in modes:
        proof = output / (name + ".json")
        proof.unlink(missing_ok=True)
        unchanged_before = input_fingerprint() == baseline
        completed = False
        try:
            if unchanged_before:
                options = {"scoped_travel": True} if name == "scoped_travel" else {}
                if compare_shipyard_aliases and name in alias_evidence:
                    options["alias_evidence"] = alias_evidence[name]
                if name == "original_shipyard_alias":
                    options["original_shipyard_alias_only"] = True
                run(operational=operational, reference_time=reference, proof_name=proof.name,
                    require_all_families=True, **options)
                completed = True
        except Exception:
            # A failure must not prevent the independent second mode.
            pass
        dispositions[name] = {
            "calculation_completed": completed,
            "inputs_unchanged": unchanged_before and input_fingerprint() == baseline,
            "proof_present": proof.is_file(),
        }
    result = {"published": False, "release_passed": False,
              "reference_time": reference.isoformat(), "modes": dispositions}
    if compare_shipyard_aliases and all(all(dispositions[name].values()) for name in alias_evidence):
        result["shipyard_alias_comparison"] = compare_alias_evidence(
            alias_evidence["original_shipyard_alias"], alias_evidence["operational"])
    (output / "paired.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    if not all(all(mode.values()) for mode in dispositions.values()):
        raise RuntimeError("Paired diagnostic incomplete or input mutation detected")


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--operational", action="store_true")
        mode.add_argument("--paired", action="store_true")
        parser.add_argument("--coverage-reference", type=_parse_instant)
        parser.add_argument("--compare-scoped-travel", action="store_true")
        parser.add_argument("--compare-shipyard-aliases", action="store_true")
        args = parser.parse_args()
        if args.compare_shipyard_aliases and not args.paired:
            parser.error("--compare-shipyard-aliases requires --paired")
        if args.compare_scoped_travel and not args.paired:
            parser.error("--compare-scoped-travel requires --paired")
        if args.coverage_reference is not None and not args.paired:
            parser.error("--coverage-reference requires --paired")
        if args.paired:
            run_paired(coverage_reference=args.coverage_reference,
                       compare_scoped_travel=args.compare_scoped_travel,
                       compare_shipyard_aliases=args.compare_shipyard_aliases)
        else:
            run(operational=args.operational)
    except Exception:
        # Exception text or tracebacks from builders can include protected fields.
        raise SystemExit("Release probe calculation failed; see aggregate proof artifact.") from None
