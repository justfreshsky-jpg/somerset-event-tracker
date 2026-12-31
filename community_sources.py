"""Reviewed community programs; bounded public pages, never social account APIs."""
import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('America/New_York')
BASE = 'https://ummahx.org'
HEDGES_FORM = ('https://docs.google.com/forms/d/e/'
               '1FAIpQLSeXhjVDgULQe2CxRB9xnW7R-Xqf9CEVwCx-M31ee5nDVTTinw/viewform')
SOURCES = [
    {'id': 'mcmc-programs', 'name': 'MCMC · public program announcements',
     'url': 'https://mcmcnj.org/GazaBookTalk'},
    {'id': 'community-discovery', 'name': 'UmmahX community programs',
     'url': BASE + '/browse/us/nj/piscataway/events'},
    {'id': 'freehaven-community', 'name': 'Masjid Freehaven · public community post',
     'url': BASE + '/snl/snl-mlpfnj'},
]
DISCOVERY_PAGES = (
    '/browse/us/nj/piscataway/events',
    '/p/muslim-center-of-middlesex-county/events',
    '/p/muslim-community-of-new-jersey-masjid/events',
)
# Public discovery can change URLs and occurrence lists. Only these reviewed
# programs are admitted; arbitrary old recurring entries are not future evidence.
PROGRAMS = {
    'Children Around The Prophet (PBUH) – Weekly MCMC Program': {
        'slug': 'event-2efskc', 'organizer': '/p/muslim-center-of-middlesex-county',
        'anchor': '2026-10-18', 'weekday': 6, 'clock': (13, 30), 'duration': 30,
        'evidence': ('children and parents', 'Starts October 18th', 'main Mussallah'),
        'city': 'Piscataway', 'venue': 'MCMC main Mussallah, 1000 Hoes Lane East',
        'note': 'For children and parents.'},
    "Taleem ul Qur'an – Tafsir Surah Maidah": {
        'slug': 'event-b7hhwt', 'organizer': '/p/muslim-center-of-middlesex-county',
        'anchor': '2026-10-07', 'weekday': 2, 'clock': (10, 30), 'duration': 90,
        'evidence': ('hosted on Zoom', 'All ladies welcome', 'In Urdu'),
        'city': '', 'venue': 'Online via Zoom · registration through organizer',
        'note': 'Ladies program in Urdu; registration required.', 'online': True},
    'Find Your Voice: Fall 2026 Friday Youth Program': {
        'slug': 'event-ps4sb0', 'organizer': '/p/muslim-center-of-middlesex-county',
        'anchor': '2026-10-16', 'weekday': 4, 'clock': (18, 0), 'duration': 120,
        'evidence': ('ages 5-14', '8 weeks starting October 16, 2026', '1000 Hoes Ln'),
        'city': 'Piscataway', 'venue': 'MCMC, 1000 Hoes Lane East',
        'note': 'Ages 5–14; registration through organizer.', 'until': '2026-12-04'},
    'Fahm-al-Quran: Word by Word': {
        'slug': 'event-gpju10', 'organizer': '/p/muslim-community-of-new-jersey-masjid',
        'anchor': '2026-10-17', 'weekday': 5, 'clock': (12, 0), 'duration': 60,
        'evidence': ('Imam Jawad Ahmed', 'Every Saturday', '12:00 PM to 1:00 PM'),
        'city': 'Fords', 'venue': 'MCNJ, 15 South 2nd Street',
        'note': 'Quran study with English explanations.'},
}


# Bind the originating profile to the program. A calendar host, a phone
# number or a substring of the venue cannot identify a mosque on its own.
HOSTS = {
    '/p/muslim-center-of-middlesex-county': ('mcmc', 'MCMC', 'Piscataway', [40.5297205, -74.4681158]),
    '/p/muslim-community-of-new-jersey-masjid': ('mcnj', 'MCNJ', 'Fords', [40.5298305, -74.3151899]),
}


def program_clock(first, minutes):
    last = first + timedelta(minutes=minutes)
    return first.strftime('%I:%M %p').lstrip('0') + '–' + last.strftime('%I:%M %p').lstrip('0')


def program_identity(row):
    """Check new and retained occurrences against the same reviewed contract."""
    rule = PROGRAMS.get(row.get('title'))
    url = row.get('url', '')
    if not rule or not re.fullmatch(re.escape(BASE) + '/event/[a-z0-9-]+', url):
        return None
    # A renamed permalink can be discovered from the organizer index, but
    # a permalink already assigned to a different program cannot switch owners.
    if any(url == BASE + '/event/' + r['slug'] and r != rule for r in PROGRAMS.values()):
        return None
    key, label, city, point = HOSTS[rule['organizer']]
    online = bool(rule.get('online'))
    day = date.fromisoformat(row['start'])
    clock = datetime.combine(day, datetime.min.time()).replace(hour=rule['clock'][0], minute=rule['clock'][1])
    if not (rule['anchor'] <= day.isoformat() <= rule.get('until','2027-01-27')
            and day.weekday() == rule['weekday'] and row['end'] == row['start']
            and row['time'] == program_clock(clock, rule['duration']) and row['tz'] == ZONE.key
            and row['kind'] == ('online' if online else 'local')
            and row['state'] == ('' if online else 'NJ') and row['city'] == ('' if online else city)
            and row['venue'] == rule['venue'] and row['coords'] == (None if online else point)
            and row.get('organizer_id', key) == key):
        return None
    return key, label if online else label + ' · ' + city


