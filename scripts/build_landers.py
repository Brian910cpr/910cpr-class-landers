import json
import re
import hashlib
import random
import argparse
from datetime import datetime
from functools import lru_cache
from html import escape, unescape
from pathlib import Path
from urllib.parse import quote, parse_qs, urlsplit
from zoneinfo import ZoneInfo
from zipfile import ZipFile

try:
    from tqdm import tqdm
except ModuleNotFoundError:
    def tqdm(iterable, **_kwargs):
        return iterable

try:
    from scripts.class_registration_routing import registration_action, rewrite_detail_routes, public_location_display, explicit_nonpublic_visibility
    from scripts.title_cleaner import normalize_course_title, seo_title_for_session
    from scripts.build_metadata import apply_build_metadata, current_build_metadata
    from scripts.public_class_eligibility import session_has_public_class_location
    from scripts.ensure_analytics_tags import ATTRIBUTION_SCRIPT_SNIPPET, GTM_HEAD_SNIPPET, GTM_NOSCRIPT_SNIPPET
except ModuleNotFoundError:
    from class_registration_routing import registration_action, rewrite_detail_routes, public_location_display, explicit_nonpublic_visibility
    from title_cleaner import normalize_course_title, seo_title_for_session
    from build_metadata import apply_build_metadata, current_build_metadata
    from public_class_eligibility import session_has_public_class_location
    from ensure_analytics_tags import ATTRIBUTION_SCRIPT_SNIPPET, GTM_HEAD_SNIPPET, GTM_NOSCRIPT_SNIPPET

TZ = ZoneInfo("America/New_York")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_FILE = ROOT / "docs" / "data" / "schedule_future.json"
CANONICAL_CLASS_REPORT_DATA_FILE = ROOT / "docs" / "data" / "canonical_schedule_from_class_report.json"
PRIMARY_FULL_DATA_FILE = ROOT / "data" / "sessions_current.json"
FALLBACK_FULL_DATA_FILE = ROOT / "docs" / "data" / "schedule.json"
FULL_DATA_FILE = PRIMARY_FULL_DATA_FILE if PRIMARY_FULL_DATA_FILE.exists() else FALLBACK_FULL_DATA_FILE
OUTPUT_DIR = ROOT / "docs" / "classes"
DEBUG_DIR = ROOT / "debug"
RETAINED_CLASS_LANDERS_JSON = DEBUG_DIR / "retained_course_landers_report.json"
RETAINED_CLASS_LANDERS_MD = DEBUG_DIR / "retained_course_landers_report.md"
IMAGES_DIR = ROOT / "docs" / "images"
REVIEWS_SOURCE = ROOT / "data" / "raw" / "reviews"
COURSE_MAP_FILE = ROOT / "data" / "config" / "course_map.json"

GTM_ID = "GTM-PQS8DCBH"
LANDER_CSS_URL = "/css/lander.css?v=20260808-session-discovery"
UPCOMING_LIMIT = 12
REVIEWS_PER_PAGE = 3
MIN_REVIEW_LENGTH = 35
ENTITY_IDENTITY = "Authorized American Heart Association Training Site providing CPR, BLS, ACLS, PALS & Heartsaver courses throughout Coastal North Carolina."
ENTITY_VARIANTS = [
    "910CPR is an Authorized American Heart Association Training Site serving Coastal North Carolina.",
    "We provide AHA BLS, ACLS, PALS, Heartsaver CPR AED and First Aid courses for healthcare providers, workplaces and community responders.",
    "910CPR offers American Heart Association certification courses in Wilmington, Holly Ridge, Jacksonville, Burgaw, Leland and surrounding communities.",
    "For students and professionals who need AHA certification, 910CPR provides scheduled CPR, BLS and advanced cardiac life support training across Coastal NC.",
]
PROHIBITED_PUBLIC_NAMES = ("MedNorth", "Cardio Partners", "Breakthrough Autism")

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def render_gtm_head() -> str:
    return GTM_HEAD_SNIPPET + "\n" + ATTRIBUTION_SCRIPT_SNIPPET


def render_gtm_body() -> str:
    return GTM_NOSCRIPT_SNIPPET


