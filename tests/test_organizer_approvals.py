import base64
import copy
import hashlib
import csv
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import organizer_approvals as a
import mosque_affiliations as m
import cloud_collect as c

NOW = datetime(2026, 12, 2, 10, 30, tzinfo=timezone.utc)
START = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
def iso(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


class ApprovalTests(unittest.TestCase):
    def place(self, i):
        url = f'https://prayersconnect.com/mosques/{i}-fixture'
        return dict(id='place-'+hashlib.sha256(url.encode()).hexdigest()[:20], url=url, name='Fixture Mosque',
                    address=f'{i} Example Road', city='Edison', state='NJ',
                    reviewed_at=iso(START), expires_at=iso(START + timedelta(days=30)))

    def test_places_replace_expire_deduplicate_and_never_enable_event_discovery(self):
        places = [self.place(i+1) for i in range(2001)]
        incoming = dict(self.snapshot(), version=2, new_organizers=[], verified_places=places)
        saved = a.merge(self.seed, a.intake(self.csv(incoming), self.profiles, NOW), self.profiles, NOW)
        checked = a.state(json.loads(a.encoded(saved)[0]), self.profiles, NOW)
        self.assertEqual(checked['new_organizers'], [])
        directory = [dict(places[0], id='existing')]
        with patch.object(a,'SUSPENDED_DIRECTORY_IDS',{places[1]['id'].replace('place-','directory-')}):
            a.add_places(directory, checked, NOW)
        self.assertEqual(len(directory), 2000)
        self.assertEqual(set(directory[-1]), set(places[0])-{'reviewed_at'})
        for state, moment in ((checked, START + timedelta(days=30)),
                              (a.merge(checked, dict(incoming, verified_places=[]), self.profiles, NOW), NOW)):
            target = []
            a.add_places(target, state, moment)
            self.assertEqual(target, [])

    def test_held_legacy_mosque_cannot_reappear_as_a_place(self):
        from central_mosques import MOSQUES
        from catalog_export import directory_rows
        item = next(m for m in MOSQUES if m['id'] == 'iscj')
        place = dict(self.place(1), **{k:item[k] for k in ('name','address','city')})
        payload = dict(self.snapshot(), version=2, new_organizers=[], verified_places=[place])
        row = next(r for r in payload['approvals'] if r['organizer_id'] == item['id'])
        row['state'] = 'hold'
        saved = a.merge(self.seed, payload, self.profiles, NOW)
        a.apply(saved, self.profiles, NOW)
        directory = directory_rows([item], self.profiles, NOW)
        a.add_places(directory, saved, NOW)
        self.assertEqual(directory, [])

    def test_invalid_private_duplicate_expired_or_unbound_place_rejected(self):
        p = self.place(1)
        for rows in [[p,p], [p,dict(self.place(2),address='1 Example Rd')], [dict(p, evidence='hidden')],
                     [dict(p, url='https://untrusted.invalid/')], [dict(p, expires_at=iso(START))],
                     [dict(p, expires_at=iso(START+timedelta(days=31)))], [dict(p, state='ZZ')]]:
            with self.assertRaises(ValueError):
                a.snapshot(dict(self.snapshot(), version=2, new_organizers=[], verified_places=rows), self.profiles, NOW)

    def setUp(self):
        self.profiles = copy.deepcopy(m.REGISTRY['mosques'] + m.ORGANIZERS)
        self.seed = a.initial(self.profiles)

    def snapshot(self, state='approved'):
        completed = START + timedelta(seconds=10)
        rows = copy.deepcopy(self.seed['approvals'])
        row = next(r for r in rows if r['organizer_id'] == 'nbic')
        row.update(state=state, verified_at=iso(completed), expires_at=iso(completed + timedelta(days=90)), evidence_revision='e' * 64)
        return {'version': 1, 'kind': a.KIND, 'automatic_run': {
            'id': str(int(START.timestamp() * 1000)) + '-123', 'trigger_source': a.TRIGGER,
            'started_at': iso(START), 'completed_at': iso(completed)}, 'approvals': rows}

    def test_incomplete_queue_requires_fresh_native_transfer_before_publication(self):
        batch = self.snapshot()
        floor = batch['automatic_run']['completed_at']
        for minimum in (floor, iso(START)):
            result = self.sync(self.seed, self.csv(batch), floor=minimum)
            self.assertEqual(result['latest_snapshot_at'], floor)
        with self.assertRaises(ValueError):
            self.sync(self.seed, self.csv(batch), floor=iso(NOW))
        with self.assertRaises(ValueError):
            self.sync(self.seed, error=OSError('offline'), floor=floor)
        batch['automatic_run']['trigger_source'] = 'APPS_SCRIPT_OWNER_MANUAL'
        with self.assertRaises(ValueError):
            self.sync(self.seed, self.csv(batch), floor=floor)

    def test_explicit_owner_manual_approval_keeps_manual_provenance(self):
        value = self.snapshot()
        value['automatic_run']['trigger_source'] = 'APPS_SCRIPT_OWNER_MANUAL'
        checked = a.intake(self.csv(value), self.profiles, NOW)
        self.assertEqual(checked['automatic_run']['trigger_source'], 'APPS_SCRIPT_OWNER_MANUAL')
        value['automatic_run']['trigger_source'] = 'UNKNOWN'
        with self.assertRaises(ValueError):
            a.intake(self.csv(value), self.profiles, NOW)

    def csv(self, value):
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(['run_started_at', 'public_event_batch_json'])
        writer.writerow([iso(START), json.dumps(value)])
        return output.getvalue()

    def api(self, saved):
        raw, digest = a.encoded(saved)
        files = {a.STATE_FILE: raw, a.MARKER_FILE: digest + '\n'}
        calls = []
        def call(method, path, payload=None):
            calls.append((method, path))
            if path == '/git/ref/heads/health-status':
                return {'object': {'sha': 'a' * 40}}
            name = path.split('/contents/')[1].split('?')[0]
            self.assertTrue(path.endswith('?ref=' + 'a' * 40))
            return {'encoding': 'base64', 'content': base64.b64encode(files[name].encode()).decode()}
        return call, files, calls

    def sync(self, previous, body=None, error=None, floor=None):
        api, files, calls = self.api(previous)
        writes = []
        def save(client, path, update, message):
            result, generated = update(previous)
            writes.append(generated)
            return result
        def read():
            if error:
                raise error
            return body
        with patch('health_status.publish_files', side_effect=save):
            result = a.sync(api, read, self.profiles, NOW, floor)
        self.assertEqual(set(writes[0]), {a.STATE_FILE, a.MARKER_FILE})
        self.assertNotIn('discovery.json', writes[0])
        return result

    def test_initial_configuration_is_all_null_and_never_automatic_evidence(self):
        self.assertEqual(len(self.seed['approvals']), 25)
        self.assertIsNone(self.seed['latest_snapshot_at'])
        self.assertIsNone(self.seed['transport'])
        for row in self.seed['approvals']:
            self.assertEqual(row['state'], 'unavailable')
            self.assertTrue(all(row[k] is None for k in ('verified_at', 'expires_at', 'evidence_revision')))
        self.assertNotIn('automatic_run', self.seed)

    def test_full_snapshot_advances_only_verified_dated_fields(self):
        observed = a.intake(self.csv(self.snapshot()), self.profiles, NOW)
        saved = a.merge(self.seed, observed, self.profiles, NOW)
        originals = copy.deepcopy(self.profiles)
        a.apply(saved, self.profiles, NOW)
        for old, current in zip(originals, self.profiles):
            for key in old:
                if old['id'] != 'nbic' or key not in {'reviewed_at', 'expires_at'}:
                    self.assertEqual(current[key], old[key])
        self.assertEqual(next(p for p in self.profiles if p['id'] == 'nbic')['reviewed_at'], iso(START + timedelta(seconds=10)))

    def test_unknown_pending_missing_duplicate_or_extra_fields_cannot_grant(self):
        for alter in [lambda v: v['approvals'].pop(), lambda v: v['approvals'].append(v['approvals'][0]),
                      lambda v: v['approvals'][0].update(organizer_id='alfalah-bridgewater'),
                      lambda v: v['approvals'][0].update(organizer_id='new-organizer'),
                      lambda v: v['approvals'][0].update(official_host='unreviewed.example.org'),
                      lambda v: v.update(private_reason='must not be accepted')]:
            value = self.snapshot(); alter(value)
            with self.assertRaises(ValueError):
                a.snapshot(value, self.profiles, NOW)

    def test_dates_identity_trigger_and_ninety_day_limit_are_strict(self):
        for change in [lambda v: v['automatic_run'].update(trigger_source='TRIGGER_EVENT_SOURCE_TEST'),
                       lambda v: v['automatic_run'].update(id='1-1'),
                       lambda v: v['automatic_run'].update(completed_at=iso(START - timedelta(seconds=1))),
                       lambda v: v['automatic_run'].update(completed_at=iso(NOW + timedelta(seconds=1))),
                       lambda v: v['automatic_run'].update(completed_at=iso(START + timedelta(minutes=6))),
                       lambda v: next(r for r in v['approvals'] if r['organizer_id'] == 'nbic').update(expires_at='2027-12-02T00:00:00.000Z'),
                       lambda v: next(r for r in v['approvals'] if r['organizer_id'] == 'nbic').update(evidence_revision=None)]:
            value = self.snapshot(); change(value)
            with self.assertRaises(ValueError):
                a.snapshot(value, self.profiles, NOW)
        with self.assertRaises(ValueError):
            a.intake(self.csv(self.snapshot()).replace(iso(START) + ',', iso(START - timedelta(seconds=1)) + ',', 1), self.profiles, NOW)

    def test_unavailable_cannot_renew_and_hold_remains_through_later_approval(self):
        approved = a.merge(self.seed, self.snapshot(), self.profiles, NOW)
        unavailable = self.snapshot('unavailable')
        row = next(r for r in unavailable['approvals'] if r['organizer_id'] == 'nbic')
        row['verified_at'] = iso(START + timedelta(seconds=11))
        unavailable['automatic_run']['completed_at'] = iso(START + timedelta(seconds=11))
        self.assertEqual(a.merge(approved, unavailable, self.profiles, NOW)['approvals'], approved['approvals'])
        held = a.merge(approved, self.snapshot('hold'), self.profiles, NOW)
        self.assertEqual(a.merge(held, self.snapshot(), self.profiles, NOW)['approvals'], held['approvals'])
        a.apply(held, self.profiles, NOW)
        nbic = next(p for p in self.profiles if p['id'] == 'nbic')
        self.assertEqual(nbic['approval_state'], 'approved')
        self.assertFalse(m.approved(nbic, NOW))

    def test_transport_failure_keeps_holds_and_dates_and_does_not_claim_review(self):
        held = a.merge(self.seed, self.snapshot('hold'), self.profiles, NOW)
        for error, body in [(OSError('private error omitted'), None), (None, '{}'), (None, self.csv({'kind': 'unknown'}))]:
            kept = self.sync(held, body, error)
            self.assertEqual(kept['approvals'], held['approvals'])
            self.assertEqual(kept['latest_snapshot_at'], held['latest_snapshot_at'])
            self.assertEqual(kept['transport']['outcome'], 'unavailable')

    def test_studio_automated_flag_never_grants_or_changes_a_prior_native_hold(self):
        legacy = self.snapshot()
        legacy['automatic_run']['trigger_source'] = 'TRIGGER_EVENT_SOURCE_AUTOMATED'
        with self.assertRaisesRegex(ValueError, 'approval attestation'):
            a.intake(self.csv(legacy), self.profiles, NOW)
        for previous in (self.seed, a.merge(self.seed, self.snapshot('hold'), self.profiles, NOW)):
            unchanged = self.sync(previous, self.csv(legacy))
            self.assertEqual(unchanged['approvals'], previous['approvals'])
            self.assertEqual(unchanged['latest_snapshot_at'], previous['latest_snapshot_at'])
            self.assertEqual(unchanged['transport']['outcome'], 'unavailable')

    def test_transport_reuses_native_timestamp_without_renewal_for_at_most_48_hours(self):
        native = self.snapshot()
        completed = a.instant(native['automatic_run']['completed_at'])
        relayed = a.intake(self.csv(native), self.profiles, completed + timedelta(hours=48))
        self.assertEqual(relayed, native)
        with self.assertRaisesRegex(ValueError, 'stale'):
            a.intake(self.csv(native), self.profiles, completed + timedelta(hours=48, milliseconds=1))

    def test_legacy_event_row_never_approves_and_valid_snapshot_sync_is_atomic(self):
        legacy = self.csv({'version': 2, 'events': [], 'candidates': [], 'gaps': []})
        saved = self.sync(self.seed, legacy)
        self.assertEqual(saved['approvals'], self.seed['approvals'])
        self.assertIsNone(saved['latest_snapshot_at'])
        self.assertEqual(saved['transport']['outcome'], 'awaiting-first-snapshot')
        saved = self.sync(self.seed, self.csv(self.snapshot()))
        self.assertEqual(saved['transport']['outcome'], 'available')
        self.assertEqual(saved['latest_snapshot_at'], self.snapshot()['automatic_run']['completed_at'])

    def test_missing_corrupt_or_unbound_durable_state_never_bootstraps(self):
        for change in [lambda files: files.pop(a.STATE_FILE), lambda files: files.pop(a.MARKER_FILE),
                       lambda files: files.update({a.MARKER_FILE: '0' * 64 + '\n'}),
                       lambda files: files.update({a.STATE_FILE: '{}'})]:
            api, files, calls = self.api(self.seed); change(files)
            with self.assertRaises((ValueError, KeyError)):
                a.load(api, self.profiles, NOW)
            self.assertTrue(all(method == 'GET' for method, path in calls))

    def test_holds_keep_required_roles_and_export_only_minimal_identity_metadata(self):
        held = a.merge(self.seed, self.snapshot('hold'), self.profiles, NOW)
        a.apply(held, self.profiles, NOW)
        mosques = [p for p in self.profiles if p['id'] in {x['id'] for x in m.REGISTRY['mosques']}]
        organizers = [p for p in self.profiles if p not in mosques]
        with patch.object(m, 'REGISTRY', {'mosques': mosques}), patch.object(m, 'ORGANIZERS', organizers):
            self.assertEqual(m.source_state('nbic', NOW), 'expired_or_invalid')
            self.assertEqual(m.publication_sources([{'id': 'nbic'}], NOW), [{'id': 'nbic'}])
            self.assertEqual(c.identity_roles(NOW)['required'], 25)
            catalog = m.apply({'events': [{'source_id': 'nbic'}, {'source_id': 'iscj'}]}, NOW)
            self.assertEqual(catalog['events'], [{'source_id': 'iscj', 'organizer_id': 'iscj'}])
            self.assertEqual(set(catalog['organizer_holds'][0]), {'organizer_id', 'source_ids', 'official_host'})
            self.assertEqual(catalog['organizer_holds'][0]['organizer_id'], 'nbic')

    def test_sync_precedes_publication_and_reuses_only_existing_schedule_and_permissions(self):
        workflow = (Path(__file__).parents[1] / '.github/workflows/pages.yml').read_text()
        discovery = workflow.split('  discover:', 1)[1].split('  due:', 1)[0]
        publisher = workflow.split('\n  publish:', 1)[1].split('\n  receipt:', 1)[0]
        self.assertLess(discovery.index('python3 organizer_approvals.py'), discovery.index('python3 cloud_collect.py'))
        self.assertNotIn('organizer_approvals.py --load-only', discovery)
        self.assertIn("needs.discover.result == 'success'", publisher)
        self.assertNotIn('contents: write', publisher)
        self.assertEqual(workflow.count('cron:'), 8)


if __name__ == '__main__':
    unittest.main()
