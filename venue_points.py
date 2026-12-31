"""Enrich only public, in-person listings after approval. Never accept user input."""
from datetime import timedelta
from functools import lru_cache
import hashlib
import json
import os
import re
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, Request

from directory_discovery import coordinates
from health_status import api_client, content_bytes, instant
from source_policy import RejectRedirect
from website_leads import name_key, street, words


@lru_cache(maxsize=1)
def directory(now):
    """Pin both files to one commit. Old or unavailable inventory is optional."""
    api = api_client(os.environ['GITHUB_TOKEN'])
    ref = api('GET', '/git/ref/heads/health-status')['object']['sha']
    if not re.fullmatch('[a-f0-9]{40}', ref):
        raise ValueError('Invalid inventory commit')

    def read(name, limit):
        return content_bytes(api, api('GET', '/contents/directory-candidates.' + name + '?ref=' + ref), limit)

    raw = read('json', 8_000_000)
    if hashlib.sha256(raw).hexdigest() != read('sha256', 100).decode().strip():
        raise ValueError('Directory hash mismatch')
    batch = json.loads(raw)['batch']
    if not timedelta() <= now - instant(batch['checked_at']) <= timedelta(hours=48):
        return []
    return [row for row in batch['candidates'] if timedelta() <= now - instant(row['checked_at']) <= timedelta(hours=48)]


def attach_campuses(profiles, rows, now):
    """Corroborate event venues only. Never create identities or new fetch targets."""
    from mosque_affiliations import approved
    from organizer_exclusions import excluded
    from source_policy import same_organizer_url
    from website_leads import identity_names
    from collections import defaultdict
    by_host = defaultdict(list)
    for row in rows:
        if row.get('official_url'):
            by_host[host(row['official_url'])].append(row)
    for profile in profiles:
        profile.pop('_campuses', None)
        if not profile.get('_directory_profile') or not approved(profile, now):
            continue
        candidates = by_host.get(profile['official_host'], [])
        if not 2 <= len(candidates) <= 50:
            continue
        if not any(r['candidate_id'] == profile['id'] and r['address'] == profile['address'] for r in candidates):
            continue
        base = identity_names(profile['name'])
        campuses = []
        for row in candidates:
            if (row['candidate_id'] == profile['id'] or row['state'] != profile['state']
                    or row.get('tz') != profile['tz'] or not row.get('coords')
                    or not same_organizer_url(profile['identity_url'], row['official_url'])
                    or excluded({'organizer': row['name'], 'source_url': row['official_url']})
                    or not any(len(n) >= 12 and len(n.split()) >= 3 for n in base & identity_names(row['name']))
                    or not street(row['address']) or street(row['address']) == street(profile['address'])
                    or not re.search(r'\b\d{5}\b', row['address'].partition(',')[2])):
                continue
            point = coordinates(*row['coords'])
            if point:
                campuses.append(dict(_directory_profile=True, address=row['address'], state=row['state'],
                                     city=row['city'], name=row['name'], coords=point))
        if campuses:
            profile['_campuses'] = campuses


def town(value):
    return re.sub(r' (twp|township)$', '', words(value))


def route(value):
    # US-1 and Route 1 South need separate identity and town evidence too.
    return re.sub(r'^(\d+) (?:us|route) (\d+)(?: s)?$', r'\1 route \2', street(value))


def host(value):
    return (urlsplit(value or '').hostname or '').removeprefix('www.')


def census(address, city, state):
    """Only independently listed public venue addresses. Interpolations are corroboration only."""
    query = urlencode(dict(address=f'{address}, {city}, {state}', benchmark='Public_AR_Current', format='json'))
    url = 'https://geocoding.geo.census.gov/geocoder/locations/onelineaddress?' + query
    with build_opener(RejectRedirect()).open(Request(url), timeout=4) as response:
        matches = json.loads(response.read(65536))['result']['addressMatches']
    if len(matches) != 1:
        return None
    match = matches[0]
    parts = match['addressComponents']
    if parts['state'] != state or town(parts['city']) != town(city) or street(match['matchedAddress']) != street(address):
        return None
    return coordinates(match['coordinates']['y'], match['coordinates']['x'])


def matches(row, venue):
    if (row['state'] != venue['state'] or not route(venue['address']) or
            route(row['address']) != route(venue['address']) or town(row['city']) != town(venue['city'])):
        return False
    a, b = host(row['official_url']), host(venue['url'])
    if a and a != b:
        return False
    return bool(a and a == b or name_key(row['name']) == name_key(venue['name']))


# Reviewed public address points (2026-12-31), rounded by UmmahNear to six
# decimals. These are only venue facts for existing approvals, never registry
# entries. A matching live Census street near the point is still required.
REVIEWED_VENUES = {
    # City of Cupertino, Address Points Primary, OBJECTID 5435
    # https://gis.cupertino.org/cupgis/rest/services/Public/Address_Points_Primary/FeatureServer/0
    ('directory-6625a49afb14e9c33227', 'https://wvmuslim.org/',
     'CA', 'Cupertino', '20125 Bollinger Rd.'): (37.310932, -122.025662),
    # Pasadena GIS, Los Angeles County CAMS, OBJECTID 278675
    # https://services.arcgis.com/RmCCgQtiZLDCtblq/arcgis/rest/services/eGIS_Addressing_ADDRESS_POINTSv2/FeatureServer/0
    ('directory-a441a7be2afb302d0eba', 'https://islamiccenter.com/',
     'CA', 'Pasadena', '500 E. Colorado Blvd'): (34.145372, -118.140094),
    # NJ Office of GIS, PointAddress, North Brunswick NJ 08902
    # https://geo.nj.gov/arcgis/rest/services/Tasks/NJ_Geocode/GeocodeServer
    ('almaghrib-new-jersey', 'https://www.almaghrib.org/events/new-jersey',
     'NJ', 'North Brunswick Township', '445 Georges Road'): (40.473756, -74.449418),
}


