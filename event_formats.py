"""Deterministic public event formats. No guessed dates, venues or recurrence."""
import html
import json
import re
from datetime import datetime, timedelta
from html.parser import HTMLParser
from zoneinfo import ZoneInfo


def text(value):
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', str(value))).split())


class Microdata(HTMLParser):
    def __init__(self):
        super().__init__(); self.stack = []; self.events = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs); parent = next((r['object'] for r in reversed(self.stack) if r['object'] is not None), None)
        obj = None; prop = attrs.get('itemprop', '').split()
        if 'itemscope' in attrs:
            kind = attrs.get('itemtype', '').rstrip('/').rsplit('/', 1)[-1]
            obj = {'@type': kind}
            if kind.endswith('Event'):
                self.events.append(obj)
            elif parent is not None:
                for key in prop: parent[key] = obj
        frame = {'tag': tag, 'object': obj, 'parent': parent, 'props': prop if obj is None else [], 'text': []}
        value = attrs.get('content', attrs.get('datetime', attrs.get('href', attrs.get('src'))))
        if value is not None and parent is not None and obj is None:
            for key in prop: parent[key] = value
            frame['props'] = []
        self.stack.append(frame)
        if tag in {'meta', 'link', 'img', 'input', 'br', 'hr', 'source', 'wbr'}: self.handle_endtag(tag)

    def handle_data(self, data):
        for frame in self.stack:
            if frame['props']: frame['text'].append(data)

    def handle_endtag(self, tag):
        match = next((i for i in range(len(self.stack)-1, -1, -1) if self.stack[i]['tag'] == tag), None)
        if match is None: return
        for frame in self.stack[match:]:
            if frame['parent'] is not None:
                for key in frame['props']: frame['parent'][key] = ' '.join(' '.join(frame['text']).split())
        del self.stack[match:]


def calendar_events(body):
    """Read explicit VEVENT occurrences; unsupported recurrence remains a gap."""
    lines = re.sub(r'\r?\n[ \t]', '', body).splitlines(); rows = []; current = None
    fields_used = {'SUMMARY', 'DTSTART', 'DTEND', 'LOCATION', 'URL', 'DESCRIPTION',
                   'STATUS', 'RRULE', 'RDATE', 'EXDATE', 'RECURRENCE-ID'}
    alarm = False
    for line in lines:
        if line == 'BEGIN:VEVENT':
            current = {}
            alarm = False
        elif line == 'BEGIN:VALARM': alarm = True
        elif line == 'END:VALARM': alarm = False
        elif line == 'END:VEVENT' and current is not None:
            if not alarm and not any(k in current for k in ('RRULE', 'RDATE', 'EXDATE', 'RECURRENCE-ID')): rows.append(current)
            current = None
        elif current is not None and not alarm and ':' in line:
            key, value = line.split(':', 1); fields = key.split(';'); params = dict(f.split('=', 1) for f in fields[1:] if '=' in f)
            if fields[0] not in fields_used: continue
            if fields[0] in current: current['_duplicate'] = True
            current[fields[0]] = (value, params)
    result = []
    for row in rows:
        if row.get('_duplicate') or any(k not in row for k in ('SUMMARY', 'DTSTART', 'LOCATION')): continue
        def scalar(key): return row.get(key, ('', {}))[0].replace('\\n', ' ').replace('\\,', ',').replace('\\;', ';').replace('\\\\', '\\')
        def stamp(key):
            raw, params = row[key]
            if re.fullmatch(r'\d{8}', raw): return datetime.strptime(raw, '%Y%m%d').date().isoformat()
            value = datetime.strptime(raw, '%Y%m%dT%H%M%SZ' if raw.endswith('Z') else '%Y%m%dT%H%M%S')
            if not raw.endswith('Z') and 'TZID' not in params: raise ValueError('Calendar timezone missing')
            zone = ZoneInfo('UTC' if raw.endswith('Z') else params['TZID'].strip('"'))
            if value.replace(tzinfo=zone, fold=0).utcoffset() != value.replace(tzinfo=zone, fold=1).utcoffset(): raise ValueError('Ambiguous calendar time')
            return value.replace(tzinfo=zone).isoformat()
        try:
            first = stamp('DTSTART'); last = stamp('DTEND') if 'DTEND' in row else first
            if len(last) == 10 and 'DTEND' in row: last = (datetime.fromisoformat(last)-timedelta(days=1)).date().isoformat()
        except (ValueError, KeyError): continue
        status = scalar('STATUS')
        if status not in ('', 'CONFIRMED', 'CANCELLED'): continue
        location = scalar('LOCATION').strip()
        place = ({'@type': 'VirtualLocation'} if location.casefold() in ('online', 'virtual', 'zoom', 'webinar')
                 else {'@type': 'Place', 'address': location})
        result.append({'@type':'Event','name':scalar('SUMMARY'),'startDate':first,'endDate':last,
                       'location':place,'url':scalar('URL'),
                       'description':scalar('DESCRIPTION'),'eventStatus':'https://schema.org/EventCancelled' if status=='CANCELLED' else 'https://schema.org/EventScheduled'})
    return result


