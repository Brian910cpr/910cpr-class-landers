"""Reduce private, verified LanderWare evidence to public group instructor starts.

The scheduled producer must supply COMPLETE, same-instructor coverage and
occupancy from the canonical calendars and roster/hold source. Do not run
against published individual start times, raw free/busy, or request preferences.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

UTC = timezone.utc
MAX_LEASE = timedelta(minutes=10)
PROFILE_PATH = Path(__file__).resolve().parents[1] / "data/config/group_scheduling_profiles.json"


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


def load_group_profiles():
    config = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    if config["schemaVersion"] != "group-scheduling-profiles.v1":
        raise ValueError("unrecognized group profile configuration")
    return config


def public_instructor_windows(candidates, now):
    now = now.astimezone(UTC) if now.utcoffset() is not None else None
    if now is None:
        raise ValueError("now requires an offset")
    published = now.replace(second=0, microsecond=0)
    lease = published + MAX_LEASE
    cfg = load_group_profiles()
    profiles = {p["key"]: p for p in cfg["profiles"]}
    lead = timedelta(minutes=cfg["bufferBeforeMinutes"])
    after = timedelta(minutes=cfg["bufferAfterMinutes"])
    minimum = timedelta(minutes=cfg["minimumWindowMinutes"])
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
            profile = profiles[row["profile_key"]]
            setting = row["setting"]
            if setting not in {"facility", "bus"}:
                raise ValueError("unverified onsite setting")
            max_count = cfg["mobileClassroomMaxParticipants"] if setting == "bus" else cfg["standardMaxParticipants"]
            if (program.strip().casefold() not in {value.casefold() for value in profile["requestLabels"]} or
                    minutes != profile["durationMinutes"] or count > max_count or
                    row["availability_source"] != profile["windowSource"]):
                raise ValueError("approved group profile mismatch")
            course_keys = profile["canonicalCourseKeys"]
            if course_keys:
                if row["canonical_course_key"] not in course_keys:
                    raise ValueError("verified native course mapping required")
            elif profile["credential"] != "non-certifying" or row.get("native_group_program_key") != profile["key"]:
                raise ValueError("verified native non-certifying program required")
            start = at_minute(parse(row["start"]))
            left = start - lead
            right = max(left + minimum, start + timedelta(minutes=minutes) + after)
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
            entry = dict(program=program.strip(),start=as_wire(start),windowStart=as_wire(left),windowEnd=as_wire(right),durationMinutes=minutes,maxPeople=count,setting=setting)
            ident = (entry["program"].casefold(),entry["start"],setting)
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
