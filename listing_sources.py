"""Short event facts from reviewed public community posts and listings."""
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

LISTINGS = [
    {'id': 'ummah-nj', 'name': 'Ummah public event discovery', 'url': 'https://ummahapp.io/events/city/newark-us'},
    {'id': 'mcnj-community', 'name': 'MCNJ · public community post', 'url': 'https://ummahx.org/event/event-y32xxg'},
    {'id': 'icmc-listings', 'name': 'Islamic Center of Morris County', 'url': 'https://www.eventbrite.com/o/islamic-center-of-morris-county-107861857511'},
    {'id': 'alfalah-community', 'name': 'Al Falah Center · public community post', 'url': 'https://ummahx.org/snl/snl-aahrqi'},
    {'id': 'iltdp-online', 'name': 'ILTDP · listed by UECNJ', 'url': 'https://uecnj.org/event/iltdp-informational-meeting-islamic-leadership-training-development-program/'},
]
ICMC_URLS = [
    'https://www.eventbrite.com/e/sisters-tea-halaqa-with-sr-medina-kandil-certified-life-coach-tickets-2005421243925',
    'https://www.eventbrite.com/e/read-your-favorite-surah-with-imam-adel-elmorsi-tickets-2005483449985',
    'https://www.eventbrite.com/e/quran-stories-and-lessons-with-imam-adel-elmorsi-tickets-2005483895317',
    'https://www.eventbrite.com/e/family-night-quranic-night-tickets-2005056661449',
    'https://www.eventbrite.com/e/family-night-emotional-regulation-tickets-2005057078697',
    'https://www.eventbrite.com/e/quran-circle-with-ustadh-ahmed-kandil-tickets-2005060869034',
    'https://www.eventbrite.com/e/quran-circle-with-ustadh-ahmed-kandil-tickets-2005061618275',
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
            visit(value.get('itemListElement'))
            visit(value.get('item'))
    for script in re.findall(r'<script[^>]+type=[\"\x27]application/ld\+json[\"\x27][^>]*>(.*?)</script>', body, re.S | re.I):
        visit(json.loads(script))
    if not result:
        raise ValueError('Public event listing changed')
    return result


def icmc_point(body, item, url):
    """Eventbrite puts this single event's coordinates in the page head, outside JSON-LD."""
    from source_policy import TICKET
    place = item['location']
    address = place['address']
    if (not TICKET.fullmatch(url) or item.get('url') != url or place.get('geo') is not None
            or address['addressLocality'] != 'Rockaway'
            or address['streetAddress'] != '1 Mannino Drive, Rockaway, NJ 07866'
            or address.get('postalCode', '07866') != '07866'):
        return None
    head, end, _ = body.partition('</head>')
    if not end or head.count('event:location:latitude') != 1 or head.count('event:location:longitude') != 1:
        return None
    values = dict(re.findall(r'<meta property="event:location:(latitude|longitude)" content="(-?\d{1,3}\.\d{1,10})"', head))
    if len(values) != 2:
        return None
    lat, lon = float(values['latitude']), float(values['longitude'])
    # The on-site listing must agree with both https://icmcnj.com/contactus/
    # and the NJ Office of GIS PointAddress for 1 Mannino Drive (2026-12-31).
    if (lat - 40.893714)**2 + (lon + 74.519960)**2 < .0001**2:
        return [lat, lon]
    return None


def parse_listing(body, source_id, url, now):
    from public_sources import event, plain, cancelled
    rows = []
    zone = ZoneInfo('America/New_York')
    today = now.astimezone(zone).date().isoformat()
    items = structured_events(body)
    for item in items:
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
        # Approved mosque programs belong to local venue browsing. Labeling
        # them regional routed them to the non-mosque publication gate.
        if source_id == 'icmc-listings':
            kind = 'local'
            if len(items) == 1:
                coords = icmc_point(body, item, url)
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
    if source_id == 'ummah-nj':
        return parse_ummah(read(source['url']), now)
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
        row['note'] = 'Free; registration required through the organizer post.'
        return [row]
    if source_id == 'icmc-listings':
        # Discover the organizer's newly published cards every night, in addition
        # to reviewed later dates that fall beyond Eventbrite's first page.
        index = read(source['url'])
        found = set(re.findall(r'https://www.eventbrite.com/e/[a-z0-9-]+-tickets-\d+', index))
        if not found and 'No upcoming events' not in index:
            raise ValueError('ICMC organizer discovery changed')
        # A title change can leave an older slug on the organizer index. Use the
        # reviewed canonical URL only for the exact same known ticket ID.
        canonical = {url.rsplit('-', 1)[-1]: url for url in ICMC_URLS}
        urls = sorted({canonical.get(url.rsplit('-', 1)[-1], url) for url in found} | set(ICMC_URLS))
        urls = [url for url in urls if '/jummah-prayer-' not in url]
        if len(urls) > 40:
            raise ValueError('ICMC listing count needs review')
    else:
        urls = [source['url']]
    from source_policy import RenamedTicket
    rows = []
    for url in urls:
        try:
            body = read(url)
        except RenamedTicket as change:
            if source_id != 'icmc-listings':
                raise
            url = change.ticket
            body = read(url)  # At most one rename. A second redirect stays unresolved.
            items = structured_events(body)
            if (len(items) != 1 or items[0].get('url') != url
                    or items[0].get('organizer', {}).get('name') != source['name']):
                raise ValueError('Renamed ticket identity changed')
        rows.extend(parse_listing(body, source_id, url, now))
    return rows


def parse_ummah(body, now):
    """Discover current programs from Ummah's public page, never its private API."""
    from public_sources import event, cancelled
    zone = ZoneInfo('America/New_York')
    today = now.astimezone(zone).date().isoformat()
    # Reviewed US organizations; the NJ discovery page also includes overseas programs.
    online_hosts = {'The Productive Muslim Company', 'Roots Community', 'Jamaica Muslim Center',
                    'The Preservers', 'KHALIL CENTER', 'Al-Aqsa Islamic Society', 'Masjid Omar'}
    rows = []
    for item in structured_events(body):
        if item.get('eventStatus', '').rsplit('/', 1)[-1] != 'EventScheduled' or cancelled(item['name']):
            continue
        host = item.get('organizer', {}).get('name', '')
        location = item.get('location', {})
        address = location.get('address', {})
        online = location.get('@type') == 'VirtualLocation'
        if online:
            if host not in online_hosts:
                continue
        elif address.get('addressCountry') != 'US' or address.get('addressRegion') not in {'NJ', 'NY', 'PA', 'DE', 'MD', 'DC', 'VA'}:
            continue
        url = item.get('url', '')
        if not re.fullmatch(r'https://ummahapp\.io/events/[a-f0-9-]+', url):
            continue
        first = datetime.fromisoformat(item['startDate'].replace('Z', '+00:00'))
        if first.tzinfo is None:
            continue
        first = first.astimezone(zone)
        end = str(item.get('endDate') or item['startDate'])
        last = end if re.fullmatch(r'\d{4}-\d\d-\d\d', end) else datetime.fromisoformat(end.replace('Z', '+00:00')).astimezone(zone).date().isoformat()
        if last < today or last < first.date().isoformat():
            continue
        row = event(item['name'], first.date().isoformat(), end=last,
                    time='Confirm session times with organizer', kind='online' if online else 'regional',
                    state='' if online else address['addressRegion'], city=address.get('addressLocality', ''),
                    venue='' if online else address.get('streetAddress', ''), url=url)
        row['note'] = host + ' · Listed on Ummah. Date ranges may cover a series; check individual sessions and registration.'
        rows.append(row)
    return rows
