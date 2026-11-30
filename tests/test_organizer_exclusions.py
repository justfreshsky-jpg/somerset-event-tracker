import unittest
from datetime import datetime, timezone
from organizer_exclusions import excluded
from refresh import build_catalog, normalize
import public_sources
import mosque_affiliations

class ExclusionTests(unittest.TestCase):
    def test_names_chapters_links_and_unrelated_names(self):
        for record in [{'organizer':'CAIR New Jersey'}, {'title':'Workshop with CAIR-NJ'},
                       {'organizer':'Council on American–Islamic Relations'},
                       {'source_url':'https://cair.com/event'}, {'evidence_url':'https://ca.cair.com/event'},
                       {'website_host':'cairchicago.org'}, {'source_id':'cair-nj'}]:
            self.assertTrue(excluded(record), record)
        for record in [{'title':'Cairo cultural evening'}, {'organizer':'Cairns Community'}, {'source_id':'mcmc'}]:
            self.assertFalse(excluded(record))

    def test_direct_adapter_and_old_fallback_cannot_publish(self):
        self.assertFalse(any(excluded(s) for s in public_sources.SOURCES))
        source={'id':'cair-nj','name':'CAIR New Jersey','url':'https://cair-nj.org/'}
        def forbidden(*args):
            self.fail('Excluded source must not be fetched')
        result=build_catalog([source],forbidden,[],datetime.now(timezone.utc))
        self.assertEqual(result['events'],[])
        self.assertEqual(result['sources'],[])
        self.assertIsNone(normalize({'organizer':'CAIR'}, {'id':'daily-discovery'}, 'unused'))
        self.assertEqual(mosque_affiliations.apply({'events':[{'source_id':'nbic','title':'CAIR joint workshop'}]})['events'],[])
