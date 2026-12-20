"""Count-only, same-input evidence for the existing cross-surface privacy gate.

No classification here exempts a route from the incumbent gate. The pure
selector build is replayed after refresh; it does not overwrite public bytes.
"""
from collections import Counter, defaultdict
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from html.parser import HTMLParser
from io import StringIO
import html
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit, unquote, parse_qsl, urljoin

from scripts.audit_generated_public_routes import (
    ROUTE, DETAIL, LOCAL, LEGACY, KEYS, references, route_ids, TOMBSTONE,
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
    "data/config/anchor_schedule_policy.json",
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


# A recognized but ambiguous booking route must remain in diagnostic
# inventories; returning [] would make callers mistake it for a non-route.
AMBIGUOUS_TARGET = ("ambiguous", "")


def typed_target(raw):
    try:
        u = urlsplit(html.unescape(raw))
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
    if u.scheme not in {"", "http", "https"} or u.username or u.password or u.fragment:
        return [AMBIGUOUS_TARGET]
    # Collect the entire flat identity-key union before choosing a namespace.
    # Aliases that decode to an identity key but are not literally spelled as
    # a supported key are unresolved; do not infer server key precedence.
    pairs = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
             if k.lower() in KEYS]
    if len(pairs) != 1:
        return [AMBIGUOUS_TARGET]
    k, v = pairs[0]
    raw_keys = [part.split("=", 1)[0] for part in u.query.split("&")]
    if k not in keys or raw_keys.count(k) != 1 or not v or v != v.strip():
        return [AMBIGUOUS_TARGET]
    return [(ns, v)]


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
        self.elements = []
        self.inline_scripts = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.elements.append((tag, attrs))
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
            if data.strip():
                self.inline_scripts += 1
            self.refs.append(("script_or_structured", data))
            if any(k in data for k in ('"startDate"', '"endDate"', '"location"')):
                self.geometry = True



class DetailEvidence:
    """Resolve concrete generated targets, never authorize a booking.

    Exact tombstone bytes are positive evidence of a non-booking document.
    Other HTML, scripts and redirects remain subject to the original gate.
    """
    def __init__(self, docs, index):
        self.docs = docs
        self.index = index
        self.cache = {}
        self.redirects = defaultdict(list)
        self.dynamic_redirects = []
        rules = docs / "_redirects"
        if rules.is_file():
            for line in rules.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if not parts or parts[0].startswith("#"):
                    continue
                if len(parts) < 2:
                    continue
                source, destination = parts[:2]
                if "*" in source or ":" in source:
                    self.dynamic_redirects.append(source)
                else:
                    self.redirects[source].append(destination)

    def typed_evidence(self, raw):
        targets = typed_target(raw)
        if len(targets) != 1:
            return "ambiguous_or_unknown"
        ns, identity = targets[0]
        if ns == "ambiguous":
            return "ambiguous_or_unknown"
        if ns == "detail":
            return "detail_chain"
        rows = self.index.get((ns, identity), set())
        states = {r[1] for r in rows}
        if "restricted" in states:
            return "restricted"
        if not rows or "unknown" in states:
            return "unknown_occurrence"
        geometry = {r[2] for r in rows}
        if len(geometry) != 1 or not all(next(iter(geometry))):
            return "ambiguous_or_incomplete_geometry"
        return "explicit_public_candidate"

    def resolve(self, raw):
        from scripts.refresh_class_registration_routes import UNLISTED_DETAIL_HTML
        try:
            u = urlsplit(raw)
            path = unquote(u.path)
        except ValueError:
            return "invalid_target", ()
        if (u.hostname or "").lower() not in LOCAL:
            return "external_target", ()
        if u.scheme not in {"", "http", "https"} or u.username or u.password:
            return "invalid_target", ()
        if not path.startswith("/"):
            # Relative route literals need the document/base URL to resolve.
            return "relative_target_unverified", ()
        if u.query or u.fragment:
            # Query and fragment can affect client-side booking behavior.
            return "query_or_fragment_unverified", ()
        if path in self.cache:
            return self.cache[path]
        result = self._resolve_path(path, UNLISTED_DETAIL_HTML)
        self.cache[path] = result
        return result

    def _resolve_path(self, path, tombstone):
        import re
        if path in self.redirects:
            destinations = self.redirects[path]
            if len(destinations) != 1:
                return "ambiguous_redirect", ()
            # Count exact destination occurrence evidence without assuming
            # that redirects preserve the original query or admission.
            return "exact_redirect_unverified", (self.typed_evidence(destinations[0]),)
        for pattern in self.dynamic_redirects:
            # A matching dynamic rule requires hosted redirect resolution.
            regex = re.escape(pattern).replace(r"\*", ".*")
            regex = re.sub(r":[A-Za-z_][A-Za-z0-9_]*", r"[^/]+", regex)
            if re.fullmatch(regex, path):
                return "dynamic_redirect_unverified", ()
        match = DETAIL.fullmatch(path)
        if not match:
            return "invalid_target", ()
        identity = match.group(1)
        # No traversal, symlink or arbitrary local file reads.
        if not re.fullmatch(r"[A-Za-z0-9_-]+", identity):
            return "invalid_target", ()
        file = self.docs / "classes" / (identity + ".html")
        if file.is_symlink() or not file.is_file():
            return "missing_generated_target", ()
        raw = file.read_text(encoding="utf-8")
        if raw == tombstone:
            return "exact_retired_document", ()
        if identity == "index":
            # Directory document, not a class occurrence. Its own route
            # inventory is still independently checked by the old gate.
            return "generated_directory", ()
        parsed = Context()
        parsed.feed(raw)
        destinations = []
        for context, value in parsed.refs:
            if context not in {"action_attribute", "script_or_structured", "other_attribute"}:
                continue
            for match in ROUTE.finditer(value.replace(r"\/", "/")):
                target = match.group(0)
                if typed_target(target):
                    destinations.append(self.typed_evidence(target))
        return "generated_detail_unverified", tuple(sorted(set(destinations)))

