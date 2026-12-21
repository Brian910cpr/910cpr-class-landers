"""Explicit native capabilities and truthful requests; no external checkout fallback."""
import json
import re
from datetime import datetime
from functools import lru_cache
from html import escape, unescape
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

ROOT=Path(__file__).resolve().parents[1]
ORIGIN='https://www.910cpr.com'
CAPABILITIES=ROOT/'data/config/native_class_checkout_capabilities.json'
LOCATION_RESOURCES=ROOT/'data/config/location_resource_map.json'


@lru_cache(maxsize=1)
def _public_location_aliases():
    """Customer display only. Internal room identity remains in source records."""
    try:
        places=json.loads(LOCATION_RESOURCES.read_text(encoding='utf8')).get('locations',[])
    except (OSError,ValueError,TypeError):
        return {}
    aliases={}
    for place in places:
        if not isinstance(place,dict):
            continue
        public=str(place.get('canonical_public_location') or place.get('public_display_name') or '').lstrip(': ').strip()
        if not public:
            continue
        names=[place.get('canonical_public_location'),place.get('public_display_name'),*(place.get('aliases') or [])]
        for resource in place.get('internal_resources') or []:
            if isinstance(resource,dict):
                names.extend([resource.get('resource_name'),*(resource.get('aliases') or [])])
        for name in names:
            key=str(name or '').lstrip(': ').strip().casefold()
            if key:
                aliases[key]=public
    return aliases


def public_location_display(value):
    """Use approved office label in customer HTML/email, not for resource matching."""
    raw=str(value or '').lstrip(': ').strip()
    return _public_location_aliases().get(raw.casefold(),raw)


def owned_registration(value, sid, course=''):
    if not isinstance(value,str) or not value: return ''
    try:
        u=urlsplit(value if value.startswith('https:') else ORIGIN+value if value.startswith('/') and not value.startswith('//') else value)
        q=parse_qs(u.query,keep_blank_values=True)
        if (u.scheme!='https' or u.netloc not in {'www.910cpr.com','910cpr.com'} or u.username or u.password or u.fragment or u.path!='/register/' or q.get('session')!=[sid]): return ''
        # A second identity spelling must not select a different occurrence.
        if any(k.lower() in {'session','session_id','sessionid','id','classid','classschedid','class_id'} and k!='session' for k in q): return ''
        if any(k.lower()=='course' and k!='course' for k in q): return ''
        if 'course' in q and q['course']!=[course]: return ''
        return urlunsplit(('https','www.910cpr.com',u.path,u.query,''))
    except ValueError: return ''


def owned_registration_targets(value):
    """Recognize owned destinations for denial only; never authorize a URL."""
    if not isinstance(value, str) or not value:
        return set()
    try:
        u = urlsplit(value)
        if u.path not in {'/register', '/register/'}:
            return set()
        if u.netloc:
            if u.scheme not in ('', 'http', 'https') or u.hostname not in {'www.910cpr.com', '910cpr.com'}:
                return set()
        elif u.scheme or not value.startswith('/') or value.startswith('//'):
            return set()
        # Denial recognizes historical identity spellings and ambiguous
        # query strings. This does not change the strict admission parser.
        keys = {'session', 'session_id', 'sessionid', 'id', 'classid', 'classschedid', 'class_id'}
        return {value for key, values in parse_qs(u.query, keep_blank_values=True).items()
                if key.lower() in keys for value in values if value}
    except ValueError:
        return set()


def _visibility_records(session):
    # A normalized row can still retain an incumbent nested status record.
    # An explicit restriction in either representation wins; absent legacy
    # flags do not create a new authorization or change the old capability path.
    status = session.get('status')
    return (session, status) if isinstance(status, dict) else (session,)


def explicit_nonpublic_visibility(session):
    return any(str(row.get('visibility') or '').strip().casefold()
               in {'private', 'unlisted', 'internal'}
               for row in _visibility_records(session))


