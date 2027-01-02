from __future__ import annotations

import html
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from scripts.block_start_time_selector import (
    ROOT,
    apply_final_live_availability_guard,
    build_block_schedule_page,
    build_bls_pilot_schedule,
    load_block_schedule_page_configs,
)
from scripts.ensure_analytics_tags import ATTRIBUTION_SCRIPT_SNIPPET, GTM_HEAD_SNIPPET, GTM_NOSCRIPT_SNIPPET
from scripts.static_public_inventory_projection import render_from_schedule
from scripts.family_course_art import asset_url, hero_markup
from scripts.inject_global_theme_assets import THEME_TAGS
from scripts.class_registration_routing import public_location_display


REPORT_JSON_PATH = ROOT / "data" / "audit" / "bls_block_schedule_pilot.json"
REPORT_MD_PATH = ROOT / "data" / "audit" / "bls_block_schedule_pilot_report.md"
HTML_PATH = ROOT / "docs" / "bls-schedule.html"
COURSE_DESCRIPTIONS_PATH = ROOT / "data" / "content" / "course_descriptions.json"
SELECTOR_AVAILABILITY_DIR = ROOT / "docs" / "data" / "block-selector-availability"
PUBLIC_SCHEDULE_PATH = ROOT / "docs" / "data" / "schedule_future.json"
PUBLIC_TZ = ZoneInfo("America/New_York")


def selector_registration_capabilities() -> dict[str, Any]:
    """Expose only approved native identities and the existing safe public venue label."""
    source = ROOT / "data/config/native_class_checkout_capabilities.json"
    rows = json.loads(source.read_text(encoding="utf8")).get("sessions", {})
    result = {}
    for sid, row in rows.items():
        start = datetime.fromisoformat(row["starts_at"]).astimezone(PUBLIC_TZ)
        result[str(sid)] = dict(courseId=str(row["course_id"]), date=start.date().isoformat(),
            startTime=start.strftime("%H:%M"), location=public_location_display(row["location"]))
    return {"sessions": result}


def selector_registration_action_script(page_path: str) -> str:
    return f'''        const registrationContext = {{date:selectedDate, startTime:slot.startTime, ...currentPublicationOptions()}};
        const action = ResolvedSelectorAvailability.registrationAction(course, registrationContext, nativeClassCapabilities);
        if (action.href) link.href = action.href;
        link.textContent = action.label;
        const requestNotice = document.createElement('p');
        if (action.mode === 'schedule-preview' || (action.mode === 'schedule-view' && course.offerType !== 'seated_class')) {{
          link.classList.remove('register-link');
          const cue = document.createElement('div');
          cue.className = 'schedule-cue';
          cue.textContent = 'Possible start time';
          summary.prepend(cue);
        }}
        if (action.mode === 'schedule-email-request' || action.mode === 'schedule-preview') {{
          link.className = 'session-request-cta';
        }}
        if (requestNotice) {{
          requestNotice.className = 'registration-request-notice';
          requestNotice.textContent = action.notice;
        }}'''


def load_course_descriptions() -> dict[str, dict[str, Any]]:
    if not COURSE_DESCRIPTIONS_PATH.exists():
        return {}
    payload = json.loads(COURSE_DESCRIPTIONS_PATH.read_text(encoding="utf-8"))
    courses = payload.get("courses", {}) if isinstance(payload, dict) else {}
    return {str(course_id): course for course_id, course in courses.items() if isinstance(course, dict)}


def selector_availability_path(page_key: str) -> Path:
    safe_key = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in str(page_key or "selector"))
    return SELECTOR_AVAILABILITY_DIR / f"{safe_key}.json"


def public_layered_landscape(payload: dict[str, Any]) -> dict[str, Any]:
    """Public selector geometry contains only public-eligible sources.

    Nonpublic appointment intervals are needed in the internal conflict
    calculation, but their exact times and derived block geometry must never
    be serialized into a customer-readable availability feed. The visible
    start-time offers already reflect the internal hard occupancy checks.
    """
    calculation = payload.get("layeredDiagnostics") or {}
    sources = []
    for source in calculation.get("projected_sources", []):
        if source.get("visibility") != "public" or source.get("public_direct_booking") is False:
            continue
        count = source.get("active_registration_count")
        known_count = source.get("count_available") is True
        proven = (source.get("operational_has_active_seat") is True
                  or (known_count and type(count) is int and count > 0))
        sources.append({
            "role": "anchor" if proven else "blocking",
            "start": source.get("start"), "end": source.get("end"),
            "courseId": source.get("course_id"),
            "resource": (public_location_display(source.get("resource"))
                         if source.get("resource") else None),
            "countAvailable": known_count,
            "registeredCount": count if known_count else None,
        })
    # Reports include private and unknown blocks; no anonymous exact interval
    # is safe to publish. Internal diagnostics retain their original geometry.
    return {"schemaVersion": "public-layered-landscape.v1", "sources": sources,
            "occupiedBlocks": [], "offersAreAlternatives": True,
            "availabilityIsNotAClass": True}


