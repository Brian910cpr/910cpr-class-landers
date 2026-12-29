from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "runtime" / "canonical_scheduling_demand.json"
STATUS_OUTPUT = ROOT / "debug" / "status" / "canonical_scheduling_demand_fetch.json"
DEFAULT_URL = (
    "https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/"
    "canonical-scheduling-demand"
)
STAGED_PROBE_URL = DEFAULT_URL + "-probe"
SCHEMA_VERSION = "910cpr-canonical-scheduling-demand.v1"
MAX_SOURCE_AGE = timedelta(minutes=15)
FORBIDDEN_KEYS = frozenset({"email", "phone", "first_name", "last_name", "name", "student_name"})


def _parse_instant(value: Any) -> datetime:
    parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("generated_at must include a timezone")
    return parsed.astimezone(timezone.utc)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _forbidden_key_path(value: Any, prefix: str = "$") -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).casefold() in FORBIDDEN_KEYS:
                return f"{prefix}.{key}"
            if found := _forbidden_key_path(child, f"{prefix}.{key}"):
                return found
    elif isinstance(value, list):
        for index, child in enumerate(value):
            if found := _forbidden_key_path(child, f"{prefix}[{index}]"):
                return found
    return None


def _validated_adoption_candidate(row: dict[str, Any]) -> tuple[str, datetime] | None:
    """Validate the protected candidate shape, never attest demand or route eligibility."""
    candidate = row.get("adopted_listing_lineage")
    if not isinstance(candidate, dict) or set(candidate) != {
        "kind", "legacy_listing_id", "source_course_number",
        "owner_directive_date", "shared_instructor_block",
    }:
        return None
    if (row.get("source") != "manual" or row.get("registration_backend") != "landerware"
            or row.get("session_status") not in ("scheduled", "active")
            or candidate["kind"] != "owner_authorized_future_listing_adoption"):
        return None
    for key in ("legacy_listing_id", "source_course_number"):
        value = candidate[key]
        if not isinstance(value, str) or re.fullmatch(r"[1-9][0-9]*", value) is None:
            return None
    for key in ("external_course_id", "catalog_course_id"):
        value = row.get(key)
        if value is not None and (type(value) not in (str, int)
                                  or str(value) != candidate["source_course_number"]):
            return None
    directive = candidate["owner_directive_date"]
    block = candidate["shared_instructor_block"]
    if (not isinstance(directive, str)
            or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", directive) is None
            or not isinstance(block, str) or len(block) > 160):
        return None
    match = re.fullmatch(
        r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2}))"
        r"\|[a-z0-9-]{1,60}\|[a-z0-9-]{1,60}", block,
    )
    if match is None:
        return None
    try:
        start = _parse_instant(row.get("start_at"))
        if (_parse_instant(match.group(1)) != start
                or datetime.combine(date.fromisoformat(directive), time.min, timezone.utc) > start):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    return candidate["legacy_listing_id"], start


def _sanitize_adoption_candidates(sessions: list[dict[str, Any]]) -> None:
    # Reject ambiguous or invalid evidence only; never drop an occurrence,
    # its interval, a count, or a hold. Absent fields remain backward compatible.
    claims: dict[tuple[str, datetime], list[dict[str, Any]]] = {}
    for row in sessions:
        if row.get("adopted_listing_lineage") is None:
            continue
        key = _validated_adoption_candidate(row)
        if key is None:
            row["adopted_listing_lineage"] = None
        else:
            claims.setdefault(key, []).append(row)
    for rows in claims.values():
        if len(rows) > 1:
            for row in rows:
                row["adopted_listing_lineage"] = None


