"""Optional rotating public Overture Places sample. Run isolated without GitHub credentials."""
from collections import defaultdict
from datetime import datetime, timezone
import io
import json
import math
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from source_policy import RejectRedirect
from website_leads import identity_names, lead_distance, lead_url

STAC = 'https://stac.overturemaps.org/'
AWS = 'https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com/release/'
LIMIT = 128_000_000
KEYWORD = re.compile(r'\b(masjid|mosque|islamic|muslim|musalla|masjed)\b', re.I)


class Budget:
    def __init__(self):
        self.remaining = LIMIT
        self.deadline = time.monotonic() + 105
        self.opener = build_opener(RejectRedirect())

    def read(self, url, start=None, size=1_000_000):
        if size > self.remaining or time.monotonic() >= self.deadline:
            raise TimeoutError('Public sample limit')
        headers = {}
        if start is not None:
            headers['Range'] = f'bytes={start}-{start+size-1}'
        with self.opener.open(Request(url, headers=headers), timeout=6) as r:
            if start is not None and (r.status != 206 or not r.headers.get('Content-Range','').startswith(headers['Range'].replace('=', ' ') + '/')):
                raise ValueError('Range unavailable')
            data = r.read(size+1)
            self.remaining -= len(data)
            if len(data) > size or start is not None and len(data) != size:
                raise ValueError('Unexpected data size')
            return data


class Remote(io.RawIOBase):
    def __init__(self, budget, url, size):
        self.budget, self.url, self.size, self.pos = budget, url, size, 0

    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos

    def seek(self, offset, whence=0):
        self.pos = [0, self.pos, self.size][whence] + offset
        if not 0 <= self.pos <= self.size:
            raise ValueError('Invalid position')
        return self.pos

    def read(self, n=-1):
        n = min(n, self.size-self.pos)
        if not 0 <= n <= 12_000_000:
            raise ValueError('Invalid range length')
        if not n:
            return b''
        data = self.budget.read(self.url, self.pos, n)
        self.pos += n
        return data


def files(budget):
    latest = json.loads(budget.read(STAC+'catalog.json'))['latest']
    if not re.fullmatch(r'20\d\d-\d\d-\d\d\.\d+', latest):
        raise ValueError('Unknown release')
    prefix = STAC + latest + '/places/place/'
    links = json.loads(budget.read(prefix+'collection.json'))['links']
    for link in links[:64]:
        if link['rel'] != 'item' or not re.fullmatch(re.escape(prefix)+r'\d+/\d+\.json',link['href']):
            continue
        item = json.loads(budget.read(link['href']))
        w,s,e,n = item['bbox']
        if e < -180 or w > -64 or s > 72 or n < 17:
            continue
        asset = item['assets']['aws']
        path = AWS + latest + '/theme=places/type=place/'
        if re.fullmatch(re.escape(path)+r'part-[a-z0-9-]+\.zstd\.parquet',asset['href']):
            yield Remote(budget,asset['href'],asset['file:size'])


def postal_address(row):
    """A unique US postal address can corroborate a site even if the name differs."""
    addresses = {(a.get('freeform'), a.get('region')) for a in row.get('addresses') or []
                 if isinstance(a, dict) and a.get('country') == 'US'
                 and isinstance(a.get('freeform'), str) and len(a['freeform']) <= 240
                 and re.fullmatch('[A-Z]{2}', a.get('region') or '')}
    return next(iter(addresses)) if len(addresses) == 1 else ('', '')


def profile_bounds(profile):
    # Enclose the full 350 m campus radius used by website_leads. The final
    # distance, street, name, state and conflict checks still run there.
    lat, lon = profile['coords']
    dy = 350 / 111320
    dx = dy / math.cos(math.radians(lat))
    return lon - dx, lat - dy, lon + dx, lat + dy


def selected_labels(labels, profiles):
    aliases = defaultdict(set)
    for profile in profiles:
        for alias in identity_names(profile['name']):
            aliases[alias].add(profile['candidate_id'])
    for j, row in enumerate(labels):
        name = (row.get('names') or {}).get('primary')
        if not name:
            continue
        if KEYWORD.search(name):
            yield j, None
            continue
        # A place without a mosque keyword is only a lead for its matching
        # profile. A different tenant at the same street cannot inherit it.
        matches = {key for alias in identity_names(name) for key in aliases.get(alias, ())}
        if matches:
            yield j, sorted(matches)


