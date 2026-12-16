"""Protected offline browser evidence for inherited action surfaces.

All browser requests are intercepted; never contact a booking endpoint.
Counts are diagnostic, not authorization or a replacement for the static gate.
"""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit, unquote, urljoin
import json
import sys

from scripts.audit_generated_public_routes import LOCAL, LEGACY, route_ids, references
from scripts.audit_route_occurrence_evidence import Context, typed_target, private_write

ORIGIN = "https://www.910cpr.com"
EXCLUDED = {"admin", "internal", "drafts", "control-center", "register", "api"}
MAX_PAGES = 12
MAX_CLICKS = 24
OBSERVE_MS = 1500  # bounded observation, never proof of non-reachability
ACTION_KEYS = {"href", "action", "formaction", "data-original-href",
               "data-registration-url", "onclick"}
CLICK_TAGS = {"a", "area"}

# Diagnostic only: capture synchronous script writes to link attributes before
# the first DOM snapshot. Raw URLs and stack frames stay in the private receipt.
# Parser insertion, dataset writes, innerHTML replacement and later navigation
# are not exhaustively instrumented; missing evidence is not a clearance.
TRACE_SCRIPT = """
(() => {
  const rows = [], keys = new Set(['href','action','formaction','data-original-href','data-registration-url']);
  let overflow = 0, nextNode = 0;
  const nodeIds = new WeakMap();
  const nodeId = node => nodeIds.get(node) || null;
  const get = Element.prototype.getAttribute;
  const record = (node, key, before, after, operation) => {
    if (!keys.has(key) || before === after) return;
    if (rows.length >= 512) { overflow++; return; }
    if (!nodeIds.has(node)) nodeIds.set(node, ++nextNode);
    rows.push({node:nodeId(node), tag:node.tagName, key, before, after, operation, stack:String(new Error().stack || '').slice(0,4000)});
  };
  for (const name of ['setAttribute','removeAttribute']) {
    const original = Element.prototype[name];
    Element.prototype[name] = function(...args) {
      const key = typeof args[0] === 'string' ? args[0].toLowerCase() : '';
      const watched = keys.has(key);
      let before;
      if (watched) { try { before = get.call(this,key); } catch (_) {} }
      const result = Reflect.apply(original,this,args);
      if (watched) { try { record(this,key,before,get.call(this,key),name); } catch (_) {} }
      return result;
    };
  }
  for (const proto of [HTMLAnchorElement.prototype, HTMLAreaElement.prototype]) {
    const d = Object.getOwnPropertyDescriptor(proto,'href');
    if (!d || !d.set || !d.configurable) continue;
    Object.defineProperty(proto,'href',{...d,set(value) {
      let before;
      try { before = get.call(this,'href'); } catch (_) {}
      const result = Reflect.apply(d.set,this,[value]);
      try { record(this,'href',before,get.call(this,'href'),'href_setter'); } catch (_) {}
      return result;
    }});
  }
  Object.defineProperty(window,'__offlineRouteWriteEvidence',{value:()=>({rows:rows.slice(),overflow})});
  Object.defineProperty(window,'__offlineRouteNodeId',{value:nodeId});
})();
"""


def source_attributes(docs, source, old_ids):
    parser = Context()
    parser.feed((docs / source.lstrip("/")).read_text(encoding="utf-8"))
    result = []
    for tag, attrs in parser.elements:
        for key, value in attrs.items():
            if key not in ACTION_KEYS or not value or not references(value) & old_ids:
                continue
            if tag == "link" and key == "href" and attrs.get("rel", "").lower() == "canonical":
                continue
            kind = ("link_control" if tag in CLICK_TAGS else
                    "form_control" if tag in {"form", "button", "input"} else
                    "noncontrol_attribute" if tag in {"link", "meta", "base", "script"} else
                    "other_element_unresolved")
            result.append({"kind": kind, "tag": tag, "attribute": key, "value": value})
    return result


def candidates(docs, old_ids):
    result = []
    for path in sorted(docs.rglob("*.html")):
        rel = path.relative_to(docs)
        if rel.parts[0] in EXCLUDED or path.is_symlink():
            continue
        raw = path.read_text(encoding="utf-8")
        if not references(raw) & old_ids:
            continue
        parser = Context()
        parser.feed(raw)
        if any(kind == "action_attribute" and references(value) & old_ids
               for kind, value in parser.refs):
            result.append("/" + rel.as_posix())
    return result


def is_booking(raw):
    u = urlsplit(raw)
    p = unquote(u.path).rstrip("/")
    return (u.hostname == LEGACY or
            (u.hostname in LOCAL and (p == "/register" or p.startswith("/register/"))))


