"""Reduce private, verified LanderWare evidence to public group instructor starts.

The scheduled producer must supply COMPLETE, same-instructor coverage and
occupancy from the canonical calendars and roster/hold source. Do not run
against published individual start times, raw free/busy, or request preferences.
"""
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
HOUR = timedelta(hours=1)
MAX_LEASE = timedelta(minutes=10)


def parse(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("timestamp requires an offset")
    return stamp.astimezone(UTC)


def at_minute(value):
    if value.second or value.microsecond:
        raise ValueError("start must be on a minute boundary")
    return value


def as_wire(value):
    return at_minute(value).strftime("%Y-%m-%dT%H:%M:00Z")


def public_instructor_windows(candidates, now):
    now = now.astimezone(UTC) if now.utcoffset() is not None else None
    if now is None:
        raise ValueError("now requires an offset")
    published = now.replace(second=0, microsecond=0)
    lease = published + MAX_LEASE
    accepted = {}
    for row in candidates:
        try:
            for flag in ("eligible_for_group", "instructor_qualified", "calendar_complete", "commitments_complete", "onsite_policy_clear"):
                if row.get(flag) is not True:
                    raise ValueError("missing required scope proof")
            instructor = row["instructor"]
            if not isinstance(instructor, str) or not instructor.strip() or row["coverage"]["instructor"] != instructor:
                raise ValueError("coverage must identify the same instructor")
            program = row["program"]
            minutes, count = row["duration_minutes"], row["max_people"]
            if not isinstance(program, str) or not 0 < len(program.strip()) <= 200 or not (type(minutes) is int and 1 <= minutes <= 600 and type(count) is int and 1 <= count <= 10000):
                raise ValueError("missing exact program, duration, or capacity")
            start = at_minute(parse(row["start"]))
            left = start - HOUR
            right = start + timedelta(minutes=max(minutes, 120)) + HOUR
            proof = row["coverage"]
            observed, expires = parse(proof["observed_at"]), parse(proof["valid_until"])
            until = min(expires, observed + MAX_LEASE).replace(second=0,microsecond=0)
            if not (observed <= now < until and left > now and parse(proof["start"]) <= left < right <= parse(proof["end"])):
                raise ValueError("stale or incomplete availability")
            for block in row["blockers"]:
                begin, end = parse(block["start"]), parse(block["end"])
                if end <= begin or begin < right and end > left:
                    # A pickup can be soft for a manual request, never in live availability.
                    raise ValueError("busy or incomplete occupancy")
            entry = dict(program=program.strip(),start=as_wire(start),windowStart=as_wire(left),windowEnd=as_wire(right),durationMinutes=minutes,maxPeople=count)
            ident = (entry["program"].casefold(),entry["start"])
            accepted.setdefault(ident, []).append((entry, until))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    choices = [max(same, key=lambda x:(x[0]["durationMinutes"],x[0]["maxPeople"],x[1])) for same in accepted.values()]
    choices.sort(key=lambda x:(x[0]["start"],x[0]["program"],x[0]["durationMinutes"]))
    choices = choices[:1500]
    if choices:
        lease = min(lease, *(until for _,until in choices))
    return dict(schemaVersion="group-instructor-windows.v1",publishedAt=as_wire(published),
                validUntil=as_wire(lease),windows=[entry for entry,_ in choices])
