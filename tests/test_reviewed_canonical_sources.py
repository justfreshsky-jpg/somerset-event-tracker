from datetime import datetime, timezone
import unittest
from unittest.mock import patch

import central_mosques as mosques
import listing_sources as listings

NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)

class ReviewedCanonicalTests(unittest.TestCase):
    def test_known_configured_page_is_read_once_without_its_navigation_alias(self):
        canonical = 'https://example.org/programs/youth/'
        profile = {'id':'fixture','url':'https://example.org/','identity':'Official mosque',
                   'city':'Parlin','address':'Venue','extra_pages':[canonical]}
        calls=[]
        def read(url):
            calls.append(url)
            if url == profile['url']:
                return 'Official mosque <a href="/programs/youth">Youth</a>'
            if url == canonical:
                return '<html><body>Current official program page</body></html>'
            raise ValueError('Unchecked alias must not be read')
        with patch.object(mosques,'MOSQUES',[profile]):
            self.assertEqual(mosques.fetch_mosque('fixture',NOW,read),[])
        self.assertEqual(calls,[profile['url'],canonical])

    def test_unreviewed_link_still_uses_strict_reader_and_propagates_denial(self):
        profile = {'id':'fixture','url':'https://example.org/','identity':'Official mosque',
                   'city':'Parlin','address':'Venue'}
        def read(url):
            if url == profile['url']:
                return 'Official mosque <a href="/programs/new">New</a>'
            raise ValueError('Organizer disallows automated access')
        with patch.object(mosques,'MOSQUES',[profile]), self.assertRaisesRegex(ValueError,'disallows'):
            mosques.fetch_mosque('fixture',NOW,read)

    def test_same_ticket_id_uses_reviewed_canonical_url_and_other_ids_remain_distinct(self):
        old='https://www.eventbrite.com/e/old-title-tickets-123'
        canonical='https://www.eventbrite.com/e/current-title-tickets-123'
        another='https://www.eventbrite.com/e/other-title-tickets-456'
        calls=[]
        def read(url):
            calls.append(url)
            return f'<a href="{old}">Old title</a><a href="{another}">Other</a>' if '/o/' in url else 'fixture event'
        with patch.object(listings,'ICMC_URLS',[canonical]), patch.object(listings,'parse_listing',return_value=[]) as parser:
            self.assertEqual(listings.fetch_listing('icmc-listings',NOW,read),[])
        self.assertNotIn(old,calls)
        self.assertEqual(calls.count(canonical),1)
        self.assertIn(another,calls)
        self.assertEqual(parser.call_count,2)

    def test_canonical_registration_still_requires_ordinary_event_validation(self):
        canonical='https://www.eventbrite.com/e/current-title-tickets-123'
        with patch.object(listings,'ICMC_URLS',[canonical]), patch.object(listings,'parse_listing',side_effect=ValueError('Public event organizer changed')):
            with self.assertRaisesRegex(ValueError,'organizer changed'):
                listings.fetch_listing('icmc-listings',NOW,lambda _: 'No upcoming events')
