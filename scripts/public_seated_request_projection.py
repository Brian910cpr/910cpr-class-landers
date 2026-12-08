"""Optional calendar projection for proven seated requests; never admits payment."""
from zoneinfo import ZoneInfo
from hashlib import sha256
import json
from scripts.public_seated_request_envelope import request_envelope, ts

ZONE = ZoneInfo("America/New_York")
FAMILIES = {
    "/bls.html": {"BLS"}, "/heartsaver.html": {"HEARTSAVER"},
    "/acls.html": {"ACLS"}, "/pals.html": {"PALS"},
    "/arc.html": {"ARC"}, "/hsi.html": {"HSI", "BLS"},
    "/family-cpr.html": {"HEARTSAVER"},
}


def project_seated_requests(demand, now, page, course_policy, venue_policy):
    """Return public request choices from a trusted canonical envelope.

    Policies are caller-supplied, verified and scoped to this publication.
    The caller still must merge this result without downgrading existing
    payment/skills options and apply remaining room/closure checks.
    """
    candidates = request_envelope(demand, now)
    families = FAMILIES.get(page)
    if candidates is None or not families:
        return None
    seen, offers = set(), []
    for row in candidates["records"]:
        course = course_policy.get(row["course_id"], {})
        venue = venue_policy.get(row["location_id"])
        if (course.get("page") != page or course.get("family") not in families
            or not course.get("name") or venue not in ("Wilmington; Shipyard Blvd", ":: Wilmington; Shipyard Blvd")):
            continue
        start, end = (ts(row[k]) for k in ("start_at", "end_at"))
        local_start = start.astimezone(ZONE)
        used_start, used_end = (ts(row[k]) for k in ("consumption_start_at", "consumption_end_at"))
        day, time = local_start.date().isoformat(), local_start.strftime("%H:%M")
        key = (day, time, row["course_id"], venue.removeprefix(":: "))
        if key in seen:
            return None
        seen.add(key)
        duration = (end - start).total_seconds() / 60
        occupied = (used_end - start).total_seconds() / 60
        if start.second or start.microsecond or not duration.is_integer() or not occupied.is_integer():
            return None
        # Public rendering key only; never expose or encode the internal session UUID.
        public_key = [page, day, time, row["course_id"], venue.removeprefix(":: ")]
        block_id = "seated:request-" + sha256(json.dumps(public_key, separators=(",", ":")).encode("utf-8")).hexdigest()
        offers.append({
            "date":day, "startTime":time, "courseId":row["course_id"],
            "courseName":course["name"], "courseFamily":course["family"],
            "durationMinutes":int(duration), "schedulerConsumptionMinutes":int(occupied),
            "occupiedFrom":used_start.isoformat(), "occupiedUntil":used_end.isoformat(),
            "location":venue, "instructor":row["lead_instructor_name"], "offerType":"seated_class",
            "availabilityBlockId":block_id,
            "publicSelectable":True, "publicVisible":True, "registrationStatus":"open",
        })
    return {"generatedAt":candidates["observedAt"],
            "requestOnlyOffers":sorted(offers,key=lambda o:(o["date"],o["startTime"],o["courseId"]))}
