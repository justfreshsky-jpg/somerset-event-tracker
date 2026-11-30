"""Dated community programs from MCNJ's official public event directory."""
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

MCNJ_URL = 'https://mcnjonline.com/mcnj-events/'
ZONE = ZoneInfo('America/New_York')


def mcnj_candidates(body, now):
    from public_sources import event, plain, cancelled
    blocks = re.split(r'<div\b[^>]*class=["\x27][^"\x27]*\bfl-events--archive-post\b[^"\x27]*["\x27][^>]*>', body)
    if len(blocks) == 1:
        raise ValueError('MCNJ event directory changed')
    if len(blocks) > 51:
        raise ValueError('MCNJ event directory exceeds review bound')
    today = now.astimezone(ZONE).date()
    rows = {}
    for block in blocks[1:]:
        heading = re.search(r'<h3\b[^>]*>(.*?)</h3>', block, re.S | re.I)
        metadata = re.findall(r'<div\b[^>]*class=["\x27]fl-event-(?:date|address)["\x27][^>]*>(.*?)</div>', block, re.S | re.I)
        if not heading or len(metadata) != 2:
            raise ValueError('MCNJ event metadata changed')
        venue, dated = map(plain, metadata)
        first = datetime.strptime(dated, '%d %B, %Y @ %H:%M:%S').replace(tzinfo=ZONE)
        if not today <= first.date() <= today + timedelta(days=90):
            continue
        title = plain(heading[1])
        if cancelled(title) or re.search(r'\bjum(?:ma|ua|a)h?\b', title, re.I):
            continue
        link = re.search(r'<a\b[^>]*href=["\x27]([^"\x27]+)["\x27]', heading[1], re.I)
        url = link[1] if link else ''
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname != 'mcnjonline.com'
                or not re.fullmatch(r'/events/[a-z0-9-]+/', parsed.path)
                or parsed.query or parsed.fragment or parsed.username or parsed.password):
            raise ValueError('MCNJ event destination changed')
        # Only these clearly identified local venues have been reviewed. A newly
        # announced out-of-town venue needs review rather than a guessed location.
        town = re.search(r'\b(Edison|Fords|Woodbridge(?: Township)?)\s*,?\s*NJ\b', venue, re.I)
        if not town:
            raise ValueError('MCNJ event venue needs review')
        row = event(title, first.date().isoformat(), time=first.strftime('%I:%M %p').lstrip('0'),
                    city=town[1].title(), venue=venue, url=url)
        if url in rows and rows[url] != row:
            raise ValueError('MCNJ directory dates conflict')
        rows[url] = row
    return list(rows.values())


def fetch_mcnj_events(now, read):
    from public_sources import plain, cancelled
    rows = []
    for row in mcnj_candidates(read(MCNJ_URL), now):
        detail = read(row['url'])
        heading = re.search(r'<h1\b[^>]*>(.*?)</h1>', detail, re.S | re.I)
        if not heading or plain(heading[1]) != row['title']:
            raise ValueError('MCNJ event detail title changed')
        article = re.search(r'<article\b[^>]*>(.*?)</article>', detail, re.S | re.I)
        if not article:
            raise ValueError('MCNJ event detail changed')
        if cancelled(plain(article[1])):
            continue
        row['note'] = 'Date and venue from the official MCNJ event directory. Confirm registration and any changes on the organizer page.'
        rows.append(row)
    return rows
