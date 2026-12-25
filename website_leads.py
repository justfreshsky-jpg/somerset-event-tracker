"""Discover candidate official sites from public directory facts. No approvals."""
import hashlib
import http.client
import gzip
import io
import json
import time
import zlib
import math
import re
import unicodedata
from collections import Counter, defaultdict
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, Request

from source_policy import RejectRedirect, checked_body


QUERY = """PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT DISTINCT ?item ?name ?point ?site WHERE {
  ?item wdt:P31/wdt:P279* wd:Q32815; wdt:P17 wd:Q30; wdt:P625 ?point;
        wdt:P856 ?site; rdfs:label ?name.
  FILTER(LANG(?name) = "en")
} LIMIT 4001"""
QUERY_URL = 'https://qlever.dev/api/wikidata?' + urlencode({'query': QUERY})
ROAD = {'street': 'st', 'road': 'rd', 'avenue': 'ave', 'boulevard': 'blvd', 'drive': 'dr',
        'lane': 'ln', 'court': 'ct', 'highway': 'hwy', 'parkway': 'pkwy', 'terrace': 'ter',
        'north': 'n', 'south': 's', 'east': 'e', 'west': 'w'}


def words(value):
    text = unicodedata.normalize('NFKC', value or '').casefold()
    return ' '.join(re.findall(r'[^\W_]+', text))


def name_key(value):
    text = words((value or '').replace('&', ' and '))
    text = re.sub(r'\bmosque\b', 'masjid', text)
    return re.sub(r'\b(?:centre|ctr)\b', 'center', text)


def identity_names(value):
    """Explicit full aliases only. Acronyms need a separate address and host check."""
    value = ''.join(c for c in unicodedata.normalize('NFKD', value or '')
                    if not unicodedata.combining(c)).replace("'", '').replace('’', '')
    forms = [value, re.sub(r'\s*\([^)]*\)', '', value), *re.findall(r'\(([^)]+)\)', value)]
    result = set()
    for i, label in enumerate(forms):
        key = re.sub(r'\bmasjed\b', 'masjid', name_key(label))
        if key and (i == 0 or len(key) >= 10 and len(key.split()) >= 2):
            result.add(key)
        core = re.sub(r'^the | (?:inc|incorporated|corp|corporation)$', '', key)
        if len(core.split()) >= 3:
            result.add(core)
    return result


def postal_spelling(value):
    """Token variants for exact street comparisons only."""
    value = re.sub(r'\b(?:farooq|farouk|farouq|faruk)\b', 'faruq', value)
    value = re.sub(r'\b(?:siddique|siddik)\b', 'siddiq', value)
    return re.sub(r'\braheem\b', 'rahim', value)


def street(value):
    tokens = words((value or '').split(',')[0]).split()
    if len(tokens) < 2 or not re.fullmatch(r'\d+[a-z]?(?:-\d+)?', tokens[0]):
        return ''
    return ' '.join(ROAD.get(t, t) for t in tokens)


def lead_street(value):
    """Normalize postal variants only for directory leads, retaining all street tokens."""
    parts = street(value).split()
    if len(parts) < 3:
        return ' '.join(parts)
    directions = {'northeast': 'ne', 'northwest': 'nw', 'southeast': 'se', 'southwest': 'sw'}
    suffixes = {'circle': 'cir', 'crescent': 'cres', 'expressway': 'expy', 'place': 'pl',
                'plaza': 'plz', 'square': 'sq', 'trail': 'trl', 'turnpike': 'tpke'}
    for i in (1, -1):
        parts[i] = directions.get(parts[i], parts[i])
    suffix = -2 if parts[-1] in {'n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'} else -1
    if len(parts) + suffix >= 2:
        parts[suffix] = suffixes.get(parts[suffix], parts[suffix])
    return ' '.join(parts)