def context(body):
    match = re.search(r'<script\b[^>]*\bid=["\x27]vike_pageContext["\x27][^>]*>(.*?)</script>', body, re.S | re.I)
    if not match:
        raise ValueError('Public community page structure changed')
    data = json.loads(match[1]).get('data')
    if not isinstance(data, dict):
        raise ValueError('Public community data missing')
    return data


def stamp(value):
    value = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('Community occurrence timezone missing')
    return value.astimezone(ZONE)


def window(now):
    today = now.astimezone(ZONE).date()
    return today, today + timedelta(days=59)


def parse_program(body, url, now):
    from public_sources import event, cancelled, plain
    node = context(body).get('node')
    if not isinstance(node, dict):
        raise ValueError('Public program missing')
    text = str(node.get('body', ''))
    title = str(node.get('title', ''))
    if node.get('status') != 'published' or node.get('visibility') != 'public' or cancelled(title + ' ' + text):
        return []
    rule = PROGRAMS.get(title)
    if rule is None:
        return []  # A new program needs review; a directory date alone is insufficient.
    if node.get('related', {}).get('url') != rule['organizer'] or not all(x in text for x in rule['evidence']):
        raise ValueError('Reviewed community program facts changed')
    venue_claim = plain(text)
    others = (r'\b(?:MCNJ|Fords|15 (?:South|S) (?:Second|2nd))\b'
              if HOSTS[rule['organizer']][0] == 'mcmc'
              else r'\b(?:MCMC|Piscataway|1000 Hoes)\b')
    if (re.search(others, venue_claim, re.I)
            or re.search(r'\b(?:relocated|moved to|new (?:location|venue)|venue changed)\b', venue_claim, re.I)
            or not rule.get('online') and re.search(r'\b(?:online|virtual) only\b', venue_claim, re.I)):
        raise ValueError('Conflicting community venue')
    props = node.get('props') or {}
    if props.get('timeZone') != 'America/New_York' or props.get('scheduleStatus'):
        raise ValueError('Community schedule needs review')
    if props.get('presence') != ('online' if rule.get('online') else 'physical'):
        raise ValueError('Community meeting format changed')
    schedules = props.get('schedule')
    if not isinstance(schedules, list) or len(schedules) != 1:
        raise ValueError('Reviewed community schedule changed')
    schedule = schedules[0]
    if schedule.get('timeZone', ZONE.key) != ZONE.key:
        raise ValueError('Community schedule timezone changed')
    # UmmahX also emits a local series anchor. Accept only the exact reviewed
    # wall time with a second, explicit zone. Occurrences still require offsets.
    anchor = schedule.get('rule', {}).get('dtstart')
    hour, minute = rule['clock']
    reviewed = f"{rule['anchor']}T{hour:02d}:{minute:02d}"
    if anchor == reviewed:
        if schedule.get('timeZone') != ZONE.key:
            raise ValueError('Community series timezone missing')
    elif stamp(anchor).date().isoformat() != rule['anchor']:
        raise ValueError('Community season anchor changed')
    dates = schedule.get('dates')
    if not isinstance(dates, list):
        raise ValueError('Explicit community occurrences missing')
    today, horizon = window(now)
    # Reviewed Fall 2026 programs are not rolled into another season forever.
    horizon = min(horizon, date.fromisoformat(rule.get('until', '2027-01-27')))
    rows = {}
    for occurrence in dates:
        first = stamp(occurrence['dt'])
        if not today <= first.date() <= horizon:
            continue
        if (first.weekday() != rule['weekday'] or (first.hour, first.minute) != rule['clock']
                or occurrence.get('duration') != rule['duration']):
            raise ValueError('Community occurrence disagrees with reviewed program')
        timing = program_clock(first, rule['duration'])
        day = first.date().isoformat()
        row = event(title, day, time=timing, kind='online' if rule.get('online') else 'local',
                    state='' if rule.get('online') else 'NJ', city=rule['city'], venue=rule['venue'],
                    coords=None if rule.get('online') else list(HOSTS[rule['organizer']][3]), url=url)
        if not program_identity(row):
            raise ValueError('Community program identity changed')
        row['note'] = rule['note'] + ' Listed recurring session; confirm holiday changes with organizer.'
        rows[day] = row
    return list(rows.values())


