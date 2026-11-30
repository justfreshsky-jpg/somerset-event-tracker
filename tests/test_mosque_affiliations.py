import unittest
import mosque_affiliations as m


class MosqueScopeTests(unittest.TestCase):
    def test_known_mosque_has_attributed_link_and_unknown_is_held(self):
        catalog = {'events': [{'source_id': 'nbic'}, {'source_id': 'unknown'}, {'source_id': 'cair-nj'},
                              {'source_id': 'daily-discovery', 'source_url': 'https://www.icebnj.net/'},
                              {'source_id': 'daily-discovery', 'source_url': 'https://icebnj.net.fake.example/'}]}
        m.apply(catalog)
        self.assertEqual(len(catalog['events']), 3)
        self.assertTrue(catalog['events'][0]['affiliation_url'].startswith('https://www.zabihah.com/mosques/'))
        self.assertEqual(catalog['mosque_scope']['held_for_affiliation_review'], {'unknown': 1, 'daily-discovery': 1})

    def test_old_affiliation_claim_does_not_bypass_current_registry(self):
        catalog = {'events': [{'source_id': 'unknown', 'affiliation_url': 'https://www.zabihah.com/',
                              'affiliation_label': 'Sunni (Traditional)'}]}
        m.apply(catalog)
        self.assertEqual(catalog['events'], [])

    def test_reviewed_non_mosque_hosts_can_publish_verified_discovery(self):
        events = [{'source_id': 'daily-discovery', 'source_url': 'https://' + host + '/'}
                  for host in ('cair-nj.org', 'os.myna.org', 'icnaconvention.org')]
        catalog = m.apply({'events': events})
        self.assertEqual(catalog['events'], events)
        self.assertEqual(catalog['mosque_scope']['held_for_affiliation_review'], {})
        self.assertTrue(all('affiliation_label' not in event for event in events))
        self.assertEqual(m.organizer_profile(events[0])['identity_url'], 'https://cair-nj.org/events/')
        self.assertEqual(m.organizer_profile(events[0])['aliases'], ['CAIR-NJ'])

    def test_unreviewed_hosts_cannot_claim_non_mosque_scope(self):
        events = [{'source_id': 'daily-discovery', 'source_url': 'https://' + host + '/',
                   'source_type': 'civil_rights_organization', 'organizer': 'CAIR New Jersey'}
                  for host in ('cair-nj.org.fake.example', 'unreviewed.cair-nj.org',
                               'www.cair-nj.org', 'unknown-mosque.example', 'unknown-community.example')]
        catalog = m.apply({'events': events})
        self.assertEqual(catalog['events'], [])
        self.assertEqual(catalog['mosque_scope']['held_for_affiliation_review'], {'daily-discovery': 5})

    def test_specific_online_program_does_not_approve_entire_host(self):
        profile = next(p for p in m.ORGANIZERS if p['id'] == 'iltdp-online')
        event = {'source_id': 'daily-discovery', 'source_url': 'https://uecnj.org/',
                 'evidence_url': profile['identity_url'], 'kind': 'online'}
        self.assertEqual(m.organizer_profile(event), profile)
        self.assertEqual(m.organizer_profile({**event, 'evidence_url': m.canonical_url(profile['identity_url'])}), profile)
        self.assertIsNone(m.organizer_profile({**event, 'evidence_url': 'https://uecnj.org/event/other/'}))
        self.assertIsNone(m.organizer_profile({**event, 'kind': 'local'}))

    def test_existing_non_mosque_adapters_remain_approved(self):
        for source_id in ('cair-nj', 'myna', 'icna-national', 'iltdp-online'):
            with self.subTest(source_id=source_id):
                self.assertEqual(m.organizer_profile({'source_id': source_id})['id'], source_id)

    def test_mixed_source_uses_specific_venue_evidence(self):
        mcmc = m.evidence({'source_id': 'community-discovery', 'venue': 'MCMC, 1000 Hoes Lane East'})
        mcnj = m.evidence({'source_id': 'community-discovery', 'venue': 'MCNJ, 15 South 2nd Street'})
        self.assertNotEqual(mcmc, mcnj)
        self.assertIsNotNone(mcnj)
        self.assertIsNone(m.evidence({'source_id': 'community-discovery', 'venue': 'Unknown mosque'}))
