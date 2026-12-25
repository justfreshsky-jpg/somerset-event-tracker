from collections import Counter
import copy
from datetime import datetime, timezone
import hashlib
import io
import json
import unittest
from unittest.mock import patch
import zipfile

import directory_discovery as q

NOW = datetime(2026, 12, 3, 7, 1, tzinfo=timezone.utc)
URL = 'https://prayersconnect.com/mosques/84000001-example-mosque-edison-new-jersey-united-states'


def html(**changes):
    value = dict(id=84000001, kind='mosque', country='United States', hidden=False, name='Example Mosque',
                 address='1 Main Street, Edison, NJ 08817', city='Edison', state='New Jersey', latitude=40.52,
                 longitude=-74.38, timezone='America/New_York', website='https://example.org/',
                 denomination='sunni', imam_email='private-contact@example.org', description='Not exported')
    value.update(changes)
    return ('<script id="__NEXT_DATA__" type="application/json">' + json.dumps({'props': {'pageProps': {'mosque': value}}}) + '</script>').encode()


def sitemap(urls):
    return ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join('<url><loc>' + u + '</loc></url>' for u in urls) + '</urlset>').encode()


def routed():
    return (r'<script data-tsr-stream-part="">unrelated</script>'
            r'<script data-tsr-stream-part="" type="text/javascript">'
            r'$_TSR.router=($R=>$R[0]={manifest:$R[1]={routes:$R[2]={}},matches:$R[9]=['
            r'$R[10]={i:"__root__#",s:"success",l:$R[11]={},ssr:!0},'
            r'$R[13]={i:"#mosques#$mosqueId#mosques#' + URL.rsplit('/', 1)[1] +
            r'",u:1700000000000,s:"success",l:$R[14]={id:84000001,name:"Example \x26 Co",'
            r'kind:"mosque",address:"1 Main Street",state:"New Jersey",city:"Edison",'
            r'country:"United States",timezone:"America/New_York",hidden:!1,'
            r'description:"\x3Cp>id:99,website:\"https://invalid.example/\"\x3C/p>",'
            r'images:$R[15]=[$R[16]={id:22,kind:"photo"}],other:$R[15],'
            r'latitude:40.52,longitude:-74.38,website:"example.org"},ssr:!0}],'
            r'dehydratedData:$R[17]={}})($R["tsr"])</script>').encode()


def archive(**changes):
    value = {'type': 'FeatureCollection', 'features': [{'properties': {'url': 'https://eastcoastmuslim.com/masjids/example/',
        'name': 'Example Mosque', 'street': '1 Main Street', 'city': 'Edison', 'state': 'NJ', 'lat': 40.52,
        'lng': -74.38, 'website': 'https://example.org/', 'time_zone': 'America/New_York', 'phone': 'not-exported'}}]}
    value['features'][0]['properties'].update(changes)
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as file:
        file.writestr('masjids.geojson', json.dumps(value))
    return output.getvalue()


def identity(event='schedule'):
    env = dict(GITHUB_REPOSITORY='justfreshsky-jpg/somerset-event-tracker', GITHUB_REF='refs/heads/main',
               GITHUB_RUN_ID='1234', GITHUB_RUN_ATTEMPT='1', GITHUB_EVENT_NAME=event, GITHUB_SHA='a' * 40,
               SCHEDULE_EXPRESSION='0 05 * * *')
    run = dict(id=1234, run_attempt=1, event=event, head_sha='a' * 40, head_branch='main',
               path='.github/workflows/pages.yml', run_started_at='2026-12-03T05:00:01Z', created_at='2026-12-03T05:00:00Z')
    return env, run


