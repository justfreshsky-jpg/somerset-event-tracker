"""Publish only opaque workflow evidence on a branch independent of GitHub Pages."""
import base64
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPOSITORY = 'justfreshsky-jpg/somerset-event-tracker'
from workspace_clock import automatic, AUTOMATIC_EVENTS

BRANCH = 'health-status'
ENTRY_KEYS = ('run_id', 'attempt', 'event', 'commit', 'started_at', 'completed_at',
              'outcome', 'coverage', 'receipt_sha256')
OUTCOMES = {'success', 'failure', 'cancelled', 'skipped'}
EVENTS = {'schedule', 'repository_dispatch', 'push', 'workflow_dispatch'}
LIMIT = 32_000_000


def instant(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise ValueError('Invalid status timestamp')
    return datetime.fromisoformat(value[:-1] + '+00:00')


def entry(value):
    """Whitelist retained evidence; never copy arbitrary existing public text."""
    result = {key: value[key] for key in ENTRY_KEYS}
    if (not re.fullmatch(r'[1-9][0-9]{0,19}', result['run_id'])
            or not re.fullmatch(r'[1-9][0-9]{0,3}', result['attempt'])
            or result['event'] not in EVENTS or result['outcome'] not in OUTCOMES
            or not re.fullmatch(r'[0-9a-f]{40}', result['commit'])
            or instant(result['completed_at']) < instant(result['started_at'])):
        raise ValueError('Invalid status identity')
    coverage, digest = result['coverage'], result['receipt_sha256']
    if coverage is not None:
        required, successful = coverage['required'], coverage['successful']
        if (type(required) is not int or type(successful) is not int
                or not 0 <= successful <= required <= 16000 or required == 0):
            raise ValueError('Invalid status coverage')
        result['coverage'] = {'required': required, 'successful': successful}
    if digest is not None and not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('Invalid receipt digest')
    if result['outcome'] == 'success' and (coverage is None or digest is None):
        raise ValueError('Successful deployment requires receipt evidence')
    return result


def merge_status(previous, run, env, now):
    """Native identity plus job results; reruns never repair original schedule proof."""
    if (env['GITHUB_REPOSITORY'] != REPOSITORY or env['GITHUB_REF'] != 'refs/heads/main'
            or str(run['id']) != env['GITHUB_RUN_ID']
            or str(run['run_attempt']) != env['GITHUB_RUN_ATTEMPT']
            or run['event'] != env['GITHUB_EVENT_NAME']
            or run['head_sha'] != env['GITHUB_SHA'] or run['head_branch'] != 'main'
            or run['path'] != '.github/workflows/pages.yml'):
        raise ValueError('Unexpected workflow identity')
    started, created = instant(run['run_started_at']), instant(run['created_at'])
    # GitHub's attempt API can report creation one second after the start.
    # Keep both original timestamps and reject future times or larger inversions.
    if (now.tzinfo != timezone.utc or max(created, started) > now
            or created - started > timedelta(seconds=1)):
        raise ValueError('Invalid workflow times')
    results = [env['VERIFY_RESULT'], env['PUBLISH_RESULT']]
    if any(result not in OUTCOMES for result in results):
        raise ValueError('Unknown workflow outcome')
    outcome = next((result for result in ('failure', 'cancelled', 'skipped') if result in results), 'success')
    coverage = digest = None
    if outcome == 'success':
        match = re.fullmatch(r'([0-9]+)/([0-9]+)', env.get('PUBLISH_COVERAGE', ''))
        if not match:
            raise ValueError('Deployment coverage receipt missing')
        coverage = {'required': int(match[2]), 'successful': int(match[1])}
        digest = env.get('PUBLISH_RECEIPT', '')
    current = entry(dict(run_id=env['GITHUB_RUN_ID'], attempt=env['GITHUB_RUN_ATTEMPT'],
                         event=env['GITHUB_EVENT_NAME'], commit=env['GITHUB_SHA'],
                         started_at=run['run_started_at'], completed_at=now.isoformat().replace('+00:00', 'Z'),
                         outcome=outcome, coverage=coverage, receipt_sha256=digest))
    if previous and (previous.get('schema') != 1 or previous.get('stage') != 'public'):
        raise ValueError('Unexpected previous status schema')
    latest = entry(previous['latest_deployment']) if previous.get('latest_deployment') else None
    if latest and latest['outcome'] != 'success':
        raise ValueError('Unexpected previous deployment outcome')
    scheduled = {}
    cutoff = now.date() - timedelta(days=6)
    for day, value in previous.get('scheduled', {}).items():
        if cutoff <= date.fromisoformat(day) <= now.date():
            saved = entry(value)
            if saved['event'] not in AUTOMATIC_EVENTS or saved['attempt'] != '1':
                raise ValueError('Invalid original schedule evidence')
            scheduled[day] = saved
    expected_day = created.date().isoformat()
    if automatic(env) and current['attempt'] == '1' and created.date() >= cutoff:
        prior = scheduled.get(expected_day)
        def healthy(value):
            return (value and value['outcome'] == 'success' and value['coverage']
                    and value['coverage']['successful'] == value['coverage']['required'])
        # A later native clock event can recover today's failed/partial scan.
        # A manual rerun (attempt >1) still cannot replace automatic evidence.
        if prior is None or (healthy(current) and not healthy(prior)
                             and current['run_id'] != prior['run_id']
                             and instant(current['started_at']) > instant(prior['started_at'])):
            scheduled[expected_day] = current
    if outcome == 'success' and (latest is None or now >= instant(latest['completed_at'])):
        latest = current
    return {'schema': 1, 'stage': 'public', 'updated_at': now.isoformat().replace('+00:00', 'Z'),
            'latest_deployment': latest, 'scheduled': dict(sorted(scheduled.items()))}


class ApiError(Exception):
    def __init__(self, status):
        super().__init__('GitHub status request failed')
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Unexpected GitHub redirect')


def api_client(token):
    opener = build_opener(NoRedirect)
    def request(method, path, payload=None):
        body = None if payload is None else json.dumps(payload).encode()
        req = Request('https://api.github.com/repos/' + REPOSITORY + path, body, method=method,
                      headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                               'Content-Type': 'application/json', 'X-GitHub-Api-Version': '2022-11-28',
                               'User-Agent': 'public-event-health-receipt'})
        try:
            with opener.open(req, timeout=15) as response:
                data = response.read(LIMIT + 1)
                if len(data) > LIMIT:
                    raise ValueError('Status response too large')
                return json.loads(data)
        except HTTPError as error:
            raise ApiError(error.code) from None
    return request


