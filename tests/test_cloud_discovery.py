import csv
import io
import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.error import HTTPError

import cloud_discovery as c

NOW = datetime(2026, 11, 29, 22, tzinfo=timezone.utc)
EVENT = dict(organizer='Example Center', source_url='https://example.org/',
             identity_url='https://example.org/events', evidence_url='https://example.org/family',
             url='https://example.org/family', title='Family Night', start='2026-12-04', end='2026-12-04',
             time='7 PM', tz='America/New_York', kind='local', state='NJ', city='Edison', venue='Example Hall',
             title_quote='Family Night', date_quote='December 4, 2026',
             venue_quote='Example Hall in Edison, NJ', time_quote='7 PM')
BODY = '<main>Example Center Family Night December 4, 2026 at 7 PM Example Hall in Edison, NJ</main>'


def feed(events, started=NOW):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['run_started_at', 'public_event_batch_json'])
    writer.writerow([started.isoformat(), json.dumps(dict(events=events, gaps=[]))])
    return output.getvalue()


class ReviewedFixtures:
    def setUp(self):
        import mosque_affiliations as m
        # Evidence fixtures are dated before NOW; production review dates never change.
        def dated(profile):
            return dict(profile, reviewed_at='2026-11-01', expires_at='2027-01-30T00:00:00Z')
        example = dict(id='example', name='Example Center', official_host='example.org',
                       source_ids=['example'], approval_state='approved', tz='America/New_York')
        registry = dict(m.REGISTRY, mosques=[dated(p) for p in m.REGISTRY['mosques']] + [dated(example)])
        for name, value in [('REGISTRY', registry), ('ORGANIZERS', [dated(p) for p in m.ORGANIZERS])]:
            patcher = patch.object(m, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class CloudTests(ReviewedFixtures, unittest.TestCase):
    def test_reviewed_spellings_require_exact_postal_location(self):
        from cloud_discovery import organizer_named
        profile = dict(name='Masjid Al Noor', official_host='fixture.org', _directory_profile=True,
                       city='Edison', state='NJ', address='12345 Example Road, Edison, NJ 08817, US')
        text = 'Masjid An Nour 12345 Example Rd Edison NJ 08817'
        self.assertTrue(organizer_named(profile, text))
        self.assertFalse(organizer_named(profile, text.replace('08817','08816')))
        self.assertFalse(organizer_named(profile, text.replace('An Nour','Salam')))
        self.assertFalse(organizer_named(dict(profile,_directory_profile=False), text))
        other = dict(profile, name='Example Community Mosque - ECMN', official_host='ecmn.org')
        self.assertTrue(organizer_named(other,text.replace('Masjid An Nour','ECMN')))


    def test_verifier_never_follows_an_unchecked_organizer_redirect(self):
        from urllib.request import Request
        handler = c.SafeRedirect()
        for destination in ('https://example.org/blocked', 'https://other.org/event'):
            with patch.object(c, 'public_host') as check, self.assertRaisesRegex(ValueError, 'renewed access review'):
                handler.redirect_request(Request('https://example.org/events'), None, 302, 'redirect', {}, destination)
            check.assert_not_called()

    def test_verifier_rejects_html_challenge_and_oversized_robots(self):
        for body in ('<html>Just a moment</html>', 'Verify you are human', 'x' * 128001):
            c.read_page.cache_clear()
            with patch.object(c, 'read', return_value=body) as read, self.assertRaisesRegex(ValueError, 'robots policy'):
                c.read_page('https://example.org/event')
            read.assert_called_once_with('https://example.org/robots.txt')
        c.read_page.cache_clear()

    def test_reviewed_host_corrects_research_name_and_still_requires_identity(self):
        item = dict(EVENT, source_url='https://mcmcnj.org/', identity_url='https://mcmcnj.org/events',
                    url='https://mcmcnj.org/family', evidence_url='https://mcmcnj.org/family',
                    organizer='Middlesex County Muslim Community')
        body = BODY.replace('Example Center', 'Muslim Center of Middlesex County')
        self.assertEqual(c.verify(item, NOW, lambda _: body)[0]['organizer'], 'Muslim Center of Middlesex County')
        with self.assertRaisesRegex(ValueError, 'identity'):
            c.verify(item, NOW, lambda _: BODY)

    def test_matching_structured_event_supports_date_without_trusting_research_quote(self):
        facts = {'@type': 'Event', 'name': EVENT['title'], 'url': EVENT['url'],
                 'startDate': '2026-12-04T19:00:00-05:00', 'endDate': '2026-12-04T20:00:00-05:00',
                 'eventStatus': 'https://schema.org/EventScheduled',
                 'location': {'@type': 'Place', 'name': 'Example Hall', 'address': {
                     'addressLocality': 'Edison', 'addressRegion': 'NJ', 'addressCountry': 'US'}}}
        item = dict(EVENT, date_quote='Dec 4', venue_quote='Example Hall')
        def verify(data, visible=''):
            body = '<script type="application/ld+json">' + json.dumps(data) + '</script>' + visible
            return c.verify(item, NOW, lambda url: body if url == item['evidence_url'] else BODY)
        self.assertEqual(len(verify(facts)), 1)
        other = dict(facts, name='Other program', url='https://example.org/other',
                     eventStatus='https://schema.org/EventCancelled', description='Other program cancelled')
        self.assertEqual(len(verify([facts, other])), 1)
        self.assertEqual(verify(dict(facts, description='Snacks after Isha'))[0]['time'], '7 PM')
        for changes in [dict(eventStatus='https://schema.org/EventCancelled'), dict(description='Event postponed'),
                        dict(startDate='2027-12-04T19:00:00-05:00'), dict(name='Changed program'),
                        dict(startDate='2026-12-04T19:00:00'), dict(location={'name': 'Other Hall'}),
                        dict(startDate='2026-12-04T20:00:00-05:00')]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify(dict(facts, **changes))
        with self.assertRaisesRegex(ValueError, 'cancellation'):
            verify(facts, 'This event is cancelled')
        with self.assertRaisesRegex(ValueError, 'cancellation'):
            verify([facts, other], 'Family Night is cancelled')
        with self.assertRaisesRegex(ValueError, 'cancellation'):
            verify(dict(facts, url=None, eventStatus='https://schema.org/EventCancelled',
                        startDate='2026-12-05T19:00:00-05:00'), BODY)
        online = dict(item, kind='online', city='', state='', venue='Unverified venue text')
        payload = dict(facts, location={'@type': 'VirtualLocation'})
        body = '<script type="application/ld+json">' + json.dumps(payload) + '</script>'
        result = c.verify(online, NOW, lambda url: body if url == item['evidence_url'] else BODY)
        self.assertEqual(result[0]['venue'], 'Online — check organizer')

    def test_online_formats_survive_collection_and_verification(self):
        lead = {'source_url': EVENT['source_url'], 'url': EVENT['url']}
        event = {'@type': 'Event', 'name': EVENT['title'], 'startDate': '2026-12-04T19:00:00-05:00'}
        calendar = ('BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Family Night\n'
                    'DTSTART;TZID=America/New_York:20261204T190000\nLOCATION:Online\n'
                    'END:VEVENT\nEND:VCALENDAR')
        bodies = [calendar]
        for kind in ('VirtualLocation', 'https://schema.org/VirtualLocation', 'http://schema.org/VirtualLocation'):
            facts = dict(event, location={'@type': kind})
            bodies.append('<script type="application/ld+json">' + json.dumps(facts) + '</script>')
        for body in bodies:
            with self.subTest(body=body):
                def read(url):
                    return body if url == lead['url'] else BODY
                candidate, = c.structured_candidates(lead, read, NOW)
                verified, = c.verify(candidate, NOW, read)
                self.assertEqual((verified['kind'], verified['url']), ('online', EVENT['url']))
        self.assertEqual(c.structured_candidates(lead, lambda _: calendar.replace('LOCATION:Online', 'LOCATION:Online registration only'), NOW), [])

    def test_only_exact_official_structured_cancellation_can_suppress_other_copies(self):
        facts = {'@type': 'Event', 'name': EVENT['title'], 'url': EVENT['url'],
                 'startDate': '2026-12-04T19:00:00-05:00', 'endDate': '2026-12-04T20:00:00-05:00',
                 'eventStatus': 'https://schema.org/EventCancelled',
                 'location': {'@type': 'Place', 'name': 'Example Hall', 'address': {
                     'addressLocality': 'Edison', 'addressRegion': 'NJ', 'addressCountry': 'US'}}}
        def body(data):
            return '<script type="application/ld+json">' + json.dumps(data) + '</script>'
        with self.assertRaises(c.VerifiedCancellation) as caught:
            c.verify(EVENT, NOW, lambda url: body(facts) if url == EVENT['url'] else BODY)
        self.assertEqual(c.failure_reason(caught.exception), 'verified_cancellation')
        for changes in [dict(eventStatus='https://schema.org/EventPostponed'),
                        dict(eventStatus='https://schema.org/EventRescheduled'),
                        dict(eventStatus='https://schema.org/EventScheduled', description='Cancelled elsewhere'),
                        dict(url='https://example.org/other'), dict(url=None), dict(name='Other event'),
                        dict(startDate='2026-12-05T19:00:00-05:00'), dict(startDate='2026-12-04T19:00:00'),
                        dict(startDate='2026-12-04T19:00:00-08:00'), dict(startDate='2026-12-04T20:00:00-05:00'),
                        dict(location={'@type': 'Place', 'name': 'Different Hall'})]:
            with self.subTest(changes=changes):
                self.assertFalse(c.confirmed_cancellation(body(dict(facts, **changes)), EVENT))
        self.assertFalse(c.confirmed_cancellation('This event was cancelled', EVENT))
        self.assertFalse(c.confirmed_cancellation(body(facts) + 'Family Night has been rescheduled.', EVENT))
        self.assertFalse(c.confirmed_cancellation(body([facts, dict(facts, eventStatus='https://schema.org/EventScheduled')]), EVENT))
        third_party = dict(EVENT, evidence_url='https://tickets.example.org/event')
        self.assertFalse(c.confirmed_cancellation(body(dict(facts, url=third_party['evidence_url'])), third_party))
        self.assertFalse(c.confirmed_cancellation(body(facts), dict(EVENT, source_url=EVENT['url'])))
        import discovery_state as state
        original_verify = c.verify
        with patch.object(c, 'native_intake', return_value=([(EVENT, NOW)], NOW, {})), \
             patch.object(state, 'load', return_value=[]), patch.object(state, 'save') as save, \
             patch.object(c, 'verify', side_effect=lambda item, now: original_verify(
                 item, now, lambda url: body(facts) if url == EVENT['url'] else BODY)):
            self.assertEqual(c.load(NOW), [])
        self.assertEqual(c.CANCELLED_EVENTS, [EVENT])
        self.assertEqual(c.REPORT['reasons'], {'verified_cancellation': 1})
        save.assert_called_once_with([])
        c.CANCELLED_EVENTS.clear()

    def test_parallel_url_expansion_preserves_order_and_unavailable_evidence(self):
        import discovery_state as state
        leads = [{'source_url': 'https://example.org/', 'url': 'https://example.org/' + name}
                 for name in ('first', 'blocked', 'last')]
        def expand(item, **kwargs):
            if item == leads[1]:
                raise OSError('blocked source details must not leak')
            return [dict(EVENT, title=item['url'].rsplit('/', 1)[-1], url=item['url'], evidence_url=item['url'])]
        with patch.object(c, 'native_intake', return_value=([(item, NOW) for item in leads], NOW, {})), \
             patch.object(c, 'structured_candidates', side_effect=expand), \
             patch.object(state, 'load', return_value=[]), patch.object(state, 'save'), \
             patch.object(c, 'verify', side_effect=lambda item, now: [item]), \
             patch('mosque_affiliations.organizer_profile', return_value={'id': 'approved'}):
            rows = c.load(NOW)
        self.assertEqual([row['title'] for row in rows], ['first', 'last'])
        self.assertEqual(c.UNAVAILABLE_URLS, {'https://example.org/blocked'})
        self.assertEqual(c.REPORT['reasons'], {'source_unavailable': 1})
        self.assertEqual(c.REPORT['page_outcomes'], {'with_candidates': 2, 'unavailable': 1})
        self.assertEqual(c.REPORT['expansion_errors'], 1)

    def test_load_retries_rotated_candidates_and_reports_fixed_reasons(self):
        import discovery_state as state
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            saved_load, saved_save = state.load, state.save
            with patch.object(state, 'load', side_effect=lambda: saved_load(path)), \
                 patch.object(state, 'save', side_effect=lambda entries: saved_save(entries, path)), \
                 patch.object(c, 'native_intake', side_effect=lambda now, fetch: c.intake(fetch(c.FEED), now)), \
                 patch.object(c, 'read') as read, patch.object(c, 'verify') as verify, \
                 patch('mosque_affiliations.organizer_profile', return_value={'id': 'reviewed'}):
                read.return_value = feed([EVENT])
                verify.side_effect = OSError('Do not expose raw diagnostic or private URL')
                self.assertEqual(c.load(NOW), [])
                self.assertEqual(c.REPORT['reasons'], {'source_unavailable': 1})
                self.assertEqual(c.REPORT['pending'], 1)
                read.return_value = feed([], NOW + timedelta(days=1))
                verify.side_effect = None
                verify.return_value = [dict(EVENT)]
                self.assertEqual(len(c.load(NOW + timedelta(days=1))), 1)
                self.assertEqual(c.REPORT['retried'], 1)
                self.assertEqual(c.REPORT['pending'], 0)
                self.assertEqual(saved_load(path), [])

    def test_verified_facts_keep_public_links_and_expiry(self):
        event, = c.verify(EVENT, NOW, lambda _: BODY)
        self.assertEqual(event['verified_at'], NOW.isoformat())
        self.assertEqual(event['expires_at'], (NOW + timedelta(days=7)).isoformat())
        self.assertEqual(event['evidence_url'], EVENT['evidence_url'])
        self.assertNotIn('title_quote', event)

    def test_national_discovery_uses_venue_timezone(self):
        item = dict(EVENT, kind='national', state='IL', city='Chicago', tz='America/Chicago')
        body = BODY.replace('Edison, NJ', 'Chicago, IL')
        item['venue_quote'] = 'Example Hall in Chicago, IL'
        self.assertEqual(c.verify(item, NOW, lambda _: body)[0]['tz'], 'America/Chicago')
        for tz in ('Europe/London', 'UTC'):
            with self.assertRaises(ValueError):
                c.verify(dict(item, tz=tz), NOW, lambda _: body)
        with self.assertRaises(ValueError):
            c.verify(dict(EVENT, tz='America/Chicago'), NOW, lambda _: BODY)

    def test_rejects_invented_year_venue_time_title_and_identity(self):
        for changes in [dict(date_quote='December 4, 2027'), dict(start='2027-12-04', end='2027-12-04'),
                        dict(venue='Different Hall'), dict(time='8 PM'), dict(title='Different Event'),
                        dict(source_url='https://other.org/', identity_url='https://other.org/'), dict(attendee_email='private'),
                        dict(title='Jummah Prayer'), dict(identity_url='https://other.org/'), dict(end='2026-12-03')]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                c.verify(dict(EVENT, **changes), NOW, lambda _: BODY)

    def test_private_url_rejected_before_any_fetch(self):
        with self.assertRaises(ValueError):
            c.verify(dict(EVENT, evidence_url='https://script.google.com/macros/s/private/exec'), NOW,
                     lambda _: self.fail('must not fetch'))

    def test_cancelled_and_script_only_evidence_not_published(self):
        for body in [BODY + ' Event cancelled', '<script>' + BODY + '</script>']:
            with self.assertRaises(ValueError):
                c.verify(EVENT, NOW, lambda _: body)

    def test_platform_requires_explicit_official_link(self):
        item = dict(EVENT, evidence_url='https://tickets.example.org/42', url='https://tickets.example.org/42')
        with self.assertRaises(ValueError):
            c.verify(item, NOW, lambda _: BODY)
        result = c.verify(item, NOW, lambda _: BODY + '<a href="https://tickets.example.org/42">Register</a>')
        self.assertEqual(len(result), 1)

    def test_google_envelope_is_not_published_or_fetched(self):
        self.assertEqual(c.clean_url('https://www.google.com/url?q=https%3A%2F%2Fexample.org%2Ffamily&sa=E'), EVENT['url'])
        with self.assertRaises(ValueError):
            c.clean_url('https://www.google.com/url?q=https%3A%2F%2Flocalhost%2Fsecret')

    def test_separate_url_components_preserve_exact_https_link(self):
        item = {k: v for k, v in EVENT.items() if k not in c.d.URL_FIELDS}
        item.update(website_host='example.org', event_host='example.org', identity_path='/events', event_path='/family')
        self.assertEqual(c.verify(item, NOW, lambda _: BODY)[0]['url'], EVENT['url'])
        wrapped = 'https://www.google.com/url?q=https%3A%2F%2Fexample.org&sa=E'
        self.assertEqual(c.verify(dict(item, website_host=wrapped, event_host=wrapped), NOW, lambda _: BODY)[0]['url'], EVENT['url'])
        for change in [dict(event_host='localhost'), dict(event_path='//private/path'),
                       dict(event_path='/event with spaces'), dict(event_host='[link removed]')]:
            with self.assertRaises(ValueError):
                c.verify(dict(item, **change), NOW, lambda _: self.fail('must reject before fetch'))

    def test_old_and_future_intake_fail_without_freshness_reset(self):
        for started in [NOW - timedelta(hours=37), NOW + timedelta(minutes=1)]:
            with self.assertRaises(ValueError):
                c.batches(feed([EVENT], started), NOW)
        self.assertEqual(c.batches(feed([]), NOW), ([], NOW))
        self.assertEqual(len(c.batches(feed([EVENT, EVENT]), NOW)[0]), 1)

    def test_workspace_timestamp_and_explicit_date_matching(self):
        self.assertEqual(c.run_time('November 29, 2026 at 5:00 PM EST'), NOW)
        self.assertEqual(c.run_time('November 29, 2026 at 5 PM EST'), NOW)
        with self.assertRaises(ValueError):
            c.run_time('November 29, 2026 at 5:00 PM EDT')
        self.assertTrue(c.contains_date('December 4th, 2026', '2026-12-04'))
        self.assertFalse(c.contains_date('December 14, 2026', '2026-12-04'))
        self.assertFalse(c.contains_date('December 4', '2026-12-04'))

    def test_robots_access_denial_is_not_treated_as_missing(self):
        for status in (401, 403, 429):
            c.read_page.cache_clear()
            with patch.object(c, 'read', side_effect=HTTPError('https://example.org/robots.txt', status, 'denied', {}, None)):
                with self.assertRaises(HTTPError):
                    c.read_page('https://example.org/family')

    def test_network_guard_rejects_private_dns(self):
        with patch('socket.getaddrinfo', return_value=[(0, 0, 0, '', ('127.0.0.1', 443))]):
            with self.assertRaises(ValueError):
                c.public_host('https://example.org/')


if __name__ == '__main__':
    unittest.main()

class StructuredIntakeTests(ReviewedFixtures, unittest.TestCase):
    def test_structured_candidate_intake_and_official_jsonld(self):
        import csv, io
        out=io.StringIO(); w=csv.writer(out)
        w.writerow(['run_started_at','public_event_batch_json'])
        candidate={'source_url':'https://mcmcnj.org/','url':'https://mcmcnj.org/family'}
        w.writerow([NOW.isoformat(),json.dumps({'version':2,'events':[],'candidates':[candidate],'gaps':[]})])
        self.assertEqual(c.batches(out.getvalue(),NOW)[0],[candidate])
        event={'@type':'Event','name':'Family Night','url':candidate['url'], 'startDate':'2026-12-05T18:00:00-05:00','endDate':'2026-12-05T20:00:00-05:00','eventStatus':'https://schema.org/EventScheduled','location':{'@type':'Place','name':'MCMC','address':{'streetAddress':'1000 Hoes Lane','addressLocality':'Piscataway','addressRegion':'NJ','addressCountry':'US'}}}
        body='<script type="application/ld+json">'+json.dumps(event)+'</script>'
        rows=c.structured_candidates(candidate,lambda _:body)
        self.assertEqual(rows[0]['start'],'2026-12-05')
        self.assertEqual(rows[0]['organizer'],'Muslim Center of Middlesex County')
        self.assertEqual(len(c.verify(rows[0],NOW,lambda url:body if url==candidate['url'] else 'Muslim Center of Middlesex County')),1)
        with self.assertRaises(ValueError):c.structured_candidates(dict(candidate,url='https://unknown.example/event'),lambda _:body)

    def test_malformed_structured_location_is_not_a_whole_source_crash(self):
        candidate={'source_url':'https://mcmcnj.org/','url':'https://mcmcnj.org/family'}
        event={'@type':'Event','name':'Family','startDate':'2026-12-05T18:00:00-05:00','location':'MCMC'}
        body=lambda:'<script type="application/ld+json">'+json.dumps(event)+'</script>'
        self.assertEqual(c.structured_candidates(candidate,lambda _:body()),[])
        event['startDate']=123
        self.assertEqual(c.structured_candidates(candidate,lambda _:body()),[])

    def test_calendar_index_can_attest_to_same_site_detail_link(self):
        lead={'source_url':'https://mcmcnj.org/','url':'https://mcmcnj.org/calendar'}
        event={'@type':'Event','name':'Family Night','url':'https://mcmcnj.org/family','startDate':'2026-12-05T18:00:00-05:00','location':{'@type':'Place','address':{'streetAddress':'1000 Hoes Lane','addressLocality':'Piscataway','addressRegion':'NJ','addressCountry':'US'}}}
        body='<script type="application/ld+json">'+json.dumps(event)+'</script>'
        with patch.object(c,'structured_candidates',return_value=c.structured_candidates(lead,lambda _:body)):
            rows,invalid,_=c.expand_observation((lead,NOW),NOW)
        self.assertEqual(invalid,0)
        verified=c.verify(rows[0][0],NOW,lambda url:body if url==lead['url'] else 'Muslim Center of Middlesex County')
        self.assertEqual(verified[0]['url'],event['url'])
        self.assertEqual(verified[0]['evidence_url'],lead['url'])
        for bad in ('https://mcmcnj.org/unrelated','https://other.example/family'):
            with self.assertRaises(ValueError):
                c.verify(dict(rows[0][0],url=bad),NOW,lambda url:body if url==lead['url'] else 'Muslim Center of Middlesex County')

    def test_plain_text_cannot_attest_to_a_different_detail_link(self):
        with self.assertRaises(ValueError):
            c.verify(dict(EVENT,url='https://example.org/unrelated'),NOW,lambda _:BODY)

class CalendarInputIntegrity(ReviewedFixtures,unittest.TestCase):
    def test_html_in_place_of_an_ical_export_is_not_a_verified_empty(self):
        item=dict(source_url=EVENT['source_url'],url='https://example.org/events?ical=1')
        for body in ('<html><body>Redirecting...</body></html>','BEGIN:VCALENDAR\nBEGIN:VEVENT'):
            with self.assertRaisesRegex(ValueError,'Incomplete calendar export'):
                c.structured_candidates(item,lambda _:body,NOW)
        self.assertEqual(c.structured_candidates(item,lambda _:'BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR',NOW),[])

    def test_identity_challenge_does_not_withdraw_an_entire_calendar(self):
        with self.assertRaises(OSError):
            c.verify(dict(EVENT),NOW,fetch=lambda _:'<title>Just a moment...</title>')

    def test_incomplete_inner_component_or_html_cannot_establish_empty_calendar(self):
        for suffix in ['events/export','events/ical/','calendar.ics','events/?ical=1']:
            lead=dict(source_url=EVENT['source_url'],url='https://example.org/'+suffix)
            for body in ['BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Class\nEND:VCALENDAR',
                         'BEGIN:VCALENDAR\nBEGIN:VEVENT\nEND:VEVENT\nEND:VCALENDAR',
                         '<html>Gateway error</html>']:
                with self.subTest(suffix=suffix,body=body), self.assertRaisesRegex(ValueError,'Incomplete calendar export'):
                    c.structured_candidates(lead,lambda _:body,NOW)