EVENT_TYPES = {'Event', 'SocialEvent', 'EducationEvent', 'BusinessEvent', 'ChildrensEvent',
               'Festival', 'FoodEvent', 'MusicEvent', 'SportsEvent', 'CourseInstance',
               'ExhibitionEvent', 'LiteraryEvent', 'ScreeningEvent', 'TheaterEvent',
               'VisualArtsEvent', 'DanceEvent', 'ComedyEvent', 'Hackathon'}
JSON_LD = re.compile(r"""<script\b[^>]*\stype\s*=\s*(?:"application/ld\+json(?:;[^"]*)?"|'application/ld\+json(?:;[^']*)?'|application/ld\+json(?=[\s>]))[^>]*>(.*?)</script\s*>""", re.S | re.I)


def events(body):
    if 'BEGIN:VCALENDAR' in body[:1000]: return calendar_events(body)
    found = []
    def visit(value):
        if isinstance(value, list):
            for item in value: visit(item)
        elif isinstance(value, dict):
            types = value.get('@type', []); types = [types] if isinstance(types, str) else types
            if isinstance(types, list) and any(isinstance(t, str) and re.sub(r'^https?://schema\.org/', '', t) in EVENT_TYPES for t in types):
                found.append(value)
            for key in ('@graph','itemListElement','item','subEvent','mainEntity'): visit(value.get(key))
    for script in JSON_LD.findall(body):
        try: visit(json.loads(script))
        except (ValueError, TypeError): continue
    parser = Microdata(); parser.feed(body); found.extend(parser.events)
    # Equivalent representations must not count as conflicting separate events.
    unique = {}; result = []
    for item in found:
        key = json.dumps(item, sort_keys=True)
        if key not in unique: unique[key] = True; result.append(dict(item))
    return result


def address_key(value):
    normalized = ' '.join(re.findall(r'\w+', value.casefold()))
    for word, short in [('north','n'),('south','s'),('east','e'),('west','w'),('street','st'),('road','rd'),('avenue','ave'),('boulevard','blvd'),('parkway','pkwy'),('drive','dr'),('lane','ln')]:
        normalized = re.sub(r'\b'+word+r'\b',short,normalized)
    return normalized


def normalize_location(event, profile):
    """Use another campus only with a unique, full organizer-issued postal address."""
    primary = _at_venue(event, profile)
    campuses = profile.get('_campuses')
    if primary is not event or not campuses:
        return primary
    place = event.get('location')
    address = place.get('address') if isinstance(place, dict) else place
    if not isinstance(address, str) or not re.search(r'\b\d{5}(?:-\d{4})?(?:,?\s+(?:US|USA|United States))?$', address):
        return event
    matches = []
    for campus in campuses:
        matched = _at_venue(event, campus)
        if matched is not event:
            matches.append((matched, campus))
    if len(matches) != 1:
        return event
    matched, campus = matches[0]
    location = matched['location']
    if 'geo' in location:
        return event
    lat, lon = campus['coords']
    return {**matched, 'location': {**location, 'geo': {'latitude': lat, 'longitude': lon}}}


