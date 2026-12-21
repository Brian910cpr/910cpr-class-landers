"""Read-only, source-backed privacy assertion for the disposable public replay.

This checks the *generated* finder/detail/sitemap, not only planner candidates.
Never log source identifiers, appointment dates or customer details.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from scripts import build_index_and_sitemap as catalog
from scripts.refresh_class_registration_routes import DETAIL_ID

ROOT = Path(__file__).resolve().parents[1]
DETAIL_LINK = re.compile(r'class="class-finder-secondary" href="/classes/(\d+)\.html"')
NUMERIC_ID = re.compile(r"\d+")


class _AnchorDestinations(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.urls.extend(value for name, value in attrs if name == "href" and value)


def _registration_targets(url):
    """Independent negative-only destination parser, not the publisher helper."""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("", "http", "https"):
            return set()
        host = parsed.hostname
        query = parse_qs(parsed.query, keep_blank_values=True)
        if parsed.path in ("/register", "/register/") and (
            host in ("910cpr.com", "www.910cpr.com")
            or (not parsed.netloc and not parsed.scheme and url.startswith("/") and not url.startswith("//"))
        ):
            # Independently recognize denied aliases, including ambiguous query keys.
            aliases = ("session", "session_id", "sessionid", "id", "classid", "classschedid", "class_id")
            return {("native", value) for key, values in query.items()
                    if key.lower() in aliases for value in values if value}
        if parsed.path in ("/enroll", "/enroll/") and host == "coastalcprtraining.enrollware.com":
            aliases = ("id", "classid", "classschedid", "class_id", "session", "session_id", "sessionid")
            return {("legacy", value) for key, values in query.items()
                    if key.lower() in aliases for value in values if value}
    except ValueError:
        pass
    return set()


def _assert_no_blocked_registration(html, blocked):
    parser = _AnchorDestinations()
    parser.feed(html)
    parser.close()
    # Generated pageContext is a JS object with quoted registration URL.
    # Only inspect the URL literal, not arbitrary prose or customer details.
    context_urls = re.findall(r"""\bregister_url\s*:\s*["']([^"'\r\n]*)["']""", html)
    for url in parser.urls + [unescape(value) for value in context_urls]:
        if _registration_targets(url) & blocked:
            raise ValueError("Public replay privacy gate: restricted registration destination")


def verify(root: Path = ROOT) -> dict[str, int]:
    index = root / "docs/classes/index.html"
    sitemap = root / "docs/sitemap.xml"
    html = index.read_text(encoding="utf-8")
    xml = sitemap.read_text(encoding="utf-8")
    ids = DETAIL_LINK.findall(html)
    if len(ids) != len(set(ids)):
        raise ValueError("Public replay privacy gate: duplicate finder identities")
    public_ids = set(ids)
    published_details = []
    for sid in public_ids:
        detail = root / "docs/classes" / (sid + ".html")
        if not detail.is_file():
            raise ValueError("Public replay privacy gate: missing listed detail")
        published_details.append(detail.read_text(encoding="utf-8"))

    # These rows come from the same authoritative source selection used by the
    # finder and route publisher. Include nonpublic locations for negative proof.
    rows = catalog.load_schedule_future_sessions(include_nonpublic_locations=True)
    rejected = set()
    verified_public = set()
    now = datetime.now(catalog.LOCAL_TZ)
    for row in rows:
        sid = str(row.get("session_id") or row.get("id") or "").strip()
        if not sid:
            continue
        public = catalog.schedule_future_to_public_session(row)
        if public is None:
            rejected.add(sid)
        else:
            start = row.get('_parsed_start') or catalog.parse_local_datetime(row.get('start_at', ''))
            if start and start > now and NUMERIC_ID.fullmatch(sid):
                verified_public.add(sid)

    if public_ids != verified_public:
        raise ValueError("Public replay privacy gate: listed IDs disagree with authoritative source")

    tombstoned = 0
    uuid_tombstoned = 0
    for sid in rejected:
        # A nonpublic ID must be absent from *every* currently published public
        # surface, regardless of whether it is an Enrollware number or a UUID.
        if sid in public_ids or (
            f"/classes/{sid}.html" in html
            or f'data-session-id="{sid}"' in html
            or any(
                f"/classes/{sid}.html" in page or f'data-session-id="{sid}"' in page
                for page in published_details
            )
        ):
            raise ValueError("Public replay privacy gate: nonpublic identity leaked into public listing")
        if DETAIL_ID.fullmatch(sid):
            if re.search(
                rf"<loc>\s*https://(?:www\.)?910cpr\.com/classes/{re.escape(sid)}\.html\s*</loc>",
                xml,
            ):
                raise ValueError("Public replay privacy gate: nonpublic sitemap discovery")
            detail = root / "docs/classes" / (sid + ".html")
            if detail.is_file():
                page = detail.read_text(encoding="utf-8")
                if (
                    'name="robots" content="noindex,nofollow"' not in page
                    or "This class is not publicly listed" not in page
                    or sid in page
                    or "enrollware.com" in page
                    or 'data-session-id="' in page
                ):
                    raise ValueError("Public replay privacy gate: nonpublic direct detail not redacted")
                if NUMERIC_ID.fullmatch(sid):
                    tombstoned += 1
                else:
                    uuid_tombstoned += 1

    # A class absent from the latest source can still have a previously
    # redacted direct page. Include those tombstone IDs in discovery checks:
    # source-row rejection alone misses withdrawn/expired historical aliases.
    tombstoned_ids = set()
    detail_paths = sorted(
        detail for detail in (root / "docs/classes").glob("*.html")
        if DETAIL_ID.fullmatch(detail.stem) and detail.is_file()
    )
    for detail in detail_paths:
        page = detail.read_text(encoding="utf-8")
        if (
            'name="robots" content="noindex,nofollow"' in page
            and "This class is not publicly listed" in page
        ):
            tombstoned_ids.add(detail.stem)
    blocked_ids = rejected | tombstoned_ids
    if public_ids & blocked_ids:
        raise ValueError("Public replay privacy gate: tombstoned identity in finder")

    # A native session ID is a typed destination; a legacy provider ID is
    # added only when its exact source URL independently identifies that same
    # numeric row. Never assume a UUID or unknown external alias is equivalent.
    blocked_routes = {("native", sid) for sid in blocked_ids}
    public_routes = {("native", sid) for sid in public_ids}
    for row in rows:
        sid = str(row.get("session_id") or row.get("id") or "").strip()
        canonical = str(row.get("canonical_session_id") or "").strip()
        targets = {("native", sid)}
        if canonical and DETAIL_ID.fullmatch(canonical) and not NUMERIC_ID.fullmatch(canonical):
            targets.add(("native", canonical))
        raw = str(row.get("registration_url") or row.get("register_url") or "")
        try:
            parsed = urlsplit(raw)
            query = parse_qs(parsed.query, keep_blank_values=True)
            identity_keys = {"id", "classid", "classschedid", "class_id", "session", "session_id", "sessionid"}
            if (NUMERIC_ID.fullmatch(sid) and parsed.scheme == "https"
                    and parsed.netloc == "coastalcprtraining.enrollware.com"
                    and parsed.path == "/enroll" and not parsed.fragment
                    and query.get("id") == [sid]
                    and not any(key.lower() in identity_keys and key != "id" for key in query)):
                targets.add(("legacy", sid))
        except ValueError:
            pass
        if sid in blocked_ids:
            blocked_routes.update(targets)
        elif sid in public_ids:
            public_routes.update(targets)
    if blocked_routes & public_routes:
        raise ValueError("Public replay privacy gate: conflicting registration identity")
    for page in [html, *published_details]:
        _assert_no_blocked_registration(page, blocked_routes)

    # Retained detail pages remain directly addressable even when absent from
    # the finder. Audit known denied destinations, not inferred eligibility of
    # historical classes. Read one page at a time; never print paths or IDs.
    retained_detail_count = 0
    for detail in detail_paths:
        if detail.stem in public_ids:
            continue
        retained_detail_count += 1
        try:
            _assert_no_blocked_registration(
                detail.read_text(encoding="utf-8"), blocked_routes
            )
        except ValueError:
            raise ValueError(
                "Public replay privacy gate: restricted registration destination in retained detail"
            ) from None

    for sid in blocked_ids:
        if re.search(
                rf"<loc>\s*https://(?:www\.)?910cpr\.com/classes/{re.escape(sid)}\.html\s*</loc>",
            xml,
        ):
            raise ValueError("Public replay privacy gate: tombstoned identity in sitemap")
        if (
            f"/classes/{sid}.html" in html
            or f'data-session-id="{sid}"' in html
            or any(
                f"/classes/{sid}.html" in page or f'data-session-id="{sid}"' in page
                for page in published_details
            )
        ):
            raise ValueError("Public replay privacy gate: tombstoned identity in public cards")

    # Archive/topic indexes are independent public discovery surfaces. The
    # scheduled refresh must scrub these too, or fail before any Git push.
    # Inspect the same bounded archive paths the full catalog builder uses;
    # this includes private/retired IDs whose detail page remains on disk.
    archive_paths = set()
    for directory in catalog.STALE_CLASS_INDEX_DIRS:
        try:
            relative = directory.relative_to(catalog.ROOT)
        except ValueError:
            continue
        resolved = root / relative
        if resolved.is_dir():
            archive_paths.update(resolved.rglob("*.html"))
    for file in catalog.STALE_CLASS_INDEX_FILES:
        try:
            relative = file.relative_to(catalog.ROOT)
        except ValueError:
            continue
        resolved = root / relative
        if resolved.is_file():
            archive_paths.add(resolved)
    blocked_link = re.compile(
        r"""(?:href=["'](?:https?://(?:www\.)?910cpr\.com)?/classes/([0-9a-fA-F-]+)\.html(?:[?#][^"']*)?["']|data-session-id=["']([0-9a-fA-F-]+)["'])""",
        re.IGNORECASE,
    )
    for path in sorted(archive_paths):
        archive_html = path.read_text(encoding="utf-8")
        _assert_no_blocked_registration(archive_html, blocked_routes)
        if any(
            (match.group(1) or match.group(2)) in blocked_ids
            for match in blocked_link.finditer(archive_html)
        ):
            raise ValueError("Public replay privacy gate: archived index links to nonpublic class")

    return {
        "public_detail_count": len(public_ids),
        "retained_detail_count": retained_detail_count,
        "rejected_source_identity_count": len(rejected),
        "redacted_numeric_detail_count": tombstoned,
        "redacted_uuid_detail_count": uuid_tombstoned,
    }


if __name__ == "__main__":
    print(verify())