def exact_document_actions(parsed, document):
    """Enumerate actual static navigation attributes, separate from metadata.

    A base element changes resolution for the whole document. Multiple bases,
    external bases, scripts, event handlers and refresh remain explicit unknowns.
    No absence-of-a-regex-match is treated as proof of no booking.
    """
    base = urljoin("https://www.910cpr.com/", document)
    bases = [a.get("href") for tag, a in parsed.elements if tag == "base" and "href" in a]
    hazards = Counter()
    if bases:
        try:
            candidate = urljoin(base, bases[0] or "")
            u = urlsplit(candidate)
            if len(bases) != 1 or not bases[0] or u.scheme != "https" or u.hostname not in LOCAL or u.username or u.password:
                hazards["unverified_base"] += 1
            else:
                base = candidate
        except ValueError:
            hazards["unverified_base"] += 1
    actions = []
    metadata = []
    for tag, attrs in parsed.elements:
        if any(k.startswith("on") for k in attrs):
            hazards["event_handler"] += 1
        if tag in {"iframe", "object", "embed"}:
            hazards["embedded_content"] += 1
        if tag == "script" and attrs.get("src"):
            hazards["external_script"] += 1
        if tag == "meta" and (attrs.get("http-equiv") or "").lower() == "refresh":
            hazards["meta_refresh"] += 1
        if tag == "script" and (attrs.get("type") or "").lower() == "application/ld+json":
            hazards["structured_data_requires_parse"] += 1
        slots = []
        if tag in {"a", "area"} and "href" in attrs:
            slots.append(("action", attrs["href"]))
        if tag == "form":
            slots.append(("action", attrs.get("action") or document))
        if tag in {"button", "input"} and "formaction" in attrs:
            slots.append(("action", attrs["formaction"]))
        if tag == "link" and "canonical" in (attrs.get("rel") or "").lower().split():
            slots.append(("metadata", attrs.get("href")))
        if tag == "meta" and (attrs.get("property") or attrs.get("name") or "").lower() in {"og:url", "twitter:url"}:
            slots.append(("metadata", attrs.get("content")))
        for kind, raw in slots:
            if raw is None:
                hazards["missing_attribute_value"] += 1
                continue
            try:
                target = urljoin(base, raw)
                u = urlsplit(target)
                if u.scheme not in {"http", "https"} or u.username or u.password:
                    hazards["non_http_or_credential_route"] += 1
                    continue
            except ValueError:
                hazards["invalid_attribute_route"] += 1
                continue
            (actions if kind == "action" else metadata).append(target)
    if parsed.inline_scripts:
        hazards["inline_script"] += parsed.inline_scripts
    return actions, metadata, hazards


def document_route_evidence(resolver, raw):
    """Inspect exact generated target bytes and static browser URL resolution.

    Follow local detail links and exact redirects with a bounded worklist.
    A repeated node is counted, not used as a successful terminal. Directory
    and non-detail targets are distinct; scripts and query semantics stay unknown.
    """
    from scripts.refresh_class_registration_routes import UNLISTED_DETAIL_HTML
    counts = Counter()
    queue = [urljoin("https://www.910cpr.com/", raw)]
    visited = set()
    while queue and len(visited) < 24:
        target = queue.pop(0)
        if target in visited:
            counts["repeated_or_cycle"] += 1
            continue
        visited.add(target)
        label, _ = resolver.resolve(target)
        counts[label] += 1
        if label == "exact_redirect_unverified":
            path = unquote(urlsplit(target).path)
            destination = resolver.redirects[path][0]
            absolute = urljoin("https://www.910cpr.com" + path, destination)
            if typed_target(absolute):
                evidence = resolver.typed_evidence(absolute)
                if evidence == "detail_chain":
                    queue.append(absolute)
                else:
                    counts["redirect_" + evidence] += 1
            else:
                counts["redirect_other_unverified"] += 1
        if label != "generated_detail_unverified":
            continue
        u = urlsplit(target)
        path = unquote(u.path)
        identity = DETAIL.fullmatch(path).group(1)
        file = resolver.docs / "classes" / (identity + ".html")
        if file.is_symlink() or not file.is_file():
            counts["target_changed_during_trace"] += 1
            continue
        parsed = Context()
        parsed.feed(file.read_text(encoding="utf-8"))
        actions, metadata, hazards = exact_document_actions(parsed, path)
        counts.update(hazards)
        for url in metadata:
            v = urlsplit(url)
            if v.hostname in LOCAL and unquote(v.path) == path and not v.query and not v.fragment:
                counts["exact_self_metadata"] += 1
            else:
                counts["other_metadata"] += 1
        if len(actions) > 100:
            counts["action_limit_unverified"] += 1
        for url in actions[:100]:
            v = urlsplit(url)
            evidence = resolver.typed_evidence(url)
            if evidence == "detail_chain":
                if v.hostname in LOCAL and unquote(v.path) == path:
                    counts["self_action_unverified" if v.query or v.fragment else "self_navigation"] += 1
                else:
                    queue.append(url)
            elif typed_target(url):
                counts["action_" + evidence] += 1
            else:
                counts["other_action_unverified"] += 1
    if queue:
        counts["trace_limit_unverified"] += len(queue)
    return dict(sorted(counts.items()))


def exact_action_self_test():
    p = Context()
    p.feed('<link rel="canonical" href="case.html"><meta property="og:url" content="case.html">'
           '<a href="../register/?session=public">Join</a><form action="/register/?session=held">'
           '<button formaction="/register/?session=other">Go</button></form>'
           '<a href="#book" onclick="go()">More</a><script src="/js/book.js"></script>')
    actions, metadata, hazards = exact_document_actions(p, "/classes/case.html")
    assert actions == ["https://www.910cpr.com/register/?session=public",
                       "https://www.910cpr.com/register/?session=held",
                       "https://www.910cpr.com/register/?session=other",
                       "https://www.910cpr.com/classes/case.html#book"]
    assert metadata == ["https://www.910cpr.com/classes/case.html"] * 2
    assert hazards == {"event_handler": 1, "external_script": 1}
    p = Context()
    p.feed('<base href="https://example.invalid/"><a href="case.html">A</a>')
    assert exact_document_actions(p, "/classes/case.html")[2]["unverified_base"] == 1
    p = Context()
    p.feed('<base href="/classes/"><a href="../register/?session=public">A</a>')
    assert exact_document_actions(p, "/old.html")[0] == ["https://www.910cpr.com/register/?session=public"]
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        docs = Path(d)
        (docs / "classes").mkdir()
        (docs / "classes/a.html").write_text('<link rel="canonical" href="a.html"><a href="b.html">B</a>')
        (docs / "classes/b.html").write_text('<a href="a.html">A</a><a href="../register/?session=held">Join</a>')
        resolver = DetailEvidence(docs, occurrence_index([dict(canonical_session_id="held", visibility="private")]))
        result = document_route_evidence(resolver, "/classes/a.html")
        assert result["exact_self_metadata"] == 1
        assert result["action_restricted"] == 1
        assert result["generated_detail_unverified"] == 2
        assert result["repeated_or_cycle"] >= 1


