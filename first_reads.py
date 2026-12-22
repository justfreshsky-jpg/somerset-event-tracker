"""One first attempt on the existing discovery runner of this publication."""
import base64
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from discovery import instant
from health_status import REPOSITORY
import mosque_affiliations as grants
import public_sources as public

EASTERN = ZoneInfo('America/New_York')
GROUPS = (('mcmc', 'mcmc-jummah'), ('icna-national',))
ROLES = {k for group in GROUPS for k in group}
SOURCES = {s['id']: s for s in public.SOURCES if s['id'] in ROLES}
MAX_BYTES = 48_000


def allowed(env):
    # Recovery already has its own verified morning snapshot and missing-role pass.
    return (env.get('GITHUB_REPOSITORY') == REPOSITORY and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_RUN_ATTEMPT') == '1'
            and env.get('GITHUB_EVENT_NAME') in {'push', 'schedule', 'repository_dispatch'}
            and not re.match(r'^0?5 ', env.get('SCHEDULE_EXPRESSION', ''))
            and bool(re.fullmatch(r'[1-9][0-9]{0,19}', env.get('GITHUB_RUN_ID', '')))
            and bool(re.fullmatch(r'[0-9a-f]{40}', env.get('GITHUB_SHA', ''))))


def identity(env):
    return dict(run_id=env['GITHUB_RUN_ID'], commit=env['GITHUB_SHA'], event=env['GITHUB_EVENT_NAME'])


def current(stamp, now):
    when = instant(stamp)
    return (timedelta(0) <= now - when <= timedelta(minutes=5)
            and when.astimezone(EASTERN).date() == now.astimezone(EASTERN).date())


def verified(source, checked, proof):
    """Check the original first-read time again when writing or consuming a receipt."""
    try:
        return (source['id'] in ROLES and source['status'] == 'ok'
                and source['first_check'] == proof and source['last_attempt'] == source['last_success']
                and current(source['last_success'], instant(checked)))
    except (KeyError, ValueError, TypeError):
        return False


def facts(key, rows, stamp):
    # Only the regular adapter's whitelisted public fields may cross jobs.
    from refresh import normalize
    if not isinstance(rows, list):
        raise ValueError('Incomplete organizer read')
    approved = []
    for row in rows:
        if row.get('url') != SOURCES[key]['url']:
            raise ValueError('Organizer link changed')
        event = normalize(row, SOURCES[key], stamp)
        if event is None:
            raise ValueError('Unapproved row')
        approved.append(event)
    return approved


def collect(now, env):
    if not allowed(env):
        return ''
    stamp = now.isoformat()

    def read_group(group):
        outcome = {}
        for key in group:
            try:
                data = grants.read_approved_source(key, now, public.fetch_events)
                outcome[key] = facts(key, data, stamp)
            except Exception as error:
                # Only a transient transport error gets another runner. A failed
                # policy, changed document, or revoked grant is never retried.
                outcome[key] = 'timeout' if public._temporary_transport(error) else 'hold'
        return outcome

    with public.publication_access(single_attempt=True), ThreadPoolExecutor(max_workers=2) as pool:
        results = {k: v for group in pool.map(read_group, GROUPS) for k, v in group.items()}
        limits = public.read_limits()

    def encode():
        return json.dumps(dict(binding=identity(env), checked=stamp, results=results, limits=limits),
                          separators=(',', ':'), allow_nan=False).encode()

    body = encode()
    if len(body) > MAX_BYTES:
        # Never truncate a list or discard a denial to fit a transfer.
        results['mcmc'] = 'hold'  # the only variable-length calendar
        body = encode()
        if len(body) > MAX_BYTES:
            raise ValueError('First read transfer too large')
    for key, rows in results.items():
        print(key, 'verified' if isinstance(rows, list) else rows)
    # Native job output, never run input, command text, stored artifact or cache.
    return hashlib.sha256(body).hexdigest() + '.' + base64.b64encode(body).decode('ascii')


def receive(now, env):
    if not allowed(env):
        return {}
    expected = env.get('GITHUB_JOB') == 'publish' and (
        env['GITHUB_EVENT_NAME'] == 'push' or env.get('SCHEDULE_EXPRESSION', '').startswith('30 '))

    def missing():
        if not expected:
            return {}
        # A lost handoff could conceal a rate limit or robots denial.
        public.hold_origins(s['url'] for s in SOURCES.values())
        print('First read transfer unavailable. Holding three roles for this publication.')
        return {key: (now.isoformat(), None, None) for key in ROLES}

    raw = env.get('FIRST_READS', '')
    try:
        if len(raw) > MAX_BYTES * 2:
            return missing()
        digest, encoded = raw.split('.', 1)
        data = base64.b64decode(encoded, validate=True)
        if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
            return missing()
        value = json.loads(data)
        proof, stamp, results = value['binding'], value['checked'], value['results']
        if proof != identity(env) or not isinstance(results, dict) or set(results) != ROLES or instant(stamp) > now:
            return missing()
        fresh = current(stamp, now)
        initial = {}
        for key, rows in results.items():
            if rows == 'timeout' or grants.source_state(key, now) != 'approved':
                continue
            if rows == 'hold':
                initial[key] = stamp, proof, None
            elif fresh:
                checked = facts(key, rows, stamp)
                if checked != rows:
                    return missing()
                initial[key] = stamp, proof, checked
        public.apply_read_limits(value['limits'])
        return initial
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return missing()


def main():
    if not allowed(os.environ):
        return
    from organizer_approvals import install_remote
    install_remote(datetime.now(timezone.utc))
    payload = collect(datetime.now(timezone.utc), os.environ)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
        print('first_reads=' + payload, file=f)


if __name__ == '__main__':
    main()
