from workspace_clock import automatic
"""Daily public directory links and bounded identity leads; never organizer approval."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import http.client
import hashlib
import io
from itertools import zip_longest
import json
import source_policy
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import threading
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener
import xml.etree.ElementTree as ET
import zipfile
import zlib
from zoneinfo import ZoneInfo

import discovery as d
from health_status import ApiError, api_client, content_bytes, entry, merge_status, publish_files
from source_policy import RejectRedirect, robots_policy

FILE = 'directory-candidates.json'
MARKER = 'directory-candidates.sha256'
QUEUE_ORDER = 'state-round-robin-v1'
PRIORITY_STATES = ['NJ', 'NY', 'PA', 'DE', 'CT', 'MD']
# The provider now lists a separate country partition for mosque profiles.
SITEMAP = 'https://prayersconnect.com/sitemaps/United%20States?part=mosques'
DOWNLOAD = 'https://eastcoastmuslim.com/open-data/east-coast-muslim-masjids.zip'
AGENT = 'FreshSkyEventTracker/1.0 (+https://ummahnear.com/)'
# 4,000 profiles project to 68 minutes at the measured paced request rate.
MAX_BYTES, MAX_ROWS, BATCH_SIZE, BUDGET = 2_000_000, 12_000, 4000, 5400
SITEMAP_BYTES = 32_000_000  # Only the exact national mosque index. Profiles remain at 2 MB.
MANIFEST_BYTES = 8_000_000
STATES = dict(zip(
    'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split(),
    'Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming'.split('|')))
FIELDS = {'candidate_id', 'directory_url', 'name', 'address', 'city', 'state', 'coords', 'official_url', 'tz', 'checked_at'}
SOURCES = [
    {'id': 'prayers-connect', 'url': SITEMAP, 'attribution': 'Prayers Connect: public directory links and short identity facts.',
     'reuse': 'https://prayersconnect.com/robots.txt'},
    {'id': 'east-coast-muslim', 'url': DOWNLOAD,
     'attribution': 'East Coast Muslim (eastcoastmuslim.com), ODbL; includes data from OpenStreetMap contributors.',
     'reuse': 'https://eastcoastmuslim.com/open-data/'},
]


def stamp(now):
    return now.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def candidate_id(url):
    return 'directory-' + hashlib.sha256(url.encode()).hexdigest()[:20]


def short(value, limit):
    value = re.sub(r'\s+', ' ', str(value or '')).strip()
    return d.text(value, limit, empty=True)


def website(value):
    if not value:
        return None
    value = str(value).strip()
    # This is a candidate URL, not a successful HTTPS read or an approval.
    if value.startswith('http://'):
        value = 'https://' + value[7:]
    if re.fullmatch(r'(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}(?:/[^?#]*)?', value):
        value = 'https://' + value
    try:
        value = d.canonical_url(value)
        host = urlsplit(value).hostname.removeprefix('www.')
        if d.shared_host(host) or source_policy.skip_social(value):
            return None
        return value
    except (ValueError, AttributeError):
        return None


def coordinates(lat, lng):
    if (type(lat) not in (int, float) or type(lng) not in (int, float)
            or not math.isfinite(lat) or not math.isfinite(lng)
            or not 17 <= lat <= 72 or not -180 <= lng <= -64):
        return None
    return [lat, lng]


def state_code(value):
    return value if value in STATES else next((k for k, v in STATES.items() if value == v), '')


def row(url, now, **facts):
    result = dict(candidate_id=candidate_id(url), directory_url=url, name='', address='', city='', state='',
                  coords=None, official_url=None, tz=None, checked_at=stamp(now))
    result.update(facts)
    return result


def prayers_index(raw, now):
    if len(raw) > SITEMAP_BYTES or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('Invalid directory sitemap')
    root = ET.fromstring(raw)
    if root.tag.rsplit('}', 1)[-1] != 'urlset':
        raise ValueError('Unexpected directory sitemap')
    rows = {}
    for node in root.iter():
        if node.tag.rsplit('}', 1)[-1] != 'loc' or not node.text:
            continue
        url = node.text.strip()
        if not re.fullmatch(r'https://prayersconnect\.com/mosques/[0-9]+-[a-z0-9-]+', url):
            continue  # Event pages and other countries are not mosque identities.
        if not url.endswith('-united-states'):
            continue
        state = next((k for k, v in sorted(STATES.items(), key=lambda item: -len(item[1]))
                      if url.endswith('-' + v.lower().replace(' ', '-') + '-united-states')), '')
        rows[url] = row(url, now, state=state)
    if not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError('Directory inventory empty or oversized')
    return list(rows.values())


class ExcludedProfileKind(ValueError):
    """A matched, public US directory profile outside the mosque intake."""


def profile_accounts(value):
    """Only explicitly listed public accounts. Never derive handles from names or contacts."""
    from official_social import account, parts
    hosts = {'facebook': {'facebook.com'}, 'twitter': {'twitter.com','x.com'},
             'instagram': {'instagram.com'}, 'website': {'facebook.com','twitter.com','x.com','instagram.com','youtube.com','bsky.app'}}
    accounts = set()
    for field, allowed in hosts.items():
        raw = value.get(field)
        if not isinstance(raw, str) or not 1 <= len(raw) <= 500:
            continue
        raw = raw.strip()
        if field != 'website' and re.fullmatch(r'@?[A-Za-z0-9][A-Za-z0-9_.-]{2,60}', raw):
            if raw.lower() in ('none','null','unknown','facebook','instagram','twitter','n/a'):
                continue
            raw = 'https://www.'+field+'.com/'+raw.lstrip('@')
        elif re.match(r'^(?:www\.)?(?:facebook|instagram|twitter|x)\.com/',raw,re.I):
            raw = 'https://'+raw
        owner = account(re.sub('^http://','https://',raw))
        if owner and parts(owner)[0] in allowed:
            accounts.add(owner)
    return sorted(accounts)


def router_profile(script, url):
    """Read literal server route data without executing code or following references."""
    text = script.strip()[:256_000]
    pos = 0
    invalid = 'Unrecognized directory route'
    token = re.compile(r'"(?:[^"\\]|\\.)*"|\$R\[\d+\]=?|![01]|-?\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?|[\w$-]+|[][{}]')

    def take(literal):
        nonlocal pos
        if text.startswith(literal, pos):
            pos += len(literal)
            return True
        return False

    def read(depth=0):
        nonlocal pos
        match = token.match(text, pos)
        if not match or depth > 24:
            raise ValueError(invalid)
        pos = match.end()
        atom = match[0]
        if atom.startswith('$R['):
            return read(depth + 1) if atom.endswith('=') else None
        if atom in ('{', '['):
            obj = atom == '{'
            out, end = ({}, '}') if obj else ([], ']')
            if take(end):
                return out
            while True:
                if obj:
                    field = token.match(text, pos)
                    if not field or not re.fullmatch(r'[A-Za-z_$][\w$]*', field[0]) or field[0] in out:
                        raise ValueError(invalid)
                    pos = field.end()
                    if not take(':'):
                        raise ValueError(invalid)
                    out[field[0]] = read(depth + 1)
                else:
                    out.append(read(depth + 1))
                if take(end):
                    return out
                if not take(','):
                    raise ValueError(invalid)
        if atom.startswith('"'):
            atom = re.sub(r'\\\\|\\x([0-9a-fA-F]{2})',
                          lambda m: '\\u00' + m[1] if m[1] else m[0], atom)
        if atom in ('!0', '!1'):
            return atom == '!0'
        return json.loads(atom)

    if not take('$_TSR.router=($R=>$R[0]={manifest:') or not isinstance(read(), dict) or not take(',matches:'):
        raise ValueError(invalid)
    matches = read()
    if not isinstance(matches, list) or not take(',dehydratedData:'):
        raise ValueError(invalid)
    prefix = '#mosques#$mosqueId#mosques#'
    routes = [r for r in matches if isinstance(r, dict) and str(r.get('i')).startswith(prefix)]
    if (len(routes) != 1 or routes[0]['i'] != prefix + url.rsplit('/', 1)[-1]
            or routes[0].get('s') != 'success' or routes[0].get('ssr') is not True
            or not isinstance(routes[0].get('l'), dict) or routes[0]['l'].get('hidden') is not False):
        raise ValueError(invalid)
    return routes[0]['l']


def prayers_profile(raw, url, now, social=None):
    if len(raw) > MAX_BYTES:
        raise ValueError('Directory profile too large')
    legacy, routed = [], []
    for tag, body in re.findall(r'<script\b([^>]*)>(.*?)</script>', raw.decode('utf-8'), re.I | re.S):
        if re.search(r'''\sid=["']__NEXT_DATA__["']''', tag):
            legacy.append(body)
        if re.search(r'\sdata-tsr-stream-part(?:\s|=|$)', tag) and body.lstrip().startswith('$_TSR.router='):
            routed.append(body)
    if len(legacy) + len(routed) != 1:
        raise ValueError('Directory profile unreadable')
    value = json.loads(legacy[0])['props']['pageProps']['mosque'] if legacy else router_profile(routed[0], url)
    identifier = re.search(r'/mosques/([0-9]+)-', url)
    if (not identifier or str(value.get('id')) != identifier[1] or value.get('country') != 'United States'
            or value.get('hidden') is True):
        raise ValueError('Directory identity mismatch')
    kind = str(value.get('kind', '')).lower()
    if value.get('hidden') is False and kind in {'school', 'commercial-place'}:
        raise ExcludedProfileKind(kind)
    if kind not in {'mosque', 'islamic-center', 'islamic_center', 'non-jami', 'jumuah-only'}:
        raise ValueError('Unknown directory profile kind')
    tz = value.get('timezone')
    try:
        ZoneInfo(tz)
    except (TypeError, ValueError, KeyError):
        tz = None
    if social is not None and not website(value.get('website')):
        social.extend(profile_accounts(value))
    # No descriptions, affiliation tags, contacts, people, prayer times, or photos.
    return row(url, now, name=short(value.get('name'), 160), address=short(value.get('address'), 240),
               city=short(value.get('city'), 100), state=state_code(value.get('state')),
               coords=coordinates(value.get('latitude'), value.get('longitude')),
               official_url=website(value.get('website')), tz=tz)


def east_coast_index(raw, now, social=None, *, read_accounts=True):
    if len(raw) > MAX_BYTES:
        raise ValueError('Directory download too large')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        info = archive.getinfo('masjids.geojson')
        if info.file_size > MAX_BYTES or info.compress_size == 0 or info.file_size / info.compress_size > 100:
            raise ValueError('Invalid directory archive')
        data = json.loads(archive.read(info))
    if (not isinstance(data, dict) or data.get('type') != 'FeatureCollection'
            or not isinstance(data.get('features'), list) or not 0 < len(data['features']) <= MAX_ROWS):
        raise ValueError('Unexpected directory download')
    rows = []
    for feature in data['features']:
        if (not isinstance(feature, dict) or not isinstance(feature.get('properties'), dict)
                or not isinstance(feature['properties'].get('url'), str)):
            raise ValueError('Invalid directory feature')
        value = feature['properties']
        url = d.canonical_url(value['url'])
        if urlsplit(url).hostname != 'eastcoastmuslim.com' or state_code(value.get('state')) == '':
            continue
        # This separately maintained layer includes OSM data. Never count the
        # same place twice or accept attribution back to the original profile.
        if social is not None:
            origin = ' '.join(str(value.get(key, '')) for key in ('source', 'sources', 'source_url', 'attribution'))
            if url in social or re.search(r'prayers[\s_-]*connect', origin, re.I):
                social[url] = None
            else:
                social[url] = profile_accounts(value) if read_accounts else []
        rows.append(row(url, now, name=short(value.get('name'), 160), address=short(value.get('street'), 240),
            city=short(value.get('city'), 100), state=state_code(value.get('state')),
            coords=coordinates(value.get('lat'), value.get('lng')), official_url=website(value.get('website')),
            tz=value.get('time_zone') if value.get('time_zone') in ('America/New_York', 'America/Chicago') else None))
    if not rows:
        raise ValueError('Directory contains no usable US identities')
    return rows


class DirectoryInputError(ValueError):
    """Only fixed source IDs and allowlisted reasons can leave the child process."""


def directory_input(source, stage, deadline, read):
    from cloud_collect import source_gap
    from public_sources import _temporary_transport
    # Keep retries inside the evening collection, while there is still time to
    # process the full inventory. Never re-run successful inputs or a publisher.
    for delay in (5, 30, None):
        if time.monotonic() >= deadline:
            raise TimeoutError('Directory budget exceeded')
        try:
            return read()
        except (OSError, ValueError, http.client.HTTPException) as error:
            temporary = _temporary_transport(error) or isinstance(error, http.client.IncompleteRead)
            if not temporary or delay is None or time.monotonic() + delay + 8 >= deadline:
                reason = source_gap(error, '').partition(':')[0]
                raise DirectoryInputError(f"{source['id']} {stage} {reason}") from None
            time.sleep(delay)


def reader(deadline, *, primary_only=False):
    from cloud_discovery import public_host
    policies, stopped = {}, set()
    locks, last = {}, {}
    opener = build_opener(RejectRedirect())
    def fetch(url, *, policy=False):
        # Exact reviewed providers only; their links never authorize arbitrary fetches.
        host = urlsplit(url).hostname
        if host not in {'prayersconnect.com', 'eastcoastmuslim.com'} or urlsplit(url).scheme != 'https':
            raise ValueError('Unexpected directory host')
        public_host(url)
        origin = 'https://' + host
        if origin in stopped:
            raise DirectoryInputError('Secondary directory policy unavailable')
        if not policy:
            if origin not in policies:
                policies[origin] = robots_policy(fetch(origin + '/robots.txt', policy=True).decode('utf-8'), origin + '/robots.txt')
            if not policies[origin].can_fetch(AGENT, url):
                raise ValueError('Directory access not allowed')
        if not policy:
            locks.setdefault(host, threading.Lock())
            with locks[host]:
                rules = policies[origin]
                rate = rules.request_rate(AGENT)
                spacing = max(1, rules.crawl_delay(AGENT) or 0, rate.seconds/rate.requests if rate else 0)
                wait = max(0, last.get(host, 0)+spacing-time.monotonic())
                if time.monotonic()+wait >= deadline:
                    raise TimeoutError('Directory budget exceeded')
                if wait: time.sleep(wait)
                last[host] = time.monotonic()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Directory budget exceeded')
        limit = 128_000 if policy else SITEMAP_BYTES if url == SITEMAP else MAX_BYTES
        with opener.open(Request(url, headers={'User-Agent': AGENT}), timeout=min(8, remaining)) as response:
            raw = bytearray()
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Directory budget exceeded')
                chunk = response.read(min(65_536, limit + 1 - len(raw)))
                if not chunk:
                    # HTTPResponse.read(size) can silently stop on a truncated
                    # response. A partial policy is never permission to fetch.
                    remaining_bytes = getattr(response, 'length', None)
                    if remaining_bytes:
                        raise http.client.IncompleteRead(b'', remaining_bytes)
                    break
                raw.extend(chunk)
                if len(raw) > limit:
                    raise ValueError('Directory response too large')
        return bytes(raw)
    # Populate policy serially, before the bounded profile worker pool.
    for source in (SOURCES[:1] if primary_only else SOURCES):
        origin = 'https://' + urlsplit(source['url']).hostname
        url = origin + '/robots.txt'
        try:
            raw = directory_input(source, 'policy', deadline, lambda: fetch(url, policy=True))
            policies[origin] = robots_policy(raw.decode('utf-8'), url)
        except ValueError as error:
            if source['id'] == 'east-coast-muslim':
                stopped.add(origin)
                continue
            if isinstance(error, DirectoryInputError):
                raise
            raise DirectoryInputError(f"{source['id']} policy unreadable") from None
    return fetch


def profile_queue(rows):
    """Give each represented state a turn without increasing the daily work budget."""
    grouped = {}
    for row in sorted(rows, key=lambda row: row['directory_url']):
        if urlsplit(row['directory_url']).hostname == 'prayersconnect.com':
            grouped.setdefault(row['state'], []).append(row)
    states = sorted(grouped, key=lambda state: (PRIORITY_STATES.index(state)
                    if state in PRIORITY_STATES else len(PRIORITY_STATES), state))
    return [row for turn in zip_longest(*(grouped[state] for state in states)) for row in turn if row is not None]


def rotation_cursor(previous):
    # A cursor from the former state-block ordering must not skip the first national round.
    return previous.get('cursor', 0) if previous.get('queue_order') == QUEUE_ORDER else 0


def collect(cursor, now, fetch=None, budget=BUDGET, supplemental=None, extra_sources=(), social_readers=None, public_indexes=False, primary_only=False, map_recovery=None):
    from website_leads import website_leads, place_matches
    from public_sources import _temporary_transport
    from cloud_collect import source_gap
    deadline = time.monotonic() + budget
    fetch = fetch or reader(deadline, primary_only=primary_only)
    if not source_policy.SOCIAL_READS:
        social_readers = None
    # Also check source attribution and repeated records when social reads are off.
    indexes, east_accounts = [], {}
    for source, parser in zip(SOURCES, [prayers_index, east_coast_index]):
        if primary_only and parser is east_coast_index:
            break
        try:
            raw = directory_input(source, 'index', deadline, lambda: fetch(source['url']))
            rows = parser(raw, now, east_accounts, read_accounts=bool(social_readers)) if parser is east_coast_index else parser(raw, now)
        except (ValueError, KeyError, TypeError, ET.ParseError, zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as error:
            if parser is east_coast_index:
                east_accounts.clear()
                break
            if isinstance(error, DirectoryInputError):
                raise
            raise DirectoryInputError(f"{source['id']} index invalid_content") from None
        indexes.append((dict(source, count=len(rows), sha256=hashlib.sha256(raw).hexdigest()), rows))
    rows = sorted((r for _, values in indexes for r in values), key=lambda r:
                  (PRIORITY_STATES.index(r['state']) if r['state'] in PRIORITY_STATES else len(PRIORITY_STATES), r['state'], r['directory_url']))
    if len(rows) > MAX_ROWS:
        raise ValueError('Directory capacity exceeded')
    # Profile reviews use the explicit Prayers Connect identity fields. The open
    # East Coast layer remains a separately attributed inventory/corroboration.
    queue = profile_queue(rows)
    start = cursor % len(queue)
    selected = [queue[(start + i) % len(queue)] for i in range(min(BATCH_SIZE, len(queue)))]
    accounts = {}
    def enrich(value):
        url = value['directory_url']
        try:
            listed = [] if social_readers else None
            candidate = prayers_profile(fetch(url), url, now, listed)
            if listed:
                accounts[candidate['candidate_id']] = listed
            return candidate, None, None, False
        except ExcludedProfileKind as exclusion:
            return None, str(exclusion), None, False
        except Exception as error:
            code = source_gap(error, url).partition(':')[0]
            return None, None, code, _temporary_transport(error)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(enrich, selected))
        # One late retry for transient transport only. Same paced reader, same
        # deadline; an outage never adds a second sweep of the whole inventory.
        retry = [i for i, result in enumerate(results) if result[3]][:32]
        if retry and time.monotonic() + 10 < deadline:
            for i, recovered in zip(retry, pool.map(enrich, (selected[i] for i in retry))):
                results[i] = recovered
    batch = [candidate for candidate, _, _, _ in results if candidate is not None]
    exclusions = Counter(kind for _, kind, _, _ in results if kind)
    failures = Counter(reason for _, _, reason, _ in results if reason)
    # East Coast IDs identify their own directory rows. Only targeted lookup
    # providers bind a lead to a specific Prayers Connect candidate ID.
    places = [{k: v for k, v in place.items() if k != 'candidate_id'}
              for place in (indexes[1][1] if len(indexes) == 2 else []) if east_accounts.get(place['directory_url']) is not None]
    source_status = {}
    interrupted_map = None
    map_gap = None
    missing_sites = any(not r['official_url'] for r in batch)
    for name, lookup in [('wikidata', supplemental), *extra_sources]:
        source_status[name] = 'not-requested'
        reserve = 75 if name == 'openstreetmap' else 40
        if not lookup or not missing_sites or time.monotonic() + reserve >= deadline:
            continue
        try:
            received = list(lookup(AGENT))
            places.extend(received)
            source_status[name] = 'read'
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
            source_status[name] = 'unavailable'
            if name == 'openstreetmap':
                from public_sources import _temporary_transport
                cause = exc.reason if isinstance(exc, URLError) else exc
                gateway = (isinstance(exc, HTTPError) and exc.code in (502, 504)
                           and not any(key.lower() == 'retry-after' for key in (exc.headers or {})))
                # Fixed diagnostic only. No provider body, URL or profile.
                map_gap = ('http-' + str(exc.code) if isinstance(exc, HTTPError) and type(exc.code) is int and 100 <= exc.code <= 599
                           else 'policy-or-data' if isinstance(exc, (ValueError, KeyError, TypeError))
                           else 'transport')
                if gateway or _temporary_transport(exc) or (
                        not isinstance(exc, HTTPError) and isinstance(cause, (http.client.IncompleteRead, ConnectionAbortedError))):
                    interrupted_map = lookup
                    map_gap = 'interrupted'
    if public_indexes and missing_sites:
        from public_indexes import CHICAGO, NEW_YORK, council, overture
        from cloud_discovery import read_page
        for name, reserve, load in [
            ('overture', 160, lambda: overture(batch)),
            ('chicago', 90, lambda: council(read_page(CHICAGO), CHICAGO, batch, places)),
            ('new_york', 90, lambda: council(read_page(NEW_YORK), NEW_YORK, batch, places)),
        ]:
            source_status[name] = 'not-requested'
            if time.monotonic() + reserve >= deadline:
                continue
            try:
                places.extend(load())
                source_status[name] = 'read'
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, http.client.HTTPException):
                source_status[name] = 'unavailable'
    # One late retry of a cold or interrupted map query, only after other
    # providers have had their turn. Reuse the policy and pacing guard.
    recovery_sites = []
    if interrupted_map is not None and time.monotonic() + 75 < deadline:
        try:
            if map_recovery is not None:
                source_status['openstreetmap_sites'] = 'unavailable'
                recovery_sites = list(map_recovery(AGENT))
                source_status['openstreetmap_sites'] = 'read'
            else:
                places.extend(list(interrupted_map(AGENT)))
                source_status['openstreetmap'] = 'read'
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            pass
    leads = website_leads(batch, places + recovery_sites)
    matches = place_matches(batch, places, east_accounts) if len(indexes) == 2 else {}
    social_counts, social_leads = {}, {}
    if social_readers and accounts and len(indexes) == 2:
        from website_leads import social_references, social_websites
        references = {key: (url, east_accounts[url]) for key, url in social_references(batch, indexes[1][1]).items()
                      if east_accounts.get(url) is not None}
        social_counts = social_websites(batch, accounts, leads, now, min(deadline-30, time.monotonic()+480),
                                        *social_readers, references=references, social_leads=social_leads)
    return {'rows': rows, 'sources': [s for s, _ in indexes], 'batch': batch,
            'primary_only': len(indexes) == 1, 'full_recheck': primary_only,
            'profile_checks': {'required': len(selected), 'successful': len(batch) + sum(exclusions.values())},
            'profile_exclusions': dict(exclusions), 'profile_failures': dict(failures),
            'social_counts': social_counts, 'social_leads': social_leads, 'website_leads': leads,
            'place_matches': matches,
            'map_gap': map_gap, 'wikidata_status': source_status['wikidata'], 'website_source_status': source_status,
            'cursor': (start + len(selected)) % len(queue)}


def validate_candidate(value):
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise ValueError('Unexpected directory fields')
    url = value['directory_url']
    d.validate_public_url(url)
    if urlsplit(url).hostname not in {'prayersconnect.com', 'eastcoastmuslim.com'} or value['candidate_id'] != candidate_id(url):
        raise ValueError('Unexpected directory identity')
    for key, limit in [('name', 160), ('address', 240), ('city', 100)]:
        d.text(value[key], limit, empty=True)
    if value['state'] not in d.STATES | {''} or value['official_url'] != website(value['official_url']):
        raise ValueError('Invalid directory identity')
    if value['coords'] is not None and (not isinstance(value['coords'], list) or len(value['coords']) != 2 or coordinates(*value['coords']) != value['coords']):
        raise ValueError('Invalid directory coordinates')
    if value['tz'] is not None:
        ZoneInfo(value['tz'])
    d.instant(value['checked_at'])
    return value


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n'


def inventory_files(result, now):
    if not 0 < len(result['rows']) <= MAX_ROWS or len(result['batch']) > BATCH_SIZE:
        raise ValueError('Directory capacity exceeded')
    primary_only = result.get('primary_only') is True
    sources = SOURCES[:1] if primary_only else SOURCES
    if primary_only and (result.get('social_leads') or result.get('place_matches') or
                         any(urlsplit(r['directory_url']).hostname != 'prayersconnect.com'
                             for r in result['rows'] + result['batch'])):
        raise ValueError('Unverified secondary directory evidence')
    shards, grouped, files = [], {}, {}
    for value in result['rows']:
        value = validate_candidate(value)
        if d.instant(value['checked_at']) > now:
            raise ValueError('Future directory observation')
        grouped.setdefault(value['state'] or 'unknown', []).append(value)
    for state, values in sorted(grouped.items()):
        for offset in range(0, len(values), 100):
            path = f'directories/us-{state}-{offset // 100}.json'
            body = encoded({'version': 1, 'candidates': values[offset:offset+100], 'attribution': sources})
            if len(body.encode()) > 100_000:
                raise ValueError('Directory shard capacity exceeded')
            files[path] = body
            shards.append({'path': path, 'sha256': hashlib.sha256(body.encode()).hexdigest(), 'count': len(values[offset:offset+100])})
    for source, expected in zip(result['sources'], SOURCES):
        if (set(source) != set(expected) | {'count', 'sha256'} or any(source[k] != v for k, v in expected.items())
                or type(source['count']) is not int or not 0 < source['count'] <= MAX_ROWS
                or not re.fullmatch(r'[0-9a-f]{64}', source['sha256'])):
            raise ValueError('Invalid directory source evidence')
    if len(result['sources']) != len(sources):
        raise ValueError('Missing directory source evidence')
    inventory = {'checked_at': stamp(now), 'sources': result['sources'], 'shards': shards}
    candidates = [validate_candidate(v) for v in result['batch']]
    if any(d.instant(v['checked_at']) > now for v in candidates):
        raise ValueError('Future directory profile observation')
    batch = {'checked_at': stamp(now), 'candidates': candidates}
    if primary_only:
        batch['directory_mode'] = 'primary-only'
        if result.get('full_recheck') is True:
            batch['full_recheck'] = True
    if result.get('website_leads'):
        batch['website_leads'] = result['website_leads']
    if result.get('place_matches'):
        from website_leads import place_reference
        matches = result['place_matches']
        if (not isinstance(matches, dict) or set(matches) - {c['candidate_id'] for c in candidates}
                or not all(place_reference(ref) for ref in matches.values())
                or len(set(matches.values())) != len(matches)):
            raise ValueError('Invalid independent place reference')
        batch['place_matches'] = matches
    if result.get('social_leads'):
        from website_leads import social_references
        # Do not serialize handles, free text or social content, including
        # unexpected fields arriving from the bounded collection subprocess.
        references = social_references(candidates, result['rows'])
        for key, lead in result['social_leads'].items():
            if key not in references or key in result.get('website_leads', {}):
                raise ValueError('Unbound social account evidence')
            if lead is None:
                continue  # Explicit account conflict; never an approval.
            if (not isinstance(lead, dict) or set(lead) != {'reference', 'account_sha256', 'same_account'}
                    or lead['reference'] != references[key] or type(lead['same_account']) is not bool
                    or not isinstance(lead['account_sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', lead['account_sha256'])):
                raise ValueError('Invalid social account evidence')
        batch['social_leads'] = result['social_leads']
    if result.get('social_counts'):
        batch['social_counts'] = result['social_counts']
    if 'wikidata_status' in result:
        batch['wikidata_status'] = result['wikidata_status']
    if 'website_source_status' in result:
        batch['website_source_status'] = result['website_source_status']
    return inventory, batch, files


def finish_files(value, files):
    raw = encoded(value)
    # Match both private Workspace consumers; candidates are never approvals.
    if len(raw.encode()) > MANIFEST_BYTES:
        raise ValueError('Directory manifest capacity exceeded')
    payload = encoded({'inventory': value['inventory'], 'batch': value['batch']})
    files.update({FILE: raw, MARKER: hashlib.sha256(raw.encode()).hexdigest() + '\n', 'directory-payload.json': payload})
    return value, files


def bootstrap(result, observed_at):
    """Prepare reviewed configuration from real reads; creates no automatic/manual run receipt."""
    inventory, batch, files = inventory_files(result, observed_at)
    return finish_files({'schema': 1, 'stage': 'directory-discovery', 'updated_at': stamp(observed_at),
        'inventory': inventory, 'batch': batch, 'cursor': 0, 'queue_order': QUEUE_ORDER, 'scheduled': {}, 'latest_manual': None,
        'profile_checks': result['profile_checks'], 'profile_exclusions': result['profile_exclusions'],
        'profile_failures': result.get('profile_failures', {})}, files)


def manifest(previous, result, run, env, now):
    from cloud_collect import EASTERN, proof
    proof({}, run, env, now, {'batch': {'version': 2, 'events': [], 'candidates': [], 'gaps': []},
                            'coverage': {'required': 1, 'successful': 0}}, manual=env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch')
    if previous and (previous.get('schema') != 1 or previous.get('stage') != 'directory-discovery'):
        raise ValueError('Unexpected directory state')
    inventory, batch, cursor, files = (previous.get('inventory'), previous.get('batch'), previous.get('cursor', 0), {})
    usable = result is not None and result['profile_checks']['successful'] > 0
    if usable:
        inventory, batch, files = inventory_files(result, now)
        cursor = result['cursor']
    payload = encoded({'inventory': inventory, 'batch': batch})
    digest = hashlib.sha256(payload.encode()).hexdigest()
    verified = dict(env, VERIFY_RESULT='success', PUBLISH_RESULT='success', PUBLISH_RECEIPT=digest,
                    PUBLISH_COVERAGE=f"{len(inventory['sources'])}/2" if usable else '0/2')
    current = merge_status({}, run, verified, now)['latest_deployment']
    from cloud_collect import eligible_day
    day = eligible_day(d.instant(run['created_at']), env) or d.instant(run['created_at']).astimezone(EASTERN).date().isoformat()
    scheduled = {key: entry(v) for key, v in previous.get('scheduled', {}).items() if -1 <= (now.astimezone(EASTERN).date() - datetime.fromisoformat(key).date()).days < 7}
    latest_manual = entry(previous['latest_manual']) if previous.get('latest_manual') else None
    if automatic(env):
        if day in scheduled:
            raise ValueError('Directory scan already recorded')
        scheduled[day] = current
    elif env['GITHUB_EVENT_NAME'] == 'workflow_dispatch':
        latest_manual = current
    else:
        raise ValueError('Directory scan requires original native or owner manual run')
    value = {'schema': 1, 'stage': 'directory-discovery', 'updated_at': stamp(now), 'inventory': inventory,
             'batch': batch, 'cursor': cursor, 'queue_order': QUEUE_ORDER if usable else previous.get('queue_order'),
             'scheduled': scheduled, 'latest_manual': latest_manual,
             'profile_checks': result['profile_checks'] if result else {'required': BATCH_SIZE, 'successful': 0},
             'profile_exclusions': result['profile_exclusions'] if result else {},
             'profile_failures': result.get('profile_failures', {}) if result else {}}
    return finish_files(value, files)


def runtime_budget(now, env):
    from cloud_collect import EASTERN, RECOVERY_SLOTS
    from refresh_due import normalize_schedule
    if env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch':
        return BUDGET
    if normalize_schedule(env.get('SCHEDULE_EXPRESSION')) in {'0 21 * * *', '0 22 * * *'}:
        return BUDGET
    if normalize_schedule(env.get('SCHEDULE_EXPRESSION')) in RECOVERY_SLOTS:
        return 180  # A missing directory must not monopolize public recovery.
    stop = now.astimezone(EASTERN).replace(hour=3, minute=20, second=0, microsecond=0)
    return max(0, min(BUDGET, int((stop.astimezone(timezone.utc)-now).total_seconds())-15))


def permitted_indexes():
    """One shared policy lookup, then fixed public queries and the compact recovery."""
    from cloud_discovery import read_robots
    from website_leads import (QUERY_URL, OSM_URL, OSM_SITES_URL, DBPEDIA_URL,
                               wikidata_places, openstreetmap_places, dbpedia_places)
    checked, policy, last = False, None, 0.0

    def guarded(url, lookup):
        def fetch(agent):
            nonlocal checked, policy, last
            if not checked:
                checked = True
                policy = read_robots('https://qlever.dev/robots.txt')
            if policy is None or not policy.can_fetch(agent, url):
                raise ValueError('Optional index access unavailable')
            rate = policy.request_rate(agent)
            delay = max(2, policy.crawl_delay(agent) or 0,
                        rate.seconds / rate.requests if rate else 0)
            if delay > 5:
                raise ValueError('Optional index spacing exceeds budget')
            if last and (wait := last + delay - time.monotonic()) > 0:
                time.sleep(wait)
            last = time.monotonic()
            return lookup(agent)
        return fetch
    return guarded(QUERY_URL, wikidata_places), [
        ('openstreetmap', guarded(OSM_URL, openstreetmap_places)),
        ('dbpedia', guarded(DBPEDIA_URL, dbpedia_places))], guarded(
            OSM_SITES_URL, lambda agent: openstreetmap_places(agent, sites_only=True))


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--collect':
        now = datetime.now(timezone.utc)
        primary, extra, recovery = permitted_indexes()
        try:
            result = collect(int(sys.argv[3]), now, budget=runtime_budget(now, os.environ), supplemental=primary,
                             public_indexes=True, extra_sources=extra, map_recovery=recovery,
                             primary_only=os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
                             and os.environ.get('PRIMARY_DIRECTORY_ONLY') == 'true')
        except DirectoryInputError as error:
            # Return only a fixed classification, never a provider body or URL.
            result = {'input_failure': str(error)}
        Path(sys.argv[2]).write_text(encoded(result))
        return
    from cloud_collect import eligible_day, proof
    env, now = os.environ, datetime.now(timezone.utc)
    day, manual = eligible_day(now, env), env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
    if not day and not manual:
        print('Directory discovery not due.')
        return
    api = api_client(env['GITHUB_TOKEN'])
    run = api('GET', '/actions/runs/' + env['GITHUB_RUN_ID'] + '/attempts/1')
    proof({}, run, env, now, {'batch': {'version': 2, 'events': [], 'candidates': [], 'gaps': []},
                            'coverage': {'required': 1, 'successful': 0}}, manual=manual)
    try:
        previous = json.loads(content_bytes(api, api('GET', '/contents/' + FILE + '?ref=health-status'), MANIFEST_BYTES))
    except ApiError as error:
        if error.status != 404:
            raise
        previous = {}
    if (not manual and day in previous.get('scheduled', {})
            or manual and (previous.get('latest_manual') or {}).get('run_id') == env['GITHUB_RUN_ID']):
        print('Directory scan already recorded.')
        return
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / 'directory.json'
        try:
            subprocess.run([sys.executable, __file__, '--collect', str(output), str(rotation_cursor(previous))],
                           check=True, timeout=runtime_budget(now, env) + 15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            result = json.loads(output.read_text())
            if 'input_failure' in result:
                print('Directory input unavailable:', result['input_failure'])
                result = None
            else:
                if result.get('map_gap'):
                    print('Optional map primary:', result['map_gap'], 'compact fallback:',
                          result['website_source_status'].get('openstreetmap_sites','not-requested'))
                if result.get('primary_only'):
                    print('Primary profiles only. Optional directory not used.')
                print('Directory profile coverage:', result['profile_checks']['successful'],
                      'of', result['profile_checks']['required'])
        except (subprocess.SubprocessError, OSError, ValueError) as error:
            print('Directory collection interrupted:', type(error).__name__)
            result = None
    publish_files(api, FILE, lambda current: manifest(current, result, run, env, datetime.now(timezone.utc)),
                  'Record public directory discovery')
    print('Directory scan receipt saved; unreviewed identities remain unpublished.')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('Directory discovery failed; inspect stage status.', file=sys.stderr)
        sys.exit(1)