def detail_resolution_self_test():
    from tempfile import TemporaryDirectory
    from scripts.refresh_class_registration_routes import UNLISTED_DETAIL_HTML
    with TemporaryDirectory() as d:
        docs = Path(d)
        folder = docs / "classes"
        folder.mkdir()
        (folder / "index.html").write_text("<h1>Directory</h1>")
        (folder / "retired.html").write_text(UNLISTED_DETAIL_HTML)
        (folder / "changed.html").write_text(UNLISTED_DETAIL_HTML + '<script>location.href="/register/?session=held"</script>')
        (folder / "good.html").write_text('<a href="/register/?session=good">Join</a>')
        (docs / "_redirects").write_text("/classes/alias.html /register/?session=held 302\n/classes/dynamic-* /register/ 302\n")
        idx = occurrence_index([
            dict(canonical_session_id="held", visibility="private"),
            dict(canonical_session_id="good", visibility="public", public_direct_booking=True,
                 course_id="course", start="a", end="b", resource="room"),
        ])
        ev = DetailEvidence(docs, idx)
        assert ev.resolve("/classes/retired.html") == ("exact_retired_document", ())
        assert ev.resolve("/classes/index.html") == ("generated_directory", ())
        assert ev.resolve("/classes/missing.html") == ("missing_generated_target", ())
        assert ev.resolve("/classes/changed.html") == ("generated_detail_unverified", ("detail_chain", "restricted"))
        assert ev.resolve("/classes/good.html") == ("generated_detail_unverified", ("explicit_public_candidate",))
        assert ev.resolve("/classes/alias.html") == ("exact_redirect_unverified", ("restricted",))
        assert ev.resolve("/classes/dynamic-test.html") == ("dynamic_redirect_unverified", ())
        assert ev.resolve("classes/retired.html") == ("relative_target_unverified", ())
        assert ev.resolve("/classes/retired.html#booking") == ("query_or_fragment_unverified", ())
        assert ev.resolve("/classes/%2e%2e.html") == ("invalid_target", ())
        assert ev.typed_evidence("/register/?session=good&session=held") == "ambiguous_or_unknown"
        assert ev.typed_evidence("/register/?session=missing") == "unknown_occurrence"


def classify(root, old_ids, index, private_receipt=None):
    counts = Counter()
    trace_cache = {}
    receipts = []
    def trace(kind, source, context, target):
        if target not in trace_cache:
            trace_cache[target] = document_route_evidence(resolver, target)
        report = trace_cache[target]
        receipts.append(dict(source=source, context=context, target=target, evidence=report))
        for label, number in report.items():
            counts[kind + "_trace_" + label] += number
    excluded = {"admin", "internal", "drafts", "control-center"}
    docs = root / "docs"
    resolver = DetailEvidence(docs, index)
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
        if old_direct:
            trace(kind, rel.as_posix(), "direct_document", "/classes/" + p.name)
            direct_label, direct_destinations = resolver.resolve("/classes/" + p.name)
            counts[kind + "_direct_" + direct_label] += 1
            for label in direct_destinations:
                counts[kind + "_direct_destination_" + label] += 1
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
                    if ns == "ambiguous":
                        counts[kind + "_ambiguous_typed_target"] += 1
                        continue
                    if identity not in old_ids:
                        continue
                    if ns == "detail":
                        counts[kind + "_detail_target_unresolved"] += 1
                        trace(kind, rel.as_posix(), context, target)
                        label, destinations = resolver.resolve(target)
                        counts[kind + "_detail_target_" + label] += 1
                        counts[kind + "_detail_target_context_" + context + "_" + label] += 1
                        for destination in destinations:
                            counts[kind + "_detail_destination_" + destination] += 1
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
        if "action_attribute" in contexts or "script_or_structured" in contexts:
            # Record exact static attributes separately from regex candidates.
            actions, metadata, hazards = exact_document_actions(parsed, "/" + rel.as_posix())
            for label, number in hazards.items():
                counts[kind + "_exact_action_hazard_" + label] += number
            for target in actions:
                if typed_target(target):
                    label = resolver.typed_evidence(target)
                    counts[kind + "_exact_action_" + label] += 1
                    receipts.append(dict(source=rel.as_posix(), context="exact_static_action",
                                         target=target, evidence={"typed": label}))
            # Inspect all typed destinations on the flagged action surface,
            # including legitimate controls outside the old restricted alias set.
            for context, value in parsed.refs:
                if context not in {"action_attribute", "script_or_structured", "other_attribute"}:
                    continue
                for match in ROUTE.finditer(value.replace(r"\/", "/")):
                    target = match.group(0)
                    if not typed_target(target):
                        continue
                    label = resolver.typed_evidence(target)
                    counts[kind + "_action_surface_" + context + "_" + label] += 1
        if not contexts:
            counts[kind + "_page_unclassified"] += 1
        if parsed.geometry:
            counts[kind + "_page_geometry_marker"] += 1
    if private_receipt is not None:
        private_write(private_receipt, json.dumps(receipts, sort_keys=True).encode())
    return dict(sorted(counts.items()))