def website_street(address):
    parts = lead_street(address).split()
    # Preserve house and unit identifiers. These equivalents are for
    # candidate website lookup only, never proof of the organization.
    if len(parts) >= 5 and parts[1] in ('n', 's') and parts[2] in ('e', 'w'):
        parts[1:3] = [parts[1]+parts[2]]
    if len(parts) >= 5 and parts[-2] == 'suite':
        parts[-2] = 'ste'
    ordinals = ('first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth')
    for i in (1, 2):
        if (len(parts) > i+1 and parts[i] in ordinals and
                parts[i+1] in ('st', 'rd', 'ave', 'blvd', 'dr', 'ln', 'ct', 'hwy')):
            n = ordinals.index(parts[i])+1
            parts[i] = str(n) + {1:'st', 2:'nd', 3:'rd'}.get(n, 'th')
    return ' '.join(parts)


def place_reference(url):
    return isinstance(url, str) and bool(re.fullmatch(
        r'https://(?:eastcoastmuslim\.com/masjids?/[A-Za-z0-9_-]{1,240}/?'
        r'|www\.openstreetmap\.org/(?:node|way|relation)/[1-9][0-9]{0,18}'
        r'|explore\.overturemaps\.org/\?id=[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})', url))


def place_key(row):
    return row.get('state'), words(row.get('city') or ''), lead_street(row.get('address'))


def place_matches(candidates, places, east_sources):
    """Reference only. An external place is never a website or event grant."""
    local = Counter(map(place_key, candidates))
    indexed = defaultdict(list)
    for p in places:
        ref = p.get('directory_url')
        if (not place_reference(ref) or not p.get('coords') or not isinstance(p.get('city'), str)
                or not isinstance(p.get('address'), str) or not isinstance(p.get('name'), str)):
            continue
        if 'eastcoastmuslim.com/' in ref:
            if east_sources.get(ref) is None:
                continue  # mirrored, missing attribution check, or repeated URL
        elif p.get('independent') is not True:
            continue
        indexed[place_key(p)].append(p)
    results = {}
    for c in candidates:
        key = place_key(c)
        if not all(key) or local[key] != 1 or not c.get('coords') or len(key[2].split()) < 3:
            continue
        aliases = {a for a in identity_names(c['name']) if len(a.split()) >= 2}
        if not aliases:
            continue
        lat, lon = c['coords']
        by_provider = defaultdict(set)
        for p in indexed.get(key, ()):
            if p.get('candidate_id') and p['candidate_id'] != c['candidate_id']:
                continue
            if not aliases.intersection(identity_names(p['name'])):
                continue
            y, x = p['coords']
            if 111320 * math.hypot(lat-y, (lon-x)*math.cos(math.radians(lat))) <= 350:
                ref = p['directory_url']
                by_provider[urlsplit(ref).hostname].add(ref)
        # East Coast may incorporate OSM. A mirror never becomes a third vote.
        if by_provider and all(len(v) == 1 for v in by_provider.values()):
            results[c['candidate_id']] = min(ref for refs in by_provider.values() for ref in refs)
    used = Counter(results.values())
    return {key: ref for key, ref in results.items() if used[ref] == 1}


def social_references(candidates, places):
    """One independent East Coast Muslim record. Never count OSM mirrors again."""
    suffixes = (set(ROAD.values()) - {'n', 's', 'e', 'w'}) | {'way', 'loop', 'pl', 'place', 'trail', 'trl'}

    def identity(row):
        name, address, city = name_key(row['name']), street(row['address']), words(row['city'])
        # A campus name, acronym, bare number or street fragment cannot
        # establish an address match on a shared social host.
        tokens = address.split()
        if (len(name.split()) >= 2 and city and row['state'] and len(tokens) >= 3
                and tokens[-1] in suffixes and re.match(r'[0-9]+[a-z]?\s+', row['address'], re.I)):
            return name, address, city, row['state']

    indexed = defaultdict(list)
    for place in places:
        reference = place['directory_url']
        key = identity(place)
        if key and re.fullmatch(r'https://eastcoastmuslim\.com/masjids?/[A-Za-z0-9_-]{1,240}', reference):
            indexed[key].append(place)
    matches = {}
    for candidate in candidates:
        if (candidate['official_url'] or not candidate['coords']
                or not candidate['directory_url'].startswith('https://prayersconnect.com/mosques/')):
            continue
        key = identity(candidate)
        if len(indexed.get(key, ())) != 1:
            continue
        place, = indexed[key]
        if not place['coords'] or place['official_url']:
            continue
        lat, lon = candidate['coords']
        y, x = place['coords']
        if 111320 * math.hypot(lat-y, (lon-x)*math.cos(math.radians(lat))) <= 120:
            matches[candidate['candidate_id']] = place['directory_url']
    return matches


