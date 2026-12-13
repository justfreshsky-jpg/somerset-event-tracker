"""Optional rotating public Overture Places sample. Run isolated without GitHub credentials."""
from datetime import datetime, timezone
import io
import json
import re
import time
from urllib.request import Request, build_opener

from source_policy import RejectRedirect

STAC = 'https://stac.overturemaps.org/'
AWS = 'https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com/release/'
LIMIT = 128_000_000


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


def sample(points, day, budget):
    """Rotate US row groups touching unresolved public profiles. No coordinates in requests."""
    import pyarrow.parquet as pq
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
            if x and y and x.has_min_max and y.has_min_max and any(
                    x.min-.005 <= lon <= x.max+.005 and y.min-.002 <= lat <= y.max+.002
                    for lat,lon in points):
                groups.append((p,i))
    if not groups:
        return
    for offset in range(min(36,len(groups))):
        p,i = groups[(day * 17 + offset) % len(groups)]
        labels = p.read_row_group(i,columns=['names.primary'],use_threads=False).to_pylist()
        indices = [j for j,r in enumerate(labels) if re.search(
            r'\b(masjid|mosque|islamic|muslim|musalla|masjed)\b', (r.get('names') or {}).get('primary') or '',re.I)]
        if not indices:
            continue
        data = p.read_row_group(i, columns=['id','websites','bbox','operating_status','addresses.list.element.freeform',
                                          'addresses.list.element.region','addresses.list.element.country'],use_threads=False)
        for j in indices:
            row = data.slice(j,1).to_pylist()[0]
            if row['operating_status'] == 'permanently_closed' or not row['websites']:
                continue
            if not re.fullmatch(r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}',row['id']):
                continue
            point = row['bbox']
            address, state = postal_address(row)
            for site in row['websites'][:5]:
                yield dict(name=labels[j]['names']['primary'],official_url=site,
                           address=address,state=state,
                           coords=[point['ymin'],point['xmin']],
                           directory_url='https://explore.overturemaps.org/?id='+row['id'])


if __name__ == '__main__':
    import sys
    points = json.load(sys.stdin)
    results = []
    try:
        for record in sample(points,datetime.now(timezone.utc).date().toordinal(),Budget()):
            results.append(record)
            if len(results) >= 2000:
                break
    except TimeoutError:
        if not results:
            raise
    print(json.dumps(results))