def typed_target_self_test():
    legacy = "https://coastalcprtraining.enrollware.com/enroll?"
    assert typed_target("/register/?session=synthetic") == [("native", "synthetic")]
    assert typed_target(legacy + "id=synthetic") == [("legacy", "synthetic")]
    assert typed_target("/register/?session=%73ynthetic&utm_source=test") == [("native", "synthetic")]
    assert typed_target(legacy + "class_id=synthetic") == [("legacy", "synthetic")]
    for route in (
        "/register/?session=synthetic&id=held",
        legacy + "id=synthetic&session=held",
        "/register/?session=synthetic&amp;id=held",
        "/register/?session=synthetic&session=synthetic",
        "/register/?session=synthetic&session_id=",
        "/register/?session=synthetic&%69d=held",
        "/register/?Session=synthetic",
        "/register/?%73ession=synthetic",
        "/register/?session=",
        "/register/?session=%20synthetic",
        "/register/?session=synthetic#other",
    ):
        assert typed_target(route) == [AMBIGUOUS_TARGET], route
        assert DetailEvidence(Path("."), {}).typed_evidence(route) == "ambiguous_or_unknown"
    assert route_ids("/register/?session=synthetic&id=held") == {"synthetic", "held"}
    assert typed_target("https://example.invalid/register/?session=synthetic") == []
    assert legacy_document_candidate("synthetic", {}, {},
                                     [legacy + "id=synthetic", "/register/?session=good&id=held"], {})[0] == "conflicting_typed_destinations"


def self_test():
    typed_target_self_test()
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



STAGES = ["before_refresh","landscape","anchor_policy","seated_pages","reconcile_public_artifacts","reconciliation_tests","replayed_public_privacy","admin_reference","dashboard_controls","full_public_refresh_validator"]
SCHEDULE = "docs/data/schedule_future.json"
IDENTITY = ("session_id", "id", "class_id", "canonical_session_id", "external_class_id",
            "source_event_id", "source", "source_system")
GEOMETRY = ("course_id", "courseId", "course_number", "start_at", "start", "start_datetime",
            "startsAt", "end_at", "end", "end_datetime", "endsAt", "location", "location_id",
            "location_name", "location_display", "resource", "resource_id", "instructor_id")
ELIGIBILITY = ("visibility", "public_direct_booking", "external_publication_eligible",
               "landing_page_required", "registration_url", "registrationUrl", "appointmentUrl",
               "enrollment_url", "count_available", "schedule_role", "registration_count", "status")


def private_write(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
        handle.write(data)


def compare_schedule(old, new):
    def census(data, fields):
        rows = json.loads(data)["sessions"]
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("invalid schedule")
        return Counter(json.dumps({k: row[k] for k in fields if k in row}, sort_keys=True)
                       for row in rows)
    report = {}
    for label, fields in (("identity", IDENTITY), ("geometry", IDENTITY + GEOMETRY),
                          ("eligibility", IDENTITY + GEOMETRY + ELIGIBILITY)):
        a, b = census(old, fields), census(new, fields)
        report[label + "_removed"] = sum((a - b).values())
        report[label + "_added"] = sum((b - a).values())
    return report



def selector_annotation_matches(before, after, anchor_count):
    """An exact JSON-object comparison, not a general metadata exemption."""
    from copy import deepcopy
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    old_policy = before.get("anchor_policy")
    if not isinstance(old_policy, dict) or old_policy.get("finalized") is not True:
        return False
    if type(anchor_count) is not int or anchor_count < 0:
        return False
    expected = deepcopy(before)
    expected["anchor_policy"]["anchors_promoted"] = anchor_count
    return expected == after


def pinned_projection(root, instant):
    """Diagnostic replay only: retain digests, never write a public selector."""
    from datetime import datetime, timezone
    from unittest.mock import patch
    from scripts import block_start_time_selector as selector
    from scripts import apply_anchor_policy as policy
    from scripts import fetch_canonical_scheduling_demand as demand
    reference = selector.selector_reference_datetime(instant)
    real_validate = demand.validate_payload

    class FrozenClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz is not None else instant.astimezone().replace(tzinfo=None)

    def fixed_validate(packet, *, now=None):
        return real_validate(packet, now=instant)

    def fingerprint(items):
        # Multiplicity matters: duplicate offers cannot disappear in a set.
        return dict(Counter(sha256(json.dumps(item, sort_keys=True, ensure_ascii=False,
                                              separators=(",", ":")).encode()).hexdigest()
                            for item in items))

    before = manifest(root)
    report = {}
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()), \
         patch.object(selector, "selector_reference_datetime", return_value=reference), \
         patch.object(demand, "validate_payload", side_effect=fixed_validate), \
         patch.object(policy, "datetime", FrozenClock):
        configs = selector.load_block_schedule_page_configs()
        if len(configs) != 8:
            raise ValueError("incomplete replay family coverage")
        for key, config in sorted(configs.items()):
            payload = selector.build_block_schedule_page(config)
            diag = payload["layeredDiagnostics"]
            report[key] = {
                "projected": fingerprint(diag["projected_sources"]),
                "occupancy": fingerprint([row for day in diag["reports"]
                                          for row in day["normalized_occupancy"]]),
                "offers": fingerprint(payload["offers"]),
            }
    if manifest(root) != before:
        raise ValueError("pinned replay input drift")
    return report


def capture_anchor_preimage(root, directory, packet, raw):
    from datetime import datetime, timezone
    from scripts import apply_anchor_policy as policy
    from scripts.fetch_canonical_scheduling_demand import validate_payload
    from scripts.anchor_state import promote_seated_sessions
    instant = datetime.now(timezone.utc)
    expected = json.loads(raw)
    demand = validate_payload(json.loads((root / INPUTS[0]).read_bytes()), now=instant)
    expected["sessions"], _ = policy.apply_demand_projection(expected["sessions"], demand)
    anchors = promote_seated_sessions(expected["sessions"])
    policy.annotate_schedule(expected, anchors)
    private_write(directory / "anchor-expected.json", json.dumps(expected).encode())
    for name, digest in packet["selectors"].items():
        value = (root / "docs/data/block-selector-availability" / name).read_bytes()
        if sha256(value).hexdigest() != digest:
            raise ValueError("selector preimage drift")
        private_write(directory / ("anchor-pre-" + name), value)
    projection = pinned_projection(root, instant)
    private_write(directory / "anchor-replay.json", json.dumps(
        {"instant": instant.isoformat(), "projection": projection}).encode())
    if manifest(root) != packet["inputs"]:
        raise ValueError("anchor preimage drift")


