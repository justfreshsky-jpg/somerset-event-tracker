"""Offline tests for the existing overnight collection and publication boundary."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import cloud_collect as cc
import cloud_discovery as cd
from test_calendar_reach import checked
from test_national_reach import listing
import test_event_formats as formats_fixture

HOME = 'https://example.org/'
DAY = datetime(2026, 12, 1, 15, tzinfo=timezone.utc)
FEED = HOME + 'news'
INDEX = HOME + 'events'
HEADER = '<html><body>Official community calendar and programs for the public.'
NEWS = '<link rel="alternate" type="application/rss+xml" href="/news">'
MENU = '<a href="/events">Events</a>'


def rss(*links):
    return '<rss><channel>' + ''.join('<item><link>' + path + '</link></item>' for path in links) + '</channel></rss>'


def run(pages, day=0, *, budget=180, include_extra=True):
    calls = []
    def read(request, **kwargs):
        url = request.full_url
        calls.append(url)
        raw = pages.get(url, 'User-agent: *\nAllow: /' if url.endswith('/robots.txt') else None)
        if isinstance(raw, Exception):
            raise raw
        if raw is None:
            raise HTTPError(url, 404, 'Missing', {}, None)
        response = MagicMock()
        response.geturl.return_value = url
        response.headers.get_content_charset.return_value = 'utf-8'
        response.read.side_effect = [raw.encode(), b'']
        return response
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return (DAY + timedelta(days=day)).astimezone(tz)
    with patch.object(cd, 'public_host'), patch.object(cc, 'build_opener') as opener, patch.object(cc, 'datetime', Clock):
        opener.return_value.open.side_effect = read
        result = cc.validate_result(cc.collect([HOME], budget=budget, include_extra=include_extra))
    assert result['coverage'] == {'required':1, 'successful':1}, result['coverage']
    return [r['url'] for r in result['batch']['candidates']], calls


class MorePrograms(unittest.TestCase):
    def test_complete_official_api_uses_reserve_and_rotates_beyond_two(self):
        urls = [HOME+'event/'+str(i) for i in range(10)]
        pages, _ = formats_fixture.SourceFallbacks.api_pages(self,[{'url':link} for link in urls])
        found = set()
        for day in range(8):
            rows, calls = run(pages,day)
            self.assertEqual(rows[:3], [HOME,*urls[:2]])
            self.assertEqual(len(rows),7)
            self.assertEqual(len(set(rows)),7)
            self.assertEqual(len(calls),4)
            found.update(rows)
        self.assertEqual(found,{HOME,*urls})

    def test_calendar_and_feed_coexist_without_displacing_primary(self):
        pages = {HOME:HEADER+MENU+NEWS,INDEX:HEADER+'<a href="/event/first">Workshop</a>',
                 FEED:rss('/event/first','/event/second','/events/third','/event/fourth','/event/fifth',
                          '/event/login','/event/secret?token=x','https://elsewhere.example.org/event/foreign',
                          '/blog/update')}
        rows,calls = run(pages)
        self.assertEqual(rows[:3],[HOME,INDEX,HOME+'event/first'])
        self.assertEqual(set(rows[3:]),{HOME+'event/'+s for s in ['second','fourth','fifth']}|{HOME+'events/third'})
        self.assertEqual(calls.count(FEED),1)
        for invalid in ('<!DOCTYPE rss>'+pages[FEED], 'invalid', HTTPError(FEED,403,'Denied',{},None)):
            self.assertEqual(run(dict(pages,**{FEED:invalid}))[0],rows[:3])
        self.assertNotIn(FEED,run(pages,budget=10)[1])
        self.assertNotIn(FEED,run(pages,include_extra=False)[1])
        deny=dict(pages,**{HOME+'robots.txt':'User-agent: *\nDisallow: /news'})
        self.assertNotIn(FEED,run(deny)[1])

    def test_feed_only_keeps_primary_and_rotates_extra_event_links(self):
        links=[HOME+'event/'+str(i) for i in range(10)]
        pages={HOME:HEADER+NEWS,FEED:rss(*links)}
        found=set()
        for day in range(8):
            rows,calls=run(pages,day)
            self.assertEqual(rows[:3],[HOME,*links[:2]])
            self.assertLessEqual(len(rows),7)
            self.assertEqual(calls.count(FEED),1)
            found.update(rows)
        self.assertEqual(found,{HOME,*links})

    def test_only_safe_extra_api_urls_are_offered(self):
        urls = [HOME+'event/'+v for v in ('a','b','delete','c','private','logout')]
        pages, _ = formats_fixture.SourceFallbacks.api_pages(self,[{'url':u} for u in urls])
        self.assertEqual(run(pages)[0],[HOME,urls[0],urls[1],urls[3]])

    def test_wordpress_feed_and_declared_sitemap_details(self):
        news = NEWS.replace('/news','/?feed=rss2')
        self.assertIn(HOME+'event/lecture',run({HOME:HEADER+news, HOME+'?feed=rss2':rss('/event/lecture')})[0])
        sitemap=HOME+'sitemap.xml'
        paths=['events/workshop','programs/youth','event/logout','events/private','events','news','events/dinner']
        xml='<urlset>'+''.join('<url><loc>'+HOME+path+'</loc></url>' for path in paths)+'</urlset>'
        pages={HOME:HEADER,HOME+'robots.txt':'User-agent: *\nAllow: /\nSitemap: '+sitemap,sitemap:xml}
        rows,calls=run(pages)
        self.assertEqual(rows[:2],[HOME,INDEX])
        self.assertEqual(set(rows[2:]),{HOME+'events/workshop',HOME+'programs/youth',HOME+'events/dinner'})
        self.assertEqual(calls.count(sitemap),1)
        self.assertEqual(cc.calendar_sitemap_links(xml,HOME),[INDEX])

    def test_conflict_on_mixed_pages_preserves_structured_boundaries(self):
        card='<article><h2>Youth Workshop</h2><p>Dec 8, 2026</p><p>Venue: 12 Main Street, Edison, NJ 08817</p></article>'
        for body in (listing(eventStatus='EventCancelled')+card,
                     listing(endDate='2026-12-08')+card, listing()+card+card,
                     listing()+card+'<div>All programs postponed</div>',
                     listing()+card.replace('Dec 8','Dec 8, 2026 or Dec 9'),
                     listing()+card.replace('Youth Workshop','Community Dinner — Youth Workshop')):
            self.assertFalse(any(e['start']=='2026-12-08' for e in checked(body)))
        self.assertEqual(checked(listing()+card+'<div>All programs postponed</div>'),[])

    def test_mixed_page_overlap_uses_the_same_local_day_as_publication(self):
        card='<article><h2>Youth Workshop</h2><p>Dec 8, 2026</p><p>Venue: 12 Main Street, Edison, NJ 08817</p></article>'
        for start in ('2026-12-09T01:00:00Z', '2026-12-08T21:30:00-05:00'):
            entries=checked(listing(startDate=start)+card)
            self.assertEqual([(e['title'],e['start']) for e in entries],[('Community Dinner','2026-12-08')])
        self.assertEqual(len(checked(listing(startDate='2026-12-09T07:00:00Z')+card)),2)
        # An explicit foreign offset conflicts with the verified venue zone.
        self.assertEqual(checked(listing(startDate='2026-12-10T11:30:00+09:00')+card),[])

    def test_independent_announcement_beside_structured_calendar(self):
        card='<article><h2>Youth Workshop</h2><p>Dec 8, 2026</p><p>Venue: 12 Main Street, Edison, NJ 08817</p></article>'
        self.assertEqual({r['title'] for r in checked(listing()+card)}, {'Community Dinner','Youth Workshop'})
        for bad in ('<!--'+card+'-->', '<aside>'+card+'</aside>', '<div hidden>'+card+'</div>',
                    '<div style="display: none">'+card+'</div>', card.replace('<p>Dec','<p>Cancelled. Dec'),
                    card.replace('Youth Workshop','Community Dinner'),card.replace('Dec 8','Dec 5'),
                    card.replace('12 Main','13 Main'),card.replace('Dec 8','Students only. Dec 8'),
                    card.replace('Dec 8','Postponed. Dec 8'),card.replace('Dec 8','Dec 8 or Dec 9'),
                    card.replace('<article>', '<article hidden>'),card.replace('<article>', '<article itemscope>')):
            self.assertFalse(any(e['title']=='Youth Workshop' or e['start']=='2026-12-08' for e in checked(listing()+bad)))
