"""Evidence-based mosque scope. Unknown does not mean an excluded affiliation."""
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from discovery import canonical_url
from organizer_exclusions import excluded

REGISTRY = json.loads((Path(__file__).parent / 'data/mosque-affiliations.json').read_text())
# These are reviewed non-mosque publishers, not denomination classifications.
ORGANIZERS = json.loads((Path(__file__).parent / 'data/organizer-profiles.json').read_text())['organizers']


def organizer_profile(event):
    """Return only a checked-in profile; a discovery row cannot classify itself."""
    if excluded(event):
        return None
    source_id = event.get('source_id')
    host = (urlsplit(event.get('source_url', '')).hostname or '').removeprefix('www.')
    for profile in ORGANIZERS:
        if source_id in profile['source_ids']:
            return profile
        if source_id != 'daily-discovery' or host != profile['official_host']:
            continue
        # The reviewed ILTDP session does not approve other UECNJ programs.
        if 'event_urls' in profile:
            url = event.get('evidence_url')
            if not url or canonical_url(url) not in {canonical_url(u) for u in profile['event_urls']}:
                continue
        if 'kinds' in profile and event.get('kind') not in profile['kinds']:
            continue
        return profile
    return None


def approved(profile, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        reviewed = datetime.fromisoformat(profile['reviewed_at']).replace(tzinfo=timezone.utc)
        expiry = datetime.fromisoformat(profile['expires_at'].replace('Z', '+00:00'))
        return (profile['approval_state'] == 'approved' and reviewed <= now < expiry
                and (expiry - reviewed).days <= 90)
    except (KeyError, TypeError, ValueError):
        return False


def evidence(event, now=None):
    source_id = event.get('source_id')
    host = (urlsplit(event.get('source_url', '')).hostname or '').removeprefix('www.')
    if source_id == 'community-discovery':
        venue = event.get('venue', '')
        source_id = ('mcnj-community' if '15 South 2nd Street' in venue else
                     'mcmc' if '1000 Hoes Lane' in venue else None)
    for mosque in REGISTRY['mosques']:
        if not approved(mosque, now):
            continue
        if source_id in mosque['source_ids'] or (source_id == 'daily-discovery' and host == mosque['official_host']):
            return mosque['id']
    return None


def apply(catalog, now=None):
    kept = []
    for event in catalog['events']:
        if not excluded(event) and (organizer_profile(event) or (evidence(event, now) and event.get('kind') not in {'regional', 'national', 'online'} and event.get('source_id') != 'darulislah')):
            # Eligibility evidence stays in the publisher, including on fallback
            # reads of older catalogs that carried these fields.
            event.pop('affiliation_url', None)
            event.pop('affiliation_label', None)
            kept.append(event)
    catalog['events'] = kept
    catalog.pop('mosque_scope', None)
    for group in ('reasons', 'research_gaps'):
        counts = catalog.get('discovery', {}).get(group, {})
        if 'affiliation_review' in counts:
            counts['organizer_review'] = counts.get('organizer_review', 0) + counts.pop('affiliation_review')
    return catalog