def check_anchor_postimage(root, directory, prior, packet, raw):
    from datetime import datetime
    expected = json.loads((directory / "anchor-expected.json").read_bytes())
    actual = json.loads(raw)
    schedule_exact = actual == expected
    selector_exact = 0
    for name, digest in packet["selectors"].items():
        old = (directory / ("anchor-pre-" + name)).read_bytes()
        new = (root / "docs/data/block-selector-availability" / name).read_bytes()
        if (sha256(old).hexdigest() != prior["selectors"].get(name)
                or sha256(new).hexdigest() != digest):
            raise ValueError("selector snapshot integrity mismatch")
        selector_exact += int(selector_annotation_matches(json.loads(old), json.loads(new),
                                                           expected.get("anchor_count")))
    replay = json.loads((directory / "anchor-replay.json").read_bytes())
    post = pinned_projection(root, datetime.fromisoformat(replay["instant"]))
    pre = replay["projection"]
    if pre.keys() != post.keys():
        raise ValueError("replay family coverage mismatch")
    deltas = {}
    for kind in ("projected", "occupancy", "offers"):
        deltas[kind + "_removed"] = sum(sum((Counter(pre[k][kind]) - Counter(post[k][kind])).values())
                                        for k in pre)
        deltas[kind + "_added"] = sum(sum((Counter(post[k][kind]) - Counter(pre[k][kind])).values())
                                      for k in pre)
    immutable = all(prior["inputs"][k] == packet["inputs"][k] for k in INPUTS if k != SCHEDULE)
    if manifest(root) != packet["inputs"]:
        raise ValueError("anchor postimage drift")
    # This is additional proof; the existing static/provenance gate stays intact.
    print(json.dumps(dict(anchor_schedule_exact=schedule_exact, anchor_selectors_exact=selector_exact,
                          anchor_other_inputs_immutable=immutable, pinned_replay_families=len(pre),
                          **deltas), sort_keys=True))
    private_write(directory / "anchor-proof.json", json.dumps(
        {"schedule_exact": schedule_exact, "selectors_exact": selector_exact,
         "other_inputs_immutable": immutable, "deltas": deltas}).encode())


def route_stage_inventory(root, old_ids):
    """Private occurrence/action map, not an admission or release decision."""
    docs = root / "docs"
    excluded = {"admin", "internal", "drafts", "control-center"}
    result = {}
    for file in docs.rglob("*.html"):
        rel = file.relative_to(docs)
        if rel.parts[0] in excluded:
            continue
        if file.is_symlink():
            raise ValueError("unverified symlink in public tree")
        data = file.read_bytes()
        raw = data.decode("utf-8")
        detail = rel.parts[0] == "classes" and rel.name != "index.html"
        direct = detail and file.stem in old_ids and (
            not all(marker in raw for marker in TOMBSTONE) or file.stem in raw)
        if not direct and not references(raw) & old_ids:
            continue
        parsed = Context()
        parsed.feed(raw)
        actions, metadata, hazards = exact_document_actions(parsed, "/" + rel.as_posix())
        keys = set()
        if direct:
            keys.add(("direct_document", "/classes/" + file.name))
        for context, value in parsed.refs:
            for match in ROUTE.finditer(value.replace(r"\/", "/")):
                target = match.group(0)
                if route_ids(target) & old_ids:
                    keys.add((context, target))
        for context, targets in (("exact_static_action", actions), ("exact_metadata", metadata)):
            for target in targets:
                if typed_target(target):
                    keys.add((context, target))
        if not keys:
            keys.add(("unclassified_restricted_reference", ""))
        result[rel.as_posix()] = dict(digest=sha256(data).hexdigest(),
                                      keys=sorted(keys), hazards=dict(hazards))
    return result


def stage_attribution(snapshots, index):
    """Track exact document/action pairs through observed stage boundaries.

    Earlier presence and changed bytes do not prove which function wrote a
    file. Reintroduced actions retain their full observed history.
    """
    final = snapshots[-1][1]
    resolver = DetailEvidence(Path("."), index)
    receipt = []
    counts = Counter()
    for document, entry in final.items():
        for context, target in entry["keys"]:
            key = (context, target)
            present = []
            byte_changes = []
            previous = None
            for stage, snapshot in snapshots:
                record = snapshot.get(document)
                if record and key in {tuple(k) for k in record["keys"]}:
                    present.append(stage)
                digest = record["digest"] if record else None
                if digest != previous:
                    byte_changes.append(stage)
                previous = digest
            if not present or present[-1] != snapshots[-1][0]:
                raise ValueError("stage attribution final mismatch")
            evidence = resolver.typed_evidence(target)
            occurrences = []
            for namespace, identity in typed_target(target):
                for row in sorted(index.get((namespace, identity), set())):
                    occurrences.append((namespace, identity, row))
            counts["stage_first_" + present[0]] += 1
            counts["stage_last_document_change_" + byte_changes[-1]] += 1
            counts["stage_disposition_" + evidence] += 1
            receipt.append(dict(document=document, context=context, target=target,
                                observed_stages=present, document_change_stages=byte_changes,
                                typed_disposition=evidence, candidate_occurrences=occurrences,
                                document_hazards=entry["hazards"]))
    return receipt, dict(sorted(counts.items()))


def route_stage_self_test():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as d:
        root = Path(d)
        docs = root / "docs/classes"
        docs.mkdir(parents=True)
        page = docs / "case.html"
        page.write_text('<link rel="canonical" href="/classes/case.html">')
        before = route_stage_inventory(root, {"case"})
        page.write_text('<link rel="canonical" href="/classes/case.html">'
                        '<a href="../register/?session=case">Join</a>')
        added = route_stage_inventory(root, {"case"})
        page.unlink()
        removed = route_stage_inventory(root, {"case"})
        page.write_text('<link rel="canonical" href="/classes/case.html">'
                        '<a href="../register/?session=case">Join</a>')
        final = route_stage_inventory(root, {"case"})
        index = occurrence_index([
            dict(external_class_id="case", visibility="private"),
            dict(canonical_session_id="case", visibility="public", public_direct_booking=True,
                 course_id="synthetic", start="a", end="b", resource="room"),
        ])
        receipt, counts = stage_attribution(
            [("before_refresh", before), ("seated_pages", added),
             ("reconcile_public_artifacts", removed), ("dashboard_controls", final)], index)
        action = next(row for row in receipt if row["context"] == "exact_static_action")
        assert action["observed_stages"] == ["seated_pages", "dashboard_controls"]
        assert action["document_change_stages"][-1] == "dashboard_controls"
        assert action["typed_disposition"] == "explicit_public_candidate"
        assert len(action["candidate_occurrences"]) == 1
        assert action["candidate_occurrences"][0][0] == "native"
        assert counts["stage_first_before_refresh"] >= 1
        assert all("case" not in key for key in counts)