class DirectoryTests(unittest.TestCase):
    def test_malformed_optional_archive_preserves_primary(self):
        for raw in (b'[]',b'null',b'{"type":"FeatureCollection","features":[{"properties":null}]}'):
            data = io.BytesIO()
            with zipfile.ZipFile(data,'w') as archive_file:
                archive_file.writestr('masjids.geojson',raw)
            pages = {q.SITEMAP:sitemap([URL]),q.DOWNLOAD:data.getvalue(),URL:html()}
            result = q.collect(0,NOW,pages.__getitem__)
            env, run = identity()
            current,_ = q.manifest({},result,run,env,NOW)
            self.assertEqual(current['scheduled']['2026-12-03']['coverage'],dict(required=2,successful=1))
            self.assertEqual(len(current['batch']['candidates']),1)

    def test_denied_supplement_never_stops_primary_or_retries_the_denial(self):
        from urllib.error import HTTPError
        denied = 'https://eastcoastmuslim.com/robots.txt'
        for blocked in (denied, q.DOWNLOAD):
            calls = Counter()
            def opened(request, **kwargs):
                url = request.full_url
                calls[url] += 1
                if url == blocked:
                    raise HTTPError(url,403,'no',{},None)
                if url.endswith('/robots.txt'):
                    return io.BytesIO(b'User-agent: *\\nAllow: /')
                return io.BytesIO({q.SITEMAP:sitemap([URL]),URL:html()}[url])
            with patch('cloud_discovery.public_host'), patch.object(q,'build_opener') as opener, patch.object(q.time,'sleep'):
                opener.return_value.open.side_effect = opened
                result = q.collect(0,NOW)
            self.assertEqual(calls[blocked],1)
            self.assertEqual(calls[q.DOWNLOAD],int(blocked==q.DOWNLOAD))
            self.assertEqual(calls[URL],1)
            env, run = identity()
            current, files = q.manifest({},result,run,env,NOW)
            self.assertEqual(current['scheduled']['2026-12-03']['coverage'],dict(required=2,successful=1))
            self.assertEqual(current['batch']['directory_mode'],'primary-only')
            self.assertNotIn('full_recheck',current['batch'])
            self.assertEqual(len(current['inventory']['sources']),1)
            self.assertEqual(current['profile_checks'],dict(required=1,successful=1))
            self.assertNotIn('place_matches',current['batch'])
            self.assertNotIn('eastcoastmuslim.com',''.join(files.values()))

    def test_owner_primary_scan_is_manual_and_skips_optional_index_and_publication(self):
        import refresh_due,tempfile,os
        pages = {q.SITEMAP:sitemap([URL]),URL:html()}
        result = q.collect(0,NOW,pages.__getitem__,primary_only=True)
        env, run = identity('workflow_dispatch')
        current,_ = q.manifest({},result,run,env,NOW)
        self.assertFalse(current['scheduled'])
        self.assertEqual(current['batch']['directory_mode'],'primary-only')
        self.assertIs(current['batch']['full_recheck'],True)
        self.assertEqual(current['latest_manual']['coverage'],dict(required=2,successful=1))
        with tempfile.NamedTemporaryFile() as f, patch.dict(os.environ,dict(env,GITHUB_OUTPUT=f.name,PRIMARY_DIRECTORY_ONLY='true')):
            refresh_due.main()
            output=dict(line.split('=',1) for line in f.read().decode().splitlines())
            self.assertEqual([output[k] for k in ['refresh','discovery','automatic']],['false']*3)
            self.assertEqual(output['directory'],'true')

    def test_website_optional_place_pairing_does_not_export_provider_metadata(self):
        for site in (None, 'https://example.org/'):
            pages = {q.SITEMAP: sitemap([URL]), q.DOWNLOAD: archive(website=None), URL: html(website=site)}
            result = q.collect(0, NOW, pages.__getitem__)
            _, batch, _ = q.inventory_files(result, NOW)
            self.assertEqual(set(batch['place_matches']), {q.candidate_id(URL)})
            self.assertNotIn('denomination', json.dumps(batch))
            self.assertNotIn('private-contact', json.dumps(batch))
            result['place_matches'][q.candidate_id(URL)] = URL
            with self.assertRaises(ValueError):
                q.inventory_files(result, NOW)
            for bad in [dict(source='Prayers Connect'), dict(city='Newark'), dict(street='12 Main Road'),
                        dict(name='Different Center'), dict(lat=41)]:
                pages[q.DOWNLOAD] = archive(**bad)
                self.assertFalse(q.collect(0, NOW, pages.__getitem__)['place_matches'])

    def test_server_route_extracts_only_matched_profile_facts(self):
        result = q.prayers_profile(routed(), URL, NOW)
        self.assertEqual(result, q.prayers_profile(html(name='Example & Co', address='1 Main Street'), URL, NOW))
        with self.assertRaises(q.ExcludedProfileKind):
            q.prayers_profile(routed().replace(b'kind:"mosque"', b'kind:"school"'), URL, NOW)

    def test_server_route_rejects_ambiguous_hidden_unrelated_and_executable_data(self):
        page = routed()
        for bad in [page + html(), page + page, page.replace(b'!1', b'!0'),
                    page.replace(b'id:84000001', b'id:9'), page.replace(b'Id#mosques#84', b'Id#mosques#85'),
                    page.replace(b'United States', b'Canada'), page.replace(b'success', b'error'),
                    page.replace(b'hidden:!1', b'hidden:!0,hidden:!1'),
                    page.replace(b'hidden:!1', b'hidden:someCall()'),
                    page.replace(b'hidden:!1', b'hidden:' + b'[' * 500)]:
            with self.assertRaises(ValueError):
                q.prayers_profile(bad, URL, NOW)

    def test_evening_recovers_temporary_policy_and_index_without_manual_input(self):
        import time
        calls = Counter()
        pages = {q.SITEMAP: sitemap([URL]), q.DOWNLOAD: archive(), URL: html()}
        def opened(request, **kwargs):
            url = request.full_url
            calls[url] += 1
            if url.endswith('/robots.txt'):
                if 'prayersconnect' in url and calls[url] == 1:
                    raise TimeoutError()
                return io.BytesIO(b'User-agent: *\\nAllow: /')
            if url == q.DOWNLOAD and calls[url] <= 2:
                raise ConnectionResetError()
            return io.BytesIO(pages[url])
        with patch('cloud_discovery.public_host'), patch.object(q, 'build_opener') as opener, \
             patch.object(time, 'sleep'):
            opener.return_value.open.side_effect = opened
            result = q.collect(0, NOW)
        self.assertEqual([calls[q.SITEMAP], calls[q.DOWNLOAD], calls[URL]], [1, 3, 1])
        self.assertEqual(calls['https://prayersconnect.com/robots.txt'], 2)
        env, run = identity('repository_dispatch')
        env.update(SCHEDULE_EXPRESSION='0 22 * * *', WORKSPACE_AUTOMATIC='true')
        run.update(created_at='2026-12-02T22:02:00Z', run_started_at='2026-12-02T22:02:01Z')
        done = datetime.fromisoformat('2026-12-02T23:05:00+00:00')
        result['batch'][0]['checked_at'] = done.isoformat()
        for row in result['rows']: row['checked_at'] = done.isoformat()
        manifest, files = q.manifest({}, result, run, env, done)
        receipt = manifest['scheduled']['2026-12-03']
        self.assertIsNone(manifest['latest_manual'])
        self.assertEqual(receipt['coverage'], {'required': 2, 'successful': 2})
        self.assertEqual(receipt['receipt_sha256'], hashlib.sha256(files['directory-payload.json'].encode()).hexdigest())
        with self.assertRaises(ValueError):
            q.manifest(manifest, result, run, env, done)

    def test_truncated_policy_is_not_an_empty_policy(self):
        import time
        class Truncated(io.BytesIO):
            length = 12
        with patch('cloud_discovery.public_host'), patch.object(q, 'build_opener') as opener, \
             patch.object(time, 'sleep'):
            opener.return_value.open.side_effect = lambda *a, **kw: Truncated(b'')
            with self.assertRaises(q.DirectoryInputError):
                q.reader(time.monotonic()+120)
            self.assertEqual(opener.return_value.open.call_count, 3)
            self.assertTrue(all(c.args[0].full_url.endswith('/robots.txt')
                                for c in opener.return_value.open.call_args_list))

    def test_index_denial_invalid_inventory_and_late_timeout_never_retried(self):
        from urllib.error import HTTPError
        from unittest.mock import Mock
        from ssl import SSLError
        for response in [HTTPError(q.SITEMAP, 403, 'private', {}, None),
                         HTTPError(q.SITEMAP, 429, 'private', {}, None),
                         SSLError('private'), b'<urlset/>', b'wrong', TimeoutError('private')]:
            fetch = Mock(side_effect=[response])
            with patch.object(q.time, 'sleep') as sleep, self.assertRaises(q.DirectoryInputError) as error:
                q.collect(0, NOW, fetch, budget=10 if isinstance(response, TimeoutError) else 5400)
            fetch.assert_called_once_with(q.SITEMAP)
            sleep.assert_not_called()
            self.assertNotIn('private', str(error.exception))
            self.assertNotIn('https://', str(error.exception))

    def test_complete_profile_failure_keeps_original_batch_and_actual_error_counts(self):
        env, run = identity('workflow_dispatch')
        old, files = q.manifest({}, self.result(), run, env, NOW)
        pages = {q.SITEMAP: sitemap([URL]), q.DOWNLOAD: archive(), URL: b'<html></html>'}
        failed = q.collect(0, NOW, pages.__getitem__)
        env, run = identity()
        current, emitted = q.manifest(old, failed, run, env, NOW)
        self.assertEqual(current['profile_checks'], {'required': 1, 'successful': 0})
        self.assertEqual(current['profile_failures'], {'unreadable_source': 1})
        self.assertEqual(current['scheduled']['2026-12-03']['coverage']['successful'], 0)
        self.assertEqual(emitted['directory-payload.json'], files['directory-payload.json'])
        self.assertFalse(any(path.startswith('directories/') for path in emitted))
        pages[URL] = html(kind='school')
        current, _ = q.manifest(old, q.collect(0, NOW, pages.__getitem__), run, env, NOW)
        self.assertEqual(current['profile_checks']['successful'], 1)
        self.assertEqual(current['batch']['candidates'], [])
        self.assertEqual(current['scheduled']['2026-12-03']['coverage']['successful'], 2)

    def test_bulk_website_indexes_share_one_policy_and_skip_denied_datasets(self):
        rules = q.robots_policy('User-agent: *\nDisallow: /api/osm-planet')
        with patch('cloud_discovery.read_robots', return_value=rules) as policy, \
             patch('website_leads.wikidata_places', return_value=['fixture']) as w, \
             patch('website_leads.openstreetmap_places') as blocked:
            primary, extra, recovery = q.permitted_indexes()
            self.assertEqual(primary(q.AGENT), ['fixture'])
            with self.assertRaises(ValueError):
                dict(extra)['openstreetmap'](q.AGENT)
            with self.assertRaises(ValueError):
                recovery(q.AGENT)
            blocked.assert_not_called()
            w.assert_called_once_with(q.AGENT)
            policy.assert_called_once_with('https://qlever.dev/robots.txt')


    def result(self):
        def get(url):
            return sitemap([URL]) if url == q.SITEMAP else archive() if url == q.DOWNLOAD else html()
        return q.collect(0, NOW, get)

    def test_split_country_sitemap_binds_the_mosque_partition_to_each_shard(self):
        country = 'https://prayersconnect.com/sitemaps/United%20States'
        partition = country + '?part=mosques'
        pages = {country: sitemap(['https://prayersconnect.com/prayer-times/us-city']),
                 partition: sitemap([URL]), q.DOWNLOAD: archive(), URL: html()}
        with self.assertRaisesRegex(ValueError, 'empty or oversized'):
            q.prayers_index(pages[country], NOW)
        result = q.collect(0, NOW, pages.__getitem__)
        value, files = q.bootstrap(result, NOW)
        source = value['inventory']['sources'][0]
        self.assertEqual(source['url'], partition)
        self.assertEqual(source['sha256'], hashlib.sha256(pages[partition]).hexdigest())
        self.assertEqual([c['directory_url'] for c in value['batch']['candidates']], [URL])
        for shard in value['inventory']['shards']:
            self.assertEqual(json.loads(files[shard['path']])['attribution'][0]['url'], partition)

    def test_index_discovers_all_us_mosque_links_without_events_or_foreign_urls(self):
        rows = q.prayers_index(sitemap([URL, URL, URL + '/events/12', URL.replace('united-states', 'canada'),
                                       'https://other.org/mosques/84000001-example-new-jersey-united-states']), NOW)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['state'], 'NJ')
        self.assertEqual(rows[0]['name'], '')
        with self.assertRaises(ValueError):
            q.prayers_index(b'<!DOCTYPE x><urlset/>', NOW)

    def test_mixed_national_sitemap_has_a_separate_limit(self):
        raw = sitemap([URL, URL + '/events/123'])
        raw = raw.replace(b'</urlset>', b' ' * (q.MAX_BYTES + 1) + b'</urlset>')
        self.assertEqual(len(q.prayers_index(raw, NOW)), 1)
        with patch.object(q, 'SITEMAP_BYTES', len(raw) - 1):
            with self.assertRaisesRegex(ValueError, 'Invalid directory sitemap'):
                q.prayers_index(raw, NOW)
        with self.assertRaisesRegex(ValueError, 'profile too large'):
            q.prayers_profile(raw, URL, NOW)

    def test_reader_limits_only_the_exact_national_index_and_checks_deadline(self):
        import time
        bodies = {}
        def opened(request, **kwargs):
            url = request.full_url
            return io.BytesIO(b'User-agent: *\nAllow: /' if url.endswith('/robots.txt') else bodies[url])
        with patch('cloud_discovery.public_host'), patch.object(q, 'build_opener') as opener:
            opener.return_value.open.side_effect = opened
            for url, size, passes in [(q.SITEMAP, q.MAX_BYTES + 1, True),
                                     (URL, q.MAX_BYTES + 1, False),
                                     (q.DOWNLOAD, q.MAX_BYTES + 1, False)]:
                bodies[url] = b'x' * size
                fetch = q.reader(time.monotonic() + 10)
                if passes: self.assertEqual(len(fetch(url)), size)
                else:
                    with self.assertRaisesRegex(ValueError, 'too large'): fetch(url)
            with patch.object(q, 'SITEMAP_BYTES', 100):
                fetch = q.reader(time.monotonic() + 10)
                with self.assertRaisesRegex(ValueError, 'too large'): fetch(q.SITEMAP)
            with self.assertRaises(TimeoutError): q.reader(time.monotonic() - 1)

    def test_profile_exports_only_short_identity_facts_and_never_affiliation_or_contacts(self):
        row = q.prayers_profile(html(), URL, NOW)
        self.assertEqual(set(row), q.FIELDS)
        self.assertEqual(row['coords'], [40.52, -74.38])
        self.assertEqual(row['official_url'], 'https://example.org/')
        self.assertNotIn('sunni', json.dumps(row))
        self.assertNotIn('private-contact', json.dumps(row))
        self.assertEqual(q.prayers_profile(html(kind='islamic-center'), URL, NOW)['name'], 'Example Mosque')
        for change in [dict(country='Canada'), dict(hidden=True), dict(id=9999), dict(kind='school')]:
            with self.assertRaises(ValueError):
                q.prayers_profile(html(**change), URL, NOW)

    def test_unsafe_or_shared_host_links_are_not_official_identities(self):
        for url in ['https://localhost/a', 'https://127.0.0.1/a', 'https://example.org/?token=private',
                    'https://facebook.com/community', 'javascript:alert(1)', 'https://user:password@example.org/']:
            self.assertIsNone(q.website(url))
        self.assertIsNone(q.coordinates(float('nan'), -74))
        self.assertIsNone(q.coordinates(0, 0))

    def test_open_download_preserves_attribution_and_omits_contact_data(self):
        rows = q.east_coast_index(archive(), NOW)
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), q.FIELDS)
        self.assertNotIn('phone', rows[0])
        self.assertIn('ODbL', q.SOURCES[1]['attribution'])

    @patch.object(q, 'BATCH_SIZE', 50)
    def test_rotation_is_bounded_and_failed_profile_reads_are_not_renewed(self):
        urls = [URL.replace('84000001', str(84000000 + i)) for i in range(1, 53)]
        def read(url):
            if url == q.SITEMAP:
                return sitemap(urls)
            if url == q.DOWNLOAD:
                return archive()
            if '84000002-' in url:
                raise TimeoutError('not logged')
            return html(id=int(url.split('/mosques/')[1].split('-')[0]))
        result = q.collect(0, NOW, read)
        self.assertEqual(result['profile_checks'], {'required': 50, 'successful': 49})
        self.assertEqual(result['cursor'], 50)
        self.assertEqual(len(result['rows']), 53)
        again = q.collect(50, NOW, read)
        self.assertEqual(again['cursor'], 48)
        self.assertIn(urls[-1], {r['directory_url'] for r in again['batch']})

    def test_website_leads_survive_transport_without_overwriting_directory_evidence(self):
        def read(url):
            return sitemap([URL]) if url == q.SITEMAP else archive() if url == q.DOWNLOAD else html(website=None, latitude=41.52)
        row = q.prayers_profile(html(website=None, latitude=41.52), URL, NOW)
        place = dict(row, official_url='https://fixture.org/', directory_url='https://www.wikidata.org/wiki/Q123')
        result = q.collect(0, NOW, read, supplemental=lambda agent: [place])
        inventory, batch, files = q.inventory_files(result, NOW)
        self.assertIsNone(batch['candidates'][0]['official_url'])
        self.assertEqual(batch['website_leads'][row['candidate_id']]['reference'], place['directory_url'])
        self.assertEqual(result['wikidata_status'], 'read')
        def blocked(agent):
            raise TimeoutError()
        failed = q.collect(0, NOW, read, supplemental=blocked, extra_sources=[('openstreetmap', blocked), ('dbpedia', lambda _: [place])])
        self.assertEqual(failed['profile_checks'], {'required': 1, 'successful': 1})
        self.assertEqual(failed['wikidata_status'], 'unavailable')
        self.assertEqual(failed['website_source_status'], {'wikidata':'unavailable', 'openstreetmap':'unavailable', 'dbpedia':'read'})
        self.assertIn(row['candidate_id'], failed['website_leads'])

    def test_late_retry_recovers_transient_read_only(self):
        from collections import Counter
        from urllib.error import HTTPError
        calls = Counter()
        urls = [URL.replace('84000001', str(84000001 + i)) for i in range(3)]
        def read(url):
            if url == q.SITEMAP:
                return sitemap(urls)
            if url == q.DOWNLOAD:
                return archive()
            calls[url] += 1
            if url == urls[0] and calls[url] == 1:
                raise TimeoutError()
            if url == urls[1]:
                raise HTTPError(url, 403, 'withheld', {}, None)
            return html(id=int(url.split('/mosques/')[1].split('-')[0]))
        result = q.collect(0, NOW, read)
        self.assertEqual([calls[url] for url in urls], [2, 1, 1])
        self.assertEqual(result['profile_checks'], {'required': 3, 'successful': 2})
        self.assertEqual(result['profile_failures'], {'access_blocked': 1})
        self.assertEqual([r['directory_url'] for r in result['batch']], [urls[0], urls[2]])

    def test_verified_exclusions_complete_checks_without_exporting_candidates(self):
        kinds = ['mosque', 'school', 'commercial-place', 'jumuah-only', 'non-jami',
                 'unknown-kind', 'school', 'school', 'school', 'school']
        urls = [URL.replace('84000001', str(84000001 + i)) for i in range(len(kinds))]
        def fetch(url):
            if url == q.SITEMAP:
                return sitemap(urls)
            if url == q.DOWNLOAD:
                return archive()
            index = urls.index(url)
            facts = dict(kind=kinds[index], id=84000001 + index)
            if index == 6: facts['id'] = 1
            if index == 7: facts['hidden'] = True
            if index == 8: facts['country'] = 'Canada'
            if index == 9: raise TimeoutError('Unavailable')
            return html(**facts)

        result = q.collect(0, NOW, fetch)
        env, run = identity()
        status, files = q.manifest({}, result, run, env, NOW)
        self.assertEqual(status['profile_checks'], {'required': 10, 'successful': 5})
        self.assertEqual(status['profile_exclusions'],
                         {'school': 1, 'commercial-place': 1})
        payload = json.loads(files['directory-payload.json'])
        self.assertEqual([r['directory_url'] for r in payload['batch']['candidates']], [urls[0], urls[3], urls[4]])

    def test_state_suffix_prefers_west_virginia_over_virginia(self):
        urls = [URL.replace('new-jersey', state) for state in ['west-virginia', 'virginia', 'new-york']]
        self.assertEqual([row['state'] for row in q.prayers_index(sitemap(urls), NOW)], ['WV', 'VA', 'NY'])

    def test_state_rotation_spreads_the_batch_without_duplicates_or_starvation(self):
        rows = [{'state': state, 'directory_url': f'https://prayersconnect.com/mosques/{state}-{i:04d}'}
                for state, count in [('NJ', 600), ('NY', 500), ('CA', 150), ('TX', 120), ('AK', 1)]
                for i in range(count)]
        rows.append({'state': 'NJ', 'directory_url': 'https://eastcoastmuslim.com/masjids/example/'})
        queue = q.profile_queue(rows)
        self.assertEqual([r['state'] for r in queue[:5]], ['NJ', 'NY', 'AK', 'CA', 'TX'])
        self.assertEqual({r['state'] for r in queue[:q.BATCH_SIZE]}, {'NJ', 'NY', 'CA', 'TX', 'AK'})
        self.assertEqual(len(queue), 1371)
        self.assertEqual(len({r['directory_url'] for r in queue}), len(queue))
        self.assertEqual(queue, q.profile_queue(list(reversed(rows))))
        self.assertEqual({r['directory_url'] for start in range(0, len(queue), q.BATCH_SIZE)
                          for r in queue[start:start+q.BATCH_SIZE]}, {r['directory_url'] for r in queue})

    def test_old_cursor_migrates_once_and_failed_collection_does_not_claim_new_order(self):
        self.assertEqual(q.rotation_cursor({'cursor': 500}), 0)
        env, run = identity('workflow_dispatch')
        result = self.result(); result['cursor'] = 500
        current, _ = q.manifest({}, result, run, env, NOW)
        self.assertEqual(current['queue_order'], q.QUEUE_ORDER)
        self.assertEqual(q.rotation_cursor(current), 500)
        env, run = identity()
        legacy = {k: v for k, v in current.items() if k != 'queue_order'}
        failed, _ = q.manifest(legacy, None, run, env, NOW)
        self.assertEqual(q.rotation_cursor(failed), 0)
        self.assertEqual(failed['batch'], legacy['batch'])

    def test_native_hashes_bind_payload_and_manual_never_fills_schedule(self):
        env, run = identity()
        value, files = q.manifest({}, self.result(), run, env, NOW)
        receipt = value['scheduled']['2026-12-03']
        self.assertEqual(receipt['receipt_sha256'], hashlib.sha256(files['directory-payload.json'].encode()).hexdigest())
        self.assertEqual(files[q.MARKER], hashlib.sha256(files[q.FILE].encode()).hexdigest() + '\n')
        self.assertEqual(json.loads(files['directory-payload.json'])['batch'], value['batch'])
        self.assertEqual(len(value['inventory']['shards']), 1)
        env, run = identity('workflow_dispatch')
        manual, _ = q.manifest({}, self.result(), run, env, NOW)
        self.assertEqual(manual['scheduled'], {})
        self.assertEqual(manual['latest_manual']['event'], 'workflow_dispatch')

    def test_full_daily_batch_fits_existing_workspace_manifest_contract(self):
        urls = [URL.replace('84000001', str(84000000 + i)) for i in range(1, 4002)]
        def read(url):
            if url == q.SITEMAP:
                return sitemap(urls)
            if url == q.DOWNLOAD:
                return archive()
            return html(id=int(url.split('/mosques/')[1].split('-')[0]))
        result = q.collect(0, NOW, read)
        env, run = identity()
        value, files = q.manifest({}, result, run, env, NOW)
        self.assertEqual(len(value['batch']['candidates']), 4000)
        self.assertEqual(result['profile_checks'], {'required': 4000, 'successful': 4000})
        self.assertEqual(result['cursor'], 4000)
        self.assertEqual(q.collect(4000, NOW, read)['cursor'], 3999)
        oversized = copy.deepcopy(result)
        oversized['batch'].append(oversized['batch'][0])
        with self.assertRaises(ValueError):
            q.inventory_files(oversized, NOW)
        self.assertGreater(len(files[q.FILE].encode()), 80_000)
        self.assertGreater(len(files[q.FILE].encode()), 1_000_000)
        self.assertLessEqual(len(files[q.FILE].encode()), q.MANIFEST_BYTES)
        self.assertEqual(value['scheduled']['2026-12-03']['receipt_sha256'],
                         hashlib.sha256(files['directory-payload.json'].encode()).hexdigest())
        with self.assertRaises(ValueError):
            q.finish_files({'inventory': {}, 'batch': 'x' * q.MANIFEST_BYTES}, {})

    def test_initial_real_read_configuration_never_makes_an_automatic_or_manual_receipt(self):
        result = self.result(); result['cursor'] = 50
        initial, files = q.bootstrap(result, NOW)
        self.assertEqual(initial['scheduled'], {})
        self.assertIsNone(initial['latest_manual'])
        self.assertEqual(initial['cursor'], 0)
        self.assertEqual(initial['inventory']['sources'][0]['count'], 1)
        self.assertEqual(files[q.MARKER], hashlib.sha256(files[q.FILE].encode()).hexdigest() + '\n')

    def test_large_rotation_state_uses_immutable_blob_and_does_not_rescan_same_run(self):
        import base64
        env, run = identity()
        previous, _ = q.manifest({}, self.result(), run, env, NOW)
        raw = (json.dumps(previous) + ' ' * 1_100_000).encode()
        calls = []
        def api(method, path):
            calls.append(path)
            if path.startswith('/actions/'): return run
            if path.startswith('/contents/'): return {'encoding': 'none', 'size': len(raw), 'sha': 'b' * 40}
            self.assertEqual(path, '/git/blobs/' + 'b' * 40)
            return {'encoding': 'base64', 'content': base64.b64encode(raw).decode()}
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None): return NOW
        with patch.dict(q.os.environ, dict(env, GITHUB_TOKEN='fixture'), clear=True), patch.object(q, 'datetime', Clock), patch.object(q, 'api_client', return_value=api), patch.object(q.sys, 'argv', ['directory_discovery.py']), patch.object(q.subprocess, 'run') as collect:
            q.main()
        collect.assert_not_called()
        self.assertIn('/git/blobs/' + 'b' * 40, calls)

    def test_directory_deadline_leaves_publication_and_recovery_room(self):
        env = {'GITHUB_EVENT_NAME': 'schedule', 'SCHEDULE_EXPRESSION': '0 05 * * *'}
        for stamp in ['2026-12-04T05:00:00+00:00', '2027-03-14T05:00:00+00:00', '2027-11-07T04:00:00+00:00']:
            self.assertEqual(q.runtime_budget(datetime.fromisoformat(stamp), env), 5400)
        self.assertEqual(q.runtime_budget(datetime.fromisoformat('2026-12-04T08:10:00+00:00'), env), 585)
        self.assertEqual(q.runtime_budget(datetime.fromisoformat('2026-12-04T08:20:00+00:00'), env), 0)
        self.assertEqual(q.runtime_budget(NOW, dict(env, SCHEDULE_EXPRESSION='5 9 * * *')), 180)

    def test_failed_read_preserves_prior_data_and_times_but_records_incomplete_scan(self):
        env, run = identity('workflow_dispatch')
        old = dict(q.SOURCES[0], url='https://prayersconnect.com/sitemaps/United%20States')
        with patch.object(q, 'SOURCES', [old, q.SOURCES[1]]), patch.object(q, 'SITEMAP', old['url']):
            previous, saved = q.manifest({}, self.result(), run, env, NOW)
        env, run = identity()
        failed, files = q.manifest(previous, None, run, env, NOW)
        self.assertEqual(files['directory-payload.json'], saved['directory-payload.json'])
        self.assertEqual(failed['inventory'], previous['inventory'])
        self.assertEqual(failed['batch'], previous['batch'])
        self.assertEqual(failed['scheduled']['2026-12-03']['coverage'], {'required': 2, 'successful': 0})
        self.assertFalse(any(name.startswith('directories/') for name in files))

    def test_unexpected_private_fields_reruns_and_wrong_clocks_cannot_publish(self):
        env, run = identity()
        result = self.result()
        result['batch'][0]['private_reason'] = 'do not export'
        with self.assertRaises(ValueError):
            q.manifest({}, result, run, env, NOW)
        for changed_env, changed_run in [(dict(env, GITHUB_RUN_ATTEMPT='2'), dict(run, run_attempt=2)),
                                         (dict(env, SCHEDULE_EXPRESSION='30 08 * * *'), run),
                                         (dict(env, GITHUB_EVENT_NAME='push'), dict(run, event='push'))]:
            with self.assertRaises(ValueError):
                q.manifest({}, self.result(), changed_run, changed_env, NOW)