def conflicting_accounts(primary, secondary):
    """Two distinct account paths on one platform require a private hold."""
    from official_social import parts
    paths = defaultdict(set)
    for owner in [*primary, *secondary]:
        host, path = parts(owner)
        paths[host].add(tuple(path))
    return any(len(paths[parts(owner)[0]]) > 1 for owner in primary)


def social_identity(owner, body, candidate, reference):
    """Only a hint. The private reviewer checks the run digest and rereads the profile and account."""
    from official_social import confirmed_account, parts
    from organizer_exclusions import excluded

    url, listed = reference
    if excluded({'url': owner}) or not confirmed_account(owner, body, candidate):
        return None
    return dict(reference=url, account_sha256=hashlib.sha256(owner.encode()).hexdigest(),
                same_account=any(parts(other) == parts(owner) for other in listed))


# Both queries use a fixed geographic extent. Only a match against an existing
# US directory profile can yield a lead; no user or planner locations are sent.
def osm_query(sites_only=False):
    site_join = '' if sites_only else 'OPTIONAL '
    full_filter = '' if sites_only else '  FILTER(BOUND(?site) || (BOUND(?city) && BOUND(?number) && BOUND(?street)))'
    return """PREFIX k: <https://www.openstreetmap.org/wiki/Key:>
PREFIX geo: <http://www.opengis.net/ont/geosparql#>
PREFIX geof: <http://www.opengis.net/def/function/geosparql/>
SELECT DISTINCT ?item ?name ?english ?officialName ?point ?site ?number ?street ?city ?state ?source WHERE {
  ?item k:religion "muslim"; k:amenity "place_of_worship"; k:name ?name;
        geo:hasGeometry/geo:asWKT ?shape .
  %s{ ?item (k:website|k:official_website|k:url|<https://www.openstreetmap.org/wiki/Key:website:en>|<https://www.openstreetmap.org/wiki/Key:contact:website>) ?site }
  BIND(geof:centroid(?shape) AS ?point)
  FILTER(geof:latitude(?point) >= 17 && geof:latitude(?point) <= 72 &&
         geof:longitude(?point) >= -180 && geof:longitude(?point) <= -64)
  OPTIONAL { ?item <https://www.openstreetmap.org/wiki/Key:addr:housenumber> ?number;
                   <https://www.openstreetmap.org/wiki/Key:addr:street> ?street }
  OPTIONAL { ?item <https://www.openstreetmap.org/wiki/Key:name:en> ?english }
  OPTIONAL { ?item k:official_name ?officialName }
  OPTIONAL { ?item <https://www.openstreetmap.org/wiki/Key:addr:city> ?city;
                   <https://www.openstreetmap.org/wiki/Key:addr:state> ?state }
  OPTIONAL { ?item k:source ?source }
%s
} LIMIT 4001""" % (site_join, full_filter)


OSM_QUERY = osm_query()
# A late recovery request can omit the address-only inventory. Keep the
# attribution, competing websites, aliases and location checks in both queries.
OSM_SITES_QUERY = osm_query(sites_only=True)
OSM_SITES_URL = 'https://qlever.dev/api/osm-planet?' + urlencode({'query': OSM_SITES_QUERY})
DBPEDIA_QUERY = """PREFIX dbo: <http://dbpedia.org/ontology/>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX geo: <http://www.w3.org/2003/01/geo/wgs84_pos#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX foaf: <http://xmlns.com/foaf/0.1/>
SELECT DISTINCT ?item ?name ?lat ?lon ?site WHERE {
  { ?item a dbo:Mosque } UNION { ?item dbo:religion <http://dbpedia.org/resource/Islam> }
  UNION { ?item dct:subject/skos:broader* <http://dbpedia.org/resource/Category:Mosques_in_the_United_States> }
  ?item rdfs:label ?name; geo:lat ?lat; geo:long ?lon; foaf:homepage ?site .
  FILTER(lang(?name)="en" && ?lat>=17 && ?lat<=72 && ?lon>=-180 && ?lon<=-64)
} LIMIT 4001"""
OSM_URL = 'https://qlever.dev/api/osm-planet?' + urlencode({'query': OSM_QUERY})
DBPEDIA_URL = 'https://qlever.dev/api/dbpedia?' + urlencode({'query': DBPEDIA_QUERY})


