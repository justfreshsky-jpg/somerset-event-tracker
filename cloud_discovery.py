"""Read the native public URL batch and independently verify organizer evidence."""
import csv
import errno
import hashlib
import html
import io
import ipaddress
import json
import os
import re
import socket
import time
from collections import Counter
from contextvars import ContextVar
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache, partial
from html.parser import HTMLParser
from http.client import IncompleteRead
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from source_policy import checked_body, organizer_page_limit, robots_policy, decode_public, same_organizer_url, skip_social
from zoneinfo import ZoneInfo

import discovery as d
import official_social as social
from workspace_clock import AUTOMATIC_EVENTS
from organizer_exclusions import excluded

# Public facts only; owner remains the sole writer. No credential is needed.
FEED = 'https://docs.google.com/spreadsheets/d/e/2PACX-1vRPuAHTRwO_zvODsnltrPy4d_d953hgJLfCtvazP8xi74Qa8YhZKbBAsGEGKpCoKqm2ZEjMgiQhxJuB/pub?gid=676504906&single=true&output=csv&range=A1:B8'
APPROVAL_FEED = FEED.replace('range=A1:B8', 'range=A1:B1502')
NATIVE_BASE = 'https://raw.githubusercontent.com/justfreshsky-jpg/somerset-event-tracker/health-status/'
AGENT = 'FreshSkyEventTracker/1.0'
LIMIT = 16_000_000
UNKNOWN_TIME = 'Time unconfirmed — check organizer'
# Canonical United States entries from IANA zone.tab. Retain the venue's local rules.
US_TIMEZONES = {
    'America/New_York', 'America/Detroit', 'America/Kentucky/Louisville',
    'America/Kentucky/Monticello', 'America/Indiana/Indianapolis', 'America/Indiana/Vincennes',
    'America/Indiana/Winamac', 'America/Indiana/Marengo', 'America/Indiana/Petersburg',
    'America/Indiana/Vevay', 'America/Chicago', 'America/Indiana/Tell_City',
    'America/Indiana/Knox', 'America/Menominee', 'America/North_Dakota/Center',
    'America/North_Dakota/New_Salem', 'America/North_Dakota/Beulah', 'America/Denver',
    'America/Boise', 'America/Phoenix', 'America/Los_Angeles',
    'America/Anchorage', 'America/Juneau', 'America/Sitka',
    'America/Metlakatla', 'America/Yakutat', 'America/Nome',
    'America/Adak', 'Pacific/Honolulu',
}
FIELDS = {'organizer', 'source_url', 'identity_url', 'evidence_url', 'url', 'title',
          'start', 'end', 'time', 'tz', 'kind', 'state', 'city', 'venue',
          'title_quote', 'date_quote', 'venue_quote', 'time_quote'}
PART_FIELDS = (FIELDS - set(d.URL_FIELDS)) | {'website_host', 'identity_path', 'event_host', 'event_path'}
REPORT = {}
UNAVAILABLE_URLS = set()
RESOLVED_URLS = set()
PARTIAL_CALENDARS = {}
DEFERRED_PAGES = set()
DEFERRED_OCCURRENCES = set()
PAGE_ISSUES = {}
CONFIRMED_DETAILS = set()
_detail_deadline = ContextVar('detail_deadline', default=None)
MAX_DEFERRED_PAGES = 8000
SKIPPED_MOSQUE_SOURCES = set()
FAILED_SCAN_KEYS = set()
CANCELLED_EVENTS = []


def detail_remaining():
    deadline = _detail_deadline.get()
    if deadline is None:
        return 8
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Detail verification deadline')
    return min(8, remaining)


def detail_warning(body):
    from cloud_collect import challenge_text
    visible = plain(body)
    return challenge_text(visible) or re.search(
        r'captcha|challenge|forbidden|denied|blocked|restricted|log[ -]?in|sign[ -]?in|'
        r'security check|rate limit|too many|\b(?:401|403|429)\b', visible, re.I)


class VerifiedCancellation(ValueError):
    """An exact official event explicitly cancelled, not ambiguous status text."""


def confirmed_cancellation(body, item, *, official_post=False, events=None):
    if (item['evidence_url'] == item['source_url']
            or (not official_post and urlsplit(item['evidence_url']).hostname != urlsplit(item['source_url']).hostname)):
        return False
    if (item['time'] == UNKNOWN_TIME
            or re.search(r'\b(postponed|rescheduled)\b', plain(body), re.I)):
        return False
    if events is None:
        try:
            events = event_objects(body, reviewed_identity(item), page_url=item['evidence_url'])
        except (ValueError, TypeError):
            return False
    matches = []
    for event in events:
        try:
            target = item['url'] if registration_link(item['url']) else item['evidence_url']
            if clean_url(event.get('url', '')) != target:
                continue
            if folded(str(event.get('name', ''))) != folded(item['title']):
                return False
            dates = []
            for field in ('startDate', 'endDate'):
                value = datetime.fromisoformat(event.get(field, event['startDate']).replace('Z', '+00:00'))
                if not value.tzinfo:
                    return False
                local = value.astimezone(ZoneInfo(item['tz']))
                if value.utcoffset() and value.utcoffset() != local.utcoffset():
                    return False
                dates.append(local.date().isoformat())
            if dates != [item['start'], item['end']]:
                return False  # Conflicting dates stay pending.
            matches.append(event.get('eventStatus'))
        except (ValueError, TypeError, KeyError, AttributeError):
            return False
    if matches != ['https://schema.org/EventCancelled']:
        return False
    try:
        return structured_evidence(body, item, cancelled=True, events=events) is not None
    except (ValueError, TypeError, KeyError):
        return False


def clean_url(value):
    # Studio wraps literal links. Unwrap only Google's known URL envelope.
    for _ in range(3):
        parsed = urlsplit(value)
        if parsed.scheme == 'https' and parsed.hostname in {'google.com', 'www.google.com'} and parsed.path == '/url':
            query = parse_qs(parsed.query)
            value = (query.get('q') or query.get('url') or [''])[0]
        else:
            return d.canonical_url(value)
    raise ValueError('Too many link wrappers')


def public_host(url):
    if skip_social(url):
        raise ValueError('Website source required')
    host = urlsplit(url).hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Non-public network destination')


class OrganizerRedirect(ValueError):
    def __init__(self, target, *, permanent=False):
        self.permanent = permanent
        super().__init__('Organizer redirect requires renewed access review')
        self.target = target


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if any(req.full_url == feed or req.full_url.startswith(feed + '&cache=') for feed in (FEED, APPROVAL_FEED)) or urlsplit(req.full_url).hostname.endswith('.googleusercontent.com'):
            # Only the fixed public CSV export may follow Google's download host.
            host = urlsplit(newurl).hostname or ''
            if urlsplit(newurl).scheme != 'https' or not host.endswith('.googleusercontent.com'):
                raise ValueError('Unexpected intake redirect')
        else:
            d.validate_public_url(newurl)
            # A policy checked for the original path cannot authorize a redirect.
            # The collector supplies canonical URLs after checking each destination.
            permanent = (code in {301, 308} and hasattr(headers, 'get_all')
                         and headers.get_all('Location') == [newurl])
            raise OrganizerRedirect(newurl, permanent=permanent)
        public_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@lru_cache(maxsize=250)
