import unittest
import mosque_affiliations as m


class MosqueScopeTests(unittest.TestCase):
    def test_known_mosque_is_kept_and_unknown_is_held_without_public_labels(self):
        catalog = {'events': [{'source_id': 'nbic'}, {'source_id': 'unknown'}, {'source_id': 'cair-nj'},
                              {'source_id': 'daily-discovery', 'source_url': 'https://www.icebnj.net/'},
                              {'source_id': 'daily-discovery', 'source_url': 'https://icebnj.net.fake.example/'}]}
        m.apply(catalog)
        self.assertEqual(len(catalog['events']), 2)
        self.assertEqual([event['source_id'] for event in catalog['events']], ['nbic', 'daily-discovery'])
        self.assertNotIn('mosque_scope', catalog)
        self.assertTrue(all('affiliation_url' not in event and 'affiliation_label' not in event
                            for event in catalog['events']))

    def test_old_catalog_labels_are_removed_after_eligibility_check(self):
        catalog = {'mosque_scope': {'basis': 'internal review'}, 'events': [
            {'source_id': 'nbic', 'affiliation_url': 'https://www.zabihah.com/',
             'affiliation_label': 'Sunni (Traditional)'}]}
        m.apply(catalog)
        self.assertEqual(catalog, {'events': [{'source_id': 'nbic', 'organizer_id': 'nbic'}], 'community_organizers': [], 'organizer_holds': []})

    def test_discovery_diagnostics_do_not_publish_affiliation_review_counts(self):
        catalog = {'events': [], 'discovery': {
            'reasons': {'affiliation_review': 2, 'organizer_review': 1, 'date_unconfirmed': 3},
            'research_gaps': {'affiliation_review': 4}}}
        m.apply(catalog)
        self.assertEqual(catalog['discovery']['reasons'], {'organizer_review': 3, 'date_unconfirmed': 3})
        self.assertEqual(catalog['discovery']['research_gaps'], {'organizer_review': 4})

    def test_old_affiliation_claim_does_not_bypass_current_registry(self):
        catalog = {'events': [{'source_id': 'unknown', 'affiliation_url': 'https://www.zabihah.com/',
                              'affiliation_label': 'Sunni (Traditional)'}]}
        m.apply(catalog)
        self.assertEqual(catalog['events'], [])

    def test_reviewed_non_mosque_hosts_can_publish_verified_discovery(self):
        events = [{'source_id': 'daily-discovery', 'source_url': 'https://' + host + '/'}
                  for host in ('isna.net', 'icnaconvention.org')]
        catalog = m.apply({'events': events})
        self.assertEqual(catalog['events'], events)
        self.assertNotIn('mosque_scope', catalog)
        self.assertTrue(all('affiliation_label' not in event for event in events))
        self.assertIsNone(m.organizer_profile({'source_id': 'cair-nj'}))

    def test_unreviewed_hosts_cannot_claim_non_mosque_scope(self):
        events = [{'source_id': 'daily-discovery', 'source_url': 'https://' + host + '/',
                   'source_type': 'civil_rights_organization', 'organizer': 'CAIR New Jersey'}
                  for host in ('cair-nj.org.fake.example', 'unreviewed.cair-nj.org',
                               'www.cair-nj.org', 'unknown-mosque.example', 'unknown-community.example')]
        catalog = m.apply({'events': events})
        self.assertEqual(catalog['events'], [])
        self.assertNotIn('mosque_scope', catalog)

    def test_removed_publishers_cannot_return_from_cached_or_discovery_rows(self):
        for source_id, host in [('iltdp-online','uecnj.org'),('mas-chicago','masconvention.org'),('msa-national','www.msanational.org'),('myna','os.myna.org')]:
            self.assertIsNone(m.organizer_profile({'source_id':source_id}))
            self.assertIsNone(m.organizer_profile({'source_id':'daily-discovery','source_url':'https://'+host+'/'}))
        for source_id in ('isna','icna','icna-georgia','icna-national'):
            self.assertEqual(m.organizer_profile({'source_id':source_id})['id'],source_id)
        self.assertEqual(m.apply({'events':[{'source_id':'nbic','kind':'national'}, {'source_id':'icna-georgia','kind':'regional'}]})['events'],[{'source_id':'icna-georgia','kind':'regional','organizer_id':'icna-georgia'}])

    def test_mixed_source_uses_specific_venue_evidence(self):
        mcmc = m.evidence({'source_id': 'community-discovery', 'venue': 'MCMC, 1000 Hoes Lane East'})
        mcnj = m.evidence({'source_id': 'community-discovery', 'venue': 'MCNJ, 15 South 2nd Street'})
        self.assertNotEqual(mcmc, mcnj)
        self.assertIsNotNone(mcnj)
        self.assertIsNone(m.evidence({'source_id': 'community-discovery', 'venue': 'Unknown mosque'}))

    def test_reviewed_mosque_online_event_survives_publication(self):
        row={'source_id':'daily-discovery','source_url':'https://mcmcnj.org/','kind':'online'}
        self.assertEqual(m.apply({'events':[dict(row)]})['events'][0]['organizer_id'],'mcmc')
        self.assertFalse(m.apply({'events':[dict(row,source_url='https://unknown.example/')]})['events'])

    def test_new_directory_organizers_allow_exact_official_discovery_hosts_only(self):
        for host in ('masjidqubanj.org', 'nbic.org', 'mcmcnj.org'):
            self.assertIsNotNone(m.evidence({'source_id':'daily-discovery','source_url':'https://'+host+'/events/'}))
            self.assertIsNone(m.evidence({'source_id':'daily-discovery','source_url':'https://'+host+'.fake.example/events/'}))
        for host in ('themasjidapp.org', 'prayersconnect.com', 'zabihah.com'):
            self.assertIsNone(m.evidence({'source_id':'daily-discovery','source_url':'https://'+host+'/'}))

    def test_unresolved_and_expired_approvals_do_not_publish(self):
        from datetime import datetime, timezone
        self.assertIsNone(m.evidence({'source_id':'daily-discovery','source_url':'https://alfalahcenter.org/'}))
        self.assertIsNone(m.evidence({'source_id':'nbic'}, datetime(2027,3,1,tzinfo=timezone.utc)))
