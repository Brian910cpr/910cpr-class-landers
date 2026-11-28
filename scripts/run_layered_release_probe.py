"""No-publish rehearsal using the existing V2 selector and canonical packet."""
import json
from pathlib import Path
from datetime import datetime, timezone
from scripts.block_start_time_selector import build_block_schedule_page, load_block_schedule_page_configs
from scripts.build_bls_block_schedule_pilot import public_selector_availability_payload, render_html
from scripts.fetch_canonical_scheduling_demand import stable_hash

ROOT = Path(__file__).resolve().parents[1]


def run():
    output = ROOT / 'data/runtime/audit_previews/v2_release_probe'
    output.mkdir(parents=True, exist_ok=True)
    policy_path = ROOT / 'data/config/layered_scheduling_policy.json'
    canonical_path = ROOT / 'data/runtime/canonical_scheduling_demand.json'
    original = policy_path.read_bytes()
    policy = json.loads(original)
    policy['mode'] = 'active_local_v2'
    packet_bytes = canonical_path.read_bytes()
    canonical = json.loads(packet_bytes)
    allowed_issue_categories = {"unresolved_occupied_bounds", "invalid_resource_window"}
    result = dict(observed_at=datetime.now(timezone.utc).isoformat(), published=False,
                  release_passed=False, pages={}, canonical_packet_stable_hash=stable_hash(canonical))
    try:
        policy_path.write_text(json.dumps(policy), encoding='utf-8')
        for key, config in load_block_schedule_page_configs().items():
            if canonical_path.read_bytes() != packet_bytes:
                raise RuntimeError("Canonical packet changed during operational rehearsal")
            payload = build_block_schedule_page(config, canonical_operational_probe=True)
            feed, html = public_selector_availability_payload(payload), render_html(payload)
            if any(slot.get("courses") for day in feed.get("dates", []) for slot in day.get("startTimes", [])):
                raise RuntimeError("Operational rehearsal emitted a customer choice")
            feed_text = json.dumps(feed, ensure_ascii=False)
            for row in canonical.get("sessions", []):
                if row.get("visibility") != "public":
                    keys = (str(row.get(field) or "") for field in
                            ("canonical_session_id", "external_class_id"))
                    if any(ident and (ident in html or ident in feed_text) for ident in keys):
                        raise RuntimeError("Operational rehearsal leaked an internal identity")
            raw_counts = payload.get("counts", {})
            issues = {}
            for issue in payload.get("reconciliationIssues", []):
                reason = str(issue.get("reason") or "")
                category = (reason if reason in allowed_issue_categories else
                            "unknown_directional_travel" if reason.startswith("missing directional travel") else "other")
                issues[category] = issues.get(category, 0) + 1
            result["pages"][key] = {
                "occupancy": payload["canonicalOperationalAudit"], "issues": issues,
                "input_windows": raw_counts.get("input_windows", 0),
                "evaluated_windows": raw_counts.get("evaluated_windows", 0),
                "published_offers": 0,
            }
        if canonical_path.read_bytes() != packet_bytes:
            raise RuntimeError("Canonical packet changed during operational rehearsal")
        result["calculation_completed"] = bool(result["pages"])
        result["operational_witness_complete"] = result["calculation_completed"] and all(
            page["occupancy"]["audit_complete"]
            and 0 < page["input_windows"] == page["evaluated_windows"]
            for page in result["pages"].values())
    finally:
        policy_path.write_bytes(original)
        (output / 'proof.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    if not result.get("calculation_completed"):
        raise RuntimeError("Operational rehearsal could not calculate any configured family")


if __name__ == '__main__':
    run()
