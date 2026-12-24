"""Minimal owner-produced approval attestations; never provider execution proof."""
import csv
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys

KIND = 'organizer-approval-snapshot'
FIELDS = {'organizer_id', 'state', 'verified_at', 'expires_at', 'evidence_revision'}
RUN_FIELDS = {'id', 'trigger_source', 'started_at', 'completed_at'}
# Studio's test button can also report AUTOMATED. Only the private registered
# Apps Script trigger may produce this attestation; Studio only transports it.
TRIGGER = 'APPS_SCRIPT_REGISTERED_TRIGGER'
LIMIT = 16_000_000
STATE_FILE = 'organizer-approvals.json'
MARKER_FILE = 'organizer-approvals.sha256'
LOCAL = Path(__file__).parent / '.cache' / STATE_FILE


class LegacyIntake(ValueError):
    pass


def instant(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z', value):
        raise ValueError('Invalid approval timestamp')
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def known(profiles):
    identities = {p['id']: p for p in profiles if p.get('approval_state') == 'approved' and not p.get('_directory_profile')}
    if not 0 < len(identities) <= 25:
        raise ValueError('Approval inventory requires review')
    return identities


def records(values, profiles, now):
    identities = known(profiles)
    if not isinstance(values, list) or len(values) != len(identities):
        raise ValueError('Incomplete approval inventory')
    result = {}
    for value in values:
        if not isinstance(value, dict) or set(value) != FIELDS:
            raise ValueError('Unexpected approval fields')
        key = value['organizer_id']
        if key not in identities or key in result or value['state'] not in {'approved', 'hold', 'unavailable'}:
            raise ValueError('Unexpected approval identity or state')
        triple = [value[k] for k in ('verified_at', 'expires_at', 'evidence_revision')]
        if all(v is None for v in triple):
            if value['state'] == 'approved':
                raise ValueError('Approval has no verified evidence')
        else:
            verified, expires = instant(triple[0]), instant(triple[1])
            if (not verified <= now or not verified < expires <= verified + timedelta(days=90)
                    or not isinstance(triple[2], str) or not re.fullmatch(r'[0-9a-f]{64}', triple[2])):
                raise ValueError('Invalid approval evidence or expiry')
        result[key] = dict(value)
    return result


def verified_places(values, completed):
    """A short-lived place attestation has no organizer, account or calendar rights."""
    import discovery as d
    from organizer_exclusions import excluded
    from website_leads import place_key
    fields = {'id', 'name', 'address', 'city', 'state', 'url', 'reviewed_at', 'expires_at'}
    if not isinstance(values, list) or len(values) > 4000:
        raise ValueError('Invalid directory-only snapshot')
    ids, addresses = set(), set()
    for place in values:
        if not isinstance(place, dict) or set(place) != fields:
            raise ValueError('Unexpected directory-only fields')
        for field, limit in [('name', 160), ('address', 240), ('city', 100), ('url', 1000)]:
            d.text(place[field], limit)
        key = 'place-' + hashlib.sha256(place['url'].encode()).hexdigest()[:20]
        if not isinstance(place['state'], str):
            raise ValueError('Invalid directory-only state')
        address = place_key(place)
        if (place['id'] != key or key in ids or address in addresses or not all(address)
                or not re.fullmatch(r'https://prayersconnect\.com/mosques/[0-9]{1,12}-[a-z0-9-]+/?', place['url'])
                or place['state'] not in d.STATES or excluded(place)):
            raise ValueError('Invalid directory-only identity')
        start, end = instant(place['reviewed_at']), instant(place['expires_at'])
        if not start <= completed < end <= start + timedelta(days=30):
            raise ValueError('Invalid directory-only validity')
        ids.add(key)
        addresses.add(address)
    return sorted(values, key=lambda p: p['id'])


def add_places(directory, saved, now):
    """Only extend state directory shards, after event and venue selection."""
    from central_mosques import MOSQUES
    from website_leads import place_key, identity_names
    excluded_ids = SUSPENDED_DIRECTORY_IDS | set(saved.get('new_organizer_holds', []))
    organizers = saved.get('new_organizers', [])
    # Inactive legacy sites are absent from the filtered directory. Reserve
    # them too, including aliases for the entry with no usable street.
    legacy = [dict(m, state='NJ') for m in MOSQUES]
    reserved = {place_key(p) for p in [*directory, *organizers, *legacy]}
    uncertain = {(state, city, name) for p in legacy for state, city, street in [place_key(p)]
                 if not street for name in identity_names(p['name'])}
    ids = excluded_ids | {p['id'] for p in organizers}
    for p in saved.get('verified_places', []):
        key = place_key(p)
        if (instant(p['expires_at']) <= now or key in reserved
                or any((*key[:2], name) in uncertain for name in identity_names(p['name']))
                or p['id'].replace('place-', 'directory-', 1) in ids):
            continue
        directory.append({k: v for k, v in p.items() if k != 'reviewed_at'})
        reserved.add(key)
    directory.sort(key=lambda p: (p['state'], p['name'].casefold(), p['id']))


def snapshot(value, profiles, now):
    version = value.get('version') if isinstance(value, dict) else None
    fields = {'version', 'kind', 'automatic_run', 'approvals'} | ({'new_organizers'} if version == 2 else set())
    if version == 2 and 'verified_places' in value:
        fields.add('verified_places')
    if not isinstance(value, dict) or set(value) != fields or type(version) is not int or version not in (1, 2) or value['kind'] != KIND:
        raise ValueError('Unexpected owner approval snapshot')
    run = value['automatic_run']
    if not isinstance(run, dict) or set(run) != RUN_FIELDS:
        raise ValueError('Unexpected owner attestation fields')
    started, completed = instant(run['started_at']), instant(run['completed_at'])
    if (not isinstance(run['id'], str) or not re.fullmatch(r'\d{1,20}-\d{1,20}', run['id'])
            or run['trigger_source'] not in {TRIGGER, 'APPS_SCRIPT_OWNER_MANUAL'} or not started <= completed <= now
            or completed - started > timedelta(minutes=5)
            or abs(int(run['id'].split('-')[0]) - int(started.timestamp() * 1000)) > 1000):
        raise ValueError('Invalid owner approval attestation')
    approved = records(value['approvals'], profiles, completed)
    result = {'version': version, 'kind': KIND, 'automatic_run': dict(run),
              'approvals': [approved[key] for key in sorted(approved)]}
    if version == 2:
        import dynamic_organizers
        result['new_organizers'] = dynamic_organizers.validate(value['new_organizers'], profiles, completed)
        if 'verified_places' in value:
            result['verified_places'] = verified_places(value['verified_places'], completed)
    return result


def intake(body, profiles, now):
    """Only the newest prepended row can advance policy; event rows never approve."""
    if len(body.encode()) > 32_000_000:
        raise ValueError('Approval intake is too large')
    csv.field_size_limit(LIMIT)
    reader = csv.DictReader(io.StringIO(body))
    if reader.fieldnames != ['run_started_at', 'public_event_batch_json']:
        raise ValueError('Unexpected approval intake columns')
    row = next(reader, None)
    if not row or set(row) != set(reader.fieldnames):
        raise ValueError('Approval snapshot unavailable')
    payload = json.loads(row['public_event_batch_json'])
    if isinstance(payload, dict) and payload.get('version') == 2 and set(payload) == {'version', 'events', 'candidates', 'gaps'}:
        raise LegacyIntake('Legacy event intake is not an approval')
    if isinstance(payload, dict) and payload.get('version') == 3:
        if (set(payload) != {'version', 'kind', 'run_id', 'parts', 'sha256'}
                or payload['kind'] != 'organizer-approval-manifest'
                or type(payload['parts']) is not int or not 1 <= payload['parts'] <= 1500
                or not re.fullmatch(r'[0-9a-f]{64}', str(payload['sha256']))):
            raise ValueError('Invalid multipart approval manifest')
        parts = []
        for index in range(payload['parts']):
            part_row = next(reader, None)
            if not part_row or part_row.get('run_started_at') != row['run_started_at']:
                raise ValueError('Incomplete multipart approval batch')
            part = json.loads(part_row['public_event_batch_json'])
            if (set(part) != {'version', 'kind', 'run_id', 'index', 'text'}
                    or part['version'] != 3 or part['kind'] != 'organizer-approval-part'
                    or part['run_id'] != payload['run_id'] or type(part['index']) is not int
                    or part['index'] != index or not isinstance(part['text'], str)
                    or len(part['text']) > 12000):
                raise ValueError('Invalid multipart approval part')
            parts.append(part['text'])
        text = ''.join(parts)
        if len(text.encode()) > LIMIT or hashlib.sha256(text.encode()).hexdigest() != payload['sha256']:
            raise ValueError('Multipart approval revision mismatch')
        decoded = json.loads(text)
        if decoded.get('automatic_run', {}).get('id') != payload['run_id']:
            raise ValueError('Multipart approval run mismatch')
        payload = decoded
    value = snapshot(payload, profiles, now)
    if instant(row['run_started_at']) != instant(value['automatic_run']['started_at']):
        raise ValueError('Approval row timestamp mismatch')
    if now - instant(value['automatic_run']['completed_at']) > timedelta(days=2):
        raise ValueError('Owner approval snapshot is stale')
    return value


def initial(profiles):
    """Reviewed one-time configuration, not an automatic observation or renewal."""
    return {'version': 1, 'kind': 'organizer-approval-state', 'latest_snapshot_at': None, 'transport': None,
            'approvals': [{'organizer_id': key, 'state': 'unavailable', 'verified_at': None,
                           'expires_at': None, 'evidence_revision': None} for key in sorted(known(profiles))]}


def state(value, profiles, now):
    version = value.get('version') if isinstance(value, dict) else None
    fields = {'version', 'kind', 'latest_snapshot_at', 'approvals', 'transport'} | ({'new_organizers', 'new_organizer_holds'} if version == 2 else set())
    if version == 2 and 'verified_places' in value:
        fields.add('verified_places')
    if not isinstance(value, dict) or set(value) != fields or type(version) is not int or version not in (1, 2) or value['kind'] != 'organizer-approval-state':
        raise ValueError('Unexpected durable approval state')
    latest = value['latest_snapshot_at']
    if latest is not None and instant(latest) > now:
        raise ValueError('Future durable approval state')
    transport = value['transport']
    if transport is not None and (not isinstance(transport, dict) or set(transport) != {'checked_at', 'outcome'}
            or transport['outcome'] not in {'available', 'unavailable', 'awaiting-first-snapshot'}
            or instant(transport['checked_at']) > now):
        raise ValueError('Invalid approval transport observation')
    approved = records(value['approvals'], profiles, now)
    if latest is None and any(p['state'] != 'unavailable' or p['verified_at'] is not None for p in approved.values()):
        raise ValueError('Uninitialized approval state contains observations')
    result = dict(value, approvals=[approved[key] for key in sorted(approved)])
    if version == 2:
        import dynamic_organizers
        result['new_organizers'] = dynamic_organizers.validate(value['new_organizers'], profiles, now)
        if 'verified_places' in value:
            result['verified_places'] = verified_places(value['verified_places'], instant(latest))
        holds = value['new_organizer_holds']
        if not isinstance(holds, list) or len(holds) != len(set(holds)) or not set(holds) <= {p['id'] for p in result['new_organizers']}:
            raise ValueError('Unexpected new organizer hold')
        if latest is None and result['new_organizers']:
            raise ValueError('New organizer has no native private snapshot')
    return result


def merge(previous, incoming, profiles, now):
    """Unavailable never renews; conflict holds cannot be cleared automatically."""
    previous, incoming = state(previous, profiles, now), snapshot(incoming, profiles, now)
    completed = incoming['automatic_run']['completed_at']
    if previous['latest_snapshot_at'] and instant(completed) < instant(previous['latest_snapshot_at']):
        raise ValueError('Approval snapshot moved backwards')
    saved = {p['organizer_id']: p for p in previous['approvals']}
    for current in incoming['approvals']:
        prior = saved[current['organizer_id']]
        if current['state'] == 'hold':
            saved[current['organizer_id']] = dict(prior, state='hold')
        elif current['state'] == 'approved' and prior['state'] != 'hold':
            baseline = known(profiles)[current['organizer_id']]['reviewed_at']
            floor = datetime.fromisoformat(baseline.replace('Z', '+00:00'))
            if floor.tzinfo is None:
                floor = floor.replace(tzinfo=timezone.utc)
            if prior['verified_at']:
                floor = max(floor, instant(prior['verified_at']))
            if instant(current['verified_at']) < floor:
                raise ValueError('Approval verification moved backwards')
            saved[current['organizer_id']] = current
    result = dict(previous, latest_snapshot_at=completed, approvals=[saved[key] for key in sorted(saved)])
    # Replace complete place lists. A missing entry never renews earlier evidence.
    result.pop('verified_places', None)
    if 'verified_places' in incoming:
        result['verified_places'] = incoming['verified_places']
    if incoming['version'] == 2:
        import dynamic_organizers
        prior, current = previous.get('new_organizers', []), incoming['new_organizers']
        # A complete current snapshot omits held/retired identities. Keep their
        # minimal identity and sticky hold so later rows cannot resurrect them.
        holds = set(previous.get('new_organizer_holds', [])) | ({p['id'] for p in prior} - {p['id'] for p in current})
        combined = dynamic_organizers.merge(prior, current)
        result.update(version=2, new_organizers=dynamic_organizers.validate(combined, profiles, now), new_organizer_holds=sorted(holds))
    return result


def encoded(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n'
    if len(raw.encode()) > LIMIT:
        raise ValueError('Approval state is too large')
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def profiles():
    from mosque_affiliations import REGISTRY, ORGANIZERS
    return REGISTRY['mosques'] + ORGANIZERS


def load(api, reviewed, now):
    """Pin both files to one branch revision. Absence never resets a saved hold."""
    revision = api('GET', '/git/ref/heads/health-status')['object']['sha']
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Invalid approval branch revision')
    def read(name):
        item = api('GET', '/contents/' + name + '?ref=' + revision)
        from health_status import content_bytes
        raw = content_bytes(api, item, LIMIT)
        if len(raw) > LIMIT:
            raise ValueError('Approval file is too large')
        return raw
    marker, raw = read(MARKER_FILE), read(STATE_FILE)
    if not re.fullmatch(rb'[0-9a-f]{64}\n', marker) or hashlib.sha256(raw).hexdigest().encode() + b'\n' != marker:
        raise ValueError('Approval state revision mismatch')
    return state(json.loads(raw), reviewed, now)


def apply(saved, reviewed, now):
    """Update only dated approval values, never identities, hosts or obligations."""
    saved = state(saved, reviewed, now)
    by_id = known(reviewed)
    for record in saved['approvals']:
        profile = by_id[record['organizer_id']]
        if record['state'] == 'hold':
            profile['_approval_hold'] = True
        elif record['state'] == 'approved' and not profile.get('_approval_hold'):
            # The durable merger already checks ordering against the manual baseline.
            floor = datetime.fromisoformat(profile['reviewed_at'].replace('Z', '+00:00'))
            floor = floor.replace(tzinfo=timezone.utc) if floor.tzinfo is None else floor
            if instant(record['verified_at']) < floor:
                raise ValueError('Durable approval predates reviewed baseline')
            profile['reviewed_at'], profile['expires_at'] = record['verified_at'], record['expires_at']
    return saved


def install_remote(now):
    from health_status import api_client
    reviewed = profiles()
    saved = apply(load(api_client(os.environ['GITHUB_TOKEN']), reviewed, now), reviewed, now)
    install_new_profiles(saved, now)
    return saved


# Opaque scope changes reviewed independently of the producer. An ordinary
# missing, held or expired grant alone never retires a required source.
SUSPENDED_DIRECTORY_IDS = frozenset({
    'directory-694874c0ddeb9a1dd218',
    # Superseded directory keys. Replacement keys never inherit a grant.
    'directory-a8dea9bdc9827a8fb2b9',
    'directory-e6c1cfae342cfd0d1d46',
})


def install_new_profiles(saved, now, *, collecting=False):
    """Install only the private producer's validated minimal grants in memory."""
    import dynamic_organizers
    from mosque_affiliations import REGISTRY
    checked = state(saved, profiles(), now)
    additions = dynamic_organizers.profiles(checked.get('new_organizers', []))
    held = set(checked.get('new_organizer_holds', []))
    for profile in additions:
        suspended = profile['id'] in SUSPENDED_DIRECTORY_IDS
        profile['_approval_hold'] = suspended or profile['id'] in held
        if suspended and profile['id'] in held:
            profile['_outside_discovery'] = True
    fixed = [p for p in REGISTRY['mosques'] if not p.get('_directory_profile')]
    dynamic_organizers.apply_reviewed_moves(additions, fixed, now, collecting=collecting)
    REGISTRY['mosques'][:] = fixed + additions


def sync(api, read_intake, reviewed, now, approval_floor=None):
    from health_status import publish_files
    previous = load(api, reviewed, now)
    incoming, outcome = None, 'unavailable'
    try:
        incoming = intake(read_intake(), reviewed, now)
        # Validate ordering before the atomic updater; a bad grant cannot replace policy.
        merge(previous, incoming, reviewed, now)
        outcome = 'available'
    except LegacyIntake:
        if previous['latest_snapshot_at'] is None:
            outcome = 'awaiting-first-snapshot'
    except Exception:
        incoming = None
    if approval_floor:
        run = incoming['automatic_run'] if incoming else {}
        if (outcome != 'available' or run.get('trigger_source') != TRIGGER
                or instant(run['completed_at']) < instant(approval_floor)):
            raise ValueError('Current verified automatic approval transfer required')
    def update(current):
        merged = merge(current, incoming, reviewed, now) if incoming else state(current, reviewed, now)
        merged['transport'] = {'checked_at': now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'), 'outcome': outcome}
        raw, digest = encoded(merged)
        return merged, {STATE_FILE: raw, MARKER_FILE: digest + '\n'}
    return publish_files(api, STATE_FILE, update, 'Record minimal owner approval state')


def main():
    reviewed = profiles()
    now = datetime.now(timezone.utc)
    if len(sys.argv) == 3 and sys.argv[1] == '--seed':
        # Explicit external output for the existing branch's one-time reviewed setup.
        destination = Path(sys.argv[2]).resolve()
        if destination.is_relative_to(Path(__file__).parent.resolve()):
            raise ValueError('Seed configuration must stay outside the checkout')
        destination.mkdir(parents=True, exist_ok=False)
        raw, digest = encoded(initial(reviewed))
        (destination / STATE_FILE).write_text(raw)
        (destination / MARKER_FILE).write_text(digest + '\n')
        print('Prepared approval configuration only; no run evidence or network calls.')
        return
    from health_status import api_client
    from cloud_discovery import FEED, read
    api = api_client(os.environ['GITHUB_TOKEN'])
    saved = (load(api, reviewed, now) if sys.argv[1:] == ['--load-only'] else
             sync(api, lambda: read(FEED.replace('range=A1:B8', 'range=A1:B1502'), 32_000_000), reviewed, now,
                  os.environ.get('MIN_VERIFIED_APPROVAL_AT')))
    LOCAL.parent.mkdir(exist_ok=True)
    LOCAL.write_text(encoded(saved)[0])
    print('Minimal organizer approval state verified.')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('Organizer approval state unavailable; publication held.', file=sys.stderr)
        sys.exit(1)
