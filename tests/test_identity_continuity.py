"""Offline checks for monthly identity continuity. No real approvals or network."""
import copy
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import cloud_collect as c
import mosque_affiliations as roster
import test_cloud_collect as fixtures

NOW = datetime(2026, 12, 31, 5, tzinfo=timezone.utc)
HOME = 'https://www.iscj.org/'
GOOD = '<html><head><title>ISCJ — Islamic Society of Central Jersey</title></head><body>Address 4145 Route 1 South and Promenade Blvd Monmouth Junction, NJ 08852</body></html>'


def profile(key):
    return copy.deepcopy(next(p for p in roster.REGISTRY['mosques'] + roster.ORGANIZERS if p['id'] == key))


class Monthly(unittest.TestCase):
    def replay(self, p, pages, *, native=True):
        initial = copy.deepcopy(p)
        with patch.dict(roster.REGISTRY, mosques=[p]), patch.object(roster, 'ORGANIZERS', []), \
                fixtures.DiscoveryTests().offline_pages() as (data, calls):
            data.update(pages)
            result = c.collect_original(c.seeds(NOW), NOW, 10, native)
            c.validate_result(result)
            self.assertEqual(initial, p)
            self.assertEqual(set(result), {'batch','coverage'})
            self.assertEqual(result['coverage']['required'], 2)
            return result['coverage']['successful'], calls

    def test_scoped_live_identity_requires_both_checks_and_never_renews_grant(self):
        p = profile('iscj')
        self.assertEqual(self.replay(p, {HOME:GOOD}), (2, [HOME+'robots.txt', HOME]))
        self.assertEqual(self.replay(p, {HOME:GOOD}, native=False)[0], 1)
        for body in (GOOD.replace('ISCJ','Other'), GOOD.replace('4145','4245'),
                     GOOD.replace('Address','<template>Address').replace('</body>','</template></body>'),
                     GOOD.replace('</head>','<title>New owner</title></head>')):
            self.assertLess(self.replay(p,{HOME:body})[0],2)
        self.assertEqual(self.replay(p,{HOME+'robots.txt':'User-agent: *\nDisallow: /'}), (0,[HOME+'robots.txt']))

    def test_expired_held_future_or_unknown_identity_cannot_pass(self):
        for change in ({'_approval_hold':True},{'expires_at':'2026-12-31T00:00:00Z'},
                       {'reviewed_at':'2027-01-01'},{'reviewed_at':'invalid'}):
            p = dict(profile('iscj'), **change)
            with patch.dict(roster.REGISTRY,mosques=[p]),patch.object(roster,'ORGANIZERS',[]):
                self.assertEqual(c.identity_roles(NOW, {p['id']})['successful'],0)
        self.assertLess(self.replay(dict(profile('iscj'),id='unreviewed'),{HOME:GOOD})[0],2)

    def test_mcmc_uses_only_literal_site_settings_after_valid_feed(self):
        p = profile('mcmc')
        address = '1000 Hoes Lane, Piscataway, NJ 08854'
        data = dict(siteUrl='https://mcmcnj.org', siteTitle='MCMC', themeSettings={
            'footer':{'contact':{'address':address}}, 'organization':{'contactAddress':address},
            'about':{'body':'The Muslim Center of Middlesex County (MCMC) is a community center.'}})
        home = 'https://mcmcnj.org/'
        body = '<html><head><title>MCMC</title></head><script>window.MCMCData = '+json.dumps(data)+';</script></html>'
        feed = json.dumps(dict(status='connected',events=[]))
        passed,calls = self.replay(p,{c.MCMC_FEED:feed,home:body})
        self.assertEqual(passed,2)
        self.assertEqual(calls,[home+'robots.txt',c.MCMC_FEED,home])
        for invalid in (body.replace('<script>', '<!--<script>').replace('</script>', '</script>-->'),
                        body.replace('<script>', '<template><script>').replace('</script>', '</script></template>'),
                        body.replace('<html>', '<html>Access denied'),
                        body.replace('<html>', '<html>Please complete the captcha'),
                        body.replace('1000','2000',1),body.replace('MCMCData','Fake'),
                        body.replace('https://mcmcnj.org','https://other.example.org'),
                        body.replace(';</script>',';malicious();</script>')):
            self.assertEqual(self.replay(p,{c.MCMC_FEED:feed,home:invalid})[0],1)
        self.assertEqual(self.replay(p,{c.MCMC_FEED:feed,home+'robots.txt':'User-agent: *\nDisallow: /$'})[0],1)
        self.assertNotIn(home,self.replay(p,{c.MCMC_FEED:'{}'})[1])

    def test_directory_match_requires_reviewed_name_and_full_address(self):
        url='https://example.org/'
        p=dict(profile('iscj'),id='directory-00000000000000000000',name='Example Center',
               _directory_profile=True,address='1 Main Street, Brooklyn, NY 11226, US',
               identity_url=url,source_urls=[url],official_host='example.org')
        body='<html><main>Events and activities for Example Center, 1 Main St Brooklyn NY 11226.</main></html>'
        self.assertEqual(self.replay(p,{url:body})[0],2)
        for invalid in (body.replace('11226','11225'),body.replace('Example','Other')):
            self.assertEqual(self.replay(p,{url:invalid})[0],1)

    def test_protected_migration_neither_retries_nor_claims_new_evidence(self):
        import dynamic_organizers as m
        import cloud_discovery as cd
        p=dict(profile('iscj'),id=m.MOVE_KEY[0],official_host=m.MOVE_KEY[1],
               _directory_profile=True,name='Example Center',address='1 Main Street, Brooklyn, NY 11226, US',
               identity_url=m.OLD_ROOT,source_urls=[m.OLD_ROOT],reviewed_at='2026-12-23',
               _pending_root=m.NEW_ROOT,expires_at='2027-03-12T00:00:00Z')
        with patch.dict(roster.REGISTRY,mosques=[p]),patch.object(roster,'ORGANIZERS',[]), \
                fixtures.DiscoveryTests().offline_pages() as (pages,calls), \
                patch.object(cd,'read',side_effect=cd.OrganizerRedirect(m.NEW_ROOT,permanent=True)):
            pages[m.NEW_ROOT+'robots.txt']='User-agent: *\nDisallow: /'
            result=c.collect_original(c.seeds(NOW),NOW,10,True)
            c.mark_mosque_skips(result,NOW)
            self.assertEqual(result['coverage'],{'required':2,'successful':1})
            self.assertEqual(c.skipped_sources(result['batch']),{m.OLD_ROOT})
            self.assertIs(c.recover_collection(result,[m.OLD_ROOT]),result)
            self.assertEqual(calls,[m.NEW_ROOT+'robots.txt'])
            self.assertEqual(p['source_urls'],[m.OLD_ROOT])

    def test_isna_challenge_never_proves_identity_despite_expected_asset(self):
        from identity_continuity import matches
        p = profile('isna')
        body = ('<html><head><title>Islamic Society of North America - ISNA</title></head>'
                '<body><script src="/assets/index-abcd.js"></script></body></html>')
        self.assertTrue(matches(p, p['identity_url'], body))
        for message in ('Solve captcha', 'Please complete the captcha', 'Access denied'):
            self.assertFalse(matches(p, p['identity_url'], body.replace('<body>', '<body>'+message)))
