from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import cloud_collect
import cloud_discovery
import mosque_affiliations as policy
from health_receipt import effective_coverage
from public_sources import SOURCES
from refresh import build_catalog

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)
LATER = datetime(2027, 3, 1, tzinfo=timezone.utc)


class EligibilityTests(unittest.TestCase):
    def test_held_sources_are_not_read_or_counted_and_isna_stays_required(self):
        held = {'icob', 'carteret-islamic', 'monroe-islamic', 'icsr', 'alfalah-bridgewater',
                'iqra-piscataway', 'ummah-nj', 'alfalah-community', 'freehaven-community'}
        required = policy.publication_sources(SOURCES, NOW)
        self.assertEqual({s['id'] for s in SOURCES} - {s['id'] for s in required}, held)
        self.assertEqual(len(required), 29)
        calls = []
        def fetch(source_id, now):
            calls.append(source_id)
            if source_id == 'isna':
                raise ValueError('Unreadable robots policy')
            return []
        with patch.object(cloud_discovery, 'REPORT', {}):
            catalog = build_catalog(required, lambda source_id, now: policy.read_approved_source(source_id, now, fetch), [], NOW)
        self.assertFalse(held & set(calls))
        self.assertIn('isna', calls)
        self.assertEqual(effective_coverage(catalog['sources'], catalog['generated_at']), {'required':29, 'successful':28})
        for source_id in held:
            with self.assertRaises(ValueError):
                policy.read_approved_source(source_id, NOW, lambda *_: self.fail('Held source read'))

    def test_expired_or_missing_expiry_never_removes_required_obligation(self):
        source = next(s for s in SOURCES if s['id'] == 'nbic')
        original = next(p for p in policy.REGISTRY['mosques'] if p['id'] == 'nbic')
        for invalid in (None, 'invalid', '2026-12-01T00:00:00Z', '2027-03-01T00:00:00Z'):
            profile = dict(original)
            if invalid is None:
                profile.pop('expires_at')
            else:
                profile['expires_at'] = invalid
            with patch.object(policy, 'REGISTRY', {'mosques':[profile]}):
                required = policy.publication_sources([source], NOW)
                self.assertEqual(required, [source])
                self.assertEqual(policy.source_state('nbic', NOW), 'expired_or_invalid')
                catalog = build_catalog(required, lambda key, now: policy.read_approved_source(key, now, lambda *_: self.fail('Invalid approval fetched')), [], NOW)
                self.assertEqual(effective_coverage(catalog['sources'], catalog['generated_at']), {'required':1, 'successful':0})
                self.assertEqual(policy.apply({'events':[{'source_id':'nbic','kind':'local'}]}, NOW)['events'], [])
        self.assertEqual(policy.source_state('nbic', LATER), 'expired_or_invalid')

    def test_unknown_mapping_remains_a_failed_obligation_not_approval(self):
        unknown = dict(id='unexpected-new-source', name='Unreviewed', url='https://example.org/')
        self.assertEqual(policy.publication_sources([unknown], NOW), [unknown])
        with self.assertRaises(ValueError):
            policy.read_approved_source(unknown['id'], NOW, lambda *_: self.fail('Unknown source fetched'))
        self.assertEqual(policy.apply({'events':[{'source_id':unknown['id'],'kind':'local'}]}, NOW)['events'], [])

    def test_national_profiles_keep_original_review_date_and_expire_direct_and_discovered(self):
        self.assertEqual(len(policy.ORGANIZERS), 4)
        events = []
        for profile in policy.ORGANIZERS:
            self.assertEqual(profile['reviewed_at'], '2026-11-30')
            self.assertEqual(profile['expires_at'], '2027-02-28T00:00:00Z')
            self.assertEqual(profile['approval_state'], 'approved')
            events.extend([{'source_id':profile['source_ids'][0],'kind':'national'},
                           {'source_id':'daily-discovery','source_url':'https://'+profile['official_host']+'/','kind':'national'}])
            self.assertIsNotNone(policy.organizer_profile(events[-2], NOW))
            self.assertIsNone(policy.organizer_profile(events[-2], LATER))
            self.assertIsNone(policy.organizer_profile(events[-1], LATER))
            self.assertEqual(policy.source_state(profile['source_ids'][0], LATER), 'expired_or_invalid')
        self.assertEqual(len(policy.apply({'events':deepcopy(events)}, NOW)['events']), 8)
        self.assertEqual(policy.apply({'events':deepcopy(events)}, LATER)['events'], [])
        self.assertEqual(cloud_collect.identity_roles(LATER)['required'], cloud_collect.identity_roles(NOW)['required'])
        self.assertEqual(cloud_collect.identity_roles(LATER)['successful'], 0)

    def test_national_invalid_expiry_and_exact_ninety_day_limit(self):
        base = policy.ORGANIZERS[0]
        for value in (None, 'invalid', '2027-02-28T01:00:00Z'):
            profile = dict(base, expires_at=value)
            with patch.object(policy, 'ORGANIZERS', [profile]):
                self.assertEqual(policy.source_state(base['source_ids'][0], NOW), 'expired_or_invalid')
                self.assertIsNone(policy.organizer_profile({'source_id':base['source_ids'][0]}, NOW))
                self.assertEqual(cloud_collect.identity_roles(NOW)['required'], 22)

    def test_unapproved_or_expired_candidate_is_rejected_before_fetch(self):
        for source, now in [('https://isna.net/', LATER), ('https://alfalahcenter.org/', NOW), ('https://unknown.example/', NOW)]:
            read = Mock(side_effect=AssertionError('Must not fetch'))
            with self.assertRaises(ValueError):
                cloud_discovery.structured_candidates({'source_url':source,'url':source+'events/'}, read, now)
            read.assert_not_called()

    def test_optional_roster_checks_only_read_current_approved_organizers(self):
        import mosque_coverage
        profile = next(p for p in policy.REGISTRY['mosques'] if p['id'] == 'nbic')
        roster = [dict(id='nbic', name='Approved', url='https://nbic.org/'),
                  dict(id='alfalah-bridgewater', name='Held', url='https://alfalahcenter.org/'),
                  dict(id='unknown', name='Unreviewed', url='https://unknown.example/')]
        read = Mock(return_value='Official public source page')
        with patch.object(mosque_coverage, 'MOSQUES', roster):
            receipt = mosque_coverage.review(NOW, read)
            self.assertEqual(receipt['mosques_reviewed'], 1)
            read.assert_called_once_with('https://nbic.org/')
            read.reset_mock()
            self.assertEqual(mosque_coverage.review(LATER, read)['mosques_reviewed'], 0)
            read.assert_not_called()

    def test_community_rows_require_each_organizer_approval(self):
        registry = deepcopy(policy.REGISTRY)
        for profile in registry['mosques']:
            if profile['id'] == 'mcnj':
                profile['approval_state'] = 'pending'
        rows = [dict(source_id='community-discovery', kind='local', venue=venue)
                for venue in ('MCMC, 1000 Hoes Lane East', 'MCNJ, 15 South 2nd Street')]
        with patch.object(policy, 'REGISTRY', registry):
            self.assertEqual(policy.apply({'events':rows}, NOW)['events'], rows[:1])

    def test_approval_caps_direct_discovered_and_community_rows_at_boundary(self):
        import discovery
        from refresh import normalize
        checked = datetime(2027, 2, 27, tzinfo=timezone.utc)
        cap = datetime(2027, 2, 28, tzinfo=timezone.utc)
        events = []
        for source_id in ('nbic', 'isna'):
            profile = next(p for p in policy.REGISTRY['mosques'] + policy.ORGANIZERS if p['id'] == source_id)
            source = next(s for s in SOURCES if s['id'] == source_id)
            kind = 'national' if source_id == 'isna' else 'local'
            direct = normalize(dict(title='Public program', start='2027-03-02', end='2027-03-02',
                                    kind=kind, state='NJ', city='Somerset', venue='Official hall'), source, checked.isoformat())
            base = 'https://' + profile['official_host'] + '/'
            discovered = dict(source_id='daily-discovery', id='fixture-' + source_id, registry_id=source_id,
                              organizer=profile['name'], source_url=base, identity_url=base,
                              url=base+'events/program', evidence_url=base+'events/program', title='Public program',
                              start='2027-03-02', end='2027-03-02', time='7 PM', tz='America/New_York', kind=kind,
                              state='NJ', city='Somerset', venue='Official hall', coords=None, status='scheduled',
                              checked=checked.isoformat(), verified_at=checked.isoformat(),
                              expires_at=(checked+timedelta(days=7)).isoformat(), provenance=discovery.PROVENANCE)
            events += [direct, discovered]
        events.append(dict(events[0], source_id='community-discovery', venue='MCMC, 1000 Hoes Lane East'))
        saved = policy.apply({'events': events}, checked)['events']
        self.assertEqual(len(saved), 5)
        for event in saved:
            self.assertEqual(datetime.fromisoformat(event['expires_at']), cap)
            self.assertNotIn('affiliation_url', event)
            if event['source_id'] == 'daily-discovery':
                validated = discovery.published_fields(event)
                self.assertEqual(validated['expires_at'], cap.isoformat())
                self.assertTrue(discovery.eligible(event, cap-timedelta(seconds=1)))
                self.assertFalse(discovery.eligible(event, cap))
        self.assertEqual(policy.apply({'events':deepcopy(saved)}, cap)['events'], [])

    def test_shorter_approval_expiry_survives_failed_source_fallback(self):
        checked = datetime(2027, 2, 27, tzinfo=timezone.utc)
        source = next(s for s in SOURCES if s['id'] == 'nbic')
        original = build_catalog([source], lambda *_:[dict(title='Public program',start='2027-03-02',city='Somerset')], [], checked)
        policy.apply(original, checked)
        expiry = original['events'][0]['expires_at']
        def unavailable(*_):
            raise OSError('fixture outage')
        retained = build_catalog([source], unavailable, [original], checked+timedelta(hours=12))
        self.assertEqual(retained['events'][0]['expires_at'], expiry)
        self.assertEqual(retained['events'][0]['checked'], original['events'][0]['checked'])
        expired = build_catalog([source], unavailable, [retained], datetime(2027,2,28,tzinfo=timezone.utc))
        self.assertEqual(expired['events'], [])
        self.assertEqual(effective_coverage(expired['sources'],expired['generated_at']), {'required':1,'successful':0})

    def test_private_projection_remains_version_two_with_approved_national_and_local_facts(self):
        from catalog_export import export
        records = []
        for key, city, state, kind in [('nbic','North Brunswick','NJ','local'),('icna-national','Baltimore','MD','national')]:
            records.append(dict(id=key,source_id=key,organizer=key,title='Public program',start='2026-12-04',end='2026-12-04',
                                city=city,state=state,kind=kind,venue='Reviewed public venue',coords=[40.4,-74.4],url='https://example.org/event'))
        catalog = policy.apply(dict(version=2,generated_at=NOW.isoformat(),sources=[dict(id=k,status='ok') for k in ('nbic','icna-national')],events=records), NOW)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'events.json'
            path.write_text(json.dumps(catalog))
            export(Path(folder))
            saved=json.loads(path.read_text())
        self.assertEqual(saved['version'], 2)
        self.assertEqual({row['source_id'] for row in saved['events']}, {'nbic','icna-national'})
        self.assertTrue(all(row['url']=='https://example.org/event' for row in saved['events']))


if __name__ == '__main__':
    unittest.main()