def read(url, limit=None, *, verification=False):
    if limit is None:
        limit = organizer_page_limit(url)
    # A publication recheck uses a separate cache key from the initial scan.
    if url not in (FEED, APPROVAL_FEED):
        d.validate_public_url(url)
    # Published Sheets can cache a fixed CSV URL after new rows arrive.
    target = url + '&cache=' + str(int(datetime.now(timezone.utc).timestamp()) // 60) if url in (FEED, APPROVAL_FEED) else url
    from public_sources import _temporary_transport
    for attempt in range(2):
        try:
            detail_remaining()
            public_host(url)
            with build_opener(SafeRedirect()).open(Request(target, headers={'User-Agent': AGENT}), timeout=detail_remaining()) as response:
                raw = checked_body(response, limit, deadline=_detail_deadline.get())
                if len(raw) > limit:
                    raise ValueError('Public response too large')
                if urlsplit(url).path.lower().endswith('.png'):
                    from flyer_image import document
                    if response.headers.get_content_type() != 'image/png':
                        raise OSError('Unreadable announcement page')
                    return document(raw)
                if raw.startswith(b'%PDF-') or urlsplit(url).path.lower().endswith('.pdf'):
                    from flyer_pdf import document
                    if not urlsplit(url).path.lower().endswith('.pdf') or response.headers.get_content_type() != 'application/pdf':
                        raise OSError('Unreadable announcement page')
                    return document(raw)
                body = decode_public(raw, response.headers)
            # A closed connection can leave a 200 response with an unfinished
            # calendar and no Content-Length. Use the existing second attempt
            # before caching it. Never retry HTML, a challenge or a complete feed.
            if not attempt and _detail_deadline.get() is None and interrupted_calendar(url, body):
                time.sleep(1)
                continue
            return body
        except OSError as error:
            if _detail_deadline.get() is not None or attempt or not _temporary_transport(error):
                raise
            time.sleep(1)



def calendar_url(url):
    from cloud_collect import calendar_feed
    return calendar_feed(url) or urlsplit(url).path.lower().rstrip('/').endswith(('/export', '/ical'))


def interrupted_calendar(url, body):
    if not calendar_url(url):
        return False
    text = body.lstrip('\ufeff \r\n\t')
    # A complete event description can contain the verb "to challenge".
    # Ignore only that phrase inside a terminated DESCRIPTION line. Keep
    # checking every other marker, including those on the same line.
    if 'BEGIN:VEVENT' in text and 'END:VCALENDAR' not in text.upper() and 'challenge' in text.lower():
        text = re.sub(r'(?m)^DESCRIPTION:[^\r\n]*(?=\r?\n)',
                      lambda line: re.sub(r'\bto challenge(?= and \w)', 'to', line[0], flags=re.I), text)
    return (text.startswith(('BEGIN:VCALENDAR\r\n', 'BEGIN:VCALENDAR\n'))
            and 'END:VCALENDAR' not in text.upper() and '<' not in text
            and not re.search(r'denied|forbidden|blocked|security|verify|captcha|challenge|rate limit|'
                              r'too many|log.in|sign.in|unauthorized|\b(?:401|403|429)\b', text, re.I))


def checked_redirect(source, target):
    d.validate_public_url(target)
    # A robots document belongs to an origin. Content on a shared host
    # additionally belongs to the approved tenant.
    if urlsplit(source).path == '/robots.txt' and urlsplit(target).path == '/robots.txt':
        if urlsplit(source).hostname.removeprefix('www.') == urlsplit(target).hostname.removeprefix('www.'):
            return target
    if not same_organizer_url(source, target):
        raise ValueError('Unexpected organizer redirect')
    return target


def read_robots(url):
    from public_sources import guarded_get
    for _ in range(4):
        try:
            return robots_policy(guarded_get(url, read), url)
        except OrganizerRedirect as redirect:
            target = checked_redirect(url, redirect.target)
            if urlsplit(target).path != '/robots.txt':
                raise ValueError('Unreadable robots policy')
            url = target
        except HTTPError as error:
            if error.code not in {404, 410}:
                raise
            return robots_policy('')
    raise ValueError('Too many organizer redirects')


# lru_cache alone permits concurrent misses. Share one in-flight result
# per exact URL. Failed responses do not enter the successful page cache.
_flights = {}
_flight_lock = Lock()


def read_page(url):
    with _flight_lock:
        pending = _flights.get(url)
        if pending is None:
            task = _flights[url] = Future()
    if pending is not None:
        return pending.result()
    try:
        body = _cached_page(url)
        task.set_result(body)
        return body
    except BaseException as error:
        task.set_exception(error)
        raise
    finally:
        with _flight_lock:
            del _flights[url]


def read_exact_page(url):
    """Read only the exact page under its own policy. Surface any redirect."""
    from public_sources import guarded_get
    if skip_social(url):
        raise ValueError('Website source required')
    rules = read_robots('https://' + urlsplit(url).netloc + '/robots.txt')
    if not rules.can_fetch(AGENT, url):
        raise ValueError('Organizer disallows automated access')
    return guarded_get(url, read)


@lru_cache(maxsize=100)
def _cached_page(url):
    # Recheck robots for each destination, including www and trailing-slash hops.
    # The transport still rejects redirects outside this explicit checked loop.
    seen = set()
    for _ in range(4):
        if url in seen:
            raise ValueError('Organizer redirect loop')
        seen.add(url)
        try:
            return read_exact_page(url)
        except OrganizerRedirect as redirect:
            target = checked_redirect(url, redirect.target)
            # A document must be the exact flyer linked by the current
            # organizer page. A redirect chain cannot assert that link.
            if any(urlsplit(u).path.lower().endswith(('.pdf','.png')) for u in (url, target)):
                raise ValueError('Unexpected organizer redirect')
            url = target
    raise ValueError('Too many organizer redirects')


read_page.cache_clear = _cached_page.cache_clear


def read_social(url, *, verification=False):
    # Account and permalink scoped reads may never follow a redirect to a
    # different profile or to a generic login page.
    if skip_social(url) or not social.parts(url)[0]:
        raise ValueError('Unexpected social platform')
    for hop in range(2):
        origin = 'https://' + urlsplit(url).netloc
        if not read_robots(origin + '/robots.txt').can_fetch(AGENT, url):
            raise ValueError('Organizer disallows automated access')
        try:
            return read(url, verification=True) if verification else read(url)
        except OrganizerRedirect as redirect:
            target = checked_redirect(url, redirect.target)
            if (hop or urlsplit(target).query or urlsplit(target).fragment or
                    urlsplit(target).path.rstrip('/') != urlsplit(url).path.rstrip('/')):
                raise
            url = target


def plain(body):
    body = re.sub(r'<(script|style)\b[^>]*>[\s\S]*?</\1>', ' ', body, flags=re.I)
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', body)).split())


def folded(value):
    return ' '.join(re.findall(r'\w+', value.casefold()))


def reviewed_identity(item, now=None):
    """A known official host owns its name, not the research model's wording."""
    from mosque_affiliations import REGISTRY, organizer_profile, approved, matches_organizer_urls
    profile = organizer_profile(dict(item, source_id=d.SOURCE['id']), now)
    host = urlsplit(item['source_url']).hostname.removeprefix('www.')
    return profile or next((m for m in REGISTRY['mosques'] if m['official_host'] == host and approved(m, now) and matches_organizer_urls(m, item)), None)


def contains_date(quote, value):
    day = d.iso_day(value)
    quote = re.sub(r'(?<=\d)(st|nd|rd|th)\b', '', quote, flags=re.I)
    formats = ('%Y-%m-%d', '%B %d, %Y', '%b %d, %Y', '%B %d %Y', '%b %d %Y', '%m/%d/%Y', '%d %B %Y')
    normalized = folded(quote)
    return any(re.search(r'(?<!\w)' + re.escape(folded(day.strftime(fmt)).replace(' 0', ' ')) + r'(?!\w)',
                         normalized.replace(' 0', ' ')) for fmt in formats)


def run_time(value):
    try:
        return d.instant(value)
    except ValueError:
        match = re.fullmatch(r'(.+) (EST|EDT)', value)
        if not match:
            raise ValueError('Unknown Workspace timestamp')
        fmt = '%B %d, %Y at %I:%M %p' if ':' in match[1] else '%B %d, %Y at %I %p'
        result = datetime.strptime(match[1], fmt).replace(tzinfo=ZoneInfo('America/New_York'))
        if result.tzname() != match[2]:
            raise ValueError('Mismatched Workspace timezone')
        return result.astimezone(timezone.utc)


def intake(body, now):
    csv.field_size_limit(LIMIT)
    reader = csv.DictReader(io.StringIO(body))
    if reader.fieldnames != ['run_started_at', 'public_event_batch_json']:
        raise ValueError('Unexpected public intake columns')
    runs, gaps = [], Counter()
    for row in reader:
        started = run_time(row['run_started_at'])
        if started > now:
            raise ValueError('Future cloud run')
        if now - started >= timedelta(days=7):
            continue
        payload = row['public_event_batch_json'].strip()
        if payload.startswith('```json') and payload.endswith('```'):
            payload = payload[7:-3].strip()
        data = json.loads(payload)
        structured = data.get('version') == 2
        if structured:
            if set(data) != {'version', 'events', 'gaps', 'candidates'} or data['events'] != [] or not isinstance(data['candidates'], list) or len(data['candidates']) > 24000:
                raise ValueError('Unexpected structured discovery batch')
            data = {'events': data['candidates'], 'gaps': data['gaps']}
        if (set(data) != {'events', 'gaps'} or not isinstance(data['events'], list) or len(data['events']) > (24000 if structured else 20)
                or not isinstance(data['gaps'], list) or len(data['gaps']) > (8000 if structured else 40)):
            raise ValueError('Unexpected discovery batch')
        runs.append((started, data['events']))
        # Raw AI prose is not published or stored as an organizer fact.
        for gap in data['gaps']:
            if isinstance(gap, str):
                gaps['affiliation_review' if re.search(r'affiliation|sunni|denomination', gap, re.I)
                     else 'access_blocked' if re.search(r'blocked|login|sign.in|robots', gap, re.I)
                     else 'image_evidence' if re.search(r'image|flyer|poster', gap, re.I)
                     else 'research_gap'] += 1
    if not runs or now - max(t for t, _ in runs) > timedelta(hours=36):
        raise ValueError('Cloud discovery is overdue')
    # Recheck the latest observation for each identity. Old batches never refresh themselves.
    unique = {}
    for started, events in sorted(runs, key=lambda run: run[0], reverse=True):
        for event in events:
            if not isinstance(event, dict):
                raise ValueError('Unexpected discovery candidate')
            key = (event.get('evidence_url') or event.get('url') or (str(event.get('event_host')) + str(event.get('event_path'))),
                   event.get('start'), event.get('title'))
            unique.setdefault(key, (event, started))
    return list(unique.values()), max(t for t, _ in runs), dict(gaps)


def recover_size_limits(batch, coverage, now):
    """Recheck current approved seeds, never an untrusted redirect target."""
    from cloud_collect import recover_collection, scan, seeds
    previous = dict(batch=batch, coverage=coverage)
    keys = {gap.partition(':')[2] for gap in batch.get('gaps', [])
            if isinstance(gap, str) and re.fullmatch(r'size_limit:[a-f0-9]{16}', gap)}
    # These sites have working first-party calendars. Revisit only the
    # original seed and require the ordinary collector checks to pass.
    for url in ('https://bothellmosque.org/', 'https://iagd.net/'):
        key = hashlib.sha256(url.encode()).hexdigest()[:16]
        if 'redirect_rejected:' + key in batch['gaps']:
            keys.add(key)
    if not keys or batch.get('version') != 2:
        return previous
    # Require an exact failed self-link and current approval. Never follow a
    # URL nominated by the batch alone or retry an access or policy skip.
    leads = {item['url'] for item in batch['candidates'] if item['url'] == item['source_url']}
    retry = [url for url in seeds(now) if url in leads and
             hashlib.sha256(url.encode()).hexdigest()[:16] in keys]
    if not retry:
        return previous
    return recover_collection(previous, retry[:8], scan_fn=scan, budget=35)


def block_failed_expansion(batch, prior_limits=()):
    # Hard failures stay partial. Their placeholder URLs are never fallback
    # event evidence and do not earn protected-outage credit.
    keys = set()
    for gap in batch['gaps']:
        if isinstance(gap, str):
            reason, _, key = gap.partition(':')
            if key in prior_limits or reason in ('size_limit', 'redirect_rejected') or reason.startswith('size_limit_alt_'):
                keys.add(key)
    if keys:
        SKIPPED_MOSQUE_SOURCES.update(
            row['source_url'] for row in batch['candidates']
            if hashlib.sha256(row['source_url'].encode()).hexdigest()[:16] in keys)


def source_counts(batch, coverage):
    """The paired receipt alone cannot distinguish overdue identities from failed sites."""
    total, passed = coverage['required'], coverage['successful']
    failed = len(batch['gaps'])
    expected = total // 2 if total % 2 == 0 else None
    successful = (expected - failed if expected is not None and failed <= expected
                  and total - passed == failed else None)
    return dict(expected=expected, successful=successful, failed=failed)


def native_intake(now, fetch=read, env=None):
    """Automatic publishers ignore manual batches; manual reads bind to this exact run."""
    from health_status import entry, instant, REPOSITORY
    env = os.environ if env is None else env
    manual = env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
    if fetch is read and env.get('GITHUB_TOKEN'):
        # Read one immutable status revision through the existing repository-only
        # authorization, avoiding mixed or cached CDN receipts after recovery.
        from health_status import api_client, content_bytes
        api = api_client(env['GITHUB_TOKEN'])
        revision = api('GET', '/git/ref/heads/health-status')['object']['sha']
        if not re.fullmatch(r'[0-9a-f]{40}', revision):
            raise ValueError('Invalid discovery status revision')
        def fetch(url, limit=LIMIT):
            name = urlsplit(url).path.rsplit('/', 1)[-1]
            if not url.startswith(NATIVE_BASE) or name not in {'discovery.json', 'discovery-batch.json', 'discovery-manual-batch.json'}:
                raise ValueError('Unexpected discovery status file')
            return content_bytes(api, api('GET', '/contents/' + name + '?ref=' + revision), limit).decode('utf-8')
    suffix = ''
    if manual:
        run_id = env.get('GITHUB_RUN_ID')
        if not isinstance(run_id, str) or not re.fullmatch(r'[1-9][0-9]{0,19}', run_id):
            raise ValueError('Invalid manual workflow run ID')
        # The manual publisher reads immediately after collection; branch URLs
        # may otherwise serve a cached receipt from an earlier run.
        suffix = '?run=' + run_id
    status = json.loads(fetch(NATIVE_BASE + 'discovery.json' + suffix))
    day = now.astimezone(ZoneInfo('America/New_York')).date().isoformat()
    if status.get('schema') != 1 or status.get('stage') != 'discovery':
        raise ValueError('Unexpected discovery status')
    scheduled = status.get('scheduled', {})
    # A source-code release may rebuild from today's successful recovery. A
    # scheduled publisher still requires its own automatic collection receipt.
    recovered_release = (env.get('GITHUB_EVENT_NAME') == 'push' and day not in scheduled
                         and env.get('GITHUB_REPOSITORY') == REPOSITORY
                         and env.get('GITHUB_REF') == 'refs/heads/main' and env.get('GITHUB_TOKEN'))
    manual_batch = manual or recovered_release
    current = entry(status.get('latest_manual', {}) if manual_batch else scheduled.get(day, {}))
    if recovered_release:
        from health_status import api_client
        run = api_client(env['GITHUB_TOKEN'])('GET', '/actions/runs/' + current['run_id'])
        if (str(run['id']) != current['run_id'] or run['run_attempt'] != 1
                or run['event'] != 'workflow_dispatch' or run['head_branch'] != 'main'
                or run['head_sha'] != current['commit'] or run['repository']['full_name'] != REPOSITORY
                or run['path'] != '.github/workflows/pages.yml' or run['status'] != 'completed'
                or run['conclusion'] != 'success' or instant(run['run_started_at']) != instant(current['started_at'])):
            raise ValueError('Verified recovery run required for this release')
    if manual and (env.get('GITHUB_REPOSITORY') != REPOSITORY or env.get('GITHUB_REF') != 'refs/heads/main'
                   or current['run_id'] != env.get('GITHUB_RUN_ID')
                   or current['attempt'] != env.get('GITHUB_RUN_ATTEMPT')
                   or current['commit'] != env.get('GITHUB_SHA')):
        raise ValueError('Manual discovery does not match this main workflow run')
    if (current['event'] not in ({'workflow_dispatch'} if manual_batch else AUTOMATIC_EVENTS) or current['attempt'] != '1' or current['outcome'] != 'success'
            or not instant(current['started_at']) <= instant(current['completed_at']) <= now
            or instant(current['started_at']).astimezone(ZoneInfo('America/New_York')).date().isoformat() != day):
        raise ValueError('Current original discovery missing')
    batch_url = NATIVE_BASE + ('discovery-manual-batch.json' if manual_batch else 'discovery-batch.json') + suffix
    raw = fetch(batch_url, LIMIT) if fetch is read else fetch(batch_url)
    if hashlib.sha256(raw.encode('utf-8')).hexdigest() != current['receipt_sha256']:
        raise ValueError('Discovery batch mismatch')
    batch = json.loads(raw)
    coverage = current['coverage']
    limits = set()
    if not manual_batch:
        limits = {g.partition(':')[2] for g in batch['gaps']
                  if isinstance(g, str) and g.startswith(('size_limit:', 'redirect_rejected:'))}
        result = recover_size_limits(batch, coverage, now)
        if result['batch'] is not batch:
            REPORT['native_receipt_coverage'] = coverage
            batch, coverage = result['batch'], result['coverage']
            raw = json.dumps(batch, separators=(',', ':'))
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['run_started_at', 'public_event_batch_json'])
    writer.writerow([current['started_at'], raw])
    observations, started, gaps = intake(output.getvalue(), now)
    from cloud_collect import skipped_sources
    skipped = skipped_sources(batch)
    if batch.get('version') == 2:
        block_failed_expansion(batch, limits)
    FAILED_SCAN_KEYS.update(gap.partition(':')[2] for gap in batch['gaps'] if isinstance(gap, str))
    SKIPPED_MOSQUE_SOURCES.update(skipped)
    REPORT['native_coverage'] = coverage
    REPORT['source_scans'] = source_counts(batch, coverage)
    REPORT['native_mosque_skips'] = len(skipped)
    # Keep failed seed checks separate from independent occurrence evidence.
    from cloud_collect import GAP_CODES, SKIP_CODES
    failures = Counter()
    for gap in batch['gaps']:
        reason = gap.partition(':')[0] if isinstance(gap, str) else ''
        if reason not in SKIP_CODES:
            failures[reason if reason in GAP_CODES else 'other'] += 1
    if failures:
        REPORT['unresolved_scans'] = dict(sorted(failures.items()))
    return observations, started, gaps


