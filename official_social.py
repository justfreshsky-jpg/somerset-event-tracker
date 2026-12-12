"""Signed-out mosque account reads. Optional social failures never renew an event."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html import escape
from html.parser import HTMLParser
import json
import re
from threading import Lock
import time
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

from discovery import canonical_url
from event_formats import events

HOSTS = {'facebook.com', 'instagram.com', 'x.com', 'twitter.com', 'youtube.com', 'bsky.app'}
RESERVED = {'groups', 'events', 'posts', 'share', 'sharer', 'p', 'reel', 'reels', 'watch',
            'login', 'accounts', 'intent', 'i', 'home', 'explore', 'search', 'hashtag', 'pages'}


def parts(url):
    try:
        p = urlsplit(canonical_url(url))
        host = p.hostname.removeprefix('www.')
        if host in HOSTS and not p.query:
            return host, p.path.strip('/').split('/')
    except (TypeError, ValueError):
        pass
    return '', []


def account(url):
    host, path = parts(url)
    if host == 'youtube.com':
        path = path[:-1] if path[-1] in ('videos', 'featured', 'posts') else path
        valid = len(path) == 1 and path[0].startswith('@') or len(path) == 2 and path[0] in ('user','c','channel')
    elif host == 'bsky.app':
        valid = len(path) == 2 and path[0] == 'profile'
    else:
        valid = host and len(path) == 1 and path[0].casefold() not in RESERVED
    if valid and all(re.fullmatch(r'[@\w.-]{1,100}', s, re.ASCII) and s not in ('.', '..') for s in path):
        return 'https://' + urlsplit(url).hostname + '/' + '/'.join(path)
    return None


def post_for(url, owner):
    host, path = parts(url)
    owner_host, profile = parts(owner)
    if not host or host != owner_host:
        return False
    # Account-qualified permalinks carry their own author. Other platforms
    # need an explicit author in the returned post document as well.
    if host in ('facebook.com', 'x.com', 'twitter.com', 'bsky.app'):
        kind = {'facebook.com':'posts', 'x.com':'status', 'twitter.com':'status', 'bsky.app':'post'}[host]
        return (path[:-2] == profile and path[-2:-1] == [kind]
                and bool(re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', path[-1])))
    return (len(path) == 2 and path[0] in ({'p','reel'} if host == 'instagram.com' else {'post'})
            and bool(re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', path[1])))


class Links(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.links, self.meta = [], {}
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('a','link') and attrs.get('href'):
            self.links.append((attrs['href'], (attrs.get('rel') or '').lower().split()))
        if tag == 'meta' and attrs.get('property') and attrs.get('content'):
            self.meta[attrs['property'].lower()] = attrs['content']


def reviewed_mosque(profile):
    from central_mosques import MOSQUES
    for mosque in MOSQUES:
        if mosque['id'] not in (profile['id'], *profile.get('source_ids', [])):
            continue
        site = mosque.get('official_url') or mosque['url']
        if urlsplit(site).hostname.removeprefix('www.') == profile.get('official_host'):
            return mosque
    return {}


def official_accounts(body, profile):
    reviewed = reviewed_mosque(profile).get('public_social_urls', [])
    declared = []
    if 'rel' in body.lower() and 'me' in body.lower():
        try:
            declared = [url for url, rel in Links(body).links if 'me' in rel]
        except (AssertionError, ValueError):
            pass
    if 'sameAs' in body:
        names = {n.casefold() for n in [profile['name'], *profile.get('aliases', [])]}
        for raw in re.findall(r'<script[^>]+type=["\x27]application/ld\+json["\x27][^>]*>(.*?)</script>', body, re.S | re.I):
            try:
                data = json.loads(raw)
            except (ValueError, RecursionError):
                continue
            nodes = data if isinstance(data, list) else [data]
            if isinstance(data, dict) and isinstance(data.get('@graph'), list):
                nodes = nodes + data['@graph']
            for node in nodes:
                if not isinstance(node, dict) or str(node.get('name', '')).casefold() not in names:
                    continue
                kinds = node.get('@type', [])
                kinds = kinds if isinstance(kinds, list) else [kinds]
                if any(k in ('Mosque', 'Organization', 'PlaceOfWorship','ReligiousOrganization') for k in kinds):
                    links = node.get('sameAs', [])
                    declared.extend(links if isinstance(links, list) else [links])
    return sorted({a for url in [*reviewed, *declared] if isinstance(url, str) and (a := account(url))})


def gated(body):
    return bool(re.search(r'log in to (?:continue|see|view)|sign in to (?:continue|see|view)|'
                          r'verify you are human|temporarily blocked|this (?:account|post) is private',
                          re.sub(r'<[^>]*>', ' ', body), re.I))


def text_event(caption, profile, url):
    """Require a separate title, one explicit local datetime and an explicit venue."""
    lines = [s.strip() for s in caption.splitlines() if s.strip()]
    if not 2 <= len(lines) <= 20 or not 4 <= len(lines[0]) <= 160:
        return None
    if not re.search(r'\b(workshop|lecture|iftar|festival|program|family night|class|webinar|fundraiser)\b', lines[0], re.I):
        return None
    dates = re.findall(r'\b(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, 20\d\d\b', caption, re.I)
    times = re.findall(r'\b(?:1[0-2]|0?[1-9]):[0-5]\d [AP]M\b', caption, re.I)
    if len(dates) != 1 or len(times) != 1 or not any(line.casefold() == (dates[0]+' at '+times[0]).casefold() for line in lines[1:]):
        return None
    local = reviewed_mosque(profile)
    venue = (profile.get('address') or local.get('address','')).split(',')[0].strip()
    city = profile.get('city') or local.get('city')
    state = profile.get('state') or ('NJ' if local else None)
    if any(s.casefold() in ('online', 'location: online') for s in lines):
        place = {'@type':'VirtualLocation'}
    elif venue and city and state and any(
            s.casefold() == f"{venue}, {city}, {state}".casefold() for s in lines):
        place = {'@type':'Place','address':{'streetAddress':venue,'addressLocality':city,
                 'addressRegion':state,'addressCountry':'US'}}
    else:
        return None
    timezone_name = profile.get('tz') or ('America/New_York' if local else None)
    if not timezone_name:
        return None
    clock = datetime.strptime(dates[0]+' '+times[0], '%B %d, %Y %I:%M %p')
    zone = ZoneInfo(timezone_name)
    if clock.replace(tzinfo=zone, fold=0).utcoffset() != clock.replace(tzinfo=zone, fold=1).utcoffset():
        return None
    return {'@type':'Event','name':lines[0],'startDate':clock.replace(tzinfo=zone).isoformat(),
            'url':url,'location':place,'description':caption}


def document(url, body, owners, profile):
    if gated(body):
        raise ValueError('Access blocked')
    page = Links(body)
    permalinks = [u for u, rel in page.links if 'canonical' in rel]
    if page.meta.get('og:url'):
        permalinks.append(page.meta['og:url'])
    if not permalinks or any(canonical_url(u) != url for u in permalinks):
        raise ValueError('Social permalink unconfirmed')
    host, _ = parts(url)
    def same_account(a, b):
        return bool(account(a)) and parts(account(a)) == parts(b)
    if not any(post_for(url, owner) and (host not in ('instagram.com','youtube.com') or
               same_account(page.meta.get('article:author',''), owner)) for owner in owners):
        raise ValueError('Official post author unconfirmed')
    rows = [e for e in events(body) if e.get('url') and canonical_url(e['url']) == url]
    caption = page.meta.get('og:description','')
    if not rows:
        row = text_event(caption, profile, url)
        if row:
            rows = [row]
    if len(rows) == 1 and rows[0].get('organizer'):
        organizer = rows[0]['organizer']
        name = organizer.get('name') if isinstance(organizer, dict) else organizer
        names = [profile['name'], *profile.get('aliases', [])]
        if not isinstance(name, str) or name.strip().casefold() not in {n.casefold() for n in names}:
            raise ValueError('Conflicting event organizer')
    if len(rows) != 1:
        raise ValueError('Social event facts unconfirmed')
    # Keep visible change notices for the normal conflict/cancellation checks.
    from cloud_discovery import plain
    visible = plain(body)
    notices = ' '.join(re.findall(r'\b(?:cancelled|canceled|postponed|rescheduled)\b', visible, re.I))
    data = json.dumps(rows[0]).replace('<', r'\u003c')
    return '<script type="application/ld+json">'+data+'</script><p>'+escape(caption+' '+notices)+'</p>'


class DailyPosts:
    def __init__(self, mosque_ids):
        self.mosque_ids = mosque_ids
        self.accounts = {}
        self.lock = Lock()

    @classmethod
    def from_roster(cls, now):
        from mosque_affiliations import REGISTRY, approved
        profiles = [p for p in REGISTRY['mosques'] if approved(p, now)]
        scan = cls({p['id'] for p in profiles})
        for profile in profiles:
            mosque = reviewed_mosque(profile)
            if mosque.get('public_social_urls'):
                identity = canonical_url(mosque.get('official_url') or mosque['url'])
                scan.observe(identity, identity, '', profile)
        return scan

    def observe(self, source, identity, body, profile):
        for owner in official_accounts(body, profile):
            with self.lock:
                key = (profile['id'], owner)
                entry = (source, identity, owner, profile)
                if key not in self.accounts or entry[:2] < self.accounts[key][:2]:
                    self.accounts[key] = entry

    def collect(self, now, read, expand, seconds=60):
        deadline = time.monotonic() + seconds
        def scan(entry):
            source, identity, owner, profile = entry
            counts, rows = Counter(), []
            if time.monotonic() >= deadline:
                return rows, Counter(deferred=1)
            try:
                body = read(owner)
                if gated(body):
                    raise ValueError('Access blocked')
                counts['accounts_read'] += 1
                urls = []
                for href, _ in Links(body).links:
                    link = urljoin(owner, href)
                    if post_for(link, owner):
                        url = canonical_url(link)
                        if url not in urls:
                            urls.append(url)
                            if len(urls) == 5:
                                break
                for url in urls[:5]:
                    if time.monotonic() >= deadline:
                        counts['deferred'] += 1
                        break
                    try:
                        facts = document(url, read(url), [owner], profile)
                        rows.extend(expand(source, identity, url, facts, profile))
                        counts['posts_with_facts'] += 1
                    except (OSError, ValueError, KeyError, TypeError, AssertionError):
                        counts['posts_skipped'] += 1
            except (OSError, ValueError, KeyError, TypeError, AssertionError):
                counts['accounts_skipped'] += 1
            return rows, counts
        ordered = sorted(self.accounts.values(), key=lambda e:(e[3]['id'],e[2]))
        if ordered:
            offset = now.date().toordinal() % len(ordered)
            ordered = ordered[offset:] + ordered[:offset]
        result, counts = [], Counter(accounts_known=len(ordered))
        with ThreadPoolExecutor(max_workers=4) as workers:
            for rows, subtotal in workers.map(scan, ordered):
                result.extend(rows)
                counts.update(subtotal)
        return result, dict(counts)
