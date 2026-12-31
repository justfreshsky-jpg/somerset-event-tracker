"""Final checks on the complete public catalog, including retained occurrences."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import discovery
from event_formats import address_key

# Only single-zone states. Multi-zone states need the event's own reviewed zone.
ZONES = {s: zone for zone, states in {
    'America/New_York': 'CT DC DE GA MA MD ME NC NH NJ NY OH PA RI SC VA VT WV',
    'America/Los_Angeles': 'CA WA', 'America/Chicago': 'AL AR IA IL LA MN MO MS OK WI',
    'America/Denver': 'CO MT NM UT WY', 'Pacific/Honolulu': 'HI',
}.items() for s in states.split()}


# Independently reviewed campus points. A match can veto a conflicting
# pin, but it cannot supply missing coordinates or establish an identity.
CAMPUS_POINTS = {
    'ICPC Clifton': (40.8597, -74.17018),
    'ICPC Paterson': (40.91756, -74.13988),
    'ICPC Masjid Younis': (40.9323, -74.17523),
    'ICF Irvington': (37.53138, -121.95969),
    'ICF Masjid Zakariya': (37.50858, -121.9715),
    'WVMA · Los Gatos Islamic Center': (37.24066, -121.96347),
    'WVMA · Cupertino Islamic Center': (37.310932, -122.025662),
}


def clock_matches(row, zone, day):
    shown = row['time'].strip()
    if not shown:
        return False
    for h, m, half in re.findall(r'(?<!\d)(\d+):(\d+)\s*([ap]m)?', shown, re.I):
        if len(m) != 2 or int(m) >= 60 or not (1 <= int(h) <= 12 if half else 0 <= int(h) <= 23):
            return False
    for hour in re.findall(r'(?<![\d:])(\d+)\s*[ap]\.?m\b',shown,re.I):
        if not 1 <= int(hour) <= 12:
            return False
    # A zone abbreviation printed in addition to the structured zone must
    # agree. Do not invent a clock for a program announced as "after Isha".
    labels = set(re.findall(r'\b(?:[ECMP][SD]T|AK[SD]T|HST)\b', shown.upper()))
    offsets = {datetime.combine(day, datetime.min.time(), zone).replace(hour=h).tzname()
               for h in (0, 12, 23)}
    return not labels or len(labels) == 1 and labels <= offsets


def issue(row, now, campuses, campus_label):
    from cloud_discovery import US_TIMEZONES
    from community_sources import program_identity
    if not row['id'] or not row['organizer_id'] or not row['organizer'].strip() or not row['title'].strip():
        return 'identity'
    if row['status'] not in ('scheduled','rescheduled') or row['kind'] not in discovery.KINDS:
        return 'status'
    discovery.validate_public_url(row['url'])
    first, last = discovery.iso_day(row['start']), discovery.iso_day(row['end'])
    if row['tz'] not in US_TIMEZONES or ZONES.get(row['state'],row['tz']) != row['tz']:
        return 'zone'
    zone = ZoneInfo(row['tz'])
    if last < first or not clock_matches(row, zone, first):
        return 'clock'
    until = min(last, discovery.iso_day(row.get('validUntil',row['end'])))
    if until < first:
        return 'expiry'
    if row['kind'] == 'jummah' and ('validUntil' not in row or first.weekday() != 4):
        return 'friday'
    start = discovery.instant(row['verified_at'])
    expiry = discovery.instant(row['expires_at'])
    if not (start <= now < expiry <= start + timedelta(days=7)) or now.astimezone(zone).date() > until:
        return 'expiry'
    point = row.get('coords')
    if row['kind'] == 'online':
        if (row['city'] or row['state'] or point is not None or
                not re.match(r'^(?:online|virtual|zoom|webinar)\b',row['venue'],re.I)):
            return 'format'
    elif (row['state'] not in discovery.STATES or not row['city'].strip() or not row['venue'].strip()
          or re.fullmatch(r'(?:online|virtual|via zoom|zoom)',row['venue'].strip(),re.I)):
        return 'venue'
    if point is not None and (not isinstance(point,list) or len(point)!=2
            or not all(type(n) in (int,float) for n in point)
            or not 17 <= point[0] <= 72 or not -180 <= point[1] <= -64):
        return 'point'
    if row['source_id'] == 'community-discovery':
        if program_identity(row) != (row['organizer_id'],row['organizer']):
            return 'program'
    if row['source_id'] == 'daily-discovery':
        host = urlsplit(row['source_url']).hostname.removeprefix('www.')
        if host in campuses:
            if row['organizer'] != campus_label(row):
                return 'campus'
            street = address_key(row['venue'].split(',')[0])
            for (state, city, known), label in campuses[host][1].items():
                if street != known:
                    continue
                if (row['state'],address_key(row['city'])) != (state,city):
                    return 'campus'
                expected = CAMPUS_POINTS.get(label)
                if point and expected and sum((a-b)**2 for a,b in zip(expected,point)) >= .001**2:
                    return 'point'
        if row['kind']=='online' and discovery.fayetteville_event(row['url']):
            return 'format'
    return None


def screen(catalog, campuses, campus_label, cancellation_key):
    """Withhold disputed rows while unrelated organizers can still publish."""
    now = discovery.instant(catalog['generated_at'])
    sources = {s['id']:s for s in catalog['sources']}
    cancelled = {x['key'] for x in catalog.get('cancellations',[])}
    bad = {}
    groups = defaultdict(list)
    for i,row in enumerate(catalog['events']):
        source = sources[row['source_id']]
        try:
            problem = issue(row, now, campuses, campus_label)
            if problem:
                bad[i] = problem
                continue
            if cancellation_key(row, source) in cancelled:
                bad[i] = 'cancelled'
                continue
            # One event ID cannot be two occurrences. A calendar URL alone
            # never identifies an occurrence, even for the same organizer.
            key = (row['organizer_id'], ' '.join(row['title'].casefold().split()), row['start'], row['kind'])
            place = (row['state'],address_key(row['city']),address_key(row['venue']))
            facts = (key, row['end'],row['time'],row['tz'],place)
            groups['id',row['id']].append((i,facts))
            groups['facts',facts].append((i,facts))
            url = discovery.canonical_url(row['url'])
            if url != discovery.canonical_url(row.get('source_url') or source['url']) and urlsplit(url).path.strip('/'):
                groups['session',key,url,row['time']].append((i,place))
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            bad[i] = 'invalid'
    for (kind,*_), members in groups.items():
        if len(members) < 2:
            continue
        if len({fact for _,fact in members}) > 1:
            for i,_ in members:
                bad[i] = 'conflict'
        elif kind=='facts':
            for i,_ in members[1:]:
                bad.setdefault(i, 'duplicate')
    kept = []
    for i,row in enumerate(catalog['events']):
        if i not in bad:
            kept.append(row)
        elif bad[i] not in {'duplicate','cancelled'}:
            s = sources[row['source_id']]
            if s['status']=='ok':
                s.update(status='partial',message='Event evidence needs review.')
    catalog['events'] = kept
    counts = Counter(row['source_id'] for row in kept)
    for key,source in sources.items():
        source['event_count'] = counts[key]
    if 'discovery' in catalog and 'published' in catalog['discovery']:
        catalog['discovery']['published'] = counts['daily-discovery']
    return dict(Counter(bad.values()))
