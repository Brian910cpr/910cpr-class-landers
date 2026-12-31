"""Explicit owner-auth native maintenance. Never runs during preview or GET."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import urllib.error
import urllib.request
from scripts.fetch_canonical_scheduling_demand import DEFAULT_URL, validate_admin_key
from scripts.native_bls_offer_publication import active
ROOT = Path(__file__).resolve().parents[1]
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise ValueError('Native maintenance redirect refused')


def now():
    return datetime.now(timezone.utc).isoformat()


def write_status(status, attempted_at, **details):
    target = ROOT / 'debug/status/native_publication_maintenance.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix('.tmp')
    temporary.write_text(json.dumps(dict(status=status, attemptedAt=attempted_at,
        recordedAt=now(), **details)) + '\n')
    temporary.replace(target)


def run():
    if (os.environ.get('GITHUB_REPOSITORY') != 'Brian910cpr/910cpr-class-landers'
            or os.environ.get('GITHUB_REF') != 'refs/heads/main'
            or os.environ.get('GITHUB_ACTIONS') != 'true'):
        raise ValueError('Trusted main publication runner required')
    attempted_at = now()
    write_status('not_attempted', attempted_at)
    try:
        if not active(ROOT):
            return None
        req = urllib.request.Request(DEFAULT_URL, method='POST',
            data=b'{"action":"release_expired_native_holds"}',
            headers={'content-type':'application/json','x-hot-sync-admin-key':validate_admin_key(os.environ.get('HOT_SYNC_ADMIN_KEY',''))})
        write_status('attempting', attempted_at)
        with urllib.request.build_opener(NoRedirect).open(req,timeout=30) as response:
            body=json.load(response)
        if not isinstance(body,dict) or body.get('batchLimit') != 32 or body.get('schemaVersion') != 'native-publication-maintenance.v1' or any(type(body.get(k)) is not int or not 0 <= body[k] <= 32 for k in ['released','examined']):
            raise ValueError('Invalid native maintenance result')
        observed = body.get('observedAt')
        if not isinstance(observed,str) or len(observed)>64 or datetime.fromisoformat(observed.replace('Z','+00:00')).tzinfo is None:
            raise ValueError('Invalid native maintenance timestamp')
        body={k:body[k] for k in ['schemaVersion','released','examined','batchLimit','observedAt']}
    except Exception as exc:
        details = {}
        if isinstance(exc, urllib.error.HTTPError):
            category = 'http_error'
            details['httpStatus'] = exc.code
        elif isinstance(exc, TimeoutError) or (isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)):
            category = 'timeout'
        elif isinstance(exc, urllib.error.URLError):
            category = 'transport_error'
        elif isinstance(exc, (ValueError, KeyError, TypeError)):
            category = 'invalid_input_or_result'
        else:
            category = 'unexpected_error'
        write_status('failed', attempted_at, errorCategory=category, **details)
        raise RuntimeError('Native maintenance failed: ' + category) from None
    write_status('success', attempted_at, **body)
    return body

if __name__=='__main__':run()
