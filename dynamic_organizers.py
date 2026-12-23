"""Minimal private-producer grants for new public mosque identities, never raw evidence."""
from datetime import timedelta
from http.client import HTTPException
import math
import json
import re
from urllib.parse import urlsplit

import discovery as d

MAX_BYTES = 16_000_000  # Resource guard; no fixed organizer-count restriction.
FIELDS = {'id', 'official_host', 'name', 'address', 'city', 'state', 'coords', 'tz', 'source_urls',
          'reviewed_at', 'expires_at', 'evidence_revision'}


def validate(values, existing, now):
    from cloud_discovery import US_TIMEZONES
    if not isinstance(values, list) or len(json.dumps(values).encode()) > MAX_BYTES:
        raise ValueError('New organizer capacity requires review')
    original_hosts = {p['official_host'] for p in existing if not p.get('_directory_profile')}
    from official_social import account
    ids, hosts, accounts, result = set(), set(), set(), []
    for value in values:
        if not isinstance(value, dict) or set(value) != FIELDS:
            raise ValueError('Unexpected new organizer fields')
        key, host = value['id'], value['official_host']
        if (not isinstance(key, str) or not re.fullmatch(r'directory-[0-9a-f]{20}', key)
                or key in ids or not isinstance(host, str)
                or any(host == h or host.endswith('.' + h) or h.endswith('.' + host) for h in hosts | original_hosts)
                or host.startswith('www.') or d.canonical_url('https://' + host) != 'https://' + host + '/'):
            raise ValueError('Unexpected new organizer identity')
        ids.add(key)
        from organizer_exclusions import excluded
        if excluded({'organizer': value['name'], 'source_url': 'https://' + host + '/'}):
            raise ValueError('Organizer is outside the approved publication scope')
        for field, limit in [('name', 160), ('address', 240), ('city', 100)]:
            d.text(value[field], limit)
        if value['state'] not in d.STATES or value['tz'] not in US_TIMEZONES:
            raise ValueError('Unexpected new organizer location')
        point = value['coords']
        if (not isinstance(point, list) or len(point) != 2 or not all(type(n) in (int, float) and math.isfinite(n) for n in point)
                or not 17 <= point[0] <= 72 or not -180 <= point[1] <= -64):
            raise ValueError('New organizer needs verified venue coordinates')
        urls = value['source_urls']
        if (not isinstance(urls, list) or not 1 <= len(urls) <= 2 or len(set(urls)) != len(urls)
                or any(d.canonical_url(u) != u or urlsplit(u).hostname.removeprefix('www.') != host for u in urls)):
            raise ValueError('New sources must belong to the approved organizer')
        if d.shared_host(host):
            # A platform is never itself an organizer. Only an exact account
            # from the private producer can be admitted. Keep aliases and
            # revoked accounts reserved across subsequent snapshots.
            if len(urls) != 1 or account(urls[0]) != urls[0]:
                raise ValueError('An official mosque website or one verified account is required')
            identity = (host, urlsplit(urls[0]).path.casefold())
            if identity in accounts or excluded({'organizer': value['name'], 'source_url': urls[0]}):
                raise ValueError('Duplicate or excluded social account')
            accounts.add(identity)
        else:
            hosts.add(host)
        reviewed, expires = d.instant(value['reviewed_at']), d.instant(value['expires_at'])
        if not reviewed <= now or not reviewed < expires <= reviewed + timedelta(days=180):
            raise ValueError('Invalid new organizer approval dates')
        if not isinstance(value['evidence_revision'], str) or not re.fullmatch(r'[0-9a-f]{64}', value['evidence_revision']):
            raise ValueError('New organizer evidence revision missing')
        result.append({**value, 'coords': list(point), 'source_urls': list(urls)})
    return result


def profiles(values):
    def identity(value):
        urls = value['source_urls']
        # The reviewer can confirm the root when an old default document
        # is gone. Do not keep sending visitors to that retired document.
        if (len(urls) == 2 and re.fullmatch(r'(?:index|home|default)(?:\.(?:html?|php|aspx?))?',
                                          urlsplit(urls[0]).path.lstrip('/'), re.I)
                and urls[1] == 'https://' + urlsplit(urls[0]).netloc + '/'):
            return urls[1]
        return urls[0]
    return [{**value, 'approval_state': 'approved', 'source_ids': [],
             'identity_url': identity(value), '_directory_profile': True} for value in values]


def merge(previous, incoming):
    """Saved identities are immutable. Omission cannot erase an existing hold/expiry."""
    saved = {value['id']: value for value in previous}
    immutable = FIELDS - {'reviewed_at', 'expires_at', 'evidence_revision'}
    for value in incoming:
        old = saved.get(value['id'])
        if old and any(value[field] != old[field] for field in immutable):
            raise ValueError('Existing organizer identity changed; separate review required')
        if old and d.instant(value['reviewed_at']) < d.instant(old['reviewed_at']):
            raise ValueError('Organizer verification moved backwards')
        saved[value['id']] = value
    if len(json.dumps(list(saved.values())).encode()) > MAX_BYTES:
        raise ValueError('New organizer capacity requires review')
    return [saved[key] for key in sorted(saved)]


# Reviewed canonical replacements, never arbitrary redirect targets. Keys bind
# a single directory identity and its original website, not an entire domain.
REVIEWED_MOVES = {
    ('directory-7cb5554237c53490ec43', 'wataugamasjid.com'): 'https://www.masjidalsahaabah.com/',
}


def confirm_move(profile, root, body):
    """A redirect by itself cannot establish either identity or access."""
    from cloud_discovery import OrganizerRedirect, organizer_named, plain, read
    from cloud_collect import readable_page
    from event_formats import address_key
    try:
        read('https://' + profile['official_host'] + '/robots.txt')
    except OrganizerRedirect as redirect:
        if redirect.target != root + 'robots.txt':
            return False
    else:
        return False
    text = plain(body)
    postal = address_key(profile['address'].removesuffix(', US'))
    return bool(readable_page(body) and organizer_named(profile, text)
                and re.search(r'\b\d{5}$', postal)
                and ' ' + postal + ' ' in ' ' + address_key(text) + ' ')


def apply_reviewed_moves(additions, fixed, now, *, collecting=False):
    """Use a corroborated replacement in this run only. Never rewrite a grant."""
    from cloud_discovery import read_page
    from mosque_affiliations import approved
    from organizer_exclusions import excluded

    reserved = {profile['official_host'] for profile in fixed + additions}
    for profile in additions:
        old = profile['official_host']
        root = REVIEWED_MOVES.get((profile['id'], old))
        if not root or not approved(profile, now) or profile['source_urls'] != ['https://' + old + '/']:
            continue
        host = urlsplit(root).hostname.removeprefix('www.')
        if (d.canonical_url(root) != root or urlsplit(root).path != '/' or urlsplit(root).query
                or d.shared_host(host) or excluded(dict(organizer=profile['name'], source_url=root))
                or any(h == host or h.endswith('.'+host) or host.endswith('.'+h) for h in reserved)):
            continue
        if collecting:
            # Discovery checks within the normal per-site worker budget. Its
            # provisional URL must not become an identity or published grant.
            profile['_reviewed_seed'] = root
            continue
        try:
            if not confirm_move(profile, root, read_page(root)):
                continue
        except (OSError, ValueError, LookupError, HTTPException):
            # Keep the original obligation if the move cannot be confirmed.
            continue
        profile.update(official_host=host, identity_url=root, source_urls=[root])
        reserved.add(host)
