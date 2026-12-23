"""Read the public event list embedded in ISNA's current website asset.

No JavaScript execution: accept only the site's literal event-card fields.
"""
import re
from html.parser import HTMLParser
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

URL = 'https://isna.net/upcoming-events'


class AssetLinks(HTMLParser):
    """A single same-site script element, never a data attribute or template."""
    def __init__(self):
        super().__init__()
        self.links = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in {'template','noscript','textarea','iframe'}:
            self.hidden.append(tag)
        elif tag == 'script' and not self.hidden:
            sources = [v for k,v in attrs if k == 'src']
            if len(sources) == 1 and re.fullmatch(r'/assets/index-[A-Za-z0-9_-]+\.js',sources[0] or ''):
                self.links.append(sources[0])

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()


# Different minifier versions quote strings differently. No escapes, expressions,
# external button destinations or arbitrary JavaScript are accepted.
_LITERAL = r'(?:"[^"\\\r\n]*"|`[^`\\\r\n]*`|\'[^\'\\\r\n]*\')'
_CARD = re.compile(
    rf'\{{buttons:({_LITERAL}),buttonsUrl:({_LITERAL}),image:{_LITERAL},alt:({_LITERAL}),'
    rf'list:\[({_LITERAL}(?:,{_LITERAL})*)\]\}}')


def literal_cards(value):
    cards = []
    offset = total = 0
    while offset < len(value):
        total += 1
        card = _CARD.match(value, offset)
        if not card or total > 60 or '${' in card[0]:
            raise ValueError('ISNA event cards changed')
        action, path, title = [v[1:-1] for v in card.groups()[:3]]
        if action == 'More Details':
            if not re.fullmatch(r'[a-z0-9-]+', path):
                raise ValueError('ISNA event fields are not literal facts')
            cards.append((path,title,[v[1:-1] for v in re.findall(_LITERAL,card[4])]))
        elif action != 'Register Here' or not re.fullmatch(r'https://isna\.tfaforms\.net/(?:forms/view/)?[0-9]+',path):
            raise ValueError('ISNA event cards changed')
        offset = card.end()
        if offset < len(value):
            if value[offset] != ',':
                raise ValueError('ISNA event cards changed')
            offset += 1
    if not cards:
        raise ValueError('ISNA event cards changed')
    return cards


class IncompleteDirectory(ValueError):
    """Confirmed holds survive unrelated date or venue validation failures."""
    def __init__(self, error, held):
        super().__init__(str(error))
        self.held_urls = frozenset(URL + '/' + path for path in held)


def parse_isna(bundle, now):
    from event_formats import restricted
    from public_sources import cancelled, plain
    match = re.search(r'UpcomingEventsList:\[(.*?)\]\},[A-Za-z_$]', bundle, re.S)
    if not match or bundle.count('UpcomingEventsList:[') != 1:
        raise ValueError('ISNA event directory changed')
    cards = literal_cards(match[1])
    # A notice can replace the date or conflict with an older card in the
    # same directory. Omit that details path from the successful snapshot.
    held = set()
    for path, title, lines in cards:
        notice = plain(' '.join([title, *lines]))
        if cancelled(notice) or restricted(notice):
            held.add(path)
    try:
        return active_cards(cards, held, now)
    except ValueError as error:
        if held:
            raise IncompleteDirectory(error, held) from error
        raise


def active_cards(cards, held, now):
    from public_sources import event, plain
    rows = []
    zones = {'IN': 'America/Indiana/Indianapolis', 'CA': 'America/Los_Angeles', 'GA': 'America/New_York'}
    for path, title, lines in cards:
        if path in held:
            continue
        if len(plain(title)) > 160:
            raise ValueError('ISNA event fields are not literal facts')
        dates = [line for line in lines if line.startswith('Date:')]
        if len(dates) != 1:
            raise ValueError('ISNA full date missing')
        date = re.fullmatch(r'Date: ([A-Za-z]+) (\d{1,2})(?:\s*[-–&]\s*(\d{1,2}))?, (\d{4}),?\s*', dates[0])
        if not date:
            raise ValueError('ISNA full date missing')
        month, day, last, year = date.groups()
        try:
            if month.lower() == 'sept':
                month = 'Sep'
            fmt = '%b' if len(month) == 3 else '%B'
            first = datetime.strptime(f'{month} {day} {year}', fmt+' %d %Y').date()
            end = first.replace(day=int(last or day))
        except ValueError as error:
            raise ValueError('ISNA invalid date') from error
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
    parser = AssetLinks()
    parser.feed(page)
    parser.close()
    assets = parser.links
    if len(assets) != 1:
        raise ValueError('ISNA public asset changed')
    return parse_isna(read('https://isna.net' + assets[0]), now)
