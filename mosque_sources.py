"""Dated mosque calendars and a finite set of reviewed community posts."""
import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('America/New_York')
SOURCES = [
    {'id': 'darulislah', 'name': 'Darul Islah', 'url': 'https://www.darulislah.org/events/'},
    {'id': 'alwali-events', 'name': 'Masjid Al-Wali · public community posts',
     'url': 'https://ummahx.org/p/masjid-al-wali/events'},
]
DARUL_API = 'https://www.darulislah.org/wp-json/tribe/events/v1/events'
# Review caps prevent an old platform recurrence from becoming a new season.
# Dates must still be present in the current public post on every successful check.
ALWALI = {
    'event-ko7lii': {'title': 'Study Group & Free Tutoring for Grades 6-12',
                   'through': '2027-01-03', 'weekday': 6, 'clock': (13, 30),
                   'evidence': ('2026/2027 school year', 'Sundays from 1:30 PM to 2:30 PM'),
                   'note': 'Grades 6–12; free; sign-up requested. Confirm holiday sessions with the organizer.'},
    'al-wali-breakfast-club-sunday-mornings': {
        'title': 'Al-Wali Breakfast Club: Sunday Mornings', 'through': '2026-12-20',
        'weekday': 6, 'clock': (0, 0), 'evidence': ('after Fajr prayers on Sundays',),
        'note': 'The post gives a prayer-relative start; confirm the gathering before travelling.'},
    'chai-chat-with-imam-jawad': {'title': 'Chai Chat with Imam Jawad',
                               'through': '2026-12-31', 'weekday': 3, 'clock': (19, 0),
                               'evidence': ('Brothers only.',),
                               'note': 'Brothers only; confirm the session and end time with the organizer.'},
}


def clock(value):
    return value.strftime('%I:%M %p').lstrip('0')


def parse_darul(feed, now):
    from public_sources import event, plain, cancelled
    if not isinstance(feed, dict) or not isinstance(feed.get('events'), list):
        raise ValueError('Darul Islah calendar changed')
    today = now.astimezone(ZONE).date()
    horizon = today + timedelta(days=60)
    rows = []
    for item in feed['events']:
        title = plain(str(item.get('title', '')))
        if item.get('status') != 'publish' or cancelled(title):
            continue
        if re.search(r'\bjum(?:ma|ua|a)h?\b', title, re.I):
            continue  # The calendar window does not establish individual khutbah times.
        if item.get('is_virtual'):
            continue  # No reviewed online venue in this mosque calendar yet.
        url = item.get('url', '')
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.hostname != 'www.darulislah.org' or not parsed.path.startswith('/events/'):
            raise ValueError('Darul Islah event destination changed')
        if item.get('timezone') != 'America/New_York':
            raise ValueError('Darul Islah event timezone changed')
        # The API's timezone_abbr can say EDT during winter. The IANA zone is authoritative.
        first = datetime.fromisoformat(item['start_date'])
        last = datetime.fromisoformat(item['end_date'])
        first = first.replace(tzinfo=ZONE) if first.tzinfo is None else first.astimezone(ZONE)
        last = last.replace(tzinfo=ZONE) if last.tzinfo is None else last.astimezone(ZONE)
        if last < first:
            raise ValueError('Darul Islah event end precedes start')
        if last.date() < today or first.date() > horizon:
            continue
        timing = 'All day — confirm with organizer' if item.get('all_day') else clock(first) + '–' + clock(last)
        note = ''
        relative = re.search(r'\b(?:Post|After)\s+(Maghrib|Isha|Fajr|Asr)\b', title, re.I)
        if relative:
            timing = 'After ' + relative[1] + ' — confirm with organizer'
            note = 'The program names a prayer-relative start; the calendar clock may differ.'
        elif title.casefold() == 'journey through the hadith' and last - first > timedelta(hours=8):
            timing = clock(first) + ' — confirm end time'
            note = 'The calendar lists an unusually long session; its end time needs organizer confirmation.'
        place = item.get('venue') or {}
        if not isinstance(place, dict):
            raise ValueError('Darul Islah venue changed')
        city = place.get('city') or 'Teaneck'
        if place and place.get('stateprovince', place.get('state', 'NJ')) not in ('NJ', 'New Jersey'):
            continue
        venue = ', '.join(str(value) for value in (place.get('venue'), place.get('address')) if value)
        if not venue:
            venue = 'Confirm event venue with Darul Islah'
            note += (' ' if note else '') + 'The calendar omits an event venue; the organizer is based in Teaneck.'
        row = event(title, first.date().isoformat(), end=last.date().isoformat(), time=timing,
                    kind='regional', city=city, venue=venue, url=url, event_id='di-' + str(item['id']))
        if note:
            row['note'] = note
        rows.append(row)
    return rows