def finder_membership(root):
    # Match the exact finder identity selector used by lifecycle reconciliation.
    import re
    raw = (root / "docs/classes/index.html").read_text(encoding="utf-8")
    return sorted(set(re.findall(
        r'class="class-finder-secondary" href="/classes/(\d+)\.html"', raw)))


def lifecycle_coverage(documents, prior_ids, current_ids, source_states, index):
    """Compare inherited detail hits with the lifecycle rewriter's ID scope.

    Identity membership is not occurrence equivalence or authorization.
    Retain only fixed categorical counts in stdout; identities stay private.
    """
    counts = Counter()
    receipt = []
    for document, entry in documents.items():
        if not any(k[0] == "direct_document" for k in entry["keys"]):
            continue
        identity = Path(document).stem
        states = source_states.get(identity, set())
        if identity in current_ids:
            scope = "current_finder"
        elif identity in prior_ids:
            scope = "previous_finder_only"
        elif states == {"rejected"}:
            scope = "source_rejected"
        elif states == {"accepted"}:
            scope = "source_accepted_not_listed"
        elif states:
            scope = "source_conflicting"
        else:
            scope = "outside_lifecycle_identity_scope"
        namespaces = {}
        for ns in ("native", "legacy", "source_event"):
            rows = index.get((ns, identity), set())
            if rows:
                namespaces[ns] = sorted({row[1] for row in rows})
        counts["lifecycle_scope_" + scope] += 1
        counts["lifecycle_namespace_" + (
            "_".join(sorted(namespaces)) if namespaces else "none")] += 1
        receipt.append(dict(document=document, scope=scope,
                            source_states=sorted(states), namespaces=namespaces))
    return receipt, dict(sorted(counts.items()))


def lifecycle_coverage_self_test():
    docs = {f"classes/{i}.html": {"keys": [("direct_document", "")]}
            for i in ("1", "2", "3", "4", "5", "6")}
    index = {("legacy", "6"): {("synthetic", "restricted", ("", "", "", ""))},
             ("native", "6"): {("synthetic", "explicit_public", ("", "", "", ""))}}
    receipt, counts = lifecycle_coverage(
        docs, {"2"}, {"1"}, {"3": {"rejected"}, "4": {"accepted"},
                             "5": {"accepted", "rejected"}}, index)
    assert len(receipt) == 6
    for scope in ("current_finder", "previous_finder_only", "source_rejected",
                  "source_accepted_not_listed", "source_conflicting",
                  "outside_lifecycle_identity_scope"):
        assert counts["lifecycle_scope_" + scope] == 1
    assert counts["lifecycle_namespace_legacy_native"] == 1
    assert counts["lifecycle_namespace_none"] == 5


def strict_instant(value):
    from datetime import datetime, timezone
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def legacy_document_candidate(identity, context, event, actions, index):
    """Conservative correlation, not occurrence admission or browser proof.

    Source-event alias membership is not independent legacy identity evidence.
    Require an explicit typed legacy destination before testing exact geometry.
    Do not infer a course from its title, a room from its address, or a timezone.
    """
    offers = event.get("offers")
    offers = offers if isinstance(offers, dict) else {}
    metadata = [context.get("register_url"), offers.get("url")]
    all_targets = [target for raw in [*actions, *metadata]
                   if isinstance(raw, str) for target in typed_target(raw)]
    if AMBIGUOUS_TARGET in all_targets:
        return "conflicting_typed_destinations", {}
    targets = {(ns, token) for ns, token in all_targets if ns in {"legacy", "native"}}
    legacy = ("legacy", identity)
    if legacy not in targets:
        return "no_explicit_legacy_destination", {}
    if targets != {legacy}:
        return "conflicting_typed_destinations", {}
    declared = str(context.get("session_id") or "").strip()
    if declared and declared != identity:
        return "conflicting_document_identity", {}
    course = str(context.get("course_id") or "").strip()
    start = strict_instant(event.get("startDate"))
    end = strict_instant(event.get("endDate"))
    resources = {str(context.get(k)).strip() for k in ("resource", "resource_id")
                 if context.get(k)}
    evidence = dict(legacy_static_action=any(legacy in typed_target(raw) for raw in actions),
                    course_present=bool(course), start_present=start is not None,
                    end_present=end is not None, resource_fields=len(resources))
    if not course or start is None or end is None or end <= start:
        return "document_geometry_incomplete", evidence
    records = index.get(legacy, set())
    matches = [row for row in records
               if row[2][0] == course and strict_instant(row[2][1]) == start
               and strict_instant(row[2][2]) == end]
    evidence["matching_source_rows"] = matches
    if not matches:
        return "no_exact_course_time_candidate", evidence
    if len(resources) != 1 or any(not row[2][3] for row in matches):
        return "course_time_candidate_resource_unverified", evidence
    matched_resources = {row[2][3] for row in matches}
    if matched_resources != resources:
        return "course_time_candidate_resource_conflict", evidence
    states = {row[1] for row in matches}
    if states == {"restricted"}:
        return "restricted_geometry_candidate", evidence
    if states == {"explicit_public"}:
        return "public_geometry_candidate", evidence
    return "geometry_candidate_visibility_unresolved", evidence


def inherited_document_correlation(root, lifecycle_receipt, index):
    from scripts import build_index_and_sitemap as class_index
    counts = Counter()
    receipt = []
    for item in lifecycle_receipt:
        if item["scope"] != "outside_lifecycle_identity_scope":
            continue
        document = item["document"]
        file = root / "docs" / document
        if file.is_symlink() or not file.is_file():
            raise ValueError("inherited document inventory drift")
        raw = file.read_text(encoding="utf-8")
        parsed = Context()
        parsed.feed(raw)
        actions, _, hazards = exact_document_actions(parsed, "/" + document)
        label, evidence = legacy_document_candidate(
            file.stem, class_index.parse_page_context(raw),
            class_index.parse_json_ld_event(raw), actions, index)
        counts["inherited_document_" + label] += 1
        receipt.append(dict(document=document, disposition=label,
                            evidence=evidence, browser_hazards=dict(hazards)))
    return receipt, dict(sorted(counts.items()))