def group_order(size, day):
    """Give every stable group a turn even if only the first read fits."""
    if not size:
        return
    stride = min(size, 17)
    while math.gcd(stride, size) != 1:
        stride -= 1
    for offset in range(min(36, size)):
        yield (day * stride + offset) % size


def sample(profiles, day, budget):
    """Rotate US row groups touching unresolved public profiles. No coordinates in requests."""
    import pyarrow.parquet as pq
    windows = [(profile_bounds(profile), profile) for profile in profiles]
    groups = []
    for f in files(budget):
        p = pq.ParquetFile(f, pre_buffer=False)
        columns = {p.schema.column(i).path:i for i in range(p.metadata.num_columns)}
        for i in range(p.metadata.num_row_groups):
            group = p.metadata.row_group(i)
            if group.num_rows > 50000:
                continue
            x = group.column(columns['bbox.xmin']).statistics
            y = group.column(columns['bbox.ymin']).statistics
            if x and y and x.has_min_max and y.has_min_max:
                west, south, east, north = x.min, y.min, x.max, y.max
                nearby = [profile for (w, s, e, n), profile in windows
                          if w <= east and e >= west and s <= north and n >= south]
                if nearby:
                    groups.append((p, i, nearby))
    for index in group_order(len(groups), day):
        p, i, nearby = groups[index]
        labels = p.read_row_group(i,columns=['names.primary'],use_threads=False).to_pylist()
        indices = list(selected_labels(labels, nearby))
        if not indices:
            continue
        data = p.read_row_group(i, columns=['id','websites','bbox','operating_status','addresses.list.element.freeform',
                                          'addresses.list.element.region','addresses.list.element.country',
                                          'addresses.list.element.locality','sources.list.element.dataset'],use_threads=False)
        for j, matches in indices:
            row = data.slice(j,1).to_pylist()[0]
            if row['operating_status'] == 'permanently_closed':
                continue
            if not re.fullmatch(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}',row['id']):
                continue
            point = row['bbox']
            # Group boxes can span entire counties. Reserve the bounded output
            # for rows inside a candidate's actual search circle. Keep the final
            # address, name, conflict and exact distance checks in website_leads.
            coords = [point['ymin'], point['xmin']]
            if matches is None:
                if not any(lead_distance(profile['coords'], coords) <= 350 for profile in nearby):
                    continue
            else:
                matches = [profile['candidate_id'] for profile in nearby
                           if profile['candidate_id'] in matches and lead_distance(profile['coords'], coords) <= 350]
                if not matches:
                    continue
            address, state = postal_address(row)
            cities = {a.get('locality') for a in row.get('addresses') or [] if isinstance(a, dict)
                      and a.get('country') == 'US' and (a.get('freeform'), a.get('region')) == (address, state)}
            datasets = [s.get('dataset') for s in row.get('sources') or [] if isinstance(s, dict)]
            if any(isinstance(s, str) and re.search(r'prayers[\s_-]*connect', s, re.I) for s in datasets):
                continue
            # Never truncate a competing set of sites into a single lead.
            sites = {}
            for raw in row['websites'] or []:
                url = lead_url(raw)
                if url:
                    parts = urlsplit(url)
                    sites.setdefault((parts.hostname.removeprefix('www.'), parts.path), url)
                    if len(sites) > 1:
                        break
            conflict = len(sites) > 1
            independent = bool(datasets) and all(isinstance(s, str) and s.strip() for s in datasets)
            if not sites and not (independent and address and len(cities) == 1):
                continue
            site = None if conflict else next(iter(sites.values()), None)
            place = dict(name=labels[j]['names']['primary'], official_url=site,
                         city=next(iter(cities)) if len(cities) == 1 else '',
                         independent=independent and row['operating_status'] == 'open',
                         address=address, state=state,
                         coords=coords,
                         directory_url='https://explore.overturemaps.org/?id='+row['id'])
            if conflict:
                place['website_conflict'] = True
            if matches is None:
                yield place
            else:
                for key in matches:
                    yield dict(place, candidate_id=key)


if __name__ == '__main__':
    import sys
    profiles = json.load(sys.stdin)
    results = []
    try:
        for record in sample(profiles,datetime.now(timezone.utc).date().toordinal(),Budget()):
            results.append(record)
            if len(results) >= 2000:
                break
    except TimeoutError:
        if not results:
            raise
    print(json.dumps(results))
