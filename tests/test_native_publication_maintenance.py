import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from scripts import maintain_native_publication as maintenance


class MaintenanceStatusTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'debug/status/native_publication_maintenance.json'
        self.path.parent.mkdir(parents=True)
        self.path.write_text('{"status":"success","released":9}')
        for p in (patch.object(maintenance,'ROOT',self.root),
                  patch.dict(os.environ,{'GITHUB_REPOSITORY':'Brian910cpr/910cpr-class-landers','GITHUB_REF':'refs/heads/main','GITHUB_ACTIONS':'true'},clear=True),
                  patch.object(maintenance,'active',return_value=True),
                  patch.object(maintenance,'validate_admin_key',return_value='synthetic-key')):
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(maintenance.urllib.request,'build_opener')
        self.opener = p.start()
        self.addCleanup(p.stop)
        self.request = self.opener.return_value.open

    def status(self):
        return json.loads(self.path.read_text())

    def fail(self, category):
        with self.assertRaisesRegex(RuntimeError, category):
            maintenance.run()
        status = self.status()
        self.assertEqual(status['status'], 'failed')
        self.assertEqual(status['errorCategory'], category)
        self.assertNotIn('released',status)
        self.assertNotIn('synthetic-key',self.path.read_text())
        self.assertNotIn('sensitive-body',self.path.read_text())
        return status

    def test_http_error(self):
        self.request.side_effect = HTTPError('https://example.invalid',500,'sensitive-body',None,None)
        self.assertEqual(self.fail('http_error')['httpStatus'],500)

    def test_timeout(self):
        self.request.side_effect = URLError(TimeoutError('sensitive-body'))
        self.fail('timeout')

    def test_malformed_response(self):
        self.request.return_value = io.StringIO('sensitive-body')
        self.fail('invalid_input_or_result')

    def test_success(self):
        self.request.return_value = io.StringIO(json.dumps({'schemaVersion':'native-publication-maintenance.v1','batchLimit':32,'released':1,'examined':2,'observedAt':'2026-01-01T00:00:00Z','ignored':'sensitive-body'}))
        self.assertEqual(maintenance.run()['released'],1)
        self.assertEqual(self.status()['status'],'success')
        self.assertNotIn('sensitive-body',self.path.read_text())
        self.request.assert_called_once()

    def test_inactive(self):
        with patch.object(maintenance,'active',return_value=False):
            self.assertIsNone(maintenance.run())
        self.assertEqual(self.status()['status'],'not_attempted')
        self.assertNotIn('released',self.status())
        self.opener.assert_not_called()

    def test_untrusted(self):
        before = self.path.read_bytes()
        with patch.dict(os.environ,{'GITHUB_REF':'refs/heads/preview'}):
            with self.assertRaises(ValueError): maintenance.run()
        self.opener.assert_not_called()
        self.assertEqual(self.path.read_bytes(),before)

if __name__ == '__main__': unittest.main()
