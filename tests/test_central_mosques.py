import unittest
from unittest.mock import patch
from central_mosques import MOSQUES
from urllib.error import HTTPError
from datetime import datetime, timezone
from central_mosques import fetch_mosque
from geography import relevant

NOW = datetime(2026,11,30,tzinfo=timezone.utc)
class CentralMosquesTests(unittest.TestCase):
    def setUp(self):
        # These fixtures exercise the original prayer/structured-event contract.
        roster = [dict(m, program_rules=[]) for m in MOSQUES]
        self.patcher = patch('central_mosques.MOSQUES', roster)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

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

    def test_basking_ridge_friday_has_labels_and_direct_source(self):
        html='Islamic Society of Basking Ridge Jummah Prayer First Adhan: 1:05 PM Khutbah: 1:10 PM – Iqamah: 1:35 PM'
        rows=fetch_mosque('isbr',NOW,lambda _:html)
        self.assertEqual(len(rows),1)
        self.assertIn('Khutbah: 1:10 PM',rows[0]['time'])
        self.assertEqual(rows[0]['url'],'https://isbri.org/services/prayers/')

    def test_hunterdon_annual_schedule_does_not_roll_into_next_year(self):
        html="Islamic Center of Hunterdon County schedule for ichc 2026 Sunday: 10:00 am Adult Arabic Classes Monday: 6:00 pm Men's Revert Class Tuesday: Thursday: Imam Salman"
        rows=fetch_mosque('ichc',NOW,lambda _:html)
        self.assertTrue(rows)
        self.assertTrue(all(r['start'].startswith('2026-') and 'projection' in r['note'] for r in rows))
        self.assertEqual(fetch_mosque('ichc',datetime(2027,1,1,12,tzinfo=timezone.utc),lambda _:html),[])
        with self.assertRaises(ValueError):fetch_mosque('ichc',NOW,lambda _:'Islamic Center of Hunterdon County')

    def test_directory_sources_are_not_duplicated_or_invented_events(self):
        from public_sources import SOURCES
        from central_mosques import MOSQUES
        self.assertEqual(len({s['id'] for s in SOURCES}),len(SOURCES))
        self.assertEqual(len({m['id'] for m in MOSQUES}),len(MOSQUES))
        self.assertEqual(fetch_mosque('mcsc',NOW,lambda _:'Muslim Center of Somerset County breakfast on December 5th'),[])
        self.assertEqual(fetch_mosque('masjidullah-plainfield',NOW,lambda _:'321 GRANT AVENUE Sunday 10:00 am Temporarily Suspended'),[])
