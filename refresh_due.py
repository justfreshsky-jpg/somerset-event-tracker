"""Bounded cloud recovery: skip only after today's automatic publication is verified."""
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from zoneinfo import ZoneInfo
from urllib.request import urlopen

from health_status import api_client, entry, instant

VIEWER = 'https://justfreshsky-jpg.github.io/somerset-event-tracker/'


def already_updated(status, now, read):
    if status.get('schema') != 1 or status.get('stage') != 'public':
        return False
    scheduled = entry(status.get('scheduled', {}).get(now.date().isoformat(), {}))
    latest = entry(status.get('latest_deployment', {}))
    for record in (scheduled, latest):
        coverage = record['coverage']
        if (record['outcome'] != 'success' or not coverage
                or coverage['successful'] != coverage['required']
                or not record['receipt_sha256']
                or not instant(record['started_at']).date() == now.date()
                or not instant(record['started_at']) <= instant(record['completed_at']) <= now):
            return False
    if scheduled['event'] != 'schedule' or scheduled['attempt'] != '1':
        return False
    raw = read('health.json')
    if hashlib.sha256(raw).hexdigest() != latest['receipt_sha256']:
        return False
    from health_receipt import FILES
    files = json.loads(raw)['files']
    return (set(files) == set(FILES)
            and all(hashlib.sha256(read(name)).hexdigest() == files[name] for name in FILES))


def read_public(name):
    with urlopen(VIEWER + name, timeout=15) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('Public asset too large')
        return raw


def in_refresh_window(now):
    local = now.astimezone(ZoneInfo('America/New_York'))
    return (3, 30) <= (local.hour, local.minute) < (5, 0)


def main():
    refresh = True
    if os.environ.get('GITHUB_EVENT_NAME') == 'schedule':
        if not in_refresh_window(datetime.now(timezone.utc)):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
                output.write('refresh=false\n')
            return
        try:
            api = api_client(os.environ['GITHUB_TOKEN'])
            result = api('GET', '/contents/public.json?ref=health-status')
            status = json.loads(base64.b64decode(result['content']))
            refresh = not already_updated(status, datetime.now(timezone.utc), read_public)
        except Exception:
            # Missing/unreadable proof must allow recovery, never falsely suppress it.
            refresh = True
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('refresh=' + str(refresh).lower() + '\n')


if __name__ == '__main__':
    main()
