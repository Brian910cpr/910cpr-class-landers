"""Read-only native BLS preview within the existing isolated V2 probe job."""
import json
from pathlib import Path
from scripts.block_start_time_selector import apply_final_live_availability_guard, build_block_schedule_page, load_block_schedule_page_configs
from scripts.build_bls_block_schedule_pilot import public_selector_availability_payload
from scripts.native_bls_offer_publication import AUTHORITY, verify_public_offer

OUTPUT = Path("data/runtime/audit_previews/v2_release_probe/native_bls_checkout_proof.json")


def run():
    config = load_block_schedule_page_configs()["bls"]
    payload = public_selector_availability_payload(
        apply_final_live_availability_guard(build_block_schedule_page(config, native_bls_preview=True)))
    offers = []
    for day in payload["dates"]:
        for slot in day["startTimes"]:
            for row in slot["courses"]:
                if row.get("authority") != AUTHORITY:
                    continue
                if not verify_public_offer(row, payload, "bls", day["date"], slot["startTime"]):
                    raise ValueError("invalid native BLS probe DTO")
                offers.append(row)
    proof = dict(nonPublishable=True, schemaVersion=payload["schemaVersion"], pageKey="bls",
                 generatedAt=payload["generatedAt"], validUntil=payload["validUntil"],
                 offers=len(offers), sample=offers[0] if offers else None)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    print(f"Native BLS read-only checkout preview: {len(offers)} proven offer rows")
    return 0 if offers else 1


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except Exception:
        # The underlying data builder can raise with private timing/source details.
        raise SystemExit("Native BLS preview failed closed; no production publication was attempted.") from None