def validate_payload(payload: Any, *, now: datetime | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("response must be a JSON object")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unexpected schema_version: {payload.get('schema_version')!r}")
    generated_at = _parse_instant(payload.get("generated_at"))
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    age = current - generated_at
    if age < -timedelta(minutes=5) or age > MAX_SOURCE_AGE:
        raise ValueError(f"generated_at is outside the allowed freshness window: age={age}")
    sessions = payload.get("sessions")
    if not isinstance(sessions, list) or any(not isinstance(row, dict) for row in sessions):
        raise ValueError("sessions must be a list of objects")
    if forbidden := _forbidden_key_path(payload):
        raise ValueError(f"PII-like field is forbidden in canonical demand payload: {forbidden}")
    classifications = payload.get("non_session_sources", [])
    if not isinstance(classifications, list):
        raise ValueError("non_session_sources must be a list")
    seen = set()
    canonical_external_ids = {str(row.get("external_class_id")) for row in sessions}
    for row in classifications:
        if (not isinstance(row, dict) or not str(row.get("external_class_id") or "").isdigit()
                or row.get("classification") != "renewal_deadline"
                or row.get("reason") != "owner_confirmed_renewal_deadline"):
            raise ValueError("Unproven non-session classification")
        _parse_instant(row.get("start_at"))
        external_id = str(row["external_class_id"])
        if external_id in seen or external_id in canonical_external_ids:
            raise ValueError("Conflicting non-session classification")
        seen.add(external_id)
    retirements = payload.get("retired_session_sources", [])
    if not isinstance(retirements, list):
        raise ValueError("retired_session_sources must be a list")
    active_keys = {(_parse_instant(row["start_at"]), str(row.get("external_class_id")))
                   for row in sessions if row.get("start_at") and row.get("external_class_id")}
    retired_keys = set()
    for row in retirements:
        if (not isinstance(row, dict) or set(row) != {"external_class_id", "start_at"}
                or not str(row.get("external_class_id") or "").isascii()
                or not str(row.get("external_class_id") or "").isdigit()):
            raise ValueError("Invalid LanderWare session retirement")
        key = (_parse_instant(row.get("start_at")), str(row["external_class_id"]))
        if key in retired_keys or key in active_keys:
            raise ValueError("Conflicting LanderWare session retirement")
        retired_keys.add(key)

    def clear_unproven_gravity(row):
        # Only the canonical LanderWare lifecycle can independently attest
        # an occupied seat when the roster count is zero or unknown. Other
        # backends (including manual and unrecognized values) need positive
        # validated roster evidence for current gravity. Preserve the recorded
        # relationship and its physical interval regardless.
        if row.get("registration_backend") != "landerware":
            if row.get("operational_commitment_state") == "attested_active":
                row["operational_commitment_state"] = "unverified_external_hard_only"
            if row.get("operational_has_active_seat") is True:
                row["operational_has_active_seat"] = False

    # Recheck external source time at consumption as well as endpoint fetch.
    # A fresh database response must not extend an almost-expired roster proof
    # through a long build or a later pass over the same runtime snapshot.
    payload = deepcopy(payload)
    _sanitize_adoption_candidates(payload["sessions"])
    for index, row in enumerate(payload["sessions"]):
        if not str(row.get("canonical_session_id") or "").strip():
            raise ValueError(f"sessions[{index}] is missing canonical_session_id")
        count = row.get("active_registration_count")
        if count is None and row.get("count_available") is False and row.get("demand_basis") == "unknown":
            clear_unproven_gravity(row)
            continue
        if not isinstance(count, int) or isinstance(count, bool) or count < 0 or row.get("count_available") is False:
            raise ValueError(f"sessions[{index}].active_registration_count must be a non-negative integer")
        if count == 0:
            clear_unproven_gravity(row)
        if row.get("freshness_minutes") is not None:
            try:
                minutes = row["freshness_minutes"]
                source_age = current - _parse_instant(row.get("source_observed_at"))
                current_source = (isinstance(minutes, int) and not isinstance(minutes, bool)
                                  and 0 < minutes <= 60
                                  and -timedelta(minutes=5) <= source_age <= timedelta(minutes=minutes))
            except (ValueError, TypeError):
                current_source = False
            if not current_source:
                row.update(active_registration_count=None, count_available=False,
                           demand_basis="unknown", demand_status="stale_reconciliation")
                # The current-time recheck must also expire external-only
                # Anchor evidence, not just its public seat count. Preserve
                # the recorded relationship and full physical hard block.
                # Native lifecycle commitments do not depend on this watermark.
                clear_unproven_gravity(row)
    return payload


def stable_hash(payload: dict[str, Any]) -> str:
    stable = {key: value for key, value in payload.items() if key != "generated_at"}
    encoded = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


SAFE_SERVER_ERRORS = frozenset({
    "Dates must be real calendar dates in YYYY-MM-DD format",
    "Could not resolve local midnight", "Invalid date range", "Invalid time value",
    "Unauthorized", "Canonical scheduling demand is temporarily unavailable",
    "Method not allowed", "Origin is not allowed",
    "Bad Request", "400 Bad Request", "Invalid API key", "Invalid JWT",
    "Missing authorization header", "Request Header Or Cookie Too Large",
    "Request Header Fields Too Large", "Invalid HTTP request received.",
    "Forbidden", "Access denied", "Authentication failed.", "Origin is not allowed.",
    "Admin service is not configured.", "HOT_SYNC persistence is not connected.",
})


def validate_admin_key(key: str) -> str:
    if not key:
        raise ValueError("HOT_SYNC_ADMIN_KEY is not configured")
    if any(ord(character) < 32 or ord(character) == 127 for character in key):
        raise ValueError("Key contains HTTP-forbidden control characters; value not sent")
    if key != key.strip():
        raise ValueError("Key has surrounding whitespace; HTTP headers cannot preserve it exactly")
    try:
        key.encode("latin-1")
    except UnicodeEncodeError:
        raise ValueError("Key contains characters outside Python HTTP header encoding (Latin-1); value not sent") from None
    return key


def protected_scan_dates(reference: datetime) -> tuple[date, date]:
    """90 local calendar days, with at least 24 elapsed hours on both sides."""
    if reference.tzinfo is None or reference.utcoffset() is None:
        raise ValueError("Coverage reference must include a timezone")
    zone = ZoneInfo("America/New_York")
    first = reference.astimezone(zone).date()
    last_exclusive = first + timedelta(days=90)
    first_utc = datetime.combine(first, time.min, zone).astimezone(timezone.utc)
    last_utc = datetime.combine(last_exclusive, time.min, zone).astimezone(timezone.utc)
    start = (first_utc - timedelta(hours=24)).astimezone(zone).date()
    end = (last_utc + timedelta(hours=24)).astimezone(zone)
    stop = end.date() + timedelta(days=int(end.time() != time.min))
    return start, stop


def validate_scan_coverage(payload: dict[str, Any], dates: tuple[date, date]) -> None:
    coverage = payload.get("scan_coverage")
    if not isinstance(coverage, dict) or coverage.get("pagination") != "exact_count_verified":
        raise ValueError("Missing verified canonical scan coverage")
    zone = ZoneInfo("America/New_York")
    start, stop = (datetime.combine(day, time.min, zone).astimezone(timezone.utc) for day in dates)
    try:
        actual_start = _parse_instant(coverage.get("start_at"))
        actual_stop = _parse_instant(coverage.get("stop_at_exclusive"))
    except (ValueError, TypeError):
        raise ValueError("Invalid canonical scan coverage bounds") from None
    if (actual_start, actual_stop) != (start, stop):
        raise ValueError("Canonical scan coverage does not match requested bounds")
    rows = payload["sessions"]
    count = coverage.get("session_count")
    if type(count) is not int or count != len(rows):
        raise ValueError("Canonical scan coverage count mismatch")
    ids = [row.get("canonical_session_id") for row in rows]
    if any(not isinstance(identity, str) or not identity.strip() or identity != identity.strip()
           for identity in ids) or len(set(ids)) != len(ids):
        raise ValueError("Canonical scan coverage identity mismatch")


def request_url(url: str, *, dates: tuple[date, date] | None = None, staged_probe: bool = False) -> str:
    parts = urllib.parse.urlsplit(url)
    approved_path = urllib.parse.urlsplit(STAGED_PROBE_URL if staged_probe else DEFAULT_URL).path
    if staged_probe and dates is None:
        raise ValueError("Staged endpoint requires bounded protected coverage")
    if (parts.scheme != "https" or parts.hostname != "wktwgcnwdvbebcobgyey.supabase.co"
            or parts.username or parts.password or parts.fragment
            or parts.path != approved_path or parts.port not in (None, 443)):
        raise ValueError("Canonical demand URL must be the approved HTTPS endpoint")
    # Own both bounds; do not append a second '?' to an override containing a query.
    # Explicit ISO dates also avoid depending on edge-runtime locale formatting.
    if dates is None:
        start = datetime.now(ZoneInfo("America/New_York")).date()
        dates = (start, start + timedelta(days=366))
    query = urllib.parse.urlencode({"from": dates[0].isoformat(), "to": dates[1].isoformat()})
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def safe_http_error(exc: urllib.error.HTTPError) -> str:
    message = "server error detail withheld (unrecognized or non-JSON response)"
    try:
        raw = exc.read(4097).decode("utf-8")
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        candidates = [body.get(field) for field in ("error", "message", "msg")] if isinstance(body, dict) else [raw.strip()]
        # Gateway responses may be HTML. Match only literal public headings,
        # never serialize the surrounding page, arbitrary strings or headers.
        for known in SAFE_SERVER_ERRORS:
            if known in candidates or f"<title>{known}</title>" in raw or f"<h1>{known}</h1>" in raw:
                message = known
                break
        kind = "json" if isinstance(body, dict) else "html" if "<html" in raw.lower() else "other"
        if isinstance(body, dict) and body.get("code") in {
            "origin_rejected", "authentication_failed", "service_unavailable", "storage_unavailable"
        }:
            message += f" [code: {body['code']}]"
    except (ValueError, OSError, UnicodeError):
        kind = "unreadable"
    return f"HTTP {exc.code}: {message}" + (f" [response format: {kind}]" if "withheld" in message else "")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # The admin key must never follow a redirect to another target.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(*, url: str, key: str, timeout: float = 30, dates: tuple[date, date] | None = None, staged_probe: bool = False) -> dict[str, Any]:
    request = urllib.request.Request(
        request_url(url, dates=dates, staged_probe=staged_probe),
        headers={
            "Accept": "application/json",
            "User-Agent": "910CPR-LanderWare-Canonical-Demand/1.0",
            "X-Hot-Sync-Admin-Key": validate_admin_key(key),
        },
    )
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def run(*, now: datetime | None = None, coverage_reference: datetime | None = None, staged_probe: bool = False) -> int:
    key = str(os.environ.get("HOT_SYNC_ADMIN_KEY") or "")
    url = STAGED_PROBE_URL if staged_probe else str(os.environ.get("CANONICAL_SCHEDULING_DEMAND_URL") or DEFAULT_URL).strip()
    observed_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    status: dict[str, Any] = {
        "schema_version": "910cpr-canonical-demand-fetch-status.v1",
        "observed_at": observed_at.isoformat(),
        "source_url": STAGED_PROBE_URL if staged_probe else DEFAULT_URL,
        "success": False,
        "snapshot_preserved": OUTPUT.exists(),
    }
    try:
        if not key:
            raise RuntimeError("HOT_SYNC_ADMIN_KEY is not configured")
        if staged_probe and coverage_reference is None:
            raise ValueError("Staged endpoint requires bounded protected coverage")
        if coverage_reference is None:
            payload = validate_payload(fetch(url=url, key=key), now=observed_at)
        else:
            dates = protected_scan_dates(coverage_reference)
            payload = validate_payload(fetch(url=url, key=key, dates=dates, staged_probe=staged_probe), now=observed_at)
            validate_scan_coverage(payload, dates)
        _atomic_write_json(OUTPUT, payload)
        status.update({
            "success": True,
            "snapshot_preserved": True,
            "session_count": len(payload["sessions"]),
            "source_generated_at": payload["generated_at"],
            "stable_hash": stable_hash(payload),
            "error": "",
        })
        _atomic_write_json(STATUS_OUTPUT, status)
        print(f"Fetched {len(payload['sessions'])} canonical demand sessions -> {OUTPUT}")
        print(f"Canonical demand stable hash: {status['stable_hash']}")
        return 0
    except (RuntimeError, ValueError, OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        # Never serialize an HTTP exception's URL, headers or arbitrary body.
        status["error"] = safe_http_error(exc) if isinstance(exc, urllib.error.HTTPError) else f"{exc.__class__.__name__}: {exc}"
        _atomic_write_json(STATUS_OUTPUT, status)
        print(f"ERROR: canonical scheduling demand unavailable: {status['error']}")
        print("Refusing to rebuild anchors without a fresh validated canonical demand snapshot.")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch the PII-free canonical scheduling demand projection.")
    parser.add_argument("--coverage-reference", type=_parse_instant,
                        help="Explicit shared reference instant for the bounded protected scan; requires verified bounds")
    parser.add_argument("--staged-probe", action="store_true", help="Use the isolated protected rehearsal endpoint only")
    args = parser.parse_args()
    return run(coverage_reference=args.coverage_reference, staged_probe=args.staged_probe)


if __name__ == "__main__":
    raise SystemExit(main())
