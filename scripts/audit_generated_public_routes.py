"""Protected, read-only audit of generated public routes and selector output.
Reports counts only. Source identities remain in the runner's private directory.
This is a release assertion, not a publisher or a registration authorization.
"""
from __future__ import annotations

import html
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

# Match route-shaped strings in HTML (including script literals), XML and
# redirect rules; never match arbitrary numeric substrings in prose.
ROUTE = re.compile(
    r"""(?:https?://|//)[^\s<>"'\\]+|(?<![\w/])/?(?:classes/|register(?:/|\?))[^\s<>"'\\]+""",
    re.I,
)
DETAIL = re.compile(r"/?classes/([^/?#]+?)(?:\.html)?/?$", re.I)
IDENTITY = re.compile(r"""data-session-id\s*=\s*["']([^"']+)["']""", re.I)
KEYS = {"id", "classid", "classschedid", "class_id", "session", "session_id", "sessionid"}
LOCAL = {"", "910cpr.com", "www.910cpr.com"}
LEGACY = "coastalcprtraining.enrollware.com"
TOMBSTONE = ('name="robots" content="noindex,nofollow"', "This class is not publicly listed")


def route_ids(raw: str) -> set[str]:
    try:
        u = urlsplit(html.unescape(raw).rstrip(");,"))
        host = (u.hostname or "").lower()
    except ValueError:
        return set()
    path = unquote(u.path)
    if host == LEGACY and path.rstrip("/") == "/enroll":
        return {v for k, v in parse_qsl(u.query, keep_blank_values=True) if k.lower() in KEYS}
    if host not in LOCAL:
        return set()
    match = DETAIL.fullmatch(path)
    if match:
        return {match.group(1)}
    if path.rstrip("/") in {"/register", "register"}:
        return {v for k, v in parse_qsl(u.query, keep_blank_values=True) if k.lower() in KEYS}
    return set()


def references(text: str) -> set[str]:
    text = html.unescape(text).replace(r"\/", "/")
    result = {unquote(v) for v in IDENTITY.findall(text)}
    for match in ROUTE.finditer(text):
        result.update(route_ids(match.group(0)))
    return result


def selector_identities(payload: object) -> set[str]:
    """Find typed session references, not course IDs, times or free text."""
    result: set[str] = set()
    todo = [payload]
    while todo:
        value = todo.pop()
        if isinstance(value, list):
            todo.extend(value)
        elif isinstance(value, dict):
            if value.get("offerType") == "seated_class":
                block = value.get("availabilityBlockId")
                if isinstance(block, str) and block.startswith("seated:"):
                    result.add(block.removeprefix("seated:"))
                for key in ("sessionId", "session_id"):
                    alias = value.get(key)
                    if isinstance(alias, (str, int)) and not isinstance(alias, bool):
                        result.add(str(alias))
                source = value.get("sourceAvailabilityBlock")
                if isinstance(source, dict):
                    alias = source.get("sessionId")
                    if isinstance(alias, (str, int)) and not isinstance(alias, bool):
                        result.add(str(alias))
            todo.extend(value.values())
    return result - {""}


def audit(root: Path, restricted: set[str]) -> dict[str, int]:
    docs = root / "docs"
    # Enumerate static public entry points, including historical detail files
    # not in the current finder, aliases and redirect targets. Admin/internal
    # tooling is not a customer route; it requires separate access validation.
    excluded = {"admin", "internal", "drafts", "control-center"}
    paths = [p for p in docs.rglob("*.html") if p.relative_to(docs).parts[0] not in excluded]
    for rel in ("_redirects", "sitemap.xml", "public_schedule.json"):
        path = docs / rel
        if not path.is_file():
            raise ValueError("Required public route artifact missing")
        paths.append(path)
    feeds = sorted((docs / "data/block-selector-availability").glob("*.json"))
    if len(feeds) != 8:
        raise ValueError("Public selector inventory incomplete")
    paths.extend(feeds)
    # A generated privacy tombstone is independent negative evidence. The
    # legacy alias may not yet be represented in the canonical inventory.
    # Do not turn it into scheduling identity or infer open status from its absence.
    tombstoned = set()
    for p in (docs / "classes").glob("*.html"):
        if p.stem != "index":
            page = p.read_text(encoding="utf-8")
            if all(marker in page for marker in TOMBSTONE):
                tombstoned.add(p.stem)
    counts = Counter()
    for path in paths:
        rel = path.relative_to(docs)
        kind = ("selector" if path in feeds else "schedule" if rel.name == "public_schedule.json"
                else "redirect" if rel.name == "_redirects" else "sitemap" if rel.name == "sitemap.xml"
                else "finder" if rel.as_posix() == "classes/index.html"
                else "detail" if rel.parts[0] == "classes" else "other_html")
        counts[kind + "_scanned"] += 1
        text = path.read_text(encoding="utf-8")
        if references(text) & (restricted | tombstoned if kind == "selector" else restricted):
            counts[kind + "_route_hits"] += 1
        if kind == "selector" and selector_identities(json.loads(text)) & (restricted | tombstoned):
            counts["selector_restricted_seated_hits"] += 1
        if kind == "detail" and path.stem in restricted:
            if not all(marker in text for marker in TOMBSTONE) or path.stem in text:
                counts["restricted_direct_page_hits"] += 1
    return dict(sorted(counts.items()))


