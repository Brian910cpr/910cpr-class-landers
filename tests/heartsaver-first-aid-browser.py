"""Read-only route checks against checked-out files or the public HTTPS origin."""

import argparse
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import Error, expect, sync_playwright

DOCS = Path(__file__).resolve().parents[1] / "docs"
LANDER = "/courses/heartsaver-first-aid-cpr-aed.html"
FORMATS = (
    ("See in-person options", "first-aid-cpr-aed", "209809"),
    ("See blended options", "first-aid-cpr-aed-blended", "329495"),
)


class QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


PUBLIC_ORIGIN = "https://www.910cpr.com"
PUBLIC_DOCUMENTS = {LANDER, "/heartsaver.html"}
PUBLIC_STATIC_PREFIXES = ("/assets/", "/images/", "/css/")
PUBLIC_JSON = "/data/block-selector-availability/heartsaver.json"


def permitted(request, origin, public):
    url = urlsplit(request.url)
    if f"{url.scheme}://{url.netloc}" != origin or request.method not in ("GET", "HEAD"):
        return False
    if not public:
        return True
    if request.resource_type == "document":
        return url.path in PUBLIC_DOCUMENTS
    return (url.path.startswith(PUBLIC_STATIC_PREFIXES)
            and request.resource_type in ("script", "stylesheet", "image", "font")) or (
                url.path == PUBLIC_JSON and request.resource_type in ("fetch", "xhr"))


def verify(origin, public=False):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            for viewport, mobile in (({"width": 390, "height": 844}, True),
                                     ({"width": 1366, "height": 900}, False)):
                for label, anchor, course_id in FORMATS:
                    # A fresh context per navigation, no stored credentials or service workers.
                    # Routing also disables the browser HTTP cache.
                    context = browser.new_context(
                        viewport=viewport, is_mobile=mobile, has_touch=mobile,
                        service_workers="block",
                        extra_http_headers={"Cache-Control": "no-cache", "Pragma": "no-cache"} if public else {})
                    lifecycle = {"closing": False, "cancelled": 0}
                    try:
                        def isolated_route(route, state=lifecycle):
                            try:
                                if state["closing"] or not permitted(route.request, origin, public):
                                    route.abort()
                                elif not public:
                                    route.continue_()
                                else:
                                    # Browser routing may not intercept every redirect hop.
                                    # Fetch only the allowlisted URL, reject redirects before
                                    # handing any response back to the browser.
                                    response = route.fetch(max_redirects=0, max_retries=0)
                                    if state["closing"] or 300 <= response.status < 400:
                                        route.abort()
                                    else:
                                        route.fulfill(response=response)
                            except Error as exc:
                                # A late intercepted request can be cancelled during explicit
                                # teardown even after networkidle. Never suppress a live error.
                                if not (state["closing"] and (
                                        "Request context disposed" in str(exc)
                                        or "Target page, context or browser has been closed" in str(exc))):
                                    raise
                                state["cancelled"] += 1
                        context.route("**/*", isolated_route)
                        page = context.new_page()
                        errors = []
                        page.on("pageerror", lambda err: errors.append(str(err)))
                        response = page.goto(origin + LANDER, wait_until="domcontentloaded")
                        assert response is not None and response.ok
                        assert urlsplit(page.url).path == LANDER
                        if public:
                            # Allowlisted HTTP metadata only; no page bodies, cookies or URLs with identifiers.
                            headers = response.headers
                            age = headers.get("age", "")
                            cache = headers.get("cf-cache-status", "").upper()
                            print(f"public lander HTTP {response.status}; age={age if age.isdigit() else 'unknown'}; "
                                  f"cache={cache if cache in ('HIT', 'MISS', 'DYNAMIC', 'BYPASS', 'EXPIRED', 'REVALIDATED', 'STALE', 'UPDATING') else 'unknown'}; "
                                  f"observed={datetime.now(timezone.utc).isoformat()}", flush=True)
                        expect(page.locator('a[href*="enrollware"], [data-row-href], [data-original-href]')).to_have_count(0)
                        link = page.get_by_role("link", name=label, exact=True)
                        expect(link).to_be_visible()
                        # Exact destination before any navigation; never touch registration/payment.
                        expect(link).to_have_attribute("href", f"/heartsaver.html#{anchor}")
                        with page.expect_navigation(wait_until="domcontentloaded") as navigation:
                            link.click()
                        destination = navigation.value
                        assert destination is not None and destination.ok
                        page.wait_for_url(f"{origin}/heartsaver.html#{anchor}")
                        selected = page.locator('#course-option-list [aria-pressed="true"][data-course-id]')
                        expect(selected).to_have_count(1)
                        expect(selected).to_have_attribute("data-course-id", course_id)
                        # Let allowed requests finish before disposing the context. Keep the\n                        # request guard installed through teardown (never unroute live traffic).\n                        if public:\n                            page.wait_for_load_state("networkidle", timeout=15000)\n                        assert not errors, ("public page script error" if public else errors)
                        print(f"{viewport['width']}px: {label} selected {course_id}; "
                              f"destination HTTP {destination.status}", flush=True)
                    finally:
                        lifecycle["closing"] = True
                        context.close()
                        if public and lifecycle["cancelled"]:
                            print(f"Teardown cancelled {lifecycle['cancelled']} intercepted requests", flush=True)
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--public", action="store_true", help="Read-only verification of the fixed public origin")
    args = parser.parse_args()
    if args.public:
        # Avoid exposing arbitrary DOM snippets in hosted public failure logs.
        try:
            verify(PUBLIC_ORIGIN, public=True)
        except Exception:
            raise SystemExit("Public route verification failed; no checkout was attempted.") from None
        return
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietStaticHandler, directory=str(DOCS))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            verify(f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
