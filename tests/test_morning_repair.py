"""Replays of production failure shapes with synthetic public facts, no live reads."""
import hashlib
import time
import unittest
from datetime import datetime, timezone
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import cloud_collect as c
import cloud_discovery as cd
import dynamic_organizers as moves
import listing_sources as listings
import mosque_affiliations as roster
import source_policy as policy
import public_sources as public
import test_cloud_collect as fixture
from test_listings import fixture as ticket, NOW as TICKET_DAY

NOW = datetime(2026, 12, 30, 9, tzinfo=timezone.utc)
OLD = 'https://www.xhami.org/'
NEW = 'https://aaicnjny.com/'
LV = 'https://www.masjidassaburlv.com/'
DETROIT = 'https://iagd.net/'
BOTHELL = 'https://bothellmosque.org/'
menu = fixture.DiscoveryTests.menu


class MorningRepair(unittest.TestCase):
    def test_rename_only_rechecks_same_ticket_and_normal_validators(self):
        orig = 'https://www.eventbrite.com/e/old-tickets-123456'
        new = orig.replace('old-', 'new-')
        def redirect(target):
            h = Message()
            h['Location'] = target
            policy.RejectRedirect().redirect_request(Request(orig), None, 301, '', h, target)
        for target in [orig, new+'?token=secret', new+'7', new.replace('www.', 'other.'),
                       new.replace('https:', 'http:'), new.replace('/e/', '/o/')]:
            with self.assertRaises(ValueError) as error:
                redirect(target)
            self.assertFalse(hasattr(error.exception, 'ticket'))
        for case in ('valid','other','denied','second','wrong-id'):
            calls = []
            def read(url):
                calls.append(url)
                if '/o/' in url: return orig
                if url == orig: redirect(new)
                if case == 'other': return ticket(organizer={'name':'Other'})
                if case == 'denied': raise HTTPError(url,403,'',{},None)
                if case == 'second': redirect(new)
                return ticket(url=new+'7' if case=='wrong-id' else new)
            with self.subTest(case=case), patch.object(listings,'ICMC_URLS',[]):
                if case == 'valid':
                    rows = listings.fetch_listing('icmc-listings',TICKET_DAY,read)
                    self.assertEqual([e['url'] for e in rows],[new])
                else:
                    with self.assertRaises((ValueError,HTTPError)):
                        listings.fetch_listing('icmc-listings',NOW,read)
                self.assertEqual(calls[1:], [orig,new])

    def test_current_direct_https_index_before_downgrade_and_no_guesses(self):
        with fixture.DiscoveryTests().offline_pages() as (pages,calls):
            pages[DETROIT] = menu('/events', *('/event/item-'+str(i) for i in range(45)), '/our-events')
            pages[DETROIT+'events'] = 'http://iagd.net/our-events'
            pages[DETROIT+'our-events'] = menu()
            rows = c.scan(DETROIT,time.monotonic()+8)
            self.assertIn(DETROIT+'our-events',[r['url'] for r in rows])
            self.assertNotIn(DETROIT+'events',calls)
            pages[DETROIT] = menu('/events', '/our-events')
            pages[DETROIT+'our-events'] = menu('/events')
            self.assertNotIn(DETROIT+'events',[r['url'] for r in c.scan(DETROIT,time.monotonic()+8)])
            pages[DETROIT] = menu('/events')
            with self.assertRaises(c.RejectedRedirect):
                c.scan(DETROIT,time.monotonic()+8)
            self.assertEqual(calls.count(DETROIT+'our-events'),2)

    def test_measured_limit_stays_exact(self):
        self.assertEqual(policy.organizer_page_limit(LV),3_000_000)
        for url in [LV+'robots.txt',LV+'calendar',LV+'?x=1',LV.replace('www.','')]:
            self.assertEqual(policy.organizer_page_limit(url),2_000_000)

    def test_bounded_recovery_leaves_original_proof_and_unreviewed_redirect_alone(self):
        urls = [DETROIT,BOTHELL,LV,'https://other.example.org/']
        gaps = [('size_limit:' if u==LV else 'redirect_rejected:')+
                hashlib.sha256(u.encode()).hexdigest()[:16] for u in urls]
        batch = dict(fixture.BATCH,candidates=[dict(url=u,source_url=u) for u in urls],gaps=gaps)
        coverage = dict(required=8,successful=4)
        with patch.object(c,'seeds',return_value=urls),patch.object(c,'scan',return_value=[]) as scan:
            result=cd.recover_size_limits(batch,coverage,NOW)
            self.assertCountEqual([call.args[0] for call in scan.call_args_list],urls[:3])
            self.assertEqual(result['coverage']['successful'],7)
            self.assertEqual(result['batch']['gaps'],gaps[3:])
            self.assertEqual(coverage['successful'],4)

    def test_reviewed_move_needs_current_redirect_exact_identity_and_new_policy(self):
        for case in ('match','denied','changed','wrong-address','held'):
            p = dict(id='directory-ef01918cdb52d2eba629',name='Example Center',
                     address='1 Main Street, Brooklyn, NY 11226, US',official_host='xhami.org',
                     source_urls=[OLD], identity_url=OLD, _directory_profile=True,
                     reviewed_at='2026-12-29',expires_at='2027-01-05T00:00:00Z',
                     approval_state='approved',_approval_hold=case=='held')
            with self.subTest(case=case),fixture.DiscoveryTests().offline_pages() as (pages,calls), \
                    patch.dict(roster.REGISTRY,mosques=[p]),patch.object(cd,'read',side_effect=cd.OrganizerRedirect(
                    NEW+'other' if case=='changed' else NEW, permanent=True)):
                moves.apply_reviewed_moves([p],[],NOW,collecting=True)
                self.assertEqual(p['source_urls'],[OLD])
                if case=='held':
                    self.assertNotIn('_pending_root',p)
                    continue
                pages[NEW]=menu()+' Example Center '+('2' if case=='wrong-address' else '1')+' Main St Brooklyn NY 11226'
                if case=='denied': pages[NEW+'robots.txt']='User-agent: *\nDisallow: /'
                result=c.collect([OLD],budget=10)
                c.mark_mosque_skips(result,NOW)
                self.assertEqual(result['coverage']['successful'],int(case=='match'))
                self.assertEqual(c.skipped_sources(result['batch']),{OLD} if case=='denied' else set())
                if case=='match':
                    self.assertEqual(result['batch']['candidates'][0]['source_url'],NEW)
                if case in ('denied','changed'): self.assertNotIn(NEW,calls)
                self.assertNotIn(OLD,calls)

    def test_publication_requires_independent_move_confirmation_and_never_retries_skips(self):
        for case in ('match', 'no-proof', 'changed', 'denied', 'wrong-address', 'held', 'collision'):
            profile = dict(id=moves.MOVE_KEY[0], name='Example Center', official_host='xhami.org',
                           identity_url=OLD, source_urls=[OLD], _directory_profile=True,
                           address='1 Main Street, Brooklyn, NY 11226, US', _approval_hold=case=='held',
                           reviewed_at='2026-12-29', expires_at='2027-01-05T00:00:00Z',
                           approval_state='approved')
            home = menu() + ' Example Center 1 Main St Brooklyn NY 11226'
            observed = OLD if case == 'no-proof' else NEW
            rows = [({'source_url':observed,'url':observed},NOW)]
            fixed = [{'official_host':'aaicnjny.com'}] if case=='collision' else []
            with self.subTest(case=case), patch.dict(roster.REGISTRY, mosques=[profile]), \
                    patch.object(cd,'REPORT',{}), patch.object(cd,'SKIPPED_MOSQUE_SOURCES',set()), \
                    patch.object(moves,'current_move',return_value=case!='changed'), \
                    patch.object(cd,'read_exact_page',return_value=home.replace('11226','11225') if case=='wrong-address' else home,
                                 side_effect=HTTPError(NEW,403,'',{},None) if case=='denied' else None) as read:
                moves.apply_reviewed_moves([profile],fixed,NOW)
                moves.verify_collected_move(rows,NOW)
                self.assertEqual(profile['source_urls'],[NEW if case=='match' else OLD])
                if case in ('no-proof','changed','held','collision'): read.assert_not_called()
                if case in ('changed','denied','wrong-address'):
                    self.assertTrue(cd.REPORT['page_scan_incomplete'])
                    self.assertEqual(cd.SKIPPED_MOSQUE_SOURCES,{OLD,NEW})

    def test_previous_access_hold_prevents_old_policy_read(self):
        with public.publication_access(), patch.object(cd,'read') as read:
            public.hold_origins([OLD])
            self.assertFalse(moves.current_move())
            read.assert_not_called()

    def test_publisher_rejects_same_host_redirect_for_reviewed_home(self):
        profile = dict(id=moves.MOVE_KEY[0], name='Example Center', official_host='xhami.org',
                       identity_url=OLD, source_urls=[OLD], _directory_profile=True,
                       address='1 Main Street, Brooklyn, NY 11226, US', _pending_root=NEW,
                       reviewed_at='2026-12-29', expires_at='2027-01-05T00:00:00Z',
                       approval_state='approved')
        def fake(url):
            if url == NEW + 'robots.txt': return 'User-agent: *\nAllow: /'
            if url == NEW: raise cd.OrganizerRedirect(NEW+'other')
            if url == NEW+'other': return menu() + ' Example Center 1 Main St Brooklyn NY 11226'
            raise AssertionError(url)
        cd.read_page.cache_clear()
        self.addCleanup(cd.read_page.cache_clear)
        with patch.dict(roster.REGISTRY,mosques=[profile]), patch.dict(cd.REPORT,{}), \
                patch.object(cd,'SKIPPED_MOSQUE_SOURCES',set()), \
                patch.object(moves,'current_move',return_value=True), patch.object(cd,'read',side_effect=fake) as read:
            moves.verify_collected_move([({'source_url':NEW,'url':NEW},NOW)],NOW)
            self.assertEqual(profile['source_urls'],[OLD])
            self.assertTrue(cd.REPORT['page_scan_incomplete'])
            self.assertEqual([call.args[0] for call in read.call_args_list], [NEW+'robots.txt', NEW])

    def test_noncanonical_policy_location_never_proves_a_move(self):
        for code, destinations in [(302,[NEW]), (301,[NEW,NEW]), (301,[NEW+'#other'])]:
            h = Message()
            for dest in destinations: h['Location'] = dest
            def redirect(url):
                cd.SafeRedirect().redirect_request(Request(url), None, code, '', h, NEW)
            with patch.object(cd,'read',side_effect=redirect):
                self.assertFalse(moves.current_move())

    def test_an_actual_gateway_response_is_never_an_empty_calendar(self):
        u='https://example.org/calendar/?ical=1'
        for text in ('<html><title>504 Gateway Time-out</title></html>', '502 Bad Gateway'):
            with self.assertRaises(OSError) as error: cd.readable_document(text,u)
            self.assertTrue(cd.website_outage(error.exception))
        with self.assertRaises(cd.IncompleteCalendar): cd.readable_document('<html>Events</html>',u)
