"""Discover candidate official sites from public directory facts. No approvals."""
import json
import math
import re
import unicodedata
from collections import defaultdict
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, Request

from source_policy import RejectRedirect


QUERY = """SELECT DISTINCT ?item ?name ?point ?site WHERE {
  ?item wdt:P31/wdt:P279* wd:Q32815; wdt:P17 wd:Q30; wdt:P625 ?point;
        wdt:P856 ?site; rdfs:label ?name.
  FILTER(LANG(?name) = "en")
} LIMIT 4001"""
QUERY_URL = 'https://query.wikidata.org/sparql?' + urlencode({'query': QUERY, 'format': 'json'})
ROAD = {'street': 'st', 'road': 'rd', 'avenue': 'ave', 'boulevard': 'blvd', 'drive': 'dr',
        'lane': 'ln', 'court': 'ct', 'highway': 'hwy', 'parkway': 'pkwy', 'terrace': 'ter',
        'north': 'n', 'south': 's', 'east': 'e', 'west': 'w'}


def words(value):
    text = unicodedata.normalize('NFKC', value or '').casefold()
    return ' '.join(re.findall(r'[^\W_]+', text))


def street(value):
    tokens = words((value or '').split(',')[0]).split()
    if len(tokens) < 2 or not re.fullmatch(r'\d+[a-z]?(?:-\d+)?', tokens[0]):
        return ''
    return ' '.join(ROAD.get(t, t) for t in tokens)


def wikidata_places(agent):
    # A single anonymous country-level read. No query contains a candidate or user location.
    request = Request(QUERY_URL, headers={'User-Agent': agent, 'Accept': 'application/sparql-results+json'})
    with build_opener(RejectRedirect()).open(request, timeout=10) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError('Website index too large')
    records = json.loads(body)['results']['bindings']
    if not isinstance(records, list) or len(records) > 4000:
        raise ValueError('Website index incomplete')
    places = []
    for record in records:
        item, name, point, site = (record[key]['value'] for key in ('item', 'name', 'point', 'site'))
        entity = re.fullmatch(r'https?://www\.wikidata\.org/entity/(Q[1-9]\d*)', item)
        coords = re.fullmatch(r'Point\(([-\d.]+) ([-\d.]+)\)', point)
        if entity and coords:
            places.append({'name': name, 'coords': [float(coords[2]), float(coords[1])],
                           'official_url': site, 'directory_url': 'https://www.wikidata.org/wiki/' + entity[1]})
    return places


def website_leads(candidates, places):
    from directory_discovery import website

    by_cell = defaultdict(list)
    for place in places:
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
        name, address = words(candidate['name']), street(candidate['address'])
        matches = {}
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for place in by_cell.get((cell_y + dy, cell_x + dx), ()):
                    y, x = place['coords']
                    metres = 111320 * math.hypot(lat-y, (lon-x)*math.cos(math.radians(lat)))
                    if metres > 120 or place.get('state') and place['state'] != candidate['state']:
                        continue
                    if not (name and name == words(place['name']) or address and address == street(place.get('address'))):
                        continue
                    url = website(place.get('official_url'))
                    if not url or urlsplit(url).query:
                        continue
                    host = urlsplit(url).hostname.removeprefix('www.')
                    if any(host == domain or host.endswith('.' + domain) for domain in
                           ('wikidata.org', 'wikipedia.org', 'eastcoastmuslim.com', 'openstreetmap.org')):
                        continue
                    matches.setdefault(url, place['directory_url'])
        if len(matches) == 1:
            url, reference = next(iter(matches.items()))
            leads[candidate['candidate_id']] = {'url': url, 'reference': reference}
        elif matches:
            leads[candidate['candidate_id']] = None  # Explicit conflicting sites; never a usable lead.
    return leads
