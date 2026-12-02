"""Reviewed Central Jersey organizer sites; never infer services from prayer starts."""
import json
import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

MOSQUES = json.loads((Path(__file__).parent / 'data/central-mosques.json').read_text())
SOURCES = [dict(id=m['id'], name=m['name'], url=m['url'], state='NJ', tz='America/New_York') for m in MOSQUES if not m.get('directory_only')]


def fetch_mosque(source_id, now, read):
    from public_sources import event, plain
    m = next(m for m in MOSQUES if m['id'] == source_id)
    body = read(m.get('read_url', m['url']))
    text = plain(body)
    if m['identity'].casefold() not in text.casefold():
        raise ValueError('Organizer identity unavailable')
    rows = []
    today = now.astimezone(ZoneInfo('America/New_York')).date()
    friday = today + timedelta(days=(4-today.weekday()) % 7)
    if m.get('friday_pattern'):
        match = re.search(m['friday_pattern'], text, re.I)
        if not match:
            raise ValueError('Friday schedule needs review')
        row = event('Jummah', friday.isoformat(), time=' · '.join(match.groups()), kind='jummah', city=m['city'], venue=m['address'], url=m.get('read_url', m['url']))
        row['validUntil'] = friday.isoformat()
        rows.append(row)
    for title, days, weekday, clock in m.get('recurring', []):
        if not re.search(re.escape(title)+r'\s+'+re.escape(days)+r'\s+'+re.escape(clock), text, re.I): continue
        for offset in range(35):
            day = today + timedelta(days=offset)
            if day.weekday() != weekday or days.startswith('1st') and day.day > 7: continue
            row = event(title, day.isoformat(), time=clock, city=m['city'], venue=m['address'], url=m.get('read_url',m['url']))
            row['note'] = 'Regular schedule projection from the organizer’s current activities page; confirm before attending.'
            rows.append(row)
    if m.get('weekly_sections'):
        schedule = re.search(r'schedule for ichc (20\d{2})(.*?)Imam Salman', text, re.I)
        if not schedule:
            raise ValueError('Dated weekly schedule unavailable')
        year = int(schedule[1])
        for section in m['weekly_sections']:
            block = re.search(section['day'] + r':(.*?)(?=Sunday:|Monday:|Tuesday:|Wednesday:|Thursday:|Friday:|Saturday:|$)', schedule[2], re.I)
            if not block:
                raise ValueError('Weekly schedule section unavailable')
            for title, clock in section['programs']:
                if not re.search(re.escape(clock) + r'\s+' + re.escape(title) + r'(?=\s|$)', block[1], re.I):
                    continue
                for offset in range(35):
                    day = today + timedelta(days=offset)
                    if day.year != year or day.weekday() != section['weekday']:
                        continue
                    row = event(title, day.isoformat(), time=clock, city=m['city'], venue=m['address'], url=m['url'])
                    row['note'] = 'Regular schedule projection from the organizer’s current activities page; confirm before attending.'
                    rows.append(row)
    # Recheck reviewed schedule facts each day; never infer dates from flyers.
    page_cache = {m.get('read_url', m['url']): body}
    for rule in m.get('program_rules', []):
        url = rule['url']
        if url not in page_cache:
            page_cache[url] = read(url)
        schedule_text = plain(page_cache[url])
        match = re.search(rule['pattern'], schedule_text, re.I)
        if not match:
            raise ValueError('Reviewed program schedule changed')
        if re.search(r'cancelled|canceled|postponed|suspended', match[0], re.I):
            continue
        for offset in range(35):
            day = today + timedelta(days=offset)
            if (day.weekday() not in rule['weekdays']
                    or day.isoformat() < rule.get('first', day.isoformat())
                    or day.isoformat() > rule.get('last', day.isoformat())):
                continue
            row = event(rule['title'], day.isoformat(), time=rule['time'],
                        city=m['city'], venue=m['address'], url=url)
            row['note'] = 'Regular schedule projection from the organizer’s published program; confirm registration, holidays and changes before attending.'
            rows.append(row)
    # Only explicit structured occurrences qualify. Image-only announcements
    # remain source links, not invented dates or recurring events.
    def walk(item):
        if isinstance(item, list):
            for child in item: yield from walk(child)
        elif isinstance(item, dict):
            if item.get('@type') == 'Event': yield item
            if '@graph' in item: yield from walk(item['@graph'])
    for extra in m.get('extra_pages', []):
        if extra not in page_cache:
            page_cache[extra] = read(extra)
        body += '\n' + page_cache[extra]
    links = sorted({urljoin(m['url'], link) for link in re.findall(r'<a\b[^>]*href=[\"\']([^\"\']+)[\"\']', body, re.I) if re.search(r'/(?:events?|programs?|community-announcements)/[^/?#]+', link)})
    # Use the configured pages already checked above, including their slashless
    # navigation aliases. New paths still go through the strict reader.
    checked_paths = {url.rstrip('/') for url in page_cache}
    links = [link for link in links if urlsplit(link).hostname == urlsplit(m['url']).hostname
             and link.rstrip('/') not in checked_paths][:6]
    pages = body
    for link in links:
        try:
            pages += '\n' + read(link)
        except HTTPError as error:
            if error.code not in (404, 410):
                raise
            # Removed pages have no current occurrences; other outages still fail.
    for script in re.findall(r'<script[^>]*type=[\"\']application/ld\+json[\"\'][^>]*>([\s\S]*?)</script>', pages, re.I):
        for item in walk(json.loads(script)):
            start = str(item.get('startDate',''))[:10]
            end = str(item.get('endDate', start))[:10]
            place = item.get('location', {})
            address = place.get('address', {}) if isinstance(place, dict) else {}
            if not isinstance(address, dict) or address.get('addressLocality') != m['city']: continue
            if not re.fullmatch(r'\d{4}-\d\d-\d\d', start) or end < today.isoformat(): continue
            if item.get('eventStatus','').endswith(('EventCancelled','EventPostponed')): continue
            url = item.get('url', m['url'])
            if not url.startswith(m['url']): continue
            rows.append(event(item['name'], start, end=end, city=m['city'], venue=address.get('streetAddress') or place.get('name',''), url=url))
    return rows