def batches(body, now):
    observations, last, _ = intake(body, now)
    return [item for item, _ in observations], last


# These are visitor links only. Neither a platform listing nor a social
# account independently identifies a congregation or approves an event.
REGISTRATION_PATHS = {
    'eventbrite.com': r'/e/(?:[a-zA-Z0-9_-]+-)?[0-9]{5,24}',
    'ticketleap.com': r'/tickets/[\w-]+/[\w-]+',
    'tickettailor.com': r'/events/[\w-]+/[0-9]+',
    'launchgood.com': r'/v4/campaign/[\w-]+',
    'zeffy.com': r'/en(?:-US)?/ticketing/[\w-]+',
    'events.humanitix.com': r'/[\w-]+',
    'givebutter.com': r'/events/[\w-]+',
    'eventnoire.com': r'/e/[\w-]+',
    'ummahx.org': r'/events?/[\w-]+',
    'ummahapp.io': r'/events?/[\w-]+',
}


def registration_link(link):
    parts = urlsplit(link)
    pattern = REGISTRATION_PATHS.get(parts.netloc.removeprefix('www.'))
    return bool(pattern and parts.scheme == 'https' and not parts.query and not parts.fragment
                and re.fullmatch(pattern, parts.path, re.ASCII))


def named_organizer(event, profile):
    author = event.get('organizer')
    if isinstance(author, dict):
        author = author.get('name')
    return bool(profile and isinstance(author, str) and folded(author)
                and folded(author) == folded(profile['name']))


class FayettevilleClocks(HTMLParser):
    """Read independent local clocks keyed by occurrence, never by title."""
    def __init__(self, body):
        super().__init__()
        self.day = self.clock = None
        self.clocks = {}
        self.feed(body)
        self.close()

    @staticmethod
    def occurrence(link):
        url = d.canonical_url(urljoin('https://' + d.FAYETTEVILLE_HOST + '/', link))
        if not d.fayetteville_event(url):
            raise ValueError('Not a Fayetteville occurrence')
        return url.replace('https://www.', 'https://', 1)

    def handle_endtag(self, tag):
        if tag == 'td':
            self.day = None
        if tag in ('article', 'td'):
            self.clock = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'td':
            self.day = (attrs.get('id') or '').removeprefix('calendar-')
            self.clock = None
        if tag == 'article':
            self.clock = re.search(r'\bmc-start-(\d\d)-(\d\d)\b', attrs.get('class') or '')
        if tag != 'a':
            return
        href = attrs.get('href') or ''
        try:
            if href.startswith('https://www.google.com/calendar/render?'):
                params = parse_qs(urlsplit(href).query)
                site, = (x for x in params['sprop'] if x.startswith('website:'))
                dates, = params['dates']
                start, end = dates.split('/')
                if 'ctz' in params:
                    return
                url = self.occurrence(site[8:])
                times = tuple(datetime.strptime(t, '%Y%m%dT%H%M%S') for t in (start, end))
            elif self.day and self.clock:
                url = self.occurrence(href)
                times = (datetime.fromisoformat(self.day + 'T' + ':'.join(self.clock.groups())), None)
            else:
                return
            self.clocks.setdefault(url, set()).add(times)
        except (ValueError, KeyError):
            return

    def corrected(self, event):
        """Distinguish a mislabeled local clock from a real UTC timestamp."""
        zone = ZoneInfo('America/New_York')
        try:
            clocks = self.clocks[self.occurrence(event['url'])]
            start, end = (event_date(event[key]) for key in ('startDate', 'endDate'))
            if not start.tzinfo or not end.tzinfo or end < start:
                return None
            local = [v.astimezone(zone).replace(tzinfo=None) for v in (start, end)]
            wall = [v.replace(tzinfo=None) for v in (start, end)]
            if all(a == local[0] and b in (None, local[1]) for a, b in clocks):
                return event
            if start.utcoffset() != timedelta(0) or end.utcoffset() != timedelta(0):
                return None
            if not all(a == wall[0] and b in (None, wall[1]) for a, b in clocks):
                return None
            first, last = (v.replace(tzinfo=zone) for v in wall)
            # Reject both ambiguous and nonexistent wall clocks at DST changes.
            if last < first or any(v.utcoffset() != v.replace(fold=1).utcoffset() for v in (first, last)):
                return None
            return dict(event, startDate=first.isoformat(), endDate=last.isoformat())
        except (ValueError, TypeError, KeyError, OverflowError):
            return None


