"""Opt-in, BLS-only checkout overlay for the existing selector calculation.

Do not attach legacy appointment IDs or expose edge/source session identifiers.
Retain request-only behavior when independent first-party evidence is missing.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

SCOPE = "brian-shipyard-b.v1"
AUTHORITY = "native-full-course.v2"
COURSES = {"209806", "359474"}
PERSON = "Brian Ennis"
INTERNAL_ROOM = ":: Wilmington; Shipyard Blvd - B"
INTERNAL_VENUE = ":: Wilmington; Shipyard Blvd"
VENUE = "Wilmington; Shipyard Blvd"
SOURCE = "brian_do_not_schedule"
ET = ZoneInfo("America/New_York")
LEASE = timedelta(minutes=15)


def stamp(value):
    when = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise ValueError("timestamp_requires_timezone")
    return when.astimezone(timezone.utc)


def active(root):
    path = root / "data/config/native_publication_scope.json"
    if not path.exists():
        return False
    config = json.loads(path.read_text(encoding="utf-8"))
    return (isinstance(config, dict) and config.get("schemaVersion") == "native-publication-scope.v1"
            and config.get("scopeId") == SCOPE and config.get("enabled") is True)


def identity(course, start):
    raw = "|".join((SCOPE, course, stamp(start).isoformat(), PERSON, INTERNAL_ROOM, "120", "150"))
    return "native-full:" + sha256(raw.encode()).hexdigest()


def destination(course, date, time):
    return "/register/checkout/?" + urlencode(dict(course=course, date=date, startTime=time,
                                                   instructor=PERSON, location=VENUE))


def qualify_window(window, matched, ws, we, now):
    """Keep only a time-bounded original Google evidence record for this exact window."""
    source = window.get("source_live_availability_block") or {}
    if (window.get("instructor_name") != PERSON or window.get("person_id") != "instructor_24057895173"
            or source.get("sourceCalendarId") != SOURCE or not window.get("approved_inverse_generated")
            or not source.get("sourceType") == "inverse_google_calendar"):
        return None
    original = []
    try:
        for proof in matched:
            if (proof.get("source") != "configured_calendar_exports" or
                    SOURCE not in proof.get("source_ids", []) or proof.get("location") != INTERNAL_ROOM):
                continue
            obs, expires = stamp(proof["observed_at"]), stamp(proof["valid_until"])
            if (obs <= now < expires <= obs + LEASE and stamp(proof["start"]) <= ws
                    and we <= stamp(proof["end"])):
                original.append((obs, expires))
    except (KeyError, TypeError, ValueError):
        return None
    return (min(o for o, _ in original).isoformat(),
            min(v for _, v in original).isoformat()) if original else None


def offer_fields(candidate, report, window, canonical_observed, now):
    """Envelope an already accepted exact Room B candidate; none on any missing evidence."""
    try:
        if (candidate not in report.get("accepted", []) or candidate.get("course") not in COURSES
                or candidate.get("instructor") != PERSON or candidate.get("location") != INTERNAL_ROOM
                or candidate.get("source_ids") != [] or candidate.get("mode") == "barnacle"
                or window.get("location_name") != INTERNAL_VENUE or window.get("public_location_allowed") is not True
                or not report.get("availability_window") or not report.get("native_bls_google_proof")):
            return None
        now, canonical = stamp(now), stamp(canonical_observed)
        seen, expiry = map(stamp, report["native_bls_google_proof"])
        start, instruction, end = (stamp(candidate[k]) for k in ("start", "instruction_end", "end"))
        observed = min(seen, canonical)
        lease = min(expiry, observed + LEASE, stamp(report["valid_until"]))
        if (not max(seen, canonical) <= now < lease <= observed + LEASE
                or not now + timedelta(hours=24) <= start <= now + timedelta(days=90)
                or instruction-start != timedelta(minutes=120) or end-start != timedelta(minutes=150)
                or candidate.get("duration_minutes") != 150):
            return None
        local = start.astimezone(ET)
        if local.minute % 15 or local.second or local.microsecond:
            return None
        date, time = local.date().isoformat(), local.strftime("%H:%M")
        return dict(authority=AUTHORITY, nativeScopeId=SCOPE, selectionId=identity(candidate["course"], start),
                    registrationUrl=destination(candidate["course"], date, time),
                    validUntil=lease.isoformat(), proofObservedAt=observed.isoformat(),
                    sourceSessionIds=[], publicSelectable=True)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def verify_public_offer(course, payload, page_key, date, time):
    """Strict compact-DTO contract; private attachment identities may not leak."""
    try:
        code = str(course["courseId"])
        start = datetime.fromisoformat(date+"T"+time).replace(tzinfo=ET)
        now = stamp(payload["generatedAt"])
        proof, lease = stamp(course["proofObservedAt"]), stamp(course["validUntil"])
        guard = payload["liveAvailabilityGuard"]
        expected_url = destination(code, date, time)
        return (page_key == "bls" and code in COURSES and course.get("instructor") == PERSON
                and course.get("authority") == AUTHORITY and course.get("nativeScopeId") == SCOPE
                and course.get("selectionId") == identity(code,start) and course.get("publicSelectable") is True
                and course.get("sourceSessionIds") == [] and course.get("offerType") == "dynamic_appointment"
                and course.get("scheduleRole") == "open_day" and course.get("location") == course.get("resource") == VENUE
                and course.get("date") == date and course.get("startTime") == time
                and course.get("durationMinutes") == 120 and course.get("schedulerConsumptionMinutes") == 150
                and course.get("cleanupBufferMinutes") == 30 and course.get("setupBufferMinutes") == 0
                and stamp(course["occupiedUntil"]) == stamp(start) + timedelta(minutes=150)
                and proof <= now < lease <= min(proof+LEASE, stamp(payload["validUntil"]))
                and now + timedelta(hours=24) <= stamp(start) <= now + timedelta(days=90)
                and course.get("registrationUrl") == course.get("appointmentUrl") == expected_url
                and not any(k in course for k in ("appointmentDayId", "matchedContainerId", "edgeIds"))
                and guard.get("enabled") is True and date in guard.get("renderedDates", [])
                and course.get("availabilityBlockId") in guard.get("sourceBlocksUsed", []))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
