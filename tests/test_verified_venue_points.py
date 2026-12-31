"""Exact venue points for approved events. No network or private directory reads."""
from datetime import datetime, timezone
import json
from unittest import TestCase
from unittest.mock import patch

from listing_sources import parse_listing
from venue_points import enrich


TICKET = 'https://www.eventbrite.com/e/example-tickets-123456'
LAT = '<meta property="event:location:latitude" content="40.893733" data-next-head=""/>'
LON = '<meta property="event:location:longitude" content="-74.5199908" data-next-head=""/>'


def ticket(meta=LAT + LON, count=1, geo=None, ticket_url=TICKET, **updates):
    address = dict(addressLocality='Rockaway', addressRegion='NJ', addressCountry='US',
                   streetAddress='1 Mannino Drive, Rockaway, NJ 07866')
    address.update(updates)
    event = dict(url=ticket_url, name='Example', startDate='2027-01-02T14:00:00Z', endDate='2027-01-02T16:00:00Z',
                 eventStatus='EventScheduled', organizer=dict(name='Islamic Center of Morris County'),
                 location=dict(address=address, geo=geo))
    event['@type'] = 'Event'
    body = '<head>' + meta + '</head><script type="application/ld+json">' + json.dumps([event]*count) + '</script>'
    return parse_listing(body, 'icmc-listings', TICKET, datetime(2026, 12, 31, tzinfo=timezone.utc))


def discovery(organizer, url, venue, city, state):
    return dict(source_id='daily-discovery', organizer_id=organizer, source_url=url, identity_url=url, url=url,
                kind='local', venue=venue, city=city, state=state, coords=None)


WVMA = discovery('directory-6625a49afb14e9c33227', 'https://wvmuslim.org/',
                 '20125 Bollinger Rd.', 'Cupertino', 'CA')
POINT = [37.310932, -122.025662]


class VerifiedVenues(TestCase):
    def test_icmc_event_meta_requires_one_event_and_exact_reviewed_site(self):
        self.assertEqual(ticket()[0]['coords'], [40.893733, -74.5199908])
        for changed in (dict(streetAddress='2 Mannino Drive, Rockaway, NJ 07866'),
                        dict(streetAddress='1 Mannino Drive, Rockaway, NJ 07920'),
                        dict(addressLocality='Dover'), dict(count=2), dict(meta=LAT),
                        dict(postalCode='07920'), dict(ticket_url=TICKET + '9'),
                        dict(meta=LAT + LON + LAT), dict(meta=LAT + LON.replace('-74.', '-75.')),
                        dict(meta=LAT.replace('40.893733', 'nan') + LON),
                        dict(geo=dict(latitude=40, longitude=-75))):
            with self.subTest(changed=changed):
                self.assertTrue(all(row['coords'] is None for row in ticket(**changed)))

    def test_city_points_require_exact_reviewed_event_and_census(self):
        cases = [(WVMA, [37.310594, -122.025499], POINT),
                 (discovery('directory-a441a7be2afb302d0eba', 'https://islamiccenter.com/',
                            '500 E. Colorado Blvd', 'Pasadena', 'CA'),
                  [34.145789, -118.139838], [34.145372, -118.140094]),
                 (discovery('almaghrib-new-jersey', 'https://www.almaghrib.org/events/new-jersey',
                            '445 Georges Road', 'North Brunswick Township', 'NJ'),
                  [40.473146, -74.449135], [40.473756, -74.449418])]
        for event, match, point in cases:
            for answer, expected in [(match, point), (None, None), ([40, -75], None)]:
                with self.subTest(venue=event['venue'], answer=answer):
                    row = dict(event)
                    enrich([row], [], [], lookup=lambda *a: answer)
                    self.assertEqual(row['coords'], expected)

    def test_venue_checks_do_not_reassign_or_change_other_events(self):
        changes = [dict(kind='online'), dict(venue='20126 Bollinger Rd.'),
                   dict(venue='20125 Bollinger Rd., Cupertino, CA 99999'),
                   dict(organizer_id='other'), dict(city='Saratoga'), dict(state='NJ'),
                   dict(source_url='https://other.example/'), dict(url='https://other.example/'),
                   dict(identity_url='https://other.example/'), dict(url='http://wvmuslim.org/'),
                   dict(coords=[40, -75]), dict(venue='Confirm venue with organizer')]
        rows = [dict(WVMA, **v) for v in changes]
        good = dict(WVMA)
        calls = []
        enrich([good, *rows], [], [], lookup=lambda *a: calls.append(a) or POINT)
        self.assertEqual(good['coords'], POINT)
        self.assertEqual(rows, [dict(WVMA, **v) for v in changes])
        self.assertEqual(len(calls), 1)

    def test_do_not_override_ambiguous_or_conflicting_inventory(self):
        entry = dict(city='Cupertino', state='CA', address='20125 Bollinger Rd.', coords=[37, -122])
        for rows in [[entry], [entry, entry], [dict(entry, coords=None)]]:
            event = dict(WVMA)
            enrich([event], [], rows, lookup=lambda *a: POINT)
            self.assertIsNone(event['coords'])


    def test_existing_directory_uses_the_request_budget_first(self):
        rows = [dict(city='Cupertino', state='CA', address=f'{i} Example Rd.', coords=POINT)
                for i in range(1, 13)]
        events = [dict(WVMA, venue=row['address']) for row in rows]
        calls = []
        reviewed = dict(WVMA)
        enrich([reviewed, *events], [], rows, lookup=lambda *a: calls.append(a) or POINT)
        self.assertEqual(len(calls), 12)
        self.assertTrue(all(e['coords'] == POINT for e in events))
        self.assertIsNone(reviewed['coords'])
        with patch('venue_points.time.monotonic', side_effect=[10, 29]):
            enrich([reviewed], [], [], lookup=lambda *a: self.fail())
        self.assertIsNone(reviewed['coords'])

    def test_repeated_address_costs_one_lookup_and_failures_stay_missing(self):
        for answer in [POINT, None]:
            calls = []
            def lookup(*args):
                calls.append(args)
                if answer is None:
                    raise TimeoutError()
                return answer
            events = [dict(WVMA) for _ in range(4)]
            enrich(events, [], [], lookup=lookup)
            self.assertEqual(len(calls), 1)
            self.assertTrue(all(e['coords'] == answer for e in events))
