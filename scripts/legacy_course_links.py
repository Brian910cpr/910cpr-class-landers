"""Update links on retained session landers without retiring or reindexing pages."""
from html import escape, unescape
import json
import re
from urllib.parse import parse_qs, urlsplit

OWN = {"www.910cpr.com", "910cpr.com", None}
CALENDAR = "/courses/"
ANCHOR = re.compile(r"<a\b[^>]*>.*?</a\s*>", re.I | re.S)
LINK = re.compile(r"""(?<![-\w])(href|data-original-href|data-empty-link|data-full-schedule-link)=(["'])(.*?)\2""", re.I)
JS_LINK = re.compile(r"""\b(register_url|schedule_url|course_page_url):\s*(["'])(.*?)\2""")
DETAIL = re.compile(r"/classes/(\d+)\.html")
OLD_REQUEST = re.compile(r"Class request \d{1,12}$", re.I)
SALE_LABEL = re.compile(r"\b(?:Book This Class|Continue to Registration|Reserve your seat|Register online|Register now|Register|Browse bookable classes)\b", re.I)


def calendar_for_page(text, configs):
    match = re.search(r"""\bconst pageContext\s*=\s*\{([\s\S]*?)\};""", text)
    if not match:
        return None
    context = match[1]
    course = re.search(r"""\bcourse_id:\s*["'](\d+)["']""", context)
    if not course:
        return CALENDAR
    name = re.search(r"""\bcourse_name:\s*["']([^"'\r\n]+)["']""", context)
    maritime = bool(name and re.search(r"\b(?:USCG|Coast Guard|Maritime|AMERHA-216)\b", name[1], re.I))
    for key, config in configs.items():
        if (key == "uscg-first-aid-cpr-aed") != maritime:
            continue
        if any(str(option.get("course_id")) == course[1] for option in config.get("course_options", ())):
            path = config.get("output_path", "")
            if re.fullmatch(r"docs/(?:courses/)?[a-z-]+\.html", path):
                return "/" + path.removeprefix("docs/")
    return CALENDAR


