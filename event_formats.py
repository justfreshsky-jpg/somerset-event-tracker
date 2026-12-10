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
    for line in lines:
        if line == 'BEGIN:VEVENT': current = {}
        elif line == 'END:VEVENT' and current is not None:
            if not any(k in current for k in ('RRULE', 'RDATE', 'EXDATE', 'RECURRENCE-ID')): rows.append(current)
            current = None
        elif current is not None and ':' in line:
            key, value = line.split(':', 1); fields = key.split(';'); params = dict(f.split('=', 1) for f in fields[1:] if '=' in f)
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


def events(body):
    if 'BEGIN:VCALENDAR' in body[:1000]: return calendar_events(body)
    found = []
    def visit(value):
        if isinstance(value, list):
            for item in value: visit(item)
        elif isinstance(value, dict):
            types = value.get('@type', []); types = [types] if isinstance(types, str) else types
            if isinstance(types, list) and any(t in {'Event','SocialEvent','EducationEvent','BusinessEvent','ChildrensEvent','Festival','FoodEvent','MusicEvent','SportsEvent'} for t in types): found.append(value)
            for key in ('@graph','itemListElement','item','subEvent'): visit(value.get(key))
    for script in re.findall(r'<script[^>]+type=["\x27]application/ld\+json["\x27][^>]*>(.*?)</script>', body, re.S | re.I):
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
    """Resolve a string address only when it explicitly matches the approved venue."""
    place = event.get('location')
    if not isinstance(place, dict): return event
    if place.get('@type') in ('http://schema.org/VirtualLocation', 'https://schema.org/VirtualLocation'):
        return {**event, 'location': {**place, '@type': 'VirtualLocation'}}
    address = place.get('address')
    if isinstance(address, dict):
        address = dict(address)
        if isinstance(address.get('addressCountry'), dict):
            address['addressCountry'] = address['addressCountry'].get('name', '')
        if profile.get('_directory_profile') and address.get('addressLocality') == profile['city']+', '+profile['state']:
            address['addressLocality'] = profile['city']
        return {**event,'location':{**place,'address':address}}
    if not isinstance(address, str) or not profile.get('_directory_profile'): return event
    norm = address_key
    street = profile['address'].split(',')[0]
    if not all(norm(part) in norm(address) for part in (street, profile['city'], profile['state'])): return event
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
