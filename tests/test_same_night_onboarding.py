import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import catalog_export
import cloud_collect
import cloud_discovery as cloud
import discovery
import discovery_state
import dynamic_organizers
import mosque_affiliations as affiliations
from refresh import build_catalog
from test_dynamic_organizers import profile, NOW, START


class SameNightOnboardingTests(unittest.TestCase):
    def setUp(self):
        self.profile = dynamic_organizers.profiles([profile()])[0]
        self.scan_started = START - timedelta(hours=3)
        self.body = '<main>Example Mosque</main><script type="application/ld+json">' + json.dumps({
            '@type': 'Event', 'name': 'Family Night',
            'url': 'https://example.org/events', 'startDate': '2026-12-04T19:00:00-05:00',
            'eventStatus': 'https://schema.org/EventScheduled',
            'location': {'@type': 'Place', 'address': {'streetAddress': '123 Main Street',
                'addressLocality': 'Philadelphia', 'addressRegion': 'PA', 'addressCountry': 'US'},
                'geo': {'latitude': 39.95, 'longitude': -75.16}}
        }) + '</script>'

    def test_grant_after_midnight_reaches_public_state_shard_same_morning(self):
        original_collect, original_expand, original_verify = cloud_collect.collect, cloud.structured_candidates, cloud.verify
        def collect(urls, budget):
            self.assertEqual(urls, ['https://example.org/events'])
            self.assertEqual(budget, 120)
            return original_collect(urls, scan_fn=lambda url, deadline: [{'source_url': url, 'url': url}], budget=budget)
        with patch.object(affiliations, 'REGISTRY', {'mosques': [self.profile]}), \
             patch.object(cloud, 'native_intake', return_value=([], self.scan_started, {})) as native, \
             patch.object(cloud_collect, 'collect', side_effect=collect), \
             patch.object(cloud, 'structured_candidates', side_effect=lambda item, now, social_scan: original_expand(item, lambda _: self.body, now, social_scan)), \
             patch.object(cloud, 'verify', side_effect=lambda item, now: original_verify(item, now, lambda _: self.body)), \
             patch.object(discovery_state, 'load', return_value=[]), patch.object(discovery_state, 'save'):
            catalog = build_catalog([discovery.SOURCE], lambda *_: cloud.load(NOW), [], NOW)
            self.assertEqual(catalog['sources'][0]['status'], 'ok')
            self.assertEqual(cloud.REPORT['new_organizer_coverage'], {'required': 1, 'successful': 1})
            self.assertEqual(catalog['events'][0]['url'], 'https://example.org/events')
            native.assert_called_once()
            with TemporaryDirectory() as folder:
                site = Path(folder)
                (site / 'events.json').write_text(json.dumps(catalog))
                index = catalog_export.export(site)
                self.assertEqual([s['state'] for s in index['states']], ['PA'])
                self.assertEqual(json.loads((site / 'catalog/us-PA.json').read_text())['events'][0]['title'], 'Family Night')
                self.assertEqual(json.loads((site / 'events.json').read_text())['events'], [])

    def test_old_pending_held_expired_grants_never_enter_supplement(self):
        variants = [dict(self.profile, approval_state='pending'), dict(self.profile, _approval_hold=True),
                    dict(self.profile, expires_at=(NOW-timedelta(seconds=1)).isoformat()),
                    dict(self.profile, reviewed_at=self.scan_started.isoformat())]
        with patch.object(affiliations, 'REGISTRY', {'mosques': variants}), patch.object(cloud_collect, 'collect') as collect:
            self.assertEqual(cloud.newly_approved_observations(NOW, self.scan_started), ([], {}))
            collect.assert_not_called()

    def test_new_source_failure_is_partial_not_a_healthy_empty_scan(self):
        result = {'batch': {'version': 2, 'events': [], 'candidates': [], 'gaps': ['deadline']},
                  'coverage': {'required': 1, 'successful': 0}}
        with patch.object(affiliations, 'REGISTRY', {'mosques': [self.profile]}), \
             patch.object(cloud, 'native_intake', return_value=([], self.scan_started, {})), \
             patch.object(cloud_collect, 'collect', return_value=result), \
             patch.object(discovery_state, 'load', return_value=[]), patch.object(discovery_state, 'save'):
            catalog = build_catalog([discovery.SOURCE], lambda *_: cloud.load(NOW), [], NOW)
            self.assertEqual(catalog['sources'][0]['status'], 'partial')
            self.assertEqual(cloud.REPORT['research_gaps'], {'deadline': 1})

    def test_late_size_and_redirect_failures_block_expansion_without_skip_credit(self):
        url = self.profile['source_urls'][-1]
        for message in ('Discovery page too large', 'Unexpected organizer redirect'):
            with self.subTest(message=message), patch.object(affiliations, 'REGISTRY', {'mosques': [self.profile]}), \
                 patch.object(cloud, 'SKIPPED_MOSQUE_SOURCES', set()), patch.object(cloud, 'FAILED_SCAN_KEYS', set()), \
                 patch.dict(cloud.REPORT, {}, clear=True), patch.object(cloud, 'public_host', side_effect=ValueError(message)):
                _, gaps = cloud.newly_approved_observations(NOW, self.scan_started)
                self.assertEqual(sum(gaps.values()), 1)
                self.assertIn(url, cloud.SKIPPED_MOSQUE_SOURCES)
                self.assertEqual(cloud.REPORT['new_organizer_mosque_skips'], 0)
                self.assertEqual(cloud.REPORT['new_organizer_coverage']['successful'], 0)

    def test_missing_original_scan_cannot_be_repaired_by_new_grants(self):
        with patch.object(cloud, 'native_intake', side_effect=ValueError('Original discovery missing')), \
             patch.object(cloud, 'newly_approved_observations') as supplemental:
            with self.assertRaises(ValueError): cloud.load(NOW)
            supplemental.assert_not_called()


    def test_recovery_receipt_does_not_hide_earlier_approved_missing_sources(self):
        result = {'batch': {'version': 2, 'events': [], 'candidates': [], 'gaps': []},
                  'coverage': {'required': 1, 'successful': 1}}
        with patch.object(affiliations, 'REGISTRY', {'mosques': [self.profile]}), \
             patch.object(cloud_collect, 'collect', return_value=result) as collect:
            cloud.newly_approved_observations(NOW, NOW, [])
            collect.assert_called_once_with(['https://example.org/events'], budget=120)
            collect.reset_mock()
            cloud.newly_approved_observations(NOW, NOW,
                [({'source_url': 'https://www.example.org/events/', 'url': 'https://www.example.org/events/'}, NOW)])
            collect.assert_not_called()
