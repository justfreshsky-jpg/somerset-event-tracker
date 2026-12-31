"""Evidence-based mosque scope. Unknown does not mean an excluded affiliation."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from discovery import canonical_url
from organizer_exclusions import excluded
from source_policy import same_organizer_url
import source_policy

REGISTRY = json.loads((Path(__file__).parent / 'data/mosque-affiliations.json').read_text())
# These are reviewed non-mosque publishers, not denomination classifications.
ORGANIZERS = json.loads((Path(__file__).parent / 'data/organizer-profiles.json').read_text())['organizers']


def matches_organizer_urls(profile, event):
    source = profile.get('identity_url') or 'https://' + profile['official_host'] + '/'
    # Dedicated hosts retain their existing linked external-announcement rules.
    host = profile['official_host']
    from official_social import HOSTS, granted_account, post_for
    if host in HOSTS:
        owner = granted_account(profile)
        if not owner or event.get('source_url') != owner or event.get('identity_url', owner) != owner:
            return False
        if event.get('organizer_id', profile['id']) != profile['id']:
            return False
        # A collection seed is an account. An event must supply a single
        # permalink. Live author and profile checks run before publication.
        if 'evidence_url' not in event and event.get('url', owner) == owner:
            return not any(k in event for k in ('title', 'start', 'end', 'source_id'))
        url = event.get('url')
        return bool(url and event.get('evidence_url') == url and event.get('identity_url') == owner
                    and post_for(url, owner) and canonical_url(url) == url)
    if host != 'mohid.co' and not host.endswith('.mohid.co'): return True
    return all(same_organizer_url(source, event[k]) for k in
               ('source_url', 'identity_url', 'evidence_url', 'url') if event.get(k))


def organizer_profile(event, now=None):
    """Return only a checked-in profile; a discovery row cannot classify itself."""
    if excluded(event):
        return None
    source_id = event.get('source_id')
    host = (urlsplit(event.get('source_url', '')).hostname or '').removeprefix('www.')
    if source_id == 'daily-discovery':
        from public_programs import profile as chapter
        reviewed = chapter(event.get('source_url'))
        if (reviewed and approved(reviewed,now) and event.get('kind','local')=='local'
                and all(event.get(field,reviewed['identity_url'])==reviewed['identity_url']
                        for field in ('url','evidence_url','identity_url'))):
            return reviewed
    for profile in ORGANIZERS:
        if not approved(profile, now):
            continue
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


def website_in_scope(profile):
    return source_policy.SOCIAL_READS or not source_policy.social_host(profile.get('official_host'))


def approved(profile, now=None):
    if not website_in_scope(profile):
        return False
    now = now or datetime.now(timezone.utc)
    try:
        if not isinstance(profile['reviewed_at'], str) or not isinstance(profile['expires_at'], str):
            return False
        reviewed = datetime.fromisoformat(profile['reviewed_at'].replace('Z', '+00:00'))
        reviewed = reviewed.replace(tzinfo=timezone.utc) if reviewed.tzinfo is None else reviewed.astimezone(timezone.utc)
        expiry = datetime.fromisoformat(profile['expires_at'].replace('Z', '+00:00'))
        return (profile['approval_state'] == 'approved' and not profile.get('_approval_hold') and expiry.tzinfo is not None
                and reviewed <= now < expiry <= reviewed + timedelta(days=180 if profile.get('_directory_profile') else 90))
    except (KeyError, TypeError, ValueError):
        return False


# These adapters have no approved organizer mapping. Their existing event output
# already fails the publication gate; holding them is not a recovered source read.
HELD_SOURCES = {'ummah-nj', 'alfalah-community', 'freehaven-community'}


def source_state(source_id, now):
    """Required obligations survive expired or malformed formerly approved data."""
    if source_id in HELD_SOURCES or excluded({'source_id': source_id}):
        return 'held'
    if source_id == 'daily-discovery':
        return 'approved'  # Each candidate still needs its own current approval.
    profiles = [p for p in REGISTRY['mosques'] + ORGANIZERS if source_id in p['source_ids']]
    if source_id == 'community-discovery':
        profiles = [p for p in REGISTRY['mosques'] if p['id'] in {'mcmc', 'mcnj'}]
        if len(profiles) != 2:
            return 'unknown'
    if not profiles:
        return 'unknown'
    if all(approved(p, now) for p in profiles):
        return 'approved'
    if any(p.get('approval_state') == 'approved' and not approved(p, now) for p in profiles):
        return 'expired_or_invalid'
    if all(p.get('approval_state') in {'pending', 'rejected'} for p in profiles):
        return 'held'
    return 'unknown'


def publication_sources(sources, now):
    return [source for source in sources if source_state(source['id'], now) != 'held']


def read_approved_source(source_id, now, fetcher):
    if source_state(source_id, now) != 'approved':
        raise ValueError('Organizer approval unavailable')
    return fetcher(source_id, now)


def approved_roster(roster, now):
    identities = {key for p in REGISTRY['mosques'] if approved(p, now) for key in [p['id'], *p.get('source_ids', [])]}
    return [mosque for mosque in roster if mosque['id'] in identities]


def evidence(event, now=None):
    source_id = event.get('source_id')
    host = (urlsplit(event.get('source_url', '')).hostname or '').removeprefix('www.')
    if source_id == 'community-discovery':
        # This approval lookup also serves venue-only callers. Full occurrence
        # validation happens both on normalization and before publication.
        from community_sources import PROGRAMS, HOSTS
        owners = {HOSTS[r['organizer']][0] for r in PROGRAMS.values()
                  if r['venue'] == event.get('venue') and bool(r.get('online')) == (event.get('kind') == 'online')}
        if len(owners) != 1:
            return None
        return next((p['id'] for p in REGISTRY['mosques'] if p['id'] in owners and approved(p, now)), None)
    for mosque in REGISTRY['mosques']:
        if not approved(mosque, now):
            continue
        if source_id in mosque['source_ids'] or (source_id == 'daily-discovery' and host == mosque['official_host'] and matches_organizer_urls(mosque, event)):
            return mosque['id']
    return None


def apply(catalog, now=None):
    now = now or datetime.now(timezone.utc)
    from geography import relevant
    # The private consumer receives only the minimal local identity contract,
    # including expired/held grants needed to clear previously cached local rows.
    from official_social import granted_account
    catalog['community_organizers'] = [
        {'id': p['id'], 'official_host': p['official_host'], 'source_ids': [],
         **({'official_account': owner} if (owner := granted_account(p)) else {})}
        for p in REGISTRY['mosques'] if p.get('_directory_profile')
        and relevant({'kind': 'local', 'state': p['state'], 'city': p['city']})]
    catalog['organizer_holds'] = [
        {'organizer_id': p['id'], 'source_ids': list(p['source_ids']), 'official_host': p['official_host']}
        for p in REGISTRY['mosques'] + ORGANIZERS
        if p.get('approval_state') == 'approved' and not approved(p, now)]
    kept = []
    for event in catalog['events']:
        if not excluded(event) and (organizer_profile(event, now) or (evidence(event, now) and event.get('kind') not in {'regional', 'national'} and event.get('source_id') != 'darulislah')):
            # Eligibility evidence stays in the publisher, including on fallback
            # reads of older catalogs that carried these fields.
            event.pop('affiliation_url', None)
            event.pop('affiliation_label', None)
            profile = organizer_profile(event, now)
            if profile is None:
                key = evidence(event, now)
                profile = next(p for p in REGISTRY['mosques'] if p['id'] == key)
            event['organizer_id'] = profile['id']
            if 'expires_at' in event:
                try:
                    expiry = min(datetime.fromisoformat(event['expires_at'].replace('Z', '+00:00')),
                                 datetime.fromisoformat(profile['expires_at'].replace('Z', '+00:00')))
                    if expiry <= (now or datetime.now(timezone.utc)):
                        continue
                    event['expires_at'] = expiry.isoformat()
                except (AttributeError, TypeError, ValueError):
                    continue
            kept.append(event)
    catalog['events'] = kept
    catalog.pop('mosque_scope', None)
    for group in ('reasons', 'research_gaps'):
        counts = catalog.get('discovery', {}).get(group, {})
        if 'affiliation_review' in counts:
            counts['organizer_review'] = counts.get('organizer_review', 0) + counts.pop('affiliation_review')
    return catalog
