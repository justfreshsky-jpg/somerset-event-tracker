"""Upcoming facts from the public MCGP and CAIR-NJ event calendars."""
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

SOURCES = [
    {'id': 'mcgp-events', 'name': 'Muslim Center of Greater Princeton',
     'url': 'https://www.themuslimcenter.org/event-list'},
    {'id': 'cair-nj', 'name': 'CAIR New Jersey', 'url': 'https://cair-nj.org/events/'},
]
ZONE = ZoneInfo('America/New_York')


def mcgp_items(body):
    match = re.search(r'<script\b[^>]*id="wix-warmup-data"[^>]*>(.*?)</script>', body, re.S)
    if not match:
        raise ValueError('MCGP public calendar changed')
    # Only published event objects are considered. Account/member/CMS metadata is
    # never returned, persisted, or used as event data.
    result, recognized = [], False
    def visit(value):
        nonlocal recognized
        if isinstance(value, dict):
            if isinstance(value.get('events'), list) and 'hasMore' in value:
                recognized = True
                result.extend(value['events'])
            else:
                for item in value.values():
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    visit(json.loads(match[1]))
    if not recognized:
        raise ValueError('MCGP public event list missing')
    return result


def parse_mcgp(body, now):
    from public_sources import event, plain, cancelled
    today = now.astimezone(ZONE).date()
    rows = {}
    for item in mcgp_items(body):
        title = plain(item.get('title', ''))
        config = item.get('scheduling', {}).get('config', {})
        if item.get('status') != 0 or config.get('scheduleTbd') or cancelled(title) or re.search(r'\btest\b', title, re.I):
            continue
        if config.get('timeZoneId') != 'America/New_York':
            raise ValueError('MCGP timezone changed')
        first = datetime.fromisoformat(config['startDate'].replace('Z', '+00:00'))
        last = datetime.fromisoformat(config['endDate'].replace('Z', '+00:00'))
        if first.tzinfo is None or last.tzinfo is None:
            raise ValueError('MCGP timezone missing')
        first, last = first.astimezone(ZONE), last.astimezone(ZONE)
        if last.date() < today or first.date() > today + timedelta(days=90):
            continue
        location = plain(item.get('location', {}).get('name', ''))
        description = plain(item.get('description', ''))
        if re.search(r'2030 Old Trenton (?:Road|Rd)', location, re.I):
            city, venue = 'West Windsor', 'MCGP, 2030 Old Trenton Road'
            # Published mosque map: prayersconnect.com/mosques/84047332-...
            coords = [40.28283, -74.57026]
        elif '379 Princeton-Hightstown Road' in location and 'East Windsor' in description:
            city, venue, coords = 'East Windsor', 'DIWAN Collective, 379 Princeton-Hightstown Road, Building 2', None
        else:
            continue  # An unspecified venue never inherits the mosque's address.
        slug = item.get('slug', '')
        if not re.fullmatch(r'[a-z0-9-]+', slug):
            raise ValueError('MCGP public event link changed')
        relative = re.search(r'(?:Post[- ]|after\s+)(Isha|Maghrib|Fajr|Asr)\b', title + ' ' + description, re.I)
        timing = ('After ' + relative[1].title() + ' — confirm with organizer' if relative else
                  'Confirm time with organizer' if first.hour == first.minute == 0 else first.strftime('%I:%M %p').lstrip('0'))
        kind = 'jummah' if re.search(r'Jum[u’\x27]*ah.*Khutbah', title, re.I) else 'local'
        row = event(title, first.date().isoformat(), end=last.date().isoformat(), time=timing,
                    kind=kind, city=city, venue=venue, coords=coords,
                    url='https://www.themuslimcenter.org/event-details/' + slug)
        row['note'] = 'Check organizer registration, age limits, fees and session changes before attending.'
        if kind == 'jummah':
            row['validUntil'] = last.date().isoformat()
        # The organizer publishes both a visiting-speaker card and a series card
        # for the same Hikam session. Keep one occurrence, not an inflated count.
        key = ('hikam' if 'hikam' in title.casefold() else title.casefold(), row['start'], venue)
        rows.setdefault(key, row)
    return list(rows.values())


def parse_cair(body, now):
    from listing_sources import structured_events
    from public_sources import event, plain, cancelled
    rows = []
    for item in structured_events(body):
        if item.get('eventStatus', '').rsplit('/', 1)[-1] != 'EventScheduled' or cancelled(item['name']):
            continue
        first = datetime.fromisoformat(item['startDate'].replace('Z', '+00:00'))
        last = datetime.fromisoformat(item['endDate'].replace('Z', '+00:00'))
        if first.tzinfo is None or last.tzinfo is None:
            raise ValueError('CAIR-NJ timezone missing')
        first, last = first.astimezone(ZONE), last.astimezone(ZONE)
        if last.date() < now.astimezone(ZONE).date():
            continue
        place = item.get('location', {})
        address = place.get('address', {})
        if address.get('addressRegion') != 'NJ' or not address.get('streetAddress'):
            continue
        url = item.get('url', '')
        if not re.fullmatch(r'https://cair-nj.org/event/[a-z0-9-]+/', url):
            continue
        row = event(plain(item['name']), first.date().isoformat(), end=last.date().isoformat(),
                    time=first.strftime('%I:%M %p').lstrip('0'), kind='regional',
                    city=address['addressLocality'], venue=place.get('name', '') + ', ' + address['streetAddress'], url=url)
        row['note'] = 'Registration and admission details are on the organizer page; confirm the end time there.'
        rows.append(row)
    return rows


def fetch_calendar(source_id, now, read):
    if source_id == 'mcgp-events':
        return parse_mcgp(read(SOURCES[0]['url']), now)
    body = read(SOURCES[1]['url'])
    urls = sorted(set(re.findall(r'href="(https://cair-nj.org/event/[a-z0-9-]+/)', body)))
    if len(urls) > 40:
        raise ValueError('CAIR-NJ calendar size needs review')
    if not urls and not re.search(r'no (?:upcoming )?events', body, re.I):
        raise ValueError('CAIR-NJ event links changed')
    return [row for url in urls for row in parse_cair(read(url), now)]
