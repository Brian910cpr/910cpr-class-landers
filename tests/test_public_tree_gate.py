import pathlib, subprocess, tempfile, unittest
from scripts.public_tree_gate import inspect

class GateTest(unittest.TestCase):
    def test_real_git(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d)
            def git(*args):
                return subprocess.check_output(['git','-C',d,*args],stderr=subprocess.DEVNULL)
            def put(path):
                p=root/path; p.parent.mkdir(parents=True,exist_ok=True); p.write_text('synthetic')
            def commit():
                git('commit','-qm','fixture')
                return inspect('HEAD',d)
            git('init','-q'); git('config','user.name','Test'); git('config','user.email','test@example.invalid')
            put('docs/data/landerware.ics'); git('add','.'); self.assertTrue(commit()['ok'])
            put('data/runtime/calendar_snapshots/a\n.json'); put('data/audit/calendar_snapshot_export_summary.json'); git('add','.'); first=commit(); self.assertEqual(first['violations'],{'restricted_snapshot':1,'restricted_audit':1})
            put('docs/new.html'); git('add','docs'); self.assertFalse(commit()['ok'])
            put('data/audit/calendar_snapshot_export_report.md'); put('data/audit/live_availability_snapshot_report.md'); git('add','data'); self.assertEqual(commit()['violations']['restricted_audit'],3)
            put('data/audit/live_availability_snapshot_trace.json'); put('data/audit/live_availability_snapshot_trace.md'); git('add','data'); self.assertEqual(commit()['violations']['restricted_audit'],5)
            git('rm','--cached','-r','data'); self.assertTrue(commit()['ok']); self.assertTrue((root/'data/audit/calendar_snapshot_export_summary.json').exists())
            put('DATA/AUDIT/LIVE_AVAILABILITY_SNAPSHOT_PREVIEW.JSON'); git('add','DATA'); self.assertFalse(commit()['ok'])
            self.assertFalse(inspect(first['commit'],d)['ok'])
            with self.assertRaises(subprocess.CalledProcessError): inspect('not-a-ref',d)

if __name__=='__main__': unittest.main()
