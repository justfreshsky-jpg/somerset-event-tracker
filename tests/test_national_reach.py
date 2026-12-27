"""Offline official site fixtures, including platform and campus notices."""
import json
import unittest
from datetime import timedelta
from unittest.mock import patch
import cloud_discovery as cloud
import cloud_collect as collector
import dynamic_organizers as dynamic
import mosque_affiliations as eligibility
import directory_discovery as directory
from test_dynamic_organizers import profile, START, iso
from test_calendar_reach import HOME, PROFILE, PAGE, NOW, checked
from test_directory_discovery import URL, html

TICKET = 'https://www.eventbrite.com/e/community-dinner-tickets-123456789'
def listing(link=TICKET, **changes):
    event = {'@type':'Event', 'name':'Community Dinner', 'url': link, 'startDate':'2026-12-05T18:00:00-05:00',
             'location':{'@type':'Place','address':'12 Main St, Edison, NJ 08817'},
             'organizer':{'@type':'Organization','name':PROFILE['name']}}
    event.update(changes)
    return '<script type="application/ld+json">'+json.dumps(event)+'</script>'


class Reach(unittest.TestCase):
    def test_direct_tickets_with_organizer_evidence_not_platform_scraping(self):
        for link in (TICKET, 'https://www.ticketleap.com/tickets/fixture/dinner',
                     'https://www.launchgood.com/v4/campaign/community_dinner',
                     'https://www.zeffy.com/en-US/ticketing/family-night',
                     'https://www.eventbrite.com/e/123456'):
            rows = checked(listing(link))
            self.assertEqual([(e['url'],e['evidence_url']) for e in rows], [(link,PAGE)])
        for body in [listing(TICKET+'?token=secret'), listing(TICKET.replace('com/', 'com.fake.org/')),
                     listing('https://www.eventbrite.com/o/not-an-event'), listing(TICKET+'?email=person'),
                     listing(organizer={'name':'Another association'}),listing(eventStatus='EventCancelled'),
                     listing(name='Members only: Youth Workshop'),listing(name='Private family gathering')]:
            self.assertFalse(checked(body))
        with patch.object(cloud,'reviewed_identity',return_value=PROFILE):
            lead=cloud.structured_candidates(dict(source_url=HOME,url=PAGE),lambda u:listing())[0]
            for stale in (listing(TICKET+'0'),listing(eventStatus='EventCancelled'),'Welcome'):
                with self.assertRaises(ValueError):
                    cloud.verify(lead,NOW,lambda u:stale if u==PAGE else PROFILE['name'])

    def test_only_local_authoritative_public_social_mirrors(self):
        post='https://www.instagram.com/p/fixturepost/'
        rows=checked(listing(post))
        self.assertEqual([r['url'] for r in rows],[PAGE])
        self.assertFalse(checked(listing(post,organizer={'name':'Unverified guest'})))
        self.assertFalse(checked(listing(post,location=None)))
        self.assertFalse(checked(listing(post,eventStatus='EventCancelled')))

    def test_school_and_campus_programs_require_public_organizer_evidence(self):
        for title in ['Community service day','Campus Iftar','MSA conference','Public school open house','Weekend retreat','Charity walk','Community bazaar']:
            body='<article><h2>'+title+'</h2><p>Dec 5, 2026</p><p>Venue: 12 Main Street, Edison, NJ 08817</p></article>'
            self.assertEqual([r['title'] for r in checked(body)],[title])
            self.assertFalse(checked(body.replace('Dec','Students only. Dec')))
        links='<a href="/student-life">Campus events</a><a href="/k12">School programs</a><a href="/conferences">Conferences</a>'
        self.assertEqual(set(collector.event_links(links,HOME)),{HOME+s for s in ('student-life','k12','conferences')})

    def test_extended_grants_keep_existing_expiry_and_conflict_checks(self):
        new=dict(profile(),expires_at=iso(START+timedelta(days=180)))
        dynamic.validate([new],[],START)
        grant=dynamic.profiles([new])[0]
        self.assertTrue(eligibility.approved(grant,START+timedelta(days=150)))
        self.assertFalse(eligibility.approved(dict(grant,_approval_hold=True),START))
        self.assertFalse(eligibility.approved(grant,START+timedelta(days=180)))
        self.assertFalse(eligibility.approved(dynamic.profiles([profile()])[0],START+timedelta(days=91)))
        with self.assertRaises(ValueError):
            dynamic.validate([dict(new,expires_at=iso(START+timedelta(days=181)))],[],START)

    def test_prayer_site_is_an_identity_lead_only(self):
        for kind in ['non-jami','jumuah-only']:
            row=directory.prayers_profile(html(kind=kind),URL,NOW)
            self.assertNotIn('denomination',row)
            self.assertNotIn('events',row)
            self.assertNotIn('kind',row)

    def test_full_postal_name_variants_and_ambiguous_lead(self):
        from website_leads import website_leads
        row=dict(PROFILE, name='Masjid Al Farooq',candidate_id='a',official_url=None)
        place=dict(row,name='Masjid Al Faruq',official_url=HOME,coords=[40.502,-74.5],
                   directory_url='https://www.openstreetmap.org/node/123')
        self.assertIn('a',website_leads([row],[place]))
        self.assertFalse(website_leads([row],[dict(place,address='1 Main St, Edison, NJ')]))
        self.assertTrue(cloud.organizer_named(row,'Masjid Al Faruq 12 Main Street Edison NJ 08817'))
        self.assertFalse(cloud.organizer_named(row,'Masjid Al Faruq 14 Main Street Edison NJ 08817'))

    def test_public_suggestions_removed(self):
        from hosting.build_events import build
        from tempfile import TemporaryDirectory
        from pathlib import Path
        with TemporaryDirectory() as folder:
            root=Path(folder)
            build(root)
            page=(root/'events/index.html').read_text()
            for label in ['Submit an event','Register your mosque','Central Jersey','tab-jummah','Browse events','results-shortcut']:
                self.assertNotIn(label,page)
            self.assertIn('Nearby Jummah', page)
            self.assertLess(page.index('Local events'),page.index('Online events'))
            self.assertLess(page.index('Online events'),page.index('ISNA & ICNA'))
            self.assertIn('saved-events-open',page)
            self.assertIn('mailto:info@ummahnear.com',page)
            self.assertNotIn('<form action=', page)

    def test_official_offer_ical_and_cancellation(self):
        self.assertEqual([e['url'] for e in checked(listing('',offers={'@type':'Offer','url':TICKET}))],[TICKET])
        calendar='\n'.join(['BEGIN:VCALENDAR','VERSION:2.0','BEGIN:VEVENT','SUMMARY:Community Dinner',
                            'DTSTART;TZID=America/New_York:20261205T180000','LOCATION:12 Main Street, Edison, NJ 08817',
                            'ORGANIZER;CN="Example Center":mailto:public@example.org','URL:'+TICKET,
                            'END:VEVENT','END:VCALENDAR'])
        self.assertEqual([e['url'] for e in checked(calendar)],[TICKET])
        self.assertFalse(checked(calendar.replace('Example Center','Other Center')))
        for flag in ('CLASS:PRIVATE','class:PRIVATE','cLaSs:confidential','CLASS:PUBLIC\nclass:PRIVATE'):
            self.assertFalse(cloud.event_objects(calendar.replace('SUMMARY:', flag+'\nSUMMARY:'),PROFILE))
        with patch.object(cloud,'reviewed_identity',return_value=PROFILE):
            lead=cloud.structured_candidates(dict(source_url=HOME,url=PAGE),lambda u:listing())[0]
            with self.assertRaises(cloud.VerifiedCancellation):
                cloud.verify(lead,NOW,lambda u:listing(eventStatus='https://schema.org/EventCancelled') if u==PAGE else PROFILE['name'])

    def test_visible_restrictions_override_metadata(self):
        for notice in ('Students only', 'Members-only', 'Private event', 'By invitation only'):
            self.assertFalse(checked(listing() + '<p>'+notice+'</p>'))

    def test_distinct_private_article_not_combined_with_public_notice(self):
        other = listing('https://example.org/lessons',name='Arabic lessons',startDate='2026-12-06')
        card = '<article><h2>Arabic lessons</h2>Students only</article>'
        self.assertEqual([e['title'] for e in checked(listing()+other+card)],['Community Dinner'])
        for notice in ('<h2>Community Dinner</h2>Students only','Invitation only','Private event',
                       '<h2>Admission</h2>Students only','<h2>Arabic lessons</h2>Students only'):
            self.assertFalse(checked(listing()+'<article>'+notice+'</article>'))