def bindings(url, agent):
    request = Request(url, headers={'User-Agent': agent, 'Accept': 'application/sparql-results+json',
                                    'Accept-Encoding': 'gzip'})
    # A full, cold OSM country query took 40s. Keep both byte ceilings
    # and give this single request room inside the existing directory window.
    with build_opener(RejectRedirect()).open(request, timeout=60 if url in (OSM_URL, OSM_SITES_URL) else 25) as response:
        body = checked_body(response, 2_000_000)
        if len(body) <= 2_000_000 and response.headers.get('Content-Encoding','').lower() == 'gzip':
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
                    body = stream.read(2_000_001)
            except EOFError as exc:
                # Only a premature end of a genuine gzip stream is a transport
                # interruption. Corrupt checksums and malformed JSON stay failed.
                raise http.client.IncompleteRead(b'') from exc
            except zlib.error as exc:
                raise ValueError('Incomplete website index') from exc
    if len(body) > 2_000_000:
        raise ValueError('Website index too large')
    data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get('meta', {}), dict):
        raise ValueError('Invalid website index')
    records = data['results']['bindings']
    if not isinstance(records, list) or len(records) > 4000:
        raise ValueError('Website index incomplete')
    if data.get('meta', {}).get('result-size-total', len(records)) != len(records):
        raise ValueError('Website index incomplete')
    if any(not isinstance(row, dict) or any(not isinstance(field, dict) or not isinstance(field.get('value'), str)
                                           for field in row.values()) for row in records):
        raise ValueError('Invalid website index row')
    return records


def index_point(value):
    """Read public index WKT in longitude/latitude order only."""
    match = re.fullmatch(
        r'(?:<http://www\.opengis\.net/def/crs/OGC/1\.3/CRS84>\s+)?'
        r'POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)', value.strip(), re.I)
    if match:
        lon, lat = map(float, match.groups())
        if 17 <= lat <= 72 and -180 <= lon <= -64:
            return [lat, lon]


def openstreetmap_places(agent, *, sites_only=False):
    from directory_discovery import state_code
    places = []
    for record in bindings(OSM_SITES_URL if sites_only else OSM_URL, agent):
        ref = record['item']['value']
        point = index_point(record['point']['value'])
        if point and re.fullmatch(r'https://www\.openstreetmap\.org/(node|way|relation)/[1-9]\d*', ref):
            number = record.get('number', {}).get('value', '')
            street_name = record.get('street', {}).get('value', '')
            names = {record['name']['value']}
            for field in ('english', 'officialName'):
                alias = record.get(field, {}).get('value', '')
                if len(alias) <= 160 and len(name_key(alias).split()) >= 2:
                    names.add(alias)
            origin = record.get('source', {}).get('value', '')
            if re.search(r'prayers[\s_-]*connect', origin, re.I):
                continue
            # Preserve competing URLs as separate leads so the conflict gate
            # sees both. Reject ambiguous path syntax and excessive lists.
            site = record.get('site', {}).get('value', '')
            sites = [site or None]
            if ';' in site:
                sites = site.split(';')
                if len(sites) > 5 or not all(lead_url(v.strip()) for v in sites):
                    continue
            for name in sorted(names):
                for value in sites:
                    places.append(dict(
                        directory_url=ref, name=name, official_url=value.strip() if value else None,
                        independent=True, city=record.get('city', {}).get('value', ''),
                        state=state_code(record.get('state', {}).get('value', '')),
                        coords=point, address=f'{number} {street_name}'.strip()))
    return places


