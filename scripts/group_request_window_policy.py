"""Private group-window calculation. Never publishes slots by itself."""
from datetime import datetime, timedelta


def assess_group_window(
    start: datetime, blockers: list[dict], *, onsite: bool, request: bool,
    class_window_minutes: int = 180, onsite_lead_minutes: int = 90,
) -> dict:
    """Use only already-scoped, verified instructor/resource blockers.

    Only a trusted explicit kind can make a CFA pickup soft. Request-only
    candidates must not be consumed by a confirmation or payment path.
    """
    if start.utcoffset() is None or class_window_minutes < 1 or onsite_lead_minutes < 0:
        raise ValueError("invalid group window")
    end = start + timedelta(minutes=class_window_minutes)
    lead_start = start - timedelta(minutes=onsite_lead_minutes if onsite else 0)
    pickup = hard = False
    for block in blockers:
        left, right = block["start"], block["end"]
        if left.utcoffset() is None or right.utcoffset() is None or left >= right:
            raise ValueError("invalid occupied interval")
        if lead_start >= right or end <= left:
            continue
        if block.get("kind") == "cfa_pickup":
            pickup = True
        else:
            hard = True
    if hard or (pickup and not request):
        return {"status": "blocked", "start": start, "end": end}
    return {"status": "request_only" if request else "clear",
            "start": start, "end": end}
