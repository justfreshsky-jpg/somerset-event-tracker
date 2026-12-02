"""Build an offline public city/ZIP-area lookup from Census Gazetteer files."""
import csv
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from urllib.request import urlopen

BASE = 'https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2026_Gazetteer/'
OUTPUT = Path(__file__).resolve().parents[1] / 'site/location-data.json'

def rows(kind):
    url = BASE + f'2026_Gaz_{kind}_national.zip'
    with urlopen(url, timeout=45) as response:
        raw = response.read(10_000_001)
    if len(raw) > 10_000_000:
        raise ValueError('Gazetteer exceeds expected size')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        text = archive.read(archive.namelist()[0]).decode('utf-8-sig')
    delimiter = '|' if '|' in text.splitlines()[0] else '\t'
    records = [{k.strip(): v.strip() for k, v in row.items()} for row in csv.DictReader(io.StringIO(text), delimiter=delimiter)]
    return records, {'url': url, 'sha256': hashlib.sha256(raw).hexdigest()}

def main():
    places, psource = rows('place')
    zips, zsource = rows('zcta')
    cities = []
    for row in places:
        if row['USPS'] == 'PR':
            continue
        name = re.sub(r' (?:city|town|village|borough|municipality|CDP|consolidated government|metropolitan government|unified government|urban county)$', '', row['NAME'])
        cities.append([name, row['USPS'], round(float(row['INTPTLAT']), 6), round(float(row['INTPTLONG']), 6)])
    postal = {row['GEOID']: [round(float(row['INTPTLAT']), 6), round(float(row['INTPTLONG']), 6)] for row in zips if not row['GEOID'].startswith(('006', '007', '009'))}
    data = {'version': 1, 'basis': '2026 Census Places and ZIP Code Tabulation Areas; representative points, not street addresses or every USPS ZIP.', 'sources': [psource, zsource], 'cities': sorted(cities), 'zips': postal}
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n')
    print(f'{len(cities)} places; {len(postal)} ZIP areas; {OUTPUT.stat().st_size} bytes')

if __name__ == '__main__':
    main()
