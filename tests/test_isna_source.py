import unittest
from datetime import datetime, timezone
from isna_source import parse_isna

class IsnaTests(unittest.TestCase):
    def test_literal_directory_dates_venue_and_expiry(self):
        card = '{buttons:`More Details`,buttonsUrl:`education-forum`,image:`/a.webp`,alt:`ISNA Education Forum`,list:[`Venue: Hilton Orange County/Costa Mesa`,`Address: 3050 Bristol St. Costa Mesa, CA 92626`,`Date: January 15-16, 2027`]}'
        body = 'UpcomingEventsList:['+card+']},next={}'
        row, = parse_isna(body,datetime(2026,11,30,tzinfo=timezone.utc))
        self.assertEqual((row['start'],row['end'],row['city'],row['tz']),('2027-01-15','2027-01-16','Costa Mesa','America/Los_Angeles'))
        self.assertEqual(parse_isna(body,datetime(2027,2,1,tzinfo=timezone.utc)),[])
        for changed in [body.replace(', 2027',''),body.replace(', CA 92626',', XX 92626'), 'changed website']:
            with self.assertRaises(ValueError):parse_isna(changed,datetime(2026,11,30,tzinfo=timezone.utc))
