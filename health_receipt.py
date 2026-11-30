"""Public-only deployment integrity receipt; no secrets or private planner inputs."""
import hashlib
import json
import os
from pathlib import Path

FILES = ('index.html', 'app.js', 'filters.js', 'i18n.js', 'style.css', 'events.json')

def receipt(site, env):
    catalog = json.loads((site / 'events.json').read_text())
    sources = catalog['sources']
    return {
        'schema': 1, 'stage': 'public',
        'run_id': env['GITHUB_RUN_ID'], 'attempt': env['GITHUB_RUN_ATTEMPT'],
        'event': env['GITHUB_EVENT_NAME'], 'commit': env['GITHUB_SHA'],
        'completed_at': catalog['generated_at'],
        'coverage': {'required': len(sources),
                     'successful': sum(s['status'] == 'ok' and s.get('snapshot_at' if s.get('id') == 'daily-discovery' else 'last_success') == catalog['generated_at'] for s in sources)},
        'files': {name: hashlib.sha256((site / name).read_bytes()).hexdigest() for name in FILES},
    }

if __name__ == '__main__':
    site = Path(__file__).parent / 'site'
    data = (json.dumps(receipt(site, os.environ), sort_keys=True, separators=(',', ':')) + '\n').encode()
    (site / 'health.json').write_bytes(data)
    r = json.loads(data)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('digest=' + hashlib.sha256(data).hexdigest() + '\n')
        output.write('coverage=' + str(r['coverage']['successful']) + '/' + str(r['coverage']['required']) + '\n')
