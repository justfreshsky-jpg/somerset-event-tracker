"""Validate reviewed daily research without fetching pages or inventing dates."""
import argparse
import ipaddress
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

PATH = Path(__file__).resolve().parent / 'data/discovery.json'
SOURCE = {'id': 'daily-discovery', 'name': 'Daily reviewed discoveries',
          'url': 'https://github.com/justfreshsky-jpg/somerset-event-tracker/blob/main/DISCOVERY.md',
          'state': '', 'tz': 'America/New_York',
          'reuse_basis': 'Reviewed public event facts; each event retains its organizer, evidence links and actual verification time.'}
PROVENANCE = 'reviewed-discovery-v1'
KINDS = {'local', 'regional', 'national', 'online', 'jummah'}
STATES = set('AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split())
URL_FIELDS = ('url', 'source_url', 'identity_url', 'evidence_url')
EVENT_FIELDS = {'id', 'registry_id', 'organizer', *URL_FIELDS, 'title', 'start', 'end',
                'time', 'tz', 'kind', 'state', 'city', 'venue', 'coords', 'status', 'verified_at'}
OPTIONAL_FIELDS = {'note', 'validUntil'}
TRACKING = {'fbclid', 'gclid', 'dclid', 'mc_cid', 'mc_eid'}


def instant(value):
    if not isinstance(value, str):
        raise ValueError('Expected an explicit verification timestamp')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Verification timestamp needs a timezone')
    return result.astimezone(timezone.utc)


def validate_public_url(value):
    """Public links only. This function never resolves or fetches a destination."""
    if not isinstance(value, str) or not 1 <= len(value) <= 1500:
        raise ValueError('Invalid public evidence URL')
    decoded = unquote(value)
    if re.search(r'[\x00-\x20\x7f\\]', decoded):
        raise ValueError('Unsafe public evidence URL')
    parsed = urlsplit(value)
    host = (parsed.hostname or '').rstrip('.').lower()
    if (parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port not in (None, 443)
            or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', host) or '.' not in host
            or any(host == suffix or host.endswith('.' + suffix)
                   for suffix in ('localhost', 'local', 'internal', 'intranet', 'test', 'invalid', 'onion'))
            or parsed.fragment
            or host in {'script.google.com', 'script.googleusercontent.com', 'accounts.google.com',
                        'drive.google.com', 'calendar.google.com', 'mail.google.com'}):
        raise ValueError('Expected a public HTTPS evidence URL')
    if host == 'docs.google.com' and not re.fullmatch(r'/forms/d/e/[A-Za-z0-9_-]+/viewform', parsed.path):
        raise ValueError('Only explicitly public Google Forms links are accepted')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError('IP-address evidence URLs are not accepted')
    for key, _ in parse_qsl(parsed.query, keep_blank_values=True):
        normalized = re.sub('[^a-z0-9]', '', key.casefold())
        if any(secret in normalized for secret in ('token', 'password', 'secret', 'apikey', 'signature', 'credential', 'redirect', 'returnurl')):
            raise ValueError('Credential-like evidence URL parameter')
    return value


# A directory or multi-tenant listing is a lead, never an organizer identity.
SHARED_HOSTS = frozenset("""
facebook.com instagram.com google.com googleusercontent.com googleapis.com
microsoft.com live.com office.com sharepoint.com githubusercontent.com github.com
prayersconnect.com zabihah.com youtube.com x.com twitter.com bsky.app eventbrite.com
linktr.ee ummahx.org ummahapp.io
""".split())


def shared_host(host):
    return any(host == domain or host.endswith('.' + domain) for domain in SHARED_HOSTS)


def canonical_url(value):
    parsed = urlsplit(validate_public_url(value))
    query = sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                   if not k.casefold().startswith('utm_') and k.casefold() not in TRACKING)
    # Calendar exports can serve different data with and without a final
    # slash. Preserve it for both the request and every recovery verdict.
    path = parsed.path
    if not (query == [('ical', '1')] or path.lower().endswith(('/export/', '/ical/', '.ics/'))):
        path = path.rstrip('/')
    return urlunsplit(('https', parsed.hostname.lower(), path or '/', urlencode(query), ''))


def text(value, limit, *, empty=False):
    if (not isinstance(value, str) or value != value.strip() or len(value) > limit
            or (not value and not empty) or re.search(r'[<>\x00-\x1f\x7f]', value)):
        raise ValueError('Invalid short public fact')
    return value


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,79}', value):
        raise ValueError('Invalid discovery identifier')
    return value


