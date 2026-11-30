"""Public national program directories; short facts only, never registration data."""
import html
import re
from datetime import datetime, timedelta
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from listing_sources import structured_events

SOURCES = [
    {'id': 'mas-chicago', 'name': 'MAS Annual Convention', 'url': 'https://masconvention.org/',
     'state': 'IL', 'tz': 'America/Chicago'},
    {'id': 'msa-national', 'name': 'MSA National', 'url': 'https://www.msanational.org/events',
     'state': '', 'tz': 'America/New_York'},
]


def instant(value):
    return datetime.fromisoformat(re.sub(r'([+-]\d{2})(\d{2})$', r'\1:\2', value.replace('Z', '+00:00')))


def parse_mas(body, url, now):
    from public_sources import event, plain
    rows = []
    text = plain(body)
    for item in structured_events(body):
        title = plain(item.get('name', ''))
        if not re.fullmatch(r'MASCON\d{2}', title):
            continue
        if item.get('eventStatus', '').rsplit('/', 1)[-1] != 'EventScheduled':
            continue
        # Registration cancellation policies do not cancel the convention.
        if re.search(r'\b(?:MASCON\d{2}|convention|this event)\b.{0,50}\b(?:cancelled|canceled|postponed|rescheduled)\b', text, re.I):
            continue
        zone = ZoneInfo('America/Chicago')
        first = instant(item['startDate'])
        last = instant(item['endDate'])
        if first.tzinfo is None or last.tzinfo is None:
            raise ValueError('MAS convention timezone missing')
        first, last = first.astimezone(zone), last.astimezone(zone)
        if first.year != 2000 + int(title[-2:]) or not 0 <= (last - first).days <= 14:
            raise ValueError('MAS convention dates disagree')
        place = item.get('location', {})
        address = place.get('address', {})
        if (place.get('name') != 'McCormick Place Convention Center'
                or address.get('addressLocality') != 'Chicago' or address.get('addressRegion') != 'IL'
                or address.get('addressCountry') != 'US' or not address.get('streetAddress')):
            raise ValueError('MAS convention venue needs review')
        today = now.astimezone(zone).date()
        if last.date() < today or first.date() > today + timedelta(days=365):
            continue
        row = event('MAS Annual Convention ' + str(first.year), first.date().isoformat(), end=last.date().isoformat(),
                    time='Confirm daily sessions with organizer', tz='America/Chicago', kind='national',
                    state='IL', city='Chicago', venue=place['name'], url=url)
        row['note'] = 'Main convention registration. Multi-day dates are not continuous session hours; check the current program.'
        rows.append(row)
    return rows


def msa_links(body, now):
    """Discover current cards only; do not reread every archived year."""
    if 'eventlist--upcoming' not in body:
        raise ValueError('MSA National event directory changed')
    links = set()
    for card in re.findall(r'<article\b[^>]*eventlist-event--upcoming[^>]*>(.*?)</article>', body, re.S):
        dates = re.findall(r'<time class="event-date" datetime="(\d{4}-\d{2}-\d{2})"', card)
        if not dates:
            raise ValueError('MSA National event date missing')
        if dates[-1] < now.astimezone(ZoneInfo('America/New_York')).date().isoformat():
            continue
        link = re.search(r'href="(/events/[a-z0-9-]+)"', card)
        if not link:
            raise ValueError('MSA National event link changed')
        links.add('https://www.msanational.org' + link[1])
    if len(links) > 40:
        raise ValueError('MSA National directory exceeds reviewed limit')
    return sorted(links)


def parse_msa(body, url, now):
    from public_sources import event, plain, cancelled
    content = re.search(r'<article\b[^>]*class="eventitem\b[^>]*>(.*?)</article>', body, re.S)
    if not content:
        raise ValueError('MSA National event page changed')
    text = plain(content[1])
    if cancelled(text):
        return []
    rows = []
    zones = {'Illinois': ('IL', 'America/Chicago'), 'New Jersey': ('NJ', 'America/New_York'),
             'New York': ('NY', 'America/New_York'), 'Virginia': ('VA', 'America/New_York'),
             'California': ('CA', 'America/Los_Angeles'), 'Maryland': ('MD', 'America/New_York'),
             'Massachusetts': ('MA', 'America/New_York')}
    for item in structured_events(body):
        if item.get('eventStatus', '').rsplit('/', 1)[-1] in {'EventCancelled', 'EventPostponed', 'EventRescheduled'}:
            continue
        title = plain(item['name']).removesuffix(' — MSA National')
        first, last = (instant(item[key]) for key in ('startDate', 'endDate'))
        visible_dates = re.findall(r'<time class="event-date" datetime="(\d{4}-\d{2}-\d{2})"', content[1])
        if not visible_dates or [first.date().isoformat(), last.date().isoformat()] != [visible_dates[0], visible_dates[-1]]:
            raise ValueError('MSA National published dates disagree')
        place = item.get('location', {})
        address = place.get('address', '')
        online = place.get('@type') == 'VirtualLocation' or re.search(r'\b(?:completely virtual|virtual .*session|online webinar)\b', text, re.I)
        if online:
            state, city, venue, zone, kind = '', '', 'Online — check organizer', 'America/New_York', 'online'
        else:
            if not isinstance(address, str) or not address.endswith('United States'):
                continue  # Countrywide campaigns without venues are not invented gatherings.
            match = re.search(r'\n([^\n,]+), ([A-Za-z ]+), \d{5}(?:-\d{4})?\nUnited States$', address)
            if not match or match[2] not in zones or not place.get('name'):
                continue
            city, (state, zone) = match[1], zones[match[2]]
            venue = plain(place['name'] + ', ' + address.splitlines()[0])
            kind = 'national' if re.search(r'\b(conference|convention|MASCON)\b', title, re.I) else 'regional'
        today = now.astimezone(ZoneInfo(zone)).date()
        if last.date() < today or first.date() > today + timedelta(days=365 if kind == 'national' else 60):
            continue
        # Squarespace's site-wide Pacific offset disagrees with the Chicago venue.
        # Preserve explicit calendar days; never convert that setting into a promised local clock time.
        row = event(title, first.date().isoformat(), end=last.date().isoformat(), time='Confirm local session times with organizer',
                    tz=zone, kind=kind, state=state, city=city, venue=venue, url=url)
        row['note'] = 'MSA National program. Check attendance eligibility, registration and local session times on the organizer page.'
        rows.append(row)
    return rows


def fetch_national(source_id, now, read):
    from public_sources import plain
    source = next(source for source in SOURCES if source['id'] == source_id)
    body = read(source['url'])
    if source_id == 'msa-national':
        return [row for url in msa_links(body, now) for row in parse_msa(read(url), url, now)]
    if re.search(r'\b(?:MASCON\d*|convention)\b.{0,50}\b(?:cancelled|canceled|postponed|rescheduled)\b', plain(body), re.I):
        return []
    links = sorted({html.unescape(urljoin(source['url'], value)) for value in
                    re.findall(r'href=["\x27]([^"\x27]+)', body, re.I)
                    if re.fullmatch(r'https://maschicagonfp\.regfox\.com/mascon\d{2}', html.unescape(value))})
    if not links or len(links) > 4:
        raise ValueError('MAS convention registration directory changed')
    return [row for url in links for row in parse_mas(read(url), url, now)]
