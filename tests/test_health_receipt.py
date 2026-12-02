import json
import tempfile
import unittest
from pathlib import Path
from health_receipt import FILES, receipt

class HealthReceiptTests(unittest.TestCase):
    def test_exact_bytes_and_partial_coverage_without_event_text(self):
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            for name in FILES: (site / name).write_text('sample')
            (site / 'events.json').write_text(json.dumps({'generated_at':'2026-11-30T03:00:00Z', 'events':[{'title':'must not leak'}], 'sources':[{'status':'ok','last_success':'2026-11-30T03:00:00Z'}, {'status':'ok','last_success':'2026-11-29T03:00:00Z'}, {'id':'daily-discovery','status':'ok','last_success':None,'snapshot_at':'2026-11-30T03:00:00Z'}]}))
            env=dict(GITHUB_RUN_ID='123',GITHUB_RUN_ATTEMPT='1',GITHUB_EVENT_NAME='schedule',GITHUB_SHA='a'*40)
            first=receipt(site,env)
            self.assertEqual(first['coverage'],{'required':3,'successful':2})
            self.assertNotIn('must not leak',json.dumps(first))
            (site/'index.html').write_text('changed')
            self.assertNotEqual(first['files']['index.html'],receipt(site,env)['files']['index.html'])

    def test_equivalent_fallback_satisfies_role_but_not_distinct_programs(self):
        from health_receipt import effective_coverage
        stamp='2026-12-01T12:00:00Z'
        sources=[dict(id='primary',coverage_group='friday',role='jummah',status='error',last_success=None),dict(id='backup',coverage_group='friday',role='jummah',status='ok',last_success=stamp),dict(id='classes',status='error',last_success=None)]
        self.assertEqual(effective_coverage(sources,stamp),{'required':2,'successful':1})

    def test_manifest_rejects_traversal_and_private_asset_paths(self):
        from health_receipt import valid_files
        files={name:'a'*64 for name in FILES}
        self.assertTrue(valid_files(dict(files,**{'catalog-index.json':'a'*64,'catalog/us-NJ.json':'a'*64})))
        self.assertFalse(valid_files(dict(files,**{'../private.json':'a'*64})))
