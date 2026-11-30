import unittest
from urllib.error import HTTPError
from datetime import datetime, timezone
from central_mosques import fetch_mosque
from geography import relevant

NOW = datetime(2026,11,30,tzinfo=timezone.utc)
class CentralMosquesTests(unittest.TestCase):
    def test_explicit_friday_clock_and_changed_markup(self):
        html='Islamic Society of Central Jersey Jumu’ah Khutbahs 12:00 PM 1:10 PM'
        rows=fetch_mosque('iscj',NOW,lambda _:html)
        self.assertEqual(rows[0]['start'],'2026-12-04')
        self.assertEqual(rows[0]['validUntil'],'2026-12-04')
        self.assertIn('12:00 PM',rows[0]['time'])
        with self.assertRaises(ValueError):fetch_mosque('iscj',NOW,lambda _:'Islamic Society of Central Jersey Dhuhr 12:30 PM')
    def test_recurring_programs_are_bounded_and_labeled(self):
        html='685 Parkway Avenue Jummah Fridays 1:10 pm Family Fun Night 1st Friday of each month 7:00 pm Food Pantry Wednesdays 5:30 pm'
        rows=fetch_mosque('ewing',NOW,lambda _:html)
        family=[r for r in rows if r['title']=='Family Fun Night']
        self.assertEqual([r['start'] for r in family],['2026-12-04','2027-01-01'])
        self.assertTrue(all('projection' in r['note'] for r in rows if r['kind']!='jummah'))
    def test_town_scope_excludes_regional_and_keeps_national_online(self):
        for kind,city,want in [('local','Ewing',True),('local','Rockaway',False),('national','Rockaway',True),('online','',True)]:
            self.assertEqual(relevant({'kind':kind,'city':city,'state':'NJ'}),want)

    def test_removed_detail_page_does_not_hide_verified_friday(self):
        def read(url):
            if '/events/' in url: raise HTTPError(url,404,'Removed',{},None)
            return 'Islamic Society of Central Jersey Jumu’ah Khutbahs 12:00 PM 1:10 PM <a href="/events/old">Old event</a>'
        self.assertEqual(len(fetch_mosque('iscj',NOW,read)),1)