if __name__ == '__main__':
    unittest.main()

@patch('source_policy.SOCIAL_READS', True)  # Historical lead compatibility.
class PublicAccountLeads(unittest.TestCase):
    owner='https://www.facebook.com/FixtureMosque'
    site='https://fixture-mosque.org/'
    def run_lookup(self, read_account,read_site):
        def read(url):
            return sitemap([URL]) if url==q.SITEMAP else archive() if url==q.DOWNLOAD else html(website=None,latitude=41.52,facebook=self.owner)
        return q.collect(0,NOW,read,social_readers=(read_account,read_site))

    def test_listed_accounts_only_and_no_contacts(self):
        output=[]
        row=q.prayers_profile(html(website='https://facebook.com/FixtureMosque',twitter='@FixtureMosque',
            instagram='https://example.org/incorrect',facebook='https://facebook.com/groups/123'),URL,NOW,output)
        self.assertEqual(output,['https://facebook.com/FixtureMosque','https://www.twitter.com/FixtureMosque'])
        self.assertIsNone(row['official_url'])
        self.assertEqual(set(row),q.FIELDS)
        self.assertEqual(q.profile_accounts({'twitter':'name@example.org','facebook':'https://facebook.com/name?token=private'}),[])
        self.assertEqual(q.website('example.org'),'https://example.org/')

    def test_two_way_links_create_lead_only_and_export_no_handles(self):
        profile='<header><a href="'+self.site+'">Website</a></header>'
        home='<h1>Example Mosque</h1><footer><a href="'+self.owner+'">Follow us</a></footer>'
        result=self.run_lookup({self.owner:profile}.__getitem__,{self.site:home}.__getitem__)
        _,batch,_=q.inventory_files(result,NOW)
        self.assertEqual(batch['social_counts']['reciprocal'],1)
        self.assertEqual(batch['website_leads'][q.candidate_id(URL)],{'url':self.site,'reference':URL})
        self.assertIsNone(batch['candidates'][0]['official_url'])
        for missing in ('FixtureMosque','private-contact','denomination','facebook.com'):
            self.assertNotIn(missing,json.dumps(batch))

    def test_no_approval_from_unreadable_or_unrelated_accounts(self):
        def blocked(url):raise TimeoutError()
        self.assertEqual(self.run_lookup(blocked,blocked)['social_counts']['unavailable'],1)
        for profile in ['Log in to continue','<header><a href="https://example.org/?token=bad">Site</a></header>',
                        '<article><a href="https://example.org/">Site</a></article>']:
            result=self.run_lookup(lambda _:profile,lambda _:self.fail('unverified account'))
            self.assertFalse(result['website_leads'])
        profile='<header><a href="'+self.site+'">Website</a></header>'
        for home in ['<h1>Example Mosque</h1>', '<h1>Other Mosque</h1><footer><a href="'+self.owner+'">Follow</a></footer>']:
            self.assertFalse(self.run_lookup(lambda _:profile,lambda _:home)['website_leads'])

