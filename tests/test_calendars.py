import json
import unittest
from datetime import datetime, timezone

from calendar_sources import parse_mcgp, parse_cair, fetch_calendar

NOW = datetime(2026, 11, 29, 18, tzinfo=timezone.utc)


def calendar(items):
    return '<script type="application/json" id="wix-warmup-data">' + json.dumps({'public': {'events': items, 'hasMore': False}}) + '</script>'


def item(title='Public program', **updates):
    row = {'title': title, 'slug': 'public-program', 'status': 0,
           'location': {'name': '2030 Old Trenton Road, Princeton Junction, NJ'},
           'scheduling': {'config': {'startDate': '2026-12-02T01:00:00Z', 'endDate': '2026-12-02T02:00:00Z', 'timeZoneId': 'America/New_York'}},
           'members': ['NEVER_IMPORT'], 'userId': 'NEVER_IMPORT'}
    row.update(updates)
    return row


class Calendars(unittest.TestCase):
    def test_mcgp_dates_locations_and_private_metadata(self):
        row = parse_mcgp(calendar([item()]), NOW)[0]
        self.assertEqual((row['start'], row['time'], row['city']), ('2026-12-01', '8:00 PM', 'West Windsor'))
        self.assertNotIn('NEVER_IMPORT', json.dumps(row))
        self.assertTrue(row['url'].endswith('/public-program'))

    def test_unknown_venue_and_cancelled_are_not_guessed(self):
        self.assertEqual(parse_mcgp(calendar([item(location={'name': 'TBD'}), item('Cancelled lecture'), item(status=1)]), NOW), [])

    def test_prayer_relative_time_and_duplicate_session(self):
        rows = parse_mcgp(calendar([item('Post-Isha: Hikam'), item('Awakening the heart: Hikam')]), NOW)
        self.assertEqual(len(rows), 1)
        self.assertIn('After Isha', rows[0]['time'])

    def test_empty_calendar_success_and_changed_markup_failure(self):
        self.assertEqual(parse_mcgp(calendar([]), NOW), [])
        with self.assertRaises(ValueError):
            parse_mcgp('<html>Broken</html>', NOW)

    def test_jummah_has_validity(self):
        row = parse_mcgp(calendar([item('Jumu’ah Khutbah')]), NOW)[0]
        self.assertEqual(row['kind'], 'jummah')
        self.assertEqual(row['validUntil'], row['end'])

    def test_cair_only_valid_scheduled_new_jersey_events(self):
        facts = {'@type': 'Event', 'name': 'Community banquet', 'eventStatus': 'https://schema.org/EventScheduled',
                 'startDate': '2026-12-05T17:00:00-05:00', 'endDate': '2026-12-05T21:00:00-05:00',
                 'url': 'https://cair-nj.org/event/community-banquet/',
                 'location': {'name': 'Hall', 'address': {'addressRegion': 'NJ', 'addressLocality': 'Pennsauken Township', 'streetAddress': '1444 NJ-73'}}}
        def body():
            return '<script type="application/ld+json">' + json.dumps([facts]) + '</script>'
        self.assertEqual(parse_cair(body(), NOW)[0]['time'], '5:00 PM')
        facts['eventStatus'] = 'https://schema.org/EventCancelled'
        self.assertEqual(parse_cair(body(), NOW), [])

    def test_discovery_does_not_follow_calendar_exports(self):
        calls = []
        def read(url):
            calls.append(url)
            return '<p>No upcoming events</p><a href="https://cair-nj.org/events/?ical=1">Export</a>'
        self.assertEqual(fetch_calendar('cair-nj', NOW, read), [])
        self.assertEqual(calls, ['https://cair-nj.org/events/'])


if __name__ == '__main__':
    unittest.main()
