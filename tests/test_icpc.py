"""A multi-campus organizer has one approved identity, but several venues."""
import json
import unittest

import cloud_discovery as cloud
import refresh

HOME = 'https://icpcnj.org/'
LINK = HOME + 'events/example'
PROFILE = dict(name='ICPC Masjid Younis', id='example', official_host='icpcnj.org',
               tz='America/New_York', _directory_profile=True, city='Prospect Park',
               address='190 Haledon Ave, Prospect Park, NJ 07508', state='NJ',
               _campuses=[dict(_directory_profile=True, city='Clifton', state='NJ',
                               address='259 Pershing Rd, Clifton, NJ 07013',
                               name='ICPC Clifton', coords=[40.86, -74.17])])


def page(day='2027-01-01', shown='Jan 01 2027', offset='-05:00', start='15', end='16',
         stamps='20270102T010000Z/20270102T023000Z', status='EventScheduled'):
    address = '259 Pershing Rd Clifton, NJ 07013'
    event = {'@type': 'Event', 'url': LINK, 'name': 'Workshop',
             'location': {'@type': 'Place', 'name': 'ICPC Clifton', 'address': address},
             'eventStatus': 'https://schema.org/' + status,
             'startDate': f'{day}T{start}:00:00{offset}', 'endDate': f'{day}T{end}:30:00{offset}'}
    return (f'<div class="mec-single-event-date">Date <span>{shown}</span></div>'
            '<div class="mec-single-event-time">Time <abbr>8:00 pm - 9:30 pm</abbr></div>'
            '<a href="https://calendar.google.com/calendar/render?action=TEMPLATE&amp;text=Workshop'
            f'&amp;dates={stamps}&amp;location=259+Pershing+Rd+Clifton%2C+NJ+07013">Calendar</a>'
            '<script type="application/ld+json">' + json.dumps(event) + '</script>')


class CampusTests(unittest.TestCase):
    def test_both_checks_follow_local_clock_and_calendar_including_summer(self):
        for body in [page(), page(start='20', end='21'),
                     page('2027-07-02', 'Jul 02 2027', '-04:00', '16', '17',
                          '20270703T000000Z/20270703T013000Z')]:
            row, = cloud.event_records(HOME, HOME, LINK, body, PROFILE)
            self.assertEqual(row['time'], '8:00 PM – 9:30 PM')
            self.assertEqual(row['organizer'], PROFILE['name'])
            events = cloud.event_objects(body, PROFILE)
            self.assertIsNotNone(cloud.structured_evidence(body, row, events=events))
            self.assertEqual(events[0]['location']['geo']['latitude'], 40.86)
            with self.assertRaises(ValueError):
                cloud.structured_evidence(body, dict(row, time='3:00 PM'), events=events)

    def test_conflicting_or_missing_evidence_is_not_a_clock(self):
        for old, new in [('8:00 pm', '7:00 pm'), ('Jan 01', 'Jan 02'), ('T023000', 'T033000'),
                         ('text=Workshop', 'text=Other'), ('259+Pershing', '260+Pershing'),
                         ('calendar.google.com', 'example.org'), ('T15:00', 'T14:00')]:
            with self.subTest(old=old):
                self.assertFalse(cloud.event_objects(page().replace(old, new), PROFILE))

    def test_cancellation_and_other_hosts(self):
        row, = cloud.event_records(HOME, HOME, LINK, page(), PROFILE)
        body = page(status='EventCancelled')
        self.assertTrue(cloud.confirmed_cancellation(body, row, events=cloud.event_objects(body, PROFILE)))
        other = dict(PROFILE, official_host='icpcnj.org.example.org')
        event, = cloud.event_objects(page(), other)
        self.assertIn('T15:00', event['startDate'])

    def test_display_name_needs_both_street_and_town(self):
        for city, street, expected in [
                ('Paterson', '152 Derrom Avenue', 'ICPC Paterson'),
                ('Clifton', '259 Pershing Rd', 'ICPC Clifton'),
                ('Prospect Park', '190 Haledon Ave', 'ICPC Masjid Younis'),
                ('Paterson', '259 Pershing Rd', 'Islamic Center of Passaic County (ICPC)')]:
            row = dict(organizer=PROFILE['name'], source_url=HOME, url=LINK, venue=street,
                       city=city, state='NJ', kind='local', time='8:00 PM – 9:30 PM')
            self.assertEqual(refresh.campus_label(row), expected)
            self.assertEqual(refresh.campus_label(dict(row, source_url=HOME+'x', state='NY')),
                             'Islamic Center of Passaic County (ICPC)')
            self.assertEqual(refresh.campus_label(dict(row, source_url='https://other.example.org/')),
                             PROFILE['name'])

    def test_snapshot_does_not_restore_the_bad_time_or_renew_the_event(self):
        row, = cloud.event_records(HOME, HOME, LINK, page(), PROFILE)
        verified = '2026-12-30T12:00:00+00:00'
        row.update(id='daily-discovery:example', registry_id='example', source_id='daily-discovery',
                   verified_at=verified, checked=verified, expires_at='2027-01-02T05:00:00+00:00',
                   status='scheduled', provenance=cloud.d.PROVENANCE, coords=[40.86, -74.17])
        for source_time, display in [('3:00 PM', cloud.UNKNOWN_TIME), (row['time'], row['time'])]:
            event = refresh.normalize(dict(row, time=source_time), cloud.d.SOURCE, verified)
            self.assertEqual((event['organizer'], event['time']), ('ICPC Clifton', display))
            for key in ('id', 'registry_id', 'url', 'source_url', 'coords', 'verified_at', 'expires_at'):
                self.assertEqual(event[key], row[key])
            self.assertEqual(refresh.normalize(event, cloud.d.SOURCE, verified), event)

    def test_resolved_detail_cannot_bypass_the_clock_check(self):
        for link in ('/events/example', ''):
            body = page().replace(LINK, link)
            row, = cloud.event_records(HOME, HOME, LINK, body, PROFILE)
            self.assertEqual(row['time'], '8:00 PM – 9:30 PM')
            self.assertFalse(cloud.event_records(HOME, HOME, LINK, body.replace('8:00 pm', '4:00 pm'), PROFILE))

    def test_cancelled_page_can_remove_calendar_button(self):
        row, = cloud.event_records(HOME, HOME, LINK, page(), PROFILE)
        body = page(status='EventCancelled').replace('calendar.google.com', 'example.org')
        events = cloud.event_objects(body, PROFILE)
        self.assertTrue(cloud.confirmed_cancellation(body, row, events=events))
        self.assertFalse(cloud.confirmed_cancellation(body, dict(row, time='2:00 PM'), events=events))
        with self.assertRaises(ValueError):
            cloud.structured_evidence(body, row, events=events)

    def test_relative_cancellation_still_needs_an_explicit_match(self):
        row, = cloud.event_records(HOME, HOME, LINK, page(), PROFILE)
        body = page(status='EventCancelled').replace('calendar.google.com', 'example.org')
        for link, confirmed in [('/events/example', True), ('/events/different', False), ('', False)]:
            detail = body.replace(LINK, link)
            events = cloud.event_objects(detail, PROFILE, page_url=LINK)
            self.assertEqual(cloud.confirmed_cancellation(detail, row, events=events), confirmed)