class OptionalMapRecovery(unittest.TestCase):
    def test_compact_map_recovery_preserves_missing_primary_and_website_only(self):
        import website_leads as w
        pages = {q.SITEMAP: sitemap([URL]), q.DOWNLOAD: archive(website=None), URL: html(website=None)}
        row = q.prayers_profile(pages[URL], URL, NOW)
        fields = dict(item='https://www.openstreetmap.org/node/56', name=row['name'],
                      point='POINT(%s %s)' % tuple(reversed(row['coords'])), site='fixture.org')
        data = [{k: {'value': v} for k, v in fields.items()}]
        rules = q.robots_policy('User-agent: *\nAllow: /')
        with patch('cloud_discovery.read_robots', return_value=rules), patch('time.sleep'), \
             patch.object(w, 'bindings', side_effect=[TimeoutError(), data]) as reads:
            _, extra, recovery = q.permitted_indexes()
            result = q.collect(0, NOW, pages.__getitem__, extra_sources=extra[:1], map_recovery=recovery)
        self.assertEqual([c.args[0] for c in reads.call_args_list], [w.OSM_URL, w.OSM_SITES_URL])
        self.assertNotIn('OPTIONAL { ?item (k:website', w.OSM_SITES_QUERY)
        self.assertEqual(result['website_source_status']['openstreetmap'], 'unavailable')
        self.assertEqual(result['website_source_status']['openstreetmap_sites'], 'read')
        self.assertEqual(result['website_leads'][row['candidate_id']]['url'], 'https://fixture.org/')
        self.assertNotIn(fields['item'], result['place_matches'].values())

    def test_transport_retry_is_late_bounded_and_preserves_access_decisions(self):
        from urllib.error import HTTPError, URLError
        from http.client import IncompleteRead
        for error, budget, retry in (
                (TimeoutError(), 5400, True), (URLError(TimeoutError()), 5400, True),
                (HTTPError(URL, 504, 'gateway timeout', {}, None), 5400, True),
                (HTTPError(URL, 502, 'bad gateway', {}, None), 5400, True),
                (HTTPError(URL, 504, 'wait', {'Retry-After':'300'}, None), 5400, False),
                (HTTPError(URL, 503, 'unavailable', {}, None), 5400, False),
                (ConnectionAbortedError(), 5400, True),
                (IncompleteRead(b''), 5400, True), (TimeoutError(), 70, False),
                (ValueError('access denied'), 5400, False),
                (HTTPError(URL, 429, 'slow down', {}, None), 5400, False),
                (HTTPError(URL, 403, 'forbidden', {}, None), 5400, False)):
            calls = []
            def osm(agent):
                calls.append('map')
                if calls.count('map') == 1:
                    raise error
                return []
            def db(agent):
                calls.append('db')
                return []
            pages = {q.SITEMAP: sitemap([URL]), q.DOWNLOAD: archive(website=None), URL: html(website=None)}
            result = q.collect(0, NOW, pages.__getitem__, budget=budget,
                               extra_sources=[('openstreetmap', osm), ('dbpedia', db)])
            if retry:
                self.assertEqual(result['map_gap'], 'interrupted')
            self.assertNotIn('map_gap', q.inventory_files(result,NOW)[1])
            self.assertNotIn('https://', str(result['map_gap']))
            self.assertEqual(calls, ['map', 'db', 'map'] if retry else ['map','db'] if budget > 75 else ['db'])
            self.assertEqual(result['website_source_status']['openstreetmap'],
                             'read' if retry else 'unavailable' if budget > 75 else 'not-requested')
            self.assertEqual(result['profile_checks']['successful'], 1)

    def test_mirror_cannot_supply_the_missing_website(self):
        pages = {q.SITEMAP: sitemap([URL]), q.DOWNLOAD: archive(source='Prayers Connect'), URL: html(website=None)}
        self.assertFalse(q.collect(0, NOW, pages.__getitem__)['website_leads'])
