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


def calculation_summary(payload):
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
        "pre_route_rejected": sum(len(report.get("rejected", [])) for report in reports),
        "pre_route_rejection_reason_candidate_counts": classify_rejections(reports),
        "failed_windows": count(diagnostics.get("counts", {}).get("failed_windows")),
        "classified_closed_windows": closed,
    }


def operational_summary(payload):
    audit = payload["canonicalOperationalAudit"]
    coverage_keys = ("engine_observed", "evaluated_overlap_not_observed",
                     "closed_overlap_only", "temporally_disjoint")
    coverage = {
        field: {key: count(audit[field].get(key)) for key in coverage_keys}
        for field in ("occupied_window_coverage", "pending_window_coverage")
        if isinstance(audit.get(field), dict)
    }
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


def run(*, operational=False, reference_time=None, proof_name='proof.json', require_all_families=False):
    output = ROOT / "data/runtime/audit_previews/v2_release_probe"
    output.mkdir(parents=True, exist_ok=True)
    policy_path = ROOT / "data/config/layered_scheduling_policy.json"
    original = policy_path.read_bytes()
    policy = json.loads(original)
    policy["mode"] = "active_local_v2"
    result = dict(observed_at=datetime.now(timezone.utc).isoformat(), published=False,
                  release_passed=False, phase="operational_diagnostic" if operational else "diagnostic_only", pages={})
    try:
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
                raw = build_block_schedule_page(config, canonical_operational_probe=True, **builder_kwargs)
                if raw.get("offers"):
                    raise RuntimeError("Operational calculation emitted a customer choice")
            else:
                raw = build_block_schedule_page(config, **builder_kwargs)
            payload = apply_final_live_availability_guard(raw)
            page = summarize(payload, public_selector_availability_payload(payload))
            page["calculation"] = calculation_summary(raw)
            if operational:
                if page["rendered_choice_count"]:
                    raise RuntimeError("Operational calculation rendered a customer choice")
                page["operational"] = operational_summary(raw)
            result["pages"][key] = page
        if operational and canonical_path.read_bytes() != packet:
            raise RuntimeError("Canonical packet changed during operational calculation")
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


def run_paired(*, coverage_reference=None):
    """Both modes use one selector clock and the same fetched, immutable inputs."""
    reference = coverage_reference if coverage_reference is not None else datetime.now(timezone.utc)
    output = ROOT / "data/runtime/audit_previews/v2_release_probe"
    output.mkdir(parents=True, exist_ok=True)
    # Never upload an earlier run as evidence if the current source gate fails.
    for name in ("ordinary.json", "operational.json", "paired.json"):
        (output / name).unlink(missing_ok=True)
    if coverage_reference is not None:
        # Recheck at the point of consumption, not just the earlier network fetch.
        # The packet is fingerprinted below and must remain identical for both modes.
        packet = json.loads((ROOT / "data/runtime/canonical_scheduling_demand.json").read_text())
        validate_scan_coverage(validate_payload(packet), protected_scan_dates(reference))
    baseline = input_fingerprint()
    dispositions = {}
    for operational, name in ((False, "ordinary"), (True, "operational")):
        proof = output / (name + ".json")
        proof.unlink(missing_ok=True)
        unchanged_before = input_fingerprint() == baseline
        completed = False
        try:
            if unchanged_before:
                run(operational=operational, reference_time=reference, proof_name=proof.name,
                    require_all_families=True)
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
        args = parser.parse_args()
        if args.coverage_reference is not None and not args.paired:
            parser.error("--coverage-reference requires --paired")
        if args.paired:
            run_paired(coverage_reference=args.coverage_reference)
        else:
            run(operational=args.operational)
    except Exception:
        # Exception text or tracebacks from builders can include protected fields.
        raise SystemExit("Release probe calculation failed; see aggregate proof artifact.") from None
