"""Default-off BLS Skills canonical seated overlay for the existing main refresh.

Input is the private, owner-authenticated canonical demand snapshot, after its
normal freshness validation. Never fetch or synthesize this evidence in browsers.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo

OFFICE = "Wilmington; Shipyard Blvd"
ROOM = ":: Wilmington; Shipyard Blvd - B"
INSTRUCTOR = "Brian Ennis"
ID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def overlay_bls_skills_seated(payload, private_demand, *, enabled=False, now=None):
    """Return input intact unless explicitly enabled, verified, BLS, and fresh."""
    if enabled is not True or payload.get("pageKey") != "bls":
        return payload
    guard = payload.get("liveAvailabilityGuard", {})
    if guard.get("enabled") is not True:
        return payload
    now = now or datetime.now(timezone.utc)
    try:
        if not 0 <= (now - _time(private_demand["generated_at"])).total_seconds() < 900:
            return payload
    except (TypeError, ValueError, KeyError, AttributeError):
        return payload
    selected = {}
    for o in private_demand.get("bls_skills_seated_offers", []):
        try:
            observed, expires, starts = map(_time, [o["generatedAt"], o["validUntil"], o["startsAt"]])
            sid = o["sourceSessionId"]
            eastern = starts.astimezone(ZoneInfo("America/New_York"))
            local = eastern.strftime("%Y-%m-%dT%H:%M")
            if not (o["courseNumber"] == "509474" and o["context"] == "bls-skills"
                    and o["offerType"] == "seated_class" and o["checkoutProof"] == "bls-skills-room-b.v1"
                    and o["resource"] == ROOM and o["instructor"] == INSTRUCTOR and ID.fullmatch(sid)
                    and observed <= now < expires <= observed + timedelta(minutes=15)
                    and now < starts <= now + timedelta(days=90) and o["localStart"] == local
                    and _time(o["endsAt"]) == starts + timedelta(minutes=45)
                    and _time(o["consumptionEndsAt"]) == starts + timedelta(minutes=60)):
                continue
            selected.setdefault(local, []).append((sid, starts, expires))
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    if not selected:
        return payload
    output = deepcopy(payload)
    dates, guard = output["dates"], output["liveAvailabilityGuard"]
    for local, exact in sorted(selected.items()):
        if len(exact) != 1:
            continue
        sid, starts, expires = exact[0]
        date, start = local.split("T")
        days = [d for d in dates if d["date"] == date]
        if len(days) > 1:
            continue
        if not days:
            day = {"date": date, "startTimes": []}
            dates.append(day)
        else:
            day = days[0]
        slots = [s for s in day["startTimes"] if s["startTime"] == start]
        if len(slots) > 1:
            continue
        if not slots:
            slot = {"startTime": start, "courses": []}
            day["startTimes"].append(slot)
        else:
            slot = slots[0]
        block = "seated:" + sid
        slot["courses"] = [c for c in slot["courses"] if str(c.get("courseId")) != "210549"]
        slot["courses"].append({
            "courseId": "210549", "courseName": "In-person Skills Session Only", "courseFamily": "BLS",
            "deliveryMode": "in-person", "offerType": "seated_class", "session_id": sid,
            "date": date, "startTime": start, "displayStartTime": starts.astimezone(ZoneInfo("America/New_York")).strftime("%-I:%M %p"),
            "durationMinutes": 45, "cleanupBufferMinutes": 15, "setupBufferMinutes": 0,
            "schedulerConsumptionMinutes": 60, "occupiedUntil": (starts + timedelta(hours=1)).isoformat(),
            "validUntil": expires.isoformat(), "location": OFFICE, "resource": OFFICE,
            "instructor": INSTRUCTOR, "availabilityBlockId": block, "publicSelectable": True,
            "authority": "native-bls-skills-seated.v1",
        })
        if date not in guard["renderedDates"]:
            guard["renderedDates"].append(date)
        if block not in guard["sourceBlocksUsed"]:
            guard["sourceBlocksUsed"].append(block)
        day["startTimes"].sort(key=lambda x: x["startTime"])
    dates.sort(key=lambda x: x["date"])
    counts = output.setdefault('counts', {})
    counts['publicSelectableDateCount'] = len(dates)
    counts['publicSelectableStartTimeCount'] = sum(len(day['startTimes']) for day in dates)
    counts['publicSelectableOfferCount'] = sum(len(slot['courses']) for day in dates for slot in day['startTimes'])
    return output


if __name__ == '__main__':
    now = datetime.fromisoformat('2026-12-26T04:35:00+00:00')
    payload = {'pageKey':'bls','dates':[],'liveAvailabilityGuard':{'enabled':True,'renderedDates':[],'sourceBlocksUsed':[]}}
    current = {'generated_at':'2026-12-26T04:34:00+00:00','bls_skills_seated_offers':[{
      'generatedAt':'2026-12-26T04:34:00+00:00','validUntil':'2026-12-26T04:39:00+00:00',
      'startsAt':'2027-01-08T19:30:00+00:00','endsAt':'2027-01-08T20:15:00+00:00','consumptionEndsAt':'2027-01-08T20:30:00+00:00',
      'sourceSessionId':'10000000-0000-4000-8000-000000000003','localStart':'2027-01-08T14:30','courseNumber':'509474',
      'context':'bls-skills','offerType':'seated_class','checkoutProof':'bls-skills-room-b.v1',
      'resource':ROOM,'instructor':INSTRUCTOR}]}
    assert overlay_bls_skills_seated(payload,current,now=now) is payload
    result=overlay_bls_skills_seated(payload,current,enabled=True,now=now)
    assert result['dates'][0]['startTimes'][0]['courses'][0]['courseId']=='210549'
    assert overlay_bls_skills_seated(payload,current,enabled=True,now=now+timedelta(minutes=6)) is payload
    assert overlay_bls_skills_seated({**payload,'pageKey':'arc'},current,enabled=True,now=now)['dates']==[]
    assert not payload['dates']
    print('PASS overlay off, BLS-only, fresh canonical seat, expired lease and input immutability')
