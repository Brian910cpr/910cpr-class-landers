"""Render only verified, public LanderWare offers for reception.

Consumers must still open the registration link: subscription caches and
concurrent checkouts can make a calendar entry stale.
"""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import parse_qsl, urlsplit

UTC = timezone.utc
PUBLIC_LOCATIONS = {"Wilmington; Shipyard Blvd", "Wilmington, Shipyard Blvd", "4018 Shipyard Blvd"}


def _instant(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(UTC) if dt.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def _safe_link(value):
    if not isinstance(value, str) or len(value) > 260 or any(c.isspace() for c in value):
        return False
    try:
        url = urlsplit(value)
        params = parse_qsl(url.query, strict_parsing=True)
        return (url.scheme == "https" and url.netloc == "www.910cpr.com"
                and url.path == "/register/" and not url.fragment
                and len(params) == 1 and params[0][0] == "session"
                and params[0][1].isascii() and params[0][1].isdigit())
    except ValueError:
        return False


def _escape(value):
    return (value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n"))


def _fold(line):
    chunks = []
    while line:
        width = 75 if not chunks else 74
        end = 0
        for i, char in enumerate(line):
            width -= len(char.encode("utf-8"))
            if width < 0:
                break
            end = i + 1
        chunks.append(("" if not chunks else " ") + line[:end])
        line = line[end:]
    return "\r\n".join(chunks)


def build_reception_feed(verified_offers, course_labels, now):
    """Input must be from a live checkout admission check, not selector candidates.

    Each normalized row needs explicit public visibility and fresh exact-route
    proof, with current remaining capacity. Only catalog labels are emitted.
    Missing/stale data never turns into an offer. This initial allowlist handles
    numeric native session links only, not requests or inferred availability.
    """
    if now.tzinfo is None:
        raise ValueError("timezone-aware clock required")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             "PRODID:-//910CPR//LanderWare Reception Offers//EN",
             "X-WR-CALNAME:910CPR Class Offers",
             "X-WR-CALDESC:Verify the live registration page before quoting availability."]
    stamp = lambda instant: instant.strftime("%Y%m%dT%H%M%SZ")
    seen = set()
    events = []
    for offer in verified_offers:
        if not isinstance(offer, dict):
            continue
        capacity = offer.get("remaining_capacity")
        start, end = _instant(offer.get("start_at")), _instant(offer.get("end_at"))
        checked, expiry = _instant(offer.get("checked_at")), _instant(offer.get("expires_at"))
        if not all((start, end, checked, expiry)):
            continue
        if not (now < start < end and checked <= now < expiry
                and now - checked <= timedelta(minutes=15)):
            continue
        if not (offer.get("visibility") == "public" and offer.get("bookable") is True
                and type(capacity) is int and capacity > 0):
            continue
        course_id, link, location = offer.get("course_id"), offer.get("registration_url"), offer.get("location")
        if not isinstance(course_id, str) or not _safe_link(link) or not isinstance(location, str) or location not in PUBLIC_LOCATIONS:
            continue
        label = course_labels.get(course_id)
        if not isinstance(label, str) or not label.strip() or any(ord(c) < 32 for c in label):
            continue
        key = (course_id, start, location, link)
        if key in seen:
            continue
        seen.add(key)
        uid = sha256("|".join((course_id, start.isoformat(), location, link)).encode()).hexdigest()
        events.append((start, uid, [f"UID:{uid}@offers.910cpr.com", f"DTSTAMP:{stamp(now.astimezone(UTC))}",
                       f"DTSTART:{stamp(start)}", f"DTEND:{stamp(end)}", f"SUMMARY:OFFER: {_escape(label)}",
                       f"LOCATION:{_escape(location)}", f"URL:{link}", "TRANSP:TRANSPARENT", "STATUS:TENTATIVE", "CATEGORIES:CLASS OFFER",
                       "DESCRIPTION:Check the live registration page before offering this time."]))
    for _, _, event in sorted(events):
        lines.extend(["BEGIN:VEVENT", *event, "END:VEVENT"])
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