def local_file(docs, raw):
    u = urlsplit(raw)
    if u.scheme != "https" or u.netloc != "www.910cpr.com":
        return None
    path = unquote(u.path)
    if path.endswith("/"):
        path += "index.html"
    parts = path.lstrip("/").split("/")
    if not parts or parts[0] in EXCLUDED or any(x in {"", ".", ".."} for x in parts):
        return None
    file = docs.joinpath(*parts)
    # No arbitrary data reads or internal paths, including symlink targets.
    if file.suffix.lower() not in {".html", ".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".webp", ".ico", ".woff", ".woff2"}:
        return None
    if not file.is_file() or any(p.is_symlink() for p in [file, *file.parents] if p != docs.parent):
        return None
    if not file.resolve().is_relative_to(docs.resolve()):
        return None
    return file


def probe(browser, docs, source, old_ids, click_budget, counts):
    from playwright.sync_api import Error
    evidence = {"source": source, "attempts": [], "controls": [], "served_navigation": [],
                "blocked_requests": [], "script_writes": [], "source_attributes": source_attributes(docs, source, old_ids)}
    for attr in evidence["source_attributes"]:
        counts["source_attribute_" + attr["kind"]] += 1
    context = browser.new_context(service_workers="block", accept_downloads=False)
    phase = "load"
    def serve(route):
        req = route.request
        raw = req.url
        try:
            if is_booking(raw):
                targets = typed_target(raw)
                counts["booking_attempt_raw_alias_match" if route_ids(raw) & old_ids
                       else "booking_attempt_other_or_untyped"] += 1
                evidence["attempts"].append({"phase": phase, "url": raw,
                                              "typed": targets, "navigation": req.is_navigation_request()})
                route.fulfill(status=403, body="Offline probe: booking blocked")
                return
            if req.method != "GET":
                counts["non_get_blocked"] += 1
                route.abort()
                return
            file = local_file(docs, raw)
            if file is None:
                counts["unserved_request_blocked"] += 1
                evidence["blocked_requests"].append({"phase": phase, "type": req.resource_type, "url": raw})
                route.abort()
                return
            if req.is_navigation_request():
                evidence["served_navigation"].append({"phase": phase, "url": raw})
            route.fulfill(path=str(file))
        except Exception:
            counts["route_handler_error"] += 1
            try:
                route.abort()
            except Exception:
                pass
    context.route("**/*", serve)
    context.add_init_script(TRACE_SCRIPT)
    context.route_web_socket("**/*", lambda ws: ws.close())
    page = context.new_page()
    page.on("dialog", lambda dialog: dialog.dismiss())
    page.set_default_timeout(2000)
    try:
        def load():
            page.goto(ORIGIN + source, wait_until="domcontentloaded", timeout=5000)
            page.wait_for_timeout(OBSERVE_MS)
        try:
            load()
        except Error:
            counts["page_load_unresolved"] += 1
            return evidence, 0
        # Collect source-to-consumer evidence before any click or reload erases
        # the first document's trace. Preserve location for redirect ambiguity.
        evidence["initial_rendered_url"] = page.url
        try:
            trace = page.evaluate("() => window.__offlineRouteWriteEvidence?.() ?? null")
            if trace is None:
                counts["source_script_trace_unavailable"] += 1
            else:
                counts["script_trace_overflow"] += trace["overflow"]
                for write in trace["rows"]:
                    if any(isinstance(write[k], str) and references(write[k]) & old_ids
                           for k in ("before", "after")):
                        evidence["script_writes"].append(write)
                counts["script_writes_matching_alias"] += len(evidence["script_writes"])
        except Error:
            counts["source_script_trace_unavailable"] += 1
        controls = page.locator("a[href],area[href],form[action],button[formaction],input[formaction],[data-original-href],[data-registration-url],[onclick]")
        # Snapshot attributes, not the visible/private text.
        entries = controls.evaluate_all("""nodes => nodes.map((el,i) => ({
          i, node:window.__offlineRouteNodeId?.(el) ?? null,
          tag:el.tagName, href:el.getAttribute('href'), action:el.getAttribute('action'),
          formaction:el.getAttribute('formaction'), original:el.getAttribute('data-original-href'),
          registration:el.getAttribute('data-registration-url'), onclick:el.getAttribute('onclick')
        }))""")
        flagged = [e for e in entries if any(
            references(v) & old_ids or route_ids(urljoin(ORIGIN+source, v)) & old_ids
            for k,v in e.items() if k not in {"i","tag"} and isinstance(v,str))]
        counts["rendered_flagged_controls"] += len(flagged)
        if not flagged:
            counts["source_no_rendered_flagged_control"] += 1
            counts["source_unresolved_no_rendered_control"] += 1
            if any(a["kind"] != "noncontrol_attribute" for a in evidence["source_attributes"]):
                counts["source_unresolved_action_attribute_not_rendered"] += 1
        # Follow the actual live node whose original alias was rewritten, even
        # when no flagged attribute survived the first census. Do not treat a
        # rewrite as a clearance; the replacement can still forward on click.
        matched_nodes = {w['node'] for w in evidence['script_writes']}
        rewritten = [e for e in entries if e['node'] in matched_nodes and e not in flagged]
        counts['rewritten_live_controls'] += len(rewritten)
        counts['rewritten_nodes_unresolved'] += len(matched_nodes - {e['node'] for e in entries})
        used = 0
        for entry in flagged + rewritten:
            is_rewritten = entry in rewritten
            href = entry["href"]
            absolute = urljoin(ORIGIN + source, href or "")
            u = urlsplit(absolute)
            # Exercise real link clicks only. Forms, non-web handlers and
            # unsupported controls remain unresolved, never treated as safe.
            if (entry["tag"] not in {"A", "AREA"} or not href or
                    u.scheme not in {"http","https"} or u.username or u.password):
                counts["control_not_exercised"] += 1
                continue
            if used >= click_budget:
                counts["click_budget_unresolved"] += 1
                continue
            phase = "reload"
            try:
                load()
                control = controls.nth(entry["i"])
                if is_rewritten:
                    # Re-establish alias lineage after reload; a matching href
                    # alone does not identify the same control.
                    current = control.evaluate("el => ({node:window.__offlineRouteNodeId?.(el) ?? null, tag:el.tagName})")
                    trace = page.evaluate("() => window.__offlineRouteWriteEvidence?.() ?? null")
                    if (not trace or current['tag'] != entry['tag'] or current['node'] is None or
                            not any(w['node'] == current['node'] and any(
                                isinstance(w[k], str) and references(w[k]) & old_ids
                                for k in ('before', 'after')) for w in trace['rows'])):
                        counts['rewritten_reload_lineage_unresolved'] += 1
                        continue
                if control.get_attribute("href") != href:
                    counts["control_changed_unresolved"] += 1
                    continue
                if not control.is_visible():
                    counts["hidden_control_unresolved"] += 1
                    continue
                phase = "click"
                used += 1
                before = len(evidence["attempts"])
                control.click(timeout=2000, no_wait_after=True)
                page.wait_for_timeout(OBSERVE_MS)
                counts["click_observed"] += 1
                counts["click_with_booking_attempt" if len(evidence["attempts"]) > before
                       else "click_no_booking_attempt_observed"] += 1
                if is_rewritten:
                    counts['rewritten_click_observed'] += 1
                    counts['rewritten_click_with_booking_attempt' if len(evidence['attempts']) > before
                           else 'rewritten_click_no_booking_attempt_observed'] += 1
                evidence["controls"].append({"href": href, "after": page.url,
                                              "rewritten_alias_lineage": is_rewritten,
                                              "booking_attempt": len(evidence["attempts"]) > before})
            except Error:
                counts["click_unresolved"] += 1
        return evidence, used
    finally:
        context.close()


def self_test(browser):
    # An actual click into a historical forwarding fragment must be observed
    # at the blocked registration boundary. Ordinary navigation is a control.
    with TemporaryDirectory() as tmp:
        docs = Path(tmp)
        (docs/"classes").mkdir()
        (docs/"classes"/"case.html").write_text(
            '<a href="/classes/forward.html#ForwardToEnrollware" data-original-href="/register/?session=synthetic">Go</a>'
            '<a href="/classes/ordinary.html" data-original-href="/register/?session=synthetic">Read</a>')
        (docs/"classes"/"forward.html").write_text(
            '<script>if(location.hash==="#ForwardToEnrollware")location.href="/register/?session=synthetic";</script>')
        (docs/"classes"/"ordinary.html").write_text("<p>Ordinary navigation</p>")
        counts = Counter()
        receipt, used = probe(browser, docs, "/classes/case.html", {"synthetic"}, 2, counts)
        assert used == 2 and counts["click_observed"] == 2
        assert counts["click_with_booking_attempt"] == 1
        assert counts["click_no_booking_attempt_observed"] == 1
        assert counts["booking_attempt_raw_alias_match"] == 1
        assert candidates(docs, {"synthetic"}) == ["/classes/case.html"]
        assert local_file(docs, ORIGIN + "/classes/../register/index.html") is None
        assert local_file(docs, "https://example.invalid/classes/case.html") is None

        # Delayed DOM generation and same-origin intermediate navigation.
        # Fixture-only script; no production JSON or credentials are served.
        (docs/"classes"/"delayed.html").write_text(
            '<div data-registration-url="/register/?session=synthetic">Pending</div>'
            '<script src="/classes/delayed.js"></script>')
        (docs/"classes"/"delayed.js").write_text(
            'setTimeout(()=>{const a=document.createElement("a");'
            'a.href="/classes/intermediate.html";'
            'a.dataset.originalHref="/register/?session=synthetic";'
            'a.textContent="Continue";document.body.append(a)},750);')
        (docs/"classes"/"intermediate.html").write_text(
            '<script>setTimeout(()=>location.href="/register/?session=synthetic",750)</script>')
        counts = Counter()
        receipt, used = probe(browser, docs, "/classes/delayed.html", {"synthetic"}, 2, counts)
        assert used == 1 and counts["click_with_booking_attempt"] == 1
        assert counts["control_not_exercised"] == 1
        assert any(x["phase"] == "click" and x["url"].endswith("/classes/intermediate.html")
                   for x in receipt["served_navigation"])
        assert counts["booking_attempt_raw_alias_match"] == 1

        # A source href disappears before the rendered census. The trace must
        # identify the actual mutating script and old/new attributes, not infer
        # that the original static link was safe or never rendered.
        (docs/"classes"/"rewrite.html").write_text(
            '<a id="a" href="/classes/synthetic.html" data-original-href="/register/?session=synthetic">Go</a>'
            '<script src="/classes/rewrite.js"></script>')
        (docs/"classes"/"rewrite.js").write_text(
            'const a=document.getElementById("a");a.href="/classes/";a.removeAttribute("data-original-href");')
        counts = Counter()
        receipt, used = probe(browser, docs, "/classes/rewrite.html", {"synthetic"}, 1, counts)
        assert used == 1 and counts["rendered_flagged_controls"] == 0
        assert counts['rewritten_live_controls'] == 1
        assert counts['rewritten_click_observed'] == 1
        assert counts['rewritten_click_no_booking_attempt_observed'] == 1
        assert counts["script_writes_matching_alias"] == 2
        assert {w["operation"] for w in receipt["script_writes"]} == {"href_setter", "removeAttribute"}
        assert all("/classes/rewrite.js" in w["stack"] for w in receipt["script_writes"])
        assert any(w["before"] == "/classes/synthetic.html" and w["after"] == "/classes/"
                   for w in receipt["script_writes"])

        # The replacement href itself can be clean yet the click handler
        # still forward to an old booking destination. Exercise that path.
        (docs/'classes'/'rewrite-forward.html').write_text(
            '<a id="a" href="/classes/synthetic.html">Go</a>'
            '<script>const a=document.getElementById("a");a.href="/classes/ordinary.html";'
            'a.addEventListener("click",e=>{e.preventDefault();location.href="/register/?session=synthetic"});</script>')
        counts = Counter()
        receipt, used = probe(browser, docs, '/classes/rewrite-forward.html', {'synthetic'}, 1, counts)
        assert used == 1 and counts['rendered_flagged_controls'] == 0
        assert counts['rewritten_click_with_booking_attempt'] == 1
        assert counts['booking_attempt_raw_alias_match'] == 1
        assert receipt['controls'][0]['rewritten_alias_lineage']

        (docs/"classes"/"metadata.html").write_text(
            '<link rel="alternate" href="/register/?session=synthetic">')
        assert source_attributes(docs, "/classes/metadata.html", {"synthetic"})[0]["kind"] == "noncontrol_attribute"


def main():
    from playwright.sync_api import sync_playwright
    docs = Path.cwd() / "docs"
    old_ids = set(json.loads(Path(sys.argv[1]).read_text()))
    output = Path(sys.argv[2])
    sources = candidates(docs, old_ids)
    counts = Counter(action_source_pages=len(sources))
    receipts = []
    with sync_playwright() as p:
        # Interception is the primary control; a nonfunctional proxy is an
        # additional network backstop. Never use an authenticated browser.
        browser = p.chromium.launch(channel="chrome", headless=True,
            proxy={"server":"http://127.0.0.1:1"},
            args=["--disable-background-networking","--disable-quic",
                  "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
        try:
            self_test(browser)
            counts["synthetic_browser_control_passed"] = 1
            counts["synthetic_delayed_intermediate_control_passed"] = 1
            counts["synthetic_script_write_attribution_passed"] = 1
            counts['synthetic_rewritten_click_lineage_passed'] = 1
            budget = MAX_CLICKS
            for source in sources[:MAX_PAGES]:
                evidence, used = probe(browser, docs, source, old_ids, budget, counts)
                budget -= used
                receipts.append(evidence)
                if evidence["blocked_requests"]:
                    counts["source_with_unserved_dependencies"] += 1
            counts["source_budget_unresolved"] = max(0, len(sources)-MAX_PAGES)
        finally:
            browser.close()
    private_write(output, json.dumps(receipts, sort_keys=True).encode())
    print(json.dumps(dict(sorted(counts.items())), sort_keys=True))
    if counts["route_handler_error"]:
        raise ValueError("interception error")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Offline browser route evidence incomplete; private details withheld") from None
