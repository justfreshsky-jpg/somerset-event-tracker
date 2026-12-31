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
        obj = None; prop = (attrs.get('itemprop') or '').split()
        if 'itemscope' in attrs:
            kind = (attrs.get('itemtype') or '').rstrip('/').rsplit('/', 1)[-1]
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


CALENDAR_FIELDS = {'SUMMARY', 'DTSTART', 'DTEND', 'LOCATION', 'URL', 'DESCRIPTION',
                   'STATUS', 'CLASS', 'ORGANIZER', 'RRULE', 'RDATE', 'EXDATE', 'RECURRENCE-ID'}


def calendar_events(body):
    """Read explicit VEVENT occurrences; unsupported recurrence remains a gap."""
    lines = re.sub(r'\r?\n[ \t]', '', body).splitlines(); rows = []; current = None
    if any(line.strip().upper() == 'METHOD:CANCEL' for line in lines):
        return []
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
            fields[0] = fields[0].strip().upper()
            if fields[0] not in CALENDAR_FIELDS: continue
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
        if 'CLASS' in row and scalar('CLASS').upper() != 'PUBLIC': continue
        # Use the display name only, never publish or store organizer contacts.
        author = row.get('ORGANIZER', ('', {}))[1].get('CN','').strip('"')
        status = scalar('STATUS')
        if status not in ('', 'CONFIRMED', 'CANCELLED'): continue
        location = scalar('LOCATION').strip()
        place = ({'@type': 'VirtualLocation'} if location.casefold() in ('online', 'virtual', 'zoom', 'webinar')
                 else {'@type': 'Place', 'address': location})
        result.append({'@type':'Event','name':scalar('SUMMARY'),'startDate':first,'endDate':last,
                       'location':place,'url':scalar('URL'), 'organizer':author,
                       'description':scalar('DESCRIPTION'),'eventStatus':'https://schema.org/EventCancelled' if status=='CANCELLED' else 'https://schema.org/EventScheduled'})
    return result


EVENT_TYPES = {'Event', 'SocialEvent', 'EducationEvent', 'BusinessEvent', 'ChildrensEvent',
               'Festival', 'FoodEvent', 'MusicEvent', 'SportsEvent', 'CourseInstance',
               'ExhibitionEvent', 'LiteraryEvent', 'ScreeningEvent', 'TheaterEvent',
               'VisualArtsEvent', 'DanceEvent', 'ComedyEvent', 'Hackathon'}
JSON_LD = re.compile(r"""<script\b[^>]*\stype\s*=\s*(?:"application/ld\+json(?:;[^"]*)?"|'application/ld\+json(?:;[^']*)?'|application/ld\+json(?=[\s>]))[^>]*>(.*?)</script\s*>""", re.S | re.I)


def events(body, *, page_url=None):
    if 'BEGIN:VCALENDAR' in body[:1000]: return calendar_events(body)
    found = []

    def local_id(value):
        if not isinstance(value, str):
            return None
        if page_url and value.startswith(page_url + '#'):
            value = value[len(page_url):]
        return value if re.fullmatch(r'#[A-Za-z0-9_.:-]{1,128}', value) else None

    def graph_places(graph):
        # Count every definition in this scope, even within an unsupported
        # wrapper. Bare ID references never count and subgraphs stand alone.
        places = {}
        todo = [graph]
        while todo:
            node = todo.pop()
            if isinstance(node, list):
                todo.extend(node)
            elif isinstance(node, dict):
                key = local_id(node.get('@id'))
                if key and len(node) > 1:
                    places[key] = node if key not in places else None
                todo.extend(v for k, v in node.items() if k != '@graph')
        return places

    def visit(value, places):
        if isinstance(value, list):
            for item in value:
                visit(item, places)
        elif isinstance(value, dict):
            types = value.get('@type', [])
            types = [types] if isinstance(types, str) else types
            if isinstance(types, list) and any(isinstance(t, str) and re.sub(r'^https?://schema\.org/', '', t) in EVENT_TYPES for t in types):
                loc = value.get('location')
                if isinstance(loc, dict) and set(loc) == {'@id'}:
                    place = places.get(local_id(loc['@id']))
                    if place and place.get('@type') == 'Place':
                        value = dict(value, location={k: place[k] for k in ('name','address','geo','@type') if k in place})
                found.append(value)
            # Resolve only unique definitions from this graph. Each nested
            # graph starts empty, even if its parent uses the same fragment.
            if '@graph' in value:
                graph = value['@graph']
                visit(graph, graph_places(graph))
            for key in ('itemListElement','item','subEvent','mainEntity','event','events'):
                if key in value:
                    visit(value[key], places)
    for script in JSON_LD.findall(body):
        try:
            visit(json.loads(script), {})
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
    if isinstance(place, list) and len(place) == 1:
        place = place[0]
        event = {**event, 'location': place}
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
            # An exact approved street and ZIP can complete missing city/state.
            # Never replace an explicitly different locality, ZIP or country.
            zipcode = re.search(r'\b(\d{5})\b', profile['address'].partition(',')[2])
            postal = str(address.get('postalCode', '')).strip()
            same_street = (street[:1].isdigit() and len(street) >= 5
                           and address_key(str(address.get('streetAddress', ''))) == street)
            if same_street and postal and zipcode:
                if not re.fullmatch(zipcode[1] + r'(?:-\d{4})?', postal):
                    return {**event, 'location': {}}
                if (address.get('addressLocality', profile['city']) == profile['city']
                        and address.get('addressRegion', profile['state']) == profile['state']):
                    address.setdefault('addressLocality', profile['city'])
                    region = address.setdefault('addressRegion', profile['state'])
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


