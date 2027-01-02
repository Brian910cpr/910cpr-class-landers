"""Join independent private proof sources before building group request openings.

Inputs are normalized outputs of authorized, bounded source readers, not public
timelines or browser input. This module neither fetches data nor publishes files.
"""
from datetime import timedelta

from scripts.build_group_instructor_windows import (
    MAX_LEASE, at_minute, load_group_profiles, parse, public_instructor_windows,
)


def exact_id(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("exact identity required")
    return value


def coverage(row, now, left, right):
    if row["state"] != "complete":
        raise ValueError("incomplete source")
    observed, until = parse(row["observed_at"]), parse(row["valid_until"])
    if not (observed <= now < min(until, observed + MAX_LEASE)):
        raise ValueError("stale source")
    if not parse(row["start"]) <= left < right <= parse(row["end"]):
        raise ValueError("source does not cover the required interval")
    return observed, until


def exact_match(rows, **wanted):
    matched = [r for r in rows if all(r.get(k) == v for k, v in wanted.items())]
    if len(matched) != 1:
        raise ValueError("expected a single authoritative record")
    return matched[0]


def public_group_projection(snapshot, now):
    """Project proposed starts only when independent source proofs all agree.

    A source's intervals must include every applicable confirmed or unresolved
    blocker (or mark its coverage incomplete). Endpoint readers are responsible
    for identity, access, range overlap, pagination and occupancy policy.
    """
    cfg = load_group_profiles()
    profiles = {p["key"]: p for p in cfg["profiles"]}
    candidates = []
    for proposal in snapshot["proposals"]:
        try:
            who = exact_id(proposal["instructor"])
            key = exact_id(proposal["profile_key"])
            setting = proposal["setting"]
            start = at_minute(parse(proposal["start"]))
            start_key = proposal["start"]
            profile = profiles[key]
            eligibility = exact_match(
                snapshot["eligibility"], instructor=who, profile_key=key,
                setting=setting,
            )
            venue = exact_match(
                snapshot["onsite_plans"], instructor=who, profile_key=key,
                setting=setting, start_at=start_key,
            )
            if eligibility["qualified"] is not True or venue["clear"] is not True:
                continue
            if setting not in {"facility", "bus"}:
                continue
            if eligibility["availability_source"] != profile["windowSource"]:
                continue
            site_limit = cfg["mobileClassroomMaxParticipants"] if setting == "bus" else cfg["standardMaxParticipants"]
            capacity = venue["max_people"]
            if type(capacity) is not int or capacity < 1:
                continue
            before = venue["lead_minutes"]
            after = venue["cleanup_minutes"]
            if (type(before) is not int or type(after) is not int or
                    not 0 <= before <= 1440 or not 0 <= after <= 1440):
                continue
            left = start - timedelta(minutes=max(cfg["bufferBeforeMinutes"], before))
            right = max(
                start - timedelta(minutes=cfg["bufferBeforeMinutes"]) +
                timedelta(minutes=cfg["minimumWindowMinutes"]),
                start + timedelta(minutes=profile["durationMinutes"] + max(cfg["bufferAfterMinutes"], after)),
            )
            if left <= now:
                continue
            sources = [exact_match(snapshot["sources"], instructor=who, kind=kind)
                       for kind in ("calendar", "commitments", "holds")]
            stamps = [coverage(source, now, left, right) for source in (*sources, eligibility, venue)]
            blocks = []
            for source in sources:
                if not isinstance(source["blocks"], list):
                    raise ValueError("missing occupancy list")
                for block in source["blocks"]:
                    a, b = parse(block["start"]), parse(block["end"])
                    if b <= a or (a < right and b > left):
                        raise ValueError("occupied or invalid interval")
                    blocks.append({"start": block["start"], "end": block["end"]})
            observed = min(a for a, _ in stamps)
            expires = min(b for _, b in stamps)
            candidates.append(dict(
                instructor=who, profile_key=key, setting=setting,
                program=proposal["program"], start=start_key,
                canonical_course_key=eligibility.get("canonical_course_key"),
                native_group_program_key=eligibility.get("native_group_program_key"),
                availability_source=eligibility["availability_source"],
                duration_minutes=profile["durationMinutes"], max_people=min(capacity, site_limit),
                eligible_for_group=True, instructor_qualified=True, calendar_complete=True,
                commitments_complete=True, onsite_policy_clear=True, blockers=blocks,
                coverage=dict(instructor=who, start=left.isoformat(), end=right.isoformat(),
                              observed_at=observed.isoformat(), valid_until=expires.isoformat()),
            ))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    return public_instructor_windows(candidates, now)


def main():
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observed_at", help="Trusted job clock in ISO format with offset")
    args = parser.parse_args()
    result = public_group_projection(json.load(sys.stdin), parse(args.observed_at))
    json.dump(result, sys.stdout, separators=(",", ":"))
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
