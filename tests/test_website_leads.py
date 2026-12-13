import unittest
from unittest.mock import patch
import website_leads as sources
from website_leads import website_leads


class WebsiteLeads(unittest.TestCase):
    def setUp(self):
        self.row = dict(candidate_id='a', official_url=None, name='Fixture Mosque',
                        address='12 East Example Road, Newark, NJ', state='NJ', coords=[40.73, -74.17])
        self.place = dict(name='Alternate name', address='12 E Example Rd', state='NJ',
                          coords=[40.7304, -74.17], official_url='https://fixture.org/',
                          directory_url='https://eastcoastmuslim.com/masjid/fixture')

    def match(self, *places):
        return website_leads([self.row], places)

    def test_address_or_name_and_nearby_coordinates(self):
        self.assertEqual(self.match(self.place)['a']['reference'], self.place['directory_url'])
        wd = dict(self.place, name=self.row['name'], address='', directory_url='https://www.wikidata.org/wiki/Q123')
        self.assertEqual(self.match(wd)['a']['reference'], wd['directory_url'])
        self.assertEqual(self.match(self.place, wd)['a']['url'], self.place['official_url'])

    def test_holds_ambiguity_directory_links_and_mismatches(self):
        for changes in ({'coords':[40.74,-74.17]}, {'state':'NY'}, {'address':'12 W Example Road'},
                        {'official_url':'https://en.wikipedia.org/wiki/Fixture'}, {'official_url':'https://127.0.0.1/'}):
            self.assertEqual(self.match(dict(self.place, **changes)), {})
        self.assertEqual(self.match(self.place, dict(self.place, official_url='https://other.org/')), {'a': None})
        self.row['official_url']='https://known.org/'
        self.assertEqual(self.match(self.place), {})


    def test_new_sources_use_stable_references_and_preserve_coordinate_order(self):
        def row(**fields):
            return {key: {'value': value} for key, value in fields.items()}
        osm = row(item='https://www.openstreetmap.org/way/12', point='POINT(-74.17 40.73)',
                  name='Alternate', number='12', street='East Example Road', site=self.place['official_url'])
        db = row(item='http://dbpedia.org/resource/Fixture_Mosque', lat='40.73', lon='-74.17',
                 name=self.row['name'], site=self.place['official_url'])
        with patch.object(sources, 'bindings', return_value=[osm]):
            place, = sources.openstreetmap_places('fixture')
            self.assertEqual(self.match(place)['a']['reference'], osm['item']['value'])
        with patch.object(sources, 'bindings', return_value=[db]):
            place, = sources.dbpedia_places('fixture')
            self.assertEqual(self.match(place)['a']['reference'], 'https://dbpedia.org/resource/Fixture_Mosque')
        self.assertEqual(self.match(dict(place, official_url='https://dbpedia.org/resource/Example')), {})

    def test_approved_spelling_variants_still_require_proximity_and_conflicts_hold(self):
        lead = dict(self.place, name='Fixture Masjid', address='', official_url='www.fixture.org')
        self.assertEqual(self.match(lead)['a']['url'],'https://www.fixture.org/')
        self.assertIsNotNone(self.match(lead,self.place)['a'])
        self.assertEqual(self.match(dict(lead,coords=[40.74,-74.17])), {})
        self.assertIsNone(self.match(lead,dict(self.place,official_url='https://unrelated.org'))['a'])

    def test_cold_query_timeout_and_compressed_limit(self):
        import gzip, json, io
        from unittest.mock import MagicMock
        opener = MagicMock()
        def output(raw):
            resp = io.BytesIO(gzip.compress(raw))
            resp.headers={'Content-Encoding':'gzip'}
            opener.open.return_value=resp
        with patch.object(sources,'build_opener',return_value=opener):
            output(json.dumps({'results':{'bindings':[]}}).encode())
            self.assertEqual(sources.bindings(sources.OSM_URL,'fixture'),[])
            self.assertEqual(opener.open.call_args.kwargs['timeout'],60)
            output(b' ' * 2_000_001)
            with self.assertRaisesRegex(ValueError,'too large'):
                sources.bindings(sources.OSM_URL,'fixture')
            output(b'{"results":{"bindings":[]},"meta":{"result-size-total":5}}')
            with self.assertRaisesRegex(ValueError,'incomplete'):
                sources.bindings(sources.OSM_URL,'fixture')

class FairWebsiteReview(unittest.TestCase):
    def test_each_account_can_be_first_even_with_a_short_window(self):
        from datetime import date, timedelta, datetime
        for size in (1,37,74,211):
            candidates = [dict(candidate_id=str(i), name='Example', official_url=None) for i in range(size)]
            accounts = {str(i): ['https://www.facebook.com/community'+str(i)] for i in range(size)}
            seen = set()
            for day in range(size):
                now = datetime.combine(date(2026,1,1)+timedelta(days=day), datetime.min.time())
                with patch.object(sources.time, 'monotonic', side_effect=[0,1,100]):
                    sources.social_websites(candidates, accounts, {}, now, 90, lambda x:seen.add(x) or '', None)
            self.assertEqual(len(seen), size)

    def test_third_party_listing_never_suppresses_independent_lookup(self):
        from directory_discovery import website
        for domain in ['eventbrite.com', 'ummahx.org', 'ummahapp.io', 'linktr.ee']:
            self.assertIsNone(website('https://www.'+domain+'/directory'))
            self.assertEqual(website('https://'+domain+'.example.org/'), 'https://'+domain+'.example.org/')
