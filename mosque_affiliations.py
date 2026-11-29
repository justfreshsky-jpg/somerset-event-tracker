"""Evidence-based mosque scope. Unknown does not mean an excluded affiliation."""
import json
from pathlib import Path
from urllib.parse import urlsplit

REGISTRY = json.loads((Path(__file__).parent / 'data/mosque-affiliations.json').read_text())
# These are reviewed non-mosque publishers, not denomination classifications.
NON_MOSQUE_SOURCES = {'myna', 'icna-national', 'cair-nj', 'iltdp-online'}


def evidence(event):
    source_id = event.get('source_id')
    host = (urlsplit(event.get('source_url', '')).hostname or '').removeprefix('www.')
    if source_id == 'community-discovery':
        venue = event.get('venue', '')
        source_id = ('mcnj-community' if '15 South 2nd Street' in venue else
                     'mcmc' if '1000 Hoes Lane' in venue else None)
    for mosque in REGISTRY['mosques']:
        if source_id in mosque['source_ids'] or (source_id == 'daily-discovery' and host == mosque['official_host']):
            return mosque['evidence_url']
    return None


def apply(catalog):
    kept, held = [], {}
    for event in catalog['events']:
        link = evidence(event)
        if link:
            event['affiliation_url'] = link
            event['affiliation_label'] = 'Zabihah: Sunni (Traditional)'
            kept.append(event)
        elif event['source_id'] in NON_MOSQUE_SOURCES:
            kept.append(event)
        else:
            held[event['source_id']] = held.get(event['source_id'], 0) + 1
    catalog['events'] = kept
    catalog['mosque_scope'] = {'reviewed_at': REGISTRY['reviewed_at'], 'held_for_affiliation_review': held,
                              'basis': REGISTRY['basis']}
    return catalog
