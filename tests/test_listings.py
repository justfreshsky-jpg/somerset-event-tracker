import json
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from listing_sources import parse_listing, fetch_listing, parse_ummah

NOW = datetime(2026, 11, 29, 7, tzinfo=timezone.utc)
URL = 'https://www.eventbrite.com/e/example'


def fixture(**updates):
    item = {'@type': 'Event', 'name': 'Quran study', 'eventStatus': 'https://schema.org/EventScheduled',
            'startDate': '2026-12-02T00:30:00Z', 'endDate': '2026-12-02T01:00:00Z',
            'organizer': {'name': 'Islamic Center of Morris County'},
            'location': {'address': {'addressRegion': 'NJ', 'addressCountry': 'US',
                                    'addressLocality': 'Rockaway', 'streetAddress': '1 Mannino Drive'}}}
    item.update(updates)
    return '<script type="application/ld+json">' + json.dumps({'@graph': [item]}) + '</script>'


class ListingTests(unittest.TestCase):
    def test_icmc_discovers_new_organizer_cards(self):
        new = 'https://www.eventbrite.com/e/new-program-tickets-1234567890'
        seen = []
        def read(url):
            seen.append(url)
            return '<a href="' + new + '">New program</a>' if '/o/' in url else fixture()
        with patch('listing_sources.ICMC_URLS', []):
            rows = fetch_listing('icmc-listings', NOW, read)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['url'], new)
        self.assertEqual(rows[0]['kind'], 'local')
        self.assertIn(new, seen)

    def test_timezone_venue_and_public_fields(self):
        row, = parse_listing(fixture(description='Private attendee detail'), 'icmc-listings', URL, NOW)
        self.assertEqual((row['start'], row['time'], row['city']), ('2026-12-01', '7:30 PM', 'Rockaway'))
        self.assertNotIn('description', row)
        self.assertIsNone(row['coords'])

    def test_postponed_and_past_are_removed(self):
        self.assertEqual(parse_listing(fixture(eventStatus='https://schema.org/EventPostponed'), 'icmc-listings', URL, NOW), [])
        self.assertEqual(parse_listing(fixture(startDate='2026-11-01T12:00:00-05:00', endDate='2026-11-01T13:00:00-05:00'), 'icmc-listings', URL, NOW), [])

    def test_missing_timezone_and_changed_organizer_fail(self):
        for change in ({'startDate': '2026-12-02T12:00:00'}, {'organizer': {'name': 'Other'}}):
            with self.assertRaises(ValueError):
                parse_listing(fixture(**change), 'icmc-listings', URL, NOW)

    def test_online_requires_explicit_text(self):
        with self.assertRaises(ValueError):
            parse_listing(fixture(), 'iltdp-online', URL, NOW)
        row, = parse_listing(fixture() + '<p>Location: Online via Zoom</p>', 'iltdp-online', URL, NOW)
        self.assertEqual(row['kind'], 'online')
        self.assertIsNone(row['coords'])
        self.assertEqual(row['city'], '')

    def test_mcnj_uses_only_explicit_season_dates_and_prayer_time(self):
        body = fixture(description='Sundays after Maghrib at MCNJ', location={'address': {
            'addressRegion': 'NJ', 'addressCountry': 'US', 'addressLocality': 'Woodbridge Township',
            'streetAddress': '15 S 2nd St'}, 'geo': {'latitude': 40.5298305, 'longitude': -74.3151899}})
        body += '<script>{"dt":"2026-12-06T21:30:00Z"},{"dt":"2027-01-03T21:30:00Z"}</script>'
        row, = parse_listing(body, 'mcnj-community', URL, NOW)
        self.assertEqual(row['start'], '2026-12-06')
        self.assertIn('After Maghrib', row['time'])

    def test_alfalah_cancellation_and_expiry(self):
        body = 'AN EVENING OF REFLECTION WITH IMAM SIRAJ WAHHAJ November 29, 2026 2:30 PM 881 RTE 206, Bridgewater, NJ'
        self.assertEqual(len(fetch_listing('alfalah-community', NOW, lambda _: body)), 1)
        self.assertEqual(fetch_listing('alfalah-community', NOW, lambda _: body + ' cancelled'), [])
        self.assertEqual(fetch_listing('alfalah-community', datetime(2026, 11, 30, 12, tzinfo=timezone.utc), lambda _: body), [])


class UmmahDiscoveryTests(unittest.TestCase):
    def test_new_items_are_discovered_without_copying_attendees(self):
        item = {'@type': 'Event', 'name': 'New community program', 'eventStatus': 'https://schema.org/EventScheduled',
                'startDate': '2026-12-01T19:00:00-05:00', 'endDate': '2026-12-01',
                'location': {'@type': 'VirtualLocation'}, 'organizer': {'name': 'The Preservers'},
                'url': 'https://ummahapp.io/events/abcdef-1234', 'attendee': {'name': 'Do not copy'}}
        def body(value):
            return '<script type="application/ld+json">'+json.dumps({'@type':'ItemList','itemListElement':[{'item':value}]})+'</script>'
        row, = parse_ummah(body(item), NOW)
        self.assertEqual(row['url'], item['url'])
        self.assertEqual(row['kind'], 'online')
        self.assertNotIn('attendee', row)
        self.assertEqual(parse_ummah(body(dict(item, organizer={'name':'Unreviewed overseas host'})), NOW), [])
        self.assertEqual(parse_ummah(body(dict(item, eventStatus='https://schema.org/EventPostponed')), NOW), [])
