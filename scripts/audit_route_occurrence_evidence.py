"""Count-only, same-input evidence for the existing cross-surface privacy gate.

No classification here exempts a route from the incumbent gate. The pure
selector build is replayed after refresh; it does not overwrite public bytes.
"""
from collections import Counter, defaultdict
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from html.parser import HTMLParser
from io import StringIO
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit, unquote, parse_qsl

from scripts.audit_generated_public_routes import (
    ROUTE, DETAIL, LOCAL, LEGACY, references, route_ids, TOMBSTONE,
)

INPUTS = (
    "data/runtime/canonical_scheduling_demand.json",
    "data/sessions_current.json",
    "docs/data/schedule_future.json",
    "data/audit/live_availability_snapshot_preview.json",
    "data/config/block_schedule_pages.json",
    "data/config/course_catalog.json",
    "data/config/people_catalog.json",
    "data/config/location_resource_map.json",
    "data/config/public_location_policy.json",
    "data/config/public_offer_policy.json",
    "data/config/layered_scheduling_policy.json",
    "data/inventory/course_consumption_rules.json",
    "data/inventory/appointment_containers.json",
)


def manifest(root):
    return {p: sha256((root / p).read_bytes()).hexdigest() for p in INPUTS}


def state(row):
    visibility = str(row.get("visibility") or "").lower().strip()
    if (visibility and visibility != "public") or row.get("public_direct_booking") is False:
        return "restricted"
    if visibility == "public" and row.get("public_direct_booking") is True:
        return "explicit_public"
    return "unknown"


