import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from catalog_export import directory_rows, export
from refresh import build_catalog

class CatalogTests(unittest.TestCase):
    def test_large_state_and_atomic_capacity_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            site = Path(directory)
            state_directory = [dict(id=f'fixture-{i}', name=f'Fixture {i}', city='City', state='CA',
                                    address=f'{i} Example Rd', url=f'https://fixture-{i}.org/',
                                    expires_at='2027-01-01T00:00:00Z') for i in range(2001)]
            data = dict(version=2, generated_at='2026-12-01T12:00:00Z', sources=[],
                        events=[], mosques=[], state_directory=state_directory)
            (site/'events.json').write_text(json.dumps(data))
            index = export(site)
            shard = site/index['states'][0]['url']
            saved = shard.read_bytes()
            self.assertEqual(len(json.loads(saved)['mosques']), 2001)
            data['state_directory'][-1]['address'] = 'a' * 2_000_000
            (site/'events.json').write_text(json.dumps(data))
            before = {p:p.read_bytes() for p in site.rglob('*.json')}
            with self.assertRaisesRegex(ValueError, 'capacity'):
                export(site)
            self.assertEqual(before, {p:p.read_bytes() for p in site.rglob('*.json')})


    def test_export_preserves_private_scope_and_hashes_national_shards(self):
        with tempfile.TemporaryDirectory() as folder:
            site=Path(folder)
            cancellation={'key':'a'*64,'verified_at':'2026-12-01T12:00:00Z','expires_at':'2026-12-03T05:00:00Z'}
            rows=[dict(id='nj',source_id='s',organizer='Source',state='NJ',city='Somerset',kind='local',coords=[40.5,-74.5],title='A',start='2026-12-02'),dict(id='ca',source_id='s',organizer='Source',state='CA',city='Los Angeles',kind='local',coords=[34,-118],title='B',start='2026-12-02')]
            (site/'events.json').write_text(json.dumps(dict(version=2,generated_at='2026-12-01T12:00:00Z',sources=[dict(id='s',status='ok',url='https://example.org')],events=rows,cancellations=[cancellation])))
            index=export(site)
            self.assertEqual([r['id'] for r in json.loads((site/'events.json').read_text())['events']],['nj'])
            self.assertEqual(json.loads((site/'events.json').read_text())['cancellations'],[cancellation])
            self.assertEqual(len(index['states']),2)
            for state in index['states']:
                self.assertEqual(hashlib.sha256((site/state['url']).read_bytes()).hexdigest(),state['sha256'])
            self.assertEqual(index['states'][0]['bounds'],[34,-118,34,-118])

    def test_mosque_only_state_without_event_coordinates_has_no_radius_bounds(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        profile = dict(id='directory-one', name='Example Mosque', address='10 Example Lane',
                       city='Example City', state='MI', identity_url='https://example.org/',
                       reviewed_at='2026-11-29T12:00:00Z', expires_at='2026-12-28T12:00:00Z',
                       approval_state='approved', source_ids=[], evidence_revision='private-proof',
                       _directory_profile=True)
        directory = directory_rows([], [profile, {**profile, 'id':'held', '_approval_hold':True},
                                        {**profile, 'id':'old', 'expires_at':'2026-12-01T00:00:00Z'}], now)
        self.assertEqual([m['id'] for m in directory], ['directory-one'])
        self.assertEqual(set(directory[0]), {'id','name','address','city','state','url','expires_at'})
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            (site / 'events.json').write_text(json.dumps(dict(
                version=2, generated_at=now.isoformat(), sources=[], events=[],
                mosques=[], state_directory=directory)))
            index = export(site)
            self.assertIsNone(index['states'][0]['bounds'])
            shard = json.loads((site / index['states'][0]['url']).read_bytes())
            self.assertEqual(shard['mosques'], directory)
            compatible = json.loads((site / 'events.json').read_bytes())
            self.assertNotIn('state_directory', compatible)
            self.assertEqual(compatible['mosques'], [])

    def test_universal_expiry_survives_outage_and_stops_stale_future_events(self):
        source=dict(id='s',name='Source',url='https://example.org',state='NJ',tz='America/New_York')
        event=dict(title='Future',start='2026-12-20',time='1 PM',city='Somerset',venue='Hall')
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        first=build_catalog([source],lambda *_:[event],[],now)
        expiry=first['events'][0]['expires_at']
        def unavailable(*_):raise OSError('blocked')
        retained=build_catalog([source],unavailable,[first],now+timedelta(days=6))
        self.assertEqual(retained['events'][0]['expires_at'],expiry)
        expired=build_catalog([source],unavailable,[retained],now+timedelta(days=7))
        self.assertEqual(expired['events'],[])
