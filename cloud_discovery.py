"""Read public Workspace research and independently check its quoted evidence."""
import csv
import hashlib
import html
import io
import ipaddress
import json
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.error import HTTPError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import discovery as d

# Public facts only; owner remains the sole writer. No credential is needed.
FEED = 'https://docs.google.com/spreadsheets/d/e/2PACX-1vRPuAHTRwO_zvODsnltrPy4d_d953hgJLfCtvazP8xi74Qa8YhZKbBAsGEGKpCoKqm2ZEjMgiQhxJuB/pub?gid=676504906&single=true&output=csv&range=A1:B8'
AGENT = 'FreshSkyEventTracker/1.0'
LIMIT = 2_000_000
UNKNOWN_TIME = 'Time unconfirmed — check organizer'
FIELDS = {'organizer', 'source_url', 'identity_url', 'evidence_url', 'url', 'title',
          'start', 'end', 'time', 'tz', 'kind', 'state', 'city', 'venue',
          'title_quote', 'date_quote', 'venue_quote', 'time_quote'}
PART_FIELDS = (FIELDS - set(d.URL_FIELDS)) | {'website_host', 'identity_path', 'event_host', 'event_path'}
REPORT = {}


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
    host = urlsplit(url).hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Non-public network destination')


class SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.full_url == FEED or req.full_url.startswith(FEED + '&cache=') or urlsplit(req.full_url).hostname.endswith('.googleusercontent.com'):
            # Only the fixed public CSV export may follow Google's download host.
            host = urlsplit(newurl).hostname or ''
            if urlsplit(newurl).scheme != 'https' or not host.endswith('.googleusercontent.com'):
                raise ValueError('Unexpected intake redirect')
        else:
            d.validate_public_url(newurl)
            if urlsplit(newurl).hostname != urlsplit(req.full_url).hostname:
                raise ValueError('Organizer hostname changed')
        public_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@lru_cache(maxsize=250)
def read(url):
    if url != FEED:
        d.validate_public_url(url)
    public_host(url)
    # Published Sheets can cache a fixed CSV URL after new rows arrive.
    target = url + '&cache=' + str(int(datetime.now(timezone.utc).timestamp()) // 60) if url == FEED else url
    with build_opener(SafeRedirect()).open(Request(target, headers={'User-Agent': AGENT}), timeout=8) as response:
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('Public response too large')
        return raw.decode(response.headers.get_content_charset() or 'utf-8')


@lru_cache(maxsize=100)
def read_page(url):
    origin = 'https://' + urlsplit(url).netloc
    rules = RobotFileParser()
    try:
        rules.parse(read(origin + '/robots.txt').splitlines())
    except HTTPError as error:
        if error.code not in {404, 410}:
            raise
        rules.parse([])
    if not rules.can_fetch(AGENT, url):
        raise ValueError('Organizer disallows automated access')
    return read(url)


def plain(body):
    body = re.sub(r'<(script|style)\b[^>]*>[\s\S]*?</\1>', ' ', body, flags=re.I)
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', body)).split())


def folded(value):
    return ' '.join(re.findall(r'\w+', value.casefold()))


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


def batches(body, now):
    csv.field_size_limit(LIMIT)
    reader = csv.DictReader(io.StringIO(body))
    if reader.fieldnames != ['run_started_at', 'public_event_batch_json']:
        raise ValueError('Unexpected public intake columns')
    runs = []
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
        if set(data) != {'events', 'gaps'} or not isinstance(data['events'], list) or len(data['events']) > 20:
            raise ValueError('Unexpected discovery batch')
        runs.append((started, data['events']))
    if not runs or now - max(t for t, _ in runs) > timedelta(hours=36):
        raise ValueError('Cloud discovery is overdue')
    # Recheck the latest observation for each identity. Old batches never refresh themselves.
    unique = {}
    for started, events in sorted(runs, key=lambda run: run[0], reverse=True):
        for event in events:
            key = (event.get('evidence_url') or (str(event.get('event_host')) + str(event.get('event_path'))),
                   event.get('start'), event.get('title'))
            unique.setdefault(key, event)
    return list(unique.values())[:80], max(t for t, _ in runs)


def verify(item, now, fetch=read_page):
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
    if item['url'] != item['evidence_url']:
        raise ValueError('Event link must be its evidence')
    if re.search(r'\b(jummah|jumuah|jumu.ah|friday prayer)\b', item['title'], re.I):
        raise ValueError('Friday schedules use dedicated adapters')
    if item['tz'] != 'America/New_York' or (item['kind'] not in {'local', 'regional', 'national', 'online'}):
        raise ValueError('Unsupported cloud event scope')
    source_body = plain(fetch(item['source_url']))
    if folded(item['organizer']) not in folded(source_body):
        raise ValueError('Organizer identity not found')
    # A hosting platform cannot attest to every organizer hosted on that domain.
    source_host = urlsplit(item['source_url']).hostname
    if any(source_host == h or source_host.endswith('.' + h) for h in
           ('eventbrite.com', 'facebook.com', 'instagram.com', 'ummahx.org', 'ummahapp.io', 'google.com')):
        raise ValueError('Official organizer website required')
    identity = fetch(item['identity_url'])
    if urlsplit(item['identity_url']).hostname != source_host:
        raise ValueError('Identity must be on official website')
    if urlsplit(item['evidence_url']).hostname != source_host:
        links = [urljoin(item['identity_url'], html.unescape(u)) for u in re.findall(r'href=["\']([^"\']+)', identity, re.I)]
        approved_links = set()
        for link in links:
            try:
                approved_links.add(clean_url(link))
            except ValueError:
                continue
        if item['evidence_url'] not in approved_links:
            raise ValueError('Official website does not link to announcement')
    evidence = plain(fetch(item['evidence_url']))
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
    key = hashlib.sha256((item['source_url'] + item['organizer']).encode()).hexdigest()[:20]
    event = {k: v for k, v in item.items() if not k.endswith('_quote')}
    prayer = re.search(r'\b(after|before)\s+(fajr|dhuhr|asr|maghrib|isha)\b', item['title_quote'], re.I)
    if prayer:
        event['time'] = prayer.group(0) + ' — confirm with organizer'
    event.update(id=hashlib.sha256((item['evidence_url'] + item['start'] + item['title']).encode()).hexdigest()[:24],
                 registry_id='cloud-' + key, coords=None, status='scheduled', verified_at=now.isoformat())
    source = dict(id=event['registry_id'], name=event['organizer'], url=event['source_url'],
                  identity_url=event['identity_url'], reviewed_at=now.isoformat())
    return d.validate_manifest(dict(version=1, sources=[source], candidates=[], events=[event]), now)


def load(now):
    REPORT.clear()
    read.cache_clear()
    read_page.cache_clear()
    candidates, last_run = batches(read(FEED), now)
    def check(item):
        try:
            return verify(item, now), None
        except Exception as error:
            # Only a bounded public URL plus fixed error class reaches diagnostics.
            return [], type(error).__name__ + ': ' + (str(error) if isinstance(error, ValueError) else 'source unavailable')
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, candidates))
    rows = [row for batch, _ in results for row in batch]
    REPORT.clear()
    REPORT.update(last_cloud_run=last_run.isoformat(), checked_at=now.isoformat(),
                  candidates=len(candidates), accepted=len(rows), rejected=sum(bool(e) for _, e in results),
                  reasons=sorted(set(e for _, e in results if e)))
    print('Cloud discovery: ' + json.dumps(REPORT))
    return rows
