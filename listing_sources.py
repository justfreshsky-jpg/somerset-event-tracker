"""Short event facts from reviewed public community posts and listings."""
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

LISTINGS = [
    {'id': 'mcnj-community', 'name': 'MCNJ · public community post', 'url': 'https://ummahx.org/event/event-y32xxg'},
    {'id': 'icmc-listings', 'name': 'Islamic Center of Morris County', 'url': 'https://www.eventbrite.com/o/islamic-center-of-morris-county-107861857511'},
    {'id': 'alfalah-community', 'name': 'Al Falah Center · public community post', 'url': 'https://ummahx.org/snl/snl-aahrqi'},
    {'id': 'iltdp-online', 'name': 'ILTDP · listed by UECNJ', 'url': 'https://uecnj.org/event/iltdp-informational-meeting-islamic-leadership-training-development-program/'},
]
ICMC_URLS = [
    'https://www.eventbrite.com/e/sisters-tea-halaqa-with-sr-medina-kandil-certified-life-coach-tickets-2005421243925',
    'https://www.eventbrite.com/e/read-your-favorite-surah-with-imam-adel-elmorsi-tickets-2005483449985',
    'https://www.eventbrite.com/e/quran-stories-and-lessons-with-imam-adel-elmorsi-tickets-2005483895317',
]


def structured_events(body):
    result = []
    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if value.get('@type') in ('Event', 'SocialEvent', 'EducationEvent'):
                result.append(value)
            visit(value.get('@graph'))
    for script in re.findall(r'<script[^>]+type=[\"\x27]application/ld\+json[\"\x27][^>]*>(.*?)</script>', body, re.S | re.I):
        visit(json.loads(script))
    if not result:
        raise ValueError('Public event listing changed')
    return result


def parse_listing(body, source_id, url, now):
    from public_sources import event, plain, cancelled
    rows = []
    zone = ZoneInfo('America/New_York')
    today = now.astimezone(zone).date().isoformat()
    for item in structured_events(body):
        if item.get('eventStatus', '').rsplit('/', 1)[-1] != 'EventScheduled' or cancelled(item['name']):
            continue
        first = datetime.fromisoformat(item['startDate'].replace('Z', '+00:00'))
        last = datetime.fromisoformat(item['endDate'].replace('Z', '+00:00'))
        if first.tzinfo is None or last.tzinfo is None:
            raise ValueError('Public event timezone missing')
        first, last = first.astimezone(zone), last.astimezone(zone)
        if last.date().isoformat() < today:
            continue
        timing = first.strftime('%I:%M %p').lstrip('0')
        place = item.get('location', {})
        address = place.get('address', {})
        city, venue, coords, kind = address.get('addressLocality', ''), address.get('streetAddress', ''), None, 'regional'
        dates = [first.date().isoformat()]
        if source_id == 'iltdp-online':
            # The publisher's generic schema says offline; its event text explicitly says Zoom.
            if 'Location: Online via Zoom' not in plain(body):
                raise ValueError('Online venue changed')
            city, venue, kind = '', 'Online via Zoom · registration required', 'online'
        else:
            if address.get('addressRegion') != 'NJ' or address.get('addressCountry') != 'US' or not city or not venue:
                raise ValueError('Public event venue needs review')
        if source_id == 'icmc-listings' and item.get('organizer', {}).get('name') != 'Islamic Center of Morris County':
            raise ValueError('Public event organizer changed')
        if source_id == 'mcnj-community':
            if 'Sundays after Maghrib at MCNJ' not in item.get('description', '') or '15 S 2nd St' not in venue:
                raise ValueError('MCNJ program changed')
            geo = place.get('geo', {})
            coords = [float(geo['latitude']), float(geo['longitude'])]
            kind, timing = 'local', 'After Maghrib — confirm with organizer'
            # Publish only explicitly listed occurrences in the reviewed 2026 season.
            if not re.search(r'"dt":"2026-', body) and today <= '2026-12-27':
                raise ValueError('MCNJ occurrence list changed')
            dates = sorted({datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(zone).date().isoformat()
                            for value in re.findall(r'"dt":"(2026-[^"]+)"', body)})
            dates = [value for value in dates if today <= value <= '2026-12-27']
        for day in dates:
            row = event(item['name'], day, end=day if source_id == 'mcnj-community' else last.date().isoformat(),
                        time=timing, kind=kind, city=city, venue=venue, coords=coords, url=url)
            rows.append(row)
    return rows


def fetch_listing(source_id, now, read):
    from public_sources import event, plain, cancelled
    source = next(s for s in LISTINGS if s['id'] == source_id)
    if source_id == 'alfalah-community':
        body = plain(read(source['url']))
        heading = 'AN EVENING OF REFLECTION WITH IMAM SIRAJ WAHHAJ'
        if heading not in body:
            raise ValueError('Al Falah community post changed')
        section = body.rsplit(heading, 1)[1].split('Board of Trustees', 1)[0]
        if cancelled(section):
            return []
        if not all(value in section for value in ('November 29, 2026', '2:30 PM', '881 RTE 206, Bridgewater, NJ')):
            raise ValueError('Al Falah event facts changed')
        if now.astimezone(ZoneInfo('America/New_York')).date().isoformat() > '2026-11-29':
            return []
        row = event('Evening of Reflection with Imam Siraj Wahhaj', '2026-11-29', time='2:30 PM',
                    kind='regional', city='Bridgewater', venue='Al Falah Center, 881 Route 206', url=source['url'])
        row['note'] = 'Free; registration required through the organizer post. Venue distance not yet mapped.'
        return [row]
    urls = ICMC_URLS if source_id == 'icmc-listings' else [source['url']]
    return [row for url in urls for row in parse_listing(read(url), source_id, url, now)]
