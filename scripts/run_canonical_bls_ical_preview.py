"""Read exact hosted refresh artifacts; report counts without writing any files."""
import re
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from datetime import timedelta
from collections import Counter
from hashlib import sha256
from publish_landerware_ical import build_ical

def aware(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


BLS = {"aha-bls-provider":"AHA BLS Provider", "aha-bls-provider-renewal":"AHA BLS Provider Renewal"}
VENUE = "Wilmington; Shipyard Blvd"


def append_public_bls_dates(baseline, demand, now, *, shipyard_id):
    """Only add verified, explicitly public, seated canonical BLS class times.

    Existing admin/ICS rows are not changed. This supplements schedule
    visibility only; it carries no signup URL, seat count or checkout claims.
    """
    observed = aware(demand.get("generated_at"))
    rows, existing = demand.get("sessions"), baseline.get("sessions")
    if (demand.get("schema_version") != "910cpr-canonical-scheduling-demand.v1" or not observed
        or not timedelta(0) <= now-observed < timedelta(minutes=5)
        or not isinstance(rows,list) or not isinstance(existing,list) or not shipyard_id
        or any(not isinstance(r,dict) for r in rows + existing)):
        return None
    identities = Counter(row.get("canonical_session_id") for row in rows
                         if isinstance(row.get("canonical_session_id"),str))
    at_existing = {aware(row.get("start_at")) for row in existing}
    candidates = []
    for row in rows:
        start, end = aware(row.get("start_at")), aware(row.get("end_at"))
        ident = row.get("canonical_session_id")
        title = BLS.get(row.get("course_key"))
        count = row.get("active_registration_count")
        if (not start or not end or not now < start < end or start in at_existing or not title
            or not isinstance(ident,str) or not ident or identities[ident] != 1
            or row.get("location_id") != shipyard_id or not row.get("lead_instructor_id")
            or row.get("session_status") != "scheduled" or row.get("visibility") != "public"
            or row.get("registration_status") != "open" or row.get("registration_backend") != "landerware"
            or row.get("workspace_projection_status") != "current" or row.get("count_available") is not True
            or row.get("demand_basis") != "canonical_active_registrations"
            or type(count) is not int or count < 1):
            continue
        key = sha256(json.dumps([start.timestamp(), title, VENUE]).encode()).hexdigest()[:28]
        candidates.append((start,dict(start_at=start.isoformat(),end_at=end.isoformat(),course_name=title,
                                      location_name=VENUE, source="landerware",session_id="public-bls-"+key)))
    starts=Counter(start for start,_ in candidates)
    return {**baseline, "sessions": [*existing,*[row for start,row in candidates if starts[start]==1]]}


def verified_same_run_projection(baseline, demand, fetch_status, now, *, shipyard_id):
    """Run the supplement only for a successful, freshly bound protected fetch."""
    if not isinstance(fetch_status, dict) or fetch_status.get("schema_version") != "910cpr-canonical-demand-fetch-status.v1" or fetch_status.get("success") is not True:
        return None
    snap_at, began, base_at = (aware(x) for x in (demand.get("generated_at"),
                                 fetch_status.get("observed_at"),baseline.get("generated_at")))
    if not (snap_at and began and base_at and began <= base_at <= now and snap_at <= base_at
            and timedelta(0) <= now - began < timedelta(minutes=5)):
        return None
    if fetch_status.get("source_generated_at") != demand.get("generated_at"):
        return None
    sessions = demand.get("sessions")
    if not isinstance(sessions,list) or type(fetch_status.get("session_count")) is not int or fetch_status["session_count"] != len(sessions):
        return None
    material = {k:v for k,v in demand.items() if k != "generated_at"}
    stable = sha256(json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest()
    if fetch_status.get("stable_hash") != stable:
        return None
    return append_public_bls_dates(baseline, demand, now, shipyard_id=shipyard_id)
EVENT = re.compile(r"^BEGIN:VEVENT\n.*?^END:VEVENT$", re.M | re.S)
ALLOWED_NEW = {"BEGIN","END","UID","DTSTAMP","DTSTART","DTEND","SUMMARY","LOCATION","DESCRIPTION","STATUS"}


def index_events(payload):
    result = {}
    for block in EVENT.findall(payload.replace("\r\n","\n")):
        uids = [line[4:] for line in block.splitlines() if line.startswith("UID:")]
        if len(uids) != 1 or not uids[0] or uids[0] in result:
            return None
        result[uids[0]] = block
    return result


def preview_report(baseline, demand, status, now, *, shipyard_id, build_ical):
    merged = verified_same_run_projection(baseline,demand,status,now,shipyard_id=shipyard_id)
    if merged is None:
        return {"status":"unverified_source"}
    before, after = (index_events(build_ical(x)) for x in (baseline,merged))
    if before is None or after is None or any(after.get(k)!=v for k,v in before.items()):
        return {"status":"existing_events_changed"}
    added = [v for k,v in after.items() if k not in before]
    if len(added) != len(merged["sessions"])-len(baseline["sessions"]):
        return {"status":"rendered_count_mismatch"}
    for event in added:
        fields = {line.split(":",1)[0] for line in event.splitlines()}
        if not fields <= ALLOWED_NEW or "STATUS:CONFIRMED" not in event.splitlines():
            return {"status":"unapproved_public_fields"}
    return {"status":"preview_only", "events_preserved":len(before), "public_bls_additions":len(added)}

ROOT=Path(__file__).resolve().parents[1]
FILES=("docs/data/admin_schedule.json","data/runtime/canonical_scheduling_demand.json",
       "debug/status/canonical_scheduling_demand_fetch.json")


def hosted_run(root, now, approved_venue):
    if not approved_venue:
        return {"status":"venue_not_configured"}
    try:
        docs=[json.loads((root/p).read_text(encoding="utf-8")) for p in FILES]
    except (OSError, ValueError):
        return {"status":"protected_source_unavailable"}
    if any(not isinstance(d,dict) for d in docs):
        return {"status":"invalid_protected_source"}
    return preview_report(*docs,now,shipyard_id=approved_venue,build_ical=build_ical)


def main():
    report=hosted_run(ROOT,datetime.now(timezone.utc),os.environ.get("LW_APPROVED_SHIPYARD_PREVIEW_ID"))
    print(json.dumps(report,sort_keys=True))
    return 0 if report.get("status")=="preview_only" else 1


if __name__=="__main__":
    raise SystemExit(main())
