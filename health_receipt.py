"""Public-only deployment integrity receipt; no secrets or private planner inputs."""
import hashlib
import json
import os
import re
from pathlib import Path

FILES = ('index.html', 'app.js', 'filters.js', 'i18n.js', 'style.css', 'events.json')

def valid_files(files):
    return (isinstance(files, dict) and set(FILES) <= files.keys() and len(files) <= 200
            and all(name in FILES or re.fullmatch(r'(?:catalog-index\.json|catalog/us-[A-Z]{2}\.json|location\.js|location-data\.json)', name) for name in files)
            and all(isinstance(value, str) and re.fullmatch(r'[a-f0-9]{64}', value) for value in files.values()))


def effective_coverage(sources, checked, env=None):
    # Only explicitly configured equivalent sources share a requirement. Distinct
    # event feeds and Friday schedules remain separate even for the same mosque.
    groups = {}
    for index, source in enumerate(sources):
        key = (source.get('role', 'events'), source.get('coverage_group') or source.get('id') or str(index))
        fresh = source.get('snapshot_at' if source.get('id') == 'daily-discovery' else 'last_success') == checked
        if 'first_check' in source:
            from first_reads import allowed, identity, verified
            fresh = (allowed(env or {}) and 'morning_check' not in source
                     and verified(source, checked, identity(env)))
        elif 'morning_check' in source:
            from morning_roles import verified_earlier
            fresh = verified_earlier(source, checked, env)
        groups[key] = groups.get(key, False) or (source['status'] == 'ok' and fresh)
    return {'required': len(groups), 'successful': sum(groups.values())}


def receipt(site, env):
    catalog = json.loads((site / 'events.json').read_text())
    sources = catalog['sources']
    names = list(FILES) + [p.relative_to(site).as_posix() for pattern in ('catalog-index.json', 'catalog/us-*.json', 'location.js', 'location-data.json') for p in site.glob(pattern)]
    return {
        'schema': 1, 'stage': 'public',
        'run_id': env['GITHUB_RUN_ID'], 'attempt': env['GITHUB_RUN_ATTEMPT'],
        'event': env['GITHUB_EVENT_NAME'], 'commit': env['GITHUB_SHA'],
        'completed_at': catalog['generated_at'],
        'coverage': effective_coverage(sources, catalog['generated_at'], env),
        'files': {name: hashlib.sha256((site / name).read_bytes()).hexdigest() for name in names},
    }

if __name__ == '__main__':
    site = Path(__file__).parent / 'site'
    data = (json.dumps(receipt(site, os.environ), sort_keys=True, separators=(',', ':')) + '\n').encode()
    (site / 'health.json').write_bytes(data)
    r = json.loads(data)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('digest=' + hashlib.sha256(data).hexdigest() + '\n')
        output.write('coverage=' + str(r['coverage']['successful']) + '/' + str(r['coverage']['required']) + '\n')
