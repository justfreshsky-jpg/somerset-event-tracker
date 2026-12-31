"""Offline regressions for multi-site names and event-page wall clocks."""
from datetime import datetime, timezone
import json
import unittest

import cloud_discovery as cloud
import refresh


def item(**values):
    row = dict(source_url='https://isccpa.org/', url='https://isccpa.org/event/class',
               evidence_url='https://isccpa.org/events/?ical=1', identity_url='https://isccpa.org/',
               source_id='daily-discovery', id='daily-discovery:example', registry_id='example',
               title='Class', start='2027-01-03', end='2027-01-03', time='4:30 AM', tz='America/New_York',
               venue='1001 Pottstown Pike', city='West Chester', state='PA', kind='local',
               organizer='ISCC', status='scheduled', coords=None, provenance=cloud.d.PROVENANCE,
               verified_at='2026-12-30T12:00:00+00:00', checked='2026-12-30T12:00:00+00:00',
               expires_at='2027-01-04T05:00:00+00:00')
    return dict(row, **values)


def detail(day='2027-01-03', shown='January 3, 2027', first='09:30', last='17:00'):
    event = {'@type': 'Event', 'name': 'Class', 'url': item()['url']+'/',
             'startDate': day+'T'+first+':00+00:00', 'endDate': day+'T'+last+':00+00:00',
             'eventStatus': 'https://schema.org/EventScheduled',
             'location': {'@type':'Place', 'address': {'streetAddress':'1001 Pottstown Pike',
                          'addressLocality':'West Chester', 'addressRegion':'PA','addressCountry':'US'}}}
    return (f'Class {shown} @ 9:30 am - 5:00 pm Details Date: {shown} Time: 9:30 am - 5:00 pm '
            '<script type="application/ld+json">' + json.dumps(event) + '</script>')


class VenueClocks(unittest.TestCase):
    def test_other_campuses(self):
        for host, city, street, label in [
                ('wvmuslim.org','Cupertino','20125 Bollinger Rd.', 'WVMA · Cupertino Islamic Center'),
                ('wvmuslim.org','Los Gatos','16769 Farley Road','WVMA · Los Gatos Islamic Center'),
                ('icfbayarea.com','Fremont','4039 Irvington Avenue','ICF Irvington'),
                ('icfbayarea.com','Fremont','42472 Albrae St','ICF Masjid Zakariya')]:
            row = item(source_url='https://'+host+'/', state='CA', city=city, venue=street)
            self.assertEqual(refresh.campus_label(row), label)
            self.assertNotEqual(refresh.campus_label(dict(row,city='Unknown')),label)

    def test_conflicting_street_never_routes_to_either_number(self):
        row = item(source_url='https://icfbayarea.com/', state='CA', city='Fremont',
                   venue='42412 Albrae St', coords=[37.53,-121.96], url='https://icfbayarea.com/event/class')
        result = refresh.normalize(row,cloud.d.SOURCE,row['checked'])
        self.assertIsNone(result['coords'])
        self.assertNotIn('424',result['venue'])
        self.assertEqual(result['url'],row['url'])
        self.assertEqual(refresh.normalize(result,cloud.d.SOURCE,row['checked']), result)

    def test_visible_pa_clocks_and_real_utc_both_seasons(self):
        for day, shown, time, start, end in [('2027-01-03','January 3, 2027','4:30 AM','09:30','17:00'),
                                             ('2027-07-03','July 3, 2027','5:30 AM','09:30','17:00'),
                                             ('2027-01-03','January 3, 2027','9:30 AM','14:30','22:00')]:
            row = item(start=day,end=day,time=time)
            self.assertEqual(cloud.iscc_time(row,detail(day,shown,start,end)), '9:30 AM – 5:00 PM')

    def test_hold_conflicts(self):
        for before, after in [('Class','Other'),('9:30 am','10:30 am'),('1001','2001'),('January 3','January 4'),
                              ('EventScheduled','EventCancelled'),('event/class','event/other'),('5:00 pm','6:00 pm')]:
            with self.subTest(before=before), self.assertRaises(ValueError):
                cloud.iscc_time(item(),detail().replace(before,after))

    def test_legacy_clocks(self):
        row = item()
        result = refresh.normalize(row,cloud.d.SOURCE,row['checked'])
        self.assertEqual(result['time'],cloud.UNKNOWN_TIME)
        self.assertEqual(result['expires_at'],row['expires_at'])
        other = dict(row, source_url='https://other.example.org/')
        self.assertEqual(refresh.normalize(other,cloud.d.SOURCE,row['checked'])['time'],row['time'])

    def test_export_verification_requires_matching_detail_and_same_end(self):
        from unittest.mock import patch
        profile = dict(name='Islamic Society of Chester County', official_host='isccpa.org',
                       id='example', _directory_profile=True, city='West Chester', state='PA',
                       address='1001 Pottstown Pike, West Chester, PA 19380', coords=[40, -75.6],
                       tz='America/New_York', identity_url=item()['identity_url'])
        body = '\n'.join(['BEGIN:VCALENDAR','BEGIN:VEVENT','SUMMARY:Class',
                          'DTSTART;TZID=UTC:20270103T093000','DTEND;TZID=UTC:20270103T170000',
                          'LOCATION:1001 Pottstown Pike, West Chester, PA 19380, United States',
                          'URL:'+item()['url']+'/', 'END:VEVENT','END:VCALENDAR'])
        base = item()
        row, = cloud.event_records(base['source_url'], base['identity_url'],base['evidence_url'],body,profile)
        pages = {base['identity_url']:'<p>'+profile['name']+'</p>',base['evidence_url']:body,base['url']:detail()}
        now = datetime(2026,12,30,12,tzinfo=timezone.utc)
        with patch.object(cloud,'reviewed_identity',return_value=profile):
            event, = cloud.verify(row,now,pages.__getitem__)
            self.assertEqual(event['time'],'9:30 AM – 5:00 PM')
            pages[base['evidence_url']] = body.replace('T170000','T180000')
            with self.assertRaises(ValueError):
                cloud.verify(row,now,pages.__getitem__)

    def test_restriction_on_detail_only_is_binding(self):
        with self.assertRaisesRegex(ValueError, 'Restricted announcement'):
            cloud.iscc_time(item(), detail() + '<p>Members only</p>')