def inherited_document_self_test():
    legacy = "https://coastalcprtraining.enrollware.com/enroll?id=synthetic"
    context = dict(session_id="synthetic", course_id="course", resource_id="room")
    event = dict(startDate="2026-12-05T11:30:00-05:00",
                 endDate="2026-12-05T13:30:00-05:00")
    idx = occurrence_index([
        dict(external_class_id="synthetic", visibility="private", course_id="course",
             start="2026-12-05T16:30:00Z", end="2026-12-05T18:30:00Z", resource="room"),
        dict(canonical_session_id="synthetic", visibility="public", public_direct_booking=True,
             course_id="course", start="2026-12-05T16:30:00Z", end="2026-12-05T18:30:00Z",
             resource="room"),
    ])
    def result(c=context, e=event, a=(legacy,), i=idx):
        return legacy_document_candidate("synthetic", c, e, a, i)[0]
    assert result() == "restricted_geometry_candidate"
    assert result(a=()) == "no_explicit_legacy_destination"
    assert result(a=(legacy, "/register/?session=synthetic")) == "conflicting_typed_destinations"
    assert result(c=dict(context, session_id="other")) == "conflicting_document_identity"
    assert result(e=dict(event, endDate="")) == "document_geometry_incomplete"
    assert result(e=dict(event, startDate="2026-12-05T11:30:00")) == "document_geometry_incomplete"
    assert result(c=dict(context, course_id="other")) == "no_exact_course_time_candidate"
    assert result(c=dict(context, resource_id="")) == "course_time_candidate_resource_unverified"
    assert result(c=dict(context, resource_id="other")) == "course_time_candidate_resource_conflict"
    public = {("legacy", "synthetic"): {("synthetic", "explicit_public",
              ("course", "2026-12-05T16:30:00Z", "2026-12-05T18:30:00Z", "room"))}}
    assert result(i=public) == "public_geometry_candidate"
    assert result(i={**public, ("legacy", "synthetic"): public[("legacy", "synthetic")] |
                     idx[("legacy", "synthetic")]}) == "geometry_candidate_visibility_unresolved"


def stage_snapshot(root, directory, stage):
    old_ids = json.loads((directory.parent / "restricted-route-inventory.json").read_text())
    if not isinstance(old_ids, list) or not all(isinstance(v, str) and v for v in old_ids):
        raise ValueError("invalid restricted inventory")
    old_ids = set(old_ids)
    pos = STAGES.index(stage)
    directory.mkdir(mode=0o700, exist_ok=True)
    raw = (root / SCHEDULE).read_bytes()
    current = manifest(root)
    if current[SCHEDULE] != sha256(raw).hexdigest():
        raise ValueError("schedule capture drift")
    selectors = {p.name: sha256(p.read_bytes()).hexdigest()
                 for p in (root / "docs/data/block-selector-availability").glob("*.json")}
    if len(selectors) != 8:
        raise ValueError("incomplete selector inventory")
    packet = dict(inputs=current, selectors=selectors, finder_ids=finder_membership(root))
    if pos:
        previous = STAGES[pos - 1]
        prior = json.loads((directory / (previous + ".json")).read_bytes())
        old = (directory / (previous + ".schedule")).read_bytes()
        if sha256(old).hexdigest() != prior["inputs"][SCHEDULE]:
            raise ValueError("stage snapshot integrity mismatch")
        changed = [p for p in INPUTS if prior["inputs"][p] != current[p]]
        report = dict(stage=stage, changed_input_paths=changed,
                      selector_files_changed=sum(prior["selectors"].get(k) != selectors.get(k)
                                                 for k in prior["selectors"].keys() | selectors.keys()))
        if SCHEDULE in changed:
            report.update(compare_schedule(old, raw))
        print(json.dumps(report, sort_keys=True))
    if stage == "landscape":
        capture_anchor_preimage(root, directory, packet, raw)
    if stage == "anchor_policy":
        check_anchor_postimage(root, directory, prior, packet, raw)
    private_write(directory / (stage + ".routes"), json.dumps(
        route_stage_inventory(root, old_ids), sort_keys=True).encode())
    private_write(directory / (stage + ".schedule"), raw)
    private_write(directory / (stage + ".json"), json.dumps(packet).encode())


def stage_self_test():
    def packet(**kw):
        return json.dumps({"sessions": [dict(session_id="synthetic", **kw)]}).encode()
    old = packet(start="a", visibility="private")
    annotation = packet(start="a", visibility="private", schedule_role="anchor")
    moved = packet(start="b", visibility="public")
    assert compare_schedule(old, old)["eligibility_added"] == 0
    assert compare_schedule(old, annotation)["geometry_added"] == 0
    assert compare_schedule(old, annotation)["eligibility_added"] == 1
    assert compare_schedule(old, moved)["geometry_added"] == 1
    assert compare_schedule(old, moved)["identity_removed"] == 0
    before = {"anchor_policy": {"finalized": True, "anchors_promoted": 0}, "dates": [{"date": "synthetic"}]}
    after = {"anchor_policy": {"finalized": True, "anchors_promoted": 2}, "dates": [{"date": "synthetic"}]}
    assert selector_annotation_matches(before, after, 2)
    assert not selector_annotation_matches(before, after, 1)
    assert not selector_annotation_matches(before, dict(after, dates=[]), 2)
    assert not selector_annotation_matches(before, dict(after, anchor_policy={"finalized": False, "anchors_promoted": 2}), 2)
    assert not selector_annotation_matches(before, after, True)
    assert not selector_annotation_matches(before, dict(after, unexpected=True), 2)