def icpc_clock(body, event):
    """ICPC's MEC JSON-LD can apply the local offset twice. Require the
    visible occurrence and its own Add to Calendar link to agree instead."""
    from event_formats import visible_markup
    try:
        visible = visible_markup(body)
        if any(visible.count('mec-single-event-' + field) != 1 for field in ('date', 'time')):
            return None
        block = visible.split('mec-single-event-date', 1)[1].split('>', 1)[1][:2500]
        (day, first, last), = re.findall(
            r'\bDate (\w+ \d{1,2} \d{4}) Time (\d{1,2}:\d\d [ap]m) [-–] (\d{1,2}:\d\d [ap]m)\b',
            plain(block), re.I)
        zone = ZoneInfo('America/New_York')
        start, end = (datetime.strptime(day+' '+shown, '%b %d %Y %I:%M %p').replace(tzinfo=zone)
                      for shown in (first, last))
        if end <= start:
            return None
        for key, local in [('startDate', start), ('endDate', end)]:
            if local.utcoffset() != local.replace(fold=1).utcoffset():
                return None
            raw = event_date(event[key])
            # Accept a corrected source or the specific double conversion.
            if not raw.tzinfo:
                return None
            if raw != local and (raw.utcoffset() != local.utcoffset()
                                 or raw.astimezone(timezone.utc).replace(tzinfo=None) != local.replace(tzinfo=None)):
                return None
        # Cancelled pages may remove the calendar button. They still need
        # an exact occurrence match in confirmed_cancellation and cannot publish.
        if event.get('eventStatus') != 'https://schema.org/EventCancelled':
            query, = re.findall(r"""\bhref=["']https://calendar\.google\.com/calendar/render\?([^"']+)["']""", visible)
            params = parse_qs(html.unescape(query), max_num_fields=24)
            title, = params['text']
            stamps = '/'.join(t.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ') for t in (start, end))
            if (params.get('action') != ['TEMPLATE'] or html.unescape(title) != event['name']
                    or params['location'] != [event['location']['address']] or params['dates'] != [stamps]):
                return None
        return dict(event, startDate=start.isoformat(), endDate=end.isoformat())
    except (KeyError, TypeError, IndexError, OverflowError, ValueError):
        return None


def icpc_detail(url):
    return bool(isinstance(url, str) and re.fullmatch(r'https://(?:www\.)?icpcnj\.org/events/[^/?#]+/?(?:[?#].*)?', url))


def iscc_detail(row):
    return (urlsplit(row['source_url']).hostname in ('isccpa.org', 'www.isccpa.org')
            and row['tz'] == 'America/New_York' and row['state'] == 'PA'
            and re.fullmatch(r'https://(?:www\.)?isccpa\.org/event/[a-z0-9-]+/?', row['url']))


def iscc_time(row, body, *, source_events=None):
    """ISCC's export and JSON can both mark Pennsylvania wall time UTC.
    Match the exact occurrence to the visible detail before using either interpretation."""
    from event_formats import restricted, visible_markup
    visible = plain(visible_markup(body))
    if restricted(visible):
        raise ValueError('Restricted announcement')
    events = event_objects(body)
    if len(events) != 1 or clean_url(events[0].get('url') or '') != row['url']:
        raise ValueError('Conflicting structured event evidence')
    detail = dict(row, evidence_url=row['url'], venue_quote=row['venue'])
    if structured_evidence(body, detail, events=events) is None:
        raise ValueError('Conflicting structured event evidence')
    pattern = (r'Details Date: ([A-Za-z]+ \d{1,2}(?:, \d{4})?) Time: '
               r'(\d{1,2}:\d\d [ap]m) [-–] (\d{1,2}:\d\d [ap]m)\b')
    (day, first, last), = re.findall(pattern, visible, re.I)
    zone = ZoneInfo(row['tz'])
    date = d.iso_day(row['start'])
    if (row['start'] != row['end'] or day not in (f'{date:%B} {date.day}', f'{date:%B} {date.day}, {date.year}')
            or f'{day} @ {first} - {last}'.casefold() not in visible.casefold()):
        raise ValueError('Conflicting structured event evidence')
    start, end = (datetime.strptime(row['start']+' '+t, '%Y-%m-%d %I:%M %p').replace(tzinfo=zone)
                  for t in (first, last))
    if end <= start or any(t.utcoffset() != t.replace(fold=1).utcoffset() for t in (start, end)):
        raise ValueError('Time not supported')
    raw = tuple(event_date(events[0].get(key)) for key in ('startDate', 'endDate'))
    if raw != (start, end) and raw != (start.replace(tzinfo=timezone.utc), end.replace(tzinfo=timezone.utc)):
        raise ValueError('Time not supported')
    if source_events is not None:
        # A changed end time in either input could indicate a reschedule.
        original, = [ev for ev in source_events if folded(str(ev.get('name', ''))) == folded(row['title'])
                     and clean_url(urljoin(row['evidence_url'], ev.get('url') or '')) == row['url']]
        if tuple(event_date(original.get(k)) for k in ('startDate', 'endDate')) != raw:
            raise ValueError('Conflicting structured event evidence')
    return clock_range(start, end)


def clock_range(start, end):
    return ' – '.join(value.strftime('%I:%M %p').lstrip('0') for value in (start, end))


def event_objects(body, profile=None, *, page_url=None):
    from event_formats import events, independent_cards, normalize_location, text_events
    if profile and profile.get('_chapter'):
        from public_programs import program_events
        result = program_events(body,profile)
        if not result:
            return []
    else:
        result = events(body, page_url=page_url)
    if result:
        if not (profile and profile.get('_chapter')):
            result.extend(independent_cards(body, profile, result))
    else:
        result = text_events(body, profile)
    # The same checks apply at collection and fresh verification. A mirrored
    # social announcement stays attributed to the approved website.
    from event_formats import restricted
    from organizer_exclusions import excluded
    host = ((profile or {}).get('official_host') or '').removeprefix('www.')
    clocks = (FayettevilleClocks(body) if host == d.FAYETTEVILLE_HOST
              and profile.get('tz') == 'America/New_York' else None)
    accepted = []
    for event in result:
        if excluded(event) or restricted(plain(str(event.get('name','')) + ' ' + str(event.get('description','')))):
            continue
        offer = event.get('offers')
        if not event.get('url') and isinstance(offer, dict) and named_organizer(event, profile):
            try:
                ticket = clean_url(offer.get('url'))
                if registration_link(ticket):
                    event = {**event, 'url': ticket}
            except (ValueError, TypeError, AttributeError):
                pass
        link = event.get('url')
        if host == 'icpcnj.org':
            try:
                target = clean_url(urljoin(page_url or 'https://icpcnj.org/', link or ''))
            except (ValueError, TypeError, AttributeError):
                continue
            if icpc_detail(target) or icpc_detail(page_url):
                if len(result) != 1 or profile.get('tz') != 'America/New_York':
                    continue
                event = icpc_clock(body, event)
                if event is None:
                    continue
                # Cancellation requires an explicit occurrence link. Resolve
                # relative links without inventing one for a missing URL.
                if isinstance(link, str) and link.strip():
                    event['url'] = link = target
        if clocks and isinstance(link, str):
            try:
                link = urljoin('https://' + d.FAYETTEVILLE_HOST + '/', link)
            except ValueError:
                continue
        if isinstance(link, str) and link.startswith('https://'):
            try:
                target = clean_url(link)
            except ValueError:
                continue
            if clocks and d.fayetteville_event(target):
                event = clocks.corrected(event)
                if event is None:
                    continue
            if registration_link(target) or skip_social(target):
                if not named_organizer(event, profile):
                    continue
                if skip_social(target):
                    if not re.fullmatch(r'https://(?:www\.)?(?:instagram\.com/(?:p|reel)/[\w-]+|'
                                        r'facebook\.com/[\w.]+/posts/[\w-]+)', target, re.ASCII):
                        continue
                    event = {**event, 'url': None}
        event = normalize_location(event, profile) if profile else event
        # This calendar emits VirtualLocation even for mc_no-location.
        place = event.get('location')
        # Keep explicit withdrawals available for the exact cancellation check.
        if (isinstance(place, dict) and place.get('@type') == 'VirtualLocation'
                and event.get('eventStatus') != 'https://schema.org/EventCancelled'):
            mode = str(event.get('eventAttendanceMode','')).rsplit('/',1)[-1]
            if (clocks or place.get('address') or place.get('geo')
                    or mode in ('OfflineEventAttendanceMode','MixedEventAttendanceMode')
                    or re.search(r'\b(?:in[- ]person only|no online (?:option|attendance)|not (?:online|virtual))\b',
                                 plain(str(event.get('description',''))), re.I)):
                continue
        accepted.append(event)
    result = accepted
    return [{**e, 'eventStatus': e.get('eventStatus', 'https://schema.org/EventScheduled')} for e in result]


def event_date(value):
    # ISO 8601 permits both -0400 and -04:00; support both Python runtimes.
    if not isinstance(value, str): raise ValueError('Event date must be text')
    value = re.sub(r'([+-]\d{2})(\d{2})$', r'\1:\2', value.replace('Z', '+00:00'))
    return datetime.fromisoformat(value)


class IncompleteCalendar(ValueError):
    def __init__(self, text, count):
        super().__init__('Incomplete calendar export')
        if not text.startswith('BEGIN:VCALENDAR'):
            self.reason = 'calendar_non_ical'
            # A full public HTML calendar can be served instead of its export.
            # Never treat it as an empty feed or re-read a challenge.
            from cloud_collect import readable_page
            if (re.search(r'</html>\s*$', text, re.I) and readable_page(text)
                    and re.search(r'''<(?:link|a)\b[^>]*\stype=["']text/calendar["']''', text, re.I)
                    and not detail_warning(text)
                    and not re.search(r'BEGIN:VCALENDAR|cancel(?:led|ed)|postponed|rescheduled', plain(text), re.I)):
                self.reason = 'calendar_html'
        elif 'END:VCALENDAR' not in text.upper():
            self.reason = 'calendar_cutoff'
        elif count is None:
            self.reason = 'calendar_malformed'
        else:
            self.reason = 'calendar_unsupported'


def readable_document(body, url):
    """A challenge on the identity page is not evidence of an affiliation change."""
    from cloud_collect import calendar_size
    from event_formats import calendar_events
    if (not body.strip() or re.search(
            r'<title[^>]*>\s*(?:access denied|just a moment|attention required|security check|403 forbidden|bad gateway|service unavailable)\b',
            body, re.I) or re.search(r'\b(?:verify you are human|checking your browser|complete the security check)\b',
                                    plain(body), re.I)):
        raise OSError('Unreadable announcement page')
    text = body.lstrip('\ufeff \r\n\t').rstrip()
    if calendar_url(url) or text.startswith('BEGIN:VCALENDAR'):
        # Some proxies return an HTTP 200 error document. Only an explicit
        # gateway status is an outage. Other malformed exports stay partial.
        if not text.startswith('BEGIN:VCALENDAR'):
            title = re.search(r'<title[^>]*>\s*([^<]+?)\s*</title>', text, re.I)
            if re.fullmatch(r'502 bad gateway|503 service unavailable|504 gateway time[ -]?out',
                            title[1] if title else text, re.I):
                raise OSError('Unreadable announcement page')
        count = calendar_size(text)
        # A complete cancellation notice intentionally produces no new
        # occurrences. An incomplete document cannot withdraw prior listings.
        cancellation = re.search(r'(?im)^METHOD:CANCEL\s*$', text)
        if count is None or (count and not cancellation and not calendar_events(text)):
            raise IncompleteCalendar(text, count)
    return body


def structured_candidates(item, fetch=read_page, now=None, social_scan=None):
    """Extract explicit official JSON-LD, microdata or calendar occurrences."""
    if not isinstance(item, dict) or set(item) != {'source_url', 'url'}:
        raise ValueError('Unexpected structured candidate')
    source, url = clean_url(item['source_url']), clean_url(item['url'])
    if skip_social(source) or skip_social(url) or not same_organizer_url(source, url):
        raise ValueError('Unexpected organizer redirect')
    if urlsplit(source).hostname.removeprefix('www.') in social.HOSTS:
        profile = reviewed_identity(item, now)
        if profile and social.granted_account(profile) == source == url:
            return []  # A granted account is read by DailyPosts, never as a website.
        raise ValueError('Official account approval required')
    profile = reviewed_identity({'source_url': source, 'source_id': d.SOURCE['id']}, now)
    if not profile:
        raise ValueError('Official organizer website required')
    body = readable_document(fetch(url), url)
    if social_scan is not None and profile['id'] in social_scan.mosque_ids:
        social_scan.observe(source, url, body, profile)
    return event_records(source, source, url, body, profile)


def event_records(source, identity, url, body, profile):
    from public_sources import SOURCES
    timezone_name = profile.get('tz') or next((s['tz'] for s in SOURCES if s['id'] in profile['source_ids']), None)
    if not timezone_name:
        raise ValueError('Structured event timezone missing')
    records = []
    for event in event_objects(body, profile, page_url=url):
        try:
            if not isinstance(event.get('name'), str) or not isinstance(event.get('url') or url, str):
                continue
            detail = clean_url(urljoin(url, event.get('url') or url))
            if not same_organizer_url(url, detail) and not (
                    same_organizer_url(source, url) and registration_link(detail)
                    and named_organizer(event, profile)):
                continue
            title = plain(str(event.get('name', '')))
            start = event_date(event['startDate']); end = event_date(event.get('endDate') or event['startDate'])
            if not start.tzinfo or not end.tzinfo:
                if len(event['startDate']) != 10 or len(event.get('endDate') or event['startDate']) != 10: continue
                timing = UNKNOWN_TIME
            else:
                start, end = start.astimezone(ZoneInfo(timezone_name)), end.astimezone(ZoneInfo(timezone_name))
                timing = start.strftime('%I:%M %p').lstrip('0')
                if icpc_detail(detail) and same_organizer_url(source, detail):
                    timing = clock_range(start, end)
            place = event.get('location', {})
            if not isinstance(place, dict): continue
            address = place.get('address', {}); online = place.get('@type') == 'VirtualLocation'
            if not online and not isinstance(address, dict): continue
            venue = 'Online' if online else str(address.get('streetAddress') or place.get('name') or '')
            records.append(dict(source_url=source, identity_url=identity, evidence_url=url, url=detail,
                organizer=profile['name'], title=title, start=start.date().isoformat(), end=end.date().isoformat(),
                time=timing, tz=timezone_name,
                kind='online' if online else 'national' if profile['id'] in {'isna','icna','icna-national','icna-georgia'} else 'local',
                city='' if online else str(address.get('addressLocality', '')), state='' if online else str(address.get('addressRegion', '')),
                venue=venue, title_quote=title, date_quote=start.date().isoformat(), venue_quote=venue, time_quote=''))
        except (ValueError, TypeError, KeyError): continue
    return records


def normalize_candidate(item):
    if isinstance(item, dict) and set(item) == PART_FIELDS:
        item = dict(item)
        host, event_host = item.pop('website_host'), item.pop('event_host')
        identity_path, event_path = item.pop('identity_path'), item.pop('event_path')
        def hostname(value):
            if isinstance(value, str) and value.startswith('https://'):
                parsed = urlsplit(clean_url(value))
                if parsed.path != '/' or parsed.query:
                    raise ValueError('Expected a hostname, not a page')
                return parsed.hostname
            return value
        host, event_host = hostname(host), hostname(event_host)
        if not all(isinstance(h, str) and re.fullmatch(r'[a-z0-9.-]+', h) for h in (host, event_host)):
            raise ValueError('Invalid organizer hostname')
        if not all(isinstance(p, str) and p.startswith('/') and not p.startswith('//') for p in (identity_path, event_path)):
            raise ValueError('Invalid announcement path')
        item.update(source_url='https://' + host + '/', identity_url='https://' + host + identity_path,
                    evidence_url='https://' + event_host + event_path, url='https://' + event_host + event_path)
    if not isinstance(item, dict) or set(item) != FIELDS:
        raise ValueError('Unexpected research fields')
    item = dict(item)
    for key in d.URL_FIELDS:
        item[key] = clean_url(item[key])
    for key in FIELDS - set(d.URL_FIELDS):
        d.text(item[key], 300 if key == 'time' else 160, empty=key in {'city', 'state', 'venue', 'time_quote'})
    if d.iso_day(item['end']) < d.iso_day(item['start']):
        raise ValueError('Invalid event date range')
    if item['url'] != item['evidence_url'] and not (
            same_organizer_url(item['source_url'], item['evidence_url'])
            and (same_organizer_url(item['source_url'], item['url']) or registration_link(item['url']))):
        raise ValueError('Event link must be its evidence')
    return item


def structured_evidence(body, item, cancelled=False, *, events=None):
    """Read the matching Event object, never unrelated JSON or another card."""
    if events is None:
        events = event_objects(body, reviewed_identity(item), page_url=item['evidence_url'])
    matches, conflict, ambiguous_status = [], False, False
    for event in events:
        try:
            event_url = clean_url(urljoin(item['evidence_url'], event['url'])) if event.get('url') else None
        except (TypeError, ValueError, AttributeError):
            if folded(str(event.get('name', ''))) == folded(item['title']):
                raise ValueError('Conflicting structured event evidence')
            continue
        if registration_link(item['url']) and not named_organizer(event, {'name': item['organizer']}):
            continue
        if item['url'] != item['evidence_url'] and event_url != item['url']:
            continue
        if event_url and event_url not in (item['evidence_url'], item['url']):
            continue
        if folded(str(event.get('name', ''))) != folded(item['title']):
            conflict = conflict or event_url in (item['evidence_url'], item['url'])
            continue
        # A shared calendar may cancel only one date of a recurring program.
        # Validate status on the unambiguous dated match below.
        dates = []
        for key in ('startDate', 'endDate'):
            value = event.get(key) or event.get('startDate', '')
            try:
                parsed = event_date(value)
                if parsed.tzinfo:
                    offset = parsed.utcoffset()
                    parsed = parsed.astimezone(ZoneInfo(item['tz']))
                    if offset and offset != parsed.utcoffset():
                        raise ValueError('Structured event timezone conflicts')
                elif 'T' in value:
                    raise ValueError('Structured event timezone missing')
                dates.append(parsed)
            except (ValueError, TypeError, AttributeError):
                break
        if len(dates) != 2 or [value.date().isoformat() for value in dates] != [item['start'], item['end']]:
            conflict = True
            if str(event.get('eventStatus', '')).rsplit('/', 1)[-1] in ('EventCancelled', 'EventPostponed', 'EventRescheduled'):
                ambiguous_status = True
            continue
        matches.append((event, dates))
    if not matches:
        if ambiguous_status:
            raise ValueError('Possible cancellation or reschedule needs review')
        if conflict:
            raise ValueError('Conflicting structured event evidence')
        return None
    if len(matches) != 1:
        raise ValueError('Conflicting structured event evidence')
    event, dates = matches[0]
    if str(event.get('eventStatus', '')).rsplit('/', 1)[-1] != ('EventCancelled' if cancelled else 'EventScheduled'):
        raise ValueError('Possible cancellation or reschedule needs review')
    description = plain(str(event.get('description', '')))
    status_text = plain(str(event['name']))
    if len(events) == 1:
        status_text += ' ' + plain(body)
    conflicts = r'\b(postponed|rescheduled)\b' if cancelled else r'\b(cancelled|canceled|postponed|rescheduled)\b'
    if re.search(conflicts, description + ' ' + status_text, re.I):
        raise ValueError('Possible cancellation or reschedule needs review')
    place = event.get('location', {})
    if not isinstance(place, dict):
        raise ValueError('Venue, town or state not supported')
    if item['kind'] == 'online':
        if place.get('@type') != 'VirtualLocation':
            raise ValueError('Online venue not supported')
    else:
        address = place.get('address', {})
        if not isinstance(address, dict):
            raise ValueError('Venue, town or state not supported')
        venue = ' '.join(str(value) for value in [place.get('name', ''), *address.values()])
        quote = folded(item['venue_quote'])
        named_venue = (len(events) == 1 and len(quote) >= 5 and quote in folded(plain(body))
                       and folded(item['venue']) in quote)
        if (not item['venue'] or (folded(item['venue']) not in folded(venue) and not named_venue)
                or not re.search(r'\b' + re.escape(folded(item['city'])) + r'\b', folded(venue))
                or not re.search(r'\b' + re.escape(item['state']) + r'\b', venue)
                or (address.get('addressRegion') and item['state'] != address['addressRegion'])
                or address.get('addressCountry') not in ('US', 'USA', 'United States')):
            raise ValueError('Venue, town or state not supported')
    if item['time'] != UNKNOWN_TIME:
        clock = re.sub(r'\s+', '', item['time'].casefold()).replace(':00', '')
        if icpc_detail(item['url']) and same_organizer_url(item['source_url'], item['url']):
            if not all(t.tzinfo for t in dates) or item['time'] != clock_range(*dates):
                raise ValueError('Time range not supported')
        elif not dates[0].tzinfo or clock != dates[0].strftime('%I:%M%p').lstrip('0').lower().replace(':00', ''):
            raise ValueError('Time not supported')
    return plain(str(event['name'])) + ' ' + description


def official_coordinates(body, item, profile, *, events=None):
    """Use an official Event's geo, or the exact reviewed mosque street address."""
    from directory_discovery import coordinates
    if item['kind'] == 'online':
        return None
    matches = []
    if events is None:
        events = event_objects(body, profile, page_url=item['evidence_url'])
    for event in events:
        if folded(str(event.get('name', ''))) != folded(item['title']):
            continue
        try:
            if event.get('url') and clean_url(urljoin(item['evidence_url'], event['url'])) not in (item['evidence_url'], item['url']):
                continue
            # Repeated programs can change location across dates.
            first = event_date(event['startDate'])
            if first.tzinfo:
                first = first.astimezone(ZoneInfo(item['tz']))
            if first.date().isoformat() == item['start']:
                matches.append(event)
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
    if len(matches) != 1:
        return None
    location = matches[0].get('location', {})
    if not isinstance(location, dict):
        return None
    address = location.get('address', {})
    geo = location.get('geo', {})
    if isinstance(geo, dict):
        try:
            point = coordinates(float(geo['latitude']), float(geo['longitude']))
            if point is not None:
                return point
        except (KeyError, TypeError, ValueError):
            pass
    if not profile.get('_directory_profile') or not isinstance(address, dict):
        return None
    from event_formats import address_key
    street = address_key(str(address.get('streetAddress', '')))
    reviewed = address_key(profile['address'])
    if (len(street) >= 5 and re.match(r'\d', street) and (reviewed == street or reviewed.startswith(street + ' '))
            and folded(item['city']) == folded(profile['city']) and item['state'] == profile['state']):
        return list(profile['coords'])
    return None


def organizer_named(profile, body):
    def normalize(value):
        value = folded(re.sub("[’']", "", value.replace('&', ' and ')))
        return re.sub(r'\b(?:centre|ctr)\b', 'center', re.sub(r'\bmosque\b', 'masjid', value))
    text = ' ' + normalize(body) + ' '
    names = [profile['name'], *profile.get('aliases', [])]
    if profile.get('_directory_profile'):
        from website_leads import identity_names, street, postal_spelling
        import unicodedata
        folded_body = ''.join(c for c in unicodedata.normalize('NFKD', body)
                              if not unicodedata.combining(c))
        text = ' ' + re.sub(r'\bmasjed\b', 'masjid', normalize(folded_body)) + ' '
        names.extend(identity_names(profile['name']))
        host = profile.get('official_host', '').split('.')[0]
        address = profile.get('address', '')
        zip_match = re.search(r'\b(\d{5})(?:-\d{4})?(?:,?\s+(?:US|USA|United States))?$', address)
        if zip_match and street(address) and profile.get('city') and profile.get('state'):
            from event_formats import address_key
            postal = ' '.join((address.split(',')[0], profile['city'], profile['state'], zip_match[1]))
            if ' ' + address_key(postal) + ' ' in ' ' + address_key(body) + ' ':
                declared = re.findall(r'(?:\(|\b(?:aka|AKA|dba|DBA) | - )([A-Z]{4,10})(?:\)|$)', profile['name'])
                if host and host.upper() in declared and ' ' + host + ' ' in text:
                    return True
                # Spelling equivalences are confined to this already-approved
                # host and independently printed complete postal address.
                def spelling(value):
                    value = postal_spelling(value)
                    value = re.sub(r'\b(?:noor|nour)\b', 'nur', value)
                    value = re.sub(r'\b(?:tawheed|tauheed)\b', 'tawhid', value)
                    value = re.sub(r'\b(?:rahmaan|rehman)\b', 'rahman', value)
                    value = re.sub(r'\bhudaa\b', 'huda', value)
                    value = re.sub(r'\b(?:al|an|ar) (nur|rahman|huda|tawhid)\b', r'al \1', value)
                    return re.sub(r'\bislamic cntr\b', 'islamic center', value)
                observed = spelling(text)
                if any(len(n) >= 8 and ' ' in n and ' ' + spelling(normalize(n)) + ' ' in observed for n in names):
                    return True
    return any(normalize(n) and ' ' + normalize(n) + ' ' in text for n in names)


class DocumentTitle(HTMLParser):
    """Capture only one closed document title, before the page body."""
    CDATA_CONTENT_ELEMENTS = ('script', 'style', 'noscript', 'title')
    def __init__(self):
        super().__init__()
        self.done = self.inside = False
        self.title = None

    def handle_startendtag(self, tag, attrs):
        # A slash on a non-void HTML element is ambiguous to HTMLParser.
        # Do not use any title after it as organizer evidence.
        if tag not in ('meta', 'link', 'base'):
            self.done = True

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        if tag == 'title' and self.title is None:
            self.inside, self.title = True, ''
        elif self.inside or tag == 'title':
            self.done, self.title = True, None
        elif tag not in ('html', 'head', 'meta', 'link', 'base', *self.CDATA_CONTENT_ELEMENTS):
            self.done = True

    def handle_data(self, text):
        if self.inside and not self.done:
            self.title += text
        elif self.cdata_elem == 'script' and ('<!--' in text or '<script' in text.lower()):
            # HTML5 double-escaped scripts can contain an apparent end tag.
            # Do not trust later title-like text across this boundary.
            self.done = True
        elif self.cdata_elem is None and text.strip(' \t\n\f\r'):
            self.done = True

    def handle_endtag(self, tag):
        if tag == 'title':
            self.inside = False
        if tag not in self.CDATA_CONTENT_ELEMENTS:
            self.done = True


def approved_home_title(profile, home, body):
    """A declared acronym and exact locality identify an already approved host only."""
    from directory_discovery import STATES
    host = (urlsplit(home).hostname or '').removeprefix('www.')
    if (not profile.get('_directory_profile') or profile.get('approval_state') != 'approved'
            or not host or host != profile.get('official_host') or profile.get('state') not in STATES
            or not profile.get('city')):
        return False
    short = host.split('.')[0]
    declared = re.findall(r'(?:\(|\b(?:aka|AKA|dba|DBA) | - )([A-Z]{4,10})(?:\)|$)', profile['name'])
    if short.upper() not in declared:
        return False
    parser = DocumentTitle()
    try:
        prefix = body[:65536].removeprefix('\ufeff')
        # A browser does not terminate a raw-text element at </ script>.
        if re.search(r'</\s+(?:script|style|noscript|title)\b', prefix, re.I):
            return False
        if re.search(r'</(?:script|style|noscript|title)(?=[\s>])(?![ \n\r\t\f]*>)', prefix, re.I):
            return False
        parser.feed(prefix)
    except (ValueError, AssertionError):
        return False
    if parser.inside or not parser.title or len(parser.title) > 200 or '<' in parser.title:
        return False
    postal = re.search(r'\b(\d{5})(?:-(\d{4}))?(?:,?\s+(?:US|USA|United States))?$', profile.get('address', ''))
    suffixes = ['']
    if postal:
        suffixes.append(' ' + postal[1])
        if postal[2]:
            suffixes.append(' ' + postal[1] + ' ' + postal[2])
    observed = folded(html.unescape(parser.title))
    for state in (profile['state'], STATES[profile['state']]):
        label = folded(' '.join((short, profile['city'], state)))
        if any(observed == label + suffix for suffix in suffixes):
            return True
    return False


def linked_identity(profile, home, body, fetch):
    """Try one published same-site identity page only for a current approved host."""
    if not profile.get('_directory_profile') or not home or not profile.get('official_host'):
        return False
    links = []
    for href in re.findall(r'''<a\b[^>]*?\shref\s*=\s*["']([^"']+)["']''', body, re.I):
        try:
            url = clean_url(urljoin(home, html.unescape(href)))
            parsed = urlsplit(url)
            if (url != home and not parsed.query and same_organizer_url(home, url)
                    and parsed.hostname.removeprefix('www.') == profile['official_host']
                    and re.fullmatch(r'/(?:about(?:-us)?|contact(?:-us)?|who-we-are|our-masjid|locations?)(?:\.html?)?', parsed.path, re.I)):
                links.append(url)
        except ValueError:
            continue
    if not links:
        return False
    return organizer_named(profile, plain(readable_document(fetch(links[0]), links[0])))


def recent_site(profile, url, body, now):
    """Fresh private grant for this exact public site, never an event venue."""
    if (not profile.get('_directory_profile') or url != profile.get('identity_url')
            or url not in profile.get('source_urls',[]) or d.shared_host(profile['official_host'])
            or not re.fullmatch('[a-f0-9]{64}',profile.get('evidence_revision',''))):
        return False
    try:
        age = now - d.instant(profile['reviewed_at'])
    except (KeyError, TypeError, ValueError):
        return False
    return bool(timedelta(0)<=age<timedelta(days=7)
                and re.search(r'\b(?:masjid|mosque|islamic cent(?:er|re))\b',body,re.I)
                and re.search(r'\b(?:friday prayers?|prayer times|iqamah?)\b',body,re.I)
                and not re.search(r'\b(?:for sale|permanently closed|no longer|relocated|parked domain)\b',body,re.I))


def verify(item, now, fetch=read_page):
    item = normalize_candidate(item)
    # Previously cached leads may outlive a source policy change.
    if any(skip_social(item[k]) for k in d.URL_FIELDS):
        raise ValueError('Website source required')
    if re.search(r'\b(jummah|jumuah|jumu.ah|friday prayer)\b', item['title'], re.I):
        raise ValueError('Friday schedules use dedicated adapters')
    if item['tz'] not in US_TIMEZONES or (item['kind'] not in {'local', 'regional', 'national', 'online'}):
        raise ValueError('Unsupported cloud event scope')
    if item['state'] in {'NJ', 'NY', 'PA', 'DE', 'MD', 'DC', 'VA'} and item['tz'] != 'America/New_York':
        raise ValueError('Unsupported cloud event scope')
    # A hosting platform cannot attest to every organizer hosted on that domain.
    source_host = urlsplit(item['source_url']).hostname
    profile = reviewed_identity(item, now)
    owner = social.granted_account(profile) if profile else None
    if not owner and any(source_host == h or source_host.endswith('.' + h) for h in
                         ('eventbrite.com', *social.HOSTS, 'ummahx.org', 'ummahapp.io', 'google.com')):
        raise ValueError('Official organizer website required')
    if not same_organizer_url(item['source_url'], item['identity_url']):
        raise ValueError('Identity must be on official website')
    if not profile:
        raise ValueError('Official organizer approval required')
    post_url = item['evidence_url']
    social_fetch = read_social if fetch is read_page else fetch
    if owner:
        if (item['source_url'] != owner or item['identity_url'] != owner
                or item['url'] != post_url or not social.post_for(post_url, owner)):
            raise ValueError('Official post author unconfirmed')
        if fetch is read_page:
            social_fetch = partial(read_social, verification=True)
        identity = social_fetch(owner)
        if not social.confirmed_account(owner, identity, profile):
            raise ValueError('Organizer identity not found')
    else:
        identity = readable_document(fetch(item['identity_url']), item['identity_url'])
        source_body = plain(identity)
        if item['source_url'] != item['identity_url']:
            source_body += ' ' + plain(readable_document(fetch(item['source_url']), item['source_url']))
        if not organizer_named(profile, source_body) and not recent_site(profile,item['identity_url'],plain(identity),now):
            # The approved calendar may be an ICS feed with no visible name.
            home = profile.get('identity_url')
            if not home or not same_organizer_url(item['source_url'], home):
                raise ValueError('Organizer identity not found')
            homepage = identity if home == item['identity_url'] else readable_document(fetch(home), home)
            if not (organizer_named(profile, plain(homepage)) or approved_home_title(profile, home, homepage)
                    or linked_identity(profile, home, homepage, fetch)):
                raise ValueError('Organizer identity not found')
    if urlsplit(post_url).path.lower().endswith(('.pdf','.png')):
        from cloud_collect import event_links
        if owner or item['source_url'] != item['identity_url']:
            raise ValueError('Official website does not link to announcement')
        # Check the current parent even on retries. A static flyer can remain
        # online after its organizer cancels, postpones or withdraws the link.
        from event_formats import restricted, visible_markup, text
        parent = visible_markup(identity)
        if restricted(text(parent)):
            raise ValueError('Restricted audience on flyer page')
        announcements = set()
        event_links(parent, item['source_url'], optional=announcements)
        if d.canonical_url(post_url) not in announcements:
            raise ValueError('Official website does not link to announcement')
        if re.search(r'\b(cancelled|canceled|postponed|rescheduled|moved|relocated|tentative)\b',
                     html.unescape(identity), re.I):
            raise ValueError('Possible cancellation or reschedule needs review')
    item['organizer'] = profile['name']
    official_post = bool(social.parts(post_url)[0])
    if official_post:
        owners, leads = ([owner], []) if owner else social.account_links(identity, profile)
        if not any(social.post_for(post_url, a) for a in owners):
            owners = [a for a in leads
                      if social.post_for(post_url, a) and social.reciprocal(social_fetch(a), item['identity_url'])]
            if not owners:
                raise ValueError('Official post author unconfirmed')
        body = social.document(post_url, social_fetch(post_url), owners, profile)
    elif not same_organizer_url(item['source_url'], post_url):
        links = [urljoin(item['identity_url'], html.unescape(u)) for u in re.findall(r'href=["\']([^"\']+)', identity, re.I)]
        approved_links = set()
        for link in links:
            try:
                approved_links.add(clean_url(link))
            except ValueError:
                continue
        if item['evidence_url'] not in approved_links:
            raise ValueError('Official website does not link to announcement')
    if not official_post:
        body = readable_document(fetch(post_url), post_url)
    events = event_objects(body, profile, page_url=item['evidence_url'])
    if confirmed_cancellation(body, item, official_post=official_post, events=events):
        raise VerifiedCancellation('Official event explicitly cancelled')
    scoped = structured_evidence(body, item, events=events)
    evidence = plain(body)
    if body.lstrip('\ufeff \r\n\t').startswith('BEGIN:VCALENDAR'):
        # Only matched VEVENT facts count. An unrelated STATUS:CANCELLED
        # must not suppress every program. Calendar-wide notices still hold.
        if (scoped is None or not body.rstrip().endswith('END:VCALENDAR')
                or re.search(r'(?im)^METHOD:CANCEL\s*$', body)):
            raise ValueError('Conflicting structured event evidence')
        evidence = plain(re.sub(r'(?ms)^BEGIN:VEVENT\r?$.*?^END:VEVENT\r?$', '', body))
    from event_formats import restricted
    audience = evidence
    if scoped is not None and restricted(evidence) and '<article' in body.lower():
        # A separate, explicitly titled card cannot restrict this occurrence.
        # Keep ambiguous notices and all notices attached to this title/link.
        other_titles = {folded(e['name']) for e in events if isinstance(e.get('name'), str)
                        and e.get('startDate') and e.get('location') and e.get('url')
                        and e['url'] != item['url'] and folded(e['name']) != folded(item['title'])}
        def own_notice(match):
            card = match.group()
            heading = re.search(r'<h[1-6]\b[^>]*>(.*?)</h[1-6]>', card, re.I | re.S)
            if (folded(item['title']) in folded(plain(card)) or item['url'] in card
                    or card.lower().count('<article') != 1):
                return card
            if heading and plain(heading[1]) and not restricted(plain(heading[1])):
                other = folded(plain(heading[1]))
                if other in other_titles and other not in folded(item['title']):
                    return ''
            return card
        audience = plain(re.sub(r'<article\b[^>]*>.*?</article>', own_notice, body, flags=re.I | re.S))
    if restricted(audience) or restricted(item['title']):
        raise ValueError('Restricted announcement')
    # Visible cancellation wording must not be overridden by stale JSON-LD.
    if re.search(r'\b(cancelled|canceled|postponed|rescheduled)\b', evidence, re.I):
        raise ValueError('Possible cancellation or reschedule needs review')
    if scoped is None:
        if item['url'] != item['evidence_url'] or icpc_detail(post_url):
            raise ValueError('Event link requires matching structured evidence')
        verify_text(item, evidence)
    if item['kind'] == 'online':
        item['venue'] = 'Online — check organizer'
    key = hashlib.sha256((item['source_url'] + item['organizer']).encode()).hexdigest()[:20]
    event = {k: v for k, v in item.items() if not k.endswith('_quote')}
    prayer = re.search(r'\b(after|before)\s+(fajr|dhuhr|asr|maghrib|isha)\b',
                       item['title'] if scoped is not None else item['title_quote'], re.I)
    if prayer:
        event['time'] = prayer.group(0) + ' — confirm with organizer'
    event.update(id=hashlib.sha256((item['evidence_url'] + item['start'] + item['title']).encode()).hexdigest()[:24],
                 registry_id='cloud-' + key, coords=official_coordinates(body, item, profile, events=events) if scoped is not None else None,
                 status='scheduled', verified_at=now.isoformat())
    source = dict(id=event['registry_id'], name=event['organizer'], url=event['source_url'],
                  identity_url=event['identity_url'], reviewed_at=now.isoformat())
    rows = d.validate_manifest(dict(version=1, sources=[source], candidates=[], events=[event]), now)
    # Only eligible, in-window occurrences reach this exact same-host check.
    if rows and not prayer and iscc_detail(item):
        detail = body if item['url'] == post_url else (
            detail_page(item['url']) if fetch is read_page else fetch(item['url']))
        rows[0]['time'] = iscc_time(item, detail, source_events=events)
    return rows


def verify_text(item, evidence):
    for key in ('title_quote', 'date_quote', 'venue_quote'):
        quote = d.text(item[key], 160)
        if len(quote) < 5 or folded(quote) not in folded(evidence):
            raise ValueError('Quoted event evidence not found')
    if folded(item['title']) not in folded(item['title_quote']):
        raise ValueError('Title does not match evidence')
    if not all(contains_date(item['date_quote'], item[key]) for key in ('start', 'end')):
        raise ValueError('Explicit full event date not supported')
    if re.search(r'\b(cancelled|canceled|postponed|rescheduled)\b', evidence, re.I):
        raise ValueError('Possible cancellation or reschedule needs review')
    if item['kind'] == 'online':
        if not re.search(r'\b(online|virtual|zoom|webinar)\b', item['venue_quote'], re.I):
            raise ValueError('Online venue not supported')
    elif (folded(item['venue']) not in folded(item['venue_quote']) or
          folded(item['city']) not in folded(evidence) or
          not re.search(r'\b' + re.escape(item['state']) + r'\b', evidence)):
        raise ValueError('Venue, town or state not supported')
    if item['time'] != UNKNOWN_TIME:
        if (not item['time_quote'] or folded(item['time_quote']) not in folded(evidence)
                or folded(item['time']) not in folded(item['time_quote'])):
            raise ValueError('Time not supported')


def failure_reason(error):
    if isinstance(error, VerifiedCancellation):
        return 'verified_cancellation'
    if isinstance(error, HTTPError):
        return 'access_blocked' if error.code in (401, 403, 429) else 'source_unavailable'
    if not isinstance(error, ValueError):
        return 'source_unavailable'
    return {
        'Friday schedules use dedicated adapters': 'dedicated_adapter',
        'Organizer disallows automated access': 'access_blocked',
        'Unreadable robots policy': 'source_unavailable',
        'Public response too large': 'source_unavailable',
        'Incomplete calendar export': 'source_unavailable',
        'Organizer identity not found': 'identity_unconfirmed',
        'Official website does not link to announcement': 'identity_unconfirmed',
        'Quoted event evidence not found': 'evidence_missing',
        'Title does not match evidence': 'evidence_missing',
        'Explicit full event date not supported': 'date_unconfirmed',
        'Venue, town or state not supported': 'venue_unconfirmed',
        'Online venue not supported': 'venue_unconfirmed',
        'Time not supported': 'time_unconfirmed',
        'Possible cancellation or reschedule needs review': 'cancellation_review',
        'Conflicting structured event evidence': 'evidence_missing',
    }.get(str(error), 'invalid_candidate')


def website_outage(error):
    # Never convert a missed deadline, bad redirect, parser bug or eligibility
    # failure into an accounted-for external outage.
    if isinstance(error, URLError) and not isinstance(error, HTTPError):
        error = error.reason
    if isinstance(error, TimeoutError):
        return str(error) not in {'Discovery deadline', 'Deferred source budget exhausted'}
    return (isinstance(error, (HTTPError, ConnectionError, socket.gaierror, IncompleteRead))
            or isinstance(error, OSError) and error.errno in {errno.ENETUNREACH, errno.EHOSTUNREACH}
            or isinstance(error, OSError) and str(error) == 'Unreadable announcement page'
            or isinstance(error, ValueError) and str(error) in {
                'Organizer disallows automated access', 'Unreadable robots policy'})


def page_pair(item):
    return (d.canonical_url(item['source_url']), d.canonical_url(item.get('evidence_url') or item['url']))


def successful_seeds(observations):
    # Use canonical keys for matching only. Never give a failed placeholder
    # credit by dropping a trailing slash or rewriting its query.
    allowed, denied = set(), set()
    for item, _ in observations:
        raw = item.get('source_url')
        if not raw:
            continue
        source = d.canonical_url(raw)
        if any(hashlib.sha256(u.encode()).hexdigest()[:16] in FAILED_SCAN_KEYS for u in (raw, source)):
            denied.add(source)
        else:
            allowed.add(source)
    return allowed - denied


class DailyDeferrals:
    """One Eastern day's unavailable official pages, scoped to current approvals."""
    def __init__(self, now, observations, previous):
        from mosque_affiliations import REGISTRY, approved
        self.day = now.astimezone(ZoneInfo('America/New_York')).date()
        self.lock = Lock()
        self.failed = set()
        self.breakdown = Counter()
        self.issues = {}
        self.previous = set()
        self.profiles = {}
        self.sources = set()
        if not REPORT.get('native_coverage'):
            return
        # Only the authenticated batch and its checked additions qualify.
        # Supplemental leads and retry state cannot grant their own coverage.
        self.sources = successful_seeds((item, seen) for item, seen in observations
                                        if set(item) == {'source_url', 'url'})
        for profile in REGISTRY['mosques']:
            if approved(profile, now):
                self.profiles.setdefault(profile['official_host'], []).append(profile)
        if not isinstance(previous, dict):
            return
        try:
            stamp = d.instant(previous['checked_at'])
            keys = previous['deferred_page_keys']
            if (stamp <= now and stamp.astimezone(ZoneInfo('America/New_York')).date() == self.day
                    and isinstance(keys, list) and len(keys) <= MAX_DEFERRED_PAGES
                    and all(isinstance(k, str) and re.fullmatch('[0-9a-f]{64}', k) for k in keys)):
                self.previous = set(keys)
        except (KeyError, ValueError, TypeError):
            pass  # Legacy or invalid metadata grants no skips.

    def key(self, pair):
        from mosque_affiliations import matches_organizer_urls
        source, url = pair
        if source not in self.sources or not same_organizer_url(source, url):
            return None
        host = urlsplit(source).hostname.removeprefix('www.')
        profiles = [p for p in self.profiles.get(host, ())
                    if matches_organizer_urls(p, {'source_url': source, 'url': url})]
        if len(profiles) != 1:
            return None
        identity = [self.day.isoformat(), profiles[0]['id'], source, url]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def unavailable(self, item, error=None):
        if error is None and not self.previous:
            return False
        pair = page_pair(item)
        if error is not None:
            from cloud_collect import source_gap
            cause = source_gap(error, pair[0]).partition(':')[0]
            if isinstance(error, HTTPError) and error.code == 429:
                cause = 'rate_limited'
            if str(error) == 'Unreadable announcement page':
                cause = 'unreadable_source'
            elif str(error) == 'Local flyer reader unavailable':
                cause = 'reader_unavailable'
            with self.lock:
                self.breakdown[cause] += 1
        if error is not None and not website_outage(error):
            # Fixed categories only. Never emit an exception, path or URL.
            reason = 'transport_unclassified' if isinstance(error, OSError) else 'verification_error'
            if isinstance(error, TimeoutError):
                reason = 'budget_exhausted'
            elif isinstance(error, IncompleteCalendar):
                reason = error.reason
            elif isinstance(error, ValueError):
                reason = {'Incomplete calendar export': 'incomplete_calendar',
                          'Public response too large': 'response_too_large'}.get(str(error), reason)
            with self.lock:
                self.issues[pair] = reason
            return False
        key = self.key(pair)
        if not key or (error is None and key not in self.previous):
            if error is not None:
                with self.lock:
                    self.issues[pair] = 'outside_deferral_scope'
            return False
        with self.lock:
            self.failed.add(pair)
        return True

    def finish(self, resolved, pages):
        # A single working sibling keeps a mixed calendar available for recovery.
        failed_only = UNAVAILABLE_URLS - resolved
        pairs = {pair for pair in self.failed if pair[1] in failed_only}
        if (len(pairs) > MAX_DEFERRED_PAGES
                or (self.profiles and pages and not (pages['with_candidates'] or pages['without_candidates']))):
            REPORT['page_scan_incomplete'] = True
            pairs.clear()
        PAGE_ISSUES.update(self.issues)
        DEFERRED_PAGES.update(pairs)
        REPORT['deferred_page_keys'] = sorted(self.key(pair) for pair in pairs)
        REPORT['deferred_pages'] = len(pairs)
        REPORT['read_failures_this_build'] = dict(sorted(self.breakdown.items()))


def expand_observation(observation, now=None, social_scan=None, deferrals=None):
    item, observed = observation
    try:
        if not reviewed_identity(item, now):
            raise ValueError('Official organizer approval required')
        if set(item) == {'source_url', 'url'} and deferrals and deferrals.unavailable(item):
            return [], 0, {page_pair(item)[1]}
        candidates = structured_candidates(item, now=now, social_scan=social_scan) if set(item) == {'source_url', 'url'} else [item]
        accepted, rejected = [], 0
        for candidate in candidates:
            try:
                accepted.append((normalize_candidate(candidate), observed))
            except (ValueError, TypeError, KeyError):
                rejected += 1
        return accepted, rejected, set()
    except (OSError, IncompleteRead, RecursionError, AttributeError, AssertionError, ValueError) as error:
        if isinstance(error, ValueError) and failure_reason(error) not in {'access_blocked', 'source_unavailable'}:
            return [], 1, set()
        # A malformed organizer response must not abort unrelated workers.
        unavailable = set()
        if isinstance(item, dict) and set(item) == {'source_url', 'url'}:
            try:
                unavailable.add(page_pair(item)[1])
                if deferrals:
                    deferrals.unavailable(item, error)
            except ValueError:
                pass
        return [], 1, unavailable
    except (TypeError, KeyError):
        return [], 1, set()


def newly_approved_observations(now, original_scan, observations=None):
    """Collect grants issued after the original scan without rewriting its receipt."""
    from mosque_affiliations import REGISTRY, approved
    from cloud_collect import collect, validate_result, MAX_SEEDS
    def source_key(url):
        parsed = urlsplit(d.canonical_url(url))
        return (parsed.hostname.removeprefix('www.'), parsed.path.rstrip('/'), parsed.query)
    observed = {source_key(item['source_url']) for item, _ in observations or [] if item.get('source_url')}
    sources = list(dict.fromkeys(d.canonical_url(p['source_urls'][-1])
        for p in REGISTRY['mosques'] if p.get('_directory_profile') and approved(p, now)
        and social.granted_account(p) not in SKIPPED_MOSQUE_SOURCES
        and d.canonical_url(p['source_urls'][-1]) not in SKIPPED_MOSQUE_SOURCES
        and d.instant(p['reviewed_at']) <= now
        and (original_scan < d.instant(p['reviewed_at'])
             or observations is not None and source_key(p['source_urls'][-1]) not in observed)))
    if not sources:
        return [], {}
    if len(sources) > MAX_SEEDS:
        raise ValueError('New organizer collection capacity exceeded')
    # The existing publication step owns this bounded pass. It creates neither a
    # new timer nor automatic discovery proof and never admits pending identities.
    result = validate_result(collect(sources, budget=120))
    from cloud_collect import mark_mosque_skips, skipped_sources
    mark_mosque_skips(result, now)
    skipped = skipped_sources(result['batch'])
    block_failed_expansion(result['batch'])
    FAILED_SCAN_KEYS.update(gap.partition(':')[2] for gap in result['batch']['gaps'])
    SKIPPED_MOSQUE_SOURCES.update(skipped)
    REPORT['new_organizer_mosque_skips'] = len(skipped)
    REPORT['new_organizer_coverage'] = result['coverage']
    return [(item, now) for item in result['batch']['candidates']], dict(
        Counter(gap.split(':')[0] for gap in result['batch']['gaps']))


def supplemental_pages(now, observations):
    """Include approved identity pages missed by the event-index lead budget."""
    from mosque_affiliations import REGISTRY, approved
    def page_key(url):
        parts = urlsplit(d.canonical_url(url))
        return parts.hostname.removeprefix('www.'), parts.path, parts.query
    seen = {page_key(item['url']) for item, _ in observations
            if set(item) == {'source_url','url'}}
    skipped = {urlsplit(u).hostname.removeprefix('www.') for u in SKIPPED_MOSQUE_SOURCES}
    for profile in REGISTRY['mosques']:
        if not approved(profile, now) or profile['official_host'] in skipped or social.granted_account(profile):
            continue
        home = profile.get('identity_url')
        mosque = social.reviewed_mosque(profile)
        if not home:
            home = mosque.get('official_url') or mosque.get('url')
        try:
            home = d.canonical_url(home)
        except (TypeError,ValueError):
            continue
        if urlsplit(home).hostname.removeprefix('www.') != profile['official_host']:
            continue
        if page_key(home) not in seen and same_organizer_url(home, home):
            seen.add(page_key(home))
            yield {'source_url':home, 'url':home}, now


def missing_evidence_pages(now, observations, prior_events):
    """Revisit public evidence omitted by rotation. Require a current source scan."""
    # The collector retains a self-link even for an unavailable seed. That
    # placeholder is not evidence for expanding a source's previous links.
    current = successful_seeds(observations)
    seen = {d.canonical_url(item.get('evidence_url') or item['url']) for item, _ in observations}
    skipped = {urlsplit(url).hostname.removeprefix('www.') for url in SKIPPED_MOSQUE_SOURCES}
    counts = Counter()
    reserve = []
    used = 0
    for row in sorted(prior_events, key=lambda r: r.get('expires_at') or ''):
        if row.get('source_id') != d.SOURCE['id'] or excluded(row):
            continue
        try:
            if not d.eligible(row, now):
                continue
            source = d.canonical_url(row['source_url'])
            url = d.canonical_url(row['evidence_url'])
            host = urlsplit(source).hostname.removeprefix('www.')
            if (source not in current or url in seen or host in skipped or counts[host] >= 8
                    or hashlib.sha256(source.encode()).hexdigest()[:16] in FAILED_SCAN_KEYS
                    or skip_social(source) or skip_social(url) or not same_organizer_url(source, url)):
                continue
            lead = {'source_url': source, 'url': url}
            if not reviewed_identity(lead, now):
                continue
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        seen.add(url)
        counts[host] += 1
        # Exhaust the usual four-page allocation first. Only use spare
        # capacity for extra dates from busy sites, still in expiry order.
        if counts[host] > 4:
            if len(reserve) < 32:
                reserve.append(lead)
            continue
        yield lead, now
        used += 1
        if used >= 32:
            return
    for lead in reserve[:32-used]:
        yield lead, now


def detail_key(row):
    # A proof belongs only to the exact retained occurrence and revision.
    return json.dumps(d.published_fields(row), sort_keys=True)


def confirm_details(prior, deferrals, now):
    """Independently check existing public permalinks. Never renew an export."""
    CONFIRMED_DETAILS.clear()
    if 'calendar_html' not in PAGE_ISSUES.values() or REPORT.get('page_scan_incomplete'):
        return
    token = _detail_deadline.set(time.monotonic() + 30)
    try:
        _confirm_details(prior, deferrals, now)
    finally:
        _detail_deadline.reset(token)


def detail_page(url):
    detail_remaining()
    try:
        body = read_exact_page(url)
    except OrganizerRedirect as redirect:
        # The catalog canonicalizes permalinks without the final slash.
        # Allow just that change, checking policy again on the literal path.
        if urlsplit(url).query or url.endswith('/') or redirect.target != url + '/':
            raise
        detail_remaining()
        body = read_exact_page(redirect.target)
    detail_remaining()
    if detail_warning(body):
        raise OSError('Unreadable announcement page')
    return readable_document(body, url)


def _confirm_details(prior, deferrals, now):
    from cloud_collect import detail_link
    from event_formats import events
    from mosque_affiliations import evidence
    counts = dict(attempted=0, confirmed=0, cancelled=0)
    deadline = _detail_deadline.get()
    stopped, visited = set(), set()
    for row in prior:
        host = None
        if counts['attempted'] >= 16 or time.monotonic() >= deadline:
            break
        try:
            if row.get('source_id') != d.SOURCE['id'] or excluded(row) or not d.eligible(row, now):
                continue
            source, feed = page_pair(row)
            url = d.canonical_url(row['url'])
            host = urlsplit(url).hostname
            lead = dict(source_url=source, url=url)
            if (source not in deferrals.sources or source in SKIPPED_MOSQUE_SOURCES
                    or PAGE_ISSUES.get((source, feed)) != 'calendar_html'
                    or feed not in UNAVAILABLE_URLS or feed in PARTIAL_CALENDARS
                    or not calendar_url(feed) or not same_organizer_url(source, feed)
                    or url in visited or host in stopped or url in UNAVAILABLE_URLS or url in RESOLVED_URLS
                    or (source, url) in deferrals.failed or (source, url) in PAGE_ISSUES
                    or url in (source, feed) or not detail_link(url) or calendar_url(url)
                    or not same_organizer_url(source, url) or skip_social(url)
                    or not deferrals.key((source, url)) or deferrals.unavailable(lead)
                    or not evidence(row, now)):
                continue
            key = detail_key(row)
            visited.add(url)
            counts['attempted'] += 1
            body = detail_page(url)
            objects = events(body)
            if len(objects) != 1 or clean_url(objects[0].get('url') or '') != url:
                continue

            def fetch(link):
                detail_remaining()
                return body if link == url else detail_page(link)

            records = structured_candidates(lead, fetch, now)
            matching = [item for item in records if item['url'] == url]
            if len(matching) != 1:
                continue
            item = matching[0]
            if any(item[k] != row[k] for k in ('source_url', 'identity_url', 'url', 'title', 'organizer',
                                                'start', 'end', 'tz', 'time', 'kind', 'venue', 'city', 'state')):
                continue
            try:
                checked = verify(item, now, fetch)
            except VerifiedCancellation:
                if time.monotonic() >= deadline:
                    break
                CANCELLED_EVENTS.extend((row, item))
                counts['cancelled'] += 1
                continue
            detail_remaining()
            if (len(checked) == 1 and checked[0]['time'] == row['time']
                    and (row['coords'] is None or checked[0]['coords'] == row['coords'])):
                CONFIRMED_DETAILS.add(key)
                counts['confirmed'] += 1
        except (OSError, IncompleteRead, OrganizerRedirect):
            stopped.add(host)
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError) as error:
            if failure_reason(error) in ('access_blocked', 'source_unavailable'):
                stopped.add(host)
    REPORT['detail_backups'] = counts


