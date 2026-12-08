"""Merge staged seat requests into the selector feed without replacing existing offers."""
from copy import deepcopy
from datetime import timedelta

from scripts.public_registration_closures import apply_closures, overlaps_closure
from scripts.public_seated_request_envelope import ts
from scripts.public_seated_request_projection import project_seated_requests


def add_seated_requests(base, demand, now, page, course_policy, venue_policy, closures):
    """Return a staged replacement or None. A None result leaves the old feed intact.

    This helper does not decide which domains, secrets or runtime may publish.
    """
    if not isinstance(base, dict) or base.get("publicPage") != "docs" + page or not isinstance(closures, list):
        return None
    guard = base.get("liveAvailabilityGuard")
    if (not isinstance(guard, dict) or guard.get("enabled") is not True
        or not isinstance(guard.get("sourceBlocksUsed"), list) or not isinstance(guard.get("renderedDates"), list)):
        return None
    if any(not isinstance(c, dict) or not ts(c.get("startsAt")) or not ts(c.get("endsAt"))
           or ts(c["endsAt"])<=ts(c["startsAt"]) for c in closures):
        return None
    staged = project_seated_requests(demand, now, page, course_policy, venue_policy)
    baseline_expiry = ts(base.get("validUntil"))
    if (staged is None or ts(staged["generatedAt"]) != ts(base.get("generatedAt"))
        or not baseline_expiry or baseline_expiry <= now):
        return None
    result = deepcopy(base)
    result["validUntil"] = min(baseline_expiry, ts(staged["generatedAt"])+timedelta(minutes=15)).isoformat()
    dates = {}
    keys = set()
    for d in result.get("dates", []):
        slots = {s["startTime"]:s for s in d.get("startTimes", [])}
        dates[d["date"]] = (d, slots)
        keys.update((d["date"], time, str(c.get("courseId")), c.get("location")) for time,s in slots.items() for c in s.get("courses",[]))
    for offer in staged["requestOnlyOffers"]:
        day, time = offer["date"], offer["startTime"]
        if ((day,time,offer["courseId"],offer["location"]) in keys or
            overlaps_closure(offer["occupiedFrom"],offer["occupiedUntil"],closures)):
            continue
        d, slots = dates.setdefault(day, ({"date":day},{}))
        slot = slots.setdefault(time, {"startTime":time,"courses":[]})
        slot["courses"].append(offer)
        if isinstance(result.get("offers"), list):
            result["offers"].append(offer)
        g = result["liveAvailabilityGuard"]
        if day not in g["renderedDates"]:
            g["renderedDates"].append(day)
        g["sourceBlocksUsed"].append(offer["availabilityBlockId"])
    result["dates"] = [dict(d,startTimes=[slots[k] for k in sorted(slots)]) for _,(d,slots) in sorted(dates.items())]
    filtered,_ = apply_closures(result,closures)
    g = filtered["liveAvailabilityGuard"]
    current = {d["date"] for d in filtered["dates"]}
    blocks = {c.get("availabilityBlockId") for d in filtered["dates"] for s in d["startTimes"] for c in s["courses"]}
    g["renderedDates"] = [d for d in g["renderedDates"] if d in current]
    g["sourceBlocksUsed"] = list(dict.fromkeys(b for b in g["sourceBlocksUsed"] if b in blocks))
    filtered["registrationClosures"] = [{k:c[k] for k in ("startsAt","endsAt")} for c in closures]
    return filtered