def self_test():
    from tempfile import TemporaryDirectory
    assert route_ids("https://coastalcprtraining.enrollware.com/enroll?id=222&amp;id=111") == {"111", "222"}
    assert route_ids("/classes/222.html#ForwardToEnrollware") == {"222"}
    assert route_ids("/register/?session=%32%32%32") == {"222"}
    assert not route_ids("https://example.invalid/register/?session=222")
    assert not references("course 222, date 222")
    with TemporaryDirectory() as d:
        root = Path(d)
        docs = root / "docs"
        (docs / "classes").mkdir(parents=True)
        feeds = docs / "data/block-selector-availability"
        feeds.mkdir(parents=True)
        for i in range(8):
            (feeds / f"{i}.json").write_text("{}")
        for rel in ("_redirects", "sitemap.xml", "public_schedule.json"):
            (docs / rel).write_text("")
        (docs / "classes/index.html").write_text('<a href="/classes/111.html">Public</a>')
        (docs / "classes/111.html").write_text('<a href="/register/?session=111">Join</a>')
        detail = docs / "classes/222.html"
        detail.write_text('<a href="https://coastalcprtraining.enrollware.com/enroll?id=222">Old join</a>')
        assert audit(root, {"222"})["restricted_direct_page_hits"] == 1
        assert audit(root, {"222"})["detail_route_hits"] == 1
        detail.write_text('<meta name="robots" content="noindex,nofollow">This class is not publicly listed')
        assert not any(k.endswith("_hits") for k in audit(root, {"222"}))
        family = feeds / "0.json"
        family.write_text(json.dumps({
            "dates": [{"startTimes": [{"courses": [
                {"courseId": "222", "offerType": "opening", "availabilityBlockId": "opening:222"},
                {"courseId": "123", "offerType": "seated_class", "availabilityBlockId": "seated:111"},
            ]}]}],
        }))
        assert not any(k.endswith("_hits") for k in audit(root, set()))
        family.write_text(json.dumps({"courses": [{
            "courseId": "123", "offerType": "seated_class", "availabilityBlockId": "seated:222",
            "registrationUrl": "mailto:frontdesk@example.invalid?subject=Scheduled+class",
        }]}))
        assert audit(root, set())["selector_restricted_seated_hits"] == 1
        family.write_text(json.dumps({"courses": [{"offerType": "seated_class",
            "sourceAvailabilityBlock": {"sessionId": "222"}}]}))
        assert audit(root, set())["selector_restricted_seated_hits"] == 1
        family.write_text("{}")
        (docs / "_redirects").write_text("/old /classes/222.html 302")
        assert audit(root, {"222"})["redirect_route_hits"] == 1
        (docs / "public_schedule.json").write_text('{"registration_url":"/register/?session=222"}')
        assert audit(root, {"222"})["schedule_route_hits"] == 1
        (docs / "sitemap.xml").write_text("<loc>https://www.910cpr.com/classes/222.html</loc>")
        assert audit(root, {"222"})["sitemap_route_hits"] == 1


if __name__ == "__main__":
    try:
        self_test()
        source = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        if not isinstance(source, list) or not all(isinstance(v, str) and v for v in source):
            raise ValueError("Invalid restricted identity inventory")
        counts = audit(Path.cwd(), set(source))
        print(json.dumps(dict(restricted_identity_count=len(set(source)), **counts), sort_keys=True))
        if any(k.endswith("_hits") and v for k, v in counts.items()):
            raise ValueError("Restricted public route survived")
    except Exception:
        raise SystemExit("Generated route audit failed; private details withheld") from None