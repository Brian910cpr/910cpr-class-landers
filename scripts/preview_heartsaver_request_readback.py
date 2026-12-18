"""No-write operator rehearsal. Feed bounded trusted inputs on stdin, never arguments.

This process emits only counts and an email-request public label. It does not
write a feed, retain calendar data, sign anything, or accept network traffic.
"""
import json
import sys

from scripts.public_seated_request_envelope import ts
from scripts.public_seated_request_guarded_preview import build_guarded_preview

MAX_BYTES = 2 * 1024 * 1024


def summarize(inputs):
    missing = {"status":"preserved_baseline", "matching_requests":[]}
    if not isinstance(inputs,dict):
        return missing
    now = ts(inputs.get("checked_at"))
    scope = inputs.get("scope")
    if not now or not isinstance(scope,dict) or not isinstance(scope.get("required_source_keys"),list):
        return missing
    scope = dict(scope,required_source_keys=tuple(scope["required_source_keys"]))
    try:
        result = build_guarded_preview(inputs.get("baseline"),inputs.get("demand"),now,
            inputs.get("course_policy"),inputs.get("venue_policy"),inputs.get("closures"),
            scope=scope,observations=inputs.get("observations"))
        if result is None:
            return missing
        # The compact date/slot hierarchy is present in both supported feed
        # shapes; the optional flat offers mirror must not be counted again.
        matches = [{"date":day["date"],"start":slot["startTime"],"mode":"email_request"}
                   for day in result["dates"] for slot in day["startTimes"]
                   for row in slot["courses"]
                   if row.get("seatedRequestProof")=="seated-request-only.v1"]
    except (KeyError,ValueError,TypeError,AttributeError):
        return missing
    return {"status":"preview_only" if matches else "preserved_baseline","matching_requests":matches}


def main():
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:
            raise ValueError("size")
        outcome = summarize(json.loads(raw))
    except (ValueError,UnicodeError,RecursionError):
        outcome = {"status":"invalid_preview_input","matching_requests":[]}
    print(json.dumps(outcome, separators=(",",":")))


if __name__ == "__main__":
    main()
