"""Atomic Pages build: preserve NUI's catalog while publishing bounded US shards."""
import hashlib
import json
from pathlib import Path
from geography import relevant

MAX_BYTES = 2_000_000


def encoded(value):
    body = (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
    if len(body) > MAX_BYTES:
        raise ValueError('Catalog exceeds reviewed capacity; expansion must pause')
    return body


def export(site):
    catalog = json.loads((site / 'events.json').read_text())
    states = sorted({e['state'] for e in catalog['events'] if e.get('state') and e['kind'] != 'online'})
    from discovery import STATES
    if any(state not in STATES for state in states):
        raise ValueError('Unexpected public state')
    index = {'version': 1, 'generated_at': catalog['generated_at'], 'states': []}
    outputs = {}
    for state in states:
        events = [e for e in catalog['events'] if e['state'] == state and e['kind'] != 'online']
        coords = [e['coords'] for e in events if e.get('coords') is not None]
        if not coords:
            continue
        source_ids = {e['source_id'] for e in events}
        shard = {**catalog, 'events': events, 'sources': [s for s in catalog['sources'] if s['id'] in source_ids]}
        for key in ('mosques', 'mosque_source_coverage', 'coverage', 'discovery'):
            shard.pop(key, None)
        name = f'catalog/us-{state}.json'
        outputs[name] = encoded(shard)
        index['states'].append({'state': state, 'url': name,
            'sha256': hashlib.sha256(outputs[name]).hexdigest(),
            'bounds': [min(p[0] for p in coords), min(p[1] for p in coords), max(p[0] for p in coords), max(p[1] for p in coords)]})
    public = {**catalog, 'events': [e for e in catalog['events'] if relevant(e)]}
    from mosque_affiliations import REGISTRY, ORGANIZERS
    compatible_ids = {p['id'] for p in REGISTRY['mosques'] + ORGANIZERS if not p.get('_directory_profile')}
    compatible_ids.update(p['id'] for p in catalog.get('community_organizers', []))
    public['organizer_holds'] = [h for h in catalog.get('organizer_holds', []) if h['organizer_id'] in compatible_ids]
    from refresh import coverage
    coverage(public, [])
    outputs['events.json'] = encoded(public)
    outputs['catalog-index.json'] = encoded(index)
    # Validate every output before replacing any working build file.
    for name, body in outputs.items():
        destination = site / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(body)
    for obsolete in (site / 'catalog').glob('us-*.json'):
        if obsolete.relative_to(site).as_posix() not in outputs:
            obsolete.unlink()
    return index


if __name__ == '__main__':
    export(Path(__file__).parent / 'site')
