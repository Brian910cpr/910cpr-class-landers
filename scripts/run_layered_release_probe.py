"""Dry-run the existing V2 producer; export aggregate diagnostics, never release."""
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


def run():
    output = ROOT / "data/runtime/audit_previews/v2_release_probe"
    output.mkdir(parents=True, exist_ok=True)
    policy_path = ROOT / "data/config/layered_scheduling_policy.json"
    original = policy_path.read_bytes()
    policy = json.loads(original)
    policy["mode"] = "active_local_v2"
    result = dict(observed_at=datetime.now(timezone.utc).isoformat(), published=False,
                  release_passed=False, phase="diagnostic_only", pages={})
    try:
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        snapshot = json.loads((ROOT / "data/audit/live_availability_snapshot_preview.json").read_text())
        result["calendar_coverage_count"] = len(snapshot.get("layered_commitment_coverage", []))
        canonical = json.loads((ROOT / "data/runtime/canonical_scheduling_demand.json").read_text())
        result["canonical_session_count"] = len(canonical.get("sessions", []))
        configs = load_block_schedule_page_configs()
        if not set(configs).issubset(FAMILIES):
            raise ValueError("Unexpected probe family key")
        for key, config in configs.items():
            payload = apply_final_live_availability_guard(build_block_schedule_page(config))
            result["pages"][key] = summarize(payload, public_selector_availability_payload(payload))
        result["calculation_completed"] = bool(result["pages"])
        result["all_configured_families_evaluated"] = set(result["pages"]) == FAMILIES
    finally:
        policy_path.write_bytes(original)
        (output / "proof.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    if not result.get("calculation_completed"):
        raise RuntimeError("No family diagnostics calculated")


if __name__ == "__main__":
    try:
        run()
    except Exception:
        # Exception text or tracebacks from builders can include protected fields.
        raise SystemExit("Release probe calculation failed; see aggregate proof artifact.") from None
