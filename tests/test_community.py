import json
import unittest
from datetime import datetime, timezone

from community_sources import (BASE, PROGRAMS, DISCOVERY_PAGES, parse_program,
                               parse_hedges, parse_freehaven, discover_programs)

NOW = datetime(2026, 11, 29, 7, tzinfo=timezone.utc)
TITLE = 'Children Around The Prophet (PBUH) – Weekly MCMC Program'
URL = BASE + '/event/event-2efskc'


def page(data):
    return '<script id="vike_pageContext" type="application/json">' + json.dumps({'data': data}) + '</script>'


def program(title=TITLE):
    rule = PROGRAMS[title]
    address = None
    if not rule.get('online'):
        if rule['city']=='Fords':
            address=dict(formatted_address='15 S 2nd St, Woodbridge Township NJ, 08863',
                         display_label='Muslim Community of New Jersey Masjid',lat=40.5298305,lng=-74.3151899)
        else:
            address=dict(formatted_address='1000 Hoes Lane, Piscataway NJ, 8854',
                         display_label='Muslim Center of Middlesex County',lat=40.5296791,lng=-74.4681556)
        address['timeZone']='America/New_York'
    anchor = rule['anchor'] + 'T%02d:%02d' % rule['clock']
    return {'title': title, 'status': 'published', 'visibility': 'public', 'address':address,
            'related': {'url': rule['organizer']}, 'body': ' '.join(rule['evidence']),
            'props': {'timeZone': 'America/New_York', 'scheduleStatus': [],
                      'presence': 'online' if rule.get('online') else 'physical',
                      'schedule': [{'rule': {'dtstart': anchor}, 'timeZone': 'America/New_York',
                                    'dates': [{'dt': '2026-12-06T18:30:00Z', 'duration': 30}]}]}}


