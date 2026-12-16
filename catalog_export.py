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


def directory_rows(roster, profiles, now):
    """Only current public mosque identities; keep grant details out of the payload."""
    from mosque_affiliations import approved
    active = [p for p in profiles if approved(p, now)]
    local_grants = {key: p for p in active if not p.get('_directory_profile')
                    for key in (p['id'], *p['source_ids'])}
    rows = [{**{key: m[key] for key in ('id', 'name', 'address', 'city', 'url')},
             'state': 'NJ', 'expires_at': local_grants[m['id']]['expires_at']}
            for m in roster if m['id'] in local_grants]
    for p in active:
        if p.get('_directory_profile'):
            rows.append({**{key: p[key] for key in ('id', 'name', 'address', 'city', 'state', 'expires_at')},
                         'url': p['identity_url']})
    return sorted(rows, key=lambda m: (m['state'], m['name'].casefold(), m['id']))


def export(site):
    catalog = json.loads((site / 'events.json').read_text())
    directory = catalog.pop('state_directory', [])
    states = sorted({m['state'] for m in directory} |
                    {e['state'] for e in catalog['events'] if e.get('state') and e['kind'] != 'online'})
    from discovery import STATES
    if any(state not in STATES for state in states):
        raise ValueError('Unexpected public state')
    index = {'version': 1, 'generated_at': catalog['generated_at'], 'states': []}
    outputs = {}
    for state in states:
        events = [e for e in catalog['events'] if e['state'] == state and e['kind'] != 'online']
        coords = [e['coords'] for e in events if e.get('coords') is not None]
        mosques = [m for m in directory if m['state'] == state]
        source_ids = {e['source_id'] for e in events}
        shard = {**catalog, 'events': events, 'sources': [s for s in catalog['sources'] if s['id'] in source_ids]}
        for key in ('mosques', 'mosque_source_coverage', 'coverage', 'discovery'):
            shard.pop(key, None)
        shard['mosques'] = mosques
        name = f'catalog/us-{state}.json'
        outputs[name] = encoded(shard)
        index['states'].append({'state': state, 'url': name,
            'sha256': hashlib.sha256(outputs[name]).hexdigest(),
            'bounds': [min(p[0] for p in coords), min(p[1] for p in coords), max(p[0] for p in coords), max(p[1] for p in coords)] if coords else None})
    public = {**catalog, 'events': [e for e in catalog['events'] if relevant(e)]}
    from mosque_affiliations import REGISTRY, ORGANIZERS
    compatible_ids = {p['id'] for p in REGISTRY['mosques'] + ORGANIZERS if not p.get('_directory_profile')}
    compatible_ids.update(p['id'] for p in catalog.get('community_organizers', []))
    public['organizer_holds'] = [h for h in catalog.get('organizer_holds', []) if h['organizer_id'] in compatible_ids]
    from refresh import coverage
    coverage(public, [])
    # Compatibility-feed counts are local. Preserve the full build's totals
    # alongside them without leaking state-only records into that projection.
    if 'nationwide' in catalog.get('coverage', {}):
        public['coverage']['nationwide'] = catalog['coverage']['nationwide']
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
