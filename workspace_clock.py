"""Authenticate the existing Workspace native clock; manual dispatch is never proof."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
from zoneinfo import ZoneInfo

AUTOMATIC_EVENTS = {'schedule', 'repository_dispatch'}


def automatic(env):
    return env.get('GITHUB_EVENT_NAME') == 'schedule' or (
        env.get('GITHUB_EVENT_NAME') == 'repository_dispatch'
        and env.get('WORKSPACE_AUTOMATIC') == 'true')


def verify(event, secret, now):
    payload = event.get('client_payload', {})
    if event.get('action') != 'freshsky-clock' or set(payload) != {'claim', 'signature'}:
        raise ValueError('Unexpected clock payload')
    raw, signature = payload['claim'], payload['signature']
    if not isinstance(secret, str) or len(secret) < 32 or not isinstance(raw, str) or len(raw) > 500:
        raise ValueError('Clock authorization missing')
    expected = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
    if not isinstance(signature, str) or not hmac.compare_digest(expected, signature):
        raise ValueError('Clock signature invalid')
    claim = json.loads(raw)
    fields = {'version', 'stage', 'date', 'issued_at', 'id'}
    if set(claim) not in (fields, fields | {'approval_floor'}) or claim['version'] != 1:
        raise ValueError('Unexpected clock claim')
    if not isinstance(claim['id'], str) or not re.fullmatch(r'[a-f0-9]{32}', claim['id']):
        raise ValueError('Clock claim identity missing')
    issued = datetime.fromisoformat(claim['issued_at'].replace('Z', '+00:00'))
    if issued.tzinfo is None or not timedelta(0) <= now - issued <= timedelta(minutes=25):
        raise ValueError('Clock claim stale or future')
    local = issued.astimezone(ZoneInfo('America/New_York'))
    if claim['date'] != local.date().isoformat() or claim['stage'] not in ('directory', 'discovery', 'publication', 'recovery'):
        raise ValueError('Clock day or stage invalid')
    if 'approval_floor' in claim:
        floor = claim['approval_floor']
        if (claim['stage'] == 'directory' or not isinstance(floor, str)
                or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z', floor)):
            raise ValueError('Invalid approval transfer time')
        earliest = (local - timedelta(days=1)).replace(hour=17, minute=0, second=0, microsecond=0)
        if not earliest.astimezone(timezone.utc) <= datetime.fromisoformat(floor[:-1] + '+00:00') <= issued:
            raise ValueError('Approval transfer outside the current cycle')
    hour, minute = {'directory': (17, 0), 'discovery': (2, 0), 'publication': (3, 30), 'recovery': (4, 5)}[claim['stage']]
    intended = local.replace(hour=hour, minute=minute, second=0, microsecond=0).astimezone(timezone.utc)
    # Missing spring-forward 02:00 becomes 03:00. Retain old midnight claims
    # during the producer/consumer cutover, without adding another owner.
    if claim['stage'] == 'discovery':
        legacy = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        if timedelta(0) <= issued - legacy <= timedelta(minutes=20):
            intended = legacy
    # Converting the nonexistent local hour through UTC resolves it to 03:00.
    if not timedelta(0) <= issued - intended <= timedelta(minutes=20):
        raise ValueError('Clock outside its target window')
    return f'{intended.minute} {intended.hour} * * *', claim['stage']


def prepare(env, now):
    if env.get('GITHUB_EVENT_NAME') != 'repository_dispatch':
        return env.get('SCHEDULE_EXPRESSION', ''), False, ''
    if env.get('SCHEDULE_OWNER') != 'workspace':
        raise ValueError('Workspace is not the active clock owner')
    if env.get('GITHUB_RUN_ATTEMPT') != '1' or env.get('GITHUB_REF') != 'refs/heads/main':
        raise ValueError('Original main clock execution required')
    with open(env['GITHUB_EVENT_PATH']) as stream:
        event = json.load(stream)
    schedule, _ = verify(event, env.get('WORKSPACE_CLOCK_SECRET'), now)
    return schedule, True, json.loads(event['client_payload']['claim']).get('approval_floor', '')
