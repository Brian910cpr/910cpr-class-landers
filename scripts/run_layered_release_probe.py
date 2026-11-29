"""Dry-run the existing V2 producer; export aggregate diagnostics, never release."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from scripts.block_start_time_selector import (
    apply_final_live_availability_guard, build_block_schedule_page,
    load_block_schedule_page_configs,
)
from scripts.build_bls_block_schedule_pilot import public_selector_availability_payload

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = frozenset({"bls", "acls", "pals", "heartsaver", "arc", "hsi", "family_cpr", "uscg-first-aid-cpr-aed"})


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
        "failed_windows": count(diagnostics.get("counts", {}).get("failed_windows")),
        "classified_closed_windows": closed,
    }


def operational_summary(payload):
    audit = payload["canonicalOperationalAudit"]
    return {
        # Never serialize dict keys or source values supplied by the engine.
        field: count(audit.get(field)) for field in (
            "positive_source_rows", "positive_hard_rows",
            "positive_seen_in_evaluated_windows",
            "positive_gravity_seen_in_evaluated_windows",
            "occupied_without_evaluated_window",
        )
    } | {"all_occupied_seen_by_engine": audit.get("audit_complete") is True,
         "global_hard_projection_verified": audit.get("global_hard_projection_verified") is True}


def run(*, operational=False):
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
        for key, config in sorted(configs.items()):
            if operational and canonical_path.read_bytes() != packet:
                raise RuntimeError("Canonical packet changed during operational calculation")
            if operational:
                raw = build_block_schedule_page(config, canonical_operational_probe=True)
                if raw.get("offers"):
                    raise RuntimeError("Operational calculation emitted a customer choice")
            else:
                raw = build_block_schedule_page(config)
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
        (output / "proof.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    if not result.get("calculation_completed"):
        raise RuntimeError("No family diagnostics calculated")


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("--operational", action="store_true")
        run(operational=parser.parse_args().operational)
    except Exception:
        # Exception text or tracebacks from builders can include protected fields.
        raise SystemExit("Release probe calculation failed; see aggregate proof artifact.") from None
