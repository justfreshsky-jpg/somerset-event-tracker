"""Bounded retries of public research; never a source of verified event facts.

The publisher caches this file outside site/. Every retained candidate must pass
normal organizer verification again. Losing the cache only loses retry history;
the public intake is still the research source.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import discovery as d

STATE_PATH = Path(__file__).resolve().parent / '.cache/discovery-state.json'
MAX_PENDING = 24000
MAX_BYTES = 32_000_000
CANDIDATE_FIELDS = {'organizer', *d.URL_FIELDS, 'title', 'start', 'end', 'time',
                    'tz', 'kind', 'state', 'city', 'venue', 'title_quote',
                    'date_quote', 'venue_quote', 'time_quote'}
RETRY_REASONS = {'source_unavailable', 'access_blocked', 'identity_unconfirmed',
                 'evidence_missing', 'date_unconfirmed', 'venue_unconfirmed',
                 'time_unconfirmed', 'cancellation_review', 'affiliation_review'}
RESOLVED_REASONS = {'accepted', 'dedicated_adapter', 'invalid_candidate', 'expired', 'outside_horizon',
                    'verified_cancellation'}
ENTRY_FIELDS = {'candidate', 'first_seen', 'last_seen', 'last_attempt', 'attempts', 'reason'}


def candidate(item):
    """Copy only the canonical research schema, with no unbounded diagnostics."""
    if not isinstance(item, dict) or set(item) != CANDIDATE_FIELDS:
        raise ValueError('Unexpected retry fields')
    result = {}
    for key, value in item.items():
        result[key] = (d.canonical_url(value) if key in d.URL_FIELDS else
                       d.text(value, 300 if key == 'time' else 160, empty=key in
                              {'state', 'city', 'venue', 'time_quote'}))
    if d.iso_day(result['end']) < d.iso_day(result['start']):
        raise ValueError('Invalid retry date range')
    return result


def identity(item):
    value = '\n'.join((item['source_url'], item['evidence_url'], item['start'], item['title'].casefold()))
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def entry(item):
    if not isinstance(item, dict) or set(item) != ENTRY_FIELDS:
        raise ValueError('Unexpected retry state')
    first, last = d.instant(item['first_seen']), d.instant(item['last_seen'])
    attempt = d.instant(item['last_attempt']) if item['last_attempt'] else None
    if (first > last or (attempt and attempt < first)
            or type(item['attempts']) is not int or not 0 <= item['attempts'] <= 10000
            or item['reason'] not in RETRY_REASONS | {'pending'}):
        raise ValueError('Invalid retry history')
    return dict(candidate=candidate(item['candidate']), first_seen=first.isoformat(),
                last_seen=last.isoformat(), last_attempt=attempt.isoformat() if attempt else None,
                attempts=item['attempts'], reason=item['reason'])


def load(path=STATE_PATH):
    try:
        path = Path(path)
        if path.stat().st_size > MAX_BYTES:
            return []
        data = json.loads(path.read_text())
        if (not isinstance(data, dict) or set(data) - {'version', 'pending', 'calendars'}
                or data['version'] != 1 or not isinstance(data['pending'], list)
                or len(data['pending']) > MAX_PENDING):
            return []
        return [entry(item) for item in data['pending']]
    except (OSError, ValueError, TypeError, KeyError):
        # Corrupt/old caches cannot block the authoritative intake.
        return []


def merge(observations, previous, now):
    """Newest research first; retry attempts never extend seven-day retention.

    observations contains (canonical_candidate, original_cloud_run_datetime).
    Passing an old intake row again must preserve that row's original timestamp.
    """
    pending = {}
    for item in previous:
        try:
            saved = entry(item)
            seen = d.instant(saved['last_seen'])
            attempted = d.instant(saved['last_attempt']) if saved['last_attempt'] else seen
            if now - timedelta(days=7) < seen <= now and attempted <= now:
                pending[identity(saved['candidate'])] = saved
        except (ValueError, TypeError, KeyError):
            continue
    for item, observed in observations:
        try:
            clean = candidate(item)
            seen = observed if isinstance(observed, datetime) else d.instant(observed)
            if seen.tzinfo is None or not now - timedelta(days=7) < seen <= now:
                continue
            seen = seen.astimezone(timezone.utc)
            key = identity(clean)
            old = pending.get(key)
            if old and seen < d.instant(old['last_seen']):
                continue
            pending[key] = dict(candidate=clean,
                                first_seen=old['first_seen'] if old else seen.isoformat(),
                                last_seen=seen.isoformat(),
                                last_attempt=old['last_attempt'] if old else None,
                                attempts=old['attempts'] if old else 0,
                                reason=old['reason'] if old else 'pending')
        except (ValueError, TypeError, KeyError):
            continue
    if len(pending) > MAX_PENDING:
        raise ValueError('Retry state capacity exceeded; no records dropped')
    return sorted(pending.values(), key=lambda item: item['last_seen'], reverse=True)


def record(entries, reasons, now):
    if len(entries) != len(reasons) or any(reason not in RETRY_REASONS | RESOLVED_REASONS for reason in reasons):
        raise ValueError('Unexpected retry outcomes')
    return [dict(item, attempts=min(item['attempts'] + 1, 10000),
                 last_attempt=now.astimezone(timezone.utc).isoformat(), reason=reason)
            for item, reason in zip(entries, reasons) if reason in RETRY_REASONS]


def calendar_hint(source, url, seen):
    """Only public same-site calendar locations, never bodies or event claims."""
    from cloud_collect import calendar_feed, calendar_index
    from source_policy import same_organizer_url, skip_social
    from urllib.parse import urlsplit
    source, url = d.canonical_url(source), d.canonical_url(url)
    if (source == url or not same_organizer_url(source, url) or skip_social(url)
            or urlsplit(url).query not in ('', 'ical=1')
            or not (calendar_feed(url) or calendar_index(url)
                    or urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1].lower() in {
                        'community-calendar', 'community-events', 'masjid-calendar', 'calendar-of-events'})):
        raise ValueError('Unsupported calendar link')
    return source, url, d.instant(seen).isoformat()


def calendars(now, path=STATE_PATH):
    try:
        path = Path(path)
        if path.stat().st_size > MAX_BYTES:
            return []
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or data.get('version') != 1:
            return []
        hints = data.get('calendars', [])
        if not isinstance(hints, list) or len(hints) > 2000:
            return []
        return [calendar_hint(*item) for item in hints
                if isinstance(item, list) and len(item) == 3 and all(isinstance(s, str) for s in item)
                and now - timedelta(days=7) < d.instant(item[2]) <= now]
    except (OSError, ValueError, TypeError):
        return []


def save(entries, path=STATE_PATH, *, calendars=()):
    # Validation here also prevents accidentally caching an exception or raw page.
    if len(entries) > MAX_PENDING:
        raise ValueError('Retry state capacity exceeded; no records dropped')
    payload = {'version': 1, 'pending': [entry(item) for item in entries]}
    if calendars:
        payload['calendars'] = [calendar_hint(*row) for row in calendars[:2000]]
    raw = json.dumps(payload, ensure_ascii=False, indent=2) + '\n'
    if len(raw.encode()) > MAX_BYTES and payload.pop('calendars', None):
        raw = json.dumps(payload, ensure_ascii=False, indent=2) + '\n'
    if len(raw.encode()) > MAX_BYTES:
        raise ValueError('Retry state exceeded size limit')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(raw)
    temporary.replace(path)