def strip_html(text: str) -> str:
    text = unescape(str(text or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def without_build_metadata(value: str) -> str:
    value = re.sub(r"<!-- BUILD_CODE: .*? -->\s*", "", value, count=1, flags=re.S)
    value = re.sub(r'<meta\s+name=["\']build-date["\'][^>]*>\s*', "", value, count=1, flags=re.I)
    value = re.sub(r'<div\s+class=["\']build-stamp["\'][^>]*>.*?</div>', "", value, count=1, flags=re.I | re.S)
    value = re.sub(r'(build_stamp\s*:\s*)["\'][^"\']*["\']', r'\1""', value, count=1)
    value = re.sub(r'("validFrom"\s*:\s*)"[^"]*"', r'\1""', value, count=1)
    return value.strip()


def display_course_name(course_raw: str) -> str:
    cleaned = normalize_course_title(course_raw) or strip_html(course_raw) or "Course"
    cleaned = re.sub(
        r"\b(CPR\s+Class|Training\s+Class|Class)\b$",
        "",
        cleaned,
        flags=re.I,
    ).strip(" -–—,:;/")
    return cleaned or "Course"


def compact_course_name(course_raw: str) -> str:
    cleaned = display_course_name(course_raw)
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", cleaned).strip()
    return cleaned or display_course_name(course_raw)


@lru_cache(maxsize=1)
def load_course_map() -> dict:
    if not COURSE_MAP_FILE.exists():
        return {"courses_by_id": {}, "courses_by_number": {}}
    try:
        return json.loads(COURSE_MAP_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"courses_by_id": {}, "courses_by_number": {}}


def course_map_entry(course_id: str, course_number: str = "") -> dict:
    course_map = load_course_map()
    by_id = course_map.get("courses_by_id", {}) if isinstance(course_map, dict) else {}
    by_number = course_map.get("courses_by_number", {}) if isinstance(course_map, dict) else {}
    cid = str(course_id or "").strip()
    cnum = str(course_number or "").strip()
    if cid and isinstance(by_id.get(cid), dict):
        return by_id[cid]
    mapped_id = by_number.get(cnum) if cnum else ""
    if mapped_id and isinstance(by_id.get(str(mapped_id)), dict):
        return by_id[str(mapped_id)]
    return {}


def nested_value(mapping: dict, path: tuple[str, ...], default=""):
    current = mapping
    for key in path:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
    return current if current not in (None, "") else default


def normalize_session_record(session: dict) -> dict:
    if "course_name" in session and "registration_url" in session:
        # Native occurrences arrive after the Class Report mapping pass. Resolve
        # their presentation from the same course map, never from the title.
        if session.get("source") == "landerware_event" and session.get("registration_backend") == "landerware":
            entry = course_map_entry(session.get("course_id", ""), session.get("course_number", ""))
            if entry and entry.get("active") is True:
                normalized = dict(session)
                for target, source in {
                    "mapped_family": "family", "mapped_subtype": "subtype",
                    "mapped_certifying_body": "certifying_body", "mapped_delivery_mode": "delivery_mode",
                    "mapped_logo_key": "logo_key", "mapped_clean_title": "official_title",
                    "mapped_short_description": "short_description", "mapped_who_class_for": "who_class_for",
                    "mapped_prerequisites": "prerequisites", "mapped_what_to_expect": "what_to_expect",
                    "mapped_certification_card": "certification_card", "mapped_renewal_info": "renewal_info",
                    "mapped_official_description_source": "official_description_source",
                    "mapped_description_status": "description_status",
                }.items():
                    normalized[target] = entry.get(source)
                normalized["mapping_status"] = "mapped"
                return normalized
        return session

    course = session.get("course", {}) if isinstance(session.get("course"), dict) else {}
    timing = session.get("timing", {}) if isinstance(session.get("timing"), dict) else {}
    location = session.get("location", {}) if isinstance(session.get("location"), dict) else {}
    capacity = session.get("capacity", {}) if isinstance(session.get("capacity"), dict) else {}
    commerce = session.get("commerce", {}) if isinstance(session.get("commerce"), dict) else {}
    status = session.get("status", {}) if isinstance(session.get("status"), dict) else {}
    staffing = session.get("staffing", {}) if isinstance(session.get("staffing"), dict) else {}

    normalized = dict(session)
    normalized.update(
        {
            "session_id": str(session.get("class_id") or session.get("session_id") or "").strip(),
            "course_id": str(course.get("course_id") or session.get("source_course_id") or "").strip(),
            "course_number": str(course.get("course_number") or course.get("course_id") or session.get("source_course_id") or "").strip(),
            "course_name": course.get("mapped_clean_title")
            or session.get("mapped_clean_title")
            or course.get("course_name_primary_clean")
            or course.get("course_name_primary_raw")
            or course.get("course_name_raw")
            or session.get("title")
            or "",
            "course_subtitle": course.get("course_subtitle_text") or "",
            "course_code": course.get("course_code_hint") or "",
            "certifying_body": session.get("mapped_certifying_body") or course.get("mapped_certifying_body") or "",
            "delivery_mode": session.get("mapped_delivery_mode") or course.get("mapped_delivery_mode") or course.get("delivery_mode_hint") or "",
            "start_at": timing.get("start_at") or session.get("start_at") or session.get("start") or session.get("start_datetime") or "",
            "end_at": timing.get("end_at") or session.get("end_at") or session.get("end") or session.get("end_datetime") or "",
            "location_name": location.get("location_name") or session.get("location_name") or session.get("location") or "",
            "location_display": location.get("location_display") or session.get("location_display") or session.get("location") or "",
            "lead_instructor_name": staffing.get("lead_instructor_name") or session.get("lead_instructor_name") or session.get("instructor") or "",
            "price": commerce.get("price") if commerce.get("price") not in (None, "") else session.get("price"),
            "max_students": capacity.get("max_students") if capacity.get("max_students") not in (None, "") else session.get("max_students"),
            "registered_count": capacity.get("registered_count") if capacity.get("registered_count") not in (None, "") else session.get("registered_count"),
            "enrolled_count": capacity.get("registered_count") if capacity.get("registered_count") not in (None, "") else session.get("enrolled_count"),
            "available_seats": capacity.get("available_seats") if capacity.get("available_seats") not in (None, "") else session.get("available_seats"),
            "is_full": capacity.get("is_full") if capacity.get("is_full") not in (None, "") else session.get("is_full"),
            "registration_url": commerce.get("registration_url") or session.get("registration_url") or session.get("registration_link") or session.get("register_url") or "",
            "registration_status": status.get("registration_status") or session.get("registration_status") or "",
            "public_direct_booking": status.get("public_direct_booking") if status.get("public_direct_booking") not in (None, "") else session.get("public_direct_booking"),
            "session_status": status.get("session_status") or session.get("session_status") or "",
            "last_updated_at": status.get("last_updated_at") or session.get("last_updated_at") or "",
            "mapped_family": session.get("mapped_family") or course.get("mapped_family") or "",
            "mapped_subtype": session.get("mapped_subtype") or course.get("mapped_subtype") or "",
            "mapped_certifying_body": session.get("mapped_certifying_body") or course.get("mapped_certifying_body") or "",
            "mapped_delivery_mode": session.get("mapped_delivery_mode") or course.get("mapped_delivery_mode") or "",
            "mapped_logo_key": session.get("mapped_logo_key") or course.get("mapped_logo_key") or "",
            "mapped_clean_title": session.get("mapped_clean_title") or course.get("mapped_clean_title") or "",
            "mapping_status": session.get("mapping_status") or course.get("mapping_status") or "unmapped",
            "mapping_notes": session.get("mapping_notes") or course.get("mapping_notes") or [],
        }
    )
    return normalized


def load_sessions_from_file(path: Path, *, include_non_candidates=False) -> list[dict]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        raw_sessions = data.get("sessions", [])
    elif isinstance(data, list):
        raw_sessions = data
    else:
        raw_sessions = []
    sessions = []
    for item in raw_sessions:
        if not isinstance(item, dict):
            continue
        normalized = normalize_session_record(item)
        if not include_non_candidates and (
            not session_has_public_class_location(item) or not is_session_lander_candidate(normalized)
        ):
            continue
        sessions.append(normalized)
    return sessions


def explicitly_nonpublic_session(session: dict) -> bool:
    """Match the existing class-finder privacy exclusions, not seat counts."""
    return explicit_nonpublic_visibility(session)


def is_privacy_tombstone(html_doc: str) -> bool:
    # Same durable marker contract as refresh_class_registration_routes.
    return ('name="robots" content="noindex,nofollow"' in html_doc
            and "This class is not publicly listed" in html_doc)


def historical_lander_may_render(path: Path) -> bool:
    # A historical source is not authority to revive a prior privacy decision.
    return not is_privacy_tombstone(path.read_text(encoding="utf-8"))


def is_public_direct_bookable_session(session: dict) -> bool:
    """Return whether a public class should get a direct-booking class lander.

    Schedule-future includes closed/full classes as occupancy. Those rows must
    continue to block conflicts, but they must not produce public direct
    booking pages.
    """
    if explicitly_nonpublic_session(session):
        return False
    direct = session.get("public_direct_booking")
    if direct is False or str(direct).strip().lower() == "false":
        return False
    registration_status = str(session.get("registration_status") or "").strip().lower()
    if registration_status in {"closed", "full"}:
        return False
    if session.get("is_full") is True or str(session.get("is_full")).strip().lower() == "true":
        return False
    return verified_enrollware_url(enrollware_url_for_session(session))


def is_session_lander_candidate(session: dict) -> bool:
    """A seated class or an open public Enrollware session deserves a durable page."""
    if explicitly_nonpublic_session(session):
        return False
    register_url = enrollware_url_for_session(session)
    sid = str(session.get("session_id") or "")
    native = (session.get("source") == "landerware_event"
        and session.get("registration_backend") == "landerware"
        and session.get("count_available") is True
        and session.get("workspace_projection_status") == "current"
        and re.fullmatch(r"lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid)
        and register_url == f"https://www.910cpr.com/register/?session={sid}")
    if not native and not verified_enrollware_url(register_url):
        return False
    if native:
        return (session.get("public_direct_booking") is True
            and session.get("registration_status") == "open"
            and (session.get("active_registration_count") or 0) > 0)
    return session_enrolled_count(session) >= 1 or is_public_direct_bookable_session(session)


def is_mapped(session: dict) -> bool:
    return str(session.get("mapping_status") or "").strip().lower() == "mapped"


def structured_family(session: dict) -> str:
    return str(session.get("mapped_family") or "").strip()


def structured_certifying_body(session: dict) -> str:
    return str(session.get("mapped_certifying_body") or session.get("certifying_body") or "").strip()


def structured_subtype(session: dict) -> str:
    return str(session.get("mapped_subtype") or "").strip()


def structured_delivery(session: dict) -> str:
    return str(session.get("mapped_delivery_mode") or session.get("delivery_mode") or "").strip()


def certifying_body_label(value: str) -> str:
    key = str(value or "").strip().upper()
    return {
        "AHA": "American Heart Association",
        "ARC": "American Red Cross",
        "HSI": "Health & Safety Institute",
        "ASHI": "American Safety & Health Institute",
        "USCG": "U.S. Coast Guard",
    }.get(key, str(value or "").strip() or "Unmapped - needs review")


def delivery_type_label(value: str) -> str:
    key = str(value or "").strip().upper()
    return {
        "IP": "In-person classroom",
        "ILT": "In-person classroom",
        "BL": "Blended learning",
        "SS": "Online course + in-person skills session",
        "ONLINE": "Online",
    }.get(key, str(value or "").strip() or "Unmapped - needs review")


def seo_course_phrase(course_name: str) -> str:
    base = display_course_name(course_name)
    lower = base.lower()

    if "bls" in lower and "cpr" not in lower:
        return f"{base} CPR Certification"
    if "acls" in lower and "training" not in lower:
        return f"{base} Training"
    if "pals" in lower and "training" not in lower:
        return f"{base} Training"
    if "heartsaver" in lower and "training" not in lower:
        return f"{base} Training"
    if "cpr" not in lower and "aed" in lower:
        return f"{base} Training"
    return base


def slugify(text: str) -> str:
    text = display_course_name(text).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "course"


def short_slug(text: str, max_len: int = 70) -> str:
    clean = slugify(text)
    digest = hashlib.md5(clean.encode("utf-8")).hexdigest()[:8]
    if len(clean) > max_len:
        clean = clean[:max_len].rstrip("-")
    return f"{clean}-{digest}" if clean else digest


def is_valid_schedule_anchor(value: str) -> bool:
    token = str(value or "").strip()
    return bool(token and token not in {"0", "None", "none", "null", "NULL"})


def js_escape(value: str) -> str:
    if value is None:
        return ""
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def parse_dt(value):
    raw = str(value or "").strip()
    if not raw:
        return None

    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%m/%d/%Y %H:%M",
        "%m/%d/%Y %I:%M %p",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
    )

    for fmt in formats:
        try:
            dt = datetime.strptime(raw, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TZ)
            return dt.astimezone(TZ)
        except Exception:
            pass

    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        return dt.astimezone(TZ)
    except Exception:
        return None


def location_to_city_state(location: str):
    raw = str(location or "").strip()

    if ";" in raw:
        city = raw.split(";")[0].strip()
        return city, "NC"

    if "," in raw:
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        if len(parts) >= 2:
            return parts[0], parts[1]

    if raw:
        return raw, "NC"

    return "Wilmington", "NC"


def clean_location_display(location: str) -> str:
    value = public_location_display(location)
    for prohibited in PROHIBITED_PUBLIC_NAMES:
        value = re.sub(re.escape(prohibited), "", value, flags=re.I).strip(" -–—,;")
    return value


def session_lander_url(session_id: str, *, forward: bool = False) -> str:
    sid = str(session_id or "").strip()
    if not sid:
        return "/schedule.html"
    suffix = "#ForwardToEnrollware" if forward else ""
    return f"/classes/{sid}.html{suffix}"


def enrollware_url_for_session(session: dict) -> str:
    register = str(session.get("registration_url") or "").strip()
    if register:
        return register
    sid = str(session.get("session_id") or "").strip()
    return f"https://coastalcprtraining.enrollware.com/enroll?id={sid}" if sid else ""


def public_registration_url(session: dict) -> str:
    """Use a verified native capability or a truthful class-context request."""
    return registration_action(session)["href"]


def verified_enrollware_url(url: str) -> bool:
    return bool(re.match(r"^https://coastalcprtraining\.enrollware\.com/enroll\?(?:.*&)?id=\d+(?:&.*)?$", str(url or "").strip()))


def explicit_detail_identity(session: dict) -> tuple[str, str] | None:
    """Do not infer a booking namespace or identity from a bare page filename."""
    sid = str(session.get("session_id") or "").strip()
    raw = str(session.get("registration_url") or "").strip()
    try:
        url = urlsplit(raw)
        query = parse_qs(url.query, keep_blank_values=True)
    except ValueError:
        return None
    if url.scheme != "https" or url.fragment or url.username or url.password:
        return None
    if session.get("source") == "landerware_event":
        if (session.get("registration_backend") == "landerware"
                and re.fullmatch(r"lw-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid)
                and raw == f"https://www.910cpr.com/register/?session={sid}"):
            return ("native", sid)
        return None
    if (sid.isdigit() and url.netloc == "coastalcprtraining.enrollware.com"
            and url.path == "/enroll" and query.get("id") == [sid]
            and not any(k.lower() in {"classid", "classschedid", "class_id", "session", "sessionid", "session_id"}
                        or (k.lower() == "id" and k != "id") for k in query)):
        return ("legacy", sid)
    return None


def current_detail_routes(rows: list[dict], now_dt: datetime) -> dict[str, dict]:
    """Admit related booking actions only from an unambiguous current occurrence.

    Include rejected rows in the collision check. This is an action-only
    boundary, not an instruction to remove seats, occupancy, or archived pages.
    """
    by_id: dict[str, list[dict]] = {}
    for row in rows:
        sid = str(row.get("session_id") or "").strip()
        if sid:
            by_id.setdefault(sid, []).append(row)
    admitted = {}
    for sid, candidates in by_id.items():
        if len(candidates) != 1:
            continue
        row = candidates[0]
        start = parse_dt(row.get("start_at"))
        end = parse_dt(row.get("end_at"))
        direct = row.get("public_direct_booking")
        if (not explicit_detail_identity(row) or not start or not end or end <= start
                or start <= now_dt or not str(row.get("course_id") or row.get("course_number") or "").strip()
                or not session_has_public_class_location(row)
                or not is_session_lander_candidate(row)
                or direct is False or str(direct).strip().lower() == "false"
                or is_cancelled_or_full(row)
                or session_lander_status(row, str(row.get("registration_url") or ""), start, now_dt) != "scheduled"):
            continue
        admitted[sid] = row
    return admitted


def public_indexable_session(session: dict, register_url: str) -> bool:
    if explicitly_nonpublic_session(session):
        return False
    status = str(session.get("session_status") or "").strip().lower()
    # Current Class Report-derived records use "active" for real Enrollware sessions.
    # Treat that as published-equivalent only when a verified Enrollware enroll URL exists.
    if status in {"scheduled", "active"} and session.get("source") == "landerware_event":
        # Reuse the existing native identity/projection/registration gates. A
        # canonical URL alone cannot authorize a booking CTA.
        entry = course_map_entry(session.get("course_id", ""), session.get("course_number", ""))
        return bool(
            is_session_lander_candidate(session)
            and session.get("demand_status") == "current"
            and session_has_public_class_location(session)
            and register_url == session.get("registration_url")
            and register_url == f"https://www.910cpr.com/register/?session={session.get('session_id', '')}"
            and entry.get("active") is True
        )
    return status in {"published", "active"} and verified_enrollware_url(register_url)


def session_lander_status(session: dict, register_url: str, dt: datetime | None, now_dt: datetime) -> str:
    raw_status = str(session.get("session_status") or "").strip().lower()
    registration_status = str(session.get("registration_status") or "").strip().lower()
    if raw_status == "proposed":
        return "proposed"
    if "resched" in raw_status or "resched" in registration_status:
        return "rescheduled"
    if "cancel" in raw_status or "cancel" in registration_status:
        return "cancelled"
    if dt and dt <= now_dt:
        return "completed"
    if registration_status in {"closed", "full"} or session.get("is_full") is True or str(session.get("is_full")).strip().lower() == "true":
        return "sold_out"
    if public_indexable_session(session, register_url):
        return "scheduled"
    return "unavailable"


def status_is_indexable(status: str, register_url: str) -> bool:
    return status in {"scheduled", "sold_out", "cancelled", "rescheduled"} and verified_enrollware_url(register_url)


def robots_for_lander_status(status: str, register_url: str) -> str:
    if status_is_indexable(status, register_url):
        return "index,follow"
    if status in {"proposed", "unavailable"}:
        return "noindex,nofollow"
    return "noindex,follow"


def durable_course_hub_from_html(html_doc: str, event_name: str = "") -> str:
    match = re.search(r'data-empty-link=["\'](?P<hub>/[^"\']+\.html)["\']', html_doc, flags=re.I)
    if match:
        return match.group("hub")
    name = normalize_whitespace(event_name).lower()
    if "acls" in name:
        return "/acls.html"
    if "pals" in name:
        return "/pals.html"
    if "bls" in name:
        return "/bls.html"
    if any(token in name for token in ("heartsaver", "first aid", "cpr", "aed")):
        return "/heartsaver.html"
    return "/schedule.html"


def retire_expired_static_lander_html(html_doc: str, now_dt: datetime) -> tuple[str, bool]:
    """Retire an orphaned generated session page using its embedded Event start date."""
    event_match = None
    event_payload = None
    script_pattern = re.compile(
        r'<script\s+type=["\']application/ld\+json["\'][^>]*>\s*(?P<payload>\{.*?\})\s*</script>',
        flags=re.I | re.S,
    )
    for candidate in script_pattern.finditer(html_doc):
        try:
            payload = json.loads(candidate.group("payload"))
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if payload.get("@type") == "Event" and payload.get("startDate"):
            event_match = candidate
            event_payload = payload
            break
    if event_match is None or event_payload is None:
        return html_doc, False

    start_dt = parse_dt(event_payload.get("startDate"))
    if not start_dt or start_dt > now_dt:
        return html_doc, False

    hub = durable_course_hub_from_html(html_doc, str(event_payload.get("name") or ""))
    family = {
        "/bls.html": "BLS",
        "/acls.html": "ACLS",
        "/pals.html": "PALS",
        "/heartsaver.html": "Heartsaver",
    }.get(hub, "910CPR")
    hub_attr = escape(hub, quote=True)

    retired = html_doc[:event_match.start()] + html_doc[event_match.end():]
    retired = re.sub(
        r'<meta\s+name=["\']robots["\']\s+content=["\'][^"\']*["\']\s*/?>',
        '<meta name="robots" content="noindex,follow">',
        retired,
        count=1,
        flags=re.I,
    )
    retired = re.sub(
        r'<meta\s+name=["\']description["\']\s+content=["\'][^"\']*["\']\s*/?>',
        f'<meta name="description" content="This {family} class has ended. View current {family} classes and registration options from 910CPR.">',
        retired,
        count=1,
        flags=re.I,
    )
    retired = re.sub(
        r'<p class="cta-panel-label">.*?</p>',
        '<p class="cta-panel-label">This class has ended</p>',
        retired,
        count=1,
        flags=re.S,
    )
    retired = re.sub(
        r'<p class="cta-panel-copy">.*?</p>',
        f'<p class="cta-panel-copy">Choose a current {family} class below.</p>',
        retired,
        count=1,
        flags=re.S,
    )
    retired = re.sub(
        r'<div class="cta-row">.*?</div>',
        f'<div class="cta-row"><a class="button secondary" href="{hub_attr}">See Upcoming {family} Classes</a></div>',
        retired,
        count=1,
        flags=re.S,
    )
    replacement_inventory = f'''<section id="upcoming-times" class="section-box js-live-session-group" data-empty-link="{hub_attr}" data-empty-link-label="See upcoming {escape(family)} classes" data-full-schedule-link="/schedule.html">
  <h2>Find a current {escape(family)} class</h2>
  <p>This session has ended. Use the current course page for live dates and registration.</p>
  <div class="upcoming-footer-link">
    <a class="button primary" href="{hub_attr}">See Upcoming {escape(family)} Classes</a>
    <a class="button secondary" href="/schedule.html">See all 910CPR classes</a>
  </div>
</section>'''
    retired = re.sub(
        r'<section\s+id="upcoming-times".*?</section>',
        replacement_inventory,
        retired,
        count=1,
        flags=re.I | re.S,
    )
    retired = re.sub(
        r'<aside\s+class="current-courses-sidebar".*?</aside>',
        "",
        retired,
        count=1,
        flags=re.I | re.S,
    )
    retired = re.sub(r'(is_past_session:\s*)false', r'\1true', retired, count=1)
    retired = re.sub(r'(register_url:\s*)"[^"]*"', r'\1""', retired, count=1)
    retired = re.sub(r'(course_page_url:\s*)"[^"]*"', rf'\1"{hub}"', retired, count=1)
    retired = re.sub(r'(class_status:\s*)"[^"]*"', r'\1"completed"', retired, count=1)
    return "\n".join(line.rstrip() for line in retired.splitlines()).rstrip() + "\n", True


def retire_expired_static_landers(now_dt: datetime) -> int:
    retired_count = 0
    for path in OUTPUT_DIR.glob("*.html"):
        if path.name.lower() == "index.html":
            continue
        original = path.read_text(encoding="utf-8", errors="ignore")
        retired, changed = retire_expired_static_lander_html(original, now_dt)
        if changed and retired != original:
            path.write_text(retired, encoding="utf-8")
            retired_count += 1
    return retired_count


def lifecycle_presentation(
    status: str,
    course_label: str,
    city: str,
    type_page_url: str,
    register_url: str,
    successor_url: str = "",
    dt: datetime | None = None,
) -> dict[str, str]:
    course = escape(course_label)
    hub = escape(type_page_url, quote=True)
    if status == "completed":
        return {
            "notice": "This class was held on the date shown below. Looking for an upcoming class?",
            "button": f'<a class="button secondary" href="{hub}">See Upcoming {course} Classes</a>',
            "label": "This class has ended",
            "subhead": f"This {course_label} class was held in {city}. Choose an upcoming class below.",
        }
    if status == "cancelled":
        return {
            "notice": "This class was cancelled. See the next available classes below.",
            "button": f'<a class="button secondary" href="{hub}">See Upcoming {course} Classes</a>',
            "label": "Class cancelled",
            "subhead": f"This {course_label} class in {city} was cancelled. Current options are listed below.",
        }
    if status == "rescheduled":
        replacement = escape(successor_url or type_page_url, quote=True)
        return {
            "notice": "This class time changed. Use the updated class link below.",
            "button": f'<a class="button primary" href="{replacement}">View the Updated Class</a>',
            "label": "Class time changed",
            "subhead": f"This {course_label} class in {city} was rescheduled. Follow the updated class link or choose another current option.",
        }
    if status == "sold_out":
        return {
            "notice": f"This class is full. See the next available {course_label} classes below.",
            "button": f'<a class="button secondary" href="{hub}">See Next Available Classes</a>',
            "label": "This class is full",
            "subhead": f"This {course_label} class in {city} has no seats available. Choose another date below.",
        }
    if status == "scheduled":
        return {
            "notice": "",
            "button": f'<a class="button primary" href="{escape(register_url, quote=True)}">Continue to Registration</a>',
            "label": "Reserve your seat",
            "subhead": f"{session_daypart_phrase(dt).capitalize()} in {city} with direct registration after the class details below.",
        }
    if status == "proposed":
        return {
            "notice": "This time is not yet available for registration.",
            "button": f'<a class="button secondary" href="{hub}">Request a Time</a>',
            "label": "Request a class time",
            "subhead": f"This requested time is not currently bookable. View current {course_label} options or request a class.",
        }
    return {
        "notice": "Registration is not currently available for this class. See upcoming classes below.",
        "button": f'<a class="button secondary" href="{hub}">View Upcoming Classes</a>',
        "label": "Choose another class",
        "subhead": f"Registration is not currently available for this {course_label} class in {city}.",
    }


def render_removed_redirect_page(target_url: str, course_display: str) -> str:
    target = escape(target_url or "/schedule.html", quote=True)
    title = escape(f"{course_display} moved | 910CPR")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,follow">
<meta http-equiv="refresh" content="0; url={target}">
<link rel="canonical" href="https://www.910cpr.com{target if target.startswith('/') else '/schedule.html'}">
</head>
<body>
<p>This session is no longer available. Continue to <a href="{target}">current matching options</a>.</p>
</body>
</html>
"""


def replacement_session_url(session: dict) -> str:
    for key in ("rescheduled_to_session_id", "replacement_session_id", "successor_session_id"):
        value = str(session.get(key) or "").strip()
        if value.isdigit():
            return session_lander_url(value)
    value = str(session.get("rescheduled_to_url") or session.get("replacement_url") or "").strip()
    if value.startswith("/classes/") or verified_enrollware_url(value):
        return value
    return ""


def admitted_successor_url(session: dict, routes: dict[str, dict]) -> str:
    """Historical replacement metadata cannot itself authorize a booking link."""
    raw = replacement_session_url(session)
    match = re.fullmatch(r"/classes/([0-9]+)\.html", raw)
    if match:
        sid = match.group(1)
    elif verified_enrollware_url(raw):
        try:
            values = parse_qs(urlsplit(raw).query, keep_blank_values=True).get("id", [])
        except ValueError:
            return ""
        if len(values) != 1:
            return ""
        sid = values[0]
        if explicit_detail_identity({"session_id": sid, "registration_url": raw}) != ("legacy", sid):
            return ""
    else:
        return ""
    target = routes.get(sid)
    if (target is None or sid == str(session.get("session_id") or "").strip()
            or explicit_detail_identity(target) != ("legacy", sid)
            or not same_course(session, target)):
        return ""
    return session_lander_url(sid)


def time_of_day_label(dt: datetime | None) -> str:
    if not dt:
        return "scheduled"
    if dt.weekday() >= 5:
        return "weekend"
    if dt.hour < 12:
        return "morning"
    if dt.hour < 17:
        return "afternoon"
    return "evening"


def session_daypart_phrase(dt: datetime | None) -> str:
    if not dt:
        return "scheduled session"
    daypart = time_of_day_label(dt)
    if daypart == "weekend":
        return "weekend session"
    return f"{daypart} session"


def session_course_modifier(session: dict, course_display: str) -> str:
    subtype = structured_subtype(session).lower()
    delivery = structured_delivery(session).upper()
    text = f"{subtype} {course_display}".lower()
    if "heartcode" in text or "skills" in text or delivery in {"BL", "SS"}:
        return "HeartCode Skills Session"
    if "renewal" in text:
        return "Renewal Course"
    if "initial" in text or "provider" in text:
        return "Provider Course"
    return "Class"


def dynamic_session_title(session: dict, course_display: str, dt: datetime | None, city: str, state: str) -> str:
    family = course_family_label(course_display, session)
    weekday = dt.strftime("%A") if dt else "Upcoming"
    daypart = time_of_day_label(dt).title()
    modifier = session_course_modifier(session, course_display)
    cert = "AHA " if certifying_body_key(session) == "aha" else ""
    patterns = [
        f"{weekday} {daypart} {cert}{family} {modifier} in {city} {state} | 910CPR",
        f"{cert}{family} {modifier} on {weekday} in {city} {state} | 910CPR",
        f"{daypart} {cert}{family} {modifier} - {city} {state} | 910CPR",
    ]
    seed = int(hashlib.md5(str(session.get("session_id") or course_display).encode("utf-8")).hexdigest(), 16)
    return normalize_whitespace(patterns[seed % len(patterns)])


def dynamic_session_h1(session: dict, course_display: str, dt: datetime | None, city: str) -> str:
    family = course_family_label(course_display, session)
    weekday = dt.strftime("%A") if dt else "Upcoming"
    daypart = time_of_day_label(dt).title()
    modifier = session_course_modifier(session, course_display)
    cert = "AHA " if certifying_body_key(session) == "aha" else ""
    options = [
        f"{weekday} {daypart} {cert}{family} {modifier} in {city}",
        f"Upcoming {cert}{family} {modifier} in {city}",
        f"{session_daypart_phrase(dt).title()} for {cert}{family} in {city}",
    ]
    seed = int(hashlib.md5(f"h1|{session.get('session_id') or course_display}".encode("utf-8")).hexdigest(), 16)
    return normalize_whitespace(options[seed % len(options)])


def session_identity_variant(session_id: str) -> str:
    seed = int(hashlib.md5(f"identity|{session_id}".encode("utf-8")).hexdigest(), 16)
    return ENTITY_VARIANTS[seed % len(ENTITY_VARIANTS)]


def render_session_intro_block(session: dict, course_display: str, dt: datetime | None, city: str, location: str) -> str:
    family = course_family_label(course_display, session)
    date_label = dt.strftime("%A, %B ") + str(dt.day) if dt else "the scheduled date"
    time_label = dt.strftime("%I:%M %p").lstrip("0") if dt else "the listed time"
    daypart = session_daypart_phrase(dt)
    audience = "healthcare students and professionals" if family in {"BLS", "ACLS", "PALS"} else "workplace and community responders"
    seats = session.get("available_seats")
    seats_sentence = ""
    try:
        if seats not in (None, "") and int(seats) > 0:
            seats_sentence = f" {int(seats)} seats are currently shown as available in the registration feed."
    except Exception:
        seats_sentence = ""
    body = structured_certifying_body(session).upper()
    aha_phrase = " from an AHA Training Site" if body == "AHA" else ""
    return f"""
<section class="section-box session-intro-block">
  <h2>This class</h2>
  <p>This {daypart} for {escape(course_display)} is scheduled in {escape(city)} on {escape(date_label)} at {escape(time_label)} for {audience} who need practical certification training{aha_phrase}.{escape(seats_sentence)}</p>
  <p>{escape(session_identity_variant(str(session.get("session_id") or "")))}</p>
</section>
""".strip()


def render_local_reference_block(city: str, state: str, location: str) -> str:
    city_key = city.lower()
    context = {
        "wilmington": "This Wilmington session is convenient for students coming from Shipyard Boulevard, Midtown, Myrtle Grove, Leland, and nearby New Hanover County clinical programs.",
        "holly ridge": "This Holly Ridge area class serves students near Surf City, Hampstead, Sneads Ferry, and the Onslow-Pender coastal corridor.",
        "jacksonville": "This Jacksonville class supports Onslow County students, healthcare teams, military families, and workplaces near Western Boulevard and surrounding communities.",
        "burgaw": "This Burgaw session gives Pender County students a local option without driving into Wilmington for every certification date.",
        "leland": "This Leland area class is convenient for Brunswick County students and workplaces near Belville, Winnabow, and northern Brunswick County.",
        "southport": "This Southport area class helps Brunswick County students find CPR and first aid training closer to the lower Cape Fear coast.",
        "myrtle grove": "This Myrtle Grove area option is close to south Wilmington, Monkey Junction, and Carolina Beach Road corridors.",
    }.get(city_key, f"This session is listed for {city}, {state}, with details preserved from the current 910CPR schedule.")
    location_line = f"Listed location: {location}." if location and not any(re.search(re.escape(p), location, re.I) for p in PROHIBITED_PUBLIC_NAMES) else f"Listed city: {city}, {state}."
    return f"""
<section class="section-box local-reference-block">
  <h2>Local Class Notes</h2>
  <p>{escape(context)}</p>
  <p>{escape(location_line)}</p>
</section>
""".strip()


FAQ_BANK = {
    "BLS": [
        ("Who usually needs AHA BLS Provider?", "AHA BLS Provider is commonly required for nursing, dental, EMS, hospital, and allied health students and staff."),
        ("Is this for renewal or initial certification?", "Use the course title and registration details to confirm whether the session is listed as renewal, initial, or HeartCode skills."),
        ("When should I arrive?", "Plan to arrive a few minutes early so check-in and skills equipment setup do not shorten your class time."),
        ("When are cards issued?", "AHA eCards are processed after successful completion when roster details and course requirements are complete."),
        ("Do HeartCode students need online work first?", "Yes. HeartCode skills sessions require the online portion to be completed before the in-person skills appointment."),
        ("What should I bring?", "Bring the name/email used for registration and any online completion certificate required for blended or HeartCode formats."),
    ],
    "ACLS": [
        ("Who should take ACLS?", "ACLS is intended for clinicians involved in adult cardiovascular emergency response, including nurses, paramedics, respiratory therapists, and providers."),
        ("Is online HeartCode required?", "HeartCode ACLS skills sessions require completion of the online ACLS course before attending the in-person skills check."),
        ("What happens during skills testing?", "Expect practical review, megacode-style scenarios, rhythm and team response practice, and provider-level skills validation."),
        ("When are ACLS cards issued?", "AHA provider eCards are processed after all course requirements are completed and roster details are verified."),
        ("Can I use this for renewal?", "If the listing says renewal or provider renewal, it is intended for students keeping an existing ACLS credential current."),
    ],
    "PALS": [
        ("Who should take PALS?", "PALS is for clinicians who may respond to pediatric respiratory, shock, or cardiac emergencies."),
        ("What should I expect in class?", "The course focuses on pediatric assessment, respiratory support, team response, and treatment priorities for infants and children."),
        ("Is this initial or renewal?", "Check the session title and registration page for the listed format before reserving your seat."),
        ("When should I arrive?", "Arrive a few minutes before the listed start time to complete check-in and prepare for scenario work."),
        ("When are PALS cards issued?", "AHA eCards are processed after successful completion and roster verification."),
    ],
    "Heartsaver": [
        ("Who needs Heartsaver?", "Heartsaver is commonly used by workplace responders, childcare staff, teachers, fitness teams, and community responders."),
        ("Is this a healthcare provider class?", "No. Healthcare provider programs usually require BLS Provider instead of Heartsaver."),
        ("Does this include first aid?", "Some Heartsaver sessions include First Aid CPR AED, while others are CPR AED only. Confirm the exact title before registering."),
        ("When should I arrive?", "Plan to arrive a few minutes early for check-in and skills setup."),
        ("When are cards issued?", "Completion cards are processed after successful class completion and roster details are complete."),
    ],
    "First Aid": [
        ("Who needs First Aid CPR AED?", "This format is common for workplaces, childcare, schools, fitness, construction, and community response roles."),
        ("Does the class include hands-on CPR?", "Most First Aid CPR AED listings include hands-on CPR and AED skills practice."),
        ("What should I bring?", "Bring your registration details and any employer paperwork that must be signed after completion."),
        ("When are cards issued?", "Cards are processed after successful completion and verified roster information."),
    ],
    "HSI": [
        ("Who uses HSI training?", "HSI courses are often used by workplaces and teams that need practical CPR, AED, and First Aid response training."),
        ("Is this an AHA course?", "No. HSI is a separate certifying organization; choose AHA pages when your requirement specifically says American Heart Association."),
        ("What should I bring?", "Bring registration details and any employer documentation needed for completion records."),
    ],
    "ARC": [
        ("Who uses Red Cross training?", "American Red Cross courses are used by many workplaces, community responders, and organizations with ARC-specific requirements."),
        ("Is this an AHA class?", "No. ARC is separate from AHA; choose an AHA class when your school or employer specifically requires American Heart Association."),
        ("When should I arrive?", "Arrive a few minutes early so check-in and skills practice can start on time."),
    ],
}


def faq_family_key(session: dict, course_display: str) -> str:
    body = structured_certifying_body(session).upper()
    family = course_family_label(course_display, session)
    if body == "HSI":
        return "HSI"
    if body == "ARC":
        return "ARC"
    if family == "Heartsaver":
        return "Heartsaver"
    if "first aid" in course_display.lower():
        return "First Aid"
    return family if family in FAQ_BANK else "Heartsaver"


def session_faqs(session: dict, course_display: str, count: int = 4) -> list[tuple[str, str]]:
    bank = FAQ_BANK.get(faq_family_key(session, course_display), FAQ_BANK["Heartsaver"])
    seed = int(hashlib.md5(f"faq|{session.get('session_id') or course_display}".encode("utf-8")).hexdigest(), 16)
    ordered = bank[seed % len(bank):] + bank[: seed % len(bank)]
    return ordered[: max(3, min(count, len(ordered)))]


def render_faq_block(session: dict, course_display: str) -> str:
    items = []
    for question, answer in session_faqs(session, course_display):
        items.append(
            f"""
  <details>
    <summary>{escape(question)}</summary>
    <p>{escape(answer)}</p>
  </details>
""".rstrip()
        )
    return f"""
<section class="section-box session-faq-block">
  <h2>Class FAQ</h2>
{''.join(items)}
</section>
""".strip()


def audience_blurb(course_name: str) -> str:
    lower = course_name.lower()

    if "acls" in lower:
        return (
            "This class is commonly taken by nurses, paramedics, respiratory therapists, "
            "ER staff, ICU staff, and other clinicians who need advanced cardiovascular life support training."
        )
    if "pals" in lower:
        return (
            "This class is commonly taken by pediatric nurses, emergency clinicians, paramedics, "
            "and other providers who care for infants and children."
        )
    if "bls" in lower:
        return (
            "This class is commonly taken by healthcare workers, nursing students, dental staff, "
            "EMS personnel, and others who need professional-level CPR certification."
        )
    if "heartsaver" in lower or "cpr" in lower or "aed" in lower:
        return (
            "This class is commonly taken by teachers, childcare staff, fitness professionals, "
            "security personnel, church staff, office teams, and other workplace responders."
        )

    return (
        "This class supports both individual certification needs and organizations that need reliable, "
        "repeatable safety training for employees."
    )


def corporate_blurb(city: str, course_name: str) -> str:
    return (
        f"910CPR also supports employers in {city} that need documented, renewable training for staff. "
        f"If you need multiple employees trained in {display_course_name(course_name)}, "
        f"group and workplace options may be available."
    )


def absolute_site_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if re.match(r"^https?://", raw, flags=re.I):
        return raw
    if raw.startswith("/"):
        return f"https://www.910cpr.com{raw}"
    return f"https://www.910cpr.com/{raw.lstrip('./')}"


def schema_price(value) -> str:
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    raw = raw.replace("$", "").replace(",", "").strip()
    try:
        amount = float(raw)
    except ValueError:
        return raw
    return f"{amount:.2f}"


def make_schema(
    course_name: str,
    session_dt,
    location_name: str,
    city: str,
    state: str,
    register_url: str,
    *,
    self_url: str = "",
    end_dt=None,
    image_url: str = "",
    description: str = "",
    price=None,
    valid_from_dt=None,
    lifecycle_status: str = "scheduled",
    successor_url: str = "",
) -> str:
    start_iso = session_dt.isoformat() if session_dt else ""
    end_iso = (end_dt or session_dt).isoformat() if (end_dt or session_dt) else ""
    valid_from_iso = (valid_from_dt or session_dt).isoformat() if (valid_from_dt or session_dt) else ""
    schema_name = seo_course_phrase(course_name)
    performer = {
        "@type": "Organization",
        "name": "910CPR",
        "url": "https://www.910cpr.com/",
    }
    availability = "https://schema.org/InStock" if lifecycle_status == "scheduled" else "https://schema.org/SoldOut"
    offer = {
        "@type": "Offer",
        "url": register_url,
        "availability": availability,
        "priceCurrency": "USD",
    }
    price_value = schema_price(price)
    if price_value:
        offer["price"] = price_value
    if valid_from_iso:
        offer["validFrom"] = valid_from_iso

    event_status = {
        "cancelled": "https://schema.org/EventCancelled",
        "rescheduled": "https://schema.org/EventRescheduled",
    }.get(lifecycle_status, "https://schema.org/EventScheduled")
    schema = {
        "@context": "https://schema.org",
        "@type": "Event",
        "@id": f"{self_url}#event" if self_url else "",
        "name": schema_name,
        "url": self_url,
        "sameAs": register_url,
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "eventStatus": event_status,
        "startDate": start_iso,
        "endDate": end_iso,
        "image": absolute_site_url(image_url or default_logo_url()),
        "description": normalize_whitespace(strip_html(description)),
        "performer": performer,
        "location": {
            "@type": "Place",
            "name": location_name,
            "address": {
                "@type": "PostalAddress",
                "addressLocality": city,
                "addressRegion": state,
                "addressCountry": "US",
            },
        },
        "organizer": performer,
        "offers": offer if register_url and lifecycle_status in {"scheduled", "sold_out"} else None,
        "previousStartDate": start_iso if lifecycle_status == "rescheduled" else None,
    }
    if lifecycle_status == "rescheduled" and successor_url:
        schema["sameAs"] = successor_url
    schema = {key: value for key, value in schema.items() if value not in ("", None)}
    return f"""
<script type="application/ld+json">
{json.dumps(schema, indent=2)}
</script>
""".strip()


def sanitize_description_html(html_text: str) -> str:
    html_text = str(html_text or "").strip()
    if not html_text:
        return ""
    html_text = re.sub(
        r"<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>",
        "",
        html_text,
        flags=re.I | re.S,
    )
    return re.sub(r"\s+", " ", html_text).strip()


@lru_cache(maxsize=512)
def load_course_description_html(course_id: str, course_name: str) -> str:
    candidate_dirs = [
        ROOT / "data" / "course_descriptions",
        ROOT / "docs" / "course_descriptions",
        ROOT / "course_descriptions",
        ROOT / "raw" / "course_descriptions",
        ROOT / "raw" / "descriptions",
        ROOT / "data" / "descriptions",
        ROOT / "raw",
    ]

    candidate_names = []
    if course_id:
        candidate_names.append(course_id)

    candidate_names.extend(
        [
            short_slug(course_name),
            slugify(course_name),
            display_course_name(course_name),
        ]
    )

    exts = [".html", ".htm", ".txt"]

    for directory in candidate_dirs:
        if not directory.exists():
            continue

        for name in candidate_names:
            for ext in exts:
                path = directory / f"{name}{ext}"
                if path.exists():
                    return sanitize_description_html(path.read_text(encoding="utf-8", errors="ignore"))

        if course_id:
            for ext in exts:
                matches = sorted(directory.glob(f"{course_id}*{ext}"))
                if matches:
                    return sanitize_description_html(matches[0].read_text(encoding="utf-8", errors="ignore"))

    return ""


@lru_cache(maxsize=256)
def first_existing_image(*names: str) -> str:
    for name in names:
        path = IMAGES_DIR / name
        if path.exists():
            return f"/images/{name}"
    return ""


def default_logo_url() -> str:
    return first_existing_image("logo.png", "Logo.png", "LOGO.png")


def detect_cert_logo(course_name: str) -> str:
    course = course_name.lower()

    if "red cross" in course or course.startswith("arc ") or "arc " in course:
        return first_existing_image("0arc.png", "0ARC.png", "arc.png", "ARC.png")

    if "hsi" in course or "ashi" in course:
        return first_existing_image("0hsi.png", "0HSI.png", "hsi.png", "HSI.png")

    if any(token in course for token in ("aha", "heartsaver", "heartcode", "acls", "pals", "bls")):
        return first_existing_image("0aha.png", "0AHA.png", "aha.png", "AHA.png")

    return ""


def get_course_type_image(course_name: str) -> str:
    course = course_name.lower()

    if "bls" in course:
        return first_existing_image("bls.jpg", "bls.jpeg", "bls.png", "BLS.jpg", "BLS.png")
    if "acls" in course:
        return first_existing_image("acls.jpg", "acls.jpeg", "acls.png", "ACLS.jpg", "ACLS.png")
    if "pals" in course:
        return first_existing_image("pals.jpg", "pals.jpeg", "pals.png", "PALS.jpg", "PALS.png")
    if "heartsaver" in course:
        return first_existing_image(
            "heartsaver.jpg",
            "heartsaver.jpeg",
            "heartsaver.png",
            "Heartsaver.jpg",
            "Heartsaver.png",
        )

    return ""


def course_family_label(course_name: str, session: dict | None = None) -> str:
    if session and is_mapped(session):
        mapped_family = structured_family(session)
        if mapped_family:
            return mapped_family

    lower = display_course_name(course_name).lower()
    if "acls" in lower:
        return "ACLS"
    if "pals" in lower:
        return "PALS"
    if "heartcode" in lower and "bls" in lower:
        return "BLS"
    if "bls" in lower:
        return "BLS"
    if "heartsaver" in lower or "first aid" in lower or "cpr aed" in lower or "cpr/aed" in lower:
        return "Heartsaver"
    return display_course_name(course_name)


def course_type_url(course_name: str) -> str:
    label = course_family_label(course_name)
    if label == "ACLS":
        return "/acls.html"
    if label == "PALS":
        return "/pals.html"
    if label == "BLS":
        return "/bls.html"
    if label == "Heartsaver":
        return "/heartsaver.html"
    return "/schedule.html"


def course_type_url_for_session(session: dict, course_name: str) -> str:
    if is_mapped(session):
        entry = course_map_entry(session.get("course_id", ""), session.get("course_number", ""))
        url = str(entry.get("public_schedule_url") or "").strip()
        if url:
            return url
        label = structured_family(session)
        if label == "ACLS":
            return "/acls.html"
        if label == "PALS":
            return "/pals.html"
        if label == "BLS":
            return "/bls.html"
        if label == "Heartsaver":
            return "/heartsaver.html"
        if label == "USCG":
            return "/uscg-elementary-first-aid-cpr.html"
    return course_type_url(course_name)


def subtype_tokens(course_name: str) -> set[str]:
    lower = display_course_name(course_name).lower()
    tokens = set()
    for token in ("renewal", "initial", "heartcode", "skills", "blended", "instructor"):
        if token in lower:
            tokens.add(token)
    if "new or expired" in lower:
        tokens.add("initial")
    return tokens


def session_city(session: dict) -> str:
    location = clean_location_display(session.get("location_display", "") or session.get("location_name", ""))
    city, _state = location_to_city_state(location)
    return city.lower()


def is_cancelled_or_full(session: dict) -> bool:
    status = str(session.get("session_status") or "").lower()
    if "cancel" in status:
        return True
    if session.get("is_full") is True:
        return True
    seats = session.get("available_seats")
    try:
        return seats is not None and int(seats) <= 0
    except Exception:
        return False


def same_course(session_a: dict, session_b: dict) -> bool:
    a_course_id = str(session_a.get("course_id", "")).strip()
    b_course_id = str(session_b.get("course_id", "")).strip()

    if a_course_id and b_course_id:
        return a_course_id == b_course_id

    a_name = display_course_name(session_a.get("course_name", ""))
    b_name = display_course_name(session_b.get("course_name", ""))
    return a_name == b_name


def same_course_family(session_a: dict, session_b: dict) -> bool:
    if is_mapped(session_a) and is_mapped(session_b):
        return (
            structured_certifying_body(session_a).upper() == structured_certifying_body(session_b).upper()
            and structured_family(session_a).lower() == structured_family(session_b).lower()
        )
    return same_course(session_a, session_b)


def replacement_score(current_session: dict, candidate: dict, now_dt: datetime) -> int:
    current_name = display_course_name(current_session.get("course_name", ""))
    candidate_name = display_course_name(candidate.get("course_name", ""))
    current_start = parse_dt(current_session.get("start_at"))
    candidate_start = candidate.get("_parsed_dt") or parse_dt(candidate.get("start_at"))
    score = 0

    if same_course(current_session, candidate):
        score += 120
    if subtype_tokens(current_name) & subtype_tokens(candidate_name):
        score += 45
    if structured_certifying_body(current_session).upper() == structured_certifying_body(candidate).upper():
        score += 25
    if structured_subtype(current_session).lower() and structured_subtype(current_session).lower() == structured_subtype(candidate).lower():
        score += 22
    if current_start and candidate_start and current_start.weekday() == candidate_start.weekday():
        score += 15
    if current_start and candidate_start:
        minutes = abs((current_start.hour * 60 + current_start.minute) - (candidate_start.hour * 60 + candidate_start.minute))
        if minutes <= 60:
            score += 18
        elif minutes <= 180:
            score += 8
        days_out = max(0, (candidate_start - now_dt).days)
        score += max(0, 30 - min(days_out, 30))
    try:
        if int(candidate.get("registered_count") or candidate.get("enrolled_count") or 0) > 0:
            score += 10
    except Exception:
        pass
    if session_city(current_session) and session_city(current_session) == session_city(candidate):
        score += 18
    try:
        if int(candidate.get("available_seats") or 0) > 0:
            score += 15
    except Exception:
        pass
    return score


def build_future_replacement_index(sessions: list[dict], now_dt: datetime) -> dict[str, dict[str, list[dict]]]:
    index: dict[str, dict[str, list[dict]]] = {"family": {}, "course_id": {}, "course_name": {}}
    for session in sessions:
        dt = parse_dt(session.get("start_at"))
        if not is_future_session(dt, now_dt):
            continue
        if is_cancelled_or_full(session):
            continue
        copy = dict(session)
        copy["_parsed_dt"] = dt
        family = course_family_label(copy.get("course_name", ""), copy)
        index["family"].setdefault(family, []).append(copy)
        course_id = str(copy.get("course_id") or "").strip()
        if course_id:
            index["course_id"].setdefault(course_id, []).append(copy)
        course_name = display_course_name(copy.get("course_name", "")).lower()
        if course_name:
            index["course_name"].setdefault(course_name, []).append(copy)
    for bucket in index.values():
        for rows in bucket.values():
            rows.sort(key=lambda item: item["_parsed_dt"])
    return index


def get_upcoming_sessions(
    current_session: dict,
    sessions: list[dict],
    now_dt: datetime,
    limit: int = UPCOMING_LIMIT,
    future_index: dict[str, dict[str, list[dict]]] | None = None,
) -> list[dict]:
    current_id = str(current_session.get("session_id", "")).strip()
    matches = []
    family = course_family_label(current_session.get("course_name", ""), current_session)
    if future_index is not None:
        course_id = str(current_session.get("course_id") or "").strip()
        course_name = display_course_name(current_session.get("course_name", "")).lower()
        exact = []
        if course_id:
            exact.extend(future_index["course_id"].get(course_id, []))
        if course_name:
            exact.extend(future_index["course_name"].get(course_name, []))
        seen_ids = set()
        candidates = []
        for item in exact + future_index["family"].get(family, [])[:200]:
            sid = str(item.get("session_id") or "")
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            candidates.append(item)
    else:
        candidates = sessions

    for session in candidates:
        if not same_course_family(current_session, session):
            continue

        sid = str(session.get("session_id", "")).strip()
        if sid == current_id:
            continue

        dt = session.get("_parsed_dt") or parse_dt(session.get("start_at"))
        if not is_future_session(dt, now_dt):
            continue
        if is_cancelled_or_full(session):
            continue

        copy = dict(session)
        copy["_parsed_dt"] = dt
        copy["_replacement_score"] = replacement_score(current_session, copy, now_dt)
        matches.append(copy)

    matches.sort(key=lambda item: (-item["_replacement_score"], item["_parsed_dt"]))
    return matches[:limit]


def is_future_session(session_start: datetime | None, now_dt: datetime) -> bool:
    return bool(session_start and session_start > now_dt)


def render_upcoming_sessions_html(upcoming_sessions: list[dict], course_url: str, course_label: str, full_schedule_url: str = "/schedule.html") -> str:
    primary_label = f"See upcoming {course_label} classes"
    if not upcoming_sessions:
        return f"""
<section id="upcoming-times" class="section-box js-live-session-group" data-empty-link="{escape(course_url)}" data-empty-link-label="{escape(primary_label)}" data-full-schedule-link="{escape(full_schedule_url)}">
  <h2>No upcoming sessions available</h2>
  <p>No upcoming sessions are available for this class type right now.</p>
  <div class="upcoming-footer-link">
    <a class="button primary" href="{escape(course_url)}">{escape(primary_label)}</a>
    <a class="button secondary" href="{escape(full_schedule_url)}">See all 910CPR classes</a>
  </div>
</section>
"""

    cards = []
    for session in upcoming_sessions:
        dt = session["_parsed_dt"]
        date_label = dt.strftime("%B %d, %Y")
        time_label = dt.strftime("%I:%M %p").lstrip("0")
        location_label = clean_location_display(session.get("location_display", "")) or "Location TBD"
        sid = str(session.get("session_id") or "").strip()
        register_url = session_lander_url(sid)
        seats = session.get("available_seats")
        seats_label = ""
        if seats not in (None, ""):
            seats_label = f"<div class=\"upcoming-seats\">{escape(str(seats))} seats available</div>"

        cards.append(
            f"""
<div class="upcoming-card js-session-item" data-session-id="{escape(str(session.get('session_id') or ''), quote=True)}" data-start="{escape(dt.isoformat(), quote=True)}" data-end="{escape(str(session.get('end_at') or ''), quote=True)}" data-session-start="{escape(dt.isoformat(), quote=True)}">
  <div class="upcoming-date">{escape(date_label)}</div>
  <div class="upcoming-time">{escape(time_label)}</div>
  <div class="upcoming-location">{escape(location_label)}</div>
  {seats_label}
  <div class="upcoming-actions">
    <a class="button small primary" href="{escape(register_url)}">Book This Class</a>
  </div>
</div>
"""
        )

    heading = f"Latest {course_label} class dates" if upcoming_sessions else "Need a different time?"
    return f"""
<section id="upcoming-times" class="section-box js-live-session-group" data-empty-link="{escape(course_url)}" data-empty-link-label="{escape(primary_label)}" data-full-schedule-link="{escape(full_schedule_url)}">
  <div class="upcoming-head">
    <h2>{escape(heading)}</h2>
    <p>Compare the newest currently bookable dates. Every listed session has its own class page and registration path.</p>
  </div>
  <div class="upcoming-grid">
    {''.join(cards)}
  </div>
  <div class="upcoming-footer-link">
    <a class="text-link strong-link" href="{escape(course_url)}">{escape(primary_label)}</a>
    <a class="text-link" href="{escape(full_schedule_url)}">See all 910CPR classes</a>
  </div>
</section>
"""


def get_other_current_courses(current_session: dict, sessions: list[dict], now_dt: datetime) -> list[dict]:
    """Return the next public session for every other currently offered course."""
    current_course_id = str(current_session.get("course_id") or current_session.get("course_number") or "").strip()
    current_name = display_course_name(current_session.get("course_name", "")).lower()
    next_by_course: dict[str, dict] = {}

    for session in sessions:
        if not is_public_direct_bookable_session(session):
            continue
        dt = session.get("_parsed_dt") or parse_dt(session.get("start_at"))
        if not is_future_session(dt, now_dt):
            continue
        course_id = str(session.get("course_id") or session.get("course_number") or "").strip()
        course_name = display_course_name(session.get("course_name", ""))
        if (current_course_id and course_id == current_course_id) or course_name.lower() == current_name:
            continue
        key = course_id or course_name.lower()
        copy = dict(session)
        copy["_parsed_dt"] = dt
        existing = next_by_course.get(key)
        if existing is None or dt < existing["_parsed_dt"]:
            next_by_course[key] = copy

    return sorted(next_by_course.values(), key=lambda item: (item["_parsed_dt"], display_course_name(item.get("course_name", "")).lower()))


def render_current_courses_sidebar_html(current_courses: list[dict]) -> str:
    if not current_courses:
        return ""
    links = []
    for session in current_courses:
        dt = session["_parsed_dt"]
        sid = str(session.get("session_id") or "").strip()
        course_name = display_course_name(session.get("course_name", ""))
        links.append(
            f'<li><a href="{escape(session_lander_url(sid), quote=True)}">'
            f'<strong>{escape(course_name)}</strong>'
            f'<span>Next: {escape(dt.strftime("%b %d at %I:%M %p").replace(" 0", " "))}</span>'
            '</a></li>'
        )
    return f"""
<aside class="current-courses-sidebar" aria-labelledby="current-courses-heading">
  <h2 id="current-courses-heading">Other current courses</h2>
  <p>Explore the next live session for every other course currently offered by 910CPR.</p>
  <ul>{''.join(links)}</ul>
  <a class="text-link strong-link" href="/schedule.html">View the complete class schedule</a>
</aside>
"""


def session_enrolled_count(session: dict) -> int:
    try:
        return max(0, int(session.get("enrolled_count") or session.get("registered_count") or 0))
    except Exception:
        return 0


def certifying_body_key(session: dict) -> str:
    logo_key = str(session.get("mapped_logo_key") or "").strip().lower()
    if logo_key in {"aha", "arc", "hsi"}:
        return logo_key
    body = structured_certifying_body(session).upper()
    haystack = " ".join(
        str(session.get(key) or "")
        for key in ("course_name", "mapped_clean_title", "course_subtitle", "course_code")
    ).upper()
    text = f"{body} {haystack}"
    if "AMERICAN RED CROSS" in text or re.search(r"\bARC\b", text):
        return "arc"
    if "HEALTH & SAFETY INSTITUTE" in text or "HEALTH AND SAFETY INSTITUTE" in text or re.search(r"\bHSI\b", text):
        return "hsi"
    if "AMERICAN HEART ASSOCIATION" in text or re.search(r"\bAHA\b", text):
        return "aha"
    return ""


def certifying_logo_src(session: dict) -> str:
    return {
        "aha": "/images/0aha.png",
        "arc": "/images/0arc.png",
        "hsi": "/images/0hsi.png",
    }.get(certifying_body_key(session), "")


def format_slug_month(dt: datetime | None) -> str:
    return dt.strftime("%b").upper() if dt else "TBD"


def format_slug_day(dt: datetime | None) -> str:
    return dt.strftime("%d").lstrip("0") if dt else "--"


def format_slug_weekday(dt: datetime | None) -> str:
    return dt.strftime("%a") if dt else ""


def format_slug_date_line(dt: datetime | None) -> str:
    return dt.strftime("%A, %B ") + str(dt.day) if dt else "Date TBA"


def format_slug_time_line(dt: datetime | None) -> str:
    return dt.strftime("%I:%M %p").lstrip("0") if dt else "Time TBA"


def render_modern_day_groups(sessions: list[dict]) -> str:
    groups: list[dict] = []
    by_key: dict[str, dict] = {}
    for session in sessions:
        dt = session.get("_parsed_dt") or parse_dt(session.get("start_at"))
        key = dt.date().isoformat() if dt else f"unknown-{len(groups)}"
        if key not in by_key:
            group = {"key": key, "dt": dt, "sessions": []}
            by_key[key] = group
            groups.append(group)
        by_key[key]["sessions"].append(session)

    cards = []
    for group in groups:
        dt = group["dt"]
        cert_logos: dict[str, str] = {}
        rows = []
        for session in sorted(group["sessions"], key=lambda item: item.get("_parsed_dt") or parse_dt(item.get("start_at")) or datetime.max.replace(tzinfo=TZ)):
            row_dt = session.get("_parsed_dt") or parse_dt(session.get("start_at"))
            location = clean_location_display(session.get("location_display", "")) or "Location TBD"
            title = display_course_name(session.get("course_name", "")) or "910CPR Class"
            action = registration_action(session)
            register_url = action["href"]
            session_id = str(session.get("session_id") or "")
            body_key = certifying_body_key(session)
            logo = certifying_logo_src(session)
            if body_key and logo and body_key not in cert_logos:
                cert_logos[body_key] = logo
            rows.append(
                f"""
          <div class="slug-time-row js-session-item" data-session-id="{escape(session_id, quote=True)}" data-session-start="{escape(row_dt.isoformat() if row_dt else '', quote=True)}" data-session-end="{escape(str(session.get('end_at') or ''), quote=True)}">
            <div class="slug-time-copy">
              <div class="slug-pill-meta-row slug-time-meta">
                <span class="slug-pill-chip">{escape(format_slug_time_line(row_dt))}</span>
                <span class="slug-pill-chip slug-pill-chip-location">{escape(location)}</span>
              </div>
              <div class="slug-time-subtitle">{escape(title)}</div>
            </div>
            <div class="slug-time-actions">
              <a class="button small primary" href="{escape(register_url, quote=True)}" data-original-href="{escape(register_url, quote=True)}" data-session-id="{escape(session_id, quote=True)}">{escape(action["label"])}</a>
            </div>
          </div>
"""
            )
        cert_html = ""
        if cert_logos:
            cert_html = (
                '<div class="slug-day-cert-logos" aria-label="Certifying body">'
                + "".join(
                    f'<img class="slug-day-cert-logo" src="{escape(src, quote=True)}" alt="" loading="lazy" data-certifying-body="{escape(body, quote=True)}">'
                    for body, src in cert_logos.items()
                )
                + "</div>"
            )
        cert_attr = f' data-certifying-body="{escape(next(iter(cert_logos)), quote=True)}"' if len(cert_logos) == 1 else ""
        cards.append(
            f"""
        <article class="slug-day-card"{f' data-session-date="{escape(group["key"], quote=True)}"' if dt else ''}{cert_attr}>
          {cert_html}
          <div class="slug-pill-date">
            <div class="slug-pill-month">{escape(format_slug_month(dt))}</div>
            <div class="slug-pill-day">{escape(format_slug_day(dt))}</div>
            <div class="slug-pill-weekday">{escape(format_slug_weekday(dt))}</div>
          </div>
          <div class="slug-day-main">
            <div class="slug-day-title">{escape(format_slug_date_line(dt))}</div>
            <div class="slug-time-list">{''.join(rows)}</div>
          </div>
        </article>
"""
        )
    return "".join(cards)


def render_modern_inventory_section(title: str, body: str, sessions: list[dict], section_class: str) -> str:
    if not sessions:
        return ""
    return f"""
<section class="slug-inventory-section {escape(section_class, quote=True)}">
  <div class="slug-inventory-head">
    <h3>{escape(title)}</h3>
    <p>{escape(body)}</p>
  </div>
  <div class="slug-pill-list">
    {render_modern_day_groups(sessions)}
  </div>
</section>
""".strip()


def render_past_current_inventory_html(upcoming_sessions: list[dict], course_url: str, course_label: str, full_schedule_url: str = "/schedule.html") -> str:
    full_label = f"See all {course_label} dates" if course_label and course_label != "Course" else "See all current dates"
    if not upcoming_sessions:
        return f"""
<section id="upcoming-times" class="section-box past-current-inventory js-live-session-group" data-empty-link="{escape(course_url, quote=True)}" data-empty-link-label="{escape(full_label, quote=True)}" data-full-schedule-link="{escape(full_schedule_url, quote=True)}">
  <div class="slug-empty">
    <strong>Need this class?</strong>
    <p>This session has passed, but we can help you find the right current option.</p>
    <div class="slug-empty-actions">
      <a class="button primary" href="{escape(course_url, quote=True)}">{escape(full_label)}</a>
      <a class="button secondary" href="tel:+19103955193">Call 910-395-5193</a>
    </div>
  </div>
</section>
""".strip()

    popular: list[dict] = []
    seen: set[str] = set()
    for session in sorted(upcoming_sessions, key=lambda item: (-session_enrolled_count(item), item.get("_parsed_dt") or parse_dt(item.get("start_at")) or datetime.max.replace(tzinfo=TZ))):
        if session_enrolled_count(session) <= 0:
            continue
        sid = str(session.get("session_id") or session.get("registration_url") or "")
        if sid in seen:
            continue
        seen.add(sid)
        popular.append(session)
        if len(popular) >= 4:
            break

    next_available: list[dict] = []
    for session in sorted(upcoming_sessions, key=lambda item: item.get("_parsed_dt") or parse_dt(item.get("start_at")) or datetime.max.replace(tzinfo=TZ)):
        sid = str(session.get("session_id") or session.get("registration_url") or "")
        if sid in seen:
            continue
        seen.add(sid)
        next_available.append(session)
        if len(next_available) >= 6:
            break

    popular_html = render_modern_inventory_section(
        "Popular upcoming classes",
        "Selected upcoming class times with active registrations.",
        popular,
        "slug-popular-section",
    )
    next_html = render_modern_inventory_section(
        "Next available classes",
        "More selected class times to help you compare dates.",
        next_available,
        "slug-scheduled-section",
    )
    return f"""
<section id="upcoming-times" class="section-box past-current-inventory js-live-session-group" data-empty-link="{escape(course_url, quote=True)}" data-empty-link-label="{escape(full_label, quote=True)}" data-full-schedule-link="{escape(full_schedule_url, quote=True)}">
  {popular_html}
  {next_html}
  <section class="slug-escape-hatch">
    <div class="slug-escape-copy">
      <strong>Need a different date or time?</strong>
      <span>These are selected current options. More dates and locations may be available on the full schedule.</span>
    </div>
    <a class="button primary slug-full-schedule-button" href="{escape(course_url, quote=True)}">{escape(full_label)}</a>
  </section>
</section>
""".strip()


def render_retained_course_lander_page(
    *,
    session_id: str,
    course_display: str,
    course_label: str,
    city: str,
    state: str,
    type_page_url: str,
    canonical_url: str,
    inventory_html: str,
    build_stamp: str,
    build_meta,
) -> str:
    page_title = f"{seo_course_phrase(course_display)} Options in {city} {state} | 910CPR"
    meta_description = (
        f"Find current {course_label} options from 910CPR. "
        "This course page preserves the original class path and routes visitors to current available dates."
    )
    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{escape(page_title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{escape(meta_description)}">
<meta name="robots" content="noindex,follow">
<link rel="canonical" href="{escape(canonical_url)}">
<link rel="icon" href="/favicon.ico" sizes="any"><link rel="icon" href="/favicon-910cpr-arches-v1.svg" type="image/svg+xml">
<link rel="stylesheet" href="{LANDER_CSS_URL}">
{render_gtm_head()}
</head>
<body class="lander course-{short_slug(course_display)}">
{render_gtm_body()}
<div class="wrap">
  <div class="page-shell">
    <span id="ForwardToEnrollware" aria-hidden="true"></span>
    <header class="site-brand-bar">
      <a class="site-brand-link" href="/" aria-label="910CPR home">
        <img class="site-brand-logo" src="/images/logo.png" alt="910CPR logo" loading="eager" onerror="this.src='/images/910CPR_wave.jpg';this.onerror=null;">
        <span class="site-brand-wordmark">910CPR</span>
      </a>
      <a class="site-header-phone" href="tel:+19103955193" aria-label="Call 910CPR at 910-395-5193">910-395-5193</a>
    </header>

    <div class="notice">You came here for this course. Current available options are shown below.</div>

    <section class="hero">
      <div class="date-badge">
        <div class="date-month">NOW</div>
        <div class="date-day">+</div>
        <div class="date-weekday">More</div>
      </div>
      <div class="hero-main">
        <div class="eyebrow">{escape(course_display)}</div>
        <h1>Current {escape(course_label)} Options</h1>
        <p class="subhead">This page routes you to current {escape(course_label)} options instead of an unavailable older class registration.</p>
      </div>
      <div class="hero-side">
        <div class="trust-badge">
          <strong>Current schedule first</strong>
          <span>Choose an available class below or use the matching course hub for more options.</span>
        </div>
      </div>
    </section>

    <div class="hero-details">
      <div class="meta-grid">
        <div class="meta-item">
          <div class="meta-label">Course</div>
          <div class="meta-value">{escape(course_display)}</div>
        </div>
        <div class="meta-item">
          <div class="meta-label">Area</div>
          <div class="meta-value">{escape(city)}, {escape(state)}</div>
        </div>
        <div class="meta-item">
          <div class="meta-label">Status</div>
          <div class="meta-value">Current options shown below</div>
        </div>
      </div>
      <div class="cta-panel">
        <p class="cta-panel-label">Need more options?</p>
        <p class="cta-panel-copy">Use the matching course hub to compare current dates, locations, and request-time options.</p>
        <div class="cta-row">
          <a class="button primary" href="{escape(type_page_url, quote=True)}">Need more options?</a>
        </div>
      </div>
    </div>

    {inventory_html}

    <section class="section-box">
      <h2>About This Course</h2>
      <p>{escape(audience_blurb(course_display))}</p>
      <p>910CPR keeps older class paths useful by routing students to current course options when the original class ID is no longer active in the current schedule report.</p>
    </section>

  </div>
</div>
<script>
window.dataLayer = window.dataLayer || [];
window.dataLayer.push({{
  event: "page_context",
  page_type: "course_options",
  session_id: "{escape(session_id)}",
  course_name: "{js_escape(course_display)}",
  register_url: "",
  course_page_url: "{escape(type_page_url)}"
}});
</script>
<script src="/assets/live-sessions.js"></script>
<script src="/assets/session-expiry.js"></script>
</body>
</html>
"""
    return apply_build_metadata(html_doc, build_meta)


def clean_review_text(text: str) -> str:
    text = strip_html(text)
    text = normalize_whitespace(text)
    return text.strip(' "\'')


def compact_reviewer_name(name: str) -> str:
    name = normalize_whitespace(name)
    if not name:
        return "Google Review"

    parts = [p for p in re.split(r"\s+", name) if p]
    if len(parts) == 1:
        return parts[0]

    last_initial = parts[-1][0].upper() + "."
    return f"{parts[0]} {last_initial}"


def review_record_key(author: str, comment: str) -> str:
    raw = f"{author}|{comment}".lower()
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def review_matches_course(course_name: str, comment: str) -> bool:
    lower_course = display_course_name(course_name).lower()
    lower_comment = comment.lower()

    if "bls" in lower_course:
        return "bls" in lower_comment
    if "acls" in lower_course:
        return "acls" in lower_comment
    if "pals" in lower_course:
        return "pals" in lower_comment
    if "heartsaver" in lower_course:
        return "heartsaver" in lower_comment
    if "first aid" in lower_course:
        return "first aid" in lower_comment

    return False


def iter_review_payloads_from_json(data_obj):
    if isinstance(data_obj, dict):
        if isinstance(data_obj.get("reviews"), list):
            yield data_obj["reviews"]
        for value in data_obj.values():
            yield from iter_review_payloads_from_json(value)
    elif isinstance(data_obj, list):
        looks_like_reviews = False
        for item in data_obj:
            if isinstance(item, dict) and (
                "comment" in item
                or "text" in item
                or "reviewer" in item
                or "author_name" in item
                or "starRating" in item
                or "rating" in item
            ):
                looks_like_reviews = True
                break
        if looks_like_reviews:
            yield data_obj
        else:
            for item in data_obj:
                yield from iter_review_payloads_from_json(item)


def parse_review_objects(review_list: list) -> list[dict]:
    parsed = []
    seen = set()

    for item in review_list:
        if not isinstance(item, dict):
            continue

        if item.get("has_text") is False:
            continue

        comment = clean_review_text(item.get("comment", "") or item.get("text", ""))
        if len(comment) < MIN_REVIEW_LENGTH:
            continue

        reviewer = item.get("reviewer", {}) or {}
        author = normalize_whitespace(
            reviewer.get("displayName")
            or item.get("author_name")
            or item.get("name")
            or item.get("author")
            or "Google Review"
        )

        stars_raw = str(item.get("starRating", "")).upper()
        stars_lookup = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5}
        stars = stars_lookup.get(stars_raw)

        if stars is None:
            try:
                stars = int(item.get("rating", 5))
            except Exception:
                stars = 5

        if stars < 4:
            continue

        key = review_record_key(author, comment)
        if key in seen:
            continue
        seen.add(key)

        parsed.append(
            {
                "author": compact_reviewer_name(author),
                "comment": comment,
                "stars": max(1, min(5, int(stars))),
                "created": str(
                    item.get("createTime", "")
                    or item.get("created_at", "")
                    or item.get("created_date", "")
                ).strip(),
            }
        )

    return parsed


def load_reviews() -> list[dict]:
    sources = []

    if REVIEWS_SOURCE.is_file():
        sources.append(REVIEWS_SOURCE)
    elif REVIEWS_SOURCE.exists():
        for ext in ("*.json", "*.zip"):
            sources.extend(sorted(REVIEWS_SOURCE.glob(ext)))

    all_reviews = []
    seen = set()

    for path in sources:
        try:
            if path.suffix.lower() == ".json":
                data_obj = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
                for review_list in iter_review_payloads_from_json(data_obj):
                    for review in parse_review_objects(review_list):
                        key = review_record_key(review["author"], review["comment"])
                        if key not in seen:
                            seen.add(key)
                            all_reviews.append(review)

            elif path.suffix.lower() == ".zip":
                with ZipFile(path) as zf:
                    for name in zf.namelist():
                        if not name.lower().endswith(".json"):
                            continue
                        try:
                            with zf.open(name) as handle:
                                data_obj = json.loads(handle.read().decode("utf-8", errors="ignore"))
                            for review_list in iter_review_payloads_from_json(data_obj):
                                for review in parse_review_objects(review_list):
                                    key = review_record_key(review["author"], review["comment"])
                                    if key not in seen:
                                        seen.add(key)
                                        all_reviews.append(review)
                        except Exception:
                            continue
        except Exception:
            continue

    return all_reviews


def pick_reviews_for_session(
    session_id: str,
    course_id: str,
    course_name: str,
    reviews: list[dict],
    count: int = REVIEWS_PER_PAGE,
) -> list[dict]:
    if not reviews:
        return []

    course_specific = [review for review in reviews if review_matches_course(course_name, review["comment"])]
    general = [review for review in reviews if review not in course_specific]

    seed_value = f"{session_id}|{course_id}|{display_course_name(course_name)}"
    rng = random.Random(hashlib.md5(seed_value.encode("utf-8")).hexdigest())

    chosen = []

    def pull(pool: list[dict], needed: int) -> list[dict]:
        if needed <= 0 or not pool:
            return []
        pool_copy = list(pool)
        rng.shuffle(pool_copy)
        return pool_copy[:needed]

    chosen.extend(pull(course_specific, count))

    if len(chosen) < count:
        already = {review_record_key(review["author"], review["comment"]) for review in chosen}
        remaining_general = [review for review in general if review_record_key(review["author"], review["comment"]) not in already]
        chosen.extend(pull(remaining_general, count - len(chosen)))

    return chosen[:count]


def truncate_review(text: str, max_chars: int = 220) -> str:
    text = normalize_whitespace(text)
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars].rsplit(" ", 1)[0].strip()
    return cut + "..."


def render_reviews_html(selected_reviews: list[dict]) -> str:
    if not selected_reviews:
        return """
<section class="section-box">
  <h2>Why Students Choose 910CPR</h2>
  <div class="reviews-fallback">
    <p>Students consistently choose 910CPR for clear instruction, flexible scheduling, and a supportive learning environment.</p>
  </div>
</section>
"""


def render_review_snippet_html(selected_reviews: list[dict]) -> str:
    if selected_reviews:
        review = selected_reviews[0]
        author = review.get("author", "Google Review")
        comment = truncate_review(review.get("comment", ""), 150)
        return f"""
<section class="trust-snippet" aria-label="Student review">
  <div class="trust-snippet-score">
    <span class="review-stars" aria-label="Five star review">★★★★★</span>
    <strong>Trusted by local students and teams</strong>
  </div>
  <p>“{escape(comment)}” <span>{escape(author)}</span></p>
</section>
"""

    return """
<section class="trust-snippet" aria-label="Student trust">
  <div class="trust-snippet-score">
    <span class="review-stars" aria-label="Five star review">★★★★★</span>
    <strong>Clear instruction. Direct registration. Local training.</strong>
  </div>
  <p>910CPR helps individuals, schools, healthcare teams, and workplaces keep certification current.</p>
</section>
"""


def certification_outcome(session: dict) -> str:
    if not is_mapped(session):
        return "Outcome not mapped - review course metadata before making certification claims."

    family = structured_family(session)
    body = structured_certifying_body(session).upper()
    subtype = structured_subtype(session).lower()
    delivery = structured_delivery(session).upper()

    if body == "AHA" and family in {"BLS", "ACLS", "PALS"}:
        if "heartcode" in subtype or delivery in {"BL", "SS"}:
            return "Provider eCard after successful online coursework and in-person skills completion; commonly valid for 2 years."
        return "Provider eCard after successful completion; commonly valid for 2 years."

    if body == "AHA" and family == "Heartsaver":
        return "Heartsaver completion card after successful completion; commonly valid for 2 years."

    if family == "USCG":
        return "Course documentation for the listed USCG-aligned first aid and CPR session."

    return "Certification or completion documentation as listed for this mapped course."


def same_day_note(session: dict) -> str:
    if not is_mapped(session):
        return ""
    family = structured_family(session)
    body = structured_certifying_body(session).upper()
    if body == "AHA" and family in {"BLS", "ACLS", "PALS", "Heartsaver"}:
        return "Same-day card processing when course requirements and roster details are complete."
    return ""


def render_confidence_block(session: dict) -> str:
    if is_mapped(session):
        family = structured_family(session) or "Mapped course"
        subtype = structured_subtype(session)
        course_type = f"{family} - {subtype}" if subtype else family
        cert_body = certifying_body_label(structured_certifying_body(session))
        delivery = delivery_type_label(structured_delivery(session))
        outcome = certification_outcome(session)
        same_day = same_day_note(session)
    else:
        cert_body = "Unmapped - needs review"
        course_type = "Unmapped course metadata"
        delivery = "Unmapped - needs review"
        outcome = "Course outcome not shown because the structured course mapping is missing."
        same_day = ""

    same_day_html = f"<li>{escape(same_day)}</li>" if same_day else ""
    return f"""
<section class="confidence-block" aria-label="Course confidence">
  <div class="confidence-item">
    <span>Certifying body</span>
    <strong>{escape(cert_body)}</strong>
  </div>
  <div class="confidence-item">
    <span>Course type</span>
    <strong>{escape(course_type)}</strong>
  </div>
  <div class="confidence-item">
    <span>Delivery</span>
    <strong>{escape(delivery)}</strong>
  </div>
  <div class="confidence-item confidence-outcome">
    <span>What you receive</span>
    <ul>
      <li>{escape(outcome)}</li>
      {same_day_html}
    </ul>
  </div>
</section>
"""


def course_description_paragraphs(session: dict) -> list[str]:
    if not is_mapped(session):
        return [
            "This session is present in the 910CPR schedule, but its structured course mapping is missing or uncertain.",
            "To avoid routing students to the wrong certifying body or course family, this page does not infer certification details from the raw Enrollware title.",
        ]

    body = structured_certifying_body(session).upper()
    family = structured_family(session)
    subtype = structured_subtype(session).lower()
    delivery = structured_delivery(session).upper()

    if body == "AHA" and family == "BLS":
        if "heartcode" in subtype or delivery in {"BL", "SS"}:
            return [
                "This is the American Heart Association BLS Provider HeartCode skills session. Students complete the AHA online HeartCode BLS coursework first, then use this appointment for hands-on skills practice and testing.",
                "It is built for healthcare and clinical roles that need AHA BLS Provider certification while using the blended-learning pathway, including high-quality CPR, AED use, ventilation practice, choking response, and team communication.",
            ]
        if "renewal" in subtype:
            return [
                "This is the American Heart Association BLS Provider renewal class for students who already work at the healthcare-provider level and need to keep their BLS current.",
                "The class focuses on high-quality CPR, AED use, ventilations, choking response, and team response for adult, child, and infant emergencies.",
            ]
        return [
            "This is the American Heart Association BLS Provider course for healthcare providers and students entering clinical programs.",
            "The class covers high-quality CPR, AED use, ventilations, choking response, and team-based basic life support for adult, child, and infant patients.",
        ]

    if body == "AHA" and family == "ACLS":
        if "heartcode" in subtype or delivery in {"BL", "SS"}:
            return [
                "This is the American Heart Association ACLS HeartCode skills session. Students complete the online ACLS portion first, then attend this session for hands-on skills testing.",
                "It is intended for clinicians who manage or participate in adult cardiovascular emergency response and need the AHA ACLS Provider pathway, including stroke recognition, postarrest care, and coordinated team response.",
            ]
        return [
            "This is the American Heart Association ACLS Provider course for clinicians involved in adult cardiovascular emergency care.",
            "The class reinforces systematic assessment, effective team dynamics, rhythm recognition, pharmacology concepts, stroke recognition, and management of cardiac arrest and peri-arrest situations.",
        ]

    if body == "AHA" and family == "PALS":
        return [
            "This is the American Heart Association PALS Provider course for clinicians who respond to pediatric respiratory, shock, and cardiac emergencies.",
            "The class emphasizes pediatric assessment, respiratory support, high-performance team response, and treatment priorities for infants and children in urgent care settings.",
        ]

    if body == "AHA" and family == "Heartsaver":
        if "pediatric" in subtype:
            return [
                "This AHA Heartsaver Pediatric First Aid CPR AED session is designed for childcare providers, caregivers, teachers, and others responsible for children.",
                "It combines practical first aid, CPR, AED, choking, asthma, seizure, allergic reaction, heat illness, and injury response training in the format listed for this session.",
            ]
        if "cpr" in subtype and "first aid" not in subtype:
            return [
                "This AHA Heartsaver CPR AED class is for workplace and community responders who need CPR and AED training without the first aid module.",
                "It is a practical non-healthcare-provider course for adults who need a recognized CPR AED credential for work, school, or volunteering, with adult and child choking response reinforced during skills practice.",
            ]
        return [
            "This AHA Heartsaver First Aid CPR AED class is for workplace, school, childcare, fitness, church, and community responders.",
            "It combines first aid, CPR, AED, choking, opioid emergency awareness, stroke recognition, seizure response, asthma assistance, burns, environmental emergencies, and other practical response skills for people who need a recognized non-healthcare-provider certification.",
        ]

    if family == "USCG":
        return [
            "This USCG Elementary First Aid | CPR session is the maritime-focused first aid and CPR option listed in the 910CPR schedule.",
            "It is intended for students who need the specific USCG-aligned course shown here, with the delivery format and registration link preserved from the source session.",
        ]

    return [
        f"This is a mapped {certifying_body_label(body)} {family} session from the 910CPR schedule.",
        "The page uses structured course metadata for certifying body, course family, delivery type, and registration routing.",
    ]


def who_for_paragraphs(session: dict, course_display: str) -> list[str]:
    if not is_mapped(session):
        return [
            "This page needs course mapping review before a specific audience recommendation is shown.",
            "Use the registration link only after confirming the course is the version your employer, school, or agency requested.",
        ]

    body = structured_certifying_body(session).upper()
    family = structured_family(session)
    subtype = structured_subtype(session).lower()

    if body == "AHA" and family == "BLS":
        return [
            "This is the class most nursing, EMS, dental, hospital, and clinical programs mean when they ask for AHA BLS.",
            "Good fit if your employer or school specifically asked for American Heart Association BLS Provider. If you are not sure which version you need, BLS is usually the safer choice for healthcare roles.",
        ]
    if body == "AHA" and family == "ACLS":
        return [
            "Good fit for nurses, paramedics, respiratory therapists, physicians, advanced-practice providers, and clinical teams involved in adult cardiac emergency response.",
            "Choose this when your employer, hospital, or program specifically asks for American Heart Association ACLS Provider.",
        ]
    if body == "AHA" and family == "PALS":
        return [
            "Good fit for pediatric, emergency, transport, ICU, and clinical roles that may respond to seriously ill or injured infants and children.",
            "Choose this when your employer, hospital, or program specifically asks for American Heart Association PALS Provider.",
        ]
    if body == "AHA" and family == "Heartsaver":
        if "pediatric" in subtype:
            return [
                "Good fit for childcare providers, teachers, camp staff, babysitters, foster/adoptive parents, and teams responsible for children.",
                "If your requirement says AHA Heartsaver Pediatric First Aid CPR AED, this is the right family to compare against.",
            ]
        return [
            "Good fit for teachers, childcare staff, fitness professionals, security teams, office staff, church teams, construction crews, and other workplace responders.",
            "If your role is not healthcare but you need a recognized CPR, AED, and first aid card, Heartsaver is usually the version employers mean.",
        ]
    if family == "USCG":
        return [
            "Good fit for maritime students and working crews who were told to complete Elementary First Aid | CPR for a Coast Guard-related requirement.",
            "Use this page when the requested course specifically matches the USCG Elementary First Aid | CPR wording shown here.",
        ]
    return [audience_blurb(course_display), corporate_blurb("your area", course_display)]


def render_course_description_section(session: dict, fallback_html: str) -> str:
    description_html = fallback_html if is_mapped(session) else ""
    if description_html:
        return f"""
<section class="section-box course-description-priority">
  <h2>Course Description</h2>
  <div class="description-html">
    {description_html}
  </div>
</section>
"""

    paragraphs = "\n".join(f"    <p>{escape(text)}</p>" for text in course_description_paragraphs(session))
    return f"""
<section class="section-box course-description-priority">
  <h2>Course Description</h2>
  <div class="description-html">
{paragraphs}
  </div>
</section>
"""


def guideline_update_points(session: dict) -> list[str]:
    if not is_mapped(session):
        return []

    body = structured_certifying_body(session).upper()
    family = structured_family(session)
    subtype = structured_subtype(session).lower()
    points: list[str] = []

    if family in {"BLS", "ACLS", "PALS"}:
        points.append("Current CPR and ECC training emphasizes high-quality compressions, AED use, ventilation when indicated, and clear team communication.")
        if family == "BLS":
            points.append("For opioid-related respiratory arrest, hands-only CPR is not always enough. Training reinforces EMS activation, naloxone access when available, and CPR with breaths when breathing is absent or abnormal.")
        if family in {"ACLS", "PALS"}:
            points.append("Advanced courses keep recognition, assessment, and coordinated response at the center of the scenario, including respiratory emergencies and time-sensitive cardiovascular care.")

    if family == "Heartsaver" or body in {"ARC", "HSI"} or "first aid" in subtype:
        points.extend(
            [
                "First aid content is framed around fast recognition, EMS activation, and practical action while help is on the way.",
                "Choking response follows the current pattern: adults and children receive 5 back blows and 5 abdominal thrusts; infants receive 5 back blows and 5 chest thrusts.",
                "Opioid emergency content highlights recognition, naloxone availability, CPR with breaths for respiratory arrest, and why hands-only CPR may not be enough.",
                "Stroke content uses FAST recognition, urgent EMS activation, and avoids treating stroke as an older-adult-only problem.",
                "Seizure response focuses on protecting from injury, not restraining the person, placing nothing in the mouth, and calling EMS for prolonged, repeated, first-time, injured, breathing-compromised, water-related, pregnant, diabetic, or pediatric febrile seizure concerns.",
                "Asthma support includes helping with the person's prescribed bronchodilator, using a spacer when available, and understanding that an improvised spacer may help when a standard spacer is not available.",
                "Environmental first aid includes rapid cooling for severe heat illness, ice water immersion when available, safe rewarming for cold exposure, and avoiding harmful warming methods.",
                "Additional first aid topics include ticks, stings, burns, eye injuries, poison ivy/oak exposure, and pulse oximetry limitations.",
            ]
        )

    return points


def render_guideline_update_section(session: dict) -> str:
    points = guideline_update_points(session)
    if not points:
        return ""
    items = "\n".join(f"    <li>{escape(point)}</li>" for point in points)
    return f"""
<section class="section-box guideline-update-section">
  <h2>Current Guideline Focus</h2>
  <p>910CPR keeps public course pages practical and class-first while aligning response language with current AHA, Red Cross, and certifying-agency first aid and CPR guidance.</p>
  <ul>
{items}
  </ul>
</section>
"""


def render_who_for_section(session: dict, course_display: str) -> str:
    paragraphs = "\n".join(f"  <p>{escape(text)}</p>" for text in who_for_paragraphs(session, course_display))
    return f"""
<section class="section-box">
  <h2>Who This Class Is For</h2>
{paragraphs}
</section>
"""

    cards = []
    for review in selected_reviews:
        stars = "★" * int(review.get("stars", 5))
        comment = truncate_review(review.get("comment", ""))
        author = review.get("author", "Google Review")
        cards.append(
            f"""
<div class="review-card">
  <div class="review-stars" aria-label="Five star review">{stars}</div>
  <p class="review-text">“{escape(comment)}”</p>
  <div class="review-author">{escape(author)}</div>
</div>
"""
        )

    return f"""
<section class="section-box">
  <h2>Why Students Choose 910CPR</h2>
  <div class="reviews-grid">
    {''.join(cards)}
  </div>
</section>
"""


TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>{page_title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="{meta_description}">
<meta name="robots" content="{robots_value}">
<link rel="canonical" href="{canonical_url}">
<meta property="og:type" content="website">
<meta property="og:title" content="{page_title}">
<meta property="og:description" content="{meta_description}">
<meta property="og:url" content="{canonical_url}">
<meta property="og:image" content="{social_image_url}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{page_title}">
<meta name="twitter:description" content="{meta_description}">
<meta name="twitter:image" content="{social_image_url}">
<link rel="icon" href="/favicon.ico" sizes="any"><link rel="icon" href="/favicon-910cpr-arches-v1.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/images/logo.png">
<link rel="stylesheet" href="{LANDER_CSS_URL}">
{gtm_head}
{schema_block}
</head>
<body class="lander course-{course_slug}">
{gtm_body}
<div class="wrap">
  <div class="page-shell">
    <span id="ForwardToEnrollware" aria-hidden="true"></span>
    <header class="site-brand-bar">
      <a class="site-brand-link" href="/" aria-label="910CPR home">
        <img class="site-brand-logo" src="/images/logo.png" alt="910CPR logo" loading="eager" onerror="this.src='/images/910CPR_wave.jpg';this.onerror=null;">
        <span class="site-brand-wordmark">910CPR</span>
      </a>
      <a class="site-header-phone" href="tel:+19103955193" aria-label="Call 910CPR at 910-395-5193">910-395-5193</a>
    </header>

    {state_notice}

    {anchor_banner}

    {top_inventory_html}

    <section class="hero">

      <div class="date-badge">
        <div class="date-month">{month_abbr}</div>
        <div class="date-day">{day_num}</div>
        <div class="date-weekday">{weekday}</div>
      </div>

      <div class="hero-main">
        <div class="eyebrow">{course}</div>
        <h1>{session_h1}</h1>
        <p class="subhead">{hero_subhead}</p>
      </div>

      <div class="hero-side">
        {cert_logo_html}
        <div class="trust-badge">
          <strong>{trust_badge_title}</strong>
          <span>{trust_badge_copy}</span>
        </div>
      </div>

    </section>

    <div class="hero-details">

      <div class="meta-grid">
        <div class="meta-item">
          <div class="meta-label">Date</div>
          <div class="meta-value">{date}</div>
        </div>
        <div class="meta-item">
          <div class="meta-label">Time</div>
          <div class="meta-value">{time}</div>
        </div>
        <div class="meta-item">
          <div class="meta-label">Location</div>
          <div class="meta-value">{location}</div>
        </div>
      </div>

      <div class="cta-panel">
        <p class="cta-panel-label">{cta_panel_label}</p>
        <p class="cta-panel-copy">{hero_subhead}</p>

        <div class="cta-row">
          {button_html}
        </div>
      </div>

    </div>

    {confidence_block_html}

    {session_intro_html}

    {local_reference_html}

    {review_snippet_html}

    {course_description_section}

    {guideline_update_section}

    <div class="lander-discovery-layout">
      <div class="lander-latest-sessions">
        {upcoming_sessions_html}
      </div>
      {current_courses_sidebar_html}
    </div>

    {brand_strip_html}

    {who_for_section}

    {faq_block_html}

    {reviews_html}

  </div>
</div>

<script>
window.dataLayer = window.dataLayer || [];

const pageContext = {{
  page_type: "session",
  session_id: "{session_id}",
  course_id: "{course_id}",
  course_name: "{course_js}",
  course_slug: "{course_slug}",
  location_name: "{location_js}",
  is_past_session: {is_past_js},
  register_url: "{register_js}",
  schedule_url: "{schedule_url}",
  course_page_url: "{course_page_url}",
  class_status: "{public_status_js}"
}};

window.dataLayer.push({{
  event: "page_context",
  ...pageContext
}});

(function () {{
  var shouldForward = window.location.hash === "#ForwardToEnrollware" || new URLSearchParams(window.location.search).get("go") === "enroll";
  if (!shouldForward || !pageContext.register_url) return;
  var notice = document.createElement("div");
  notice.className = "notice enroll-forward-notice";
  notice.textContent = "Opening secure registration...";
  var shell = document.querySelector(".page-shell");
  if (shell) shell.insertBefore(notice, shell.firstElementChild ? shell.firstElementChild.nextSibling : null);
  window.setTimeout(function () {{
    window.location.href = pageContext.register_url;
  }}, 1700);
}})();
</script>
<script src="/assets/live-sessions.js"></script>
<script src="/assets/session-expiry.js"></script>

</body>
</html>
"""


def resolve_data_file(dataset: str, data_file: str | None) -> Path:
    if data_file:
        return (ROOT / data_file).resolve()
    if dataset == "full":
        return FULL_DATA_FILE
    if CANONICAL_CLASS_REPORT_DATA_FILE.exists():
        try:
            payload = json.loads(CANONICAL_CLASS_REPORT_DATA_FILE.read_text(encoding="utf-8"))
            if payload.get("build", {}).get("source_mode") == "class_report_authoritative":
                return CANONICAL_CLASS_REPORT_DATA_FILE
        except Exception:
            pass
    return DEFAULT_DATA_FILE


def determine_course_review_needed(session: dict) -> bool:
    if is_mapped(session):
        return False
    return not display_course_name(session.get("course_name", ""))


def write_retained_course_landers_report(
    data_file: Path,
    canonical_sessions: list[dict],
    render_sessions: list[dict],
    deleted_page_ids: list[str] | None = None,
) -> dict:
    deleted_page_ids = deleted_page_ids or []
    active_ids = {str(session.get("session_id") or "").strip() for session in canonical_sessions if str(session.get("session_id") or "").strip()}
    render_by_id = {str(session.get("session_id") or "").strip(): session for session in render_sessions if str(session.get("session_id") or "").strip()}
    existing_page_ids = {path.stem for path in OUTPUT_DIR.glob("*.html") if path.name.lower() != "index.html"}

    live_specific_class_pages = []
    retained_course_landers = []
    needs_review = []

    for class_id in sorted(active_ids | existing_page_ids):
        path = OUTPUT_DIR / f"{class_id}.html"
        if class_id in active_ids:
            live_specific_class_pages.append({
                "class_id": class_id,
                "path": str(path.relative_to(ROOT)).replace("\\", "/"),
            })
            continue

        session = render_by_id.get(class_id)
        item = {
            "class_id": class_id,
            "path": str(path.relative_to(ROOT)).replace("\\", "/"),
            "reason": "class_id_missing_from_current_report",
        }
        if session and not determine_course_review_needed(session):
            item["action"] = "converted_to_course_schedule_lander"
            item["course_title"] = display_course_name(session.get("course_name", ""))
            item["course_hub"] = course_type_url_for_session(session, session.get("course_name", ""))
            retained_course_landers.append(item)
        else:
            item["action"] = "needs_review"
            item["reason"] = "course type cannot be determined"
            needs_review.append(item)

    payload = {
        "dataset_used": str(data_file.relative_to(ROOT)).replace("\\", "/"),
        "pages_deleted_count": len(deleted_page_ids),
        "live_specific_class_pages_count": len(live_specific_class_pages),
        "retained_course_landers_count": len(retained_course_landers),
        "needs_review_count": len(needs_review),
        "live_specific_class_pages": live_specific_class_pages,
        "retained_course_landers": retained_course_landers,
        "needs_review": needs_review,
        "deleted_pages": [
            {
                "class_id": class_id,
                "path": str((OUTPUT_DIR / f"{class_id}.html").relative_to(ROOT)).replace("\\", "/"),
                "reason": "class_id_missing_from_current_direct_bookable_public_schedule",
            }
            for class_id in deleted_page_ids
        ],
    }
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    RETAINED_CLASS_LANDERS_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    lines = [
        "# Retained Course Landers Report",
        "",
        f"- Dataset used: {payload['dataset_used']}",
        f"- Live specific class pages: {len(live_specific_class_pages)}",
        f"- Retained course landers: {len(retained_course_landers)}",
        f"- Needs review: {len(needs_review)}",
        f"- Pages deleted: {len(deleted_page_ids)}",
        "",
        "## Retained Course Landers",
    ]
    lines.extend(
        [
            f"- {item['path']}: class_id_missing_from_current_report; converted_to_course_schedule_lander; {item.get('course_title', 'Course')}"
            for item in retained_course_landers[:500]
        ]
        or ["- None"]
    )
    if len(retained_course_landers) > 500:
        lines.append(f"- ... {len(retained_course_landers) - 500} more")
    lines.extend(["", "## Deleted Stale Class Pages"])
    lines.extend(
        [
            f"- docs/classes/{class_id}.html: class_id_missing_from_current_direct_bookable_public_schedule"
            for class_id in deleted_page_ids[:500]
        ]
        or ["- None"]
    )
    if len(deleted_page_ids) > 500:
        lines.append(f"- ... {len(deleted_page_ids) - 500} more")
    lines.extend(["", "## Needs Review"])
    lines.extend([f"- {item['path']}: {item['reason']}" for item in needs_review[:500]] or ["- None"])
    if len(needs_review) > 500:
        lines.append(f"- ... {len(needs_review) - 500} more")
    RETAINED_CLASS_LANDERS_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Build class lander pages")
    parser.add_argument(
        "--dataset",
        choices=("future", "full"),
        default="future",
        help="Choose the input dataset. Defaults to future to preserve current behavior.",
    )
    parser.add_argument(
        "--anchors-only",
        action="store_true",
        help="Build every current public direct-bookable Enrollware session; preserve every existing historical page.",
    )
    parser.add_argument(
        "--data-file",
        default="",
        help="Optional explicit input JSON path, relative to repo root.",
    )
    parser.add_argument(
        "--workers",
        default="",
        help="Accepted for compatibility with existing build commands. Not used by this builder.",
    )
    parser.add_argument(
        "--resume-stamped",
        action="store_true",
        help="Skip class pages that already contain BUILD_CODE from this generator.",
    )
    parser.add_argument(
        "--resume-product-layout",
        action="store_true",
        help="Skip class pages that already contain the upgraded product-page layout markers.",
    )
    parser.add_argument("--shard-index", type=int, default=0, help="Zero-based shard index for parallel rebuilds.")
    parser.add_argument("--shard-count", type=int, default=1, help="Total shard count for parallel rebuilds.")
    args = parser.parse_args()

    data_file = resolve_data_file(args.dataset, args.data_file.strip() or None)

    raw_current_sessions = load_sessions_from_file(data_file, include_non_candidates=True)
    canonical_sessions = [row for row in raw_current_sessions
        if session_has_public_class_location(row) and is_session_lander_candidate(row)]
    if args.anchors_only:
        # Kept for workflow compatibility: public Enrollware sessions are real
        # lander anchors even before their first student registers.
        canonical_sessions = [session for session in canonical_sessions if is_session_lander_candidate(session)]
    historical_sessions = []
    for source in (FULL_DATA_FILE, DEFAULT_DATA_FILE):
        if source.resolve() != data_file.resolve():
            historical_sessions.extend(load_sessions_from_file(source))

    canonical_ids = {str(session.get("session_id") or "").strip() for session in canonical_sessions if str(session.get("session_id") or "").strip()}
    render_by_id = {str(session.get("session_id") or "").strip(): session for session in historical_sessions if str(session.get("session_id") or "").strip()}
    for session in canonical_sessions:
        sid = str(session.get("session_id") or "").strip()
        if sid:
            render_by_id[sid] = session

    existing_page_ids = {path.stem for path in OUTPUT_DIR.glob("*.html") if path.name.lower() != "index.html"}
    # Feed rollover is not a deletion instruction. Existing public class URLs
    # remain in place until the documented retention review chooses a 301 or 410.
    deleted_page_ids: list[str] = []

    # Rebuild retained pages from the existing historical Session source so
    # their visible state advances after they leave the current feed. A past
    # class becomes completed; an explicitly cancelled/rescheduled class keeps
    # that state; a future class absent from the current feed becomes
    # unavailable and cannot retain a stale booking action.
    retained_ids = existing_page_ids & set(render_by_id)
    sessions = []
    for session_id in sorted(canonical_ids | retained_ids):
        session = dict(render_by_id[session_id])
        if session_id not in canonical_ids:
            if not historical_lander_may_render(OUTPUT_DIR / f"{session_id}.html"):
                continue
            session["_retained_session"] = True
            retained_dt = parse_dt(session.get("start_at"))
            retained_raw_status = str(session.get("session_status") or "").lower()
            if not retained_dt or retained_dt > datetime.now(TZ):
                if "cancel" not in retained_raw_status and "resched" not in retained_raw_status:
                    session["session_status"] = "unavailable"
                    session["registration_status"] = "unavailable"
        sessions.append(session)

    retained_report = write_retained_course_landers_report(data_file, canonical_sessions, sessions, deleted_page_ids)
    all_reviews = load_reviews()
    build_meta = current_build_metadata("scripts/build_landers.py", str(data_file))
    build_stamp = build_meta.visible
    now_dt = datetime.now(TZ)
    route_sessions = current_detail_routes(raw_current_sessions, now_dt)
    current_route_rows = list(route_sessions.values())
    future_replacement_index = build_future_replacement_index(current_route_rows, now_dt)

    count = 0

    shard_count = max(1, int(args.shard_count or 1))
    shard_index = max(0, min(shard_count - 1, int(args.shard_index or 0)))

    for idx, session in enumerate(tqdm(sessions, desc="Building landers", unit="page", miniters=50)):
        if shard_count > 1 and idx % shard_count != shard_index:
            continue
        session_id = str(session.get("session_id", "")).strip()
        output_path = OUTPUT_DIR / f"{session_id}.html"
        if args.resume_product_layout and output_path.exists():
            existing = output_path.read_text(encoding="utf-8", errors="ignore")
            if all(marker in existing for marker in ("confidence-block", "trust-snippet", "course-description-priority")):
                continue
        if args.resume_stamped and output_path.exists():
            existing = output_path.read_text(encoding="utf-8", errors="ignore")
            session_dt_for_resume = parse_dt(session.get("start_at"))
            became_past = bool(session_dt_for_resume and session_dt_for_resume <= now_dt)
            needs_past_refresh = became_past and "past-current-inventory" not in existing
            if "<!-- BUILD_CODE:" in existing and "scripts/build_landers.py" in existing and not needs_past_refresh:
                continue
        course_raw = session.get("course_name", "")
        course_id = str(session.get("course_id", "")).strip()
        course_number = str(session.get("course_number", "")).strip()
        mapped_entry = course_map_entry(course_id, course_number)
        if is_mapped(session):
            course_display = (
                str(mapped_entry.get("official_title") or "").strip()
                or str(session.get("mapped_clean_title") or "").strip()
                or display_course_name(course_raw)
            )
        else:
            course_display = display_course_name(course_raw)
        course_seo = seo_course_phrase(course_raw)

        raw_location = str(session.get("location_display", "")).strip()
        location = clean_location_display(raw_location) or "Wilmington; Shipyard Blvd"
        retained_course_lander = bool(session.get("_retained_course_lander"))
        register = "" if retained_course_lander else (enrollware_url_for_session(session) or "#")
        is_public_indexable = public_indexable_session(session, register)
        dt = parse_dt(session.get("start_at"))

        if dt:
            date = dt.strftime("%B %d, %Y")
            time = dt.strftime("%I:%M %p").lstrip("0")
            month_abbr = dt.strftime("%b").upper()
            day_num = dt.strftime("%d").lstrip("0")
            weekday = dt.strftime("%a")
        else:
            date = "TBD"
            time = "TBD"
            month_abbr = "TBD"
            day_num = "--"
            weekday = ""

        city, state = location_to_city_state(location)
        course_label = course_family_label(course_display, session)
        page_title = dynamic_session_title(session, course_display, dt, city, state)
        session_h1 = dynamic_session_h1(session, course_display, dt, city)
        meta_description = (
            f"{course_label} class in {city}, {state} on {date} at {time}. "
            f"View details and continue to secure registration with 910CPR."
        )

        type_page_url = course_type_url_for_session(session, course_display)
        schedule_anchor = course_id if is_valid_schedule_anchor(course_id) else course_number
        if is_valid_schedule_anchor(schedule_anchor):
            schedule_url = f"https://coastalcprtraining.enrollware.com/schedule#ct{schedule_anchor}"
        else:
            schedule_url = "https://coastalcprtraining.enrollware.com/site/coastalcprtraining/schedule"
        course_page_url = type_page_url

        canonical_url = f"https://www.910cpr.com/classes/{session_id}.html"
        is_past = bool(dt and dt <= now_dt)
        lander_status = session_lander_status(session, register, dt, now_dt)

        if retained_course_lander:
            lander_status = "unavailable"

        successor_url = admitted_successor_url(session, route_sessions)
        # A retained/archive row is not authority for its own registration.
        # Do not expose a native capability, legacy URL, or JS forwarding target
        # merely because a historic row still has matching identifiers.
        admitted_self = (lander_status == "scheduled"
                         and not session.get("_retained_session")
                         and route_sessions.get(session_id) == session)
        student_register_url = public_registration_url(session) if admitted_self else "/classes/"
        schema_registration_url = (student_register_url
            if admitted_self and student_register_url.startswith("https://www.910cpr.com/register/") else "")
        presentation = lifecycle_presentation(
            lander_status, course_label, city, type_page_url, student_register_url, successor_url, dt
        )
        state_notice = f'<div class="notice">{presentation["notice"]}</div>' if presentation["notice"] else ""
        button_html = presentation["button"]
        cta_panel_label = presentation["label"]
        hero_subhead = presentation["subhead"]

        if retained_course_lander:
            upcoming_sessions = get_upcoming_sessions(
                session,
                current_route_rows,
                now_dt,
                limit=8,
                future_index=future_replacement_index,
            )
            inventory_html = render_past_current_inventory_html(upcoming_sessions, type_page_url, course_label)
            html_doc = render_retained_course_lander_page(
                session_id=session_id,
                course_display=course_display or "910CPR Course",
                course_label=course_label,
                city=city,
                state=state,
                type_page_url=type_page_url,
                canonical_url=canonical_url,
                inventory_html=inventory_html,
                build_stamp=build_stamp,
                build_meta=build_meta,
            )
            output_path.write_text(html_doc, encoding="utf-8")
            count += 1
            continue

        logo_key = str(session.get("mapped_logo_key") or mapped_entry.get("logo_key") or "").strip().lower()
        if logo_key == "aha":
            cert_logo = first_existing_image("0aha.png", "0AHA.png", "aha.png", "AHA.png")
        elif logo_key == "arc":
            cert_logo = first_existing_image("0arc.png", "0ARC.png", "arc.png", "ARC.png")
        elif logo_key == "hsi":
            cert_logo = first_existing_image("0hsi.png", "0HSI.png", "hsi.png", "HSI.png")
        elif logo_key == "uscg":
            cert_logo = first_existing_image("stripes.png", "uscg.png", "USCG.png")
        else:
            cert_logo = detect_cert_logo(course_display)
        if cert_logo:
            cert_logo_html = f"""
<div class="cert-badge">
  <img src="{escape(cert_logo)}" alt="Certifying body logo" loading="lazy">
</div>
"""
        else:
            cert_logo_html = """
<div class="cert-badge cert-badge-empty" aria-hidden="true"></div>
"""

        logo_url = default_logo_url()
        course_image_url = get_course_type_image(course_display)
        if course_image_url:
            logo_card = ""
            if logo_url:
                logo_card = f"""
  <div class="brand-card">
    <img src="{escape(logo_url)}" alt="910CPR logo" loading="lazy">
  </div>
"""
            brand_strip_html = f"""
<section class="brand-strip">
{logo_card}
  <div class="image-card">
    <img src="{escape(course_image_url)}" alt="{escape(course_display)}" loading="lazy">
  </div>
</section>
"""
        else:
            brand_strip_html = ""

        description_html = load_course_description_html(course_id or course_number, course_display)
        course_description_section = render_course_description_section(session, description_html)
        guideline_update_section = render_guideline_update_section(session)
        schema_description = strip_html(description_html)
        if not schema_description:
            schema_description = " ".join(course_description_paragraphs(session) + guideline_update_points(session))
        if not schema_description:
            schema_description = meta_description
        schema_valid_from_dt = (
            parse_dt(session.get("published_at"))
            or parse_dt(session.get("publish_at"))
            or parse_dt(session.get("created_at"))
            or parse_dt(session.get("last_updated_at"))
            or build_meta.dt
            or dt
        )
        schema_image_url = course_image_url or cert_logo or logo_url

        upcoming_sessions = get_upcoming_sessions(
            session,
            current_route_rows,
            now_dt,
            limit=UPCOMING_LIMIT,
            future_index=future_replacement_index,
        )
        top_inventory_html = ""
        upcoming_sessions_html = render_upcoming_sessions_html(upcoming_sessions, type_page_url, course_label)
        current_courses_sidebar_html = render_current_courses_sidebar_html(
            get_other_current_courses(session, current_route_rows, now_dt)
        )

        selected_reviews = pick_reviews_for_session(
            session_id=session_id,
            course_id=course_id or course_number,
            course_name=course_display,
            reviews=all_reviews,
            count=REVIEWS_PER_PAGE,
        )
        reviews_html = render_reviews_html(selected_reviews)
        review_snippet_html = render_review_snippet_html(selected_reviews)
        confidence_block_html = render_confidence_block(session)
        who_for_section = render_who_for_section(session, course_display)
        session_intro_html = render_session_intro_block(session, course_display, dt, city, location)
        local_reference_html = render_local_reference_block(city, state, location)
        faq_block_html = render_faq_block(session, course_display)
        trust_badge_title = "Course details" if is_mapped(session) else "We're confirming course details"
        trust_badge_copy = same_day_note(session) or "Structured course metadata is shown before schedule alternatives."

        html_doc = TEMPLATE.format(
            LANDER_CSS_URL=LANDER_CSS_URL,
            page_title=escape(page_title),
            meta_description=escape(meta_description),
            robots_value=robots_for_lander_status(lander_status, register),
            canonical_url=escape(canonical_url),
            social_image_url=escape(
                (schema_image_url if str(schema_image_url or "").startswith("http") else f"https://www.910cpr.com{schema_image_url or '/images/logo.png'}"),
                quote=True,
            ),
            gtm_head=render_gtm_head(),
            gtm_body=render_gtm_body(),
            schema_block=make_schema(
                course_seo,
                dt,
                location,
                city,
                state,
                schema_registration_url,
                self_url=canonical_url,
                end_dt=parse_dt(session.get("end_at")),
                image_url=schema_image_url,
                description=f"{course_label} in {city} on {date}. {ENTITY_IDENTITY} {schema_description}",
                price=session.get("price"),
                valid_from_dt=schema_valid_from_dt,
                lifecycle_status=lander_status,
                successor_url=successor_url,
            ) if status_is_indexable(lander_status, register) else "",
            state_notice=state_notice,
            anchor_banner=(
                f'<section class="anchor-class-banner" aria-label="Confirmed Anchor Class">'
                f'<strong>⭐ Anchor Class</strong><span>Join us and train with others!</span>'
                f'<span>{session_enrolled_count(session)} student{("" if session_enrolled_count(session) == 1 else "s")} already registered.</span>'
                f'</section>'
                if session_enrolled_count(session) >= 1 else ""
            ),
            top_inventory_html=top_inventory_html,
            month_abbr=escape(month_abbr),
            day_num=escape(day_num),
            weekday=escape(weekday),
            course=escape(course_display),
            session_h1=escape(session_h1),
            hero_subhead=escape(hero_subhead),
            cert_logo_html=cert_logo_html,
            trust_badge_title=escape(trust_badge_title),
            trust_badge_copy=escape(trust_badge_copy),
            date=escape(date),
            time=escape(time),
            location=escape(location),
            cta_panel_label=escape(cta_panel_label),
            button_html=button_html,
            confidence_block_html=confidence_block_html,
            session_intro_html=session_intro_html,
            local_reference_html=local_reference_html,
            review_snippet_html=review_snippet_html,
            upcoming_sessions_html=upcoming_sessions_html,
            current_courses_sidebar_html=current_courses_sidebar_html,
            brand_strip_html=brand_strip_html,
            reviews_html=reviews_html,
            course_description_section=course_description_section,
            guideline_update_section=guideline_update_section,
            who_for_section=who_for_section,
            faq_block_html=faq_block_html,
            build_stamp=escape(build_stamp),
            session_id=escape(session_id),
            course_id=escape(course_id or course_number),
            course_js=js_escape(course_display),
            course_slug=short_slug(course_display),
            location_js=js_escape(location),
            is_past_js="true" if is_past else "false",
            register_js=js_escape(schema_registration_url),
            schedule_url=escape(schedule_url),
            course_page_url=escape(course_page_url),
            public_status_js=js_escape(lander_status),
        )
        if lander_status == "scheduled":
            # Routing rewrite must not reintroduce a capability for a rejected
            # action. A copy changes presentation only, never source state.
            action_session = session if admitted_self else dict(session, registration_status="closed")
            html_doc = rewrite_detail_routes(html_doc, action_session, route_sessions)
        html_doc = apply_build_metadata(html_doc, build_meta)
        html_doc = "\n".join(line.rstrip() for line in html_doc.splitlines()) + "\n"

        if args.anchors_only and output_path.exists():
            existing_html = output_path.read_text(encoding="utf-8", errors="ignore")
            if without_build_metadata(existing_html) == without_build_metadata(html_doc):
                html_doc = existing_html
        output_path.write_text(html_doc, encoding="utf-8")
        count += 1

    retired_count = retire_expired_static_landers(now_dt)
    print(f"Dataset used: {data_file}")
    print(f"Landers built: {count}")
    print(f"Expired static landers retired: {retired_count}")
    print(f"Live specific class pages: {retained_report['live_specific_class_pages_count']}")
    print(f"Retained course landers: {retained_report['retained_course_landers_count']}")
    print(f"Needs review: {retained_report['needs_review_count']}")
    print(f"Pages deleted: {retained_report['pages_deleted_count']}")
    print(f"Reviews loaded: {len(all_reviews)}")


if __name__ == "__main__":
    main()