def _at_venue(event, profile):
    """Resolve a string address only when it explicitly matches the approved venue."""
    from directory_discovery import STATES, state_code
    place = event.get('location')
    if isinstance(place, str):
        place = {'@type': 'Place', 'address': place}
    if not isinstance(place, dict): return event
    if place.get('@type') in ('http://schema.org/VirtualLocation', 'https://schema.org/VirtualLocation'):
        return {**event, 'location': {**place, '@type': 'VirtualLocation'}}
    address = place.get('address')
    if isinstance(address, dict):
        address = dict(address)
        if isinstance(address.get('addressCountry'), dict):
            address['addressCountry'] = address['addressCountry'].get('name', '')
        if profile.get('_directory_profile'):
            if address.get('addressLocality') == profile['city']+', '+profile['state']:
                address['addressLocality'] = profile['city']
            region = state_code(str(address.get('addressRegion', '')))
            if region:
                address['addressRegion'] = region
            street = address_key(profile['address'].split(',')[0])
            if ('addressCountry' not in address and street[:1].isdigit()
                    and address_key(str(address.get('streetAddress', ''))) == street
                    and address.get('addressLocality') == profile['city'] and region == profile['state']):
                address['addressCountry'] = 'US'
        return {**event,'location':{**place,'address':address}}
    if not isinstance(address, str) or not profile.get('_directory_profile'): return event
    norm = address_key
    street = profile['address'].split(',')[0]
    if not street[:1].isdigit() or profile['state'] not in STATES or not profile['city']: return event
    # Match the full address, including a spelled-out state. A substring such as
    # "12 Main" in "112 Main" must never place an event at the approved mosque.
    supplied = norm(address)
    name = norm(profile.get('name', ''))
    label, comma, remainder = address.partition(',')
    # Calendars often prefix the full postal address with a hall name or
    # acronym. Strip one non-address label only. The complete street, town,
    # state and any supplied ZIP must still pass the same comparison below.
    if (comma and re.fullmatch(r"[^\W\d_](?:[^\W\d_]|[ .()'’&-]){0,95}", label.strip())
            and not re.search(r'\b(?:not|except|instead|moved|formerly|or|online|virtual|zoom|cancelled|canceled)\b', label, re.I)
            and remainder.strip()[:1].isdigit()):
        supplied = norm(remainder)
    elif name and supplied.startswith(name + ' '):
        supplied = supplied[len(name)+1:]
    base = norm(street + ' ' + profile['city'])
    for region in (profile['state'], STATES[profile['state']]):
        match = re.fullmatch(re.escape(base + ' ' + norm(region)) + r'(?: (\d{5})(?: \d{4})?)?(?: us| usa| united states(?: of america)?)?', supplied)
        if match: break
    if not match: return event
    zipcode = re.search(r'\b\d{5}\b', profile['address'][len(street):])
    if zipcode and match[1] and match[1] != zipcode[0]: return event
    return {**event,'location':{**place,'address':{'streetAddress':street,'addressLocality':profile['city'],'addressRegion':profile['state'],'addressCountry':'US'}}}


def text_events(body, profile):
    """Explicit dated heading sections at the verified mosque, never footer dates."""
    if not profile or not profile.get('_directory_profile'): return []
    clean = re.sub(r'<(script|style|template)\b[^>]*>.*?</\1>', '', body, flags=re.S|re.I)
    norm = lambda s: ' '.join(re.findall(r'\w+', s.casefold()))
    street = profile['address'].split(',')[0]
    if not street[:1].isdigit() or not all(norm(v) in norm(text(clean)) for v in (street, profile['city'], profile['state'])): return []
    headings = list(re.finditer(r'<h([12])\b[^>]*>(.*?)</h\1>', clean, re.S|re.I)); result = []
    for index, heading in enumerate(headings):
        title = text(heading[2])
        if not 5 <= len(title) <= 160 or not re.search(r'\b(program|conference|workshop|lecture|family night|iftar|fundraiser|festival|gathering)\b',title,re.I): continue
        section = text(clean[heading.end():headings[index+1].start() if index+1<len(headings) else heading.end()+6000])
        if len(section)>4000 or re.search(r'\b(cancelled|canceled|postponed|rescheduled)\b',section,re.I): continue
        if not re.search(r'\b(?:(?:at|in) the (?:masjid|mosque)|the (?:masjid|mosque) will be holding)\b',section,re.I): continue
        dates = list(dict.fromkeys(re.findall(r'\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+20\d{2}\b',section,re.I)))
        if len(dates)!=1: continue
        try: day=datetime.strptime(dates[0].replace(',',''),'%B %d %Y').date().isoformat()
        except ValueError: continue
        result.append({'@type':'Event','name':title,'startDate':day,'endDate':day,'description':section,
                       'location':{'@type':'Place','address':{'streetAddress':street,'addressLocality':profile['city'],'addressRegion':profile['state'],'addressCountry':'US'}},
                       'eventStatus':'https://schema.org/EventScheduled'})
    return result
