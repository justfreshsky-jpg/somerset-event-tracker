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