def parse_alwali(body, slug, now):
    from public_sources import event, cancelled
    from listing_sources import structured_events
    reviewed = ALWALI[slug]
    match = re.search(r'<script\b[^>]*\bid=["\x27]vike_pageContext["\x27][^>]*>(.*?)</script>', body, re.S)
    if not match:
        raise ValueError('Al-Wali community post changed')
    node = json.loads(match[1])['data']['node']
    if node.get('visibility') != 'public' or node.get('status') != 'published':
        return []
    if node.get('related', {}).get('url') != '/p/masjid-al-wali':
        raise ValueError('Al-Wali community organizer changed')
    props = node.get('props', {})
    if (cancelled(node.get('title', '')) or cancelled(node.get('body', ''))
            or cancelled(str(props.get('scheduleStatus', '')))):
        return []
    if node.get('title') != reviewed['title'] or not all(value in node.get('body', '') for value in reviewed['evidence']):
        raise ValueError('Al-Wali reviewed program changed')
    items = [item for item in structured_events(body) if item.get('name') == reviewed['title']]
    if len(items) != 1:
        raise ValueError('Al-Wali structured event changed')
    item = items[0]
    if item.get('eventStatus', '').rsplit('/', 1)[-1] != 'EventScheduled':
        return []
    place = item.get('location', {})
    address = place.get('address', {})
    if (place.get('name') != 'Masjid Al-Wali' or address.get('addressLocality') != 'Edison'
            or address.get('addressRegion') != 'NJ' or address.get('addressCountry') != 'US'
            or not re.match(r'^10 Olsen (?:Ave|Avenue)\b', address.get('streetAddress', ''))):
        raise ValueError('Al-Wali reviewed venue changed')
    schedules = props.get('schedule')
    if not isinstance(schedules, list) or not schedules:
        raise ValueError('Al-Wali occurrence list changed')
    today = now.astimezone(ZONE).date().isoformat()
    rows = {}
    for schedule in schedules:
        dates = schedule.get('dates')
        if not isinstance(dates, list):
            raise ValueError('Al-Wali occurrence dates changed')
        for occurrence in dates:
            stamp = datetime.fromisoformat(occurrence['dt'].replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                raise ValueError('Al-Wali occurrence timezone missing')
            local = stamp.astimezone(ZONE)
            day = local.date().isoformat()
            if not max(today, '2026-11-29') <= day <= reviewed['through']:
                continue
            if local.weekday() != reviewed['weekday'] or (local.hour, local.minute) != reviewed['clock']:
                raise ValueError('Al-Wali occurrence conflicts with reviewed program')
            if slug == 'al-wali-breakfast-club-sunday-mornings':
                timing = 'After Fajr — confirm with organizer'
            elif slug == 'event-ko7lii':
                if occurrence.get('duration') != 60:
                    raise ValueError('Al-Wali tutoring duration changed')
                timing = clock(local) + '–' + clock(local + timedelta(minutes=60))
            else:
                timing = clock(local) + ' — confirm end time'
            row = event(reviewed['title'], day, time=timing, city='Edison',
                        venue='Masjid Al-Wali, 10 Olsen Avenue', coords=[40.56625, -74.39072],
                        url='https://ummahx.org/event/' + slug)
            row['note'] = reviewed['note']
            rows[day] = row
    return [rows[day] for day in sorted(rows)]


def fetch_mosque(source_id, now, read):
    if source_id == 'alwali-events':
        today = now.astimezone(ZONE).date().isoformat()
        active = [slug for slug, program in ALWALI.items() if today <= program['through']]
        if not active:
            raise ValueError('Al-Wali programs need review')
        return [row for slug in active for row in parse_alwali(read('https://ummahx.org/event/' + slug), slug, now)]
    if source_id != 'darulislah':
        raise ValueError('Unknown mosque source')
    today = now.astimezone(ZONE).date()
    query = {'start_date': today.isoformat(), 'end_date': (today + timedelta(days=60)).isoformat(),
             'per_page': 50, 'page': 1}
    first = json.loads(read(DARUL_API + '?' + urlencode(query)))
    pages, total = first.get('total_pages'), first.get('total')
    if type(pages) is not int or type(total) is not int or not 0 <= pages <= 4 or total < 0:
        raise ValueError('Darul Islah calendar pagination changed')
    feeds = [first]
    for page in range(2, pages + 1):
        query['page'] = page
        feed = json.loads(read(DARUL_API + '?' + urlencode(query)))
        if feed.get('total') != total or feed.get('total_pages') != pages:
            raise ValueError('Darul Islah calendar changed during pagination')
        feeds.append(feed)
    if sum(len(feed.get('events', [])) for feed in feeds) != total:
        raise ValueError('Darul Islah calendar snapshot incomplete')
    rows = [row for feed in feeds for row in parse_darul(feed, now)]
    if len({row['id'] for row in rows}) != len(rows):
        raise ValueError('Darul Islah calendar repeats a page')
    return rows
