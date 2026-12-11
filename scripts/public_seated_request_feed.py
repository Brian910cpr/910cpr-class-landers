"""Merge staged seat requests into the selector feed without replacing existing offers."""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
import json
from urllib.parse import urlsplit

from scripts.public_registration_closures import apply_closures, overlaps_closure
from scripts.public_seated_request_envelope import ts
from scripts.public_seated_request_projection import project_seated_requests


def _has_route_to_preserve(row):
    # The current public UI turns this retired tenant's /enroll links into
    # email requests. A legacy URL is not evidence of a direct route.
    # Unknown URLs and explicit checkout signals still block replacement.
    if any(row.get(k) for k in ("checkoutUrl", "public_direct_booking", "onlineBookable")):
        return True
    for k in ("appointmentUrl", "registrationUrl"):
        link = row.get(k)
        if not link:
            continue
        if not isinstance(link, str):
            return True
        try:
            parsed = urlsplit(link)
        except ValueError:
            return True
        if (parsed.scheme, parsed.netloc.lower(), parsed.path) != (
            "https", "coastalcprtraining.enrollware.com", "/enroll"
        ):
            return True
    return False


def _mirror_key(row, day, time):
    # Parent date/time are authoritative for compact rows. Block identity is
    # part of the key: same-slot choices can consume different resources.
    return (day, time, str(row.get("courseId")),
            str(row.get("location") or "").removeprefix(":: "),
            str(row.get("availabilityBlockId") or ""),
            str(row.get("resource") or ""),
            str(row.get("occupiedFrom") or ""),
            str(row.get("occupiedUntil") or ""))


def _nested_rows(feed):
    return [(row, day["date"], slot["startTime"])
            for day in feed.get("dates", [])
            for slot in day.get("startTimes", [])
            for row in slot.get("courses", [])]


def _flat_rows(feed):
    return [(row, row.get("date"), row.get("startTime"))
            for row in feed.get("offers", [])]


