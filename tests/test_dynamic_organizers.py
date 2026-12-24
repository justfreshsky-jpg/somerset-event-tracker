import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_collect
import cloud_discovery
import dynamic_organizers as n
import mosque_affiliations as m
import organizer_approvals as a

NOW = datetime(2026, 12, 3, 10, 10, tzinfo=timezone.utc)
START = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)


def iso(value):
    return value.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def profile():
    return dict(id='directory-' + 'a' * 20, official_host='example.org', name='Example Mosque',
                address='123 Main Street, Philadelphia, PA 19104', city='Philadelphia', state='PA',
                coords=[39.95, -75.16], tz='America/New_York',
                source_urls=['https://example.org/', 'https://example.org/events'],
                reviewed_at=iso(START), expires_at=iso(START + timedelta(days=90)), evidence_revision='b' * 64)


class DynamicOrganizerTests(unittest.TestCase):
    def setUp(self):
        self.reviewed = copy.deepcopy(m.REGISTRY['mosques'] + m.ORGANIZERS)
        self.seed = a.initial(self.reviewed)

    def snapshot(self, new=None):
        return dict(version=2, kind=a.KIND, automatic_run=dict(id=str(int(START.timestamp()*1000))+'-123',
                    trigger_source=a.TRIGGER, started_at=iso(START), completed_at=iso(START + timedelta(seconds=30))),
                    approvals=copy.deepcopy(self.seed['approvals']), new_organizers=[profile()] if new is None else new)

    def test_regional_us_timezones_survive_approval_intake(self):
        from zoneinfo import ZoneInfo
        for tz in ['America/Detroit', 'America/Boise', 'America/Indiana/Indianapolis', 'America/Kentucky/Louisville']:
            value = dict(profile(), tz=tz)
            self.assertEqual(n.validate([value], [], START)[0]['tz'], ZoneInfo(tz).key)
        with self.assertRaises(ValueError):
            n.validate([dict(profile(), tz='America/Tijuana')], [], START)

    def test_shared_host_does_not_approve_other_tenants(self):
        value=profile(); value.update(official_host='us.mohid.co',source_urls=['https://us.mohid.co/ny/syracuse/example'])
        registered=n.profiles([value])[0]
        item={'source_id':'daily-discovery','source_url':value['source_urls'][0]}
        with patch.object(m,'REGISTRY',{'mosques':[registered]}):
            self.assertEqual(m.evidence(item,NOW),value['id'])
            self.assertEqual(cloud_discovery.reviewed_identity(item,NOW)['id'],value['id'])
            for field in ['source_url','identity_url','evidence_url','url']:
                other=dict(item,**{field:'https://us.mohid.co/ny/syracuse/other/events'})
                self.assertIsNone(m.evidence(other,NOW))
                self.assertIsNone(cloud_discovery.reviewed_identity(other,NOW))

    @patch('source_policy.SOCIAL_READS', True)  # Historical grant compatibility.
    def test_account_grant_is_exact_from_snapshot_to_local_projection(self):
        site = 'https://www.facebook.com/'
        first, second = site+'FirstMosque', site+'SecondMosque'
        one = dict(profile(), official_host='facebook.com', source_urls=[first],
                   state='NJ', city='Somerset', address='123 Main Street, Somerset, NJ 08873')
        other = dict(one, id='directory-'+'e'*20, source_urls=[second], name='Other Mosque')
        saved = a.merge(self.seed, a.snapshot(self.snapshot([one, other]), self.reviewed, NOW), self.reviewed, NOW)
        with patch.object(m, 'REGISTRY', copy.deepcopy(m.REGISTRY)):
            a.install_new_profiles(saved, NOW)
            self.assertTrue({first, second} <= set(cloud_collect.seeds(NOW)))
            post = first+'/posts/abc'
            item = dict(source_id='daily-discovery', source_url=first, identity_url=first, kind='local',
                        url=post, evidence_url=post, title='Confirmed event')
            self.assertEqual(m.evidence(item, NOW), one['id'])
            for swap in [dict(identity_url=second), dict(source_url=second), dict(url=second),
                         dict(evidence_url=second), dict(url=first, evidence_url=first),
                         dict(organizer_id=other['id']), dict(url=second+'/posts/abc', evidence_url=second+'/posts/abc')]:
                self.assertIsNone(m.evidence(dict(item, **swap), NOW))
            catalog = m.apply({'events': [item]}, NOW)
            self.assertEqual(catalog['events'][0]['organizer_id'], one['id'])
            self.assertEqual({r['official_account'] for r in catalog['community_organizers']}, {first, second})
            held = a.merge(saved, self.snapshot([other]), self.reviewed, NOW)
            a.install_new_profiles(held, NOW)
            self.assertNotIn(first, cloud_collect.seeds(NOW))
            self.assertIn(second, cloud_collect.seeds(NOW))
            self.assertFalse(m.apply({'events': [item]}, NOW)['events'])
        for url in [first, first.lower().replace('www.', ''), site, first+'/posts/12', site+'groups',
                    'https://login.facebook.com/FirstMosque', 'https://facebook.com.invalid/other']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                n.validate([one, dict(other, source_urls=[url])], [], NOW)
        with self.assertRaises(ValueError):
            n.validate([dict(one, source_urls=[first, second])], [], NOW)

    def test_native_private_snapshot_installs_new_identity_without_changing_baseline25(self):
        incoming = a.snapshot(self.snapshot(), self.reviewed, NOW)
        saved = a.merge(self.seed, incoming, self.reviewed, NOW)
        self.assertEqual(saved['version'], 2)
        self.assertEqual(len(saved['approvals']), 25)
        with patch.object(m, 'REGISTRY', copy.deepcopy(m.REGISTRY)):
            a.install_new_profiles(saved, NOW)
            found = next(p for p in m.REGISTRY['mosques'] if p['id'] == profile()['id'])
            self.assertTrue(m.approved(found, NOW))
            self.assertEqual(m.evidence({'source_id': 'daily-discovery', 'source_url': 'https://example.org/events'}, NOW), found['id'])
            self.assertIn('https://example.org/events', cloud_collect.seeds(NOW))
            self.assertEqual(cloud_collect.identity_roles(NOW)['required'], 26)
            self.assertEqual(len(a.known(a.profiles())), 25)

    def test_omission_is_a_sticky_hold_and_legacy_or_unavailable_cannot_renew(self):
        saved = a.merge(self.seed, self.snapshot(), self.reviewed, NOW)
        held = a.merge(saved, self.snapshot([]), self.reviewed, NOW)
        restored = a.merge(held, self.snapshot(), self.reviewed, NOW)
        self.assertEqual(restored['new_organizer_holds'], [profile()['id']])
        legacy = self.snapshot(); legacy.pop('new_organizers'); legacy['version'] = 1
        self.assertEqual(a.merge(held, legacy, self.reviewed, NOW)['new_organizers'], held['new_organizers'])
        with patch.object(m, 'REGISTRY', copy.deepcopy(m.REGISTRY)):
            a.install_new_profiles(restored, NOW)
            found = next(p for p in m.REGISTRY['mosques'] if p['id'] == profile()['id'])
            self.assertFalse(m.approved(found, NOW))
            self.assertNotIn('https://example.org/events', cloud_collect.seeds(NOW))
            self.assertEqual(cloud_collect.identity_roles(NOW)['required'], 26)

    def test_reviewed_replacements_stay_blocked_and_require_both_controls(self):
        for key in ('directory-a8dea9bdc9827a8fb2b9', 'directory-e6c1cfae342cfd0d1d46'):
            with self.subTest(key=key), patch.object(m, 'REGISTRY', copy.deepcopy(m.REGISTRY)):
                saved = a.merge(self.seed, self.snapshot([dict(profile(), id=key)]), self.reviewed, NOW)
                held = a.merge(saved, self.snapshot([]), self.reviewed, NOW)
                for snapshot, required in [(saved, 26), (held, 25)]:
                    a.install_new_profiles(snapshot, NOW, collecting=True)
                    found = next(p for p in m.REGISTRY['mosques'] if p['id'] == key)
                    self.assertFalse(m.approved(found, NOW))
                    self.assertEqual(cloud_collect.identity_roles(NOW)['required'], required)
                    self.assertNotIn('https://example.org/events', cloud_collect.seeds(NOW))

    def test_scope_change_requires_independent_hold_and_keeps_the_record(self):
        saved = a.merge(self.seed, self.snapshot(), self.reviewed, NOW)
        held = a.merge(saved, self.snapshot([]), self.reviewed, NOW)
        with patch.object(m, 'REGISTRY', copy.deepcopy(m.REGISTRY)), \
             patch.object(a, 'SUSPENDED_DIRECTORY_IDS', {profile()['id']}):
            for snapshot, required in [(saved,26), (held,25)]:
                a.install_new_profiles(snapshot, NOW, collecting=True)
                found = next(p for p in m.REGISTRY['mosques'] if p['id'] == profile()['id'])
                self.assertFalse(m.approved(found, NOW))
                self.assertNotIn('https://example.org/events', cloud_collect.seeds(NOW))
                self.assertEqual(cloud_collect.identity_roles(NOW)['required'], required)
                self.assertTrue(any(h['organizer_id'] == found['id']
                                    for h in m.apply({'events': []}, NOW)['organizer_holds']))
        self.assertEqual(saved['new_organizer_holds'], [])
        self.assertEqual(held['new_organizer_holds'], [profile()['id']])

    def test_identity_changes_conflicts_private_fields_and_capacity_fail_closed(self):
        for change in [dict(official_host='nbic.org', source_urls=['https://nbic.org/']),
                       dict(official_host='facebook.com', source_urls=['https://facebook.com/']),
                       dict(source_urls=['https://other.org/events']), dict(coords=[0, 0]),
                       dict(private_reason='not public'), dict(expires_at='2027-12-03T00:00:00Z'),
                       dict(id='new-name'), dict(tz='Europe/London')]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                n.validate([{**profile(), **change}], self.reviewed, NOW)
        saved = a.merge(self.seed, self.snapshot(), self.reviewed, NOW)
        changed = self.snapshot(); changed['new_organizers'][0]['address'] = '456 Main Street'
        with self.assertRaisesRegex(ValueError, 'identity changed'):
            a.merge(saved, changed, self.reviewed, NOW)
        with self.assertRaises(ValueError):
            n.validate([profile()] * 11, self.reviewed, NOW)
        with self.assertRaises(ValueError):
            n.validate([profile(), dict(profile(), id='directory-'+'c'*20)], self.reviewed, NOW)

    def test_new_expiry_is_preserved_and_holds_export_no_review_reason(self):
        saved = a.merge(self.seed, self.snapshot(), self.reviewed, NOW)
        future = START + timedelta(days=91)
        with patch.object(m, 'REGISTRY', copy.deepcopy(m.REGISTRY)):
            a.install_new_profiles(saved, future)
            found = next(p for p in m.REGISTRY['mosques'] if p['id'] == profile()['id'])
            self.assertFalse(m.approved(found, future))
            result = m.apply({'events': []}, future)
            held = next(p for p in result['organizer_holds'] if p['organizer_id'] == found['id'])
            self.assertEqual(set(held), {'organizer_id', 'source_ids', 'official_host'})

    def test_new_official_event_gets_verified_coords_and_separate_state_catalog(self):
        p = n.profiles([profile()])[0]
        data = {'@type': 'Event', 'name': 'Family Gathering', 'url': 'https://example.org/family',
                'startDate': '2026-12-10T19:00:00-05:00', 'endDate': '2026-12-10T20:00:00-05:00',
                'eventStatus': 'https://schema.org/EventScheduled', 'location': {'@type': 'Place',
                'name': 'Example Mosque', 'address': {'streetAddress': '123 Main Street',
                'addressLocality': 'Philadelphia', 'addressRegion': 'PA', 'addressCountry': 'US'}}}
        body = '<script type="application/ld+json">' + json.dumps(data) + '</script>'
        fetch = lambda url: body if url.endswith('/family') else '<main>Example Mosque 123 Main Street Philadelphia PA</main>'
        with patch.object(m, 'REGISTRY', {'mosques': [p]}), patch.object(m, 'ORGANIZERS', []):
            candidate = cloud_discovery.structured_candidates({'source_url': 'https://example.org/', 'url': data['url']}, fetch, NOW)[0]
            self.assertEqual(candidate['venue'], '123 Main Street')
            event = cloud_discovery.verify(candidate, NOW, fetch)[0]
            self.assertEqual(event['coords'], p['coords'])
            catalog = m.apply({'events': [dict(event, source_id='daily-discovery')]}, NOW)
            self.assertEqual(catalog['events'][0]['organizer_id'], p['id'])
            import catalog_export
            with TemporaryDirectory() as folder:
                site = Path(folder)
                (site/'events.json').write_text(json.dumps(dict(version=2, generated_at=iso(NOW), events=catalog['events'], sources=[{'id':'daily-discovery', 'status':'ok'}])))
                index = catalog_export.export(site)
                self.assertEqual(index['states'][0]['state'], 'PA')
                self.assertEqual(json.loads((site/'events.json').read_text())['events'], [])
        moved = copy.deepcopy(data); moved['location']['address']['streetAddress'] = '987 Other Street'
        # No invented coordinates for a different event venue.
        moved_body = '<script type="application/ld+json">' + json.dumps(moved) + '</script>'
        self.assertIsNone(cloud_discovery.official_coordinates(moved_body, candidate, p))
        moved['location']['geo'] = {'latitude': 39.96, 'longitude': -75.17}
        moved_body = '<script type="application/ld+json">' + json.dumps(moved) + '</script>'
        self.assertEqual(cloud_discovery.official_coordinates(moved_body, candidate, p), [39.96, -75.17])

    def test_roster_accepts_only_aliases_of_approved_identities(self):
        entries = [{'id':'mcgp-events'}, {'id':'mcnj-website'}, {'id':'alwali-events'}, {'id':'unknown'}]
        self.assertEqual(m.approved_roster(entries, NOW), entries[:3])

    def test_nui_projection_keeps_local_identity_holds_but_excludes_nonlocal_holds(self):
        local = dict(profile(), id='directory-'+'d'*20, official_host='local.example.org', city='Edison', state='NJ',
                     address='123 Main Street, Edison, NJ', source_urls=['https://local.example.org/'])
        national = profile()
        profiles = n.profiles([local, national])
        for p in profiles:
            p['_approval_hold'] = True
        with patch.object(m, 'REGISTRY', {'mosques': profiles}), patch.object(m, 'ORGANIZERS', []):
            catalog = m.apply({'version':2, 'generated_at':iso(NOW), 'events':[], 'sources':[]}, NOW)
            self.assertEqual(catalog['community_organizers'], [{'id':local['id'], 'official_host':local['official_host'], 'source_ids':[]}])
            self.assertEqual(len(catalog['organizer_holds']), 2)
            import catalog_export
            with TemporaryDirectory() as folder:
                site = Path(folder)
                (site/'events.json').write_text(json.dumps(catalog))
                catalog_export.export(site)
                public = json.loads((site/'events.json').read_text())
                self.assertEqual([h['organizer_id'] for h in public['organizer_holds']], [local['id']])


