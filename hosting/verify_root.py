"""Verify the signed-out unified UI against the release owner's pinned manifest."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
import re
from urllib.request import build_opener, Request
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source_policy import RejectRedirect

ORIGIN = 'https://ummahnear.com/'
REQUIRED = {'index.html', 'events/index.html', 'mosques/index.html',
            'events-assets/app.js', 'prayer-assets/app.js', 'prayer-assets/preferences.js'}


def read(path, expected):
    request = Request(ORIGIN + path + '?release=' + expected, headers={'Cache-Control': 'no-cache'})
    with build_opener(RejectRedirect()).open(request, timeout=25) as response:
        data = response.read(5_000_001)
    if len(data) > 5_000_000 or sha256(data).hexdigest() != expected:
        raise ValueError('Public UI revision differs: ' + path)
    return data


# Full calls are hosted separately from the phone packages. Their allowance
# applies only to pinned, single-segment recordings in the reviewed audio path.
MAX_UI_FILES = 80
MAX_RECORDINGS = 50


def verify(pin):
    if not re.fullmatch('[a-f0-9]{64}', pin):
        raise ValueError('Invalid release manifest digest')
    files = json.loads(read('unified-release.json', pin))
    if not isinstance(files, dict) or not REQUIRED <= files.keys() or len(files) > MAX_UI_FILES + MAX_RECORDINGS:
        raise ValueError('Incomplete public UI manifest')
    recordings = sum(1 for path in files if re.fullmatch(r'audio/[a-z0-9]{3,24}\.mp3', path))
    if recordings > MAX_RECORDINGS or len(files) - recordings > MAX_UI_FILES:
        raise ValueError('Too many public UI assets or recordings')
    targets = []
    for path, digest in files.items():
        if not re.fullmatch(r'(?:[a-z0-9-]+/)*[a-z0-9-]+\.[a-z0-9]+', path) or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('Invalid public UI asset')
        targets.append((path.removesuffix('index.html') if path.endswith('index.html') else path, digest))
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(lambda target: read(*target), targets))
    print(f'Verified {len(files)} public UI assets and entry points.')


if __name__ == '__main__':
    verify(os.environ['UNIFIED_UI_REVISION'])