def typed_target(raw):
    try:
        u = urlsplit(raw)
        host = (u.hostname or "").lower()
    except ValueError:
        return []
    p = unquote(u.path)
    if host == LEGACY and p.rstrip("/") == "/enroll":
        ns, keys = "legacy", {"id", "classid", "classschedid", "class_id"}
    elif host in LOCAL and p.rstrip("/") in {"/register", "register"}:
        ns, keys = "native", {"session", "sessionid", "session_id"}
    elif host in LOCAL and (match := DETAIL.fullmatch(p)):
        return [("detail", match.group(1))]
    else:
        return []
    return [(ns, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
            if k.lower() in keys]


def occurrence_index(rows):
    result = defaultdict(set)
    for row in rows:
        source = str(row.get("source_file") or "unknown")
        occurrence = tuple(str(row.get(k) or "") for k in ("course_id", "start", "end", "resource"))
        for field, ns in (("external_class_id", "legacy"), ("canonical_session_id", "native"),
                          ("source_event_id", "source_event")):
            value = row.get(field)
            if value is not None and str(value).strip():
                result[(ns, str(value))].add((source, state(row), occurrence))
    return result


class Context(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []
        self.script = False
        self.geometry = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.script = True
        for key, value in attrs.items():
            if not value:
                continue
            if key in {"itemprop", "property", "name"} and value.lower() in {
                "startdate", "enddate", "event:start_time", "event:end_time", "location"
            }:
                self.geometry = True
            context = ("canonical_metadata" if tag == "link" and key == "href"
                       and attrs.get("rel", "").lower() == "canonical" else
                       "action_attribute" if key in {"href", "action", "formaction", "data-original-href",
                                                      "data-registration-url", "onclick"} else "other_attribute")
            self.refs.append((context, value))

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = False

    def handle_data(self, data):
        if self.script:
            self.refs.append(("script_or_structured", data))
            if any(k in data for k in ('"startDate"', '"endDate"', '"location"')):
                self.geometry = True


def classify(root, old_ids, index):
    counts = Counter()
    excluded = {"admin", "internal", "drafts", "control-center"}
    docs = root / "docs"
    for p in docs.rglob("*.html"):
        rel = p.relative_to(docs)
        if rel.parts[0] in excluded:
            continue
        raw = p.read_text(encoding="utf-8")
        detail = rel.parts[0] == "classes" and rel.name != "index.html"
        old_route = bool(references(raw) & old_ids)
        old_direct = detail and p.stem in old_ids and (
            not all(marker in raw for marker in TOMBSTONE) or p.stem in raw)
        if not (old_route or old_direct):
            continue
        kind = "detail" if detail else "other_html"
        counts[kind + "_old_union"] += 1
        counts[kind + "_old_route"] += int(old_route)
        counts[kind + "_old_direct"] += int(old_direct)
        parsed = Context()
        parsed.feed(raw)
        contexts = set()
        for context, value in parsed.refs:
            for match in ROUTE.finditer(value.replace(r"\/", "/")):
                target = match.group(0)
                if not (route_ids(target) & old_ids):
                    continue
                contexts.add(context)
                for ns, identity in typed_target(target):
                    if identity not in old_ids:
                        continue
                    if ns == "detail":
                        counts[kind + "_detail_target_unresolved"] += 1
                        continue
                    records = index.get((ns, identity), set())
                    states = {r[1] for r in records}
                    label = ("same_namespace_restricted" if "restricted" in states else
                             "same_namespace_unknown" if "unknown" in states else
                             "same_namespace_public_unverified_geometry" if states else
                             "no_same_namespace_proof")
                    counts[kind + "_" + label] += 1
                    if len({r[2] for r in records}) > 1:
                        counts[kind + "_multiple_occurrences"] += 1
        for context in contexts:
            counts[kind + "_page_" + context] += 1
        if not contexts:
            counts[kind + "_page_unclassified"] += 1
        if parsed.geometry:
            counts[kind + "_page_geometry_marker"] += 1
    return dict(sorted(counts.items()))


def self_test():
    assert typed_target("/register/?session=synthetic") == [("native", "synthetic")]
    assert typed_target("https://coastalcprtraining.enrollware.com/enroll?id=synthetic") == [("legacy", "synthetic")]
    idx = occurrence_index([
        dict(external_class_id="synthetic", visibility="private", start="a"),
        dict(canonical_session_id="synthetic", visibility="public", public_direct_booking=True, start="b"),
        dict(external_class_id="synthetic", start="c"),
    ])
    assert {r[1] for r in idx["legacy", "synthetic"]} == {"restricted", "unknown"}
    assert {r[1] for r in idx["native", "synthetic"]} == {"explicit_public"}
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        root = Path(d)
        detail = root / "docs/classes"
        detail.mkdir(parents=True)
        (detail / "synthetic.html").write_text(
            '<link rel="canonical" href="/classes/synthetic.html"><meta name="robots" content="noindex,nofollow">This class is not publicly listed')
        (detail / "another.html").write_text(
            '<a href="https://coastalcprtraining.enrollware.com/enroll?id=synthetic">Join</a>')
        (detail / "public.html").write_text('<a href="/register/?session=unrelated">Join</a>')
        counts = classify(root, {"synthetic"}, idx)
        assert counts["detail_old_union"] == 2
        assert counts["detail_page_canonical_metadata"] == 1
        assert counts["detail_page_action_attribute"] == 1
        assert counts["detail_same_namespace_restricted"] == 1


def main():
    self_test()
    root = Path.cwd()
    mode, manifest_path = sys.argv[1:3]
    path = Path(manifest_path)
    if mode == "capture":
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
            json.dump(manifest(root), handle)
        return
    if mode != "audit":
        raise ValueError("invalid mode")
    pre = json.loads(path.read_text())
    before = manifest(root)
    from scripts.block_start_time_selector import (
        build_block_schedule_page, load_block_schedule_page_configs,
    )
    rows = []
    # Never let the pure replay log potentially identifying inputs.
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        for config in load_block_schedule_page_configs().values():
            payload = build_block_schedule_page(config)
            rows.extend(payload["layeredDiagnostics"]["projected_sources"])
    if not rows or before != manifest(root):
        raise ValueError("post-refresh replay input drift")
    old_ids = set(json.loads(Path(sys.argv[3]).read_text()))
    counts = classify(root, old_ids, occurrence_index(rows))
    changed = sum(pre.get(k) != v for k, v in before.items())
    print(json.dumps(dict(input_files_changed_since_pre_refresh=changed,
                          typed_occurrence_projection_rows=len(rows), **counts), sort_keys=True))
    if changed:
        raise ValueError("pre/post generation provenance mismatch")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Same-input route evidence failed; private details withheld") from None