def occurrence(item):
    return page_pair(item), item['start'], folded(item['title']), d.canonical_url(item['url'])


def series_key(item):
    detail = d.canonical_url(item['url'])
    if detail != d.canonical_url(item['evidence_url']):
        return 'detail', detail
    return 'title', folded(item['title'])


def calendar_keys(item):
    """Identify an occurrence without treating every use of its link as one date."""
    return {('event', item['start'], folded(item['title'])), (*series_key(item), item['start'])}


def prior_dates(events):
    dates = {}
    for event in events:
        dates.setdefault((page_pair(event), series_key(event)), set()).add(event['start'])
    return dates


def calendar_resolved(url, prior, resolved, dates=None):
    decision = PARTIAL_CALENDARS.get(url)
    if not decision or url not in UNAVAILABLE_URLS or url in RESOLVED_URLS:
        return url in resolved
    index_failed, deferred, decided = decision
    keys = calendar_keys(prior)
    if keys & decided:
        return True
    # A new date for the same permalink could be a reschedule. A decision
    # for a known sibling date says nothing about this occurrence.
    series = series_key(prior)
    known = (dates or {}).get((page_pair(prior), series), set())
    if any(key[:2] == series and key[2] not in known for key in decided):
        return True
    return not index_failed and not (keys & deferred)


