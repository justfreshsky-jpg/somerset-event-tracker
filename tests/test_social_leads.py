"""Synthetic profiles only. Never contact a directory or social provider."""
from datetime import datetime, timezone
import hashlib
import io
import json
import unittest
from unittest.mock import Mock, patch
import zipfile

import directory_discovery as directory


NOW = datetime(2026, 12, 13, 1, tzinfo=timezone.utc)
PROFILE = 'https://prayersconnect.com/mosques/84000001-example-mosque-edison-new-jersey-united-states'
KEY = directory.candidate_id(PROFILE)
REFERENCE = 'https://eastcoastmuslim.com/masjids/example'
OWNER = 'https://www.facebook.com/FixtureMosque'
EAST = dict(url=REFERENCE + '/', name='Example Mosque', street='12 E Main St', city='Edison',
            state='NJ', lat=40.5204, lng=-74.38, phone='not-exported')
SOCIAL = (f'<link rel="canonical" href="{OWNER}/"><meta property="og:title" content="Example Mosque">'
          '<meta property="og:description" content="12 East Main Street, Edison, NJ 08817">')


@patch('source_policy.SOCIAL_READS', True)  # Historical lead compatibility.
class SocialLeads(unittest.TestCase):
    def collect(self, *, pc=None, east=None, body=SOCIAL, read=None, site=None):
        profile = dict(id=84000001, country='United States', hidden=False, kind='mosque', name='Example Mosque',
                       address='12 East Main Street, Edison, NJ 08817', city='Edison', state='New Jersey',
                       latitude=40.52, longitude=-74.38, timezone='America/New_York',
                       facebook=OWNER, description='not-exported', denomination='not-exported')
        profile.update(pc or {})
        payload = json.dumps({'props': {'pageProps': {'mosque': profile}}})
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('masjids.geojson', json.dumps({'type': 'FeatureCollection',
                'features': [{'properties': p} for p in east or [EAST]]}))
        pages = {directory.SITEMAP: f'<urlset><url><loc>{PROFILE}</loc></url></urlset>'.encode(),
                 directory.DOWNLOAD: archive.getvalue(),
                 PROFILE: f'<script id="__NEXT_DATA__">{payload}</script>'.encode()}
        return directory.collect(0, NOW, pages.__getitem__,
                                 social_readers=(read or (lambda _: body), site or (lambda _: self.fail())))

    def test_hash_binds_exact_account_and_keeps_handles_out_of_all_public_files(self):
        read = Mock(return_value=SOCIAL)
        result = self.collect(pc={'facebook': 'http://WWW.Facebook.com/FixtureMosque/?mibextid=tracking'},
                              east=[dict(EAST, facebook='https://facebook.com/FixtureMosque')], read=read)
        read.assert_called_once_with(OWNER)
        state, files = directory.bootstrap(result, NOW)
        expected = dict(reference=REFERENCE, account_sha256=hashlib.sha256(OWNER.encode()).hexdigest(),
                        same_account=True)
        self.assertEqual(state['batch']['social_leads'], {KEY: expected})
        self.assertEqual(state['batch']['social_counts']['corroborated'], 1)
        self.assertIsNone(state['batch']['candidates'][0]['official_url'])
        for sensitive in ('facebook.com', 'FixtureMosque', 'not-exported', 'tracking', 'og:description'):
            self.assertNotIn(sensitive, json.dumps(files))

    def test_only_full_visible_identity_with_unambiguous_independent_record(self):
        result = self.collect(pc={'facebook': '@FixtureMosque'})
        self.assertFalse(result['social_leads'][KEY]['same_account'])
        for east in [
            [dict(EAST, name='Example Mosque of Edison')], [dict(EAST, city='Trenton')],
            [dict(EAST, state='NY')], [dict(EAST, lat=40.5212)], [dict(EAST, lng=None)],
            [dict(EAST, street='12 W Main Street')], [dict(EAST, source='Prayers Connect')],
            [dict(EAST, url='https://www.openstreetmap.org/node/2'), dict(EAST, city='Trenton')],
            [EAST, dict(EAST, url=REFERENCE + '-duplicate')],
            [EAST, EAST],
        ]:
            with self.subTest(east=east):
                self.assertFalse(self.collect(east=east)['social_leads'])
        for address in ['Main Street', '12', '12 Main', '12 East Main', '', 'P.O. Box 4']:
            with self.subTest(address=address):
                self.assertFalse(self.collect(pc={'address': address}, east=[dict(EAST, street=address)])['social_leads'])

    def test_explicit_same_platform_conflict_is_a_hold_even_during_outage(self):
        for body in [SOCIAL, 'Log in to continue']:
            result = self.collect(body=body, east=[dict(EAST, facebook='OtherMosque')])
            self.assertEqual(directory.inventory_files(result, NOW)[1]['social_leads'], {KEY: None})
        result = self.collect(east=[dict(EAST, instagram='OtherMosque')])
        self.assertFalse(result['social_leads'][KEY]['same_account'])

    def test_prefer_exact_corroborated_account_without_ever_looking_up_unlisted_accounts(self):
        instagram = 'https://www.instagram.com/FixtureMosque'
        read = Mock(side_effect=lambda url: SOCIAL.replace(OWNER, url))
        result = self.collect(pc={'instagram': '@FixtureMosque'},
                              east=[dict(EAST, instagram=instagram, twitter='UnusedHandle')], read=read)
        self.assertCountEqual([args.args[0] for args in read.call_args_list], [OWNER, instagram])
        self.assertEqual(result['social_leads'][KEY], dict(reference=REFERENCE, same_account=True,
                         account_sha256=hashlib.sha256(instagram.encode()).hexdigest()))
        for changes in ({'hidden': True}, {'kind': 'school'}, {'facebook': None}, {'website': 'https://example.org/'}):
            with self.subTest(changes=changes):
                read.reset_mock()
                self.assertFalse(self.collect(pc=changes, east=[dict(EAST, facebook=OWNER)], read=read)['social_leads'])
                read.assert_not_called()

    def test_blocked_or_wrong_page_never_produces_lead_even_with_two_matching_accounts(self):
        for body in ['', SOCIAL + ' Log in to continue', SOCIAL.replace('Example Mosque', 'Other Mosque'),
                     SOCIAL.replace('Edison', 'Trenton'), SOCIAL.replace('12 East', '112 East'),
                     SOCIAL.replace(OWNER, 'https://www.facebook.com/Unrelated')]:
            with self.subTest(body=body):
                result = self.collect(body=body, east=[dict(EAST, facebook=OWNER)])
                self.assertNotIn('social_leads', directory.inventory_files(result, NOW)[1])
        result = self.collect(read=Mock(side_effect=TimeoutError()))
        self.assertEqual(result['social_counts']['unavailable'], 1)
        self.assertFalse(result['social_leads'])

    def test_website_lead_has_priority_and_distinct_directory_ids_do_not_hide_it(self):
        home = 'https://example.org/'
        read = Mock()
        result = self.collect(east=[dict(EAST, website=home)], read=read)
        read.assert_not_called()
        self.assertEqual(result['website_leads'][KEY], {'url': home, 'reference': REFERENCE})
        self.assertFalse(result['social_leads'])
        result = self.collect(body=SOCIAL + f'<header><a href="{home}">Website</a></header>',
                              site=lambda _: f'<h1>Example Mosque</h1><a rel="me" href="{OWNER}">Account</a>')
        self.assertEqual(result['website_leads'][KEY], {'url': home, 'reference': PROFILE})
        self.assertFalse(result['social_leads'])

    def test_export_rejects_unexpected_fields_and_reference_substitution(self):
        for override in [dict(handle=OWNER), dict(reference=PROFILE), dict(account_sha256=OWNER), dict(same_account=1)]:
            result = self.collect()
            result['social_leads'][KEY].update(override)
            with self.assertRaisesRegex(ValueError, 'social account evidence'):
                directory.inventory_files(result, NOW)