def dbpedia_places(agent):
    places = []
    for record in bindings(DBPEDIA_URL, agent):
        ref = record['item']['value']
        if re.fullmatch(r'https?://dbpedia\.org/resource/[A-Za-z0-9_().,%~-]{1,240}', ref):
            places.append(dict(directory_url=ref.replace('http:', 'https:', 1), name=record['name']['value'],
                               official_url=record['site']['value'],
                               coords=[float(record['lat']['value']), float(record['lon']['value'])]))
    return places


def wikidata_places(agent):
    records = bindings(QUERY_URL, agent)
    places = []
    for record in records:
        item, name, point, site = (record[key]['value'] for key in ('item', 'name', 'point', 'site'))
        entity = re.fullmatch(r'https?://www\.wikidata\.org/entity/(Q[1-9][0-9]{0,18})', item)
        coords = index_point(point)
        if entity and coords:
            places.append({'name': name, 'coords': coords,
                           'official_url': site, 'directory_url': 'https://www.wikidata.org/wiki/' + entity[1]})
    return places


def lead_url(value):
    from directory_discovery import website
    url = website(value)
    if not url or urlsplit(url).query:
        return None
    host = urlsplit(url).hostname
    if host.endswith('.') or any(host == domain or host.endswith('.' + domain) for domain in
            ('wikidata.org', 'wikipedia.org', 'eastcoastmuslim.com', 'openstreetmap.org',
             'dbpedia.org', 'qlever.dev', 'ciogc.org', 'shuranewyork.org', 'overturemaps.org', 'mawaqit.net')):
        return None
    return url


def lead_distance(origin, point):
    lat, lon = origin
    y, x = point
    return 111320 * math.hypot(lat-y, (lon-x)*math.cos(math.radians(lat)))


def website_leads(candidates, places):
    by_candidate = defaultdict(list)
    by_cell = defaultdict(list)
    for place in places:
        if place.get('directory_url') == 'https://www.ciogc.org/members-2/' and place.get('candidate_id'):
            by_candidate[place['candidate_id']].append(place)
            continue
        point = place.get('coords')
        if point and all(math.isfinite(v) for v in point):
            by_cell[tuple(math.floor(v * 50) for v in point)].append(place)
    leads = {}
    for candidate in candidates:
        point = candidate['coords']
        if candidate['official_url'] or not point:
            continue
        lat, lon = point
        cell_y, cell_x = (math.floor(v * 50) for v in point)
        name, address = name_key(candidate['name']), lead_street(candidate['address'])
        aliases = identity_names(candidate['name'])
        matches = {}
        conflict = False
        for member in by_candidate.get(candidate['candidate_id'], []):
            url = lead_url(member.get('official_url'))
            if candidate['state']=='IL' and name == name_key(member['name']) and url:
                matches[(urlsplit(url).hostname.removeprefix('www.'),urlsplit(url).path)] = (url,member['directory_url'])
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for place in by_cell.get((cell_y + dy, cell_x + dx), ()):
                    if place.get('candidate_id') and place['candidate_id'] != candidate['candidate_id']:
                        continue
                    metres = lead_distance(point, place['coords'])
                    if metres > 350 or place.get('state') and place['state'] != candidate['state']:
                        continue
                    other = lead_street(place.get('address'))
                    place_names = identity_names(place['name'])
                    same_name = bool(aliases & place_names)
                    exact_street = bool(address and address == other)
                    if address and other and not exact_street:
                        if not same_name or website_street(candidate['address']) != website_street(place['address']):
                            continue
                        exact_street = True
                    if exact_street and not same_name and len(address.split()) >= 3:
                        same_name = bool({postal_spelling(n) for n in aliases if len(n.split()) >= 2}
                                         & {postal_spelling(n) for n in place_names})
                    # Pins can be on opposite edges of a campus. Beyond 120m
                    # require BOTH independent signals, never proximity alone.
                    if not (exact_street and same_name or metres <= 120 and (same_name or exact_street)):
                        continue
                    if place.get('website_conflict'):
                        conflict = True
                        continue
                    url = lead_url(place.get('official_url'))
                    if not url:
                        continue
                    host = urlsplit(url).hostname.removeprefix('www.')
                    alias = (host, urlsplit(url).path)
                    matches.setdefault(alias, (url, place['directory_url']))
        if conflict:
            leads[candidate['candidate_id']] = None
        elif len(matches) == 1:
            url, reference = next(iter(matches.values()))
            leads[candidate['candidate_id']] = {'url': url, 'reference': reference}
        elif matches:
            leads[candidate['candidate_id']] = None  # Explicit conflicting sites; never a usable lead.
    return leads