def repaired_links(html, configs, native_ids):
    """Rewrite only obsolete routes and their booking labels. Leave page content,
    canonical metadata and privacy placeholders unchanged."""
    calendar = calendar_for_page(html, configs)
    if calendar is None or "This class is not publicly listed" in html:
        return html
    native_ids = set(map(str, native_ids))

    def replacement(raw, *, booking=False):
        value = unescape(raw)
        try:
            u = urlsplit(value)
        except ValueError:
            return None
        if (u.hostname or "").endswith(".enrollware.com"):
            return calendar
        if u.scheme == "mailto" and u.path.lower() == "brian@910cpr.com":
            sub = parse_qs(u.query).get("subject", [""])[0]
            return calendar if OLD_REQUEST.fullmatch(sub) else None
        if u.hostname not in OWN or u.scheme not in {"", "http", "https"}:
            return None
        if u.path.rstrip("/") == "/register":
            query = parse_qs(u.query, keep_blank_values=True)
            ids = query.get("session", [])
            identity_values = [
                value for key, values in query.items()
                if key.lower() in {"session", "session_id", "sessionid", "id",
                                   "classid", "classschedid", "class_id"}
                for value in values
            ]
            if (booking or identity_values) and (
                len(ids) != 1 or identity_values != ids or ids[0] not in native_ids
            ):
                return calendar
        detail = DETAIL.fullmatch(u.path)
        if detail and (booking or u.fragment == "ForwardToEnrollware"):
            return None if detail[1] in native_ids else calendar
        if u.path in {"/schedule.html", "/classes", "/classes/", "/classes/index.html"} and booking:
            return calendar
        return None

    def update_attr(match, booking=False):
        target = replacement(match[3], booking=booking)
        return match[0] if target is None else f'{match[1]}={match[2]}{escape(target, quote=True)}{match[2]}'

    def update_anchor(match):
        raw = match[0]
        opening, tail = raw.split(">", 1)
        body, close = re.split(r"(?=</a\s*>$)", tail, maxsplit=1, flags=re.I)
        plain = re.sub(r"<[^>]*>", "", body).strip()
        booking = SALE_LABEL.fullmatch(plain) is not None
        href = next((x for x in LINK.finditer(opening) if x[1].lower() == "href"), None)
        updated = LINK.sub(lambda m: update_attr(m, booking), opening)
        if href and booking and replacement(href[3], booking=True) is not None:
            body = SALE_LABEL.sub("See current dates", body, count=1)
        return updated + ">" + body + close

    html = ANCHOR.sub(update_anchor, html)
    html = re.sub(
        r"""(?i)\b(data-empty-link|data-full-schedule-link|data-original-href)=(["'])(.*?)\2""",
        update_attr,
        html,
    )

    def update_js(match):
        key, quote, value = match.groups()
        if replacement(value, booking=key == "register_url") is None:
            return match[0]
        target = "" if key == "register_url" else calendar
        return f"{key}: {quote}{target}{quote}"
    html = JS_LINK.sub(update_js, html)
    # Search engines also read the old purchase URL in Event JSON-LD. If its
    # destination is no longer verified, do not present a general calendar as
    # a buyable offer. Keep the class description, canonical and robots intact.
    def update_structured(match):
        try:
            data = json.loads(match[2])
        except ValueError:
            return match[0]

        def clean(row):
            if isinstance(row, list):
                return [clean(el) for el in row]
            if not isinstance(row, dict):
                return row
            updated = {k: clean(v) for k, v in row.items()}
            same = updated.get("sameAs")
            if isinstance(same, str) and replacement(same) is not None:
                updated.pop("sameAs", None)
            elif isinstance(same, list):
                remaining = [v for v in same if not isinstance(v, str) or replacement(v) is None]
                if remaining:
                    updated["sameAs"] = remaining
                else:
                    updated.pop("sameAs", None)
            offers = updated.get("offers")
            def clean_offer(offer):
                if not isinstance(offer, dict) or not isinstance(offer.get("url"), str):
                    return offer
                raw = offer["url"]
                if replacement(raw, booking=True) is None:
                    return offer
                # Only a uniquely typed legacy destination may be translated.
                # Never resurrect an obsolete native or detail URL from a
                # coincidental query parameter or duplicate legacy identity.
                try:
                    parsed = urlsplit(unescape(raw))
                    ids = [v for k, values in parse_qs(parsed.query, keep_blank_values=True).items()
                           if k.lower() in {"id", "classid", "classschedid", "class_id"} for v in values]
                except ValueError:
                    return None
                if (parsed.scheme == "https"
                        and parsed.netloc == "coastalcprtraining.enrollware.com"
                        and parsed.path == "/enroll" and not parsed.fragment
                        and len(ids) == 1 and ids[0] in native_ids
                        and parse_qs(parsed.query, keep_blank_values=True).get("id") == ids):
                    return dict(offer, url="https://www.910cpr.com/register/?session=" + ids[0])
                return None
            if isinstance(offers, list):
                offered = [v for item in offers if (v := clean_offer(item)) is not None]
                if offered:
                    updated["offers"] = offered
                else:
                    updated.pop("offers", None)
            elif offers:
                candidate = clean_offer(offers)
                if candidate is None:
                    updated.pop("offers", None)
                else:
                    updated["offers"] = candidate
            return updated

        updated = clean(data)
        if updated == data:
            return match[0]
        safe = json.dumps(updated, ensure_ascii=False, indent=2).replace("<", "\\u003c")
        return match[1] + "\n" + safe + "\n" + match[3]

    return re.sub(
        r"""(<script\b[^>]*\btype=["']application/ld\+json["'][^>]*>)([\s\S]*?)(</script\s*>)""",
        update_structured,
        html,
        flags=re.I,
    )
