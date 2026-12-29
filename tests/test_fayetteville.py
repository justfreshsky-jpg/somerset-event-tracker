"""Organizer clocks must agree with their dated occurrence, including on fallback."""
import json
import unittest

import cloud_discovery as cloud
import discovery
import refresh

HOST = 'fayettevillemasjidnc.com'
HOME = 'https://' + HOST + '/'
LINK = HOME + 'event/study/?mc_id=123'
PROFILE = dict(id='example', name='Example', official_host=HOST, tz='America/New_York')
PLACE = {'@type': 'Place', 'name': 'Example Hall',
         'address': {'addressLocality': 'Fayetteville', 'addressRegion': 'NC', 'addressCountry': 'US'}}


def page(day='2027-01-02', start='06:30', end='10:00', marker='06-30', link=LINK,
         place=PLACE, offset='+00:00', detail=False):
    event = dict(name='Study', url=LINK, location=place,
                 startDate=day+'T'+start+':00'+offset, endDate=day+'T'+end+':00'+offset)
    event['@type'] = 'Event'
    stamp = day.replace('-', '')
    markup = (f'<td id="calendar-{day}"><article class="mc-start-{marker}">'
              f'<a href="{link}">Study</a></article></td>')
    if detail:
        dates = f'{stamp}T{marker.replace("-", "")}00/{stamp}T{end.replace(":", "")}00'
        markup = (f'<a href="https://www.google.com/calendar/render?action=TEMPLATE&#38;dates={dates}'
                  f'&#38;sprop=website:{link}&#38;sprop=name:ICF">Calendar</a>')
    return markup + '<script type="application/ld+json">' + json.dumps(event) + '</script>'


class FayettevilleTest(unittest.TestCase):
    def test_local_clock_in_winter_and_summer_both_views(self):
        for day, suffix in [('2027-01-02', '-05:00'), ('2027-07-03', '-04:00')]:
            for detail in (False, True):
                body = page(day=day, detail=detail)
                event, = cloud.event_objects(body, PROFILE)
                self.assertEqual(event['startDate'], day+'T06:30:00'+suffix)
                self.assertEqual(event['endDate'], day+'T10:00:00'+suffix)
                row, = cloud.event_records(HOME, HOME, LINK, body, PROFILE)
                self.assertEqual(row['time'], '6:30 AM')
                self.assertIsNotNone(cloud.structured_evidence(body, row, events=[event]))

    def test_no_guess_when_occurrence_or_clock_conflicts(self):
        for detail in (False, True):
            for kwargs in [dict(marker='06-31'), dict(link=LINK+'4'),
                           dict(day='2027-03-14', start='02:30', marker='02-30'),
                           dict(day='2027-11-07', start='01:30', marker='01-30')]:
                self.assertEqual(cloud.event_objects(page(detail=detail, **kwargs), PROFILE), [])

    def test_no_double_shift_or_cross_organizer_change(self):
        local = page(offset='-05:00')
        self.assertEqual(cloud.event_objects(local, PROFILE)[0]['startDate'], '2027-01-02T06:30:00-05:00')
        other = dict(PROFILE, official_host='example.org')
        self.assertEqual(cloud.event_objects(page(), other)[0]['startDate'], '2027-01-02T06:30:00+00:00')
        utc = page(start='11:30', end='15:00')
        self.assertEqual(cloud.event_records(HOME, HOME, LINK, utc, PROFILE)[0]['time'], '6:30 AM')

    def test_wrong_day_or_missing_clock_is_not_corroboration(self):
        for body in (page().replace('10:00:00+00:00', '10:00:00-05:00'),
                     page().replace('calendar-2027-01-02', 'calendar-2027-01-09'),
                     page().replace('mc-start-', 'missing-'), page(detail=True).replace('T100000', 'T103000')):
            self.assertEqual(cloud.event_objects(body, PROFILE), [])

    def test_relative_and_www_clock_and_normalized_virtual_venue(self):
        for prefix in ('/', 'https://www.'+HOST+'/'):
            body = page().replace(HOME, prefix)
            event, = cloud.event_objects(body, PROFILE)
            self.assertEqual(event['startDate'], '2027-01-02T06:30:00-05:00')
            virtual = page(place=[{'@type': 'https://schema.org/VirtualLocation', 'url': LINK}])
            self.assertEqual(cloud.event_objects(virtual.replace(HOME, prefix), PROFILE), [])
            self.assertEqual(cloud.event_objects(virtual, PROFILE), [])

    def test_no_online_claim_for_missing_venue_in_new_or_previous_catalog(self):
        body = page(place={'@type': 'VirtualLocation', 'url': LINK})
        self.assertEqual(cloud.event_records(HOME, HOME, LINK, body, PROFILE), [])
        checked = '2026-12-29T09:08:00+00:00'
        row = dict(id='daily-discovery:example', source_url=HOME, identity_url=HOME, url=LINK, evidence_url=LINK, organizer='Example',
                   registry_id='example', title='Study', time='1:30 AM', kind='online', state='', city='',
                   coords=None, tz=PROFILE['tz'], venue='Online', start='2027-01-02', end='2027-01-02',
                   status='scheduled', provenance=discovery.PROVENANCE, checked=checked,
                   verified_at=checked, expires_at='2027-01-03T00:00:00+00:00')
        self.assertIsNone(refresh.normalize(row, discovery.SOURCE, checked))
        self.assertIsNone(refresh.normalize(dict(row, url=LINK.replace(HOST, 'www.'+HOST)),
                                            discovery.SOURCE, checked))
        for key in discovery.URL_FIELDS:
            row[key] = row[key].replace(HOST, 'example.org')
        self.assertEqual(refresh.normalize(row, discovery.SOURCE, checked)['time'], '1:30 AM')
