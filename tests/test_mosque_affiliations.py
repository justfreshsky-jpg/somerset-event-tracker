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

    def test_mixed_source_uses_specific_venue_evidence(self):
        mcmc = m.evidence({'source_id': 'community-discovery', 'venue': 'MCMC, 1000 Hoes Lane East'})
        mcnj = m.evidence({'source_id': 'community-discovery', 'venue': 'MCNJ, 15 South 2nd Street'})
        self.assertNotEqual(mcmc, mcnj)
        self.assertIsNotNone(mcnj)
        self.assertIsNone(m.evidence({'source_id': 'community-discovery', 'venue': 'Unknown mosque'}))
