"""Read-only audit of numeric course pages in the published source tree."""
import json
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from scripts.ensure_analytics_tags import audit_html

ROOT = Path(__file__).resolve().parents[1]


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.robots = set()
        self.canonical = ""
        self.redirect = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a":
            self.links.append(a.get("href") or "")
        elif tag == "meta" and (a.get("name") or "").lower() == "robots":
            self.robots.update(s.strip().lower() for s in (a.get("content") or "").split(","))
        elif tag == "meta" and (a.get("http-equiv") or "").lower() == "refresh":
            self.redirect = True
        elif tag == "link" and (a.get("rel") or "").lower() == "canonical":
            self.canonical = a.get("href") or ""


def inspect(path, sitemap):
    markup = path.read_text(encoding="utf-8")
    page = Page()
    page.feed(markup)
    links = [urlsplit(href) for href in page.links]
    legacy = any((u.hostname or "").endswith(".enrollware.com") and u.path.startswith(("/enroll", "/schedule", "/register")) for u in links)
    native = any(u.path.rstrip("/") == "/register" and "session" in parse_qs(u.query) and (u.hostname in (None, "www.910cpr.com", "910cpr.com")) for u in links)
    direct_growth = [parse_qs(u.query).get("subject", [""])[0] for u in links if u.scheme == "mailto" and u.path.lower() == "brian@910cpr.com"]
    return {
        "tag_status": audit_html(path).status,
        "noindex": "noindex" in page.robots,
        "sitemap": f"https://www.910cpr.com/classes/{path.name}" in sitemap,
        "tombstone": "This class is not publicly listed" in markup or "This class has passed" in markup,
        "meta_redirect": page.redirect,
        "date_section": "js-live-session-group" in markup,
        "legacy_enrollment_href": legacy,
        "native_register_href": native,
        "old_class_request_href": any(re.fullmatch(r"Class request \d{1,12}", sub, re.I) for sub in direct_growth),
        "timed_class_request_href": any(re.fullmatch(r"[\w &]+ class request: \d{4}-\d{2}-\d{2} \d{2}:\d{2}", sub, re.I) for sub in direct_growth),
    }


def audit(root=ROOT):
    classes = root / "docs/classes"
    sitemap = (root / "docs/sitemap.xml").read_text(encoding="utf-8")
    inventory = [p for p in sorted(classes.glob("*.html")) if p.stem.isdigit()]
    if not inventory:
        raise ValueError("Published numeric class page inventory is missing")
    tags, flags, routes = Counter(), Counter(), Counter()
    nonstandard, legacy_indexable = [], []
    for p in inventory:
        row = inspect(p, sitemap)
        tags[row["tag_status"]] += 1
        flags.update(k for k, val in row.items() if val is True)
        if row["tag_status"] != "ok":
            nonstandard.append(p.stem)
        if row["legacy_enrollment_href"] and not row["noindex"]:
            legacy_indexable.append(p.stem)
        if row["sitemap"] and row["noindex"]:
            routes["sitemap_and_noindex"] += 1
        if row["old_class_request_href"] and not row["timed_class_request_href"]:
            routes["old_request_only"] += 1
    return {"pages": len(inventory), "tags": dict(tags), "flags": dict(flags),
        "routing_checks": dict(routes), "nonstandard_class_ids": nonstandard[:20],
        "indexable_legacy_link_examples": legacy_indexable[:20]}


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