def public_registration_restricted(session):
    return explicit_nonpublic_visibility(session) or any(
        row.get('public_direct_booking') is False
        or str(row.get('public_direct_booking')).strip().casefold() == 'false'
        for row in _visibility_records(session))


def restricted_native_ids(session):
    """Negative-only identities from a row with an explicit restriction."""
    if not public_registration_restricted(session):
        return set()
    sid = str(session.get('session_id') or session.get('id') or '').strip()
    canonical = str(session.get('canonical_session_id') or '').strip()
    ids = {sid} - {''}
    if re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', canonical):
        ids.add(canonical)
    return ids


def registration_denial_targets(value):
    """Typed negative-only targets; never grants registration eligibility."""
    targets = {('native', sid) for sid in owned_registration_targets(value)}
    try:
        url = urlsplit(value)
        if (url.scheme in ('', 'http', 'https') and
                url.hostname == 'coastalcprtraining.enrollware.com' and
                url.path in ('/enroll', '/enroll/')):
            keys = {'id', 'classid', 'classschedid', 'class_id', 'session', 'session_id', 'sessionid'}
            targets.update(('legacy', sid)
                           for key, values in parse_qs(url.query, keep_blank_values=True).items()
                           if key.lower() in keys for sid in values if sid)
    except (ValueError, TypeError):
        pass
    return targets


def row_denial_targets(row):
    """A legacy alias requires exact numeric source identity, not geometry."""
    sid = str(row.get('session_id') or row.get('id') or '').strip()
    if not sid:
        return set()
    targets = {('native', sid)}
    canonical = str(row.get('canonical_session_id') or '').strip()
    if re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', canonical):
        targets.add(('native', canonical))
    # Keep alias evidence separate from the broader negative-only URL matcher.
    try:
        raw = str(row.get('registration_url') or row.get('register_url') or '')
        url = urlsplit(raw)
        if (re.fullmatch(r'[0-9]+', sid) and url.scheme == 'https'
                and url.netloc == 'coastalcprtraining.enrollware.com'
                and url.path == '/enroll' and not url.fragment
                and parse_qs(url.query, keep_blank_values=True).get('id') == [sid]
                and registration_denial_targets(raw) == {('legacy', sid)}
                and not any(k.lower() in {'id', 'classid', 'classschedid', 'class_id', 'session', 'session_id', 'sessionid'}
                            and k != 'id' for k in parse_qs(url.query, keep_blank_values=True))):
            targets.add(('legacy', sid))
    except ValueError:
        pass
    return targets


def withhold_restricted_owned_routes(html, restricted_ids):
    """Compatibility wrapper for existing native-only callers."""
    return withhold_restricted_routes(html, {('native', sid) for sid in restricted_ids})


def withhold_restricted_routes(html, restricted_targets):
    """Remove known denied destinations without regenerating historical pages."""
    restricted = set(restricted_targets)
    if not restricted:
        return html

    def denied(url):
        return bool(restricted & registration_denial_targets(unescape(url)))

    def anchor(match):
        tag = match.group(0)
        href = re.search(r"""(?<![\w-])href\s*=\s*(["'])(.*?)\1""", tag, re.I | re.S)
        if not href or not denied(href[2]):
            return tag
        # Preserve the quote style and surrounding attributes; replace only
        # the misleading CTA label and destination.
        tag = tag[:href.start(2)] + '/classes/' + tag[href.end(2):]
        opening_end = tag.index('>') + 1
        closing_start = tag.lower().rindex('</a')
        return tag[:opening_end] + 'Browse bookable classes' + tag[closing_start:]

    html = re.sub(r'<a\b[^>]*>.*?</a\s*>', anchor, html, flags=re.I | re.S)
    return re.sub(
        r"""(\bregister_url\s*:\s*)(["'])([^"'\r\n]*)\2""",
        lambda m: m[1] + m[2] + '/classes/' + m[2] if denied(m[3]) else m[0],
        html,
    )