def reciprocal_site(owner, body, candidate, read_site):
    """A listing or social profile alone never authorizes a new organizer."""
    from directory_discovery import website
    from official_social import Links, gated, account_links, parts
    from cloud_discovery import organizer_named, plain
    if not body.strip() or gated(body):
        return None
    sites = set()
    for href in Links(body).websites:
        if not href.startswith(('https://','http://')):
            continue
        url = website(href)
        if not url or urlsplit(url).query or urlsplit(url).path != '/':
            continue
        host = urlsplit(url).hostname.removeprefix('www.')
        if any(host == h or host.endswith('.'+h) for h in
               ('x.com','twitter.com','bsky.app','linktr.ee','eventbrite.com','facebook.net',
                'meta.com','fb.com','t.co','bit.ly','goo.gl','wikidata.org','openstreetmap.org')):
            continue
        sites.add(url)
    if len(sites) != 1:
        return None
    site, = sites
    home = read_site(site)
    if gated(home) or not organizer_named(candidate, plain(home)):
        return None
    declared, leads = account_links(home, dict(candidate, id=candidate['candidate_id']))
    return site if any(parts(a) == parts(owner) for a in declared + leads) else None


def social_websites(candidates, accounts, leads, now, deadline, read_account, read_site,
                    *, references=None, social_leads=None):
    """Reuse one signed-out read for website and directory leads. Discard handles."""
    from official_social import account
    from organizer_exclusions import excluded
    known = {c['candidate_id']: c for c in candidates if not c['official_url'] and
             c['candidate_id'] not in leads and not excluded({'organizer':c['name']})}
    rows = [(key, a) for key in sorted(known) for a in accounts.get(key, ()) if a and account(a) == a]
    counts = Counter(profiles=len({key for key, _ in rows}), accounts=len(rows))
    sites = defaultdict(set)
    nominations = defaultdict(list)
    conflicts = {key for key, (_, listed) in (references or {}).items()
                 if key in known and conflicting_accounts(accounts.get(key, ()), listed)}
    if rows:
        # Every account must reach the front even if we only have time for
        # one read. A fixed step of 37 skips most starts for 37, 74, ... rows.
        stride = min(37, len(rows))
        while math.gcd(stride, len(rows)) != 1:
            stride -= 1
        offset = now.date().toordinal() * stride % len(rows)
        rows = rows[offset:] + rows[:offset]
    for index, (key, owner) in enumerate(rows):
        if time.monotonic()+60 >= deadline:
            counts['deferred'] += len(rows)-index
            break
        try:
            body = read_account(owner)
            if time.monotonic()+30 >= deadline:
                counts['deferred'] += len(rows)-index
                break
            site = reciprocal_site(owner, body, known[key], read_site)
            if site:
                sites[key].add(site)
                counts['reciprocal'] += 1
            elif references and key in references and key not in conflicts and (
                    evidence := social_identity(owner, body, known[key], references[key])):
                nominations[key].append(evidence)
                counts['corroborated'] += 1
            else:
                counts['unconfirmed'] += 1
        except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AssertionError, RecursionError):
            counts['unavailable'] += 1
    for key, urls in sites.items():
        if len(urls) == 1:
            # Bind the reference to this exact directory profile, not the
            # unreviewed handle. The private reviewer rereads it and the site.
            leads[key] = dict(url=next(iter(urls)), reference=known[key]['directory_url'])
        else:
            leads[key] = None
    if social_leads is not None:
        for key in conflicts:
            if key not in leads:
                social_leads[key] = None
        for key, options in nominations.items():
            if key not in leads:
                # Prefer independent confirmation of the exact handle, then
                # a stable choice independent of the day's rotation order.
                social_leads[key] = min(options, key=lambda e: (not e['same_account'], e['account_sha256']))
    return dict(counts)
