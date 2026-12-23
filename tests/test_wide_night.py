from datetime import datetime, timezone
import unittest
from unittest.mock import patch
import cloud_collect as cc
import cloud_discovery as cd
from test_calendar_reach import PROFILE, HOME, NOW
from test_overnight_programs import HEADER
import mosque_affiliations as ma


def hidden(body):
    return ['<!--'+body+'-->', '<template>'+body+'</template>'] + [
        '<div '+attrs+'>'+body+'</div>' for attrs in (
            'hidden', 'inert', 'aria-hidden="true"', 'style="display:none"', 'style="visibility: hidden"')]


class WideNight(unittest.TestCase):
    def test_clock(self):
        for day, hour, minutes in [(14,5,139),(15,4,180)]:
            env={'SCHEDULE_EXPRESSION':f'0 {hour} * * *'}
            now=datetime(2027,3,day,hour,tzinfo=timezone.utc)
            self.assertEqual(cc.scheduled_day(now,env['SCHEDULE_EXPRESSION']),now.date().isoformat())
            self.assertEqual(cc.runtime_budget(now,env),8385 if minutes==139 else 10800)
        self.assertEqual(cc.runtime_budget(NOW,{'GITHUB_EVENT_NAME':'workflow_dispatch'}),1800)
        self.assertEqual(cc.runtime_budget(NOW,{'SCHEDULE_EXPRESSION':'5 9 * * *'}),180)

    def test_recent_exact_website_grant_requires_live_mosque_context(self):
        from datetime import timedelta
        fresh=dict(PROFILE,reviewed_at=NOW.isoformat(),evidence_revision='d'*64,source_urls=[HOME],identity_url=HOME)
        text='Masjid community. Friday prayers and daily prayer times.'
        self.assertTrue(cd.recent_site(fresh,HOME,text,NOW))
        self.assertFalse(cd.recent_site(fresh,HOME,text,NOW+timedelta(days=8)))
        self.assertFalse(cd.recent_site(fresh,HOME+'other',text,NOW))
        self.assertFalse(cd.recent_site(fresh,HOME,text+' Domain for sale',NOW))
        self.assertFalse(cd.recent_site(fresh,HOME,'Event details',NOW))

    def test_web_lookup_preserves_existing_claims_and_skips_duplicates(self):
        import json
        from public_programs import optional_leads, SEARCH, BASE
        raw=json.dumps({'articles':[{'url':HOME+'event/youth'}]})
        with patch.object(ma,'approved',return_value=True):
            extra,counts=optional_leads(NOW,[HOME],lambda url:raw if url==SEARCH else '<a href="/events/new-jersey">NJ</a>')
            self.assertEqual({v['url'] for v in extra},{HOME+'event/youth',BASE+'new-jersey'})
            self.assertEqual(counts['web'],'ok')
            extra,counts=optional_leads(NOW,[HOME],lambda u: (_ for _ in ()).throw(OSError()))
            self.assertEqual(extra,[])
            self.assertEqual(counts['web'],'unavailable')

    def test_ocr_has_no_service_credentials_and_rejects_large_images(self):
        import subprocess, struct
        import flyer_image as image
        png=b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'+struct.pack('>II',100,100)+bytes(40)
        with patch.dict(image.os.environ,{'EVENT_OCRAD':'/tmp/fixture','TOKEN':'fake'}),patch.object(image.subprocess,'run') as call:
            call.return_value.stdout=b'Family Night\nDec 5, 2026\nVenue: 12 Main Street, Edison, NJ 08817'
            self.assertIn('Family Night',image.document(png))
            self.assertEqual(call.call_args.kwargs['env'],{'LC_ALL':'C'})
            for bad in (png[:16]+struct.pack('>II',30000,30000)+bytes(40), png+b'acTL',b'fake'):
                with self.assertRaises(OSError):image.document(bad)
            self.assertEqual(call.call_count,1)
            call.side_effect=subprocess.TimeoutExpired('reader',4)
            with self.assertRaises(OSError):image.document(png)

    def test_search_is_a_lead_only(self):
        from public_programs import search_leads
        import json
        urls=[HOME+'event/camp',HOME+'event/camp?utm_source=foo',HOME+'event/logout',HOME+'event/a?private=1',
              'https://www.instagram.com/event/camp','https://unknown.example.com/event/camp',HOME+'news']
        feed=json.dumps(dict(articles=[dict(url=url) for url in urls]))
        self.assertEqual(search_leads(feed,[HOME]),[{'source_url':HOME,'url':urls[0]}])
        self.assertEqual(search_leads(feed,[]),[])

    def test_ocr_document_current_link_and_exactly_one_visible_card(self):
        from flyer_pdf import card
        path = HOME+'event/family-event.png'
        lines=['Family Night','December 5, 2026','Venue: 12 Main Street, Edison, NJ 08817']
        page = HEADER+' Example Center <img src="/event/family-event.png" alt="Family Night">'
        with patch.object(cd,'reviewed_identity',return_value=PROFILE):
            fetch=lambda u:page if u==HOME else card(lines)
            candidates=cd.structured_candidates(dict(source_url=HOME,url=path),fetch)
            self.assertEqual(len(candidates),1)
            self.assertEqual(cd.verify(candidates[0],NOW,fetch)[0]['url'],path)
            for bad in [HEADER+' Example Center',page+' Cancelled', page+' Members only', *[HEADER+' Example Center '+v for v in hidden(page)]]:
                with self.assertRaises(ValueError):
                    cd.verify(candidates[0],NOW,lambda u:bad if u==HOME else card(lines))
        for invalid in [lines+['Postponed'],['contact@example.org',*lines[1:]]]:
            with self.assertRaises(OSError):card(invalid)

    def test_embedded_post_requires_explicit_date_title_and_verified_site_address(self):
        caption='Family Night | December 5, 2026 | 12 Main Street, Edison, NJ 08817'
        for attrs in ['class="instagram-media" data-instgrm-permalink="https://www.instagram.com/p/p1/"',
                      'class="fb-post" data-href="https://www.facebook.com/example/posts/124"']:
            page='<blockquote '+attrs+'><p>'+caption+'</p></blockquote>'
            self.assertEqual([e['name'] for e in cd.event_objects(page, PROFILE)],['Family Night'])
            for fragment in hidden(page):
                self.assertEqual(cd.event_objects(fragment, PROFILE), [])
            for bad in ['12 Main','Family Night','2026','https://www.']:
                self.assertEqual(cd.event_objects(page.replace(bad,'unconfirmed'),PROFILE),[])
            self.assertEqual(cd.event_objects('Cancelled '+page,PROFILE),[])

    def test_real_educational_publisher_shape(self):
        url='https://www.almaghrib.org/events/new-jersey'
        doc=HEADER+'''<title>Seminars · AlMaghrib</title>
        <a class="prow" href="/courses/family" data-city-slug="new-jersey" data-start="2026-12-05 10:00:00" data-ga-label="events:Family Workshop">Family Workshop</a>
        <section class="sec city-list"><div class="ev-wrap"><a class="ecard" href="/courses/family">
        <span class="when">Dec 5</span><span class="t">Family Workshop</span><span class="kind">Single-day seminar · </span></a>
        <span class="ev-addr">12 Main Street, Edison, NJ 08817</span></div></section>'''
        now=datetime(2026,12,1,tzinfo=timezone.utc)
        with patch.object(ma,'approved',return_value=True):
            def read(body):
                rows=cd.structured_candidates(dict(source_url=url,url=url),lambda u:body,now)
                return [e for item in rows for e in cd.verify(item,now,lambda u:body)]
            events=read(doc)
            self.assertEqual([(r['title'],r['start'],r['url']) for r in events],[('Family Workshop','2026-12-05',url)])
            for fragment in hidden(doc):
                self.assertFalse(read(HEADER+fragment))
            for bad in ['NJ 08817','Dec 5','data-city-slug','Single-day seminar','ev-addr']:
                self.assertFalse(read(doc.replace(bad,'unknown')))
            self.assertIsNone(cd.reviewed_identity(dict(source_url=url+'/other'),now))