def registration_action(session, *, verified_only=False):
    # Mirror the existing publication exclusion at the action boundary.
    # A configured capability is identity evidence, not permission to publish
    # a private appointment. Missing legacy visibility alone is not rejection.
    demand = str(session.get('demand_status') or '').strip().casefold()
    if (public_registration_restricted(session)
            or (session.get('canonical_session_id') and demand in
                {'stale_reconciliation','stale_anchor','ambiguous'})):
        return dict(mode='unavailable',href='/classes/',label='Browse bookable classes',notice='Online registration is not available for this class.')
    sid=str(session.get('session_id') or session.get('id') or '')
    course=str(session.get('course_number') or session.get('course_id') or '')
    start=session.get('start_at') or session.get('start_sort') or ''
    location=str(session.get('location_display') or session.get('location_name') or '')
    cap=json.loads(CAPABILITIES.read_text(encoding='utf8'))['sessions'].get(sid)
    native=''
    numeric_courses={str(session.get(k) or '') for k in ('course_id','course_number') if str(session.get(k) or '').isdigit()}
    eligible=(len(numeric_courses)<=1 and str(session.get('registration_status') or '').lower() not in {'closed','full','cancelled','canceled'} and str(session.get('session_status') or '').lower() not in {'cancelled','canceled','completed','proposed','rescheduled'} and session.get('is_full') is not True)
    if cap and eligible:
        try:
            matches=(course==cap['course_id'] and datetime.fromisoformat(str(start)).tzinfo is not None
                and datetime.fromisoformat(str(start))==datetime.fromisoformat(cap['starts_at'])
                and location.strip().lstrip(': ').casefold()==cap['location'].lstrip(': ').casefold())
        except (ValueError,TypeError): matches=False
        if matches: native=ORIGIN+'/register/?'+urlencode({'session':sid})
    elif not cap and eligible and not verified_only:
        # Standalone native landers are validated by their dedicated backend.
        # Public schedule publication always requests verified_only.
        native=owned_registration(session.get('registration_url') or session.get('register_url'),sid,course)
    if native: return dict(mode='native',href=native,label='Register',notice='')
    return dict(mode='unavailable',href='/classes/',label='Browse bookable classes',notice='Online registration is not available for this class.')