def proven_anchor_annotation(pre, final, stages, proof):
    """Accept only the independently reconstructed, geometry-neutral annotation.

    The final manifest must match every later stage, and the selector hashes
    must remain fixed after the verified annotation. No other input may drift.
    This is provenance evidence only; the static route gate is independent.
    """
    if set(pre) != set(INPUTS) or set(final) != set(INPUTS):
        return False
    if set(stages) != set(STAGES):
        return False
    if any(set(packet.get("inputs", {})) != set(INPUTS)
           or len(packet.get("selectors", {})) != 8
           for packet in stages.values()):
        return False
    anchor = stages["anchor_policy"]
    landscape = stages["landscape"]
    initial = stages["before_refresh"]
    if initial["inputs"] != pre or landscape["inputs"] != pre:
        return False
    if initial["selectors"] != landscape["selectors"]:
        return False
    if anchor["inputs"] != final:
        return False
    if {k for k in INPUTS if pre[k] != final[k]} != {SCHEDULE}:
        return False
    if set(anchor["selectors"]) != set(landscape["selectors"]):
        return False
    for stage in STAGES[STAGES.index("anchor_policy"):]:
        if (stages[stage]["inputs"] != final
                or stages[stage]["selectors"] != anchor["selectors"]):
            return False
    deltas = proof.get("deltas", {})
    expected = {kind + "_" + direction for kind in ("projected", "occupancy", "offers")
                for direction in ("added", "removed")}
    return (proof.get("schedule_exact") is True
            and type(proof.get("selectors_exact")) is int
            and proof["selectors_exact"] == 8
            and proof.get("other_inputs_immutable") is True
            and set(deltas) == expected
            and all(type(v) is int and v == 0 for v in deltas.values()))


def anchor_annotation_self_test():
    from copy import deepcopy
    pre = dict.fromkeys(INPUTS, "before")
    final = dict(pre, **{SCHEDULE: "annotated"})
    old_selectors = {str(i): "before" for i in range(8)}
    new_selectors = dict.fromkeys(old_selectors, "annotated")
    stages = {stage: dict(inputs=dict(final if i >= STAGES.index("anchor_policy") else pre),
                          selectors=dict(new_selectors if i >= STAGES.index("anchor_policy") else old_selectors))
              for i, stage in enumerate(STAGES)}
    proof = dict(schedule_exact=True, selectors_exact=8, other_inputs_immutable=True,
                 deltas={kind + "_" + direction: 0
                         for kind in ("projected", "occupancy", "offers")
                         for direction in ("added", "removed")})
    assert proven_anchor_annotation(pre, final, stages, proof)
    for key, value in (("schedule_exact", False), ("selectors_exact", 7),
                       ("other_inputs_immutable", False), ("deltas", {})):
        assert not proven_anchor_annotation(pre, final, stages, dict(proof, **{key: value}))
    assert not proven_anchor_annotation(pre, final, stages,
                                        dict(proof, deltas=dict(proof["deltas"], offers_added=1)))
    for key in ("inputs", "selectors"):
        drift = deepcopy(stages)
        drift[STAGES[-1]][key][next(iter(drift[STAGES[-1]][key]))] = "drift"
        assert not proven_anchor_annotation(pre, final, drift, proof)
    assert not proven_anchor_annotation(pre, dict(final, **{INPUTS[0]: "drift"}), stages, proof)


def main():
    self_test()
    stage_self_test()
    detail_resolution_self_test()
    exact_action_self_test()
    route_stage_self_test()
    lifecycle_coverage_self_test()
    inherited_document_self_test()
    anchor_annotation_self_test()
    root = Path.cwd()
    mode, manifest_path = sys.argv[1:3]
    path = Path(manifest_path)
    if mode == "stage":
        stage_snapshot(root, path, sys.argv[3])
        return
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
    index = occurrence_index(rows)
    stage_dir = path.with_name("route-stage-evidence")
    snapshots = [(stage, json.loads((stage_dir / (stage + ".routes")).read_bytes()))
                 for stage in STAGES]
    current_routes = route_stage_inventory(root, old_ids)
    if json.loads(json.dumps(current_routes)) != snapshots[-1][1]:
        raise ValueError("route stage final drift")
    receipt, attribution_counts = stage_attribution(snapshots, index)
    private_write(stage_dir / "private-stage-attribution.json",
                  json.dumps(receipt, sort_keys=True).encode())
    from scripts import build_index_and_sitemap as class_index
    source_states = defaultdict(set)
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        for row in class_index.load_schedule_future_sessions(include_nonpublic_locations=True):
            identity = str(row.get("session_id") or row.get("id") or "").strip()
            if identity:
                source_states[identity].add(
                    "rejected" if class_index.schedule_future_to_public_session(row) is None
                    else "accepted")
    prior_ids = set(json.loads((stage_dir / "before_refresh.json").read_bytes())["finder_ids"])
    current_ids = set(finder_membership(root))
    lifecycle_receipt, lifecycle_counts = lifecycle_coverage(
        current_routes, prior_ids, current_ids, source_states, index)
    private_write(stage_dir / "private-lifecycle-scope.json",
                  json.dumps(lifecycle_receipt, sort_keys=True).encode())
    print(json.dumps(lifecycle_counts, sort_keys=True))
    inherited_receipt, inherited_counts = inherited_document_correlation(root, lifecycle_receipt, index)
    private_write(stage_dir / "private-inherited-document-correlation.json",
                  json.dumps(inherited_receipt, sort_keys=True).encode())
    print(json.dumps(inherited_counts, sort_keys=True))
    counts = classify(root, old_ids, index, stage_dir / "private-route-trace-receipt.json")
    print(json.dumps(attribution_counts, sort_keys=True))
    changed = sum(pre.get(k) != v for k, v in before.items())
    print(json.dumps(dict(input_files_changed_since_pre_refresh=changed,
                          typed_occurrence_projection_rows=len(rows), **counts), sort_keys=True))
    if changed:
        stages = {stage: json.loads((stage_dir / (stage + ".json")).read_bytes())
                  for stage in STAGES}
        proof = json.loads((stage_dir / "anchor-proof.json").read_bytes())
        final_selectors = {p.name: sha256(p.read_bytes()).hexdigest()
                           for p in (root / "docs/data/block-selector-availability").glob("*.json")}
        accepted = (proven_anchor_annotation(pre, before, stages, proof)
                    and manifest(root) == before
                    and final_selectors == stages[STAGES[-1]]["selectors"])
        print(json.dumps({"proven_anchor_annotation_only": accepted}, sort_keys=True))
        if not accepted:
            raise ValueError("pre/post generation provenance mismatch")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Same-input route evidence failed; private details withheld") from None
