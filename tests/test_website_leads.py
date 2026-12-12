import unittest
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
