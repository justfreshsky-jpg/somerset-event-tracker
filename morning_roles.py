"""Use an already verified automatic direct role once during same-morning recovery."""
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from discovery import SOURCE, instant
from health_status import entry
from workspace_clock import AUTOMATIC_EVENTS

EASTERN = ZoneInfo('America/New_York')


def in_cycle(proof, checked, now, env):
    """No pushes, manual runs, reruns, midnight crossover or chained credits."""
    try:
        first = instant(checked)
        return (env['GITHUB_EVENT_NAME'] in AUTOMATIC_EVENTS
                and env['GITHUB_RUN_ATTEMPT'] == '1'
                and proof['event'] == env['GITHUB_EVENT_NAME']
                and proof['commit'] == env['GITHUB_SHA']
                and proof['run_id'] != env['GITHUB_RUN_ID']
                and re.fullmatch(r'[1-9][0-9]{0,19}', proof['run_id']) is not None
                and re.fullmatch(r'[0-9a-f]{64}', proof['receipt_sha256']) is not None
                and first.astimezone(EASTERN).date() == now.astimezone(EASTERN).date()
                and first.astimezone(EASTERN).hour == 3
                and first.astimezone(EASTERN).minute >= 30
                and now.astimezone(EASTERN).hour == 4
                and now.astimezone(EASTERN).minute >= 5
                and timedelta(0) < now - first <= timedelta(minutes=90))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def verified_earlier(source, checked, env):
    proof = source.get('morning_check')
    return (source.get('id') != SOURCE['id'] and source.get('status') == 'ok'
            and source.get('last_attempt') == source.get('last_success')
            and in_cycle(proof, source.get('last_success'), instant(checked), env))


def proven_roles(catalog, status, sources, now, env):
    """The caller supplies the hash-checked live catalog and its trusted status."""
    from mosque_affiliations import source_state
    from first_reads import verified
    try:
        previous = entry(status['latest_deployment'])
        today = now.astimezone(EASTERN).date().isoformat()
        checked = catalog['generated_at']
        if (status['schema'] != 1 or status['stage'] != 'public'
                or previous != entry(status['scheduled'][today]) or previous['outcome'] != 'success'
                or previous['attempt'] != '1' or not in_cycle(previous, checked, now, env)
                or not instant(previous['started_at']) <= instant(checked) <= instant(previous['completed_at']) <= now):
            return {}
    except (AttributeError, KeyError, ValueError, TypeError):
        return {}
    proof = {k: previous[k] for k in ('event', 'run_id', 'commit', 'receipt_sha256')}
    by_id = {source['id']: source for source in catalog['sources']}
    result = {}
    for source in sources:
        key = source['id']
        row = by_id.get(key)
        if not row or key == SOURCE['id']:
            continue
        stamp = checked
        if 'first_check' in row:
            if not verified(row, checked, {k: proof[k] for k in ('run_id', 'commit', 'event')}):
                continue
            stamp = row['last_success']
            if instant(stamp) < instant(previous['started_at']) or not in_cycle(proof, stamp, now, env):
                continue
        if (source_state(key, now) != 'approved'
                or row['status'] != 'ok' or 'morning_check' in row
                or row.get('last_attempt') != stamp or row.get('last_success') != stamp
                or any(row.get(k) != source.get(k) for k in ('name','url','state','tz','role','coverage_group'))):
            continue
        events = [e for e in catalog['events'] if e['source_id'] == key]
        if len(events) != row.get('event_count') or any(
                e.get('checked') != stamp or e.get('verified_at') != stamp or instant(e['expires_at']) <= now
                for e in events):
            continue
        result[key] = stamp, proof, events
    return result