def site_map(values, host, work):
    """Serialize each site's reads and preserve input order across workers."""
    groups = {}
    result = []
    for item in values:
        groups.setdefault(host(item), []).append((len(result), item))
        result.append(None)

    def run(group):
        for index, item in group:
            result[index] = work(item)

    with ThreadPoolExecutor(max_workers=24) as pool:
        list(pool.map(run, sorted(groups.values(), key=len, reverse=True)))
    return result


def site_key(item):
    try:
        return (urlsplit(item['source_url']).hostname or '').removeprefix('www.')
    except (TypeError, KeyError, ValueError, AttributeError):
        return ''


def calendar_revisits(observations, remembered, now, active_seeds):
    """A hint never grants permission. Require an active approval and today's seed."""
    from discovery_state import calendar_hint
    current = active_seeds - SKIPPED_MOSQUE_SOURCES
    seen = {item['url'] for item, _ in observations if 'url' in item}
    visited = set()
    for entry in sorted(remembered, key=lambda row: row[2], reverse=True):
        try:
            source, url, _ = calendar_hint(*entry)
            item = dict(source_url=source, url=url)
            if source not in current or url in seen or source in visited or not reviewed_identity(item, now):
                continue
        except (ValueError, TypeError, KeyError):
            continue
        yield item, now
        visited.add(source)
        seen.add(url)
        if len(visited) >= 64:
            break


