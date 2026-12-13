"""Synthetic organizer evidence only. No network, messages or production state."""
import json
import unittest
from unittest.mock import patch

import cloud_collect as collector
import cloud_discovery as cloud
import event_formats as formats

HOME = 'https://example.org/'
INDEX = HOME + 'events'
PROFILE = dict(_directory_profile=True, id='fixture', name='Example Center',
               address='12 Main Street, Edison, NJ 08817, US', city='Edison', state='NJ',
               tz='America/New_York', coords=[40.5, -74.4])
EVENT = {'@type': 'https://schema.org/EducationEvent', 'name': 'Family workshop',
         'startDate': '2026-12-29T14:00:00-05:00', 'url': '/event/family',
         'location': 'Example Center, 12 Main St., Edison, New Jersey 08817, USA'}


def page(*events):
    return '<script type = "application/ld+json; charset=utf-8">' + json.dumps(
        {'mainEntity': {'@graph': list(events)}}) + '</script>'


class Announcements(unittest.TestCase):
    def test_malformed_neighbors_do_not_hide_good_evidence_or_change_its_link(self):
        body = page(dict(EVENT, name='A'*170), dict(EVENT, name='Bad link', url='http://example.org/'),
                    dict(EVENT, name='Other', url={'@id': 'broken'}), EVENT)
        rows = cloud.event_records(HOME, HOME, INDEX, body, PROFILE)
        with patch.object(cloud, 'reviewed_identity', return_value=PROFILE), \
                patch.object(cloud, 'structured_candidates', return_value=rows):
            accepted, rejected, unreadable = cloud.expand_observation(({'source_url': HOME, 'url': INDEX}, 1))
            self.assertEqual((len(accepted), rejected, unreadable), (1, 1, set()))
            item = accepted[0][0]
            self.assertEqual(item['url'], HOME+'event/family')
            self.assertIn(EVENT['name'], cloud.structured_evidence(body, item))
            self.assertEqual(cloud.official_coordinates(body, item, PROFILE), PROFILE['coords'])
            for invalid in (dict(EVENT, url='http://example.org/'),
                            dict(EVENT, eventStatus='https://schema.org/EventCancelled')):
                with self.assertRaises(ValueError):
                    cloud.structured_evidence(page(EVENT, invalid), item)

    def test_exact_string_and_structured_venue_only(self):
        for old, new in [('12 Main', '112 Main'), ('08817','08818'), ('New Jersey','New York'),
                         ('USA','Canada'), ('Edison','Edison North')]:
            event = dict(EVENT, location=EVENT['location'].replace(old,new))
            self.assertEqual(formats.normalize_location(event, PROFILE), event)
        address = dict(streetAddress='12 Main St.', addressLocality='Edison', addressRegion='New Jersey')
        def normalized(**changes):
            obj = dict(EVENT, location={'address':dict(address, **changes)})
            return formats.normalize_location(obj, PROFILE)['location']['address']
        self.assertEqual(normalized()['addressCountry'], 'US')
        self.assertNotIn('addressCountry', normalized(streetAddress='112 Main Street'))
        self.assertNotIn('addressCountry', normalized(addressRegion='NY'))
        self.assertEqual(normalized(addressCountry='CA')['addressCountry'], 'CA')

    def test_calendar_room_label_requires_exact_reviewed_address(self):
        address = '12 Main St., Edison, NJ, 08817, United States'
        for label in ('Activity Hall', 'Community Center (CC)', 'East Courtyard', 'CC'):
            row = dict(EVENT, location={'@type': 'Place', 'address': label + ', ' + address})
            place = formats.normalize_location(row, PROFILE)['location']
            self.assertEqual(place['address']['streetAddress'], '12 Main Street')
        for raw in ('112 Other St, ' + address, 'Online, ' + address, 'Moved, ' + address,
                    'Hall, ' + address.replace('08817', '08818'), 'Hall, 112 Main St., Edison, NJ',
                    'Hall, ' + address.replace('Edison', 'Newark'), 'Hall, 12 Main Street'):
            row = dict(EVENT, location={'@type': 'Place', 'address': raw})
            self.assertEqual(formats.normalize_location(row, PROFILE), row)

    def test_repeated_attendees_and_alarm_do_not_override_calendar_facts(self):
        body = '\n'.join(['BEGIN:VCALENDAR', 'BEGIN:VEVENT', 'SUMMARY:Family workshop',
                          'LOCATION:12 Main St, Edison, NJ', 'DTSTART:20261229T190000Z',
                          'ATTENDEE:first','ATTENDEE:second','BEGIN:VALARM','SUMMARY:Reminder',
                          'END:VALARM','END:VEVENT','END:VCALENDAR'])
        self.assertEqual(formats.events(body)[0]['name'], 'Family workshop')
        for duplicate in ('DTSTART:20261229T120000Z', 'RRULE:FREQ=WEEKLY', 'STATUS:CANCELLED\nSTATUS:CONFIRMED'):
            self.assertFalse(formats.events(body.replace('ATTENDEE:first', duplicate)))

    def test_extra_leads_follow_every_seed_and_obey_capacity(self):
        seeds = [HOME, 'https://other.example.org/']
        def fixture(url, deadline, defer):
            rows = [dict(source_url=url, url=url+str(i)) for i in range(6)]
            defer(lambda: rows[3:])
            return rows[:3]
        with patch.object(collector, 'scan', fixture):
            with patch.object(collector, 'MAX_CANDIDATES', 7):
                result = collector.collect(seeds, fixture)
                rows = collector.validate_result(result)['batch']['candidates']
                self.assertEqual([r['source_url'] for r in rows[:6]], seeds*3)
                self.assertTrue(rows[6]['url'].endswith('/3'))
            with patch.object(collector, 'MAX_BYTES', 5):
                self.assertEqual(len(collector.collect(seeds, fixture)['batch']['candidates']), 6)
            self.assertEqual(len(collector.collect(seeds, fixture, include_extra=False)['batch']['candidates']), 6)

    def test_real_collector_preserves_index_and_bounded_official_details(self):
        from unittest.mock import MagicMock
        pages = {HOME+'robots.txt': 'User-agent: *\nAllow: /',
                 HOME: '<html><body>Official community programs and announcements for families.'
                       '<a href="/events">Calendar</a></body></html>',
                 INDEX: '<html><body>Official calendar of community events and announcements.'
                        '<a href="https://elsewhere.example.org/event/wrong">Offsite</a>'
                        + ''.join(f'<a href="/event/{i}">Workshop</a>' for i in range(10))
                        + '</body></html>'}
        def read(request, **kwargs):
            response = MagicMock()
            response.geturl.return_value = request.full_url
            response.headers.get_content_charset.return_value = 'utf-8'
            response.read.side_effect = [pages[request.full_url].encode(), b'']
            return response
        with patch.object(cloud, 'public_host'), patch.object(collector, 'build_opener') as opener:
            opener.return_value.open.side_effect = read
            result = collector.validate_result(collector.collect([HOME]))
        urls = [row['url'] for row in result['batch']['candidates']]
        self.assertEqual(len(urls), 5)
        self.assertIn(INDEX, urls)
        self.assertIn(HOME, urls)
        self.assertTrue(all(url.startswith(HOME) for url in urls))

    def test_nationwide_primary_pass_always_precedes_extra_leads(self):
        def scan(url, deadline, defer):
            rows = [dict(source_url=url, url=url+str(i)) for i in range(5)]
            defer(lambda: rows[3:])
            return rows[:3]
        for size in (575, 3379, collector.MAX_SEEDS):
            hosts = [f'https://fixture-{i}.example.org/' for i in range(size)]
            with patch.object(collector, 'scan', scan):
                result = collector.validate_result(collector.collect(hosts, scan))
            rows = result['batch']['candidates']
            self.assertEqual([r['source_url'] for r in rows[:3*size]], hosts*3)
            self.assertEqual(len(rows), min(collector.MAX_CANDIDATES, 3*size + collector.EXTRA_DETAILS))