class CommunityTests(unittest.TestCase):
    def test_explicit_occurrence_timezone_and_minimal_fields(self):
        node = program()
        node['attendees'] = ['Never copy']
        row, = parse_program(page({'node': node}), URL, NOW)
        self.assertEqual((row['start'], row['time']), ('2026-12-06', '1:30 PM–2:00 PM'))
        self.assertEqual(row['city'], 'Piscataway')
        self.assertEqual(row['coords'], [40.5297205, -74.4681158])
        self.assertNotIn('attendees', row)
        self.assertNotIn('body', row)

    def test_explicit_dates_only_window_and_season_expiry(self):
        node = program()
        dates = node['props']['schedule'][0]['dates']
        dates.extend([{'dt': '2026-11-22T18:30:00Z', 'duration': 30},
                      {'dt': '2027-02-07T18:30:00Z', 'duration': 30}])
        self.assertEqual(len(parse_program(page({'node': node}), URL, NOW)), 1)
        self.assertEqual(parse_program(page({'node': node}), URL,
                                      datetime(2027, 2, 1, tzinfo=timezone.utc)), [])

    def test_local_series_anchor_requires_matching_zones_and_reviewed_clock(self):
        node = program()
        schedule = node['props']['schedule'][0]
        schedule['timeZone'] = 'America/New_York'
        schedule['rule']['dtstart'] = '2026-10-18T13:30'
        row, = parse_program(page({'node': node}), URL, NOW)
        self.assertEqual(row['start'], '2026-12-06')
        for zone, start in [(None, '2026-10-18T13:30'),
                            ('America/Chicago', '2026-10-18T13:30'),
                            ('America/Chicago', '2026-10-18T17:30:00Z'),
                            ('America/New_York', '2026-10-18T14:30'),
                            ('America/New_York', '2026-10-11T13:30'),
                            ('America/New_York', '2026-10-18')]:
            schedule['timeZone'] = zone
            schedule['rule']['dtstart'] = start
            with self.subTest(zone=zone, start=start), self.assertRaises(ValueError):
                parse_program(page({'node': node}), URL, NOW)

    def test_local_series_anchor_never_supplies_occurrence_timezone(self):
        node = program()
        schedule = node['props']['schedule'][0]
        schedule['timeZone'] = 'America/New_York'
        schedule['rule']['dtstart'] = '2026-10-18T13:30'
        schedule['dates'][0]['dt'] = '2026-12-06T13:30'
        with self.assertRaisesRegex(ValueError, 'occurrence timezone'):
            parse_program(page({'node': node}), URL, NOW)

    def test_old_season_timezone_or_disagreement_fails_closed(self):
        for change in ('old-anchor', 'wrong-weekday', 'wrong-time', 'no-zone'):
            node = program()
            schedule = node['props']['schedule'][0]
            if change == 'old-anchor':
                schedule['rule']['dtstart'] = '2024-10-18T16:00:00Z'
            else:
                schedule['dates'][0]['dt'] = {
                    'wrong-weekday': '2026-12-07T18:30:00Z',
                    'wrong-time': '2026-12-06T19:30:00Z',
                    'no-zone': '2026-12-06T13:30:00'}[change]
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_program(page({'node': node}), URL, NOW)

    def test_cancellation_and_nonpublic_remove_program(self):
        for update in ({'body': 'Cancelled'}, {'visibility': 'private'}, {'status': 'draft'}):
            node = program()
            node.update(update)
            self.assertEqual(parse_program(page({'node': node}), URL, NOW), [])

    def test_online_program_has_no_physical_location(self):
        title = "Taleem ul Qur'an – Tafsir Surah Maidah"
        node = program(title)
        node['props']['schedule'][0]['dates'] = [{'dt': '2026-12-02T15:30:00Z', 'duration': 90}]
        row, = parse_program(page({'node': node}), BASE + '/event/event-b7hhwt', NOW)
        self.assertEqual((row['kind'], row['state'], row['city']), ('online', '', ''))
        self.assertEqual(row['time'], '10:30 AM–12:00 PM')
        self.assertIsNone(row['coords'])

    def test_discovery_accepts_new_url_for_reviewed_program_only(self):
        reads = []
        def read(url):
            reads.append(url)
            if url in {BASE + p for p in DISCOVERY_PAGES}:
                return page({'events': [{'title': TITLE, 'url': '/event/reviewed-new-url'},
                                        {'title': 'Ramadan Qiyam 2024', 'url': '/event/phantom'},
                                        {'title': TITLE, 'url': 'https://unreviewed.invalid/event'}]})
            if url.endswith('/reviewed-new-url'):
                return page({'node': program()})
            node = program()
            node['status'] = 'cancelled'
            return page({'node': node})
        row, = discover_programs(NOW, read)
        self.assertTrue(row['url'].endswith('/reviewed-new-url'))
        self.assertEqual(len(reads), len(DISCOVERY_PAGES) + len(PROGRAMS))
        self.assertFalse(any('phantom' in u or 'unreviewed' in u for u in reads))

    def test_unknown_markup_is_outage_not_empty_success(self):
        with self.assertRaises(ValueError):
            discover_programs(NOW, lambda _: '<p>Access denied</p>')
        with self.assertRaises(ValueError):
            parse_program(page({'node': dict(program(), related={'url': '/p/other'})}), URL, NOW)

    def test_mcmc_announcement_requires_exact_public_facts(self):
        body = ('Chris Hedges Talk and book signing / Requiem for Gaza '
                'MCMC Community Development Committee / Civic Engagement '
                'December 12, 2026 at 8:30 pm MCMC Cafeteria https://mcmcnj.org/GazaBookTalk')
        row, = parse_hedges(body, NOW)
        self.assertEqual((row['start'], row['time']), ('2026-12-12', '8:30 PM'))
        self.assertEqual(row['url'], 'https://mcmcnj.org/GazaBookTalk')
        self.assertEqual(row['coords'], [40.5297205, -74.4681158])
        self.assertEqual(parse_hedges(body + ' Cancelled', NOW), [])
        self.assertEqual(parse_hedges(body, datetime(2026, 12, 13, 12, tzinfo=timezone.utc)), [])
        with self.assertRaises(ValueError):
            parse_hedges(body.replace('8:30 pm', '7:00 pm'), NOW)

    def test_freehaven_combines_childcare_without_duplicate_event(self):
        dinner = {'status': 'published', 'visibility': 'public', 'related': {'url': '/p/masjid-freehaven'}, 'body':
                  '25th Anniversary Celebration December 27, 2026 3:00 PM – 7:00 PM '
                  'Wayne Bryant Community Center 323 E Charleston Ave Lawnside, NJ'}
        care = {'status': 'published', 'visibility': 'public', 'related': {'url': '/p/masjid-freehaven'}, 'body':
                'December 27, 2026 2:30 PM – 7:30 PM 280 Ashland Ave children ages 3–12 '
                'toilet-independent Pre-Registration Is Required'}
        row, = parse_freehaven(page({'node': dinner}), page({'node': care}), NOW)
        self.assertEqual(row['city'], 'Lawnside')
        self.assertIn('childcare', row['note'])
        care['body'] += ' cancelled'
        row, = parse_freehaven(page({'node': dinner}), page({'node': care}), NOW)
        self.assertNotIn('childcare', row['note'])
        row, = parse_freehaven(page({'node': dinner}), page({'node': {'visibility': 'private'}}), NOW)
        self.assertNotIn('childcare', row['note'])
        dinner['body'] += ' cancelled'
        self.assertEqual(parse_freehaven(page({'node': dinner}), page({'node': care}), NOW), [])

    def test_withdrawn_freehaven_post_is_removed(self):
        node = {'related': {'url': '/p/masjid-freehaven'}, 'status': 'published', 'visibility': 'private'}
        self.assertEqual(parse_freehaven(page({'node': node}), page({'node': node}), NOW), [])


if __name__ == '__main__':
    unittest.main()
