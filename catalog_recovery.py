"""Read one complete, integrity-checked published baseline before replacing it."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import subprocess
import tarfile
import zipfile

from catalog_export import MAX_BYTES
from discovery import SOURCE, STATES, instant
from health_receipt import valid_files
from health_status import REPOSITORY, api_client, content_bytes, entry
from refresh_due import PUBLISHER, VIEWER, read_asset


def checked(raw, digest):
    if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Published catalog revision mismatch')
    return json.loads(raw)


def assemble(read, receipt_digest, *, expected=None):
    """Reunite the compatibility feed and its state-only rows, never mixed revisions."""
    health = checked(read('health.json'), receipt_digest)
    if expected is not None and any(health.get(k) != expected[k]
                                    for k in ('run_id','attempt','event','commit','coverage')):
        raise ValueError('Published deployment identity mismatch')
    files = health['files']
    if health['stage'] != 'public' or health['schema'] != 1 or not valid_files(files):
        raise ValueError('Invalid published receipt')
    catalog = checked(read('events.json'), files['events.json'])
    index = checked(read('catalog-index.json'), files['catalog-index.json'])
    if (catalog['version'] != 2 or index['version'] != 1
            or catalog['generated_at'] != index['generated_at']
            or catalog['generated_at'] != health['completed_at']):
        raise ValueError('Inconsistent catalog timestamps')
    shards = {}
    for item in index['states']:
        state = item['state']
        name = f'catalog/us-{state}.json'
        if (state not in STATES or name in shards or name != item['url']
                or files[name] != item['sha256']):
            raise ValueError('Inconsistent state manifest')
        shards[name] = state
    if set(shards) != {name for name in files if name.startswith('catalog/')}:
        raise ValueError('Incomplete state manifest')

    def load(name):
        shard = checked(read(name), files[name])
        if (shard['generated_at'] != catalog['generated_at'] or shard['version'] != 2
                or shard.get('cancellations') != catalog.get('cancellations')
                or any(row['state'] != shards[name] for row in shard['events'])):
            raise ValueError('Inconsistent state snapshot')
        return shard['events']

    rows = {row['id']: row for row in catalog['events']}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for batch in pool.map(load, shards):
            for row in batch:
                if rows.setdefault(row['id'], row) != row:
                    raise ValueError('Conflicting published copies')
    catalog['events'] = list(rows.values())
    return catalog


# One-use repair. Only the damaged release may draw missing state rows from
# its verified predecessor. Never import old approvals, statuses or clock data.
DAMAGED = 'd4df4bbb4fe34ead27be9006b265f8585868e9f8583717c22165abb038112f14'
PRIOR = 'eccf965b08ae1904a0d1b817054a5fc80e12bbcb24c7a523addc1c535271c3f3'


def repair_rows(catalog, archive):
    if hashlib.sha256(archive).hexdigest() != '82587cc167a0a6844fbc114e5a567cc68b386b83cecb60954d66cbd3f62b9498':
        raise ValueError('Recovery archive mismatch')
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        with tarfile.open(fileobj=io.BytesIO(zipped.read('artifact.tar'))) as tar:
            blobs = {m.name.removeprefix('./'): tar.extractfile(m).read() for m in tar if m.isfile()}
    prior = assemble(blobs.__getitem__, PRIOR)
    seen = {row['id'] for row in catalog['events'] + json.loads(blobs['events.json'])['events']}
    missing = [row for row in prior['events'] if row['id'] not in seen and row['source_id'] == SOURCE['id']]
    if len(missing) != 41:
        raise ValueError('Unexpected state recovery difference')
    catalog['events'].extend(missing)


def complete_previous(raw):
    token = os.environ['GITHUB_TOKEN']
    api = api_client(token)
    status = json.loads(content_bytes(api, api('GET', '/contents/public.json?ref=health-status'), MAX_BYTES))
    latest = entry(status['latest_deployment'])
    digest = latest['receipt_sha256']
    if latest['outcome'] != 'success':
        raise ValueError('Missing deployment baseline')

    def read(name):
        if name == 'events.json':
            return raw
        try:
            return read_asset(PUBLISHER, name)
        except OSError:
            return read_asset(VIEWER, name)

    catalog = assemble(read, digest, expected=latest)
    # Internal only. Never trust provenance supplied by the compatibility feed.
    catalog['_deployment_status'] = status
    if digest == DAMAGED and datetime.now(timezone.utc) < instant('2026-12-17T08:40:00Z'):
        archive = subprocess.check_output(
            ['gh', 'api', f'repos/{REPOSITORY}/actions/artifacts/16977633794/zip'],
            env={'GH_TOKEN': token, 'PATH': os.environ['PATH'], 'HOME': os.environ['HOME']},
            timeout=60)
        repair_rows(catalog, archive)
    # The local compatibility feed can legitimately contain zero discovery
    # rows. Its last_success is not the verification time for other states.
    for source in catalog['sources']:
        if source['id'] == SOURCE['id']:
            source['last_success'] = min((row['checked'] for row in catalog['events']
                                          if row['source_id'] == SOURCE['id']), default=None)
    return catalog