def enrich(events, roster, rows, lookup=census):
    sites = {v['id']: v for v in roster}
    deadline = time.monotonic() + 18
    cache = {}
    index = {}
    for row in rows:
        key = (row['state'], town(row['city']), route(row['address']))
        if key[2]:
            matches_here = index.setdefault(key, [])
            if row.get('coords'):
                matches_here.append(row)
    deferred = []
    recovered = set()

    def corroborate(key, address, city, state, point):
        if key not in cache and len(cache) < 12 and time.monotonic() < deadline:
            try:
                cache[key] = lookup(address.split(',')[0], city, state)
            except (OSError, ValueError, TypeError, KeyError):
                cache[key] = None
        check = cache.get(key)
        if check and sum((a-b)**2 for a,b in zip(point, check)) < .001**2:
            return coordinates(*point)
        return None

    for event in events:
        if event.get('coords') is not None or event['kind'] == 'online':
            continue
        # A title, city, organizer name, ZIP or nearby campus cannot stand in
        # for a street. Resolve the actual venue, including off-site events.
        parts = [part.strip() for part in event['venue'].split(',')]
        streets = [part for part in parts if street(part)]
        if len(streets) != 1:
            continue
        address = streets[0]
        suffix = parts[parts.index(address)+1:]
        if suffix and town(suffix[0]) != town(event['city']):
            continue
        if len(suffix) > 1 and suffix[1].split(' ')[0].upper() != event['state']:
            continue
        key = (event['state'], town(event['city']), route(address))
        rows_here = index.get(key, [])
        if key not in index and event['source_id'] == 'daily-discovery' and event['kind'] == 'local':
            origin = event.get('source_url')
            point = REVIEWED_VENUES.get((event.get('organizer_id'), origin, event['state'],
                                        event['city'], event['venue']))
            if (point and event.get('identity_url') == origin
                    and (event.get('url') or '').startswith('https://' + urlsplit(origin).netloc + '/')):
                deferred.append((event, key, point))
        if len(rows_here) != 1:
            continue
        row = rows_here[0]
        site = sites.get(event.get('organizer_id')) or sites.get(event['source_id'])
        if site and site['state'] == event['state'] and town(site['city']) == key[1] and (
                street(site['address']) == street(address) and matches(row,site)):
            point = coordinates(*row['coords'])
        else:
            # For a different venue require an exact public address plus an
            # independent US Census street match within about a city block.
            if street(address) != street(row['address']):
                continue
            point = corroborate(key, row['address'], row['city'], row['state'], row['coords'])
        if point:
            event['coords'] = point
            recovered.add(key)
    # Existing directory matches get first use of the shared time and request budget.
    for event, key, point in deferred:
        checked = corroborate(key, event['venue'].rstrip('.'), event['city'], event['state'], point)
        if checked:
            event['coords'] = checked
            recovered.add(key)
    return len(recovered)


def state_only_mosques(profiles, roster, rows, now):
    """Show active local grants outside the central roster with verified directory identity.

    This does not authorize another event source or infer a venue for any event.
    Keep the street blank when only a directory supplies it.
    """
    from mosque_affiliations import approved
    from organizer_exclusions import excluded
    from mosque_sources import SOURCES
    from listing_sources import LISTINGS
    from website_leads import identity_names
    reserved = {m['id'] for m in roster}  # Includes retired directory links.
    labels = {s['id']: s['name'] for s in SOURCES + LISTINGS}
    result = []
    for profile in profiles:
        if profile.get('_directory_profile') or not approved(profile, now):
            continue
        ids = {profile['id'], *profile.get('source_ids', [])}
        if ids & reserved or not ids.intersection(labels):
            continue
        names = identity_names(profile['name'])
        for key in ids.intersection(labels):
            names.update(identity_names(labels[key]))
        sites = [row for row in rows if host(row.get('official_url')) == profile['official_host']]
        if len(sites) != 1:
            continue
        row = sites[0]
        if (row['state'] != 'NJ' or not row['city'] or not street(row['address']) or
                not names.intersection(identity_names(row['name'])) or
                excluded({'organizer':row['name'], 'source_url':row['official_url']})):
            continue
        result.append(dict(id=profile['id'], name=profile['name'], city=row['city'], state=row['state'],
                           url=profile.get('identity_url') or 'https://' + profile['official_host'] + '/',
                           address='', expires_at=profile['expires_at']))
    return result


def apply(catalog, now):
    if not os.environ.get('GITHUB_TOKEN'):
        return
    try:
        rows = directory(now)
        if rows:
            from central_mosques import MOSQUES
            from mosque_affiliations import REGISTRY
            catalog['state_directory'].extend(state_only_mosques(REGISTRY['mosques'], MOSQUES, rows, now))
            count = enrich(catalog['events'], catalog['state_directory'], rows)
            print(f'Additional public venues located: {count}')
    except Exception:
        print('Optional public venue matching unavailable.')