def rewrite_detail_routes(html, session, sessions=None, *, restricted_ids=()):
    """Regenerate routing only, preserving existing design, content and price bytes."""
    sessions=sessions or {}
    restricted = set(restricted_ids)
    for sid, row in sessions.items():
        if public_registration_restricted(row):
            restricted.add(str(sid))
            restricted.update(restricted_native_ids(row))
    restricted.update(restricted_native_ids(session))
    html = withhold_restricted_owned_routes(html, restricted)
    action=registration_action(session)
    active=not re.search(r'class_status:\s*"(?:completed|cancelled|rescheduled|sold_out|unavailable|proposed)"',html)
    def anchor(match):
        tag=match.group(0);href_match=re.search(r'href="([^"]*)"',tag)
        if not href_match: return tag
        href=unescape(href_match[1]);u=urlsplit(href)
        label=re.sub('<[^>]*>','',tag.split('>',1)[1].rsplit('</a>',1)[0]).strip()
        target=None
        if u.scheme == 'mailto' and parse_qs(u.query).get('subject', [''])[0].startswith('Class request'):
            return re.sub(r'href="[^"]*"', 'href="/classes/"',tag,1).replace(label,'Browse bookable classes')
        if u.hostname=='coastalcprtraining.enrollware.com':
            if u.path=='/enroll':
                sid=parse_qs(u.query).get('id',[''])[0]
                target=registration_action(sessions.get(sid,dict(session_id=sid)))
            else:
                return re.sub(r'href="[^"]*"', 'href="/classes/"',tag,1).replace(label,'Browse scheduled classes')
        elif (u.scheme in {'','https'} and u.netloc in {'','www.910cpr.com','910cpr.com'}
              and re.fullmatch(r'/classes/\d+\.html',u.path)
              and (label in {'Book This Class','Continue to Registration'} or u.fragment=='ForwardToEnrollware')):
            # Do not merely relabel an unverified booking link as a detail link:
            # the forwarding fragment still activates the historical page's JS.
            # Public routing must use the current admitted capability, not an
            # arbitrary standalone URL inherited from a related source row.
            sid=re.search(r'/(\d+)\.html',u.path)[1]
            related=sessions.get(sid)
            target=registration_action(related or dict(session_id=sid), verified_only=True)
            if not related or u.query or u.fragment not in {'','ForwardToEnrollware'}:
                target=dict(mode='unavailable',href='/classes/',label='Browse bookable classes')
        if target:
            tag=re.sub(r'href="[^"]*"','href="'+escape(target['href'],quote=True)+'"',tag,1)
            tag=tag.replace(label,target['label'])
        return tag
    html=re.sub(r'<a\b[^>]*>.*?</a>',anchor,html,flags=re.S)
    if action['mode']=='unavailable':
        html=html.replace('View details and continue to secure registration with 910CPR.', 'View other bookable classes.')
        html=re.sub(
            r'(<p class="subhead">)([^<]*?) with direct registration after the class details below\.(</p>)',
            lambda m:m[1]+m[2]+'. Online registration is not available for this class.'+m[3],
            html,count=1,
        )
    if active and '<div class="cta-panel">' in html:
        start=html.index('<div class="cta-panel">');end=html.index('</div>',html.index('<div class="cta-row">',start))
        panel=html[start:end]
        panel=re.sub(r'(<a[^>]*class="button primary"[^>]*href=")[^"]*("[^>]*>).*?(</a>)',lambda m:m[1]+escape(action['href'],quote=True)+m[2]+('Continue to Registration' if action['mode']=='native' else action['label'])+m[3],panel,count=1,flags=re.S)
        if action['mode']=='unavailable':
            panel=re.sub(r'(<p class="cta-panel-label">).*?(</p>)',r'\1Online registration unavailable\2',panel,flags=re.S)
            panel=re.sub(r'(<p class="cta-panel-copy">).*?(</p>)',lambda m:m[1]+action['notice']+m[2],panel,flags=re.S)
        html=html[:start]+panel+html[end:]
    html=re.sub(r'(register_url:\s*")[^"]*(")',lambda m:m[1]+action['href']+m[2],html,count=1)
    html=re.sub(r'(schedule_url:\s*")[^"]*(")',r'\1/classes/\2',html,count=1)
    # Legacy forwarding may open native registration only, never a contact composer.
    html=html.replace('if (!shouldForward || !pageContext.register_url) return;', 'if (!shouldForward || !pageContext.register_url || !pageContext.register_url.startsWith("https://www.910cpr.com/register/")) return;')
    def legacy_url(m):
        u=urlsplit(unescape(m[0]));sid=parse_qs(u.query).get('id',[''])[0]
        return registration_action(sessions.get(sid,dict(session_id=sid)))['href'] if u.path=='/enroll' else '/classes/'
    return re.sub(r'https://coastalcprtraining\.enrollware\.com/[^\s"<>]+',legacy_url,html)


def rewrite_directory_routes(html,sessions):
    def card(m):
        text=m[0];sid=re.search(r'class="class-finder-secondary" href="/classes/(\d+)\.html"',text)[1]
        action=registration_action(sessions[sid])
        return re.sub(r'(<a class="class-finder-primary" href=")[^"]*(">).*?(</a>)',lambda x:x[1]+escape(action['href'],quote=True)+x[2]+action['label']+x[3],text,flags=re.S)
    html=re.sub(r'<article class="class-finder-card[^>]*>.*?</article>',card,html,flags=re.S)
    html=re.sub(r'<a href="https://coastalcprtraining\.enrollware\.com/[^"]*">Full class schedule</a>','<a href="/courses/">Browse course types</a>',html)
    return html