def content_bytes(api, item, limit):
    """Contents returns no body above 1 MB; fetch the immutable blob by SHA."""
    if item.get('encoding') == 'none' and item.get('size', limit + 1) <= limit:
        sha = item.get('sha', '')
        if not re.fullmatch(r'[a-f0-9]{40}', sha):
            raise ValueError('Invalid content blob identity')
        item = api('GET', '/git/blobs/' + sha)
    if item.get('encoding') != 'base64':
        raise ValueError('Unexpected status content encoding')
    raw = base64.b64decode(item['content'], validate=False)
    if len(raw) > limit:
        raise ValueError('Previous status too large')
    return raw


def publish_files(api, path, update, message):
    """Update known public evidence atomically, preserving the other stage's files."""
    for attempt in range(3):
        try:
            ref = api('GET', '/git/ref/heads/' + BRANCH)
        except ApiError as error:
            if error.status != 404:
                raise
            ref = None
        parent = ref['object']['sha'] if ref else None
        previous = {}
        if parent:
            try:
                content = api('GET', '/contents/' + path + '?ref=' + parent)
            except ApiError as error:
                if error.status != 404:
                    raise
                content = None
            if content:
                raw = content_bytes(api, content, 16_000_000)
                previous = json.loads(raw)
        status, files = update(previous)
        payload = {'tree': [{'path': name, 'mode': '100644', 'type': 'blob', 'content': value}
                            for name, value in files.items()]}
        if parent:
            payload['base_tree'] = api('GET', '/git/commits/' + parent)['tree']['sha']
        tree = api('POST', '/git/trees', payload)
        commit = api('POST', '/git/commits', {'message': message,
                                            'tree': tree['sha'], 'parents': [parent] if parent else []})
        try:
            if parent:
                api('PATCH', '/git/refs/heads/' + BRANCH, {'sha': commit['sha'], 'force': False})
            else:
                api('POST', '/git/refs', {'ref': 'refs/heads/' + BRANCH, 'sha': commit['sha']})
            return status
        except ApiError as error:
            if error.status not in (409, 422) or attempt == 2:
                raise
    raise RuntimeError('Status update could not be saved')


def publish(api, run, env, now):
    def update(previous):
        status = merge_status(previous, run, env, now)
        return status, {'public.json': json.dumps(status, sort_keys=True, separators=(',', ':')) + '\n'}
    return publish_files(api, 'public.json', update, 'Update public health status')


def main():
    env = os.environ
    api = api_client(env['GITHUB_TOKEN'])
    run_id, attempt = env['GITHUB_RUN_ID'], env['GITHUB_RUN_ATTEMPT']
    if not re.fullmatch(r'[1-9][0-9]*', run_id) or not re.fullmatch(r'[1-9][0-9]*', attempt):
        raise ValueError('Invalid workflow identity')
    run = api('GET', '/actions/runs/' + run_id + '/attempts/' + attempt)
    publish(api, run, env, datetime.now(timezone.utc))
    print('Public status receipt saved.')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Never log response bodies, request headers, account details, or tokens.
        print('Public status receipt failed; inspect this workflow job.', file=sys.stderr)
        sys.exit(1)
