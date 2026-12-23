"""Bounded cloud recovery: skip only after today's automatic publication is verified."""
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from zoneinfo import ZoneInfo
from urllib.request import urlopen

from health_status import api_client, entry, instant
from workspace_clock import automatic, prepare, AUTOMATIC_EVENTS

VIEWER = 'https://ummahnear.com/'
PUBLISHER = 'https://events.ummahnear.com/'
SCHEDULES = {'30 7 * * *', '30 8 * * *',
             '5 8 * * *', '5 9 * * *', '0 6 * * *', '0 7 * * *', '0 21 * * *', '0 22 * * *'}

LEGACY_SCHEDULES = {'0 4 * * *', '0 5 * * *'}

def normalize_schedule(value):
    """Accept reviewed seasonal slots and prior receipts during cutover."""
    match = re.fullmatch(r'(0|5|30) 0?([4-9]|21|22) \* \* \*', value) if isinstance(value, str) else None
    if not match:
        return None
    schedule = f'{match[1]} {match[2]} * * *'
    return schedule if schedule in SCHEDULES | LEGACY_SCHEDULES else None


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
    if scheduled['event'] not in AUTOMATIC_EVENTS or scheduled['attempt'] != '1':
        return False
    raw = read('health.json')
    if hashlib.sha256(raw).hexdigest() != latest['receipt_sha256']:
        return False
    from health_receipt import valid_files
    files = json.loads(raw)['files']
    return (valid_files(files)
            and all(hashlib.sha256(read(name)).hexdigest() == files[name] for name in files))


def read_public(name):
    # The unified site serves its own interface and forwards catalog JSON.
    raw = read_asset(PUBLISHER, name)
    if name.endswith('.json') and read_asset(VIEWER, name) != raw:
        raise ValueError('Visitor catalog differs from publication')
    return raw


def read_asset(origin, name):
    with urlopen(origin + name, timeout=15) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('Public asset too large')
        return raw


def in_refresh_window(now, schedule=None):
    local = now.astimezone(ZoneInfo('America/New_York'))
    if schedule is not None:
        schedule = normalize_schedule(schedule)
        if schedule is None:
            return False
        # Only the UTC candidate matching the current Eastern season owns work.
        hour = int(schedule.split()[1])
        minute = int(schedule.split()[0])
        intended = now.replace(hour=hour, minute=minute, second=0, microsecond=0).astimezone(ZoneInfo('America/New_York'))
        if (intended.hour, intended.minute) not in {(3, 30), (4, 5)}:
            return False
    return (3, 30) <= (local.hour, local.minute) < (4, 35)


def push_ready(env, now):
    # A code release between midnight and the ordinary publication must not
    # replace a verified catalog with one missing the day's discovery input.
    local = now.astimezone(ZoneInfo('America/New_York'))
    if env.get('GITHUB_EVENT_NAME') != 'push' or (local.hour, local.minute) >= (3, 30):
        return True
    from cloud_discovery import native_intake
    try:
        native_intake(now, env=env)
        return True
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        print('Source changes ready. Catalog publication waits for the ordinary discovery input.')
        return False


def main():
    env = dict(os.environ)
    if env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and env.get('PRIMARY_DIRECTORY_ONLY') == 'true':
        with open(env['GITHUB_OUTPUT'], 'a') as output:
            output.write('refresh=false\ndiscovery=false\ndirectory=true\nautomatic=false\n')
        return
    refresh = push_ready(env, datetime.now(timezone.utc))
    schedule, workspace, approval_floor = prepare(env, datetime.now(timezone.utc))
    env['SCHEDULE_EXPRESSION'] = schedule
    env['WORKSPACE_AUTOMATIC'] = str(workspace).lower()
    directory = automatic(env) and normalize_schedule(schedule) in {'0 21 * * *', '0 22 * * *'}
    discovery = automatic(env) and normalize_schedule(schedule) in {'0 4 * * *', '0 5 * * *', '0 6 * * *', '0 7 * * *'}
    if env.get('GITHUB_EVENT_NAME') == 'schedule' and env.get('SCHEDULE_OWNER') == 'workspace':
        discovery = False
        with open(env['GITHUB_OUTPUT'], 'a') as output:
            output.write('refresh=false\ndiscovery=false\ndirectory=false\nautomatic=false\n')
        return
    with open(env['GITHUB_OUTPUT'], 'a') as output:
        output.write('approval_floor=' + approval_floor + '\n')
        output.write('directory=' + str(directory).lower() + '\n')
        output.write('automatic=' + str(workspace).lower() + '\nschedule=' + schedule + '\ndiscovery=' + str(discovery).lower() + '\n')
    if automatic(env):
        if not in_refresh_window(datetime.now(timezone.utc), env.get('SCHEDULE_EXPRESSION', '')):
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
