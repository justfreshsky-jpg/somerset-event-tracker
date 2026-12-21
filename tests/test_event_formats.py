import json
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError
import cloud_discovery as c
import event_formats as f

PROFILE={'_directory_profile':True,'address':'12 Main Street, Edison, NJ 08817, US','city':'Edison','state':'NJ'}

class Formats(unittest.TestCase):
    def tearDown(self): c.read_page.cache_clear()

    def test_redirect_rechecks_policy_and_allows_only_same_site_https(self):
        calls=[]
        def read(url):
            calls.append(url)
            if url.endswith('/robots.txt'): return 'User-agent: *\nDisallow: /blocked'
            if url=='https://example.org/event': raise c.OrganizerRedirect('https://www.example.org/event/')
            return 'verified body'
        with patch.object(c,'read',side_effect=read):
            self.assertEqual(c.read_page('https://example.org/event'),'verified body')
        self.assertIn('https://www.example.org/robots.txt',calls)
        for target in ['http://example.org/event','https://other.org/event','https://127.0.0.1/event']:
            with self.assertRaises(ValueError): c.checked_redirect('https://example.org/event',target)
        with patch.object(c,'read',side_effect=lambda u:'User-agent: *\nDisallow: /blocked' if u.endswith('robots.txt') else (_ for _ in ()).throw(c.OrganizerRedirect('https://example.org/blocked'))):
            with self.assertRaisesRegex(ValueError,'disallows'): c.read_page('https://example.org/allowed')

    def test_redirect_cycles_and_robot_redirect_to_html_are_rejected(self):
        with patch.object(c,'read',side_effect=lambda u:'User-agent: *\nDisallow:' if u.endswith('robots.txt') else (_ for _ in ()).throw(c.OrganizerRedirect(u))):
            with self.assertRaisesRegex(ValueError,'loop'): c.read_page('https://example.org/loop')
        with patch.object(c,'read',side_effect=c.OrganizerRedirect('https://example.org/home')):
            with self.assertRaisesRegex(ValueError,'robots'): c.read_page('https://example.org/event')

    def test_json_types_graph_and_malformed_unrelated_script(self):
        event={'@type':['Thing','Event'],'name':'Lecture','startDate':'2026-12-25'}
        body='<script type="application/ld+json">bad</script><script type="application/ld+json">'+json.dumps({'@graph':[event]})+'</script>'
        self.assertEqual(f.events(body),[event])
        self.assertEqual(c.event_date('2026-12-25T18:00:00-0500').utcoffset().total_seconds(),-18000)
        with self.assertRaises(ValueError): c.event_date(123)

    def test_microdata_keeps_location_and_dates_inside_event(self):
        body='''<article itemscope itemtype="https://schema.org/Event"><h2 itemprop="name">Family Night</h2><time itemprop="startDate" datetime="2026-12-25T18:00:00-05:00">Friday</time><div itemprop="location" itemscope itemtype="https://schema.org/Place"><div itemprop="address" itemscope itemtype="https://schema.org/PostalAddress"><span itemprop="streetAddress">12 Main Street</span><span itemprop="addressLocality">Edison</span><meta itemprop="addressRegion" content="NJ"><meta itemprop="addressCountry" content="US"></div></div></article>'''
        event=f.events(body)[0]
        self.assertEqual(event['name'],'Family Night')
        self.assertEqual(event['location']['address']['streetAddress'],'12 Main Street')
        self.assertEqual(event['startDate'],'2026-12-25T18:00:00-05:00')

    def test_calendar_dates_folding_cancellation_and_unsupported_recurrence(self):
        body='BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Family\\, Night\nDTSTART;TZID=America/New_York:20261225T180000\nDTEND;TZID=America/New_York:20261225T190000\nLOCATION:12 Main Street\\, Edison\\, NJ\nSTATUS:CANCELLED\nEND:VEVENT\nEND:VCALENDAR'
        event=f.events(body)[0];self.assertEqual(event['name'],'Family, Night');self.assertEqual(event['eventStatus'],'https://schema.org/EventCancelled')
        self.assertEqual(f.normalize_location(event,PROFILE)['location']['address']['addressCountry'],'US')
        self.assertEqual(f.events(body.replace('STATUS:CANCELLED','RRULE:FREQ=WEEKLY')),[])
        self.assertEqual(f.events(body.replace(';TZID=America/New_York','')),[])

    def test_collector_keeps_homepage_feed_and_distinct_event_leads(self):
        import time
        import cloud_collect as cc
        pages={'https://example.org/':'<html><body>Community programs and announcements for all families.<a href="/events/">Calendar</a><a href="/event/night/">Night</a></body></html>',
               'https://example.org/events':'<html><body>Official calendar of community programs and announcements.<link rel="alternate" type="text/calendar" href="/events?ical=1"><a href="/event/night">Night</a><a href="/event/night/">Night again</a></body></html>'}
        def read(request, **kwargs):
            url=request.full_url; body='User-agent: *\nAllow: /' if url.endswith('/robots.txt') else pages[url]
            response=MagicMock();response.__enter__.return_value=response;response.headers.get_content_charset.return_value='utf-8';response.geturl.return_value=url;response.read.side_effect=[body.encode(),b''];return response
        with patch('cloud_discovery.public_host'),patch.object(cc,'build_opener') as opener:
            opener.return_value.open.side_effect=read
            rows=cc.scan('https://example.org/',time.monotonic()+10)
        urls=[r['url'] for r in rows]
        self.assertEqual(len(urls),3);self.assertIn('https://example.org/',urls);self.assertIn('https://example.org/events?ical=1',urls)
        self.assertEqual(len({c.clean_url(u) for u in urls}),3)

    def test_address_variants_keep_same_venue_and_country_explicit(self):
        self.assertEqual(f.address_key('215 North Oraton Parkway'),f.address_key('215 N Oraton Pkwy'))
        event={'location':{'address':{'streetAddress':'12 Main Street','addressLocality':'Edison, NJ','addressRegion':'NJ','addressCountry':{'name':'US'}}}}
        address=f.normalize_location(event,PROFILE)['location']['address']
        self.assertEqual(address['addressLocality'],'Edison');self.assertEqual(address['addressCountry'],'US')
        event['location']['address']['addressLocality']='Other Town, NJ'
        self.assertEqual(f.normalize_location(event,PROFILE)['location']['address']['addressLocality'],'Other Town, NJ')

    def test_text_heading_requires_its_own_date_and_explicit_mosque_venue(self):
        body='<h2>Family Program</h2><p>Join us at the mosque on December 25, 2026.</p><h2>Other news</h2><p>December 28, 2026</p><footer>12 Main Street Edison NJ 08817</footer>'
        rows=f.text_events(body,PROFILE);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['startDate'],'2026-12-25')
        for altered in [body.replace('December 25, 2026','Friday'),body.replace('at the mosque','at another venue'),body.replace('Join us','Cancelled'),body.replace('12 Main Street','99 Wrong Street')]:
            self.assertEqual(f.text_events(altered,PROFILE),[])

