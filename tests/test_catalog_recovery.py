"""Synthetic release pairs only. No network or real records."""
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import catalog_recovery as recovery
import catalog_export
import cloud_discovery as cloud
import health_receipt
import refresh
from test_discovery import EVENT, NOW, VERIFIED, d, rows


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.before = refresh.build_catalog([d.SOURCE], lambda *_: rows(), [], NOW)
        self.later = NOW + timedelta(hours=1)
        self.report = {'checked_at': self.later.isoformat()}

    def scan(self, events=(), resolved=(), before=None):
        with patch.object(cloud, 'REPORT', self.report), patch.object(cloud, 'RESOLVED_URLS', set(resolved)):
            return refresh.build_catalog([d.SOURCE], lambda *_: list(events),
                                         [before or self.before], self.later)

    def snapshot(self):
        state = dict(EVENT, state='VA', city='Richmond', coords=[37.5,-77.4])
        catalog = refresh.build_catalog([d.SOURCE], lambda *_: rows([state]), [], NOW)
        env = dict(GITHUB_RUN_ID='1', GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME='schedule', GITHUB_SHA='a'*40)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name in health_receipt.FILES:
                (root / name).write_text('')
            (root / 'events.json').write_text(json.dumps(catalog))
            catalog_export.export(root)
            receipt = health_receipt.receipt(root, env)
            files = {name: (root / name).read_bytes() for name in receipt['files']}
            files['health.json'] = json.dumps(receipt).encode()
            return files, hashlib.sha256(files['health.json']).hexdigest()

    def test_state_only_announcement_survives_missing_lead_and_repeated_outage(self):
        files, digest = self.snapshot()
        self.assertFalse(json.loads(files['events.json'])['events'])
        prior = recovery.assemble(files.__getitem__, digest)
        refresh.validate_live_catalog(prior)
        kept = self.scan(before=prior)
        self.assertEqual(kept['sources'][0]['status'], 'partial')
        self.assertEqual(kept['events'][0]['checked'], VERIFIED)
        self.assertEqual(self.report['retained_after_outage'], 1)
        self.assertEqual(kept['events'][0]['url'], EVENT['url'])
        def outage(*args):
            raise TimeoutError()
        later = refresh.build_catalog([d.SOURCE], outage, [kept], self.later + timedelta(hours=1))
        self.assertEqual(kept['events'], later['events'])

    def test_cloud_tracks_empty_separately_from_blocked_and_missing(self):
        import discovery_state
        lead = dict(source_url=EVENT['source_url'], url=EVENT['evidence_url'])
        with patch.object(cloud, 'reviewed_identity', return_value={'id':'fixture'}):
            for body in ('', '<title>Access Denied</title>'):
                with self.assertRaises(OSError):
                    cloud.structured_candidates(lead, fetch=lambda _:body)
        with patch.object(cloud, 'reviewed_identity', return_value=True), \
             patch.object(cloud, 'native_intake', return_value=([(lead, self.later)], self.later, {})), \
             patch.object(discovery_state, 'load', return_value=[]), patch.object(discovery_state, 'save'), \
             patch.object(cloud, 'structured_candidates', side_effect=[TimeoutError(), []]), \
             patch.object(cloud, 'RESOLVED_URLS', set()), patch.object(cloud, 'UNAVAILABLE_URLS', set()), \
             patch.object(cloud, 'REPORT', {}):
            for expected in (1, 0):
                result = refresh.build_catalog([d.SOURCE], lambda _, now: cloud.load(now),
                                               [self.before], self.later)
                self.assertEqual(len(result['events']), expected)
                self.assertEqual(result['sources'][0]['status'], 'partial' if expected else 'ok')

    def test_incomplete_or_mixed_release_cannot_be_baseline(self):
        files, digest = self.snapshot()
        for name in files:
            if name in {'health.json','catalog-index.json','events.json','catalog/us-VA.json'}:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    recovery.assemble(dict(files, **{name: files[name]+b' '}).__getitem__, digest)
        del files['catalog/us-VA.json']
        with self.assertRaises(KeyError):
            recovery.assemble(files.__getitem__, digest)
        with self.assertRaises(ValueError):
            recovery.repair_rows(self.before, b'wrong archive')

    def test_resolution_and_new_evidence_win_even_if_source_also_failed(self):
        with patch.object(cloud,'UNAVAILABLE_URLS',{EVENT['evidence_url']}):
            # Empty, withdrawn, or conflicting evidence is a decision.
            self.assertEqual(self.scan(resolved=[EVENT['evidence_url']])['events'], [])
            new = rows([dict(EVENT, verified_at=NOW.isoformat(), time='8:30 PM')])
            self.assertEqual([e['time'] for e in self.scan(new)['events']], ['8:30 PM'])
            self.assertEqual(self.scan(new)['events'][0]['checked'], NOW.isoformat())

    def test_retention_does_not_override_cancellation_or_expiry(self):
        with patch.object(cloud,'CANCELLED_EVENTS',[EVENT]), patch.object(cloud,'reviewed_identity',return_value=True):
            self.assertEqual(self.scan()['events'], [])
        self.later += timedelta(days=8)
        self.report['checked_at'] = self.later.isoformat()
        self.assertEqual(self.scan()['events'], [])