class ProgramBatch(list):
    """A failed read and a conflicting announcement need different recovery."""
    def __init__(self):
        super().__init__()
        self.unavailable = set()
        self.disputed = set()


def discover_programs(now, read):
    # The city and organizer pages have different pagination. Keep the four
    # reviewed details reachable even when a directory's first page changes.
    candidates = {title: BASE + '/event/' + rule['slug'] for title, rule in PROGRAMS.items()}
    for path in DISCOVERY_PAGES:
        items = context(read(BASE + path)).get('events')
        if not isinstance(items, list):
            raise ValueError('Community discovery list changed')
        for item in items[:30]:
            title, path = item.get('title'), item.get('url', '')
            if title in PROGRAMS and re.fullmatch(r'/event/[a-z0-9-]+', path):
                candidates[title] = BASE + path
    results = ProgramBatch()
    for title, url in candidates.items():
        try:
            body = read(url)
            node = context(body).get('node')
            if not isinstance(node, dict):
                raise ValueError('Missing event details')
        except (OSError, ValueError, TypeError, AttributeError):
            results.unavailable.add(title)
            continue
        if node.get('title') != title:
            results.disputed.add(title)
            continue
        try:
            results.extend(parse_program(body, url, now))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            results.disputed.add(title)
    return results


def parse_hedges(body, now):
    from public_sources import event, plain, cancelled
    text = plain(body)
    heading = 'Chris Hedges Talk and book signing / Requiem for Gaza'
    if heading not in text or 'MCMC Community Development Committee / Civic Engagement' not in text:
        raise ValueError('MCMC public program announcement changed')
    if cancelled(text):
        return []
    if not all(x in text for x in ('December 12, 2026 at 8:30 pm', 'MCMC Cafeteria',
                                  'https://mcmcnj.org/GazaBookTalk')):
        raise ValueError('MCMC book talk facts changed')
    today, horizon = window(now)
    if not today <= date(2026, 12, 12) <= horizon:
        return []
    row = event('Chris Hedges: Requiem for Gaza talk and book signing', '2026-12-12', time='8:30 PM',
                city='Piscataway', venue='MCMC cafeteria, 1000 Hoes Lane East',
                coords=[40.5297205, -74.4681158], url='https://mcmcnj.org/GazaBookTalk')
    row['note'] = 'RSVP through the organizer.'
    return [row]


def parse_freehaven(body, childcare, now):
    from public_sources import event, cancelled
    node, child = context(body).get('node', {}), context(childcare).get('node', {})
    if node.get('status') != 'published' or node.get('visibility') != 'public':
        return []
    child_public = child.get('status') == 'published' and child.get('visibility') == 'public'
    if node.get('related', {}).get('url') != '/p/masjid-freehaven' or (
            child_public and child.get('related', {}).get('url') != '/p/masjid-freehaven'):
        raise ValueError('Freehaven public post identity changed')
    text, care = node.get('body', ''), child.get('body', '') if child_public else ''
    if cancelled(node.get('title', '') + ' ' + text):
        return []
    if not all(x in text for x in ('25th Anniversary Celebration', 'December 27, 2026',
                                   '3:00 PM – 7:00 PM', 'Wayne Bryant Community Center',
                                   '323 E Charleston Ave', 'Lawnside, NJ')):
        raise ValueError('Freehaven anniversary facts changed')
    today, horizon = window(now)
    if not today <= date(2026, 12, 27) <= horizon:
        return []
    row = event('Sister Clara Muhammad Sunday School 25th Anniversary Celebration', '2026-12-27',
                time='3:00 PM–7:00 PM', kind='regional', city='Lawnside',
                venue='Wayne Bryant Community Center, 323 East Charleston Avenue', url=BASE + '/snl/snl-mlpfnj')
    row['note'] = 'Tickets required. Masjid Freehaven community celebration.'
    if child_public and not cancelled(child.get('title', '') + ' ' + care):
        if not all(x in care for x in ('December 27, 2026', '2:30 PM – 7:30 PM', '280 Ashland Ave',
                                       'children ages 3–12', 'toilet-independent', 'Pre-Registration Is Required')):
            raise ValueError('Freehaven childcare facts changed')
        row['note'] += ' Separate childcare for ages 3–12 at Masjid Freehaven, 280 Ashland Ave, 2:30–7:30 PM; preregistration and toilet independence required. See organizer for details.'
    return [row]


def fetch_community(source_id, now, read):
    if source_id == 'mcmc-programs':
        return parse_hedges(read(HEDGES_FORM), now)
    if source_id == 'community-discovery':
        return discover_programs(now, read)
    if source_id == 'freehaven-community':
        return parse_freehaven(read(BASE + '/snl/snl-mlpfnj'), read(BASE + '/snl/snl-jemygs'), now)
    raise ValueError('Unknown community source')