class FlyerText(HTMLParser):
    """Read only accessible event captions. No image download or OCR."""
    def __init__(self):
        super().__init__()
        self.cards = []

    def handle_starttag(self, tag, attrs):
        if tag != 'img' or len(self.cards) >= 32:
            return
        caption = dict(attrs).get('alt') or ''
        if not 10 < len(caption) <= 500:
            return
        fields = [v.strip() for v in re.split(r'\s*[|•\n]\s*', caption)]
        if len(fields) == 3 and announcement_day(fields[1]):
            title, day, venue = map(html.escape, fields)
            self.cards.append(f'<article><h3>{title}</h3><p>{day}</p><p>Location: {venue}</p></article>')


def restricted(value):
    return bool(re.search(r'\b(?:private|closed to (?:guests|the public)|invitation only|invite only|'
                          r'(?:members?|students?|staff|parents?|faculty|volunteers?) only|'
                          r'only for (?:members|students|staff|parents)|invited guests|enrolled students)\b',
                          re.sub(r'[-–—\s]+', ' ', value), re.I))


class VisibleMarkup(HTMLParser):
    """Preserve original tags for strict card matching. Drop inert subtrees and comments."""
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.skip = []
        self.output = []

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.append(tag)
            return
        attr = dict(attrs)
        if (tag in {'script','style','noscript','template','iframe','textarea','svg'}
                or 'hidden' in attr or 'inert' in attr
                or (attr.get('aria-hidden') or '').strip().lower() == 'true'
                or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden', attr.get('style') or '', re.I)):
            if tag not in SeparateArticles.VOID:
                self.skip.append(tag)
            self.output.append(' ')
        else:
            self.output.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
        else:
            self.output.append('</'+tag+'>')

    def handle_data(self, value):
        if not self.skip:
            self.output.append(value)

    def handle_entityref(self, name):
        self.handle_data('&'+name+';')

    def handle_charref(self, name):
        self.handle_data('&#'+name+';')


def visible_markup(body):
    parser = VisibleMarkup()
    parser.feed(body)
    parser.close()
    return ''.join(parser.output)


def text_events(body, profile):
    """Explicit dated heading sections at the verified mosque, never footer dates."""
    if not profile or not profile.get('_directory_profile'): return []
    clean = visible_markup(body)
    norm = lambda s: ' '.join(re.findall(r'\w+', s.casefold()))
    street = profile['address'].split(',')[0]
    identity = ' ' + norm(text(clean)) + ' '
    address = (street, profile['city'], profile['state'])
    if not street[:1].isdigit():
        return []
    on_site = all(' ' + norm(v) + ' ' in identity for v in address)
    # Site-wide navigation and legal/footer dates do not describe a program.
    clean = re.sub(r'<(nav|footer|aside)\b[^>]*>.*?</\1>', '', clean, flags=re.S | re.I)
    if 'blockquote' in clean.lower() and not re.search(
            r'\b(?:cancelled|canceled|postponed|rescheduled|moved|relocated|tentative)\b',text(clean),re.I):
        # Only text the organizer has actually embedded. No script, frame,
        # platform request or social account identity inference.
        for attrs,caption in re.findall(r'<blockquote\b([^>]{1,1500})>\s*<p>([^<>]{10,500})</p>\s*</blockquote>',clean,re.I)[:16]:
            if (not re.search(r'(?:data-instgrm-permalink="https://www\.instagram\.com/p/[\w-]+/?"|'
                              r'data-href="https://www\.facebook\.com/[\w.-]+/posts/\d+/?"(?:\s|$))',attrs,re.I)
                    or re.search(r'hidden|display\s*:\s*none|inert',attrs,re.I)):
                continue
            fields = [v.strip() for v in html.unescape(caption).split('|')]
            if len(fields)==3 and announcement_day(fields[1]) and fields[2][:1].isdigit():
                title, day, venue = map(html.escape,fields)
                clean += f'<article><h3>{title}</h3><p>{day}</p><p>Location: {venue}</p></article>'
    if '<img' in clean.lower() and not re.search(
            r'\b(?:cancelled|canceled|postponed|rescheduled|moved|relocated|tentative)\b', text(clean), re.I):
        flyers = FlyerText()
        flyers.feed(clean)
        clean += ''.join(flyers.cards)
    headings = list(re.finditer(r'<h([1-6])\b[^>]*>(.*?)</h\1>', clean, re.S | re.I))
    result = []
    for index, heading in enumerate(headings):
        title = text(heading[2])
        if re.search(r'@|https?://|\d{3}[-. ()]*\d{3}', title, re.I):
            continue
        if not 5 <= len(title) <= 160 or not re.search(
                r'\b(programs?|conference|workshops?|lectures?|family night|iftar|fundraiser|festival|gathering|'
                r'study circle|qur[’\x27]?an class|arabic class|food drive|community breakfast|youth retreat|'
                r'halaqa[h]?|seminar|youth night|open house|community dinner|eid celebration|'
                r'community service day|charity walk|bazaar|retreat|youth camp|summer camp|food fair|interfaith dinner)\b', title, re.I):
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(clean)
        section = text(re.split(r'</(?:article|section|li)\s*>', clean[heading.end():end], 1, flags=re.I)[0])
        if len(section) > 4000 or restricted(title + ' ' + section) or re.search(
                r'\b(cancelled|canceled|postponed|rescheduled|moved|offsite|every|weekly|monthly|'
                r'deadline|register by|save the date|online|virtual|zoom|not at|formerly|relocated|tentative)\b', title + ' ' + section, re.I):
            continue
        labels = re.findall(r'\b(?:location|venue|address)\s*:\s*', section, re.I)
        if labels:
            # Only a complete trailing address in this very card can stand
            # alone. Navigation, site footers and neighboring dates cannot.
            place = re.split(r'\b(?:location|venue|address)\s*:\s*', section, flags=re.I)[-1]
            if len(labels) != 1 or not place[:1].isdigit() or not isinstance(
                    _at_venue({'location': place}, profile)['location'], dict):
                continue
        elif not (on_site and re.search(r'\b(?:(?:at|in) the (?:masjid|mosque)|the (?:masjid|mosque) will be holding)\b', section, re.I)):
            continue
        day = announcement_day(title + ' ' + section)
        if not day:
            continue
        result.append({'@type':'Event','name':title,'startDate':day,'endDate':day,'description':section,
                       'location':{'@type':'Place','address':{'streetAddress':street,'addressLocality':profile['city'],'addressRegion':profile['state'],'addressCountry':'US'}},
                       'eventStatus':'https://schema.org/EventScheduled'})
    return result


class SeparateArticles(HTMLParser):
    """Collect only simple, visible, self-contained sibling announcements."""
    VOID = set('area base br col embed hr img input link meta param source track wbr'.split())
    IGNORE = set('script style noscript template aside nav footer blockquote iframe head svg'.split())

    def __init__(self):
        super().__init__()
        self.stack = []
        self.cards = []
        self.card = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        blocked = (tag in self.IGNORE or 'hidden' in attrs or 'inert' in attrs
                   or 'itemscope' in attrs or 'itemprop' in attrs
                   or (attrs.get('aria-hidden') or '').lower() == 'true'
                   or re.search(r'display\s*:\s*none|visibility\s*:\s*hidden', attrs.get('style') or '', re.I))
        parent_blocked = self.stack and self.stack[-1][1]
        if tag == 'article':
            blocked = blocked or parent_blocked or self.card is not None
            self.card = None if blocked or len(self.cards) >= 40 else []
        elif self.card is not None:
            if blocked or tag in ('img','section','li','form'):
                self.card = None
            else:
                self.card.append('<'+tag+'>')
        if tag not in self.VOID:
            self.stack.append((tag, bool(blocked or parent_blocked)))

    def handle_data(self, data):
        if self.card is not None:
            self.card.append(html.escape(data))

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1][0] != tag:
            self.card = None
            return
        self.stack.pop()
        if self.card is not None:
            if tag == 'article':
                self.cards.append(''.join(self.card))
                self.card = None
            else:
                self.card.append('</'+tag+'>')