def load(now, social_scan=None, *, prior_events=(), prior_report=None):
    import discovery_state as state
    from mosque_affiliations import evidence, organizer_profile
    REPORT.clear()
    UNAVAILABLE_URLS.clear()
    RESOLVED_URLS.clear()
    PARTIAL_CALENDARS.clear()
    DEFERRED_PAGES.clear()
    DEFERRED_OCCURRENCES.clear()
    PAGE_ISSUES.clear()
    CONFIRMED_DETAILS.clear()
    SKIPPED_MOSQUE_SOURCES.clear()
    FAILED_SCAN_KEYS.clear()
    CANCELLED_EVENTS.clear()
    read.cache_clear()
    read_page.cache_clear()
    observations, last_run, gaps = native_intake(now, read)
    from dynamic_organizers import verify_collected_move
    verify_collected_move(observations, now)
    if os.environ.get('GITHUB_TOKEN'):
        from mosque_affiliations import REGISTRY
        import venue_points
        try:
            venue_points.attach_campuses(REGISTRY['mosques'], venue_points.directory(now), now)
        except Exception:
            for profile in REGISTRY['mosques']:
                profile.pop('_campuses', None)
            print('Optional campus evidence unavailable.')
    additions, additional_gaps = newly_approved_observations(now, last_run, observations)
    observations.extend(additions)
    observations = [(item, seen) for item, seen in observations if item.get('source_url') not in SKIPPED_MOSQUE_SOURCES]
    gaps = dict(Counter(gaps) + Counter(additional_gaps))
    deferrals = DailyDeferrals(now, observations, prior_report)
    if prior_events:
        rechecks = list(missing_evidence_pages(now, observations, prior_events))
        REPORT['prior_evidence_pages'] = len(rechecks)
        observations.extend(rechecks)
    clean, invalid, initial_unavailable = [], 0, set()
    if social_scan is None:
        social_scan = social.DailyPosts.from_roster(now, include_websites=False)
    else:
        extra = list(supplemental_pages(now, observations))
        REPORT['supplemental_pages'] = len(extra)
        observations.extend(extra)
    # Optional public leads never change the signed batch, the required-site
    # count or the primary deferrals. Qualify every resulting row as usual.
    optional = []
    if (REPORT.get('native_coverage') and os.environ.get('GITHUB_TOKEN') and
            os.environ.get('GITHUB_EVENT_NAME') in {'repository_dispatch','workflow_dispatch','schedule','push'}):
        from public_programs import optional_leads
        extra, stats = optional_leads(now,successful_seeds(observations),read_page)
        seen = {item['url'] for item,_ in observations}
        optional = [(item,now) for item in extra if item['url'] not in seen]
        REPORT['public_search'] = stats
    remembered = state.calendars(now) if REPORT.get('native_coverage') else []
    if remembered:
        recheck = list(calendar_revisits(observations, remembered, now, deferrals.sources))
        observations.extend(recheck)
        REPORT['calendar_revisits'] = len(recheck)
    expanded = site_map(observations, lambda pair: site_key(pair[0]),
                        lambda pair: expand_observation(pair, now, social_scan, deferrals))
    # Count readable pages separately from actual event leads and successful
    # verifications. These are aggregates, never organizer or reader data.
    pages = Counter()
    # Grouping by website keeps reports in the original observation order.
    for (item, _), (candidates, rejected, unavailable) in zip(observations, expanded):
        if set(item) == {'source_url', 'url'}:
            if unavailable:
                pages['deferred' if not rejected else 'unavailable'] += 1
            elif candidates:
                pages['with_candidates'] += 1
            elif rejected:
                pages['rejected'] += 1
                try:
                    deferrals.issues[page_pair(item)] = 'rejected_lead'
                except (ValueError, TypeError):
                    pass
            else:
                pages['without_candidates'] += 1
                RESOLVED_URLS.add(page_pair(item)[1])
        clean.extend(candidates)
        invalid += rejected
        initial_unavailable.update(unavailable)
    if optional:
        checked = site_map(optional,lambda pair:site_key(pair[0]),lambda pair:expand_observation(pair,now))
        for candidates,_,_ in checked:
            clean.extend(candidates)
        REPORT['public_search'].update(pages=len(optional),candidates=sum(len(r[0]) for r in checked),
                                       unavailable=sum(bool(r[2]) for r in checked))
    social_rows, social_counts = social_scan.collect(now, read_social, event_records, skipped=SKIPPED_MOSQUE_SOURCES)
    for row in social_rows:
        try:
            clean.append((normalize_candidate(row), last_run))
        except ValueError:
            invalid += 1
    REPORT['page_outcomes'] = dict(sorted(pages.items()))
    REPORT['official_social'] = social_counts
    REPORT['mosque_pages'] = dict(approved=len(social_scan.mosque_ids),
                                  observed=len(social_scan.observed),
                                  with_account_links=len({key[0] for key in social_scan.accounts}))
    pending = state.merge(clean, state.load(), now)
    failed_reads = deferrals.failed.copy()
    individual_outages = set()

    def check(item):
        if (item['source_url'] in SKIPPED_MOSQUE_SOURCES or page_pair(item) in failed_reads
                or deferrals.unavailable(item)):
            return [], 'deferred'
        if excluded(item):
            return [], 'invalid_candidate'
        try:
            rows = verify(item, now)
            if not rows:
                return [], 'outside_horizon'
            scoped = dict(rows[0], source_id=d.SOURCE['id'])
            if not evidence(scoped, now) and not organizer_profile(scoped, now):
                return [], 'affiliation_review'
            return rows, 'accepted'
        except Exception as error:
            if deferrals.unavailable(item, error):
                with deferrals.lock:
                    individual_outages.add(occurrence(item))
            return [], failure_reason(error)
    results = site_map((entry['candidate'] for entry in pending), site_key, check)
    rows = [row for batch, _ in results for row in batch]
    CANCELLED_EVENTS.extend(entry['candidate'] for entry, (_, reason) in zip(pending, results)
                            if reason == 'verified_cancellation')
    transient = {'source_unavailable', 'access_blocked', 'deferred'}
    # Preserve literal request URLs for reads. Compare verdicts with the same
    # canonical evidence keys used for retention, withdrawals and deferrals.
    decisions = [(page_pair(entry['candidate'])[1], reason)
                 for entry, (_, reason) in zip(pending, results)]
    unavailable = {url for url, reason in decisions if reason in transient}
    resolved = {url for url, reason in decisions if reason not in transient}
    # An independently retried event cannot attest to every sibling on its
    # calendar. Keep complete empty reads and organizer holds authoritative.
    failures = unavailable | initial_unavailable
    holds = {url for url, reason in decisions if reason in {'identity_unconfirmed', 'affiliation_review'}}
    RESOLVED_URLS.update((resolved - failures) | holds)
    UNAVAILABLE_URLS.update(failures - RESOLVED_URLS)
    deferrals.finish(resolved, pages)
    for url in UNAVAILABLE_URLS & resolved:
        PARTIAL_CALENDARS[url] = (url in initial_unavailable, set(), set())
    for entry, (_, reason) in zip(pending, results):
        item = entry['candidate']
        decision = PARTIAL_CALENDARS.get(page_pair(item)[1])
        if decision:
            _, deferred, decided = decision
            (deferred if reason in transient else decided).update(calendar_keys(item))
    # A temporary error on one dated item never grants a page-wide skip.
    # Only a confirmed current seed, exact occurrence and typed outage qualify.
    if not REPORT.get('page_scan_incomplete'):
        DEFERRED_OCCURRENCES.update(key for key in individual_outages
                                    if key[0][1] in PARTIAL_CALENDARS and key[0] not in PAGE_ISSUES)
    REPORT['partial_calendars'] = len(PARTIAL_CALENDARS)
    confirm_details(prior_events, deferrals, now)
    attempted, outcomes, deferred = [], [], []
    for entry, (_, reason) in zip(pending, results):
        if reason == 'deferred':
            deferred.append(entry)  # No new attempt; preserve the retry history.
        else:
            attempted.append(entry)
            outcomes.append(reason)
    remaining = state.record(attempted, outcomes, now) + deferred
    hints = {(s, u): stamp for s, u, stamp in remembered}
    for row in rows:
        try:
            source, url, checked = state.calendar_hint(*page_pair(row), now.isoformat())
            hints[source, url] = checked
        except (ValueError, TypeError, KeyError):
            continue
    if hints:
        state.save(remaining, calendars=sorted(((s, u, stamp) for (s, u), stamp in hints.items()),
                                              key=lambda hint: hint[2], reverse=True))
    else:
        state.save(remaining)
    REPORT['deferred_candidates'] = len(deferred)
    reasons = Counter(reason for _, reason in results if reason != 'accepted')
    if pages['unavailable']:
        reasons['source_unavailable'] += pages['unavailable']
    if invalid > pages['unavailable']:
        reasons['invalid_candidate'] += invalid - pages['unavailable']
    REPORT['expansion_errors'] = invalid
    REPORT.update(last_cloud_run=last_run.isoformat(), checked_at=now.isoformat(),
                  candidates=len(pending) + invalid, accepted=len(rows), rejected=sum(reasons.values()),
                  reasons=dict(sorted(reasons.items())), pending=len(remaining),
                  retried=sum(entry['attempts'] > 0 for entry in attempted), research_gaps=gaps)
    print('Cloud discovery: ' + json.dumps({k:v for k,v in REPORT.items() if k != 'deferred_page_keys'}))
    return rows
