"""Private preview only. No network, files, publication, or checkout writes."""
from copy import deepcopy
from datetime import timedelta

from scripts.public_seated_request_envelope import request_envelope, ts
from scripts.public_seated_request_feed import add_seated_requests, same_run_binding

PAGE = "/heartsaver.html"
PROFILE = "heartsaver-shipyard-v1"
COURSE = "209809"


def candidate_is_clear(proof, scope, calendar_snapshot, now, required_until, demand_time):
    """The server owns scope and calendar observations; never take them from a client."""
    if not isinstance(scope, dict) or scope.get("enabled") is not True:
        return False
    revision = scope.get("calendar_revision")
    keys = scope.get("required_source_keys")
    if (not isinstance(revision, str) or not revision or len(revision) > 128
        or not isinstance(keys, tuple) or not 1 <= len(keys) <= 10
        or any(not isinstance(k, str) or not k for k in keys) or len(set(keys)) != len(keys)
        or not isinstance(calendar_snapshot, list) or len(calendar_snapshot) != len(keys)):
        return False
    remaining = set(keys)
    start = ts(proof["consumption_start_at"])
    end = ts(proof["consumption_end_at"])
    for feed in calendar_snapshot:
        if not isinstance(feed, dict):
            return False
        key = feed.get("source_key")
        if not isinstance(key, str) or key not in remaining:
            return False
        remaining.remove(key)
        observed = ts(feed.get("observed_at"))
        expiry = ts(feed.get("valid_until"))
        lower = ts(feed.get("covers_from"))
        upper = ts(feed.get("covers_until"))
        intervals = feed.get("busy")
        if (not all((observed, expiry, lower, upper)) or feed.get("revision") != revision
            or feed.get("complete") is not True or not isinstance(intervals, list) or len(intervals) > 1000
            or not demand_time-timedelta(minutes=2) <= observed <= now
            or expiry < required_until or expiry > observed+timedelta(minutes=10)
            or lower > start or upper < end or upper <= lower):
            return False
        for interval in intervals:
            if not isinstance(interval, dict):
                return False
            a, b = ts(interval.get("start")), ts(interval.get("end"))
            if not a or not b or b <= a or (a < end and b > start):
                return False
    return not remaining


def build_guarded_preview(base, demand, now, course_policy, venue_policy, closures, *, scope, observations):
    """Return a candidate public projection or None to preserve the baseline exactly.

    Calendar observations are privately keyed by exact canonical session ID.
    Their details and IDs never enter the output. This preview is not a write.
    """
    if (not isinstance(base, dict) or base.get("publicPage") != "docs"+PAGE
        or not isinstance(demand, dict) or demand.get("seated_request_preview_profile") != PROFILE
        or not isinstance(observations, dict)):
        return None
    envelope = request_envelope(demand, now)
    demand_time, expiry = ts(demand.get("generated_at")), ts(base.get("validUntil"))
    if envelope is None or not demand_time or not expiry:
        return None
    required_until = min(expiry, demand_time+timedelta(minutes=5))
    if required_until <= now:
        return None
    accepted = {p["canonical_session_id"] for p in envelope["records"] if p["course_id"] == COURSE
                and candidate_is_clear(p, scope, observations.get(p["canonical_session_id"]),
                                       now, required_until, demand_time)}
    if not accepted:
        return None
    screened = deepcopy(demand)
    for row in screened["sessions"]:
        if row.get("canonical_session_id") not in accepted:
            row.pop("seated_request", None)
    binding = same_run_binding(base, screened, PAGE, course_policy, venue_policy, closures)
    return add_seated_requests(base, screened, now, PAGE, course_policy, venue_policy,
                               closures, binding=binding)

def project_private_freebusy(reply, configured_sources, *, revision, observed_at, valid_until,
                             covers_from, covers_until):
    """Translate one authenticated busy-only response in memory.

    Time bounds are the actual request arguments, not inferred from the
    returned busy intervals. Do not persist input or output to Git or logs.
    """
    if (not isinstance(configured_sources, dict) or not 1 <= len(configured_sources) <= 10
        or any(not isinstance(cid, str) or not cid or not isinstance(key, str) or not key
               for cid, key in configured_sources.items())
        or len(set(configured_sources.values())) != len(configured_sources)
        or not isinstance(reply, dict)):
        return None
    calendars = reply.get("calendars")
    if not isinstance(calendars, list) or len(calendars) != len(configured_sources):
        return None
    seen, projected = set(), []
    for calendar in calendars:
        if not isinstance(calendar, dict):
            return None
        cid, errors, windows = (calendar.get(k) for k in ("calendar_id", "errors", "busy"))
        if (not isinstance(cid, str) or cid not in configured_sources or cid in seen
            or errors not in (None, []) or not isinstance(windows, list) or len(windows) > 1000):
            return None
        seen.add(cid)
        busy = []
        for window in windows:
            if not isinstance(window, dict):
                return None
            start, end = ts(window.get("start")), ts(window.get("end"))
            if not start or not end or end <= start:
                return None
            busy.append({"start":window["start"],"end":window["end"]})
        projected.append({"source_key":configured_sources[cid],"revision":revision,"complete":True,
                          "observed_at":observed_at,"valid_until":valid_until,"covers_from":covers_from,
                          "covers_until":covers_until,"busy":busy})
    return sorted(projected, key=lambda item:item["source_key"])