def iso_day(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('An explicit calendar date is required')
    return date.fromisoformat(value)


def event_facts(item):
    """Validate and copy only the facts shared by manifest and published records."""
    if not isinstance(item, dict) or not EVENT_FIELDS <= item.keys():
        raise ValueError('Incomplete discovery event')
    result = {key: item[key] for key in EVENT_FIELDS | OPTIONAL_FIELDS if key in item}
    identifier(result['registry_id'])
    for key, limit in (('organizer', 160), ('title', 160), ('time', 300), ('city', 100), ('venue', 160)):
        text(result[key], limit, empty=key in {'city', 'venue'})
    if 'note' in result:
        text(result['note'], 300)
    for key in URL_FIELDS:
        result[key] = validate_public_url(result[key])
    first, last = iso_day(result['start']), iso_day(result['end'])
    if last < first or (last - first).days > 59:
        raise ValueError('Invalid explicit event date range')
    if result['kind'] not in KINDS or result['status'] not in {'scheduled', 'cancelled', 'postponed', 'rescheduled'}:
        raise ValueError('Invalid event scope or status')
    if result['kind'] == 'online':
        if result['state'] or result['city'] or result['coords'] is not None:
            raise ValueError('Online events cannot imply a physical venue')
    elif result['state'] not in STATES or not result['city'] or not result['venue']:
        raise ValueError('A physical event needs its reviewed US venue')
    ZoneInfo(text(result['tz'], 100))
    coords = result['coords']
    if coords is not None and (not isinstance(coords, list) or len(coords) != 2
            or not all(type(n) in (int, float) for n in coords)
            or not -90 <= coords[0] <= 90 or not -180 <= coords[1] <= 180):
        raise ValueError('Invalid reviewed venue coordinates')
    if 'validUntil' in result:
        iso_day(result['validUntil'])
    elif result['kind'] == 'jummah':
        raise ValueError('Friday times need an explicit validity date')
    result['verified_at'] = instant(result['verified_at']).isoformat()
    return result


FAYETTEVILLE_HOST = 'fayettevillemasjidnc.com'


def fayetteville_event(url):
    parsed = urlsplit(url)
    return (parsed.scheme == 'https' and (parsed.hostname or '').removeprefix('www.') == FAYETTEVILLE_HOST
            and parsed.path.startswith('/event/'))


def published_fields(item):
    """Preserve provenance on fallback reads; never replace it with a build stamp."""
    result = event_facts(item)
    verified = instant(result['verified_at'])
    expires = instant(item.get('expires_at'))
    if (item.get('provenance') != PROVENANCE or instant(item.get('checked')) != verified
            or not verified < expires <= verified + timedelta(days=7)):
        raise ValueError('Discovery verification provenance changed')
    return {**result, 'checked': verified.isoformat(), 'expires_at': expires.isoformat(), 'provenance': PROVENANCE}


def eligible(item, now):
    verified = instant(item['verified_at'])
    expiry = min(verified + timedelta(days=7), instant(item['expires_at'])) if 'expires_at' in item else verified + timedelta(days=7)
    if not verified <= now < expiry:
        return False
    today = now.astimezone(ZoneInfo(item['tz'])).date()
    horizon = today + timedelta(days=365 if item['kind'] == 'national' else 89)
    return (item['status'] not in {'cancelled', 'postponed'}
            and iso_day(item['end']) >= today and iso_day(item['start']) <= horizon
            and ('validUntil' not in item or iso_day(item['validUntil']) >= today))


def validate_manifest(manifest, now):
    if now.tzinfo is None:
        raise ValueError('Validation time needs a timezone')
    if (not isinstance(manifest, dict) or set(manifest) != {'version', 'sources', 'candidates', 'events'}
            or manifest['version'] != 1):
        raise ValueError('Unrecognized discovery manifest')
    for key in ('sources', 'candidates', 'events'):
        if not isinstance(manifest[key], list) or len(manifest[key]) > 24000:
            raise ValueError('Invalid or oversized discovery collection')
    registry = {}
    for source in manifest['sources']:
        if not isinstance(source, dict) or set(source) != {'id', 'name', 'url', 'identity_url', 'reviewed_at'}:
            raise ValueError('Invalid reviewed source registry')
        key = identifier(source['id'])
        if key in registry or instant(source['reviewed_at']) > now:
            raise ValueError('Duplicate or future-dated reviewed source')
        text(source['name'], 160)
        validate_public_url(source['url'])
        validate_public_url(source['identity_url'])
        registry[key] = source
    for candidate in manifest['candidates']:
        if not isinstance(candidate, dict) or set(candidate) != {'url', 'name', 'discovered_at'}:
            raise ValueError('Invalid public discovery candidate')
        validate_public_url(candidate['url'])
        text(candidate['name'], 160)
        if instant(candidate['discovered_at']) > now:
            raise ValueError('Future-dated discovery candidate')
    rows, ids = [], set()
    for item in manifest['events']:
        if not isinstance(item, dict) or set(item) - EVENT_FIELDS - OPTIONAL_FIELDS:
            raise ValueError('Unknown fields in reviewed event')
        event = event_facts(item)
        key = identifier(event['id'])
        if key in ids:
            raise ValueError('Duplicate discovery event identifier')
        ids.add(key)
        source = registry.get(event['registry_id'])
        if (source is None or event['organizer'] != source['name']
                or canonical_url(event['source_url']) != canonical_url(source['url'])
                or canonical_url(event['identity_url']) != canonical_url(source['identity_url'])):
            raise ValueError('Event does not match its reviewed source identity')
        verified = instant(event['verified_at'])
        if verified > now:
            raise ValueError('Event verification cannot be in the future')
        if eligible(event, now):
            rows.append({**event, 'checked': verified.isoformat(),
                         'expires_at': (verified + timedelta(days=7)).isoformat(), 'provenance': PROVENANCE})
    return rows


def load_manifest(now, path=PATH):
    raw = path.read_bytes()
    if len(raw) > 1_000_000:
        raise ValueError('Discovery manifest is too large')
    return validate_manifest(json.loads(raw), now)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--validate', action='store_true', required=True)
    parser.add_argument('--now', help='Optional ISO timestamp for deterministic validation')
    args = parser.parse_args()
    now = instant(args.now) if args.now else datetime.now(timezone.utc)
    rows = load_manifest(now)
    print(f'Discovery manifest valid: {len(rows)} current reviewed events.')


if __name__ == '__main__':
    main()
