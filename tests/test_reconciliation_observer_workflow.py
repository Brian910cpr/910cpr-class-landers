"""Exercise the actual workflow script with synthetic reports and a stub Actions core."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/verify-canonical-participants.yml'
MARKER = '- name: Evaluate reconciliation health and write aggregate observation'
KEYS = {'observed_at', 'healthy', 'report_available', 'gap_count', 'stale_source_checks',
        'record_integrity_gaps', 'canonical_external_sessions', 'non_session_count'}
SENTINEL = 'SYNTHETIC_DETAIL_DO_NOT_EXPORT'


@unittest.skipUnless(shutil.which('node'), 'Node is required to exercise the Actions script')
class ReconciliationObserverWorkflowTest(unittest.TestCase):
    def test_actual_script(self):
        workflow = WORKFLOW.read_text()
        block = workflow.split(MARKER, 1)[1].split('script: |\n', 1)[1]
        script = textwrap.dedent(block.split('      - uses:', 1)[0])
        upload = block.split('      - uses:', 1)[1]
        self.assertIn('path: ${{ runner.temp }}/reconciliation-health-aggregate.json', upload)
        base = dict(healthy=True, gaps=[], non_session_sources=[SENTINEL],
                    canonical_external_sessions=2, stale_source_checks=0, record_integrity_gaps=0)
        cases = [
            ('healthy', base, 'success', True, True),
            ('audit failure', base, 'failure', True, False),
            ('unhealthy flag', {**base, 'healthy': False}, 'success', True, False),
            ('real gap', {**base, 'healthy': False, 'gaps': [SENTINEL], 'stale_source_checks': 1}, 'failure', True, False),
            ('contradictory empty', {**base, 'record_integrity_gaps': 1}, 'success', False, False),
            ('contradictory nonempty', {**base, 'gaps': [SENTINEL]}, 'success', False, False),
            ('invalid count', {**base, 'record_integrity_gaps': -1}, 'success', False, False),
            ('string count', {**base, 'stale_source_checks': '0'}, 'success', False, False),
            ('missing report', None, 'success', False, False),
            ('invalid json', '{broken', 'success', False, False),
            ('error envelope', {'error': SENTINEL}, 'success', False, False),
        ]
        wrapper = '''const core = {summary: {addHeading(s) {console.log(s); return this;},
          addRaw(s) {console.log(s); return this;}, async write() {}},
          setFailed(s) {console.log(s); process.exitCode = 1;}};
          (async () => {\n''' + script + '\n})().catch(e => { console.error(e); process.exitCode = 2; });'
        for name, report, outcome, valid, healthy in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                if report is not None:
                    (root / 'reconciliation-health.json').write_text(report if isinstance(report, str) else json.dumps(report))
                result = subprocess.run(['node', '-e', wrapper], env={**os.environ, 'RUNNER_TEMP': folder,
                                        'AUDIT_OUTCOME': outcome}, capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0 if healthy else 1, result.stderr)
                aggregate = (root / 'reconciliation-health-aggregate.json').read_text()
                output = json.loads(aggregate)
                self.assertEqual(set(output), KEYS)
                self.assertEqual(output['report_available'], valid)
                self.assertEqual(output['healthy'], healthy)
                self.assertEqual(output['gap_count'], len(report['gaps']) if valid else None)
                self.assertNotIn(SENTINEL, aggregate + result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