def public_reconciliation_issues(issues: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Keep date-scoped coverage alarms, never expose private travel/staff details.

    Full reasons, named rooms, instructors and precise unavailable intervals stay
    in restricted operational diagnostics. Only coarse reason categories and dates
    belong in a customer-accessible selector JSON feed.
    """
    safe = []
    for issue in issues:
        if not isinstance(issue, dict):
            safe.append({"reason": "availability_coverage_unknown"})
            continue
        raw_reason = str(issue.get("reason") or "")
        code = ("missing_directional_travel_rule"
                if raw_reason.lower().startswith("missing directional travel rule")
                else "availability_coverage_unknown")
        row = {"reason": code}
        start = issue.get("start")
        if isinstance(start, str) and len(start) >= 10:
            day = start[:10]
            if (day[4:5] == "-" and day[7:8] == "-"
                    and (day[:4] + day[5:7] + day[8:10]).isdigit()):
                row["start"] = day
        safe.append(row)
    return safe


def public_selector_availability_payload(payload: dict[str, Any]) -> dict[str, Any]:
    # The public observer needs the actual publisher policy to distinguish a
    # legitimate lead-time cutoff from unexplained missing inventory. Do not
    # infer a policy from zero offers or expose the unrestricted input config.
    lead_hours = payload.get("minimumLeadHours")
    published_lead_hours = (
        lead_hours if type(lead_hours) is int and 0 <= lead_hours <= 24 * 365 else None
    )
    compact_dates: list[dict[str, Any]] = []
    for day in payload.get("dates", []):
        compact_slots: list[dict[str, Any]] = []
        for slot in day.get("startTimes", []):
            compact_courses: list[dict[str, Any]] = []
            for course in slot.get("courses", []):
                compact_course = {
                    "courseId": course.get("courseId"),
                    **({"publicSelectable": course.get("publicSelectable")} if course.get("courseId") == "509474" else {}),
                    "courseName": course.get("courseName"),
                    "courseFamily": course.get("courseFamily"),
                    "deliveryMode": course.get("deliveryMode"),
                    "displayStartTime": course.get("displayStartTime") or slot.get("displayStartTime"),
                    "durationMinutes": course.get("durationMinutes"),
                    "schedulerConsumptionMinutes": course.get("schedulerConsumptionMinutes"),
                    "appointmentDayId": course.get("appointmentDayId"),
                    "appointmentUrl": course.get("appointmentUrl"),
                    "registrationUrl": course.get("registrationUrl") or course.get("appointmentUrl"),
                    "cleanupBufferMinutes": course.get("cleanupBufferMinutes"),
                    "setupBufferMinutes": course.get("setupBufferMinutes"),
                    "location": public_location_display(course.get("location")),
                    "availabilityBlockId": course.get("availabilityBlockId"),
                    "offerType": course.get("offerType") or "dynamic_appointment",
                    "scheduleRole": course.get("scheduleRole") or course.get("schedule_role"),
                    # Barnacle attachment IDs may refer to private appointments;
                    # publish a session ID only for a genuinely seated class.
                    "session_id": (course.get("checkoutSessionId") or course.get("session_id")
                                   if (course.get("offerType") or "dynamic_appointment") == "seated_class"
                                   else None),
                    "instructor": course.get("instructor"),
                    "schedulerConsumptionEnd": course.get("schedulerConsumptionEnd"),
                    "occupiedUntil": course.get("occupiedUntil"),
                    "resource": public_location_display(course.get("resource")) if course.get("resource") else None,
                    "validUntil": course.get("validUntil"),
                    "date": day.get("date"),
                    "startTime": slot.get("startTime"),
                }
                if (payload.get("pageKey") == "bls" and course.get("authority") == "native-full-course.v2"
                        and course.get("nativeScopeId") == "brian-shipyard-b.v1"
                        and course.get("sourceSessionIds") == []):
                    # Carry only the public lease envelope, never attachment/source identifiers.
                    for field in ("authority", "nativeScopeId", "selectionId", "proofObservedAt", "publicSelectable"):
                        compact_course[field] = course.get(field)
                    compact_course["sourceSessionIds"] = []
                if (payload.get("pageKey") == "bls" and course.get("courseId") == "210549"
                        and course.get("offerType") == "seated_class"
                        and course.get("authority") == "native-bls-skills-seated.v1"):
                    compact_course["authority"] = course["authority"]
                compact_courses.append({key: value for key, value in compact_course.items() if value not in (None, "")})
            if compact_courses:
                compact_slots.append({
                    "startTime": slot.get("startTime"),
                    "displayStartTime": slot.get("displayStartTime"),
                    "courses": compact_courses,
                })
        if compact_slots:
            compact_dates.append({
                "date": day.get("date"),
                "displayDate": day.get("displayDate"),
                "startTimes": compact_slots,
            })
    return {
        "schemaVersion": "selector-resolved-availability.v1",
        "schedulingModel": payload.get("schedulingModel"),
        "layeredLandscape": public_layered_landscape(payload),
        "generatedAt": payload.get("generatedAt"),
        "validUntil": payload.get("validUntil"),
        "pageKey": payload.get("pageKey"),
        "publicPage": payload.get("publicPage"),
        "minimumLeadHours": published_lead_hours,
        "sourceArtifacts": {
            "hotSyncCurrentOccupancy": "data/sessions_current.json",
            "publicScheduleFuture": "docs/data/schedule_future.json",
            "liveAvailabilitySnapshot": payload.get("inputFiles", {}).get("liveAvailabilitySnapshot"),
            "courseConsumptionRules": payload.get("inputFiles", {}).get("courseConsumptionRules"),
        },
        "authority": {
            "name": "block_start_time_selector.build_block_schedule_page",
            "description": (
                "Resolved selector availability generated server-side from the same Work Order 1B "
                "occupancy, conflict, course-consumption, public-location, and public-offer rules. "
                "Browsers consume this result and do not run an independent conflict engine."
            ),
        },
        "counts": payload.get("counts", {}),
        "liveAvailabilityGuard": payload.get("liveAvailabilityGuard", {}),
        "anchor_policy": payload.get("anchor_policy", {}),
        "synthesisBlockedDates": payload.get("synthesisBlockedDates", []),
        "occupiedDates": payload.get("occupiedDates", []),
        "reconciliationIssues": public_reconciliation_issues(payload.get("reconciliationIssues", [])),
        "dates": compact_dates,
    }


DEFAULT_COURSE_IMAGES = {
    "BLS": "/images/bls_general.png",
    "ACLS": "/images/acls_general.png",
    "PALS": "/images/pals_general.png",
    "Heartsaver": "/images/heartsaver_general.png",
    "HSI": "/images/Health_and_Safety_Institute_Logo.jpg",
    "ARC": "/images/ARCLTP.png",
}


DELIVERY_HELP = {
    "in-person": {
        "label": "IN-PERSON",
        "help": "Complete the entire course at our Wilmington training center.",
    },
    "skills-session": {
        "label": "ONLINE + SKILLS",
        "help": "Complete the online course first, then attend a shorter in-person skills session.",
    },
    "blended": {
        "label": "BLENDED",
        "help": "Complete assigned online coursework before the scheduled classroom session.",
    },
}


def delivery_label_for_config(value: Any) -> str:
    mode = str(value or "").strip().lower()
    if mode == "in-person":
        return "IN-PERSON"
    if mode in {"skills-session", "online-skills"}:
        return "ONLINE + SKILLS"
    if mode == "blended":
        return "BLENDED"
    return "COURSE"


def render_report(payload: dict[str, Any]) -> str:
    counts = payload["counts"]
    sample_offers = payload["offers"][:10]
    guard = payload.get("liveAvailabilityGuard", {})
    page_title = payload.get("pageConfig", {}).get("title") or "Block-Based Schedule Page"
    lines = [
        f"# {page_title}",
        "",
        "Local build artifact for a customer-facing block schedule page. Enrollware was not called, course IDs were not changed, and appointment URL behavior uses the existing URL builder.",
        "",
        "## Summary",
        "",
        f"- Availability source used: `{payload['availability_source_used']}`",
        f"- Availability fallback used: `{payload['availability_fallback_used']}`",
        f"- Horizon days: `{payload['horizonDays']}`",
        f"- Minimum lead hours: `{payload['minimumLeadHours']}`",
        f"- Whole block presented as class: `{payload['whole_block_presented_as_class']}`",
        f"- Public-selectable offers: `{counts['publicSelectableOfferCount']}`",
        f"- Public-selectable dates: `{counts['publicSelectableDateCount']}`",
        f"- Public-selectable start times: `{counts['publicSelectableStartTimeCount']}`",
        f"- Rejected course/start evaluations: `{counts.get('rejectedOfferCount', 0)}`",
        f"- Suppressed stale/orphaned offers: `{counts.get('suppressedStaleOrOrphanedOfferCount', 0)}`",
        "",
        "## Sample Public-Selectable URLs",
        "",
    ]
    if sample_offers:
        lines.extend(["| Date | Start | Course | appointmentDayId | URL |", "| --- | --- | --- | ---: | --- |"])
        for offer in sample_offers:
            lines.append(
                f"| {offer['date']} | {offer['displayStartTime']} | {offer['courseName']} "
                f"(`{offer['courseId']}`) | {offer.get('appointmentDayId') or 'not applicable'} | `{offer['appointmentUrl']}` |"
            )
    else:
        lines.append("- None")
    lines.extend(["", "## Top Rejection Reasons", ""])
    reasons = payload.get("rejectionReasonCounts", {})
    if reasons:
        lines.extend(f"- `{reason}`: {count}" for reason, count in list(reasons.items())[:20])
    else:
        lines.append("- None")
    lines.extend(["", "## Final Live Availability Guard", ""])
    lines.extend([
        f"- Enabled: `{guard.get('enabled') is True}`",
        f"- Rendered dates: `{', '.join(guard.get('renderedDates', [])) or 'none'}`",
        f"- Source blocks used: `{len(guard.get('sourceBlocksUsed', []))}`",
        f"- Suppressed available block dates: `{', '.join(guard.get('suppressedAvailableBlockDates', [])) or 'none'}`",
        f"- Suppressed stale/orphaned offer dates: `{', '.join(guard.get('suppressedDates', [])) or 'none'}`",
    ])
    lines.extend(["", "## Source Files", ""])
    lines.extend(f"- `{name}`: `{path}`" for name, path in payload["inputFiles"].items())
    return "\n".join(lines) + "\n"


def css() -> str:
    return """
    :root {
      color-scheme: light;
      --ink: #18212c;
      --muted: #647285;
      --line: #d8dee8;
      --surface: #ffffff;
      --band: #f5f7fa;
      --accent: #0a66a5;
      --accent-dark: #074f80;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: Arial, Helvetica, sans-serif;
      color: var(--ink);
      background: var(--surface);
      line-height: 1.45;
    }
    header, main, .selector-brand-bar { max-width: 1120px; margin: 0 auto; padding: 24px; }
    header { border-bottom: 1px solid var(--line); }
    .selector-brand-bar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 18px;
      padding-bottom: 8px;
    }
    .selector-brand-link {
      display: inline-flex;
      align-items: center;
      gap: 10px;
      color: var(--ink);
      font-size: 1.35rem;
      font-weight: 800;
      text-decoration: none;
    }
    .selector-brand-link img { width: auto; height: 44px; object-fit: contain; }
    .selector-header-phone {
      color: var(--accent-dark);
      font-size: clamp(1.1rem, 2.3vw, 1.55rem);
      font-weight: 850;
      text-decoration: none;
      white-space: nowrap;
    }
    .selector-header-phone:hover, .selector-header-phone:focus { text-decoration: underline; text-underline-offset: 4px; }
    .deep-link-anchor { position: relative; top: -8px; display: block; width: 0; height: 0; overflow: hidden; }
    h1 { margin: 0 0 8px; font-size: clamp(1.8rem, 3vw, 2.6rem); letter-spacing: 0; }
    h2 { margin: 0 0 12px; font-size: 1.25rem; letter-spacing: 0; }
    h3 { margin: 0 0 4px; font-size: 1rem; letter-spacing: 0; }
    p { margin: 0 0 12px; }
    .muted { color: var(--muted); }
    .page-subtitle {
      margin: 0 0 8px;
      color: var(--accent-dark);
      font-size: 1.12rem;
      font-weight: 800;
    }
    .back-link {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      margin-bottom: 14px;
      color: var(--accent-dark);
      font-weight: 800;
      text-decoration: none;
    }
    .back-link:hover,
    .back-link:focus {
      text-decoration: underline;
    }
    .bls-course-trail {
      display: flex;
      width: fit-content;
      max-width: 100%;
      min-width: 0;
      gap: .45em;
      overflow-x: auto;
      white-space: nowrap;
      font-size: clamp(.75rem, 3vw, .95rem);
      padding: 3px 2px;
    }
    .bls-course-trail a { color: inherit; text-underline-offset: .18em; }
    .bls-course-trail a:hover { text-decoration-thickness: 2px; }
    .bls-course-trail a:focus-visible { outline: 2px solid currentColor; outline-offset: 1px; }
    .bls-breadcrumb-bar {
      position: relative;
      display: flex;
      align-items: center;
      gap: 10px;
      width: fit-content;
      max-width: 100%;
      margin-bottom: 14px;
    }
    .bls-breadcrumb-bar .bls-course-trail { margin-bottom: 0; }
    .bls-course-trail:hover { text-decoration: none; }
    .bls-share { font-size: .82rem; }
    .bls-share-panel {
      position: absolute;
      inset-inline-start: 0;
      top: 100%;
      z-index: 4;
      width: min(370px, calc(100vw - 48px));
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 7px;
      background: var(--surface);
      color: var(--ink);
      box-shadow: 0 4px 12px #0003;
    }
    .bls-share-row { display: flex; gap: 6px; align-items: center; }
    .bls-share input {
      flex: 1 1 24ch;
      min-width: 0;
      padding: 5px 7px;
      border: 1px solid currentColor;
      border-radius: 5px;
      background: transparent;
      color: inherit;
      font: inherit;
    }
    .bls-share button {
      min-height: 32px;
      padding: 3px 8px;
      border-radius: 5px;
      white-space: nowrap;
      font: inherit;
    }
    @media (pointer: coarse) { .bls-share button { min-height: 44px; } }
    .page-heading-row {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(280px, 420px);
      gap: 18px;
      align-items: end;
    }
    .family-hero-media {
      justify-self: end;
      align-self: end;
      width: 100%;
      max-width: 340px;
      min-width: 0;
      overflow: visible;
    }
    .family-hero-media img {
      display: block;
      width: 100%;
      height: auto;
      max-height: 180px;
      object-fit: contain;
      object-position: right bottom;
    }
    .family-hero-media.is-character {
      max-width: 420px;
      margin-bottom: -24px;
    }
    .family-hero-media.is-character.is-rotating:not([hidden]) { min-height: 380px; }
    .family-hero-media.is-rotating > img:not([src]),
    .family-hero-media img[hidden] { display: none; }
    .family-hero-media.is-character img {
      height: 380px;
      max-height: none;
      filter: drop-shadow(0 10px 20px rgba(24, 33, 44, .16));
    }
    .supporting-info {
      display: grid;
      gap: 14px;
      margin-top: 22px;
    }
    .supporting-info > :last-child { margin-bottom: 0; }
    .header-credential {
      display: grid;
      grid-template-columns: 52px minmax(0, 1fr);
      gap: 10px;
      align-items: center;
      padding: 10px 12px;
      border: 1px solid #e6c7c9;
      border-radius: 10px;
      background: #fffafa;
      box-shadow: none;
    }
    .header-credential img {
      display: block;
      width: 52px;
      max-height: 58px;
      object-fit: contain;
    }
    .header-credential strong {
      display: block;
      color: #9d1118;
      font-size: 1.02rem;
      line-height: 1.2;
    }
    .header-credential p {
      margin: 5px 0 0;
      color: var(--muted);
      font-size: .82rem;
      line-height: 1.35;
    }
    .header-credential-eyebrow {
      display: block;
      margin-bottom: 3px;
      color: #d71920;
      font-size: .7rem;
      font-weight: 900;
      letter-spacing: .08em;
      text-transform: uppercase;
    }
    .family-help {
      border: 1px solid var(--line);
      border-radius: 10px;
      background: var(--band);
      padding: 14px;
      margin: 0;
    }
    .family-help-title {
      margin-bottom: 8px;
      font-weight: 800;
      color: var(--accent-dark);
    }
    .delivery-help-list {
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 10px;
    }
    .delivery-help-item {
      display: grid;
      gap: 4px;
      min-width: 0;
    }
    .delivery-help-label {
      font-size: .78rem;
      font-weight: 900;
      color: var(--accent-dark);
      letter-spacing: .02em;
    }
    .delivery-help-copy {
      color: var(--muted);
      font-size: .9rem;
      line-height: 1.35;
    }
    .page-context {
      display: grid;
      gap: 12px;
      margin: 0;
    }
    .page-note {
      border: 1px solid var(--line);
      border-left: 4px solid var(--accent);
      border-radius: 8px;
      background: var(--band);
      padding: 14px;
    }
    .page-note h2 {
      font-size: 1.05rem;
      margin-bottom: 6px;
    }
    .page-note ul {
      margin: 8px 0 0;
      padding-left: 20px;
    }
    .selector-shell {
      display: grid;
      gap: 16px;
    }
    .course-selector-panel {
      display: grid;
      gap: 14px;
    }
    .course-selector-footer {
      display: grid;
      grid-template-columns: minmax(150px, 28%) minmax(0, 1fr) auto;
      align-items: center;
      gap: 16px;
      border: 1px solid var(--line);
      border-radius: 14px;
      padding: 12px;
    }
    .course-selector-footer img {
      width: 100%;
      height: auto;
      aspect-ratio: 1.8;
      object-fit: cover;
      object-position: 75% 50%;
      border-radius: 9px;
      display: block;
    }
    .course-selector-footer img.group-card-art-contained { object-fit: contain; object-position: center; background: var(--band); }
    .course-selector-footer h3 { margin: 0 0 4px; }
    .course-selector-footer p { margin: 0; }
    .course-selector-footer a {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 44px;
      padding: 6px 16px;
      border: 1px solid var(--accent-dark);
      border-radius: 999px;
      background: var(--accent-dark);
      color: #fff;
      font-weight: 750;
      text-decoration: none;
      white-space: nowrap;
    }
    .course-selector-footer a:hover,
    .course-selector-footer a:focus-visible { text-decoration: underline; }
    .course-selector-footer a:focus-visible {
      outline: 3px solid #0a66a5;
      outline-offset: 3px;
    }
    html[data-theme="dark"] #group.course-selector-footer a {
      background: #8fd0f7 !important;
      border-color: #8fd0f7 !important;
      color: #09283d !important;
    }
    html[data-theme="dark"] #group.course-selector-footer a:focus-visible {
      outline-color: #8fd0f7;
    }
    @media (max-width: 620px) {
      .course-selector-footer { grid-template-columns: minmax(0, 1fr); gap: 12px; }
      .course-selector-footer img { aspect-ratio: 2.05; }
    }
    .course-selector-top {
      display: flex;
      align-items: end;
      justify-content: space-between;
      gap: 16px;
      flex-wrap: wrap;
    }
    .selector-grid {
      display: grid;
      grid-template-columns: minmax(340px, 1.35fr) minmax(210px, .8fr) minmax(280px, 1fr);
      gap: 16px;
      align-items: start;
    }
    .panel {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--surface);
      padding: 16px;
      min-width: 0;
    }
    .button-list { display: grid; gap: 8px; }
    .choice-list {
      display: grid;
      grid-auto-flow: column;
      grid-auto-columns: minmax(260px, 1fr);
      gap: 12px;
      overflow-x: auto;
      overscroll-behavior-inline: contain;
      scroll-snap-type: x proximity;
      padding: 0 0 10px;
      margin-bottom: 0;
    }
    .course-rail {
      position: relative;
      min-width: 0;
      padding: 0 52px;
    }
    .course-rail:not(.has-overflow) .rail-arrow {
      display: none;
    }
    .rail-arrow {
      position: absolute;
      top: 44px;
      z-index: 2;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 42px;
      min-height: 52px;
      padding: 0;
      transform: translateY(-50%);
      border-radius: 999px;
      border: 1px solid rgba(10, 102, 165, .22);
      background: rgba(255, 255, 255, .95);
      color: var(--accent-dark);
      box-shadow: 0 8px 24px rgba(24, 33, 44, .16);
      font-size: 1.5rem;
      font-weight: 900;
      line-height: 1;
      text-align: center;
    }
    .rail-arrow.previous {
      left: 4px;
    }
    .rail-arrow.next {
      right: 4px;
    }
    .rail-arrow:disabled {
      opacity: .32;
      cursor: not-allowed;
      box-shadow: none;
    }
    .option-tools {
      display: flex;
      gap: 14px;
      align-items: center;
      flex-wrap: wrap;
    }
    .disclosure-toggle {
      display: flex;
      gap: 9px;
      align-items: flex-start;
      color: var(--ink);
      font-size: .95rem;
    }
    .disclosure-toggle input {
      margin-top: 3px;
      width: 16px;
      height: 16px;
    }
    .compare-toggle {
      display: flex;
      gap: 9px;
      align-items: flex-start;
      color: var(--ink);
      font-size: .95rem;
    }
    .compare-toggle input {
      margin-top: 3px;
      width: 16px;
      height: 16px;
    }
    button, .register-link {
      min-height: 42px;
      border-radius: 6px;
      border: 1px solid var(--line);
      background: #fff;
      color: var(--ink);
      font: inherit;
      text-align: left;
      padding: 9px 11px;
      cursor: pointer;
    }
    button[aria-pressed="true"]:where(:not(.site-theme-toggle)) {
      border-color: var(--accent);
      box-shadow: inset 3px 0 0 var(--accent);
      background: #eef7fc;
    }
    .course-card {
      display: grid;
      grid-template-rows: 88px auto;
      gap: 10px;
      width: 100%;
      padding: 0;
      min-height: 220px;
      align-content: start;
      scroll-snap-align: start;
      overflow: hidden;
    }
    .course-icon {
      display: flex;
      align-items: center;
      justify-content: center;
      width: 100%;
      min-height: 88px;
      border-radius: 6px 6px 0 0;
      background: linear-gradient(135deg, #e8f2f8, #f8fbfd);
      overflow: hidden;
    }
    .course-icon img {
      display: block;
      width: 100%;
      height: 88px;
      object-fit: contain;
      object-position: center;
      padding: 6px;
    }
    .course-icon.has-agency-logo { gap: 14px; padding: 6px 12px; }
    .course-icon.has-agency-logo img { width: auto; max-width: 45%; padding: 0; height: 76px; }
    .course-icon.has-agency-logo .course-agency-logo { width: 76px; background: #fff; border-radius: 4px; padding: 4px; }
    .course-icon img.course-image-cover {
      object-fit: cover;
      padding: 0;
    }
    .course-icon-fallback {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 56px;
      height: 56px;
      border-radius: 12px;
      background: #e8f2f8;
      color: var(--accent-dark);
      font-weight: 800;
      font-size: .92rem;
    }
    .course-copy {
      display: grid;
      gap: 6px;
      padding: 0 12px 12px;
    }
    .course-title { font-weight: 700; }
    .course-help {
      color: var(--muted);
      font-size: .86rem;
      line-height: 1.3;
    }
    .course-delivery {
      color: var(--accent-dark);
      font-size: .76rem;
      font-weight: 800;
      text-transform: uppercase;
      letter-spacing: 0;
    }
    .course-details {
      color: var(--muted);
      font-size: .84rem;
      padding: 0 12px 12px;
    }
    .course-details summary {
      cursor: pointer;
      color: var(--accent-dark);
      font-weight: 700;
    }
    .course-details-body {
      display: grid;
      gap: 6px;
      margin-top: 6px;
    }
    .course-details-body ul {
      margin: 0;
      padding-left: 18px;
    }
    .course-page-link {
      color: var(--accent-dark);
      font-weight: 700;
    }
    .choice-list.course-family-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 14px;
      overflow: visible;
    }
    .course-family-card {
      min-width: 0;
      overflow: hidden;
      border: 1px solid var(--line);
      border-radius: 7px;
      background: #fff;
    }
    .course-family-card h3 { margin: 12px 14px 8px; font-size: 1rem; }
    .course-family-choices { display: grid; gap: 8px; padding: 0 12px 12px; }
    .course-family-choice { display: grid; gap: 4px; width: 100%; }
    .course-family-choice strong { color: var(--ink); }
    .course-family-choice span { color: var(--muted); font-size: .82rem; line-height: 1.3; }
    .course-family-choice .course-price { color: var(--accent-dark); font-size: 1rem; font-weight: 900; }
    .course-family-choices .skills-session-choice { margin-top: 8px; border-top: 2px solid var(--accent); }
    .skills-option-list { display: grid; margin: 4px 52px 0; gap: 10px; }
    .skills-option-list button { width: 100%; display: grid; gap: 5px; padding: 16px; background: var(--band); }
    .skills-option-list button span { color: var(--muted); }
    .skills-option-list button:focus-visible { outline: 3px solid var(--accent); outline-offset: 3px; }
    @media (max-width: 700px) { .skills-option-list { margin-inline: 0; } }
    .month-stack { display: grid; gap: 14px; }
    .month-nav {
      display: none;
      align-items: center;
      justify-content: space-between;
      gap: 10px;
      margin-bottom: 10px;
    }
    .month-nav button {
      min-height: 40px;
      padding: 8px 11px;
      text-align: center;
    }
    .month-nav-title {
      font-weight: 800;
      text-align: center;
    }
    .month-title {
      margin: 0 0 8px;
      font-size: .95rem;
      font-weight: 700;
    }
    .calendar-grid {
      display: grid;
      grid-template-columns: repeat(7, minmax(0, 1fr));
      gap: 4px;
    }
    .weekday, .calendar-pad {
      min-height: 30px;
      display: flex;
      align-items: center;
      justify-content: center;
      color: var(--muted);
      font-size: .75rem;
    }
    .day-button {
      position: relative;
      min-height: 34px;
      padding: 0 0 9px;
      text-align: center;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: .9rem;
    }
    .day-number { position: relative; z-index: 2; }
    .day-star { margin-left: 2px; color: #236b36; font-size: .72rem; vertical-align: top; }
    .day-timeline { position: absolute; left: 3px; right: 3px; bottom: 3px; height: 6px; display: grid; grid-template-columns: repeat(48, minmax(0, 1fr)); overflow: hidden; border: 1px solid #aeb7c2; border-radius: 999px; background: transparent; }
    .day-timeline-segment { min-width: 0; background: transparent; }
    .day-timeline-segment.is-available { background: #cbd2da; }
    .day-timeline-segment.is-seated { background: #9fb8ca; }
    .day-timeline-segment.is-barnacle { background: #ead47b; }
    .day-timeline-segment.is-anchor { background: #83bd91; }
    .day-button.is-past,
    .start-grid button.is-past {
      color: #6b7280;
      border-color: #d1d5db;
      background: #f3f4f6;
      cursor: not-allowed;
      opacity: .72;
    }
    .day-button.is-past[aria-pressed="true"],
    .start-grid button.is-past[aria-pressed="true"] {
      border-color: #d1d5db;
      box-shadow: none;
      background: #f3f4f6;
    }
    .course-list { display: grid; gap: 12px; }
    .start-group {
      display: grid;
      gap: 8px;
    }
    .start-group + .start-group { margin-top: 12px; }
    .start-group-label {
      color: var(--muted);
      font-size: .82rem;
      font-weight: 800;
      text-transform: uppercase;
    }
    .start-grid {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .start-grid button {
      min-width: 76px;
      text-align: center;
      justify-content: center;
    }
    .start-grid button.is-available { background: #fff; border-color: var(--line); color: var(--ink); }
    .start-grid button.is-seated { background: #f4f8fb; border-color: #9fb8ca; color: #243746; }
    .start-grid button.is-barnacle { background: #fffbea; border-color: #d7bf56; color: #5b4a09; }
    .start-grid button.is-anchor { background: #f2faf4; border-color: #71ad80; color: #194927; }
    .schedule-cue {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      width: fit-content;
      margin-bottom: 7px;
      padding: 2px 7px;
      border: 1px solid #9fb8ca;
      border-radius: 999px;
      background: #f4f8fb;
      color: #243746;
      font-size: .75rem;
      font-weight: 800;
      line-height: 1.3;
    }
    .course {
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 12px;
      background: var(--band);
    }
    .course.is-seated { border-left: 3px solid #9fb8ca; background: #f8fbfd; }
    .course.is-anchor { border-left-color: #71ad80; background: #f5faf6; }
    .course.is-anchor .schedule-cue { border-color: #71ad80; background: #edf7ef; color: #194927; }
    .course.is-barnacle { border-left: 3px solid #d7bf56; background: #fffdf5; }
    .course.is-barnacle .schedule-cue { border-color: #d7bf56; background: #fff9df; color: #5b4a09; }
    .selected-summary {
      display: grid;
      gap: 6px;
    }
    .selected-summary-row {
      color: var(--muted);
      font-size: .92rem;
    }
    .course-meta {
      color: var(--muted);
      font-size: .92rem;
      margin: 3px 0 12px;
    }
    .delivery-badge {
      display: inline-flex;
      align-items: center;
      min-height: 24px;
      padding: 3px 7px;
      border-radius: 999px;
      border: 1px solid var(--line);
      color: var(--accent-dark);
      background: #eef7fc;
      font-size: .78rem;
      font-weight: 700;
      margin-bottom: 10px;
    }
    .register-note {
      color: var(--muted);
      font-size: .88rem;
      margin-bottom: 12px;
    }
    .register-link {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-height: 40px;
      background: var(--accent);
      color: #fff;
      border-color: var(--accent);
      text-decoration: none;
      font-weight: 700;
    }
    .register-link:hover { background: var(--accent-dark); }
    .empty {
      border: 1px dashed var(--line);
      border-radius: 8px;
      padding: 16px;
      color: var(--muted);
      background: var(--band);
    }
    .stable-class-projection {
      margin-top: 22px;
      padding: 20px;
      border: 1px solid #cddfec;
      border-radius: 14px;
      background: #f7fbfe;
    }
    .stable-class-kicker {
      margin: 0 0 4px;
      color: var(--accent-dark);
      font-size: .78rem;
      font-weight: 800;
      letter-spacing: .06em;
      text-transform: uppercase;
    }
    .stable-class-list {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      margin: 14px 0 0;
      padding: 0;
      list-style: none;
    }
    .stable-class-item a {
      display: grid;
      gap: 3px;
      height: 100%;
      padding: 12px 14px;
      border: 1px solid #dbe7ef;
      border-radius: 10px;
      background: #fff;
      color: inherit;
      text-decoration: none;
    }
    .stable-class-item a:hover, .stable-class-item a:focus-visible { border-color: var(--accent); }
    .stable-class-item span { color: var(--muted); font-size: .9rem; }
    .service-promise {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
      margin: 0;
    }
    .service-promise-item {
      padding: 14px 16px;
      border: 1px solid #cddfec;
      border-radius: 12px;
      background: #f7fbfe;
    }
    .service-promise-item strong { display: block; margin-bottom: 3px; color: var(--accent-dark); }
    .service-promise-item span { color: var(--muted); font-size: .92rem; }
    @media (max-width: 820px) {
      .page-heading-row { grid-template-columns: 1fr; gap: 10px; }
      .family-hero-media {
        justify-self: center;
        width: min(100%, 300px);
        margin-top: -2px;
      }
      .family-hero-media img { max-height: 150px; object-position: center bottom; }
      .family-hero-media.is-character {
        width: min(76vw, 360px);
        max-width: 360px;
        margin-bottom: -14px;
      }
      .family-hero-media.is-character img { height: 280px; max-height: none; }
      .family-hero-media.is-character.is-rotating:not([hidden]) { min-height: 280px; }
      .header-credential {
        grid-template-columns: 44px minmax(0, 1fr);
        gap: 8px;
        padding: 7px 9px;
        border-width: 1px;
        border-radius: 9px;
        box-shadow: 0 4px 12px rgba(120, 18, 22, .09);
      }
      .header-credential img { width: 44px; max-height: 48px; }
      .header-credential strong { font-size: .86rem; }
      .header-credential p { margin-top: 2px; font-size: .72rem; line-height: 1.2; }
      .header-credential-eyebrow { margin-bottom: 1px; font-size: .58rem; }
      .selector-grid { grid-template-columns: 1fr; }
      .stable-class-list { grid-template-columns: 1fr; }
      .service-promise { grid-template-columns: 1fr; }
      .selector-grid > *,
      .selector-shell > * { min-width: 0; }
      header, main, .selector-brand-bar { padding: 14px 16px; }
      header { padding-top: 8px; padding-bottom: 10px; }
      main { padding-top: 10px; }
      .back-link { margin-bottom: 7px; }
      h1 { margin-bottom: 4px; font-size: clamp(1.55rem, 7vw, 2rem); }
      .page-subtitle { margin-bottom: 4px; font-size: 1rem; }
      .page-heading-row .muted { margin-bottom: 0; }
      .page-context { gap: 8px; margin-bottom: 10px; }
      .page-note { padding: 10px 12px; }
      .selector-shell { gap: 10px; }
      .selector-brand-link img { height: 38px; }
      .selector-brand-link { font-size: 1.05rem; }
      .selector-header-phone { font-size: 1.05rem; }
      .panel { padding: 14px; }
      .course-selector-top {
        display: grid;
        gap: 12px;
      }
      .option-tools {
        display: grid;
        gap: 10px;
      }
      .choice-list {
        grid-auto-columns: minmax(238px, 82%);
        padding-left: 0;
        padding-right: 0;
        scroll-snap-type: x mandatory;
      }
      .choice-list.course-family-grid {
        grid-template-columns: 1fr;
        grid-auto-flow: row;
        grid-auto-columns: unset;
        overflow: visible;
        scroll-snap-type: none;
      }
      .course-rail {
        padding-left: 44px;
        padding-right: 44px;
      }
      .rail-arrow {
        width: 38px;
        min-height: 48px;
        top: 46px;
      }
      .course-card {
        min-height: 218px;
      }
      .delivery-help-list {
        grid-template-columns: 1fr;
      }
      .course-help {
        display: -webkit-box;
        -webkit-line-clamp: 2;
        -webkit-box-orient: vertical;
        overflow: hidden;
      }
      .month-stack { gap: 0; }
      .month-nav { display: flex; }
      .month:not([data-mobile-visible="true"]) { display: none; }
      .calendar-grid { gap: 6px; }
      .weekday,
      .calendar-pad,
      .day-button {
        min-height: 42px;
      }
      .button-list {
        display: block;
      }
      .start-grid button {
        min-height: 42px;
        flex: 1 0 72px;
      }
      .register-link {
        width: 100%;
      }
    }
    """


def render_html(payload: dict[str, Any]) -> str:
    page_config = payload.get("pageConfig", {})
    course_descriptions = load_course_descriptions()
    configured_options = {
        str(option.get("course_id")): option
        for option in page_config.get("course_options", [])
        if isinstance(option, dict) and option.get("course_id")
    }
    page_family = str(page_config.get("family") or "BLS")
    group_footer = '''        <section class="course-selector-footer" id="group" aria-labelledby="bls-group-heading">
          <img src="/images/bls-group-medical-training.webp" width="1280" height="720" loading="lazy" alt="Illustration of a healthcare team practicing CPR and AED skills on a training manikin">
          <div>
            <h3 id="bls-group-heading">BLS Group</h3>
            <p>Train your healthcare team together in American Heart Association BLS. Choose fully in-person training or HeartCode online with a hands-on skills session.</p>
          </div>
          <a href="/group-training.html#group-bls" aria-label="Get Quote for BLS Group">Get Quote</a>
        </section>''' if page_family == 'BLS' else ''
    group_cards = {
        "family-cpr.html": '''        <section class="course-selector-footer" id="group" aria-labelledby="family-group-heading">
          <img src="/images/FF-CPR-2.jpg" width="600" height="400" loading="lazy" alt="Group standing together with hands joined">
          <div>
            <h3 id="family-group-heading">Family &amp; Friends CPR Group</h3>
            <p>Bring your family, friends, or community group together for hands-on CPR practice. This is an awareness class, not a certification course.</p>
          </div>
          <a href="/group-training.html#group-family-cpr" aria-label="Get Quote for Family &amp; Friends CPR Group">Get Quote</a>
        </section>''',
        "heartsaver.html": '''        <section class="course-selector-footer" id="group" aria-labelledby="family-group-heading">
          <img src="/images/heartsaver_general.png" width="555" height="332" loading="lazy" alt="AHA Heartsaver training artwork">
          <div>
            <h3 id="family-group-heading">Heartsaver Group</h3>
            <p>Train your team in First Aid, CPR, and AED use. Ask about pediatric training for childcare and school teams.</p>
          </div>
          <a href="/group-training.html#group-heartsaver" aria-label="Get Quote for Heartsaver Group">Get Quote</a>
        </section>''',
        "arc.html": '''        <section class="course-selector-footer" id="group" aria-labelledby="family-group-heading">
          <img src="/images/arc-in-person-training.png" width="1536" height="1024" loading="lazy" alt="Learners practicing CPR together on training manikins">
          <div>
            <h3 id="family-group-heading">Red Cross Group</h3>
            <p>Request American Red Cross BLS or First Aid, CPR &amp; AED training for your team.</p>
          </div>
          <a href="/group-training.html#group-arc" aria-label="Get Quote for Red Cross Group">Get Quote</a>
        </section>''',
        "hsi.html": '''        <section class="course-selector-footer" id="group" aria-labelledby="family-group-heading">
          <img src="/images/HSI.png" width="1650" height="1581" loading="lazy" alt="HSI Approved Training Center logo" class="group-card-art-contained">
          <div>
            <h3 id="family-group-heading">HSI Group</h3>
            <p>Request HSI BLS or First Aid, CPR &amp; AED training for your workplace or team.</p>
          </div>
          <a href="/group-training.html#group-hsi" aria-label="Get Quote for HSI Group">Get Quote</a>
        </section>''',
        "acls.html": '''        <section class="course-selector-footer" id="group" aria-labelledby="family-group-heading">
          <img src="/images/acls_general.png" width="450" height="450" loading="lazy" alt="AHA Advanced Cardiovascular Life Support artwork" class="group-card-art-contained">
          <div>
            <h3 id="family-group-heading">ACLS Group</h3>
            <p>Request American Heart Association advanced cardiac life support training for your clinical team. We’ll confirm instructor availability.</p>
          </div>
          <a href="/group-training.html#group-acls" aria-label="Get Quote for ACLS Group">Get Quote</a>
        </section>''',
        "pals.html": '''        <section class="course-selector-footer" id="group" aria-labelledby="family-group-heading">
          <img src="/images/pals_general.png" width="450" height="450" loading="lazy" alt="AHA Pediatric Advanced Life Support artwork" class="group-card-art-contained">
          <div>
            <h3 id="family-group-heading">PALS Group</h3>
            <p>Request American Heart Association pediatric advanced life support training for your team. We’ll confirm instructor availability.</p>
          </div>
          <a href="/group-training.html#group-pals" aria-label="Get Quote for PALS Group">Get Quote</a>
        </section>''',
    }
    group_page = Path(str(page_config.get("output_path", "")).replace("\\", "/")).name
    group_footer = group_cards.get(group_page, group_footer)
    course_options_by_id: dict[str, dict[str, Any]] = {
        course_id: {
            "courseId": course_id,
            "courseName": option.get("display_label") or course_id,
            "family": page_family,
            "variant": option.get("variant") or "",
            "deliveryMode": option.get("delivery_mode") or "",
            "recommended": option.get("recommended", True) is not False,
            "deepLinkAliases": [
                str(alias)
                for alias in ([option.get("variant")] + list(option.get("deep_link_aliases", [])))
                if alias
            ],
            "iconLabel": option.get("icon_label") or page_family,
            "imageUrl": option.get("image_url") or DEFAULT_COURSE_IMAGES.get(page_family, "/images/logo.png"),
            "imageFit": option.get("image_fit") or "contain",
            "imageAlt": option.get("image_alt") or f"{option.get('display_label') or page_family} course option",
            "deliveryBadge": option.get("delivery_badge") or delivery_label_for_config(option.get("delivery_mode")),
            "clarification": option.get("clarification") or "",
            "familyGroup": option.get("family_group") or "",
            "familyLabel": option.get("family_label") or "",
            "optionLabel": option.get("option_label") or "",
            "price": option.get("price"),
            "fullWidth": option.get("full_width") is True,
            "skillsContexts": option.get("skills_contexts", []),
            "details": course_descriptions.get(course_id, {}),
        }
        for course_id, option in configured_options.items()
    }
    option_groups: dict[str, dict[str, Any]] = {}
    configured_compare_groups = page_config.get("compare_mode", {}).get("groups", {})
    if isinstance(configured_compare_groups, dict):
        for group_key, group_config in configured_compare_groups.items():
            if not isinstance(group_config, dict):
                continue
            option_groups[group_key] = {
                "family": group_key,
                "label": group_config.get("label") or f"All {group_key} options",
                "courseIds": [str(item) for item in group_config.get("course_ids", [])],
            }
    page_dates = []
    for day in payload["dates"]:
        start_times = []
        for slot in day["startTimes"]:
            courses = []
            for course in slot["courses"]:
                family = course.get("courseFamily") or "BLS"
                course_record = {
                    "courseId": course["courseId"],
                    "courseName": course["courseName"],
                    "family": family,
                    "deliveryMode": configured_options.get(course["courseId"], {}).get("delivery_mode") or course.get("deliveryMode") or "",
                    "displayStartTime": course["displayStartTime"],
                    "durationMinutes": course["durationMinutes"],
                    "setupBufferMinutes": course.get("setupBufferMinutes"),
                    "cleanupBufferMinutes": course.get("cleanupBufferMinutes"),
                    "schedulerConsumptionMinutes": course.get("schedulerConsumptionMinutes"),
                    "schedulerConsumptionEnd": course.get("schedulerConsumptionEnd"),
                    **({"appointmentDayId": course["appointmentDayId"]} if "appointmentDayId" in course else {}),
                    "appointmentUrl": course["appointmentUrl"],
                    "registrationUrl": course.get("registrationUrl") or course["appointmentUrl"],
                    "location": public_location_display(course["location"]),
                    "availabilityBlockId": course.get("availabilityBlockId"),
                    "sourceAvailabilityBlock": course.get("sourceAvailabilityBlock", {}),
                    "offerType": course.get("offerType") or "dynamic_appointment",
                    "publicSelectable": course.get("publicSelectable") is True,
                }
                courses.append(course_record)
                course_options_by_id.setdefault(course["courseId"], {
                    "courseId": course["courseId"],
                    "courseName": configured_options.get(course["courseId"], {}).get("display_label") or course["courseName"],
                    "family": family,
                    "variant": configured_options.get(course["courseId"], {}).get("variant") or "",
                    "deliveryMode": configured_options.get(course["courseId"], {}).get("delivery_mode") or course.get("deliveryMode") or "",
                    "recommended": configured_options.get(course["courseId"], {}).get("recommended", True) is not False,
                    "deepLinkAliases": [
                        str(alias)
                        for alias in (
                            [configured_options.get(course["courseId"], {}).get("variant")]
                            + list(configured_options.get(course["courseId"], {}).get("deep_link_aliases", []))
                        )
                        if alias
                    ],
                    "iconLabel": configured_options.get(course["courseId"], {}).get("icon_label") or family,
                    "imageUrl": configured_options.get(course["courseId"], {}).get("image_url") or DEFAULT_COURSE_IMAGES.get(family, "/images/logo.png"),
                    "imageFit": configured_options.get(course["courseId"], {}).get("image_fit") or "contain",
                    "imageAlt": configured_options.get(course["courseId"], {}).get("image_alt") or f"{configured_options.get(course['courseId'], {}).get('display_label') or course['courseName']} course option",
                    "deliveryBadge": configured_options.get(course["courseId"], {}).get("delivery_badge") or delivery_label_for_config(configured_options.get(course["courseId"], {}).get("delivery_mode") or course.get("deliveryMode")),
                    "clarification": configured_options.get(course["courseId"], {}).get("clarification") or "",
                    "familyGroup": configured_options.get(course["courseId"], {}).get("family_group") or "",
                    "familyLabel": configured_options.get(course["courseId"], {}).get("family_label") or "",
                    "optionLabel": configured_options.get(course["courseId"], {}).get("option_label") or "",
                    "price": configured_options.get(course["courseId"], {}).get("price"),
                    "details": course_descriptions.get(course["courseId"], {}),
                })
                compare_groups = page_config.get("compare_mode", {}).get("groups", {})
                if isinstance(compare_groups, dict):
                    for group_key, group_config in compare_groups.items():
                        group_ids = [str(item) for item in group_config.get("course_ids", [])] if isinstance(group_config, dict) else []
                        if course["courseId"] in group_ids:
                            group = option_groups.setdefault(group_key, {
                                "family": group_key,
                                "label": group_config.get("label") or f"All {group_key} options",
                                "courseIds": group_ids,
                            })
                            break
                    else:
                        group = option_groups.setdefault(family, {
                            "family": family,
                            "label": f"All {family} options",
                            "courseIds": [],
                        })
                        if course["courseId"] not in group["courseIds"]:
                            group["courseIds"].append(course["courseId"])
            start_times.append({
                "startTime": slot["startTime"],
                "displayStartTime": slot["displayStartTime"],
                "courses": courses,
            })
        page_dates.append({
            "date": day["date"],
            "displayDate": day["displayDate"],
            "startTimes": start_times,
        })
    page_key = str(payload.get("pageKey") or page_config.get("page_key") or "selector")
    availability_version = str(payload.get("generatedAt") or datetime.now().astimezone().isoformat())
    availability_url = (
        "/"
        + str(selector_availability_path(page_key).relative_to(ROOT / "docs")).replace("\\", "/")
        + "?v="
        + quote(availability_version, safe="")
    )
    data_json = json.dumps([], ensure_ascii=False)
    configured_course_ids = [str(option.get("course_id")) for option in page_config.get("course_options", []) if isinstance(option, dict)]
    course_options = [
        course_options_by_id[course_id]
        for course_id in configured_course_ids
        if course_id in course_options_by_id
    ]
    course_options_json = json.dumps(course_options, ensure_ascii=False)
    public_page_path = "/" + str(page_config.get("output_path") or "docs/index.html").replace("\\", "/").removeprefix("docs/")
    public_page_url = "https://www.910cpr.com" + public_page_path
    priced_courses = [option for option in course_options if isinstance(option.get("price"), (int, float))]
    commerce_schema = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Course",
                "name": option.get("courseName"),
                "description": option.get("clarification") or option.get("courseName"),
                "provider": {"@type": "Organization", "name": "910CPR", "url": "https://www.910cpr.com/"},
                "offers": {
                    "@type": "Offer",
                    "price": f"{float(option['price']):.2f}",
                    "priceCurrency": "USD",
                    **({"availability": "https://schema.org/InStock"} if not option.get("fullWidth") else {}),
                    "url": f"{public_page_url}?course={quote(str(option.get('courseId') or ''))}",
                },
            }
            for option in priced_courses
        ],
    }
    commerce_schema_html = (
        '<script type="application/ld+json">'
        + json.dumps(commerce_schema, ensure_ascii=False).replace("</", "<\\/")
        + "</script>"
        if priced_courses
        else ""
    )
    option_groups_json = json.dumps(option_groups, ensure_ascii=False)
    compare_label_json = json.dumps(str(page_config.get("compare_mode", {}).get("label") or "Show all options"), ensure_ascii=False)
    alternative_message = page_config.get("compare_mode", {}).get("alternative_message")
    alternative_message_js = json.dumps(alternative_message, ensure_ascii=False) if alternative_message else (
        "`${selectedCourseLabel()} has no matching near-term result, but another acceptable option is available.`"
    )
    availability_url_json = json.dumps(availability_url)
    unsupported_options = [
        option
        for option in page_config.get("unsupported_options", [])
        if isinstance(option, dict) and option.get("fragment") and option.get("display_label")
    ]
    unsupported_options_json = json.dumps(unsupported_options, ensure_ascii=False)
    counts = payload["counts"]
    projection_course_ids = [
        str(option.get("course_id") or "").strip()
        for option in page_config.get("course_options", [])
        if isinstance(option, dict) and str(option.get("course_id") or "").strip()
    ]
    stable_projection_html = (
        render_from_schedule(
            PUBLIC_SCHEDULE_PATH,
            course_ids=projection_course_ids,
            family=page_family,
            now=datetime.now(PUBLIC_TZ),
        )
        if page_key in {"bls", "acls", "pals", "heartsaver"}
        else ""
    )
    service_promise_html = (
        """
    <section class="service-promise" aria-label="Local scheduling and eCard service">
      <div class="service-promise-item"><strong>Same-day eCards</strong><span>After successful completion and required course paperwork, 910CPR issues your eCard the same day.</span></div>
      <div class="service-promise-item"><strong>Flexible Wilmington skills checks</strong><span>Daytime, evening, and overnight appointments may appear whenever the live calendar shows verified availability.</span></div>
    </section>"""
        if page_key in {"bls", "acls", "pals", "heartsaver"}
        else ""
    )
    configured_default_course = str(page_config.get("default_course_id") or "").strip()
    available_course_ids = {str(option.get("courseId") or "") for option in course_options}
    first_course = (
        configured_default_course
        if configured_default_course in available_course_ids
        else (course_options[0]["courseId"] if course_options else "")
    )
    title = html.escape(str(page_config.get("title") or "Block Schedule"))
    meta_description = html.escape(str(page_config.get("meta_description") or page_config.get("intro") or ""), quote=True)
    output_path = str(page_config.get("output_path") or "").removeprefix("docs/")
    canonical_url = html.escape(f"https://www.910cpr.com/{output_path}", quote=True)
    subtitle = html.escape(str(page_config.get("subtitle") or ""))
    intro = html.escape(str(page_config.get("intro") or "Select a course, date, and start time."))
    certification_notice = page_config.get("certification_notice") or {}
    certification_html = ""
    if certification_notice:
        certification_title = html.escape(str(certification_notice.get("title") or "Certification"))
        certification_body = html.escape(str(certification_notice.get("body") or ""))
        certification_link = '<p><a href="/bls.html">Choose AHA BLS Provider training</a></p>' if page_config.get("page_key") in {"heartsaver", "arc", "hsi"} else ""
        certification_html = f'<section class="page-note" aria-label="Certification details"><h2>{certification_title}</h2><p>{certification_body}</p>{certification_link}</section>'
    explanation = html.escape(str(page_config.get("explanation") or ""))
    selector_intro = html.escape(str(page_config.get("selector_intro") or "Pick the option you need, then choose a date and start time."))
    registration_heading = html.escape(str(page_config.get("registration_heading") or "Register"))
    request_family_names = {"/bls.html":"BLS","/acls.html":"ACLS","/pals.html":"PALS","/heartsaver.html":"Heartsaver","/arc.html":"Red Cross","/hsi.html":"HSI","/family-cpr.html":"Family & Friends CPR","/courses/uscg-first-aid-cpr-aed.html":"USCG First Aid / CPR / AED"}
    request_family_name = request_family_names.get(public_page_path, "910CPR")
    request_subject = quote(request_family_name + " class request", safe="")
    request_body = quote("I would like to request a class. I understand this is not a reservation.\n\nCourse or credential needed:\nPreferred date or time (optional):\nMy name: ", safe="")
    general_email_request = f'<p class="register-note">Don’t see a time that works? <a href="mailto:brian@910cpr.com?subject={request_subject}&amp;body={request_body}">Request a class by email</a>. This is not a reservation.</p>'
    registration_note = html.escape(str(
        "Select a time to check online availability."
        if str(page_config.get("output_path", "docs/bls.html")) == "docs/bls.html"
        else page_config.get("registration_note") or "Times shown are start times. Please allow enough time for the course you selected."))
    documentation_note = page_config.get("documentation_note", {})
    student_note = html.escape(str(page_config.get("student_note") or ""))
    context_html = ""
    if explanation or isinstance(documentation_note, dict) or student_note:
        note_html = ""
        if isinstance(documentation_note, dict) and (documentation_note.get("title") or documentation_note.get("body") or documentation_note.get("bullets")):
            note_title = html.escape(str(documentation_note.get("title") or "Documentation note"))
            note_body = html.escape(str(documentation_note.get("body") or ""))
            bullet_items = [
                f"<li>{html.escape(str(item))}</li>"
                for item in documentation_note.get("bullets", [])
                if str(item).strip()
            ]
            bullet_html = f"<ul>{''.join(bullet_items)}</ul>" if bullet_items else ""
            note_html = f"""
      <div class="page-note">
        <h2>{note_title}</h2>
        <p>{note_body}</p>
        {bullet_html}
      </div>"""
        student_html = f'<p class="muted">{student_note}</p>' if student_note else ""
        explanation_html = f"<p>{explanation}</p>" if explanation else ""
        context_html = f"""
    <section class="page-context" aria-label="Course context">
      {explanation_html}
      {note_html}
      {student_html}
    </section>"""
    back_href = html.escape(str(page_config.get("back_link_href") or "/index.html"), quote=True)
    back_label = html.escape(str(page_config.get("back_link_label") or "Back to Find Your Class"))
    course_trail_html = """<div class="bls-breadcrumb-bar">
    <nav class="back-link bls-course-trail" aria-label="Course breadcrumb">
      <a href="/index.html">Main Page</a><span aria-hidden="true">←</span>
      <a href="#choose-your-class">AHA BLS</a><span aria-hidden="true">←</span>
      <a href="#bls-calendar" id="bls-variant-crumb">Initial — In Person</a>
    </nav>
    <div class="bls-share" id="bls-share" hidden>
      <button id="bls-share-toggle" type="button" aria-expanded="false" aria-controls="bls-share-panel">Share</button>
      <div id="bls-share-panel" class="bls-share-panel" hidden>
        <label for="bls-share-url">Link to this option</label>
        <div class="bls-share-row">
          <input id="bls-share-url" type="text" inputmode="url" value="https://www.910cpr.com/bls.html#initial" readonly>
          <button id="bls-share-copy" type="button">Copy link</button>
        </div>
        <div id="bls-share-status" role="status"></div>
      </div>
    </div>
    </div>""" if page_key == "bls" else f'<a class="back-link" href="{back_href}">← {back_label}</a>'
    course_aliases = sorted({
        str(alias).strip()
        for option in course_options
        for alias in (option.get("deepLinkAliases") or [])
        if str(alias).strip()
    })
    course_alias_anchor_html = "".join(
        f'<span id="{html.escape(alias, quote=True)}" class="deep-link-anchor" aria-hidden="true"></span>'
        for alias in course_aliases
    )
    header_credential = page_config.get("header_credential")
    header_credential_html = ""
    if isinstance(header_credential, dict) and header_credential.get("image_url") and header_credential.get("title"):
        credential_image = html.escape(str(header_credential["image_url"]), quote=True)
        credential_alt = html.escape(str(header_credential.get("image_alt") or header_credential["title"]), quote=True)
        credential_eyebrow = html.escape(str(header_credential.get("eyebrow") or "Credential"))
        credential_title = html.escape(str(header_credential["title"]))
        credential_body = html.escape(str(header_credential.get("body") or ""))
        header_credential_html = f"""
      <aside class="header-credential" aria-label="{credential_title}">
        <img src="{credential_image}" alt="{credential_alt}" loading="eager">
        <div>
          <span class="header-credential-eyebrow">{credential_eyebrow}</span>
          <strong>{credential_title}</strong>
          {f'<p>{credential_body}</p>' if credential_body else ''}
        </div>
      </aside>"""
    hero_image_html = hero_markup(page_config)
    hero_script_url = asset_url("/assets/family-hero.js")
    agency_logo_url = asset_url("/images/0aha.png") if page_config.get("certifying_body") == "AHA" else ""

    delivery_help_items = page_config.get("delivery_help")
    if not isinstance(delivery_help_items, list) or not delivery_help_items:
        seen_delivery_modes = []
        for option in page_config.get("course_options", []):
            mode = str(option.get("delivery_mode") or "")
            if mode and mode not in seen_delivery_modes and mode in DELIVERY_HELP:
                seen_delivery_modes.append(mode)
        delivery_help_items = [
            {
                "label": DELIVERY_HELP[mode]["label"],
                "text": DELIVERY_HELP[mode]["help"],
            }
            for mode in seen_delivery_modes
        ]
    delivery_help_html = ""
    if delivery_help_items:
        items = []
        for item in delivery_help_items:
            if not isinstance(item, dict):
                continue
            label = html.escape(str(item.get("label") or "Course option"))
            text = html.escape(str(item.get("text") or ""))
            if label and text:
                items.append(f"""
          <div class="delivery-help-item">
            <div class="delivery-help-label">{label}</div>
            <div class="delivery-help-copy">{text}</div>
          </div>""")
        if items:
            delivery_help_title = html.escape(str(page_config.get("delivery_help_title") or "Course format guide"))
            delivery_help_html = f"""
    <div class="family-help" aria-label="{delivery_help_title}">
      <div class="family-help-title">{delivery_help_title}</div>
      <div class="delivery-help-list">{''.join(items)}
      </div>
    </div>"""
    compare_label = html.escape(str(page_config.get("compare_mode", {}).get("label") or "Show all options"))
    compare_enabled = page_config.get("compare_mode", {}).get("enabled") is True
    show_all_label = html.escape(str(page_config.get("show_all_label") or "Show all course options"))
    show_all_enabled = page_config.get("show_all_enabled", True) is not False
    show_all_toggle_html = ""
    if show_all_enabled:
        show_all_toggle_html = f"""
          <label class="disclosure-toggle">
            <input id="show-all-toggle" type="checkbox">
            <span>{show_all_label}</span>
          </label>"""
    compare_toggle_html = ""
    if compare_enabled:
        compare_toggle_html = f"""
          <label class="compare-toggle">
            <input id="compare-toggle" type="checkbox">
            <span>{compare_label}</span>
          </label>"""
    unsupported_html = ""
    if unsupported_options:
        cards = []
        for option in unsupported_options:
            fragment = html.escape(str(option.get("fragment") or ""), quote=True)
            label = html.escape(str(option.get("display_label") or "Request option"))
            clarification = html.escape(str(option.get("clarification") or "Contact 910CPR for scheduling."))
            action_label = html.escape(str(option.get("action_label") or "Request scheduling"))
            action_href = html.escape(str(option.get("action_href") or "/request_group_session.html"), quote=True)
            aliases = html.escape(" ".join(str(alias) for alias in option.get("deep_link_aliases", []) if alias), quote=True)
            cards.append(f"""
        <article id="{fragment}" class="request-option-card" tabindex="-1" data-request-fragment="{fragment}" data-request-aliases="{aliases}">
          <h3>{label}</h3>
          <p>{clarification}</p>
          <a class="request-option-link" href="{action_href}">{action_label}</a>
        </article>""")
        unsupported_html = f"""
    <section class="request-options" aria-label="Request additional options">
      <h2>Other options</h2>
      <p class="muted">These options are not currently connected to validated public instant booking. Use the request action so an instructor can confirm the right path.</p>
      <div class="request-option-grid">{''.join(cards)}
      </div>
    </section>"""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} | 910CPR</title>
  <meta name="description" content="{meta_description}">
  <link rel="canonical" href="{canonical_url}">
  <link rel="stylesheet" href="/assets/interaction-motion.css">
  <link rel="stylesheet" href="/assets/calendar-time-filters.css?v=20261203-session-request1">
  <style>{css()}</style>
  {commerce_schema_html}
  {GTM_HEAD_SNIPPET}
  {ATTRIBUTION_SCRIPT_SNIPPET}
  {THEME_TAGS}
</head>
<body>
  {GTM_NOSCRIPT_SNIPPET}
  <div class="selector-brand-bar">
    <a class="selector-brand-link" href="/index.html" aria-label="910CPR home">
      <img src="/images/logo.png" alt="910CPR logo" onerror="this.src='/images/910CPR_wave.jpg';this.onerror=null;">
      <span>910CPR</span>
    </a>
    <a class="selector-header-phone" href="tel:+19103955193" aria-label="Call 910CPR at 910-395-5193">910-395-5193</a>
  </div>
  <header>
    {course_trail_html}
    <div class="page-heading-row">
      <div>
        <h1>{title}</h1>
        {f'<p class="page-subtitle">{subtitle}</p>' if subtitle else ''}
        <p class="muted">{intro}</p>
      </div>
      {hero_image_html}
    </div>
  </header>
  <main>
    {certification_html}
    <section class="selector-shell" aria-label="Block-based schedule selector">
      <div class="panel course-selector-panel">
        <div class="course-selector-top">
          <div>
            <h2{' id="choose-your-class" tabindex="-1"' if page_key == "bls" else ''}>Choose your class</h2>
            <p class="muted">{selector_intro}</p>
          </div>
          <div class="option-tools">
            {show_all_toggle_html}
            {compare_toggle_html}
          </div>
        </div>
        <div class="course-rail" data-course-rail>
          <button type="button" class="rail-arrow previous" data-course-rail-prev aria-label="Previous course options">‹</button>
          {course_alias_anchor_html}
          <div id="course-option-list" class="choice-list" tabindex="0" aria-label="Course options"></div>
          <button type="button" class="rail-arrow next" data-course-rail-next aria-label="More course options">›</button>
        </div>
{group_footer}
      </div>
      <div id="skills-course-option-list" class="skills-option-list" aria-label="Skills session only"></div>
      <div id="calendar-time-filters"></div>
      <div class="selector-grid">
        <div class="panel">
          <h2{' id="bls-calendar" tabindex="-1"' if page_key == "bls" else ''}>Calendar</h2>
          <div id="date-list" class="month-stack"></div>
        </div>
        <div class="panel">
          <h2>Start Times</h2>
          <div id="start-list" class="button-list"></div>
        </div>
        <div class="panel">
          <h2>{registration_heading}</h2>
          <p class="register-note">{registration_note}</p>
          <div id="course-list" class="course-list"></div>
          {general_email_request}
        </div>
      </div>
    </section>
    {unsupported_html}
    <section class="supporting-info" aria-label="Course details and credentials">
      {context_html}
      {delivery_help_html}
      {service_promise_html}
      {('<p><a href="/privacy-terms/">SMS Privacy &amp; Terms</a></p>' if page_key == "bls" else "")}
      {header_credential_html}
    </section>
    {stable_projection_html}
  </main>
  <script src="{hero_script_url}" defer></script>
  <script src="/assets/interaction-motion.js?v=20260809.1"></script>
  <script src="/assets/resolved-selector-availability.js?v=20261226-calendar-only1"></script>
  <script src="/assets/calendar-time-filters.js?v=20261128-shifts"></script>
  <script>
    const embeddedScheduleDates = {data_json};
    const availabilityUrl = {availability_url_json};
    const courseOptions = {course_options_json};
    const nativeClassCapabilities = {json.dumps(selector_registration_capabilities())};
    const showSchedulePreview = {json.dumps(str(page_config.get("output_path", "docs/bls.html")) == "docs/bls.html")};
    const publicationOptions = {{showSchedulePreview, pagePath:{json.dumps(public_page_path)},
      familyContext:{json.dumps({'/heartsaver.html':'heartsaver','/arc.html':'arc','/hsi.html':'hsi'}.get(public_page_path.lower(), ''))}}};
    const optionGroups = {option_groups_json};
    const asapOptionLabel = {compare_label_json};
    const unsupportedOptions = {unsupported_options_json};
    const groupCourseOptions = {json.dumps(page_config.get("group_course_options") is True)};
    let scheduleDates = embeddedScheduleDates;
    let availabilityState = 'checking';
    let availabilityMessage = 'Checking current class times…';
    let resolvedAvailability = null;
    let selectedCourseId = {json.dumps(first_course)};
    let selectedSkillsContext = "";
    let showAllOptions = false;
    let compareMode = {"new URLSearchParams(window.location.search).get('view') === 'compare'" if page_key == 'bls' else 'false'};
    let selectedDate = '';
    let selectedStart = '';
    let mobileMonthIndex = 0;

    function byId(id) {{
      return document.getElementById(id);
    }}

    function setAvailabilityMessage(message) {{
      availabilityMessage = message || 'Checking current class times…';
      let notice = byId('availability-notice');
      const dates = byId('date-list');
      if (!notice && dates) {{
        notice = document.createElement('div');
        notice.id = 'availability-notice';
        notice.className = 'empty';
        notice.setAttribute('role', 'status');
        notice.setAttribute('aria-live', 'polite');
        dates.parentNode.insertBefore(notice, dates);
      }}
      if (notice) {{
        notice.textContent = message || '';
        notice.hidden = !message;
      }}
    }}

    function renderAvailabilityPlaceholder(message = availabilityMessage) {{
      ['date-list', 'start-list', 'course-list'].forEach(id => {{
        const host = byId(id);
        if (host) {{
          host.innerHTML = '';
          const box = document.createElement('div');
          box.className = 'empty';
          box.setAttribute('role', id === 'start-list' ? 'status' : 'note');
          box.textContent = message;
          host.appendChild(box);
        }}
      }});
    }}

    function availabilityReady() {{
      return availabilityState === 'ready';
    }}

    function isMobileLayout() {{
      return window.matchMedia('(max-width: 820px)').matches;
    }}

    function normalizeDeepLink(value) {{
      return String(value || '').trim().toLowerCase().replace(/^#/, '');
    }}

    function publicDeliveryBucket(value) {{
      const normalized = normalizeDeepLink(value).replace(/[\\s_]+/g, '-').replace(/\\+/g, '-');
      if (!normalized) {{
        return '';
      }}
      if (normalized === 'in-person' || normalized === 'inperson' || normalized === 'classroom') {{
        return 'in-person';
      }}
      if ([
        'blended',
        'heartcode',
        'skills-session',
        'skills',
        'online-skills',
        'online-learning-skills',
        'online-in-person-skills',
        'online-plus-skills',
        'online-and-skills',
        'online-hands-on-skills',
        'online-learning-in-person-skills'
      ].includes(normalized) || (normalized.includes('online') && normalized.includes('skills'))) {{
        return 'online-skills';
      }}
      return normalized;
    }}

    function courseIdFromDeepLink() {{
      const params = new URLSearchParams(window.location.search);
      const requested = normalizeDeepLink(params.get('course')) || normalizeDeepLink(window.location.hash);
      if (!requested) {{
        return '';
      }}
      const matched = courseOptions.find(course =>
        course.courseId === requested ||
        normalizeDeepLink(course.variant) === requested ||
        (course.deepLinkAliases || []).some(alias => normalizeDeepLink(alias) === requested)
      );
      return matched?.courseId || '';
    }}

    function requestOptionFromDeepLink() {{
      const params = new URLSearchParams(window.location.search);
      const requested = normalizeDeepLink(params.get('course')) || normalizeDeepLink(window.location.hash);
      if (!requested) {{
        return null;
      }}
      return unsupportedOptions.find(option =>
        normalizeDeepLink(option.fragment) === requested ||
        (option.deep_link_aliases || []).some(alias => normalizeDeepLink(alias) === requested)
      ) || null;
    }}

    function focusDeepLinkedElement() {{
      const params = new URLSearchParams(window.location.search);
      const requested = normalizeDeepLink(params.get('course')) || normalizeDeepLink(window.location.hash);
      if (!requested) {{
        return;
      }}
      const requestOption = requestOptionFromDeepLink();
      const courseOption = courseOptions.find(course =>
        course.courseId === selectedCourseId &&
        (normalizeDeepLink(course.variant) === requested || (course.deepLinkAliases || []).some(alias => normalizeDeepLink(alias) === requested))
      );
      const target = requestOption
        ? document.querySelector(`[data-request-fragment="${{CSS.escape(requestOption.fragment)}}"]`)
        : courseOption
          ? document.querySelector(`[data-course-id="${{CSS.escape(courseOption.courseId)}}"]`)
          : null;
      if (target) {{
        target.scrollIntoView({{ behavior: 'smooth', block: 'start' }});
        target.focus({{ preventScroll: true }});
      }}
    }}

    function showAllFromDeepLink() {{
      const params = new URLSearchParams(window.location.search);
      return ['1', 'true', 'yes'].includes(normalizeDeepLink(params.get('showAll')));
    }}

    function deliveryLabel(value) {{
      const bucket = publicDeliveryBucket(value);
      if (bucket === 'in-person') {{
        return 'IN-PERSON';
      }}
      if (bucket === 'online-skills') {{
        return 'ONLINE + SKILLS';
      }}
      if (bucket === 'blended') {{
        return 'BLENDED';
      }}
      return 'All';
    }}

    function updateCourseRailControls() {{
      const rail = document.querySelector('[data-course-rail]');
      const list = byId('course-option-list');
      const previous = document.querySelector('[data-course-rail-prev]');
      const next = document.querySelector('[data-course-rail-next]');
      if (!rail || !list || !previous || !next) {{
        return;
      }}
      const tolerance = 4;
      const maxScroll = Math.max(0, list.scrollWidth - list.clientWidth);
      const endTolerance = Math.max(tolerance, Math.min(24, list.clientWidth * 0.06));
      const hasOverflow = maxScroll > tolerance;
      const atStart = list.scrollLeft <= tolerance;
      const atEnd = list.scrollLeft >= maxScroll - endTolerance;
      rail.classList.toggle('has-overflow', hasOverflow);
      previous.disabled = !hasOverflow || atStart;
      next.disabled = !hasOverflow || atEnd;
      previous.setAttribute('aria-disabled', String(previous.disabled));
      next.setAttribute('aria-disabled', String(next.disabled));
    }}

    function scheduleCourseRailUpdate() {{
      updateCourseRailControls();
      window.requestAnimationFrame(updateCourseRailControls);
    }}

    function scrollCourseRail(direction) {{
      const list = byId('course-option-list');
      if (!list) {{
        return;
      }}
      const firstCard = list.querySelector('.course-card');
      const cardWidth = firstCard ? firstCard.getBoundingClientRect().width : Math.max(240, list.clientWidth * 0.75);
      const gap = 12;
      const maxScroll = Math.max(0, list.scrollWidth - list.clientWidth);
      const target = Math.max(0, Math.min(maxScroll, list.scrollLeft + (direction * (cardWidth + gap))));
      list.scrollTo({{ left: target, behavior: 'smooth' }});
      window.setTimeout(updateCourseRailControls, 260);
    }}

    function selectedDateLabel() {{
      const day = filteredDates().find(item => item.date === selectedDate);
      return day?.displayDate || '';
    }}

    function selectedCourseLabel() {{
      const course = courseOptions.find(item => item.courseId === selectedCourseId);
      return course?.courseName || '';
    }}

    function visibleCourseOptions() {{
      return courseOptions.filter(course => showAllOptions || course.recommended !== false);
    }}

    function syncCourseSelection() {{
      const visibleOptions = visibleCourseOptions();
      if (!visibleOptions.length) {{
        selectedCourseId = '';
        return;
      }}
      if (!visibleOptions.some(course => course.courseId === selectedCourseId)) {{
        selectedCourseId = visibleOptions[0].courseId;
      }}
    }}

    function activeCourseIds() {{
      syncCourseSelection();
      const selected = courseOptions.find(course => course.courseId === selectedCourseId);
      if (!selected) {{
        return new Set();
      }}
      if (compareMode && !selected.fullWidth) {{
        const group = Object.values(optionGroups).find(item => item.courseIds?.includes(selectedCourseId));
        const groupIds = group?.courseIds || optionGroups[selected.family]?.courseIds || [selectedCourseId];
        return new Set(groupIds.filter(courseId => {{
          const course = courseOptions.find(option => option.courseId === courseId);
          return Boolean(course);
        }}));
      }}
      return new Set([selectedCourseId]);
    }}

    function filteredCourses(slot) {{
      const ids = activeCourseIds();
      return slot.courses.filter(course => ids.has(course.courseId));
    }}

    const scheduleTimezone = 'America/New_York';

    function businessNow() {{
      return ResolvedSelectorAvailability.businessNow(scheduleTimezone);
    }}

    function startMinutes(startTime) {{
      return ResolvedSelectorAvailability.startMinutes(startTime);
    }}

    function isPastStart(day, slot, now = businessNow()) {{
      return ResolvedSelectorAvailability.isPastStart(day, slot, now);
    }}

    function selectableStartTimes(day, now = businessNow()) {{
      return ResolvedSelectorAvailability.selectableStartTimes(day, now);
    }}

    function isSelectableDate(day, now = businessNow()) {{
      return Boolean(day && day.date >= now.dateKey && selectableStartTimes(day, now).length);
    }}

    function currentPublicationOptions() {{
      const selected = courseOptions.find(item => item.courseId === selectedCourseId);
      const contexts = selected?.fullWidth === true ? (selected.skillsContexts || []) : [];
      const skillsContext = contexts.length === 1 ? contexts[0].key : selectedSkillsContext;
      return {{...publicationOptions, skillsContext,
        scheduleView:ResolvedSelectorAvailability.scheduleViewProof(resolvedAvailability, publicationOptions.pagePath),
        skillsContextVerified:contexts.some(item => item.key === skillsContext)}};
    }}

    function currentPublicationDates() {{
      const options = currentPublicationOptions();
      const source = options.skillsContextVerified ? (resolvedAvailability?.dates || scheduleDates) : scheduleDates;
      return ResolvedSelectorAvailability.datesForPublication(
        source, resolvedAvailability?.validUntil, Date.now(), nativeClassCapabilities, options
      );
    }}

    function filteredDates() {{
      if (!availabilityReady()) {{
        return [];
      }}
      return CalendarTimeFilters.filterDates(
        ResolvedSelectorAvailability.filterDatesByCourse(currentPublicationDates(), activeCourseIds()),
        timingPreferences.constraints
      );
    }}

    function asapAlternativeDates(now = businessNow()) {{
      if (compareMode || timingPreferences.constraints.active) return [];
      const selected = courseOptions.find(course => course.courseId === selectedCourseId);
      const group = selected ? Object.values(optionGroups).find(item => item.courseIds?.includes(selectedCourseId)) : null;
      const alternativeIds = new Set((group?.courseIds || []).filter(courseId => courseId !== selectedCourseId));
      if (!alternativeIds.size) return [];
      return currentPublicationDates().filter(day =>
        isSelectableDate(day, now) && day.startTimes.some(slot =>
          !isPastStart(day, slot, now) && slot.courses.some(course => alternativeIds.has(course.courseId))
        )
      );
    }}

    function renderAsapAlternative(host) {{
      if (!host || !asapAlternativeDates().length) return false;
      const box = document.createElement('div');
      box.className = 'empty asap-alternative';
      const message = document.createElement('p');
      message.textContent = {alternative_message_js};
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'asap-alternative-button';
      button.textContent = asapOptionLabel;
      button.addEventListener('click', () => {{
        compareMode = true;
        const toggle = byId('compare-toggle');
        if (toggle) toggle.checked = true;
        renderAll();
      }});
      box.append(message, button);
      host.innerHTML = '';
      host.appendChild(box);
      return true;
    }}

    function syncSelection() {{
      const days = filteredDates();
      const now = businessNow();
      const selectableDays = days.filter(day => isSelectableDate(day, now));
      if (!days.length) {{
        selectedDate = '';
        selectedStart = '';
        return days;
      }}
      if (!selectableDays.length) {{
        selectedDate = '';
        selectedStart = '';
        return days;
      }}
      if (!selectableDays.some(day => day.date === selectedDate)) {{
        selectedDate = selectableDays[0].date;
        mobileMonthIndex = Math.max(0, [...new Set(days.map(day => day.date.slice(0, 7)))].indexOf(selectedDate.slice(0, 7)));
      }}
      const day = days.find(item => item.date === selectedDate);
      const starts = selectableStartTimes(day, now);
      if (!starts.some(slot => slot.startTime === selectedStart)) {{
        selectedStart = starts[0]?.startTime || '';
      }}
      return days;
    }}

    function appendAgencyLogo(icon) {{
      const url = {json.dumps(agency_logo_url)};
      if (!url) return;
      icon.classList.add('has-agency-logo');
      const logo = document.createElement('img');
      logo.className = 'course-agency-logo';
      logo.src = url;
      logo.alt = 'American Heart Association';
      logo.loading = 'lazy';
      logo.width = 76;
      logo.height = 76;
      icon.appendChild(logo);
    }}

    function renderCourseOptions() {{
      const host = byId('course-option-list');
      host.innerHTML = '';
      const skillsHost = byId('skills-course-option-list');
      skillsHost.innerHTML = '';
      function skillsButton(course, context) {{
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'course-family-choice skills-session-choice';
        button.dataset.courseId = course.courseId;
        button.dataset.skillsContext = context.key;
        button.setAttribute('aria-pressed', String(course.courseId === selectedCourseId && context.key === selectedSkillsContext));
        const label = document.createElement('strong');
        label.textContent = context.label + ' Skills Session Only — $55';
        const help = document.createElement('span');
        help.textContent = course.clarification;
        button.append(label, help);
        button.addEventListener('click', () => {{
          selectedCourseId = course.courseId;
          selectedSkillsContext = context.key;
          compareMode = false;
          const compare = byId('compare-toggle');
          if (compare) compare.checked = false;
          renderAll();
          document.querySelector('[data-skills-context="' + context.key + '"]')?.focus();
        }});
        return button;
      }}
      if (!groupCourseOptions) {{
        visibleCourseOptions().filter(course => course.fullWidth).forEach(course => {{
          (course.skillsContexts || []).forEach(context => skillsHost.appendChild(skillsButton(course, context)));
        }});
      }}
      if (groupCourseOptions) {{
        host.classList.add('course-family-grid');
        const families = new Map();
        visibleCourseOptions().filter(course => !course.fullWidth).forEach(course => {{
          const key = course.familyGroup || course.courseId;
          if (!families.has(key)) families.set(key, []);
          families.get(key).push(course);
        }});
        families.forEach(courses => {{
          const family = document.createElement('article');
          family.className = 'course-family-card';
          const icon = document.createElement('span');
          icon.className = 'course-icon';
          const image = document.createElement('img');
          image.src = courses[0].imageUrl;
          image.alt = courses[0].familyLabel || courses[0].courseName;
          image.loading = 'lazy';
          icon.appendChild(image);
          appendAgencyLogo(icon);
          const heading = document.createElement('h3');
          heading.textContent = courses[0].familyLabel || courses[0].courseName;
          const choices = document.createElement('div');
          choices.className = 'course-family-choices';
          courses.forEach(course => {{
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'course-family-choice';
            button.dataset.courseId = course.courseId;
            button.setAttribute('aria-pressed', String(course.courseId === selectedCourseId));
            const label = document.createElement('strong');
            label.textContent = course.optionLabel || course.deliveryBadge || deliveryLabel(course.deliveryMode);
            const help = document.createElement('span');
            help.textContent = course.clarification || '';
            const price = document.createElement('span');
            price.className = 'course-price';
            price.textContent = Number.isFinite(Number(course.price)) ? `$${{Number(course.price).toFixed(2)}}` : '';
            button.appendChild(label);
            if (price.textContent) button.appendChild(price);
            button.appendChild(help);
            button.addEventListener('click', () => {{
              selectedCourseId = course.courseId;
              window.LanderWareMotion?.progress(button, byId('date-list'));
              renderAll();
            }});
            choices.appendChild(button);
          }});
          visibleCourseOptions().filter(course => course.fullWidth).forEach(course => {{
            (course.skillsContexts || []).filter(context => context.key === courses[0].familyGroup)
              .forEach(context => choices.appendChild(skillsButton(course, context)));
          }});
          family.append(icon, heading, choices);
          host.appendChild(family);
        }});
        scheduleCourseRailUpdate();
        return;
      }}
      host.classList.remove('course-family-grid');
      visibleCourseOptions().filter(course => !course.fullWidth).forEach(course => {{
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'course-card';
        button.dataset.courseId = course.courseId;
        button.setAttribute('aria-pressed', String(course.courseId === selectedCourseId));
        const icon = document.createElement('span');
        icon.className = 'course-icon';
        if (course.imageUrl) {{
          const image = document.createElement('img');
          image.src = course.imageUrl;
          image.alt = course.imageAlt || course.courseName;
          image.loading = 'lazy';
          if (course.imageFit === 'cover') image.className = 'course-image-cover';
          icon.appendChild(image);
        }} else {{
          const fallback = document.createElement('span');
          fallback.className = 'course-icon-fallback';
          fallback.textContent = course.iconLabel || course.family;
          fallback.setAttribute('aria-hidden', 'true');
          icon.appendChild(fallback);
        }}
        appendAgencyLogo(icon);
        const copy = document.createElement('span');
        copy.className = 'course-copy';
        const title = document.createElement('span');
        title.className = 'course-title';
        title.textContent = course.courseName;
        const delivery = document.createElement('span');
        delivery.className = 'course-delivery';
        delivery.textContent = course.deliveryBadge || deliveryLabel(course.deliveryMode);
        const help = document.createElement('span');
        help.className = 'course-help';
        help.textContent = course.clarification || '';
        const price = document.createElement('span');
        price.className = 'course-price';
        price.textContent = Number.isFinite(Number(course.price)) ? `$${{Number(course.price).toFixed(2)}}` : '';
        copy.append(title, delivery);
        if (price.textContent) copy.appendChild(price);
        copy.appendChild(help);
        button.append(icon, copy);
        const details = course.details || {{}};
        if (details.short_description || details.who_this_is_for || (details.topics_covered || []).length) {{
          const detailBox = document.createElement('details');
          detailBox.className = 'course-details';
          const summary = document.createElement('summary');
          summary.textContent = 'Course details';
          const body = document.createElement('div');
          body.className = 'course-details-body';
          if (details.short_description) {{
            const short = document.createElement('div');
            short.textContent = details.short_description;
            body.appendChild(short);
          }}
          if (details.who_this_is_for) {{
            const audience = document.createElement('div');
            audience.textContent = details.who_this_is_for;
            body.appendChild(audience);
          }}
          if ((details.topics_covered || []).length) {{
            const topics = document.createElement('ul');
            details.topics_covered.slice(0, 5).forEach(topic => {{
              const item = document.createElement('li');
              item.textContent = topic;
              topics.appendChild(item);
            }});
            body.appendChild(topics);
          }}
          if (details.certification_issued) {{
            const cert = document.createElement('div');
            cert.textContent = details.certification_issued;
            body.appendChild(cert);
          }}
          detailBox.append(summary, body);
          button.appendChild(detailBox);
        }}
        button.addEventListener('click', () => {{
          selectedCourseId = course.courseId;
          window.LanderWareMotion?.progress(button, byId('date-list'));
          renderAll();
        }});
        host.appendChild(button);
      }});
      if (!host.children.length) {{
        host.innerHTML = '<div class="empty">No matching times are currently available.</div>';
      }}
      scheduleCourseRailUpdate();
      const showAllToggle = byId('show-all-toggle');
      if (showAllToggle) {{
        showAllToggle.checked = showAllOptions;
      }}
      const compareToggle = byId('compare-toggle');
      if (compareToggle) {{
        compareToggle.checked = compareMode;
      }}
    }}

    function renderDates() {{
      const host = byId('date-list');
      host.innerHTML = '';
      if (!availabilityReady()) {{
        renderAvailabilityPlaceholder();
        return;
      }}
      const days = syncSelection();
      const now = businessNow();
      if (!days.length) {{
        if (!renderAsapAlternative(host)) {{
          host.innerHTML = '<div class="empty">No matching times are currently available.</div>';
        }}
        return;
      }}
      const availableByDate = new Map(days.map(day => [day.date, day]));
      const monthKeys = [];
      days.forEach(day => {{
        const monthKey = day.date.slice(0, 7);
        if (!monthKeys.includes(monthKey)) {{
          monthKeys.push(monthKey);
        }}
      }});
      if (mobileMonthIndex >= monthKeys.length) {{
        mobileMonthIndex = Math.max(0, monthKeys.length - 1);
      }}
      const activeMonthKey = isMobileLayout() ? monthKeys[mobileMonthIndex] : (selectedDate ? selectedDate.slice(0, 7) : monthKeys[mobileMonthIndex]);
      const activeMonthIndex = monthKeys.includes(activeMonthKey) ? monthKeys.indexOf(activeMonthKey) : mobileMonthIndex;
      if (isMobileLayout()) {{
        mobileMonthIndex = activeMonthIndex;
        const nav = document.createElement('div');
        nav.className = 'month-nav';
        const previous = document.createElement('button');
        previous.type = 'button';
        previous.textContent = 'Previous';
        previous.disabled = mobileMonthIndex <= 0;
        previous.addEventListener('click', () => {{
          mobileMonthIndex = Math.max(0, mobileMonthIndex - 1);
          renderDates();
        }});
        const navTitle = document.createElement('div');
        navTitle.className = 'month-nav-title';
        const [activeYear, activeMonth] = monthKeys[mobileMonthIndex].split('-').map(Number);
        navTitle.textContent = new Date(activeYear, activeMonth - 1, 1).toLocaleDateString(undefined, {{ month: 'long', year: 'numeric' }});
        const next = document.createElement('button');
        next.type = 'button';
        next.textContent = 'Next';
        next.disabled = mobileMonthIndex >= monthKeys.length - 1;
        next.addEventListener('click', () => {{
          mobileMonthIndex = Math.min(monthKeys.length - 1, mobileMonthIndex + 1);
          renderDates();
        }});
        nav.append(previous, navTitle, next);
        host.appendChild(nav);
      }}
      const renderedMonthKeys = isMobileLayout() ? [monthKeys[mobileMonthIndex]] : monthKeys.slice(0, 3);
      renderedMonthKeys.forEach(monthKey => {{
        const [year, month] = monthKey.split('-').map(Number);
        const first = new Date(year, month - 1, 1);
        const last = new Date(year, month, 0);
        const section = document.createElement('section');
        section.className = 'month';
        section.dataset.mobileVisible = String(monthKey === monthKeys[mobileMonthIndex]);
        const title = document.createElement('h3');
        title.className = 'month-title';
        title.textContent = first.toLocaleDateString(undefined, {{ month: 'long', year: 'numeric' }});
        const grid = document.createElement('div');
        grid.className = 'calendar-grid';
        ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].forEach(label => {{
          const item = document.createElement('div');
          item.className = 'weekday';
          item.textContent = label;
          grid.appendChild(item);
        }});
        for (let i = 0; i < first.getDay(); i += 1) {{
          const pad = document.createElement('div');
          pad.className = 'calendar-pad';
          grid.appendChild(pad);
        }}
        for (let dayNum = 1; dayNum <= last.getDate(); dayNum += 1) {{
          const dateKey = `${{monthKey}}-${{String(dayNum).padStart(2, '0')}}`;
          const available = availableByDate.get(dateKey);
          if (available) {{
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'day-button';
            const segments = Array(48).fill('');
            const seatedLabels = [];
            const anchorLabels = [];
            const barnacleLabels = [];
            const optionLabels = [];
            let hasSeated = false;
            available.startTimes.forEach(slot => {{
              slot.courses.forEach(course => {{
                // Read the current options before marking each time.
                const role = String(course.schedule_role || course.scheduleRole || '').toLowerCase();
                const isSeated = course.offerType === 'seated_class';
                const [hour, minute] = slot.startTime.split(':').map(Number);
                const startBand = Math.max(0, Math.min(47, hour * 2 + Math.floor(minute / 30)));
                const duration = Number(course.durationMinutes || course.schedulerConsumptionMinutes || 30);
                const endBand = Math.min(48, startBand + Math.max(1, Math.ceil(duration / 30)));
                const segmentState = role === 'anchor' ? 'is-anchor' : (role === 'barnacle' ? 'is-barnacle' : (isSeated ? 'is-seated' : 'is-available'));
                if (isSeated) {{ hasSeated = true; if (!seatedLabels.includes(slot.displayStartTime)) seatedLabels.push(slot.displayStartTime); }}
                if (role === 'anchor' && !anchorLabels.includes(slot.displayStartTime)) anchorLabels.push(slot.displayStartTime);
                else if (role === 'barnacle' && !barnacleLabels.includes(slot.displayStartTime)) barnacleLabels.push(slot.displayStartTime);
                else if (!isSeated && !optionLabels.includes(slot.displayStartTime)) optionLabels.push(slot.displayStartTime);
                for (let band = startBand; band < endBand; band += 1) {{
                  const priority = {{ '': 0, 'is-available': 1, 'is-seated': 2, 'is-barnacle': 3, 'is-anchor': 4 }};
                  if (priority[segmentState] > priority[segments[band]]) segments[band] = segmentState;
                }}
              }});
            }});
            const number = document.createElement('span');
            number.className = 'day-number';
            number.textContent = String(dayNum);
            if (hasSeated) {{ const star = document.createElement('span'); star.className = 'day-star'; star.setAttribute('aria-hidden', 'true'); star.textContent = '★'; number.appendChild(star); }}
            const timeline = document.createElement('span');
            timeline.className = 'day-timeline';
            timeline.setAttribute('aria-hidden', 'true');
            segments.forEach(state => {{ const segment = document.createElement('span'); segment.className = 'day-timeline-segment' + (state ? ' ' + state : ''); timeline.appendChild(segment); }});
            button.append(number, timeline);
            const disabled = !isSelectableDate(available, now);
            if (disabled) {{
              button.classList.add('is-past');
            }}
            button.disabled = disabled;
            button.setAttribute('aria-disabled', String(disabled));
            const scheduledLabels = [...new Set(seatedLabels)];
            const additionalLabels = [...new Set([...optionLabels, ...anchorLabels, ...barnacleLabels])];
            const activityText = [scheduledLabels.length ? 'Scheduled class at ' + scheduledLabels.join(', ') : '', additionalLabels.length ? (showSchedulePreview ? 'possible times at ' : 'additional options at ') + additionalLabels.join(', ') : ''].filter(Boolean).join('; ');
            button.setAttribute('aria-label', available.displayDate + '. ' + activityText + '. ' + (disabled ? 'not bookable; past date or no future ' + scheduleTimezone + ' start times.' : (showSchedulePreview && !scheduledLabels.length ? 'View possible times.' : 'Available.')));
            button.setAttribute('aria-pressed', String(available.date === selectedDate));
            button.addEventListener('click', () => {{
              if (!isSelectableDate(available)) {{
                return;
              }}
              selectedDate = available.date;
              mobileMonthIndex = monthKeys.indexOf(available.date.slice(0, 7));
              selectedStart = selectableStartTimes(available)[0]?.startTime || '';
              window.LanderWareMotion?.progress(button, byId('start-list'));
              renderAll();
            }});
            grid.appendChild(button);
          }} else {{
            const pad = document.createElement('div');
            pad.className = 'calendar-pad';
            pad.textContent = String(dayNum);
            grid.appendChild(pad);
          }}
        }}
        section.append(title, grid);
        host.appendChild(section);
      }});
    }}

    function renderStarts() {{
      const host = byId('start-list');
      host.innerHTML = '';
      if (!availabilityReady()) {{
        renderAvailabilityPlaceholder();
        return;
      }}
      const day = filteredDates().find(item => item.date === selectedDate);
      if (!day || !day.startTimes.length) {{
        host.innerHTML = '<div class="empty">No matching times are currently available.</div>';
        return;
      }}
      const groups = new Map();
      day.startTimes.forEach(slot => {{
        const [hourText] = slot.startTime.split(':');
        const hour = Number.parseInt(hourText, 10);
        const label = hour < 12 ? 'AM' : 'PM';
        if (!groups.has(label)) {{
          groups.set(label, []);
        }}
        groups.get(label).push(slot);
      }});
      groups.forEach((slots, label) => {{
        const group = document.createElement('div');
        group.className = 'start-group';
        const groupLabel = document.createElement('div');
        groupLabel.className = 'start-group-label';
        groupLabel.textContent = label;
        const grid = document.createElement('div');
        grid.className = 'start-grid';
        slots.forEach(slot => {{
        const button = document.createElement('button');
        button.type = 'button';
        const isAnchor = slot.courses.some(course => String(course.schedule_role || course.scheduleRole || '').toLowerCase() === 'anchor');
        const isBarnacle = slot.courses.some(course => String(course.schedule_role || course.scheduleRole || '').toLowerCase() === 'barnacle');
        const isSeated = slot.courses.some(course => course.offerType === 'seated_class');
        button.textContent = (isSeated ? '★ ' : '') + slot.displayStartTime;
        button.classList.add(isAnchor ? 'is-anchor' : (isBarnacle ? 'is-barnacle' : (isSeated ? 'is-seated' : 'is-available')));
        const disabled = isPastStart(day, slot);
        if (disabled) {{
          button.classList.add('is-past');
        }}
        button.disabled = disabled;
        button.setAttribute('aria-disabled', String(disabled));
        const hasNativeOpenOffer = slot.courses.some(course => {{
          const proofAge = Date.now() - Date.parse(course.proofObservedAt);
          return course.offerType === 'dynamic_appointment'
            && course.authority === 'native-full-course.v2' && course.nativeScopeId === 'brian-shipyard-b.v1'
            && course.publicSelectable === true && course.resource === 'Wilmington; Shipyard Blvd'
            && course.location === 'Wilmington; Shipyard Blvd' && Array.isArray(course.sourceSessionIds)
            && /^native-full:[0-9a-f]{{64}}$/.test(course.selectionId || '')
            && proofAge >= 0 && proofAge < 15 * 60 * 1000;
        }});
        const spokenStatus = isSeated ? ' scheduled class' : (hasNativeOpenOffer && !disabled
          ? ' open time; check online availability'
          : (showSchedulePreview ? ' possible time, not bookable online' : ' available option'));
        button.setAttribute('aria-label', slot.displayStartTime + spokenStatus + (disabled ? '; not bookable; past ' + scheduleTimezone + ' start time' : ''));
        button.setAttribute('aria-pressed', String(slot.startTime === selectedStart));
        button.addEventListener('click', () => {{
          if (isPastStart(day, slot)) {{
            return;
          }}
          selectedStart = slot.startTime;
          window.LanderWareMotion?.progress(button, byId('course-list'));
          renderAll();
        }});
          grid.appendChild(button);
        }});
        group.append(groupLabel, grid);
        host.appendChild(group);
      }});
    }}

    function renderCourses() {{
      const host = byId('course-list');
      host.innerHTML = '';
      if (!availabilityReady()) {{
        renderAvailabilityPlaceholder();
        return;
      }}
      const selectedOption = courseOptions.find(option => option.courseId === selectedCourseId);
      if (selectedOption?.fullWidth && selectedOption.skillsContexts?.length > 1 &&
          !selectedOption.skillsContexts.some(context => context.key === selectedSkillsContext)) {{
        host.innerHTML = '<div class="empty">Choose the CPR AED or First Aid CPR AED skills option above.</div>';
        return;
      }}
      const day = filteredDates().find(item => item.date === selectedDate);
      const slot = day?.startTimes.find(item => item.startTime === selectedStart);
      if (!slot || isPastStart(day, slot) || !slot.courses.length) {{
        host.innerHTML = '<div class="empty">No matching times are currently available.</div>';
        return;
      }}
      slot.courses.forEach(course => {{
        const item = document.createElement('article');
        item.className = 'course';
        const role = String(course.schedule_role || course.scheduleRole || '').toLowerCase();
        const isSeated = course.offerType === 'seated_class';
        if (isSeated) item.classList.add('is-seated');
        if (role === 'anchor') item.classList.add('is-anchor');
        if (role === 'barnacle') item.classList.add('is-barnacle');
        const summary = document.createElement('div');
        summary.className = 'selected-summary';
        const title = document.createElement('h3');
        const blsSkillsOnly = (window.location.pathname.toLowerCase() === '/bls.html' ||
          window.location.pathname.toLowerCase() === '/bls-schedule.html') && String(course.courseId) === '210549';
        title.textContent = blsSkillsOnly ? 'In-person Skills Session Only' : course.courseName;
        const dateRow = document.createElement('div');
        dateRow.className = 'selected-summary-row';
        dateRow.textContent = selectedDateLabel();
        const timeRow = document.createElement('div');
        timeRow.className = 'selected-summary-row';
        timeRow.textContent = course.displayStartTime + (Number(course.durationMinutes) > 0 ? ' - ' + course.durationMinutes + ' min' : '');
        const locationRow = document.createElement('div');
        locationRow.className = 'selected-summary-row';
        locationRow.textContent = course.location;
        if (isSeated) {{
          const cue = document.createElement('div');
          cue.className = 'schedule-cue';
          cue.textContent = '★ Scheduled class';
          summary.appendChild(cue);
        }}
        summary.append(title, dateRow, timeRow, locationRow);
        const badge = document.createElement('div');
        badge.className = 'delivery-badge';
        badge.textContent = blsSkillsOnly || String(course.courseId) === '509474' ? 'SKILLS SESSION ONLY' : deliveryLabel(course.deliveryMode);
        if (blsSkillsOnly) {{
          const prerequisite = document.createElement('p');
          prerequisite.textContent = '$55. AHA online course must already be completed; online course is not included.';
          summary.appendChild(prerequisite);
        }}
        const link = document.createElement('a');
        link.className = 'register-link';
{selector_registration_action_script(str(page_config.get("output_path", "docs/bls.html")).removeprefix("docs"))}
        link.addEventListener('click', event => {{
          if (!availabilityReady() || isPastStart(day, {{...slot, courses: [course]}}) ||
              !ResolvedSelectorAvailability.datesForPublication(
                [{{...day, startTimes: [{{...slot, courses: [course]}}]}}], resolvedAvailability?.validUntil, Date.now(), nativeClassCapabilities, currentPublicationOptions()
              ).length) {{
            event.preventDefault();
            loadResolvedAvailability();
          }}
        }});
        item.append(summary, badge);
        item.append(link, requestNotice);
        host.appendChild(item);
        ResolvedSelectorAvailability.applyCustomerCheckout(link, requestNotice, course, registrationContext, action);
      }});
    }}

    function renderBlsCourseTrail() {{
      const crumb = byId('bls-variant-crumb');
      if (!crumb) return;
      const compare = byId('compare-toggle');
      if (compare) compare.checked = compareMode;
      const option = courseOptions.find(course => course.courseId === selectedCourseId);
      const context = option?.skillsContexts?.find(item => item.key === selectedSkillsContext);
      const label = compareMode ? 'All AHA BLS options'
        : context?.label ? context.label + ' Skills Session'
        : option?.optionLabel || option?.courseName;
      crumb.hidden = !label;
      const arrow = crumb.previousElementSibling;
      if (arrow) arrow.hidden = !label;
      if (label) crumb.textContent = label;
      const share = byId('bls-share-url');
      const fragment = option?.deepLinkAliases?.[0];
      if (share) {{
        const url = 'https://www.910cpr.com/bls.html' + (compareMode ? '?view=compare' : '') + (fragment ? '#' + encodeURIComponent(fragment) : '');
        if (share.value !== url) {{
          share.value = url;
          byId('bls-share-status').textContent = '';
        }}
      }}
    }}

    function renderAll() {{
      syncCourseSelection();
      renderBlsCourseTrail();
      if (!availabilityReady()) {{
        renderCourseOptions();
        renderAvailabilityPlaceholder();
        return;
      }}
      syncSelection();
      renderCourseOptions();
      renderDates();
      renderStarts();
      renderCourses();
    }}

    const blsShareToggle = byId('bls-share-toggle');
    if (blsShareToggle) {{
      const bar = blsShareToggle.closest('.bls-breadcrumb-bar');
      const panel = byId('bls-share-panel');
      for (const link of bar.querySelectorAll('nav a[href^="#"]')) {{
        link.addEventListener('click', event => {{
          const heading = byId(link.hash.slice(1));
          if (!heading || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
          event.preventDefault();
          heading.scrollIntoView({{block: 'start'}});
          heading.focus({{preventScroll: true}});
        }});
      }}
      let pinned = false;
      const showShare = open => {{
        panel.hidden = !open;
        blsShareToggle.setAttribute('aria-expanded', String(open));
      }};
      byId('bls-share').hidden = false;
      blsShareToggle.addEventListener('pointerenter', event => {{
        if (event.pointerType === 'mouse') showShare(true);
      }});
      bar.addEventListener('pointerleave', () => {{
        if (!pinned && !panel.contains(document.activeElement)) showShare(false);
      }});
      blsShareToggle.addEventListener('click', () => {{
        pinned = !pinned;
        showShare(pinned);
      }});
      bar.addEventListener('keydown', event => {{
        if (event.key === 'Escape' && !panel.hidden) {{
          pinned = false;
          showShare(false);
          blsShareToggle.focus();
        }}
      }});
      document.addEventListener('click', event => {{
        if (!bar.contains(event.target)) {{
          pinned = false;
          showShare(false);
        }}
      }});
      byId('bls-share-copy').addEventListener('click', async () => {{
        const input = byId('bls-share-url');
        const status = byId('bls-share-status');
        try {{
          await navigator.clipboard.writeText(input.value);
          status.textContent = 'Link copied.';
        }} catch {{
          input.focus();
          input.select();
          status.textContent = 'Link selected. Press Ctrl+C or use Copy.';
        }}
      }});
    }}

    const compareToggle = byId('compare-toggle');
    if (compareToggle) {{
      compareToggle.addEventListener('change', event => {{
        compareMode = event.target.checked;
        renderAll();
      }});
    }}

    const showAllToggle = byId('show-all-toggle');
    if (showAllToggle) {{
      showAllToggle.addEventListener('change', event => {{
        showAllOptions = event.target.checked;
        renderAll();
      }});
    }}

    const courseRailList = byId('course-option-list');
    const courseRailPrevious = document.querySelector('[data-course-rail-prev]');
    const courseRailNext = document.querySelector('[data-course-rail-next]');
    if (courseRailList) {{
      courseRailList.addEventListener('scroll', updateCourseRailControls, {{ passive: true }});
    }}
    if (courseRailPrevious) {{
      courseRailPrevious.addEventListener('click', () => scrollCourseRail(-1));
    }}
    if (courseRailNext) {{
      courseRailNext.addEventListener('click', () => scrollCourseRail(1));
    }}

    window.addEventListener('resize', () => {{
      if (availabilityReady()) {{
        renderDates();
        renderStarts();
      }}
      updateCourseRailControls();
    }});

    const timingPreferences = CalendarTimeFilters.mount(byId('calendar-time-filters'), {{
      showShiftPrompt: true,
      today: () => businessNow().dateKey,
      onChange: () => {{
        mobileMonthIndex = 0;
        renderAll();
      }}
    }});

    showAllOptions = showAllFromDeepLink();
    selectedCourseId = courseIdFromDeepLink() || selectedCourseId;
    renderAll();
    setTimeout(focusDeepLinkedElement, 0);

    window.addEventListener('hashchange', () => {{
      if (byId('bls-variant-crumb') && ['#choose-your-class', '#bls-calendar'].includes(window.location.hash)) return;
      const requestedCourse = courseIdFromDeepLink();
      if (requestedCourse) {{
        selectedCourseId = requestedCourse;
      }}
      renderAll();
      setTimeout(focusDeepLinkedElement, 0);
    }});

    let availabilityRequestId = 0;
    async function loadResolvedAvailability(latest = false) {{
      const requestId = ++availabilityRequestId;
      const keepCurrent = availabilityReady() && !ResolvedSelectorAvailability.publicationNeedsRefresh(resolvedAvailability);
      if (!keepCurrent) {{
        availabilityState = 'checking';
        setAvailabilityMessage('Checking current class times...');
        renderAll();
      }}
      try {{
        const payload = await ResolvedSelectorAvailability.fetchCurrentPublication(availabilityUrl, {{latest, request: fetch}});
        if (requestId !== availabilityRequestId) return;
        resolvedAvailability = payload;
        scheduleDates = ResolvedSelectorAvailability.datesForPublication(payload.dates, payload.validUntil, Date.now(), nativeClassCapabilities, currentPublicationOptions());
        availabilityState = 'ready';
        setAvailabilityMessage('');
        renderAll();
      }} catch (error) {{
        if (requestId !== availabilityRequestId) return;
        console.error(error);
        if (keepCurrent && !ResolvedSelectorAvailability.publicationNeedsRefresh(resolvedAvailability)) return;
        resolvedAvailability = null;
        scheduleDates = [];
        availabilityState = 'failed';
        setAvailabilityMessage('Class times are being refreshed. This page will check again automatically.');
        renderAll();
      }}
    }}

    function refreshVisibleAvailability() {{
      if (document.hidden || availabilityState === 'checking') return;
      if (!availabilityReady() || ResolvedSelectorAvailability.publicationNeedsRefresh(resolvedAvailability)) {{
        return loadResolvedAvailability(true);
      }}
      renderAll();
    }}

    loadResolvedAvailability();
    setInterval(refreshVisibleAvailability, 30000);
    document.addEventListener('visibilitychange', () => {{
      if (!document.hidden && availabilityState !== 'checking') loadResolvedAvailability(true);
    }});
  </script>
</body>
</html>
"""


def run() -> dict[str, Any]:
    payload = build_bls_pilot_schedule()
    return write_page_outputs(payload, REPORT_JSON_PATH, REPORT_MD_PATH, HTML_PATH)


def write_page_outputs(payload: dict[str, Any], report_json_path: Path, report_md_path: Path, html_path: Path) -> dict[str, Any]:
    payload = apply_final_live_availability_guard(payload)
    page_config = payload.get("pageConfig", {})
    availability_path = selector_availability_path(str(payload.get("pageKey") or "selector"))
    report_json_path.parent.mkdir(parents=True, exist_ok=True)
    report_md_path.parent.mkdir(parents=True, exist_ok=True)
    availability_path.parent.mkdir(parents=True, exist_ok=True)
    report_json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report_md_path.write_text(render_report(payload), encoding="utf-8")
    availability_path.write_text(
        json.dumps(public_selector_availability_payload(payload), separators=(",", ":"), ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    output_paths = [report_json_path, report_md_path, availability_path]
    if page_config.get("render_html") is not False:
        html_path.parent.mkdir(parents=True, exist_ok=True)
        rendered_html = render_html(payload)
        html_path.write_text(rendered_html, encoding="utf-8")
        output_paths.append(html_path)
        for alias_output_path in page_config.get("alias_output_paths", []):
            alias_path = ROOT / str(alias_output_path)
            alias_path.parent.mkdir(parents=True, exist_ok=True)
            alias_path.write_text(rendered_html, encoding="utf-8")
            output_paths.append(alias_path)
    legacy_schedule_path = page_config.get("legacy_schedule_path")
    if legacy_schedule_path and page_config.get("render_html") is not False:
        legacy_path = ROOT / str(legacy_schedule_path)
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.write_text(render_redirect_html(legacy_path, html_path, str(page_config.get("title") or "Schedule")), encoding="utf-8")
        output_paths.append(legacy_path)
    return {
        "counts": payload["counts"],
        "availability_source_used": payload["availability_source_used"],
        "availability_fallback_used": payload["availability_fallback_used"],
        "horizon_days": payload["horizonDays"],
        "top_rejection_reasons": dict(Counter(payload.get("rejectionReasonCounts", {})).most_common(10)),
        "output_paths": output_paths,
    }


def render_redirect_html(source_path: Path, target_path: Path, title: str) -> str:
    relative_target = "/" + target_path.relative_to(ROOT / "docs").as_posix()
    escaped_title = html.escape(title)
    escaped_target = html.escape(relative_target, quote=True)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex">
  <meta http-equiv="refresh" content="0; url={escaped_target}">
  <title>{escaped_title} moved | 910CPR</title>
  <script>
    (function() {{
      var target = {json.dumps(relative_target)};
      var query = window.location.search || "";
      var hash = window.location.hash || "";
      window.location.replace(target + query + hash);
    }}());
  </script>
</head>
<body>
  <p>This schedule moved to <a href="{escaped_target}">{escaped_target}</a>.</p>
</body>
</html>
"""


def run_page(page_key: str) -> dict[str, Any]:
    page_config = load_block_schedule_page_configs()[page_key]
    payload = build_block_schedule_page(page_config)
    report_json_path = ROOT / page_config.get("report_json_path", f"data/audit/{page_key}_block_schedule.json")
    report_md_path = ROOT / page_config.get("report_md_path", f"data/audit/{page_key}_block_schedule_report.md")
    html_path = ROOT / page_config["output_path"]
    return write_page_outputs(payload, report_json_path, report_md_path, html_path)


def main() -> int:
    result = run()
    print("BLS block schedule pilot built.")
    print(f"Availability source used: {result['availability_source_used']}")
    print(f"Availability fallback used: {result['availability_fallback_used']}")
    print(f"Horizon days: {result['horizon_days']}")
    for key, value in result["counts"].items():
        print(f"{key}: {value}")
    print("Output files:")
    for path in result["output_paths"]:
        print(f"- {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
