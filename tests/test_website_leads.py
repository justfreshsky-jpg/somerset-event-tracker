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

    def test_separate_addresses_allow_shared_domain_but_never_shared_evidence(self):
        first = dict(self.row, city='Newark', official_url='https://one.org/')
        second = dict(first, candidate_id='b', address='14 E Example Rd')
        def secondary(c, i):
            return dict(c, directory_url='https://www.openstreetmap.org/node/'+str(i), independent=True)
        places = [secondary(first, 1), secondary(second, 2)]
        self.assertEqual(len(sources.place_matches([first, second], places, {})), 2)
        self.assertFalse(sources.place_matches([first, dict(first, candidate_id='b')], places, {}))
        self.assertFalse(sources.place_matches([first], places+[secondary(first, 3)], {}))
        self.assertFalse(sources.place_matches([first], [dict(places[0], independent=False)], {}))
        self.assertFalse(sources.place_matches([first, second], [places[0], secondary(second, 1)], {}))

    def test_map_without_site_has_no_website_grant(self):
        values = dict(item='https://www.openstreetmap.org/node/56', name=self.row['name'], city='Newark',
                      state='NJ', number='12', street='East Example Road', point='POINT(-74.17 40.73)')
        with patch.object(sources, 'bindings', return_value=[{k: {'value': v} for k,v in values.items()}]):
            places = sources.openstreetmap_places('fixture')
        self.assertEqual(sources.place_matches([dict(self.row, city='Newark')], places, {}), {'a': values['item']})
        self.assertEqual(self.match(*places), {})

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

    def test_wikidata_dataset_and_validated_entity_reference(self):
        from urllib.parse import parse_qs, urlsplit
        endpoint = urlsplit(sources.QUERY_URL)
        self.assertEqual((endpoint.scheme, endpoint.netloc, endpoint.path),
                         ('https', 'qlever.dev', '/api/wikidata'))
        query, = parse_qs(endpoint.query)['query']
        for term in ['PREFIX wd:', 'PREFIX wdt:', 'PREFIX rdfs:', 'wd:Q32815', 'wdt:P17 wd:Q30',
                     'wdt:P856 ?site', 'LIMIT 4001']:
            self.assertIn(term, query)
        def record(item, point='Point ( -74.17 40.73 )'):
            return {key: {'value': value} for key, value in dict(
                item=item, name=self.row['name'], point=point, site=self.place['official_url']).items()}
        base = 'http://www.wikidata.org/entity/'
        invalid = [record(base + key) for key in ('Q0', 'Q001', 'Q22?token=abc', 'Q1/other', 'P12', 'Q1٢')]
        invalid.extend([record('https://another.org/entity/Q1'),
                        record(base + 'Q1', 'POINT (40.73 -74.17)'),
                        record(base + 'Q1', '<urn:other> POINT (-74.17 40.73)')])
        with patch.object(sources, 'bindings', return_value=invalid + [record(base + 'Q42')]) as fetch:
            lead, = sources.wikidata_places('fixture')
            fetch.assert_called_once_with(sources.QUERY_URL, 'fixture')
        self.assertEqual(self.match(lead)['a'], dict(url=self.place['official_url'],
                                                   reference='https://www.wikidata.org/wiki/Q42'))

    def test_explicit_english_map_name_keeps_the_same_identity_and_conflict_checks(self):
        fields = dict(item='https://www.openstreetmap.org/node/42', name='مسجد',
                      point='<http://www.opengis.net/def/crs/OGC/1.3/CRS84> POINT (-74.17 40.73)',
                      english='Fixture Mosque', site=self.place['official_url'])
        with patch.object(sources, 'bindings', return_value=[{k: {'value': v} for k,v in fields.items()}]):
            options = sources.openstreetmap_places('fixture')
        self.assertIn('Key:name:en', sources.OSM_QUERY)
        self.assertEqual({place['name'] for place in options}, {'مسجد', 'Fixture Mosque'})
        self.assertEqual(self.match(*options)['a']['reference'], fields['item'])
        self.assertIsNone(self.match(*options, dict(self.place, official_url='https://other.org/'))['a'])
        self.assertEqual(self.match(*(dict(p, coords=[40.732, -74.17]) for p in options)), {})

    def test_postal_abbreviations_are_only_for_leads_and_keep_distinguishing_details(self):
        self.row['address'] = '12 Example Circle Northeast, Newark, NJ'
        other = dict(self.place, address='12 Example Cir NE')
        self.assertNotEqual(sources.street(self.row['address']), sources.street(other['address']))
        self.assertEqual(self.match(other)['a']['url'], self.place['official_url'])
        for street in ('12 Example Cir NW', '12 Example Cir', '12 Example Cir NE Unit 7',
                       '13 Example Cir NE', '12 Example Pl NE'):
            self.assertEqual(self.match(dict(other, address=street, name=self.row['name'])), {})
        self.assertEqual(self.match(dict(other, coords=[40.732, -74.17])), {})

    def test_torn_index_detected_before_json_or_gzip_is_cached(self):
        import gzip, io, http.client
        from unittest.mock import MagicMock
        opener = MagicMock()
        raw = b'{"results":{"bindings":[]}}'
        with patch.object(sources,'build_opener',return_value=opener):
            for data, encoding, missing in [(raw,'',7), (gzip.compress(raw)[:-4],'gzip',0)]:
                resp = io.BytesIO(data)
                resp.headers = {'Content-Encoding':encoding}
                resp.length = missing
                opener.open.return_value = resp
                with self.assertRaises(http.client.IncompleteRead):
                    sources.bindings(sources.OSM_URL,'fixture')

    def test_postal_spelling_equivalence_keeps_number_unit_direction_and_name_checks(self):
        for a,b in [('12 Northeast First Street','12 N.E. 1st St'),
                    ('12 West Fourth Avenue Suite 4','12 W 4th Ave Ste 4')]:
            self.assertEqual(sources.website_street(a),sources.website_street(b))
            self.row['address'] = a
            self.assertFalse(self.match(dict(self.place,address=b)))
            self.assertIn('a',self.match(dict(self.place,address=b,name=self.row['name'])))
            for variant in (b.replace('12','13'),b+' Ste 5',b.replace('N.E.', 'S.E.').replace(' W ', ' E ')):
                self.assertNotEqual(sources.website_street(a),sources.website_street(variant))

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

class MapWebsiteFields(unittest.TestCase):
    def test_multiple_official_sites_conflict_and_mirrors_never_supply_websites(self):
        c = dict(candidate_id='a', name='Fixture Mosque', state='NJ', official_url=None,
                 coords=[40.73, -74.17], address='12 Main Road')
        def lookup(site, source='independent'):
            fields = dict(item='https://www.openstreetmap.org/node/1', point='POINT(-74.17 40.73)',
                          name='Different script', officialName=c['name'], site=site, source=source)
            with patch.object(sources, 'bindings', return_value=[{k: {'value': v} for k,v in fields.items()}]):
                return website_leads([c],sources.openstreetmap_places('fixture'))
        self.assertIn('k:official_website',sources.OSM_QUERY)
        self.assertIn('k:official_name',sources.OSM_QUERY)
        self.assertEqual(lookup('fixture.org')['a']['url'], 'https://fixture.org/')
        self.assertEqual(lookup('fixture.org; https://other.org'), {'a':None})
        self.assertEqual(lookup('https://fixture.org; javascript:alert(1)'), {})
        self.assertEqual(lookup('fixture.org','PrayersConnect'), {})
