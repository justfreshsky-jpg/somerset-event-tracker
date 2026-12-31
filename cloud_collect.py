"""Bounded, public-only URL discovery on the existing native cloud schedule."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import http.client
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from source_policy import organizer_page_limit, robots_policy, decode_public, same_organizer_url, skip_social
from zoneinfo import ZoneInfo

import discovery as d
from health_status import api_client, entry, instant, merge_status, publish_files
from refresh_due import normalize_schedule
from workspace_clock import automatic, AUTOMATIC_EVENTS

EASTERN = ZoneInfo('America/New_York')
MAX_SEEDS, MAX_CANDIDATES, MAX_BYTES = 8000, 24000, 16_000_000
# Extra detail pages share a small global budget after all primary leads.
EXTRA_DETAILS = 384
EXTRA_PER_SITE = 4
BUDGET_SECONDS = 3600 if normalize_schedule(os.environ.get('SCHEDULE_EXPRESSION')) in {'0 4 * * *', '0 5 * * *', '0 6 * * *', '0 7 * * *'} else 180
MCMC_FEED = 'https://mcmcnj.org/wp-json/mcmc/v1/events'
RECOVERY_SLOTS = {'5 8 * * *', '5 9 * * *'}


def target(day):
    local = datetime.combine(day, datetime.min.time(), EASTERN).replace(hour=0)
    # Midnight is unambiguous on both Eastern daylight-saving transition dates.
    return local.astimezone(timezone.utc)


def runtime_budget(now, env):
    if env.get('GITHUB_EVENT_NAME')=='workflow_dispatch':
        return 1800
    # Never let a late discovery consume publication's window.
    if normalize_schedule(env.get('SCHEDULE_EXPRESSION')) not in {'0 4 * * *', '0 5 * * *', '0 6 * * *', '0 7 * * *'}:
        return 180
    local = now.astimezone(EASTERN)
    stop = local.replace(hour=3, minute=20, second=0, microsecond=0).astimezone(timezone.utc)
    return max(0, min(10800, int((stop-now).total_seconds())-15))


def scheduled_day(now, schedule):
    schedule = normalize_schedule(schedule)
    if schedule in {'0 21 * * *', '0 22 * * *'}:
        local = now.astimezone(EASTERN)
        intended = local.replace(hour=17, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        candidate = now.replace(hour=int(schedule.split()[1]), minute=0, second=0, microsecond=0)
        return (local.date()+timedelta(days=1)).isoformat() if intended == candidate and intended <= now < intended+timedelta(hours=2) else None
    if schedule not in {'0 4 * * *', '0 5 * * *', '0 6 * * *', '0 7 * * *'} | RECOVERY_SLOTS:
        return None
    day = now.astimezone(EASTERN).date()
    local = datetime.combine(day, datetime.min.time(), EASTERN)
    recovery = schedule in RECOVERY_SLOTS
    intended = (local.replace(hour=4, minute=5).astimezone(timezone.utc) if recovery else
                local.replace(hour=2).astimezone(timezone.utc) if schedule in {'0 6 * * *', '0 7 * * *'} else target(day))
    candidate = now.replace(hour=int(schedule.split()[1]), minute=int(schedule.split()[0]), second=0, microsecond=0)
    deadline = local.replace(hour=4, minute=35) if recovery else local.replace(hour=3, minute=30)
    return day.isoformat() if intended == candidate and intended <= now < deadline else None


def eligible_day(now, env, *, publication_scan=False):
    schedule = normalize_schedule(env.get('SCHEDULE_EXPRESSION'))
    if (not automatic(env) or env.get('GITHUB_RUN_ATTEMPT') != '1'
            or (schedule in RECOVERY_SLOTS
                and env.get('PUBLIC_RECOVERY_DUE') != 'true')):
        return None
    if publication_scan and schedule in {'30 7 * * *', '30 8 * * *'}:
        local = now.astimezone(EASTERN)
        target = local.replace(hour=3, minute=30, second=0, microsecond=0).astimezone(timezone.utc)
        if (env.get('PUBLIC_RECOVERY_DUE') == 'true' and target.hour == int(schedule.split()[1])
                and target <= now < target + timedelta(minutes=35)):
            return local.date().isoformat()
        return None
    return scheduled_day(now, schedule)


def seeds(now):
    from mosque_affiliations import REGISTRY, ORGANIZERS, approved
    from public_sources import SOURCES
    result = []
    for profile in [p for p in REGISTRY['mosques'] + ORGANIZERS if approved(p, now)]:
        if profile.get('_directory_profile'):
            # The private reviewer checks these same-host source links. Prefer
            # the event index while retaining one daily seed per identity.
            result.append(d.canonical_url(profile.get('_reviewed_seed') or profile['source_urls'][-1]))
            continue
        choices = [s['url'] for s in SOURCES if s['id'] in profile['source_ids']
                   and urlsplit(s['url']).hostname.removeprefix('www.') == profile['official_host']
                   and not re.search(r'\.(pdf|ics)$', urlsplit(s['url']).path, re.I)]
        url = next(iter(choices), profile.get('identity_url', 'https://' + profile['official_host'] + '/'))
        result.append(d.canonical_url(MCMC_FEED if profile['id'] == 'mcmc' else url))
    result = list(dict.fromkeys(result))
    if not 0 < len(result) <= MAX_SEEDS:
        raise ValueError('Discovery capacity requires review')
    return result


def identity_roles(now, confirmed=()):
    """Overdue reviews stay required; expiry cannot make coverage look healthier."""
    from mosque_affiliations import REGISTRY, ORGANIZERS, approved, website_in_scope
    profiles = [p for p in REGISTRY['mosques'] + ORGANIZERS
                if website_in_scope(p) and p.get('approval_state') == 'approved' and not p.get('_outside_discovery')]
    from identity_continuity import age
    successful = sum(approved(m, now) and
                     (0 <= age(m, now) <= 30 or (age(m, now) > 30 and m['id'] in confirmed))
                     for m in profiles)
    return {'required': len(profiles), 'successful': successful}


def include_identity_roles(result, now, confirmed=()):
    roles = identity_roles(now, confirmed)
    # Each approved identity owns one daily source-scan role and one monthly
    # review role. An expired approval suppresses its reads but not its obligation.
    if not 0 < roles['required'] <= MAX_SEEDS or result['coverage']['required'] > roles['required']:
        raise ValueError('Discovery identity capacity requires review')
    return dict(result, coverage={'required': roles['required'] * 2,
                                 'successful': result['coverage']['successful'] + roles['successful']})


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.calendar_apis = []
        self.calendars = set()
        self.feeds = []
        self.embedded = set()
        self.anchors = set()
        self.labels = set()
        self.anchor = None

    def handle_data(self, data):
        if self.anchor and re.fullmatch(
                r'(?:(?:our|all|upcoming|community|mosque|view all|campus|school|student|msa|youth|family|university) )?'
                r'(?:events?|programs?|calendar|event calendar|workshops?|classes|halaqas?|conferences?|camps?|retreats?|activities|festivals?|fundraisers?)',
                ' '.join(data.split()), re.I):
            self.labels.add(self.anchor)

    def handle_endtag(self, tag):
        if tag == 'a':
            self.anchor = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'a':
            self.anchor = values.get('href')
            self.anchors.add(self.anchor)
        if tag == 'img' and values.get('src') and not any(k in values for k in ('hidden','aria-hidden')):
            if values['src'].lower().endswith('.png'):
                self.urls.append(values['src'])
        if tag == 'iframe' and values.get('src'):
            self.urls.append(values['src'])
            self.embedded.add(values['src'])
        if (tag == 'link' and 'alternate' in (values.get('rel') or '').lower().split()
                and (values.get('type') or '').lower().split(';')[0] in ('application/atom+xml','application/rss+xml')
                and values.get('href')):
            self.feeds.append(values['href'])
        if tag in ('a', 'link') and values.get('href'):
            calendar = (values.get('type') or '').split(';')[0].strip().lower() == 'text/calendar'
            if calendar:
                self.calendars.add(values['href'])
            if tag == 'a' or calendar:
                self.urls.append(values['href'])
        if (tag == 'link' and 'alternate' in (values.get('rel') or '').split()
                and (values.get('href') or '').endswith('/wp-json/tribe/events/v1/')):
            self.calendar_apis.append(values['href'])


def calendar_feed(url):
    parts = urlsplit(url)
    return (parts.path.lower().removesuffix('/').endswith('.ics')
            or bool(re.search(r'(?:^|&)ical=', parts.query, re.I)))


def index_export(index, url):
    """Match only an advertised export of this unfiltered index."""
    origin, target = urlsplit(index), urlsplit(url)
    if origin.query or origin.netloc != target.netloc:
        return False
    path = origin.path.rstrip('/')
    if target.query:
        return target.path in {path, path+'/'} and target.query == 'ical=1'
    return target.path.removesuffix('/') in {path + '.ics', path + '/export', path + '/ical'}


def calendar_size(body, *, backup=False):
    """Count complete VEVENT components. Malformed exports have no count."""
    from event_formats import CALENDAR_FIELDS
    calendar = body.lstrip('\ufeff \r\n\t').rstrip()
    lines = re.sub(r'\r?\n[ \t]', '', calendar).splitlines()
    if not lines or lines[0] != 'BEGIN:VCALENDAR' or lines[-1] != 'END:VCALENDAR':
        return None
    stack = []
    count = 0
    interpreted = CALENDAR_FIELDS | {'BEGIN', 'END', 'METHOD'}
    for index, line in enumerate(lines):
        # The publisher consumes uppercase iCalendar properties. Do not
        # silently drop a mixed-case event or recurrence in a backup.
        name = line.partition(':')[0].partition(';')[0]
        # The publisher cannot derive an end date from an event duration.
        # Alarm durations do not affect the event's dates.
        if backup and stack == ['VCALENDAR', 'VEVENT'] and name.upper() == 'DURATION':
            return None
        if name.upper() in interpreted and name != name.upper():
            return None
        if name in {'BEGIN', 'END'} and line != line.upper():
            return None
        if line.startswith('BEGIN:'):
            component = line[6:]
            if not component or len(stack) >= 8 or (component == 'VCALENDAR' and index):
                return None
            if 'VEVENT' in stack and (stack[-1] != 'VEVENT' or component != 'VALARM'):
                return None
            if component == 'VEVENT':
                if stack != ['VCALENDAR']:
                    return None
                count += 1
            stack.append(component)
        elif line.startswith('END:'):
            if not stack or stack.pop() != line[4:] or (not stack and index != len(lines) - 1):
                return None
    return None if stack else count


def complete_calendar_feed(body):
    """A backup must cover every declared occurrence in one complete calendar."""
    from event_formats import events as published_events
    count = calendar_size(body, backup=True)
    return count is not None and count > 0 and len(published_events(body)) == count


def calendar_index(url):
    return bool(re.search(r'/(?:events?|calendar|events?-calendar|our-?events|upcoming-events|all-events|programs)'
                          r'(?:/(?:list|month|day))?/?$', urlsplit(url).path, re.I))


def detail_link(url):
    return bool(re.search(r'/(?:events?|programs?|announcements?|workshops?|lectures?|classes|halaqas?)/[^/]+',
                          urlsplit(url).path, re.I))


def action_path(path):
    return re.search(r'(?<![a-z])(?:cancel|delete|unsubscribe|logout|login|account|admin|'
                     r'private|members|sign[-_]?(?:in|out)|checkout|payment)(?![a-z])', path, re.I)


def event_links(body, source, *, feeds=None, optional=None, programs=None):
    parser = Links()
    parser.feed(body)
    result = {}
    for path in parser.urls:
        try:
            linked = urljoin(source, path)
            # Follow only a published, same-organizer HTTPS location.
            if (urlsplit(source).scheme == 'https' and urlsplit(linked).scheme == 'http'
                    and urlsplit(linked).netloc == urlsplit(source).netloc):
                linked = 'https:' + linked[len('http:'):]
            url = d.canonical_url(linked)
            parts = urlsplit(url)
            if not same_organizer_url(source, url) or re.search(r'\.(?:jpe?g|gif|zip|webp|svg|mp4)$', parts.path, re.I):
                continue
            if action_path(parts.path):
                continue
            if parts.path.lower().endswith('.png'):
                if (optional is not None and len(optional)<40 and not parts.query
                        and re.fullmatch(r'/[\w/-]+\.png',parts.path,re.ASCII|re.I)
                        and re.search(r'(?<![a-z])(?:event|flyer|workshop|iftar|seminar|festival|lecture|halaqah?)(?![a-z])',
                                      parts.path.rsplit('/',1)[-1],re.I)):
                    optional.add(url)
                continue
            pdf = parts.path.lower().endswith('.pdf')
            if pdf and (parts.query or not re.search(
                    r'(?<![a-z])(?:events?|programs?|workshop|lecture|flyer|halaqah?|iftar|seminar|festival|retreat|conference|bazaar|fundraiser|camp)(?![a-z])',
                    parts.path.rsplit('/', 1)[-1], re.I)):
                continue
            if pdf or (path in parser.embedded and path not in parser.anchors
                       and path not in parser.calendars and not calendar_feed(url)):
                if not pdf and not re.search(r'event|calendar|program|workshop|lecture|halaqah?', parts.path, re.I):
                    continue
                if optional is not None:
                    if len(optional) < 40:
                        optional.add(url)
                else:
                    result.setdefault(url, 4)
                continue
            # An archived video title can contain "program" or "event".
            # Do not spend a required calendar read on the media player.
            if parts.path.lower().startswith('/videos-home/v/'):
                continue
            if path in parser.calendars or calendar_feed(url):
                if feeds is not None:
                    feeds.add(url)
                result[url] = 0
            elif calendar_index(url):
                result[url] = 1
            elif detail_link(url):
                result[url] = 2
            elif re.search(r'event|calendar|program|announcement|conference|convention|'
                           r'/(?:workshops?|lectures?|classes|halaqas?)(?:[?]|/)', parts.path + '?' + parts.query, re.I):
                result[url] = 3
            elif path in parser.labels and not parts.query and re.fullmatch(r'/[a-zA-Z0-9_/-]{1,150}',parts.path):
                if optional is not None:
                    if len(optional) < 40:
                        optional.add(url)
                else:
                    result.setdefault(url, 4)
            elif (programs is not None and path in parser.anchors and len(programs) < 40
                  and public_post(url) and program_post(url) and '?' not in path
                  and re.fullmatch(r'/[a-z0-9]+(?:[-_][a-z0-9]+){1,14}/?', parts.path, re.I | re.ASCII)):
                programs.add(url)
        except ValueError:
            continue
    # Rank before truncation so a long menu cannot hide its own index.
    return sorted(result, key=result.get)[:40]


def calendar_sitemap_links(body, source, *, details=False):
    """Keep removal recovery index-only. Optional scans can also use event details."""
    import xml.etree.ElementTree as ET
    if re.search(r'<!DOCTYPE|<!ENTITY', body, re.I): raise ValueError('Unreadable source')
    try: root = ET.fromstring(body)
    except ET.ParseError: raise ValueError('Unreadable source')
    if root.tag.rsplit('}', 1)[-1] != 'urlset': raise ValueError('Unreadable source')
    urls = []
    for node in root:
        loc = next((child.text for child in node if child.tag.rsplit('}', 1)[-1] == 'loc'), None)
        if not loc: continue
        try: url = d.canonical_url(loc)
        except ValueError: continue
        if urlsplit(url).hostname != urlsplit(source).hostname or urlsplit(url).query:
            continue
        if re.fullmatch(r'/(?:upcoming-events|all-events|events-calendar|calendar|events)/?', urlsplit(url).path):
            urls.append(url)
        elif details and detail_link(url) and public_post(url):
            urls.append(url)
    return sorted(set(urls),key=lambda u:(detail_link(u), 'upcoming-events' not in u, len(u), u))


def public_post(url, *, feed=False):
    """Keep action paths, private endpoints and documents out of feed expansion."""
    parts = urlsplit(url)
    if action_path(parts.path):
        return False
    if parts.query and not (feed and parts.query in {'feed=rss2','feed=rss','feed=atom'}):
        return False
    return (re.fullmatch(r'/[\w./-]{0,360}', parts.path, re.ASCII)
            and not re.search(r'/(?:\.{1,2}|login|logout|wp-admin|wp-login\.php|delete|unsubscribe|account|'
                              r'sign-in|sign-out|private|admin|members-only)(?:/|$)', parts.path, re.I)
            and not re.search(r'\.(?:png|pdf|jpe?g|zip|ics|gif|svg|mp4|webp)$', parts.path, re.I)
            and (feed or not parts.path.lower().endswith('.xml')))


def program_post(url):
    return bool(re.search(r'(?<![a-z])(?:events?|programs?|lectures?|workshops?|announcements?|conferences?|'
                          r'festivals?|iftar|halaqah?|retreats?|bazaar|fundraisers?|camps?)(?![a-z])',
                          urlsplit(url).path, re.I))


def _event_partition(body, source):
    """Only a declared, same-host event sitemap. No guessing or recursion."""
    import xml.etree.ElementTree as ET
    if re.search(r'<!DOCTYPE|<!ENTITY', body, re.I):
        return None
    root = ET.fromstring(body)
    if root.tag.rsplit('}', 1)[-1] != 'sitemapindex':
        return None
    event_map = (r'/(?:wp-sitemap-posts-(?:tribe_events|events?)-[1-9][0-9]{0,3}'
                 r'|(?:tribe_events|events?)-sitemap[0-9]{0,4})\.xml')
    children = {}
    for node in root:
        if node.tag.rsplit('}', 1)[-1] != 'sitemap':
            continue
        locations = [child.text for child in node if child.tag.rsplit('}', 1)[-1] == 'loc']
        if len(locations) != 1 or not locations[0]:
            continue
        link = locations[0].strip()
        parts = urlsplit(link)
        if (re.fullmatch(event_map, parts.path) and parts.hostname == urlsplit(source).hostname
                and d.canonical_url(link) == link and not parts.query and same_organizer_url(source, link)):
            children[link] = None
    if children:
        return list(children)[datetime.now(EASTERN).date().toordinal() % len(children)]


def announcement_urls(parser, source, get, sitemaps):
    """An advertised feed supplies URLs only. Keep a healthy homepage on failure."""
    import xml.etree.ElementTree as ET
    articles = []
    for href in parser.feeds[:3]:
        try:
            url = d.canonical_url(urljoin(source, href))
            if urlsplit(url).hostname != urlsplit(source).hostname or not same_organizer_url(source, url):
                continue
            if not public_post(url, feed=True):
                continue
            body, actual = get(url)
            if re.search(r'<!DOCTYPE|<!ENTITY',body,re.I):
                return []
            root = ET.fromstring(body)
            if root.tag.rsplit('}',1)[-1] not in ('rss','feed'):
                return []
            links = []
            for node in root.iter():
                if node.tag.rsplit('}',1)[-1] not in ('item','entry'):
                    continue
                for child in node:
                    if child.tag.rsplit('}',1)[-1] != 'link' or child.get('rel','alternate') != 'alternate':
                        continue
                    path = (child.get('href') or child.text or '').strip()
                    if not path:
                        continue
                    try:
                        page = d.canonical_url(urljoin(actual,path))
                    except ValueError:
                        continue
                    if (urlsplit(page).hostname == urlsplit(source).hostname and public_post(page)
                            and page not in (source, url, actual) and same_organizer_url(source, page)):
                        links.append(page)
            articles = sorted(dict.fromkeys(links), key=lambda page: not program_post(page))[:40]
            if not sitemaps or any(program_post(u) or calendar_index(u) or detail_link(u) for u in articles):
                return articles
            # A valid general-news feed can coexist with an event sitemap.
            # Only a successful read may reach this fallback.
            break
        except (ValueError, OSError, ET.ParseError, http.client.HTTPException):
            return []
    if sitemaps:
        try:
            body, _ = get(sitemaps[0])
            child = _event_partition(body, source)
            if child and child != sitemaps[0]:
                body, _ = get(child, allow_redirects=False)
            candidates = [url for url in calendar_sitemap_links(body, source, details=True)
                          if url != source and same_organizer_url(source, url)]
            return list(dict.fromkeys(candidates + articles))[:40]
        except (ValueError, OSError, ET.ParseError, http.client.HTTPException):
            return articles
    return articles


def challenge_text(visible):
    # Normal sites load reCAPTCHA scripts and describe it in a privacy footer.
    # Only the rendered text/title can establish an actual access challenge.
    challenge = r'just a moment|verify you are human|checking your browser|access denied|complete the security check|(?:solve|complete) (?:the )?captcha'
    return bool(re.search(challenge, visible, re.I))


def readable_page(body):
    from cloud_discovery import plain
    visible = plain(body)
    return (len(visible) >= 50 and re.search(r'<(?:html|main|body)\b', body, re.I)
            and not challenge_text(visible))


def published_calendar_urls(root, source, get):
    """Read one explicitly linked calendar API, without guessing routes or paging."""
    from urllib.parse import parse_qs
    metadata = json.loads(get(root)[0])
    route = metadata.get('routes', {}).get('/tribe/events/v1/events', {})
    links = route.get('_links', {}).get('self', [])
    if (metadata.get('namespace') != 'tribe/events/v1' or 'GET' not in route.get('methods', [])
            or len(links) != 1 or links[0].get('href') != root + 'events'):
        raise ValueError('Unreadable source')
    endpoint = links[0]['href']
    data = json.loads(get(endpoint)[0])
    events, total, pages = data.get('events'), data.get('total'), data.get('total_pages')
    rest = urlsplit(data.get('rest_url', ''))
    query = parse_qs(rest.query)
    today = datetime.now(EASTERN).date()
    if (not isinstance(events, list) or type(total) is not int or total != len(events)
            or not 0 <= total <= 10 or type(pages) is not int or pages != int(total > 0)
            or rest.scheme != 'https' or rest.netloc != urlsplit(endpoint).netloc
            or rest.path.rstrip('/') != urlsplit(endpoint).path
            or query.get('status') != ['publish']
            or len(query.get('start_date', [])) != 1 or len(query.get('end_date', [])) != 1):
        raise ValueError('Unreadable source')
    if not (datetime.fromisoformat(query['start_date'][0]).date() <= today
            <= datetime.fromisoformat(query['end_date'][0]).date()):
        raise ValueError('Unreadable source')
    urls = []
    for event in events:
        url = d.canonical_url(event.get('url'))
        if not same_organizer_url(source, url):
            raise ValueError('Unreadable source')
        urls.append(url)
    return list(dict.fromkeys(urls))


class PageTooLarge(ValueError):
    alternate_export = None

    def __init__(self, seed, target, limit, robots, *, seed_read=False):
        super().__init__('Discovery page too large')
        role = 'robots' if robots else 'seed' if seed_read else 'linked'
        seed_key = hashlib.sha256(seed.encode()).hexdigest()[:16]
        target_key = hashlib.sha256(target.encode()).hexdigest()[:16]
        self.is_policy = robots
        self.target = target  # Local fallback matching only. Never emit the URL.
        self.diagnostic = f'page_limit {seed_key} {target_key} {role} {limit+1} {limit}'


class RejectedRedirect(ValueError):
    def __init__(self, seed, origin, robots, seed_read, reason):
        super().__init__('Too many organizer redirects' if reason == 'limit' else 'Unexpected organizer redirect')
        role = 'robots' if robots else 'seed' if seed_read else 'linked'
        # Identify the page issuing the redirect. Never log the destination.
        seed_key = hashlib.sha256(seed.encode()).hexdigest()[:16]
        page_key = hashlib.sha256(origin.encode()).hexdigest()[:16]
        self.diagnostic = f'redirect_rejected {seed_key} {page_key} {role} {reason}'


def report_limits(output, gaps):
    """Only emit fixed-format evidence for unresolved mandatory reads."""
    redirects = {gap.partition(':')[2] for gap in gaps if gap.startswith('redirect_rejected:')}
    unresolved = {gap.split(':')[1] for gap in gaps if gap.startswith(('size_limit:', 'size_limit_alt_'))}
    for line in output.splitlines():
        redirect = re.fullmatch(rb'redirect_rejected ([a-f0-9]{16}) [a-f0-9]{16} (?:seed|linked|robots) (?:limit|outside|invalid)', line)
        if redirect and redirect[1].decode() in redirects:
            print(line.decode('ascii'))
            redirects.remove(redirect[1].decode())
        match = re.fullmatch(rb'page_limit ([a-f0-9]{16}) [a-f0-9]{16} (?:seed|linked|robots) ([0-9]{7}) ([0-9]{7})', line)
        if match and match[1].decode() in unresolved and int(match[2]) == int(match[3]) + 1:
            print(line.decode('ascii'))
            unresolved.remove(match[1].decode())


def rotate_details(rows):
    if not rows:
        return []
    start = datetime.now(EASTERN).date().toordinal() * EXTRA_PER_SITE % len(rows)
    return (rows[start:] + rows[:start])[:EXTRA_PER_SITE]


def scan(seed, deadline, defer=None, *, late=False, alternate_export=None, identity=None):
    """Review official leads with robots checks on every redirect."""
    from cloud_discovery import AGENT, public_host
    from public_sources import _temporary_transport, guarded_get
    rules = {}
    sitemap_urls = []
    if skip_social(seed):
        raise ValueError('Website source required')
    allowed_host = urlsplit(seed).hostname.removeprefix('www.')
    import official_social as social
    if allowed_host in social.HOSTS:
        # Count one mandatory read, without treating platform navigation as
        # an organizer's website. Only DailyPosts may expand this account.
        from cloud_discovery import read_social
        from mosque_affiliations import REGISTRY, approved
        grants = [p for p in REGISTRY['mosques'] if social.granted_account(p) == seed and approved(p)]
        if len(grants) != 1:
            raise ValueError('Official account approval required')
        if time.monotonic() >= deadline:
            raise TimeoutError('Discovery deadline')
        body = read_social(seed)
        if not body.strip() or social.gated(body):
            raise ValueError('Access blocked')
        if not social.confirmed_account(seed, body, grants[0]):
            raise ValueError('Account identity changed')
        return [{'source_url': seed, 'url': seed}]

    import dynamic_organizers as moves
    pending = None
    if seed == moves.OLD_ROOT:
        from mosque_affiliations import REGISTRY
        profiles = [p for p in REGISTRY['mosques'] if p.get('_pending_root') == moves.NEW_ROOT]
        if profiles:
            if time.monotonic() >= deadline:
                raise TimeoutError('Discovery deadline')
            if len(profiles) != 1 or not moves.current_move():
                raise RejectedRedirect(seed, seed+'robots.txt', True, False, 'outside')
            pending = profiles[0]
            seed = moves.NEW_ROOT
            allowed_host = urlsplit(seed).hostname

    def get(url, robots=False, redirects=0, *, seed_read=False, allow_redirects=True, previous=None):
        d.validate_public_url(url)
        if urlsplit(url).hostname.removeprefix('www.') != allowed_host or not robots and not same_organizer_url(seed, url):
            raise RejectedRedirect(seed, previous or url, robots, seed_read, 'outside')
        if redirects > 2:
            raise RejectedRedirect(seed, previous or url, robots, seed_read, 'limit')
        if time.monotonic() >= deadline:
            raise TimeoutError('Discovery deadline')
        if not robots:
            origin = 'https://' + urlsplit(url).netloc
            if origin not in rules:
                try:
                    policy_body, policy_url = get(origin + '/robots.txt', True)
                    policy = robots_policy(policy_body, policy_url)
                    for link in re.findall(r'(?im)^sitemap:\s*(https://\S+)',policy_body):
                        if urlsplit(link).hostname == urlsplit(seed).hostname and link not in sitemap_urls:
                            sitemap_urls.append(link)
                except HTTPError as error:
                    if error.code not in {404, 410}:
                        raise
                    policy = robots_policy('')
                rules[origin] = policy
            if not rules[origin].can_fetch(AGENT, url):
                raise ValueError('Access blocked')
        class Redirect(HTTPRedirectHandler):
            # Let the default HTTP error handler pass the raw headers to get().
            # urllib's redirect_request hook runs after parsing Location.
            def http_error_302(self, req, fp, code, msg, headers):
                return None
            http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302
        for attempt in range(2):
            if time.monotonic() >= deadline:
                raise TimeoutError('Discovery deadline')
            try:
                public_host(url)
                def open_page(target):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('Discovery deadline')
                    return build_opener(Redirect()).open(Request(target, headers={'User-Agent': AGENT}),
                                                        timeout=8 if remaining >= 8 else remaining)
                response = guarded_get(url, open_page)
                with response:
                    limit = 2_000_000 if robots else (8_000_000 if allowed_host == 'nbic.org' else organizer_page_limit(url))
                    raw = bytearray()
                    while True:
                        if time.monotonic() >= deadline:
                            raise TimeoutError('Discovery deadline')
                        chunk = response.read(min(16384, limit + 1 - len(raw)))
                        if not chunk:
                            break
                        raw.extend(chunk)
                        if len(raw) > limit:
                            raise PageTooLarge(seed, url, limit, robots, seed_read=seed_read)
                    remaining = getattr(response, 'length', None)
                    if isinstance(remaining, int) and remaining > 0:
                        raise http.client.IncompleteRead(b'', remaining)
                    return decode_public(bytes(raw), response.headers), response.geturl()
            except HTTPError as error:
                if allow_redirects and error.code in {301, 302, 303, 307, 308}:
                    error.close()
                    headers = error.headers
                    locations = headers.get_all('Location', []) if hasattr(headers, 'get_all') else [(headers or {}).get('Location')]
                    if len(locations) != 1 or not (locations[0] or '').strip():
                        raise RejectedRedirect(seed, url, robots, seed_read, 'invalid') from None
                    try:
                        target = d.validate_public_url(urljoin(url, locations[0]))
                    except ValueError:
                        raise RejectedRedirect(seed, url, robots, seed_read, 'invalid') from None
                    return get(target, robots, redirects + 1, seed_read=seed_read, previous=url)
                raise
            except OSError as error:
                # Match the publisher's existing safe GET recovery. A retry uses
                # the same URL, policy, size limit and overall discovery budget.
                if late or attempt or not _temporary_transport(error) or time.monotonic() + 1 >= deadline:
                    raise
                time.sleep(1)
    try:
        body, actual = get(seed, seed_read=True)
    except HTTPError as error:
        # A removed calendar may have a replacement listed by the same organizer.
        # Only its declared sitemap can nominate a new index. Preserve denials
        # and never substitute another page for a dedicated adapter.
        if error.code not in {404, 410} or not sitemap_urls or seed in {MCMC_FEED, 'https://isna.net/upcoming-events'}:
            raise
        sitemap, _ = get(sitemap_urls.pop(0))
        indexes = [url for url in calendar_sitemap_links(sitemap, seed)
                   if d.canonical_url(url) != d.canonical_url(seed)]
        if not indexes:
            raise
        body, actual = get(indexes[0])
    if pending and (actual != seed or not moves.matches_homepage(pending, body)):
        raise ValueError('Account identity changed')
    from dynamic_organizers import REVIEWED_MOVES, confirm_move
    if seed in REVIEWED_MOVES.values():
        from mosque_affiliations import REGISTRY
        moved = [p for p in REGISTRY['mosques'] if p.get('_reviewed_seed') == seed]
        if moved and (len(moved) != 1 or actual != seed or not confirm_move(moved[0], seed, body)):
            raise ValueError('Unexpected organizer redirect')
    if identity is not None and actual != MCMC_FEED:
        identity(actual, body)
    if actual == 'https://isna.net/upcoming-events':
        from isna_source import fetch_isna
        # The official list is literal data in one linked asset, not visible HTML.
        # Reuse its strict parser without executing scripts or inventing URL leads.
        # The publisher independently reads this same source to verify event facts.
        fetch_isna(datetime.now(timezone.utc), lambda url: body if url == actual else get(url)[0])
        return []
    if actual == MCMC_FEED:
        from public_sources import parse_mcmc
        feed = json.loads(body)
        if feed.get('status') != 'connected' or not isinstance(feed.get('events'), list):
            raise ValueError('Unreadable source')
        for item in feed['events']:
            if not isinstance(item, dict) or not isinstance(item.get('title'), str) or not item['title'].strip():
                raise ValueError('Unreadable source')
            if not isinstance(item.get('datetime'), str) or not datetime.fromisoformat(item['datetime'].replace('Z', '+00:00')).tzinfo:
                raise ValueError('Unreadable source')
        parse_mcmc(body, datetime.now(timezone.utc))
        if identity is not None:
            # The JSON feed contains no identity. The exact homepage shares
            # the same site's robots policy, access stops and deadline.
            try:
                page, root = get('https://mcmcnj.org/', allow_redirects=False)
                identity(root, page)
            except (OSError, ValueError, LookupError, http.client.HTTPException):
                pass  # No identity proof. Keep the independently validated feed.
        # This is the exact feed independently parsed by the existing publisher.
        # It has no individual event URLs; no synthetic candidate is invented.
        return []
    if not readable_page(body) and 'BEGIN:VCALENDAR' not in body[:1000]:
        raise ValueError('Unreadable source')
    feeds = set()
    optional_links = set()
    programs = set()
    links = [u for u in event_links(body, actual, feeds=feeds, optional=optional_links, programs=programs) if same_organizer_url(actual, u)]
    # The verifier can confirm a flyer against the reviewed seed, not an
    # arbitrary second parent. Keep only directly advertised documents.
    direct = optional_links.copy()
    # Some calendar plugins emit a blank iCalendar download despite a working
    # published API. Prefer that API only when there is no linked HTML index.
    parser = Links()
    parser.feed(body)
    apis = [u for u in parser.calendar_apis if same_organizer_url(actual, u)]
    link_budget = 4
    if apis and links and all(calendar_feed(u) for u in links):
        try:
            urls = published_calendar_urls(apis[0], actual, get)
        except HTTPError as error:
            # Only an explicitly removed API root permits falling back to
            # advertised files. A denied or incomplete API stays unresolved.
            if error.code not in {404, 410} or error.filename != apis[0]:
                raise
            link_budget -= 1
        else:
            rows = [{'source_url': actual, 'url': u} for u in urls if u != actual]
            if defer is not None and len(rows) > 2:
                defer(lambda: rotate_details([r for r in rows[2:] if public_post(r['url'])]))
            return [{'source_url': actual, 'url': actual}] + rows[:2]
    # Structured events on the seed count as a URL lead; only the publisher verifies facts.
    candidates = [actual]
    final = actual
    failed = set()
    if links:
        def priority(u):
            # This organizer also advertises /events, which redirects to HTTP.
            # Use only the clean HTTPS index when linked by the current seed.
            if actual == 'https://iagd.net/' and u == actual + 'our-events':
                return -1
            # Prefer a dedicated calendar over the general programs menu.
            # Both stay eligible leads and every redirect is still checked.
            if calendar_index(u) and not calendar_feed(u):
                return 1 if urlsplit(u).path.rstrip('/').lower() == '/programs' else 0
            return 2 if calendar_feed(u) else 3
        alternatives = sorted((u for u in links if d.canonical_url(u) != d.canonical_url(actual)), key=priority)
        # Try up to four already published official links. Old menu entries can
        # be removed together; keep the same global deadline and access checks.
        # Denials, timeouts and policy failures never advance to another link.
        for index in range(link_budget):
            if index >= len(alternatives): break
            second = alternatives[index]
            try:
                page, final = get(second)
                if not readable_page(page) and 'BEGIN:VCALENDAR' not in page[:1000]:
                    raise ValueError('Unreadable source')
                # A calendar can itself be the approved seed. Keep its other
                # announcements even when the first detail page has no links.
                siblings = [u for u in alternatives if u != second and
                            (detail_link(u) or calendar_feed(u) or calendar_index(u))]
                if actual == 'https://iagd.net/' and final == actual + 'our-events':
                    failed.add(d.canonical_url(actual + 'events'))
                candidates = [final] + event_links(page, final, optional=optional_links, programs=programs) + siblings + candidates
                break
            except PageTooLarge as error:
                # Only a readable seed can nominate a fallback. Reserve one
                # remaining slot for an explicit, same-site calendar feed.
                if index+1 >= link_budget or error.is_policy or not calendar_index(second):
                    raise
                exports = [u for u in alternatives[index+1:]
                           if u in feeds and index_export(error.target, u)]
                # Keep the existing endpoint first only when both variants
                # were advertised. Never manufacture a URL or retry a feed.
                feed = next((u for u in exports if not (u.endswith('/') and u[:-1] in exports)), None)
                if not feed:
                    raise
                twin = feed+'/' if feed+'/' in exports else None
                pair = hashlib.sha256((error.target + '\n' + feed).encode()).hexdigest()[:16]
                if twin and alternate_export == pair:
                    feed = twin
                try:
                    data, final = get(feed, allow_redirects=False)
                    complete = final == feed and complete_calendar_feed(data)
                except HTTPError as failure:
                    if twin and failure.filename == feed and failure.code in {404, 410} and not alternate_export:
                        error.alternate_export = pair
                    raise error from None
                except (OSError, ValueError, OverflowError, LookupError, http.client.HTTPException):
                    # A failed optional backup cannot downgrade the original
                    # hard limit to a protected outage or replace its evidence.
                    raise error from None
                if not complete:
                    raise
                candidates.insert(0, final)
                break
            except (HTTPError, ValueError) as error:
                if not (isinstance(error, HTTPError) and error.code in {404, 410} or type(error) is ValueError and str(error) == 'Unreadable source'):
                    raise
                failed.add(d.canonical_url(second))
                if len(alternatives) == 1 and sitemap_urls:
                    sitemap, _ = get(sitemap_urls[0])
                    alternatives.extend(u for u in calendar_sitemap_links(sitemap, actual) if d.canonical_url(u) not in failed and d.canonical_url(u) != d.canonical_url(actual))
                if index + 1 >= min(link_budget, len(alternatives)): raise
        candidates = [u for u in candidates if d.canonical_url(u) not in failed]
    # A public news feed can coexist with a calendar. Read it only after
    # mandatory scans, never as a fallback for a denied page.
    standalone = not links and not apis
    can_expand = ('BEGIN:VCALENDAR' not in body[:1000] and
                  (parser.feeds or (standalone and sitemap_urls)))
    def feed_links():
        if not can_expand or time.monotonic() + 15 >= deadline:
            return []
        return announcement_urls(parser, actual, get, sitemap_urls if standalone else [])
    if standalone and defer is None:
        candidates.extend(feed_links()[:2])
    # Optional documents never displace an existing primary calendar read.
    optional_links = {u for u in optional_links if u in direct or not urlsplit(u).path.lower().endswith(('.pdf','.png'))}
    optional_links.difference_update(candidates)
    candidates.extend(sorted(optional_links, key=lambda u: (u.lower().endswith('.pdf'), u)))
    # Canonical aliases must not consume multiple lead slots.
    unique = {}
    for u in candidates:
        key = d.canonical_url(u)
        if key not in failed:
            unique.setdefault(key, u)
    urls = list(unique.values())
    # Reserve the reviewed seed and verified alternate before adding detail leads.
    urls.sort(key=lambda u: (0 if d.canonical_url(u) == d.canonical_url(actual) else
                             1 if u == final else 5 if u in optional_links else 2 if calendar_feed(u) else 3 if detail_link(u) else 4))
    rows = [{'source_url': actual, 'url': u} for u in urls if same_organizer_url(actual, u)]
    if defer is not None and (can_expand or links or optional_links or programs):
        def additional():
            # One callback per seed. Combine news and deeper pages before
            # rotation so neither can displace the other permanently.
            extra = [item for item in rows[3:] if (detail_link(item['url']) or calendar_feed(item['url'])
                     or calendar_index(item['url']) or item['url'] in optional_links)]
            seen = set(unique)
            primary = []
            for link in feed_links():
                if link in seen or link in failed:
                    continue
                seen.add(link)
                item = {'source_url': actual, 'url': link}
                if standalone and len(primary) + len(rows) < 3:
                    primary.append(item)
                elif program_post(link) or detail_link(link):
                    extra.append(item)
            # Protect previous index/feed slots. New program slugs join
            # the optional rotation only after the ordinary lead pass.
            extra.extend({'source_url': actual, 'url': u} for u in sorted(programs - seen - failed))
            return primary + rotate_details(extra)
        defer(additional)
    return rows[:3]


GAP_CODES = frozenset({'access_blocked', 'http_error', 'timeout', 'deadline',
                       'network_unavailable', 'robots_unreadable', 'size_limit',
                       'redirect_rejected', 'source_changed', 'unreadable_source',
                       'source_unavailable'})


MOSQUE_OUTAGES = {'access_blocked', 'http_error', 'timeout', 'network_unavailable',
                 'robots_unreadable', 'unreadable_source'}
SKIP_CODES = {'mosque_skip_' + reason for reason in MOSQUE_OUTAGES}


def mark_mosque_skips(result, now):
    """Mark only individually attempted reads of currently approved mosque sites."""
    from mosque_affiliations import REGISTRY, approved, matches_organizer_urls
    hosts = {}
    for profile in REGISTRY['mosques']:
        if approved(profile, now):
            hosts.setdefault(profile['official_host'].removeprefix('www.'), []).append(profile)
    batch = result['batch']
    keys = {hashlib.sha256(c['source_url'].encode()).hexdigest()[:16] for c in batch['candidates']
            if c['url'] == c['source_url'] and any(matches_organizer_urls(profile, c)
                for profile in hosts.get(urlsplit(c['source_url']).hostname.removeprefix('www.'), []))}
    for i, gap in enumerate(batch['gaps']):
        reason, _, key = gap.partition(':')
        if reason in MOSQUE_OUTAGES and key in keys:
            batch['gaps'][i] = 'mosque_skip_' + gap


def skipped_sources(batch):
    keys = {gap.split(':')[1] for gap in batch['gaps']
            if ':' in gap and gap.split(':')[0] in SKIP_CODES}
    return {c['source_url'] for c in batch['candidates'] if c['url'] == c['source_url'] and
            hashlib.sha256(c['source_url'].encode()).hexdigest()[:16] in keys}


def source_gap(error, seed):
    """Retain only an allowlisted reason and opaque source key, never error text."""
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(error, HTTPError):
        code = 'access_blocked' if error.code in {401, 403, 429} else 'http_error'
    elif isinstance(reason, TimeoutError):
        code = 'deadline' if str(reason) == 'Discovery deadline' else 'timeout'
    elif isinstance(error, (URLError, OSError)):
        code = 'network_unavailable'
    elif isinstance(error, ValueError):
        code = {'Access blocked': 'access_blocked',
                'Organizer disallows automated access': 'access_blocked',
                'Account identity changed': 'source_changed',
                'Unreadable robots policy': 'robots_unreadable',
                'Discovery page too large': 'size_limit',
                'Unexpected organizer redirect': 'redirect_rejected',
                'Too many organizer redirects': 'redirect_rejected',
                'Unreadable source': 'unreadable_source'}.get(str(error),
                    'source_changed' if str(error).startswith('ISNA ') else 'unreadable_source')
    else:
        code = 'source_unavailable'
    if isinstance(error, PageTooLarge) and error.alternate_export:
        code = 'size_limit_alt_' + error.alternate_export
    return code + ':' + hashlib.sha256(seed.encode()).hexdigest()[:16]


def collect(source_urls, scan_fn=scan, budget=BUDGET_SECONDS, *, include_extra=True, late_transport=False, alternate_exports=None, review=None):
    deadline = time.monotonic() + budget
    from public_sources import _temporary_transport
    deferred, transient = {}, {}
    def check(url, late_deadline=None):
        stop = late_deadline if late_deadline is not None else deadline
        try:
            if scan_fn is scan:
                options = {'late': True} if late_deadline is not None else {}
                if alternate_exports and url in alternate_exports:
                    options['alternate_export'] = alternate_exports[url]
                evidence = []
                if review and review[0].get(url):
                    from identity_continuity import matches
                    profile = review[0][url]
                    def check_identity(actual, body):
                        try:
                            if matches(profile, actual, body):
                                evidence.append(profile['id'])
                        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
                            pass  # Malformed claims cannot renew an identity.
                    options['identity'] = check_identity
                rows = scan_fn(url, stop, lambda read: deferred.setdefault(url, read), **options)
                if evidence:
                    review[1].update(evidence)
                return rows, None
            return scan_fn(url, stop), None
        except Exception as error:
            if (late_transport and late_deadline is None and _temporary_transport(error)
                    and str(error) != 'Discovery deadline'):
                transient[url] = time.monotonic()
            if isinstance(error, (PageTooLarge, RejectedRedirect)):
                print(error.diagnostic, flush=True)
            # Keep the approved seed as a lead so later verification may recover it.
            return [{'source_url': url, 'url': url}], source_gap(error, url)
    # Only use spare time for optional feeds after the full primary pass.
    def expand(pair):
        url, (rows, gap) = pair
        # A recovery with all three slots already filled has no room for
        # additional links. Avoid any optional requests in that case.
        if not gap and url in deferred and (include_extra or len(rows) < 3):
            try:
                extra = deferred[url]()
                rows.extend(item for item in extra if item not in rows)
            except Exception:
                return rows, gap  # Preserve the primary result on an optional failure.
        return rows, gap
    with ThreadPoolExecutor(max_workers=24) as pool:
        results = list(pool.map(check, source_urls))
        # On the first full pass only, give transient transport failures a
        # quiet interval. Never repeat a completed scan or a protected skip.
        if transient and time.monotonic() + 20 < deadline:
            hosts = {}
            for i, url in enumerate(source_urls):
                if url in transient:
                    hosts.setdefault(urlsplit(url).hostname, i)
            indexes = list(hosts.values())[:24]
            pause = max(transient[source_urls[i]] for i in indexes) + 5 - time.monotonic()
            if pause > 0:
                time.sleep(pause)
            stop = min(deadline, time.monotonic() + 40)
            def late_check(i):
                return check(source_urls[i], stop)
            for i, recovered in zip(indexes, pool.map(late_check, indexes)):
                if not (recovered[1] or '').startswith('deadline:'):
                    results[i] = recovered
        if deferred:
            results = list(pool.map(expand, zip(source_urls, results)))
    # Round robin prevents the first organizer consuming the bounded batch.
    candidates = [rows[i] for i in range(3) for rows, _ in results if len(rows) > i]
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError('Discovery candidate capacity exceeded')
    gaps = [gap for _, gap in results if gap]
    # Reserve space for up to three leads per failed seed on recovery.
    # Optional pages never take space from primary coverage or retry slots.
    spare = min(EXTRA_DETAILS, MAX_CANDIDATES - 3 * len(source_urls))
    if include_extra and spare > 0 and scan_fn is scan:
        # Rotate optional leads daily so a full budget cannot permanently
        # favor the same hosts. The first three rounds stay unchanged.
        groups = [rows[3:3 + EXTRA_PER_SITE] for rows, gap in results if not gap and len(rows) > 3]
        start = (datetime.now(EASTERN).date().toordinal() * spare) % max(len(groups), 1)
        groups = groups[start:] + groups[:start]
        extra = [group[i] for i in range(EXTRA_PER_SITE) for group in groups if len(group) > i]
        # Reserve for escaped JSON as well as the two URLs on a recovery row.
        batch = dict(version=2, events=[], candidates=candidates, gaps=gaps)
        size = len(json.dumps(batch, separators=(',', ':')).encode()) + 1
        for row in extra[:spare]:
            size += len(json.dumps(row, separators=(',', ':')).encode()) + 1
            if size + len(gaps) * 3 * 37000 > MAX_BYTES:
                break
            candidates.append(row)
    return {'batch': {'version': 2, 'events': [], 'candidates': candidates,
                      'gaps': gaps},
            'coverage': {'required': len(source_urls), 'successful': len(source_urls) - len(gaps)}}


def validate_result(result):
    batch, coverage = result['batch'], result['coverage']
    if (set(batch) != {'version', 'events', 'candidates', 'gaps'} or batch['version'] != 2
            or batch['events'] != [] or not isinstance(batch['candidates'], list)
            or len(batch['candidates']) > MAX_CANDIDATES or not isinstance(batch['gaps'], list)
            or len(batch['gaps']) > MAX_SEEDS
            or any(not isinstance(gap, str) or not re.fullmatch(
                '(?:' + '|'.join(sorted(GAP_CODES | SKIP_CODES)) +
                r')(?:\:[0-9a-f]{16})?|size_limit_alt_[0-9a-f]{16}:[0-9a-f]{16}', gap)
                for gap in batch['gaps'])
            or not 0 <= coverage['successful'] <= coverage['required'] <= MAX_SEEDS * 2
            or not coverage['required']):
        raise ValueError('Invalid discovery result')
    for candidate in batch['candidates']:
        if set(candidate) != {'source_url', 'url'}:
            raise ValueError('Unexpected discovery fields')
        for url in candidate.values():
            d.validate_public_url(url)
        if not same_organizer_url(candidate['source_url'], candidate['url']):
            raise ValueError('Mismatched candidate organizer')
    return result


def recover_collection(previous, allowed_sources, scan_fn=scan, budget=180):
    """Retry only failed roles in a hash-verified, same-day automatic batch."""
    validate_result(previous)
    batch, coverage = previous['batch'], previous['coverage']
    allowed = set(allowed_sources)
    by_hash = {hashlib.sha256(item['source_url'].encode()).hexdigest()[:16]: item['source_url']
               for item in batch['candidates'] if item['source_url'] in allowed}
    gaps = batch['gaps']
    keys = [gap.split(':')[-1] for gap in gaps]
    if len(set(keys)) != len(keys) or len(gaps) > coverage['required'] - coverage['successful']:
        raise ValueError('Ambiguous recovery coverage')
    retry = sorted({by_hash[key] for key in keys if key in by_hash} - skipped_sources(batch))
    if not retry:
        return previous
    alternates = {by_hash[key]:gap.partition(':')[0].removeprefix('size_limit_alt_')
                  for gap, key in zip(gaps, keys)
                  if gap.startswith('size_limit_alt_') and key in by_hash}
    result = collect(retry, scan_fn, budget, include_extra=False, alternate_exports=alternates)
    retried = {hashlib.sha256(url.encode()).hexdigest()[:16] for url in retry}
    retained = [item for item in batch['candidates'] if item['source_url'] not in retry]
    candidates = retained + result['batch']['candidates']
    unique = {(item['source_url'], item['url']): item for item in candidates}
    return validate_result({'batch': {'version': 2, 'events': [], 'candidates': list(unique.values()),
        'gaps': [gap for gap in gaps if gap.split(':')[-1] not in retried] + result['batch']['gaps']},
        'coverage': {'required': coverage['required'],
                     'successful': coverage['successful'] + result['coverage']['successful']}})


def recovery_evidence(result):
    """A retry moves candidates to the end. Ordering is not new evidence."""
    batch = result['batch']
    return (result['coverage'], sorted(batch['gaps']),
            sorted((c['source_url'], c['url']) for c in batch['candidates']))


def recovery_allowed(previous, run, env):
    if (normalize_schedule(env.get('SCHEDULE_EXPRESSION')) not in RECOVERY_SLOTS
            or env.get('PUBLIC_RECOVERY_DUE') != 'true' or not automatic(env)
            or env.get('GITHUB_RUN_ATTEMPT') != '1'):
        return False
    prior = entry(previous)
    coverage = prior['coverage']
    healthy = prior['outcome'] == 'success' and coverage and coverage['successful'] == coverage['required']
    return (not healthy and prior['event'] in AUTOMATIC_EVENTS and prior['attempt'] == '1'
            and prior['run_id'] != str(run['id'])
            and instant(prior['started_at']) < instant(run['created_at']))


def proof(previous, run, env, now, result, *, manual=False):
    day = eligible_day(instant(run['created_at']), env, publication_scan=True)
    if manual:
        if env.get('GITHUB_EVENT_NAME') != 'workflow_dispatch' or env.get('GITHUB_RUN_ATTEMPT') != '1':
            raise ValueError('Not original manual discovery')
    elif not day:
        raise ValueError('Not original automatic discovery')
    validate_result(result)
    raw = json.dumps(result['batch'], sort_keys=True, separators=(',', ':')) + '\n'
    if len(raw.encode()) > MAX_BYTES:
        raise ValueError('Discovery transport capacity exceeded')
    coverage = result['coverage']
    verified_env = dict(env, VERIFY_RESULT='success', PUBLISH_RESULT='success',
                        PUBLISH_RECEIPT=hashlib.sha256(raw.encode()).hexdigest(),
                        PUBLISH_COVERAGE=f"{coverage['successful']}/{coverage['required']}")
    current = merge_status({}, run, verified_env, now)['latest_deployment']
    if previous and (previous.get('schema') != 1 or previous.get('stage') != 'discovery'):
        raise ValueError('Unexpected previous discovery schema')
    latest_manual = entry(previous['latest_manual']) if previous.get('latest_manual') else None
    if latest_manual and (latest_manual['event'] != 'workflow_dispatch' or latest_manual['attempt'] != '1'):
        raise ValueError('Invalid manual discovery evidence')
    if manual:
        if instant(current['started_at']).astimezone(EASTERN).date() != now.astimezone(EASTERN).date():
            raise ValueError('Manual discovery must complete on its Eastern date')
        if latest_manual and (latest_manual['run_id'] == current['run_id']
                              or instant(latest_manual['started_at']) >= instant(current['started_at'])):
            raise ValueError('Manual discovery already recorded or superseded')
        scheduled = {key: entry(value) for key, value in previous.get('scheduled', {}).items()}
        if any(value['event'] not in AUTOMATIC_EVENTS or value['attempt'] != '1' for value in scheduled.values()):
            raise ValueError('Invalid original automatic evidence')
        status = {'schema': 1, 'stage': 'discovery', 'updated_at': now.isoformat().replace('+00:00', 'Z'),
                  'scheduled': scheduled, 'latest_manual': current}
        return status, {'discovery.json': json.dumps(status, sort_keys=True, separators=(',', ':')) + '\n',
                        'discovery-manual-batch.json': raw}
    cutoff = (now.astimezone(EASTERN).date() - timedelta(days=6)).isoformat()
    scheduled = {key: entry(value) for key, value in previous.get('scheduled', {}).items() if cutoff <= key <= day}
    if day in scheduled and not recovery_allowed(scheduled[day], run, env):
        raise ValueError('Automatic discovery already recorded')
    scheduled[day] = current
    status = {'schema': 1, 'stage': 'discovery', 'updated_at': now.isoformat().replace('+00:00', 'Z'), 'scheduled': scheduled}
    if latest_manual:
        status['latest_manual'] = latest_manual
    return status, {'discovery.json': json.dumps(status, sort_keys=True, separators=(',', ':')) + '\n', 'discovery-batch.json': raw}


def collect_original(urls, now, budget, native):
    # Evidence lives only in this worker. Recovery keeps the original identity
    # count. No body, name or address is added to the export.
    from identity_continuity import due_profiles
    review = (due_profiles(now) if native else {}, set())
    result = collect(urls, budget=budget, late_transport=budget > 180, review=review)
    return include_identity_roles(result, now, review[1])


def load_approval_state(now):
    import organizer_approvals as approvals
    saved = approvals.apply(json.loads(approvals.LOCAL.read_text()), approvals.profiles(), now)
    approvals.install_new_profiles(saved, now, collecting=True)


def main():
    if len(sys.argv) in {3, 4} and sys.argv[1] in {'--collect', '--recover'}:
        load_approval_state(datetime.now(timezone.utc))
        now = datetime.now(timezone.utc)
        urls, budget = seeds(now), runtime_budget(now, os.environ)
        result = (recover_collection(json.loads(Path(sys.argv[3]).read_text()), urls, budget=budget)
                  if sys.argv[1] == '--recover' else collect_original(urls, now, budget, automatic(os.environ)))
        Path(sys.argv[2]).write_text(json.dumps(result))
        return
    from health_status import ApiError
    import base64
    env = os.environ
    now = datetime.now(timezone.utc)
    day = eligible_day(now, env, publication_scan=True)
    manual = env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
    if not day and not manual:
        print('Discovery not due for this clock event.')
        return
    api = api_client(env['GITHUB_TOKEN'])
    run = api('GET', '/actions/runs/' + env['GITHUB_RUN_ID'] + '/attempts/1')
    # Validate native identity before any organizer network request.
    proof({}, run, env, now, {'batch': {'version': 2, 'events': [], 'candidates': [], 'gaps': []},
                            'coverage': {'required': 1, 'successful': 0}}, manual=manual)
    try:
        previous = api('GET', '/contents/discovery.json?ref=health-status')
        previous = json.loads(base64.b64decode(previous['content']))
    except ApiError as error:
        if error.status != 404:
            raise
        previous = {}
    if manual and previous.get('latest_manual', {}).get('run_id') == env['GITHUB_RUN_ID']:
        print('This original manual discovery is already recorded.')
        return
    if not manual and day in previous.get('scheduled', {}) and not recovery_allowed(previous['scheduled'][day], run, env):
        print('Original automatic discovery is already recorded.')
        return
    load_approval_state(now)
    source_urls = seeds(now)
    recovery = None
    if not manual and day in previous.get('scheduled', {}):
        from health_status import content_bytes
        current = entry(previous['scheduled'][day])
        if instant(current['started_at']).astimezone(EASTERN).date().isoformat() != day:
            raise ValueError('Recovery needs same-day discovery evidence')
        if current['outcome'] == 'success':
            raw = content_bytes(api, api('GET', '/contents/discovery-batch.json?ref=health-status'), MAX_BYTES)
            if hashlib.sha256(raw).hexdigest() != current['receipt_sha256']:
                raise ValueError('Discovery recovery batch mismatch')
            prior = validate_result({'batch': json.loads(raw), 'coverage': current['coverage']})
            if prior['batch']['candidates'] and all(':' in gap for gap in prior['batch']['gaps']):
                recovery = prior
                if all(gap.partition(':')[0] in SKIP_CODES for gap in prior['batch']['gaps']):
                    # Protected sites wait for the next daily scan. No retry
                    # can repair identity-only shortfalls, either.
                    print('No retryable discovery reads. Keeping the original receipt.')
                    return
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / 'result.json'
        args = [sys.executable, str(Path(__file__).resolve()), '--collect', str(output)]
        if recovery:
            saved = Path(folder) / 'previous.json'
            saved.write_text(json.dumps(recovery))
            args = [sys.executable, str(Path(__file__).resolve()), '--recover', str(output), str(saved)]
        try:
            child = subprocess.run(args, check=True, timeout=runtime_budget(now, env) + 15,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            result = validate_result(json.loads(output.read_text()))
            if child and child.stdout:
                report_limits(child.stdout, result['batch']['gaps'])
        except (subprocess.SubprocessError, OSError, ValueError) as error:
            gap = 'deadline' if isinstance(error, subprocess.TimeoutExpired) else 'source_unavailable'
            result = recovery or {'batch': {'version': 2, 'events': [], 'candidates': [], 'gaps': [gap]},
                      'coverage': {'required': len(source_urls), 'successful': 0}}
            if not recovery:
                result = include_identity_roles(result, now)
    if recovery and recovery_evidence(result) == recovery_evidence(recovery):
        print('No change in recovery evidence. Keeping the original receipt.')
        return
    mark_mosque_skips(result, now)
    publish_files(api, 'discovery.json', lambda previous: proof(previous, run, env, datetime.now(timezone.utc), result, manual=manual),
                  'Record manual public discovery' if manual else 'Record automatic public discovery')
    print('Manual discovery receipt saved.' if manual else 'Automatic discovery receipt saved.')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('Public discovery failed; inspect the workflow status.', file=sys.stderr)
        sys.exit(1)