class ReviewedMoves(unittest.TestCase):
    def test_exact_move_requires_both_hosts_current_identity_and_no_collision(self):
        root = 'https://www.new.example.org/'
        grant = dict(profile(), official_host='old.example.org', source_urls=['https://old.example.org/'])
        body = '<html>Example Mosque 123 Main Street Philadelphia PA 19104 upcoming events</html>'
        for case in ('ok','expired','hold','no-redirect','different','blocked','conflict','name','collision','unreviewed'):
            with self.subTest(case=case):
                item = n.profiles([grant])[0]
                key = (item['id'],item['official_host'])
                item['_approval_hold'] = case=='hold'
                if case=='expired':
                    item['expires_at'] = NOW.isoformat()
                original = copy.deepcopy(item)
                moved = cloud_discovery.OrganizerRedirect(root+'robots.txt' if case!='different' else root+'other')
                fixed = [{'official_host':'new.example.org'}] if case=='collision' else []
                page = body.replace('123','321') if case=='conflict' else body.replace('Example','Other') if case=='name' else body
                with patch.object(n,'REVIEWED_MOVES',{} if case=='unreviewed' else {key:root}), \
                     patch.object(cloud_discovery,'read',side_effect=None if case=='no-redirect' else moved), \
                     patch.object(cloud_discovery,'read_page',return_value=page,side_effect=ValueError() if case=='blocked' else None) as read:
                    n.apply_reviewed_moves([item],fixed,NOW)
                if case=='ok':
                    self.assertEqual(item,dict(original, source_urls=[root],identity_url=root,official_host='new.example.org'))
                    read.assert_called_once_with(root)
                else:
                    self.assertEqual(item,original)
                    if case in ('expired','hold','collision','unreviewed'):
                        read.assert_not_called()
                self.assertEqual(grant['source_urls'],['https://old.example.org/'])

    def test_collection_does_not_change_grant_or_read_outside_worker(self):
        item = n.profiles([profile()])[0]
        item['source_urls'] = [item['identity_url']]
        root = 'https://reviewed.example.net/'
        with patch.object(n, 'REVIEWED_MOVES', {(item['id'], item['official_host']): root}), \
             patch.object(cloud_discovery, 'read_page') as read, \
             patch.dict(m.REGISTRY, mosques=[item]):
            n.apply_reviewed_moves([item], [], NOW, collecting=True)
            read.assert_not_called()
            self.assertIn(root, cloud_collect.seeds(NOW))
            self.assertEqual(item['official_host'], 'example.org')
            self.assertEqual(item['identity_url'], 'https://example.org/')


if __name__ == '__main__':
    unittest.main()
