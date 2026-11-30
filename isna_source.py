"""Read the public event list embedded in ISNA's current website asset.

No JavaScript execution: accept only the site's literal event-card fields.
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

URL = 'https://isna.net/upcoming-events'


def parse_isna(bundle, now):
    from public_sources import event
    match = re.search(r'UpcomingEventsList:\[(.*?)\]\},[A-Za-z_$]', bundle, re.S)
    if not match:
        raise ValueError('ISNA event directory changed')
    cards = re.findall(r'\{buttons:`More Details`,buttonsUrl:`([^`]+)`,image:`[^`]*`,alt:`([^`]+)`,list:\[([^\]]*)\]\}', match[1])
    if not cards or len(cards) > 60:
        raise ValueError('ISNA event cards changed')
    rows = []
    zones = {'IN': 'America/Indiana/Indianapolis', 'CA': 'America/Los_Angeles', 'GA': 'America/New_York'}
    for path, title, literals in cards:
        if not re.fullmatch(r'[a-z0-9-]+', path) or '${' in title + literals:
            raise ValueError('ISNA event fields are not literal facts')
        lines = re.findall(r'`([^`]+)`', literals)
        dates = next((line for line in lines if line.startswith('Date:')), '')
        date = re.fullmatch(r'Date: ([A-Za-z]+) (\d{1,2})(?:\s*[-–&]\s*(\d{1,2}))?, (\d{4}),?\s*', dates)
        if not date:
            raise ValueError('ISNA full date missing')
        month, day, last, year = date.groups()
        first = datetime.strptime(f'{month[:3]} {day} {year}', '%b %d %Y').date()
        end = first.replace(day=int(last or day))
        address = next((line for line in lines if re.search(r', (?:IN|CA|GA) \d{5}', line)), '')
        place = re.search(r'(?:, |\. )([^,.]+), (IN|CA|GA) \d{5}', address)
        if not place or end < first:
            raise ValueError('ISNA venue or date range changed')
        city, state = place[1], place[2]
        # The current Tampa card gives a Georgia venue: do not choose one for it.
        if path == 'tampa-matrimonial' and state != 'FL':
            continue
        zone = zones[state]
        today = now.astimezone(ZoneInfo(zone)).date()
        if end < today or first > today + timedelta(days=365):
            continue
        venue = next((re.sub(r'^(?:Event )?Venue: ', '', line) for line in lines if 'Venue:' in line), '')
        if not venue:
            venue = next((line for line in lines if 'Islamic Center' in line), '')
        if not venue:
            raise ValueError('ISNA venue name missing')
        time = next((line[6:] for line in lines if line.startswith('Time: ')), 'Time unconfirmed — check organizer')
        rows.append(event(title, first.isoformat(), end=end.isoformat(), time=time, tz=zone,
                          kind='national' if 'Forum' in title or 'Convention' in title else 'regional',
                          state=state, city=city, venue=venue + ', ' + re.sub(r'^Address: ', '', address).strip('()'),
                          url='https://isna.net/upcoming-events/' + path))
    return rows


def fetch_isna(now, read):
    page = read(URL)
    assets = re.findall(r'<script\b[^>]*\bsrc="(/assets/index-[A-Za-z0-9_-]+\.js)"', page)
    if len(assets) != 1:
        raise ValueError('ISNA public asset changed')
    return parse_isna(read('https://isna.net' + assets[0]), now)
