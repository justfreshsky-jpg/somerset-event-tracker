from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch
import cloud_collect as cloud
import public_indexes as indexes
from website_leads import website_leads
from venue_points import enrich
from overture_places import Remote

URL = 'https://example.org/'
PLACE = dict(name='Example Islamic Center', address='123 Main St', city='Ewing Township',
             state='NJ', coords=[40.25, -74.76], official_url=URL)
SITE = dict(PLACE, url=URL, id='origin')
EVENT = dict(source_id='origin', city='Ewing', state='NJ', kind='local', venue='123 Main Street')


class Expansion(TestCase):
    def test_only_current_eligible_roster(self):
        now = datetime.now(timezone.utc)
        profiles = [dict(id=str(i), _directory_profile=True, source_urls=[f'https://site{i}.org/'])
                    for i in range(3380)]
        with patch('mosque_affiliations.REGISTRY', {'mosques': profiles}), patch(
                'mosque_affiliations.ORGANIZERS', []), patch('mosque_affiliations.approved',
                side_effect=lambda p,t: p['id'] != '3379'):
            urls = cloud.seeds(now)
        calls = []
        def scan(url, deadline):
            calls.append(url)
            if url == urls[0]:
                raise TimeoutError()
            return [{'url':url,'source_url':url}]
        for _ in range(2):
            calls.clear()
            result = cloud.validate_result(cloud.collect(urls,scan))
            self.assertCountEqual(urls,calls)
            self.assertEqual(result['coverage'], {'required':3379,'successful':3378})
            self.assertEqual(len(result['batch']['gaps']),1)

    def test_advertised_feeds(self):
        for mime,body in [
            ('rss','<rss><channel><item><link>/events/1</link></item><item><link>https://another.org/</link></item></channel></rss>'),
            ('atom','<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="/events/1"/></entry></feed>')]:
            links = cloud.Links()
            links.feed(f'<link rel="alternate" type="application/{mime}+xml" href="/feed" />')
            def read(url):
                self.assertEqual(url,URL+'feed')
                return body,url
            self.assertEqual(cloud.announcement_urls(links,URL,read,[]),[URL+'events/1'])
            self.assertEqual(cloud.announcement_urls(links,URL,lambda u:('<!DOCTYPE rss>'+body,u),[]),[])
            self.assertEqual(cloud.announcement_urls(links,URL,lambda u:('',u),[]),[])
            self.assertEqual(cloud.announcement_urls(links,URL,lambda u: self.blocked(),[]),[])
            links.feeds=['https://other.org/feed']
            self.assertEqual(cloud.announcement_urls(links,URL,lambda u:self.fail(),[]),[])

    def blocked(self):
        raise ValueError('Access blocked')

    def test_optional_work_waits_for_primary(self):
        order=[]
        def scan(url,deadline,defer):
            order.append('primary')
            def feed():
                order.append('feed')
                return [{'url':url+'events/1','source_url':url}]
            defer(feed)
            return [{'url':url,'source_url':url}]
        with patch.object(cloud,'scan',scan):
            result=cloud.collect([URL,'https://another.org/'],scan)
        self.assertEqual(order,['primary','primary','feed','feed'])
        self.assertEqual(len(result['batch']['candidates']),4)

    def test_council_links_are_only_leads(self):
        c=dict(PLACE,state='IL',candidate_id='abc',official_url=None)
        body='<a href="https://example.org/"><span>Example Islamic Center</span></a>'
        places=indexes.council(body,indexes.CHICAGO,[c],[])
        self.assertEqual(website_leads([c],places)['abc'],dict(url=URL,reference=indexes.CHICAGO))
        self.assertEqual(indexes.council(body,indexes.CHICAGO,[c,c],[]),[])
        more=places+[dict(PLACE,state='IL',official_url='https://other.org/',directory_url='https://example.net/')]
        self.assertIsNone(website_leads([c],more)['abc'])

    def test_ny_address_supports_alias_only(self):
        c=dict(PLACE,state='NY',candidate_id='abc',official_url=None)
        body='<span class="member-card__name">Example Islamic Center</span><a class="member-card__addr">123 Main Street, Queens, NY 11234</a>'
        alt=dict(PLACE,name=c['name']+' Inc',address='',state='NY',directory_url='https://www.wikidata.org/wiki/Q1')
        self.assertEqual(indexes.council(body,indexes.NEW_YORK,[c],[]),[])
        matched=indexes.council(body,indexes.NEW_YORK,[c],[alt])
        self.assertEqual(website_leads([c],matched)['abc']['url'],URL)
        self.assertEqual(indexes.council(body.replace('123','234'),indexes.NEW_YORK,[c],[alt]),[])
        self.assertFalse(website_leads([c],[dict(matched[0],coords=[40,-74])]))

    def test_council_accessible_names_must_be_unique_and_match_the_correct_link(self):
        c = dict(PLACE, state='IL', candidate_id='abc', official_url=None)
        def council(body, *others):
            return indexes.council('<a href="/">Home</a>' + body, indexes.CHICAGO, [c, *others], [])
        logo = '<a href="https://example.org"><img alt="The Example Islamic Center Inc."></a>'
        aria = '<a href="https://example.org" aria-label="Example Islamic Center"></a>'
        for link in (logo, aria):
            self.assertEqual(website_leads([c], council(link))['abc']['url'], URL)
            self.assertEqual(council(link, dict(c, name=c['name']+' Inc.', candidate_id='two')), [])
            for host in ['www.ciogc.org', 'maps.mawaqit.net', 'facebook.com', '127.0.0.1', 'en.wikipedia.org']:
                self.assertEqual(council(link.replace('example.org', host)), [])
        other = aria.replace('example.org', 'other.org')
        self.assertIsNone(website_leads([c], council(logo + other))['abc'])
        self.assertEqual(council(logo.replace('<a ', '<a aria-label="Another community" ')), [])
        self.assertEqual(council(logo.replace('Example Islamic Center', 'Another Center')), [])

    def test_ny_nested_name_still_needs_an_independent_nearby_site(self):
        c = dict(PLACE, state='NY', candidate_id='abc', official_url=None)
        body = ('<span class="member-card__name emphasis"><span>Example</span> Islamic Center</span>'
                '<a class="small member-card__addr">123 Main Street, Queens, NY 11234</a>')
        alt = dict(PLACE, name=c['name']+' Inc', address='', state='NY',
                   directory_url='https://www.wikidata.org/wiki/Q1')
        self.assertEqual(indexes.council(body, indexes.NEW_YORK, [c], []), [])
        self.assertEqual(len(indexes.council(body, indexes.NEW_YORK, [c], [alt])), 1)

    def test_venue_matching(self):
        events=[dict(EVENT),dict(EVENT,kind='jummah'),dict(EVENT,kind='online'),
                dict(EVENT,city='Different'),dict(EVENT,venue='234 Other Ave'),
                dict(EVENT,coords=[40,-75]),dict(EVENT,venue='123 Main Street, Another City')]
        self.assertEqual(enrich(events,[SITE],[PLACE],lambda *args:self.fail()),1)
        self.assertEqual([e.get('coords') for e in events],[PLACE['coords']]*2+[None,None,None,[40,-75],None])
        for candidates in [[],[PLACE,PLACE]]:
            self.assertEqual(enrich([dict(EVENT)],[SITE],candidates,lambda *args:self.fail()),0)

    def test_offsite_requires_exact_address_and_corroboration(self):
        for value, expected in [(None,0),([41,-75],0),(PLACE['coords'],1)]:
            e=dict(EVENT,kind='national',venue='Public Hall, 123 Main Street')
            self.assertEqual(enrich([e],[],[PLACE],lambda *args:value),expected)
        self.assertEqual(enrich([dict(EVENT)],[],[PLACE],lambda *args:self.blocked()),0)

    def test_unbounded_reads_rejected(self):
        remote=Remote(None,'https://example.org/',40_000_000)
        with self.assertRaises(ValueError):remote.read()
        with self.assertRaises(ValueError):remote.seek(-1)
        with self.assertRaises(ValueError):remote.read(20_000_000)
