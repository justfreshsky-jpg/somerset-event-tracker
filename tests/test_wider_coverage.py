"""Offline checks for directory leads, verified identity and multiple venues."""
import json
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

import cloud_discovery as cloud
import event_formats as formats
import venue_points as venues
from overture_places import postal_address
from website_leads import website_leads

NOW = datetime.now(timezone.utc)
HOME = 'https://vcic.org/'
BASE = dict(name='The Valley Community Islamic Centre Inc. (VCIC)', city='Edison', state='NJ',
            address='12 Main St, Edison, NJ 08817, US', coords=[40.5, -74.4],
            tz='America/New_York', official_url=HOME, candidate_id='one')
CAMPUS = dict(BASE, name='Valley Community Islamic Center (South Campus)', city='Trenton',
              address='35 Central Street, Trenton, NJ 08608, US', coords=[40.22, -74.76], candidate_id='two')


def grant():
    return dict(BASE, id='one', _directory_profile=True, identity_url=HOME, official_host='vcic.org',
                approval_state='approved', reviewed_at=(NOW-timedelta(days=1)).isoformat(),
                expires_at=(NOW+timedelta(days=60)).isoformat())


class WiderCoverage(TestCase):
    def test_retired_index_and_canonical_home_keep_one_seed(self):
        import dynamic_organizers
        import cloud_collect
        record = dict(grant(), source_urls=[HOME+'index.php',HOME])
        profile, = dynamic_organizers.profiles([record])
        self.assertEqual(profile['identity_url'], HOME)
        with patch('mosque_affiliations.REGISTRY', {'mosques':[profile]}), patch('mosque_affiliations.ORGANIZERS', []):
            self.assertEqual(cloud_collect.seeds(NOW), [HOME])
        other, = dynamic_organizers.profiles([dict(record,source_urls=[HOME+'campus/one',HOME])])
        self.assertEqual(other['identity_url'], HOME+'campus/one')

    def test_directory_alias_with_locality_can_confirm_only_an_approved_website(self):
        profile = grant()
        for title in ('VCIC | Edison, NJ', 'VCIC – Edison, New Jersey 08817'):
            self.assertFalse(cloud.organizer_named(profile, title))
            page = '<head><script>let s="</head>"</script><title>'+title+'</title></head><body>Home</body>'
            self.assertTrue(cloud.approved_home_title(profile, HOME, page))
            self.assertTrue(cloud.approved_home_title(profile, HOME, '\ufeff'+page))
            self.assertTrue(cloud.approved_home_title(profile, HOME, page.replace('<head>', '<head><noscript><style>body{}</style></noscript>')))
            self.assertEqual(cloud.approved_home_title(dict(profile,address='12 Main St, Edison NJ'), HOME, page),
                             '08817' not in title)
            extended = dict(profile, address='12 Main St, Edison NJ 08817-2233')
            self.assertTrue(cloud.approved_home_title(extended, HOME, '<title>VCIC Edison NJ 08817-2233</title>'))
            self.assertFalse(cloud.approved_home_title(extended, HOME, '<title>VCIC Edison NJ 08817-2234</title>'))
            for bad in (page.replace('<head>', '<head>&nbsp;'), page.replace('</title>', '</title\u00a0>'), '<head><script></ script><title>'+title+'</title></script></head>',
                        '<head><script><!--<script></script><title>'+title+'</title>--></script></head>',
                        '<head><script/><title>'+title+'</title></script></head>',
                        '<head><style/><title>'+title+'</title></style></head>',
                        page.replace('<head>', '<head>Welcome'), page.replace('<head>', '<head></br>'),
                        page.replace('</title>', '<!-- Site under construction --></title>')):
                self.assertFalse(cloud.approved_home_title(profile, HOME, bad))
            self.assertFalse(cloud.approved_home_title(profile, HOME, '<head><noscript><title>'+title+'</title></noscript></head>'))
            for changes in [dict(official_host='elsewhere.org'), dict(approval_state='hold'),
                            dict(_directory_profile=False), dict(name='Valley Center')]:
                self.assertFalse(cloud.approved_home_title(dict(profile, **changes), HOME, page))
        for body in ['VCIC', 'VCIC Edison NY', 'VCIC North Edison NJ', 'VCIC Edison NJ 08818',
                     'VCIC 10 Other Street Edison NJ', 'Speaker at VCIC Edison NJ']:
            self.assertFalse(cloud.organizer_named(profile, body))

    def test_verify_approved_home_title_separate_from_navigation(self):
        profile = grant()
        event = dict(name='Family evening', startDate=(NOW+timedelta(days=6)).isoformat(timespec='seconds'),
                     location=BASE['address'], url='/event/evening', **{'@type':'Event'})
        body = '<script type="application/ld+json">'+json.dumps(event)+'</script>'
        page = '<head><title>VCIC | Edison, NJ</title></head><body>Home</body>'+body
        with patch.object(cloud, 'reviewed_identity', return_value=profile):
            row, = cloud.event_records(HOME, HOME, HOME, body, profile)
            self.assertEqual(cloud.verify(row, NOW, lambda _: page)[0]['url'], HOME+'event/evening')
            for bad in ('<h1>VCIC | Edison, NJ</h1>'+body, page.replace('Edison', 'Newark'), page.replace('title>', 'h3>'),
                        '<head></head><body><svg><title>VCIC | Edison, NJ</title></svg>Home</body>'+body):
                with self.assertRaisesRegex(ValueError, 'Organizer identity'):
                    cloud.verify(row, NOW, lambda _: bad)

    def test_distinctive_aliases_and_complete_postal_host_acronym(self):
        profile = grant()
        self.assertTrue(cloud.organizer_named(profile, 'Valley Community Islamic Center'))
        self.assertTrue(cloud.organizer_named(profile, 'VCIC 12 Main St Edison NJ 08817'))
        self.assertFalse(cloud.organizer_named(profile, 'VCIC 12 Main St Edison NJ 08818'))
        self.assertFalse(cloud.organizer_named(dict(profile, official_host='other.org'), 'VCIC 12 Main St Edison NJ 08817'))
        self.assertFalse(cloud.organizer_named(profile, 'Islamic Center'))

    def test_only_explicit_same_host_identity_page(self):
        seen = []
        def fetch(url):
            seen.append(url)
            return 'Valley Community Islamic Center'
        links = ('<a href="https://elsewhere.org/about">About</a><a href="/about?token=bad">Bad</a>'
                 '<a href="/contact/">Contact</a><a href="/locations">Visit</a>')
        self.assertTrue(cloud.linked_identity(grant(), HOME, links, fetch))
        self.assertEqual(seen, [HOME+'contact'])
        self.assertFalse(cloud.linked_identity(grant(), HOME, '<a href="/other">News</a>', fetch))
        self.assertEqual(len(seen), 1)

    def test_larger_campus_search_requires_both_address_and_name(self):
        row = dict(BASE, official_url=None)
        place = dict(BASE, name='Valley Community Islamic Center', directory_url='https://www.wikidata.org/wiki/Q1',
                     coords=[40.502, -74.4], address='12 Main Street')
        self.assertEqual(website_leads([row], [place])['one']['url'], HOME)
        for changes in [dict(name='Another Site'), dict(address=''), dict(address='13 Main St'),
                        dict(coords=[40.51, -74.4]), dict(state='PA')]:
            self.assertFalse(website_leads([row], [dict(place, **changes)]))
        self.assertIsNone(website_leads([row], [place, dict(place, official_url='https://other.org/')])['one'])

    def test_overture_address_must_be_unique_and_us_based(self):
        parts = dict(country='US', freeform='12 Main Street', region='NJ')
        self.assertEqual(postal_address(dict(addresses=[parts])), ('12 Main Street','NJ'))
        for data in [[], [dict(parts,country='CA')], [parts, dict(parts,freeform='14 Other Rd')]]:
            self.assertEqual(postal_address(dict(addresses=data)), ('',''))

    def test_secondary_campus_requires_official_announcement_and_independent_match(self):
        profile = grant()
        rows = [BASE, CAMPUS]
        venues.attach_campuses([profile], rows, NOW)
        self.assertEqual(len(profile['_campuses']),1)
        event = dict(name='Family evening', startDate='2026-12-29T18:00:00-05:00',
                     location='Activities Hall, 35 Central St., Trenton, NJ 08608, USA',
                     url='/event/evening', **{'@type':'Event'})
        body = '<script type="application/ld+json">'+json.dumps(event)+'</script>'
        with patch.object(cloud, 'reviewed_identity', return_value=profile):
            row, = cloud.event_records(HOME, HOME, HOME, body, profile)
            self.assertIn(event['name'],cloud.structured_evidence(body, row))
            self.assertEqual(row['url'],HOME+'event/evening')
            self.assertEqual(cloud.official_coordinates(body, row, profile),CAMPUS['coords'])
        for bad in ['35 Central St, Trenton, NJ', '35 Central St, Trenton, NJ 08609',
                    '35 Central St, Newark, NJ 08608', '135 Central St, Trenton, NJ 08608']:
            self.assertEqual(formats.normalize_location(dict(event,location=bad),profile)['location'],bad)
        for r in [dict(CAMPUS, official_url='https://other.org/'), dict(CAMPUS, name='Other Center'),
                  dict(CAMPUS, tz='America/Chicago'), dict(CAMPUS, coords=None)]:
            venues.attach_campuses([profile], [BASE,r], NOW)
            self.assertNotIn('_campuses', profile)
        venues.attach_campuses([profile],[BASE,CAMPUS,CAMPUS],NOW)
        self.assertEqual(formats.normalize_location(event,profile),event)
        profile['_approval_hold'] = True
        venues.attach_campuses([profile],rows,NOW)
        self.assertNotIn('_campuses',profile)

class StateOnlyMosques(TestCase):
    def test_current_grant_and_single_directory_match_required(self):
        profile = dict(grant(), id='independent', source_ids=['icmc-listings'], _directory_profile=False)
        def entries(rows, current=profile, roster=()):
            return venues.state_only_mosques([current], roster, rows, NOW)
        item, = entries([BASE])
        self.assertEqual(item['id'], 'independent')
        self.assertEqual(item['address'], '')
        self.assertEqual(entries([BASE, CAMPUS]), [])
        self.assertEqual(entries([BASE], dict(profile, _approval_hold=True)), [])
        self.assertEqual(entries([BASE], roster=[{'id':'icmc-listings','directory_link_retired':True}]), [])
        for invalid in (dict(name='Elsewhere'), dict(state='TX'),dict(official_url='https://others.org/')):
            self.assertEqual(entries([dict(BASE,**invalid)]),[])