def same_run_binding(base, demand, page, course_policy, venue_policy, closures):
    """Bind inputs from a single trusted private build, never from a public feed."""
    raw = json.dumps(
        [page, base, demand, course_policy, venue_policy, closures], sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return sha256(raw).hexdigest()


def add_seated_requests(base, demand, now, page, course_policy, venue_policy, closures, *, binding=None):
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
    # A derived request feed is not a trusted, unmodified baseline. Never
    # allow a previous proof marker to authorize pruning fresh choices.
    baseline_rows = [row for day in base.get("dates", [])
                     for slot in day.get("startTimes", [])
                     for row in slot.get("courses", [])]
    baseline_rows.extend(base.get("offers", []))
    if any("seatedRequestProof" in row or "requestProofValidUntil" in row
           for row in baseline_rows):
        return None
    # Compact public rows inherit their date/time from the parent. Explicit
    # contradictory identities cannot safely be reconciled by this adapter.
    for parent_day in base.get("dates", []):
        for parent_slot in parent_day.get("startTimes", []):
            for row in parent_slot.get("courses", []):
                if (("date" in row and row["date"] != parent_day["date"])
                    or ("startTime" in row and row["startTime"] != parent_slot["startTime"])):
                    return None
    # Some feeds are compact-only. When both representations exist, require
    # an unambiguous multiset of physical identities before any substitution.
    # A mismatch leaves the baseline untouched rather than guessing which
    # representation is authoritative.
    if "offers" in base:
        if not isinstance(base["offers"], list):
            return None
        if Counter(_mirror_key(*item) for item in _nested_rows(base)) != Counter(
                _mirror_key(*item) for item in _flat_rows(base)):
            return None
    staged = project_seated_requests(demand, now, page, course_policy, venue_policy)
    baseline_time = ts(base.get("generatedAt"))
    baseline_expiry = ts(base.get("validUntil"))
    demand_time = ts(staged["generatedAt"]) if staged is not None else None
    if not baseline_time or not demand_time or not baseline_expiry or baseline_expiry <= now:
        return None
    if not (timedelta(0) <= now - baseline_time < timedelta(minutes=15)):
        return None
    # Equal timestamps are not evidence that these independent inputs share a build.
    if (not isinstance(binding, str) or len(binding) != 64 or not binding.isascii()
        or not (timedelta(0) <= baseline_time - demand_time <= timedelta(minutes=5))
        or not compare_digest(binding, same_run_binding(base, demand, page, course_policy, venue_policy, closures))):
        return None
    result = deepcopy(base)
    result["validUntil"] = min(baseline_expiry, min(baseline_time, demand_time)+timedelta(minutes=15)).isoformat()
    dates = {}
    for d in result.get("dates", []):
        slots = {s["startTime"]:s for s in d.get("startTimes", [])}
        dates[d["date"]] = (d, slots)
    for offer in staged["requestOnlyOffers"]:
        # Recover the exact instant from the canonical occupied end and
        # consumption duration, not an ambiguous local wall-clock label.
        class_start = ts(offer["occupiedUntil"]) - timedelta(minutes=offer["schedulerConsumptionMinutes"])
        request_expiry = min(baseline_expiry, demand_time + timedelta(minutes=5), class_start)
        if request_expiry <= now:
            continue
        offer = dict(offer, seatedRequestProof="seated-request-only.v1",
                     requestProofValidUntil=request_expiry.isoformat())
        day, time = offer["date"], offer["startTime"]
        if overlaps_closure(offer["occupiedFrom"],offer["occupiedUntil"],closures):
            continue
        d, slots = dates.setdefault(day, ({"date":day},{}))
        slot = slots.setdefault(time, {"startTime":time,"courses":[]})
        def is_exact(row, *, nested=False):
            return (str(row.get("courseId")) == offer["courseId"]
                and row.get("date", day if nested else None) == day
                and row.get("startTime", time if nested else None) == time
                and str(row.get("location") or "").removeprefix(":: ") == offer["location"].removeprefix(":: "))
        duplicates = [row for row in slot["courses"] if is_exact(row, nested=True)]
        flat_duplicates = [row for row in result.get("offers", []) if is_exact(row)]
        if any(row.get("offerType") != "dynamic_appointment" or
               _has_route_to_preserve(row)
               for row in duplicates + flat_duplicates):
            continue  # A real route or an unknown existing action is not safe to replace.
        if duplicates:
            old_ids = {r.get("availabilityBlockId") for r in duplicates if r.get("availabilityBlockId")}
            if any(not r.get("availabilityBlockId") for r in duplicates):
                continue
            slot["courses"] = [row for row in slot["courses"] if not is_exact(row, nested=True)]
            if isinstance(result.get("offers"), list):
                result["offers"] = [row for row in result["offers"]
                                    if not (is_exact(row) and row.get("availabilityBlockId") in old_ids)]
        slot["courses"].append(offer)
        if isinstance(result.get("offers"), list):
            result["offers"].append(offer)
        g = result["liveAvailabilityGuard"]
        if day not in g["renderedDates"]:
            g["renderedDates"].append(day)
        g["sourceBlocksUsed"].append(offer["availabilityBlockId"])
    result["dates"] = [dict(d,startTimes=[slots[k] for k in sorted(slots)]) for _,(d,slots) in sorted(dates.items())]
    filtered,_ = apply_closures(result,closures)
    # An admitted seated class replaces flexible starts for its course, day
    # and venue. Preserve native/unknown routes and options at other venues.
    def scoped_course(row, day):
        return (day, str(row.get("courseId")),
                str(row.get("location") or "").removeprefix(":: "))

    admitted = {
        scoped_course(row, d["date"])
        for d in filtered["dates"] for slot in d.get("startTimes", [])
        for row in slot.get("courses", [])
        if row.get("seatedRequestProof") == "seated-request-only.v1"
    }

    # Route protection must be symmetric across mirrors, even for a different
    # start on the same day. Never remove one representation of a real route.
    protected = {_mirror_key(row, day, time)
                 for row, day, time in _nested_rows(filtered) + _flat_rows(filtered)
                 if row.get("offerType") != "dynamic_appointment" or _has_route_to_preserve(row)}

    def superseded(row, day, time):
        return (scoped_course(row, day) in admitted
                and _mirror_key(row, day, time) not in protected)

    for d in filtered["dates"]:
        for slot in d.get("startTimes", []):
            slot["courses"] = [row for row in slot["courses"]
                               if not superseded(row, d["date"], slot["startTime"])]
        d["startTimes"] = [slot for slot in d["startTimes"] if slot["courses"]]
    filtered["dates"] = [d for d in filtered["dates"] if d["startTimes"]]
    if isinstance(filtered.get("offers"), list):
        filtered["offers"] = [row for row in filtered["offers"]
                              if not superseded(row, row.get("date"), row.get("startTime"))]
        # The shared closure guard can leave an extra flat sibling. Refuse
        # this staged output until the two public representations agree.
        if Counter(_mirror_key(*item) for item in _nested_rows(filtered)) != Counter(
                _mirror_key(*item) for item in _flat_rows(filtered)):
            return None
    g = filtered["liveAvailabilityGuard"]
    current = {d["date"] for d in filtered["dates"]}
    blocks = {c.get("availabilityBlockId") for d in filtered["dates"] for s in d["startTimes"] for c in s["courses"]}
    g["renderedDates"] = [d for d in g["renderedDates"] if d in current]
    g["sourceBlocksUsed"] = list(dict.fromkeys(b for b in g["sourceBlocksUsed"] if b in blocks))
    days = filtered["dates"]
    filtered["counts"].update(
        publicSelectableDateCount=len(days),
        publicSelectableStartTimeCount=sum(len(day["startTimes"]) for day in days),
        publicSelectableOfferCount=sum(len(slot["courses"]) for day in days for slot in day["startTimes"]),
    )
    filtered["registrationClosures"] = [{k:c[k] for k in ("startsAt","endsAt")} for c in closures]
    return filtered