if __name__=='__main__': unittest.main()

class SourceFallbacks(unittest.TestCase):
    def test_html_calendar_views_take_priority_over_export_feeds(self):
        for path in ('/events/list?shortcode=123', '/events/month', '/event-calendar'):
            url = 'https://example.org' + path
            home = ('<html><body>Official community events and programs for families.'
                    '<a href="/events?ical=1">Export</a><a href="' + path + '">Calendar</a></body></html>')
            result, calls = self.collect({'https://example.org/': home,
                url: '<html><body>Official current calendar. No upcoming events are scheduled.</body></html>'})
            self.assertEqual(result['coverage']['successful'], 1)
            self.assertIn(url, calls)
            self.assertNotIn('https://example.org/events?ical=1', calls)

    def api_pages(self, events=None):
        root = 'https://example.org/wp-json/tribe/events/v1/'
        events = [] if events is None else events
        home = ('<html><body>Official community calendar and programs for families.'
                '<link type="text/calendar" href="/events?ical=1">'
                '<link rel="alternate" href="' + root + '"></body></html>')
        metadata = {'namespace': 'tribe/events/v1', 'routes': {
            '/tribe/events/v1/events': {'methods': ['GET'],
                '_links': {'self': [{'href': root + 'events'}]}}}}
        data = {'events': events, 'total': len(events), 'total_pages': int(bool(events)),
                'rest_url': root + 'events/?status=publish&start_date=2000-01-01&end_date=2100-01-01'}
        return {'https://example.org/': home, root: json.dumps(metadata),
                root + 'events': json.dumps(data)}, root

    def test_published_calendar_api_distinguishes_empty_from_unreadable(self):
        for events in ([], [{'url': 'https://example.org/events/family-night'}]):
            pages, root = self.api_pages(events)
            result, calls = self.collect(pages)
            self.assertEqual(result['coverage'], {'required': 1, 'successful': 1})
            self.assertEqual(len([u for u in calls if not u.endswith('robots.txt')]), 3)
            self.assertNotIn('https://example.org/events?ical=1', calls)
            if events: self.assertIn(events[0]['url'], [x['url'] for x in result['batch']['candidates']])

    def test_calendar_api_never_treats_bad_or_incomplete_data_as_empty(self):
        pages, root = self.api_pages()
        good = json.loads(pages[root + 'events'])
        for bad in ('', '{}', json.dumps(dict(good, total=1)),
                    json.dumps(dict(good, total=True)), json.dumps(dict(good, total_pages=2)),
                    json.dumps(dict(good, rest_url=root + 'events/?status=draft')),
                    json.dumps(dict(good, rest_url=root + 'events/?status=publish&start_date=2000-01-01&end_date=2000-02-01')),
                    json.dumps(dict(good, rest_url='https://other.example/events/?status=publish'))):
            result, _ = self.collect(dict(pages, **{root + 'events': bad}))
            self.assertEqual(result['coverage']['successful'], 0)
        pages, root = self.api_pages([{'url': 'https://other.example/events/night'}])
        result, _ = self.collect(pages)
        self.assertEqual(result['coverage']['successful'], 0)

    def test_live_and_blocked_plugin_do_not_lose_precedence_to_ics_slash(self):
        home = 'https://example.org/'
        link = home+'events/outing'
        pages, api = self.api_pages([{'url':link}])
        pages[home] = pages[home].replace('</body>','<a href="/calendar.ics/">Download</a></body>')
        pages[home+'calendar.ics/'] = 'BEGIN:VCALENDAR\nEND:VCALENDAR'
        pages[home+'events?ical=1'] = ''
        result, calls = self.collect(pages)
        self.assertIn(link,[c['url'] for c in result['batch']['candidates']])
        self.assertNotIn(home+'calendar.ics/',calls)
        pages[api] = HTTPError(api,403,'Denied',{},None)
        result, calls = self.collect(pages)
        self.assertEqual(result['coverage']['successful'],0)
        self.assertNotIn(home+'calendar.ics/',calls)

    def test_literal_feed_is_available_despite_a_stale_plugin(self):
        pages, api = self.api_pages()
        home = 'https://example.org/'
        pages[home] = pages[home].replace('/events?ical=1','/calendar.ics/')
        pages[api] = HTTPError(api,404,'Removed',{},None)
        pages[home+'calendar.ics/'] = 'BEGIN:VCALENDAR\nEND:VCALENDAR'
        result, calls = self.collect(pages)
        self.assertEqual(result['coverage']['successful'],1)
        self.assertIn(home+'calendar.ics/', calls)

    def test_existing_exact_export_retains_priority_when_both_links_exist(self):
        home = 'https://example.org/'
        page = ('<html><body>Official community calendar of upcoming programs.'
                '<a href="/calendar">Calendar</a><a href="/calendar.ics/">A</a>'
                '<a href="/calendar.ics">B</a></body></html>')
        feed = ('BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Workshop\nDTSTART:20270301T130000Z\n'
                'LOCATION:Community Hall\nEND:VEVENT\nEND:VCALENDAR')
        result, calls = self.collect({home:page,home+'calendar':'x'*2_000_001,
            home+'calendar.ics/':HTTPError(home+'calendar.ics/',404,'Gone',{},None),
            home+'calendar.ics':feed})
        self.assertEqual(result['coverage']['successful'],1)
        self.assertNotIn(home+'calendar.ics/', calls)
        self.assertIn(home+'calendar.ics', calls)
        bare = home+'calendar.ics'
        slash = bare+'/'
        for code in (404,410,403):
            pages = {home:page,home+'calendar':'x'*2_000_001,
                     bare:HTTPError(bare,code,'Unavailable',{},None),slash:feed}
            initial, tried = self.collect(pages)
            self.assertEqual(initial['coverage']['successful'],0)
            self.assertNotIn(slash,tried)
            recovered, tried = self.collect(pages, initial)
            self.assertEqual(recovered['coverage']['successful'],int(code!=403))
            self.assertEqual(slash in tried,code!=403)
            self.assertEqual(sum(u in {bare,slash} for u in tried),1)
            if code == 404:
                replacement = home+'events.ics'
                changed = {home:page.replace('/calendar','/events'),home+'events':'x'*2_000_001,
                           replacement:HTTPError(replacement,403,'Denied',{},None),replacement+'/':feed}
                different, tried = self.collect(changed, initial)
                self.assertEqual(different['coverage']['successful'],0)
                self.assertIn(replacement,tried)
                self.assertNotIn(replacement+'/',tried)

    def test_calendar_api_preserves_robots_and_denial_boundaries(self):
        pages, root = self.api_pages()
        for changes in ({'robots': 'User-agent: *\nDisallow: /wp-json/'},
                        {root: HTTPError(root, 403, 'denied', {}, None)},
                        {root: json.dumps({'namespace': 'tribe/events/v1', 'routes': {}})}):
            result, calls = self.collect(dict(pages, **changes))
            self.assertEqual(result['coverage']['successful'], 0)
            self.assertNotIn(root + 'events', calls)
            self.assertNotIn('https://example.org/events?ical=1', calls)
        pages, root = self.api_pages()
        pages['https://example.org/'] = pages['https://example.org/'].replace(
            'href="' + root, 'href="https://other.example/wp-json/tribe/events/v1/')
        pages['https://example.org/events?ical=1'] = ''
        result, calls = self.collect(pages)
        self.assertEqual(result['coverage']['successful'], 0)
        self.assertFalse(any('other.example' in u for u in calls))

    def test_legacy_same_site_menu_recovers_empty_feed_over_https_only(self):
        import cloud_collect as cc
        home = ('<html><body>Official community events and programs for families.'
                '<link type="text/calendar" href="/events/?ical=1">'
                '<a href="http://example.org/communityevents/">Events</a></body></html>')
        pages = {'https://example.org/': home, 'https://example.org/events/?ical=1': '',
                 'https://example.org/communityevents':
                 '<html><body>Current official community calendar and event announcements.</body></html>'}
        result, calls = self.collect(pages)
        self.assertEqual(result['coverage'], {'required': 1, 'successful': 1})
        self.assertTrue(all(u.startswith('https://') for u in calls))
        self.assertIn('https://example.org/events/?ical=1', calls)
        self.assertNotIn('https://example.org/events?ical=1', calls)
        self.assertIn('https://example.org/communityevents', calls)
        # A working transport is not permission: robots and HTTP denials still win.
        for failure in ('robots', 'http'):
            blocked = dict(pages)
            if failure == 'robots':
                blocked['robots'] = 'User-agent: *\nDisallow: /communityevents'
            else:
                blocked['https://example.org/communityevents'] = HTTPError(
                    'https://example.org/communityevents', 403, 'denied', {}, None)
            result, calls = self.collect(blocked)
            self.assertEqual(result['coverage']['successful'], 0)
            if failure == 'robots': self.assertNotIn('https://example.org/communityevents', calls)
        links = ''.join('<a href="' + u + '">Events</a>' for u in [
            'http://other.example/events', 'http://example.org:8080/events',
            'http://user@example.org/events', 'http://example.org/events?token=secret'])
        self.assertEqual(cc.event_links(links, 'https://example.org/'), [])

    def collect(self, responses, previous=None):
        import cloud_collect as cc,time
        calls=[]
        def read(request, **kwargs):
            url=request.full_url;calls.append(url)
            body=responses.get('robots','User-agent: *\nAllow: /') if url.endswith('/robots.txt') else responses[url]
            if isinstance(body,Exception):raise body
            response=MagicMock();response.__enter__.return_value=response;response.headers.get_content_charset.return_value='utf-8';response.geturl.return_value=url;response.read.side_effect=[body.encode(),b''];return response
        with patch('cloud_discovery.public_host'),patch.object(cc,'build_opener') as opener:
            opener.return_value.open.side_effect=read
            urls = ['https://example.org/']
            result = cc.recover_collection(previous,urls,budget=10) if previous else cc.collect(urls,budget=10)
        return result,calls

    def test_several_removed_links_use_a_bounded_official_backup(self):
        home = ('<html><body>Official community programs and events for all families.'
                + ''.join('<a href="/event/link' + str(i) + '">Event</a>' for i in range(5))
                + '</body></html>')
        pages = {'https://example.org/': home}
        for i in range(3):
            url = 'https://example.org/event/link' + str(i)
            pages[url] = HTTPError(url, 404, 'removed', {}, None)
        backup = 'https://example.org/event/link3'
        pages[backup] = '<html><body>Current official community program announcement with dates and details.</body></html>'
        result, calls = self.collect(pages)
        self.assertEqual(result['coverage']['successful'], 1)
        self.assertEqual(len([u for u in calls if not u.endswith('robots.txt')]), 5)
        self.assertIn(backup, [r['url'] for r in result['batch']['candidates']])
        self.assertFalse(any(u.endswith('link4') for u in calls))
        # Removed pages never leak back into URL leads, even after recovery.
        self.assertFalse(any(r['url'].endswith(('link0', 'link1', 'link2'))
                             for r in result['batch']['candidates']))
        for count in (1, 2, 3):
            shortened = dict(pages)
            shortened['https://example.org/'] = ('<html><body>Official community programs and events for all families.'
                + ''.join('<a href="/event/link' + str(i) + '">Event</a>' for i in range(count))
                + '</body></html>')
            result, _ = self.collect(shortened)
            self.assertEqual(result['coverage']['successful'], 0)
        for failure in [HTTPError(backup, 404, 'removed', {}, None), '',
                        HTTPError('fixture', 403, 'denied', {}, None)]:
            changed = dict(pages)
            changed[backup if not isinstance(failure, HTTPError) or failure.code == 404
                    else 'https://example.org/event/link1'] = failure
            result, calls = self.collect(changed)
            self.assertEqual(result['coverage']['successful'], 0)
            self.assertFalse(any(u.endswith('link4') for u in calls))
            if isinstance(failure, HTTPError) and failure.code == 403:
                self.assertFalse(any(u.endswith('link2') for u in calls))

    def test_working_official_index_replaces_removed_event_link(self):
        home='<html><body>Official community programs and event information.<a href="/events">Events</a><a href="/programs">Programs</a></body></html>'
        result,calls=self.collect({'https://example.org/':home,'https://example.org/events':HTTPError('https://example.org/events',404,'gone',{},None),'https://example.org/programs':'<html><body>Current community program calendar. No upcoming events are scheduled.</body></html>'})
        self.assertEqual(result['coverage'],{'required':1,'successful':1})
        self.assertEqual(len([u for u in calls if not u.endswith('robots.txt')]),3)
        self.assertNotIn('https://example.org/events',[r['url'] for r in result['batch']['candidates']])

    def test_empty_feed_never_counts_as_empty_scan_and_denial_is_not_bypassed(self):
        home='<html><body>Official community events and programs for all families.<a href="/feed.ics">Calendar</a><a href="/program/night">Program</a></body></html>'
        for response in ['',HTTPError('https://example.org/feed.ics',403,'denied',{},None)]:
            result,calls=self.collect({'https://example.org/':home,'https://example.org/feed.ics':response,'https://example.org/program/night':'<html><body>A current official program announcement with readable content.</body></html>'})
            self.assertEqual(result['coverage']['successful'],0 if isinstance(response,Exception) else 1)
            if isinstance(response,Exception):self.assertNotIn('https://example.org/program/night',calls)
        result,_=self.collect({'https://example.org/':home.replace('<a href="/program/night">Program</a>',''),'https://example.org/feed.ics':''})
        self.assertEqual(result['coverage']['successful'],0)

    def test_removed_seed_requires_an_official_sitemap_index(self):
        origin = 'https://example.org/'
        pages = {'robots': 'User-agent: *\nAllow: /\nSitemap: ' + origin + 'sitemap.xml',
                 origin + 'sitemap.xml': '<urlset><url><loc>' + origin + 'events</loc></url></urlset>',
                 origin + 'events': '<html><body>Official community calendar. No upcoming events scheduled.</body></html>'}
        for status in (404, 403):
            pages[origin] = HTTPError(origin, status, 'unavailable', {}, None)
            result, calls = self.collect(pages)
            self.assertEqual(result['coverage']['successful'], int(status == 404))
            self.assertEqual(origin + 'sitemap.xml' in calls, status == 404)
            if status == 404:
                self.assertEqual(result['batch']['candidates'], [{'source_url': origin + 'events', 'url': origin + 'events'}])

    def test_published_sitemap_recovers_a_removed_calendar_without_a_nested_crawl(self):
        home='<html><body>Official community events and programs for families.<a href="/events">Events</a></body></html>'
        responses={'robots':'User-agent: *\nAllow: /\nSitemap: https://example.org/sitemap.xml',
            'https://example.org/':home,'https://example.org/events':HTTPError('https://example.org/events',404,'gone',{},None),
            'https://example.org/sitemap.xml':'<urlset><url><loc>https://unrelated.org/upcoming-events</loc></url><url><loc>https://example.org/upcoming-events</loc></url></urlset>',
            'https://example.org/upcoming-events':'<html><body>Official upcoming calendar. No upcoming events are scheduled.</body></html>'}
        result,calls=self.collect(responses)
        self.assertEqual(result['coverage']['successful'],1)
        self.assertIn('https://example.org/upcoming-events',[r['url'] for r in result['batch']['candidates']])
        self.assertEqual(len([u for u in calls if not u.endswith('robots.txt')]),4)
        self.assertFalse(any('unrelated.org' in u for u in calls))
        responses['robots']+='\nDisallow: /upcoming-events'
        result,calls=self.collect(responses);self.assertEqual(result['coverage']['successful'],0)
        self.assertNotIn('https://example.org/upcoming-events',calls)

    def test_sitemap_entities_and_nested_indexes_do_not_authorize_more_reads(self):
        import cloud_collect as cc
        for body in ['<!DOCTYPE urlset [<!ENTITY x SYSTEM "file:///etc/passwd">]><urlset/>','<sitemapindex><sitemap><loc>https://example.org/next.xml</loc></sitemap></sitemapindex>']:
            with self.assertRaises(ValueError):cc.calendar_sitemap_links(body,'https://example.org/')