def independent_cards(body, profile, structured):
    """A calendar's structured entries must never be reinterpreted as new events."""
    if not profile or not profile.get('_directory_profile') or '<article' not in body.lower():
        return []
    if not all(isinstance(profile.get(field), str) and profile[field] for field in ('address','city','state')):
        return []
    if 'BEGIN:VCALENDAR' in body[:1000] or re.search(
            r'\b(?:cancelled|canceled|postponed|rescheduled|relocated|moved|tentative)\b', text(body), re.I):
        return []
    def local_day(value):
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo:
            offset = stamp.utcoffset()
            stamp = stamp.astimezone(ZoneInfo(profile['tz']))
            if offset and offset != stamp.utcoffset():
                raise ValueError('Structured event timezone conflicts')
        elif len(value) != 10:
            raise ValueError('Missing calendar timezone')
        return stamp.date()

    names, spans = [], []
    def key(name):
        return re.sub(r'[\W_]+', '', name.casefold())
    for event in structured:
        if (not isinstance(event.get('name'), str) or not key(event['name'])
                or str(event.get('eventStatus','EventScheduled')).split('/')[-1] != 'EventScheduled'):
            return []
        try:
            start = local_day(event['startDate'])
            end = local_day(event.get('endDate',event['startDate']))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return []
        if end < start:
            return []
        spans.append((start.isoformat(),end.isoformat()))
        names.append(key(event['name']))
    parser = SeparateArticles()
    parser.feed(body)
    candidates = []
    for card in parser.cards:
        headings = list(re.finditer(r'<h[1-6]>', card))
        if (len(headings) != 1 or text(card[:headings[0].start()]) or restricted(text(card))
                or not re.search(r'\b(?:venue|location|address)\s*:',text(card),re.I)):
            continue
        for event in text_events(card, profile):
            name = key(event['name'])
            if (any(name in other or other in name for other in names)
                    or any(lo <= event['startDate'] <= hi for lo,hi in spans)):
                continue
            candidates.append(event)
    return [e for e in candidates if sum(key(other['name']) == key(e['name']) for other in candidates) == 1]


def announcement_day(section):
    """Require one complete, visible date with an unambiguous year."""
    months = (r'January|February|March|April|May|June|July|August|September|October|November|December|'
              r'Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec')
    starts = list(re.finditer(r'\b(' + months + r')\.?\s+(\d{1,2})(st|nd|rd|th)?\b', section, re.I))
    if len(starts) != 1 or re.search(r'\d{1,4}[-/]\d{1,2}[-/]\d{1,4}', section):
        return None
    start = starts[0]
    number = int(start[2])
    ordinal = 'th' if 11 <= number <= 13 else {1:'st', 2:'nd', 3:'rd'}.get(number % 10, 'th')
    if start[3] and start[3].lower() != ordinal:
        return None
    year = re.match(r',?\s+(20\d{2})\b(?!\s*(?:[-–—]|to\b)\s*\d)', section[start.end():], re.I)
    if not year:
        return None
    try:
        day = datetime.strptime(f'{start[1][:3]} {start[2]} {year[1]}', '%b %d %Y')
    except ValueError:
        return None
    weekday = re.search(r'\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s*$',
                        section[:start.start()], re.I)
    if weekday and weekday[1].lower() != day.strftime('%A').lower():
        return None
    return day.date().isoformat()
