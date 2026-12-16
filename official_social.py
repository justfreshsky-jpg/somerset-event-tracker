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
from urllib.parse import urljoin, urlsplit, parse_qsl
from zoneinfo import ZoneInfo

from discovery import canonical_url
from source_policy import same_organizer_url
import source_policy
from event_formats import events

HOSTS = {'facebook.com', 'instagram.com', 'x.com', 'twitter.com', 'youtube.com', 'bsky.app'}
RESERVED = {'sharer.php', 'share.php', 'profile.php', 'dialog', 'redirect', 'login.php', 'groups', 'events', 'posts', 'share', 'sharer', 'p', 'reel', 'reels', 'watch',
            'login', 'accounts', 'intent', 'i', 'home', 'explore', 'search', 'hashtag', 'pages'}


def parts(url):
    try:
        p = urlsplit(canonical_url(url))
        host = p.hostname.removeprefix('www.')
        tracking = {'instagram.com': {'igsh', 'igshid'}, 'facebook.com': {'mibextid'},
                    'twitter.com': {'s','t'}, 'x.com': {'s','t'}}
        if host in HOSTS and all(k in tracking.get(host, set()) for k,_ in parse_qsl(p.query,keep_blank_values=True)):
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


def granted_account(profile):
    """A directory grant binds one canonical account, never a whole platform."""
    owner = profile.get('identity_url')
    if (profile.get('_directory_profile') is True and isinstance(owner, str)
            and profile.get('source_urls') == [owner] and account(owner) == owner
            and parts(owner)[0] == profile.get('official_host')):
        return owner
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
    def __init__(self, body, *, post_links=False):
        super().__init__()
        self.post_links = post_links
        self.links, self.meta = [], {}
        self.conflicting_meta = set()
        self.stack, self.follow, self.footer, self.websites = [], [], [], []
        self.feed(body)
        self.close()

    def handle_endtag(self, tag):
        for idx in range(len(self.stack)-1, -1, -1):
            if self.stack[idx][0] == tag:
                del self.stack[idx:]
                return

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        section, hidden = self.stack[-1][1:] if self.stack else (False, False)
        section = section or tag in ('nav', 'header', 'footer')
        hidden = (hidden or (tag == 'article' and not self.post_links)
                  or tag in ('aside', 'blockquote', 'template', 'noscript', 'q')
                  or 'hidden' in attrs or attrs.get('aria-hidden') == 'true')
        if tag not in ('area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'):
            self.stack.append((tag, section, hidden))
        if hidden:
            return
        if tag == 'a' and section and attrs.get('href'):
            label = (attrs.get('aria-label') or attrs.get('title') or '').strip().lower()
            self.websites.append(attrs['href'])
            owner = account(attrs['href'])
            if owner:
                self.footer.append(owner)
                host = parts(owner)[0].split('.')[0]
                if re.fullmatch(r'(?:follow us on|visit us on|our) ' + host + r'(?: page| profile)?[!.]?', label):
                    self.follow.append(owner)
        if tag in ('a','link') and attrs.get('href'):
            self.links.append((attrs['href'], (attrs.get('rel') or '').lower().split()))
            if 'me' in self.links[-1][1]:
                self.websites.append(attrs['href'])
        if tag == 'meta' and attrs.get('property') and attrs.get('content'):
            key = attrs['property'].lower()
            if key in self.meta and self.meta[key] != attrs['content']:
                self.conflicting_meta.add(key)
            self.meta[key] = attrs['content']


class AccountPage(Links):
    """Collect profile evidence separately from posts, quotes and hidden data."""
    def __init__(self, body):
        self.text = []
        super().__init__(body)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        labels = ' '.join(fields.get(key) or '' for key in ('role', 'class', 'id'))
        if (tag in ('a', 'script', 'style') or re.search(r'\b(?:feed|article|posts?|comments?|quote)\b', labels, re.I)
                or re.search(r'(?:display\s*:\s*none|visibility\s*:\s*hidden)', fields.get('style') or '', re.I)):
            attrs = [*attrs, ('hidden', '')]
        super().handle_starttag(tag, attrs)

    def handle_data(self, data):
        if not self.stack or not self.stack[-1][2]:
            self.text.append(data)


def confirmed_account(owner, body, profile):
    """Require the exact public account and the mosque's own name and US address."""
    from event_formats import address_key
    from website_leads import name_key, street
    if not owner or account(owner) != owner or not isinstance(body, str) or not body or gated(body):
        return False
    try:
        page = AccountPage(body)
    except (AssertionError, ValueError, RecursionError):
        return False
    urls = [u for u, rel in page.links if 'canonical' in rel]
    if page.meta.get('og:url'):
        urls.append(page.meta['og:url'])
    if (not urls or page.conflicting_meta.intersection(('og:url', 'og:title', 'og:description'))
            or any(parts(u) != parts(owner) or urlsplit(u).query
                   or urlsplit(u).path.rstrip('/') != urlsplit(owner).path for u in urls)):
        return False
    text = ' '.join([page.meta.get('og:title', ''), page.meta.get('og:description', ''), *page.text])
    name = name_key(profile.get('name'))
    address = street(profile.get('address'))
    if (len(name.split()) < 2 or len(address.split()) < 3 or not profile.get('city')
            or not profile.get('state') or gated(text)):
        return False
    location = address_key(' '.join([address, profile['city'], profile['state']]))
    return (' ' + name + ' ' in ' ' + name_key(text) + ' '
            and ' ' + location + ' ' in ' ' + address_key(text) + ' ')


def reviewed_mosque(profile):
    from central_mosques import MOSQUES
    for mosque in MOSQUES:
        if mosque['id'] not in (profile['id'], *profile.get('source_ids', [])):
            continue
        site = mosque.get('official_url') or mosque['url']
        if urlsplit(site).hostname.removeprefix('www.') == profile.get('official_host'):
            return mosque
    return {}


def account_links(body, profile):
    reviewed = reviewed_mosque(profile).get('public_social_urls', [])
    declared = []
    follow, footer = [], []
    lower = body.lower()
    if any(host in lower for host in HOSTS):
        try:
            parsed = Links(body)
            declared = [url for url, rel in parsed.links if 'me' in rel]
            follow, footer = parsed.follow, parsed.footer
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
    trusted = {a for url in [*reviewed, *declared] if isinstance(url, str) and (a := account(url))}
    # Only an unambiguous first-person declaration in site navigation can
    # supplement the maintained roster. Guest, share and generic links cannot.
    leads = set()
    for host in HOSTS:
        options = {a for a in footer if parts(a)[0] == host}
        if len(options) == 1 and not any(parts(a)[0] == host for a in trusted):
            (trusted if options.intersection(follow) else leads).update(options)
    return sorted(trusted), sorted(leads)


def official_accounts(body, profile):
    return account_links(body, profile)[0]


def reciprocal(body, identity):
    # Generic icons are leads only. Require the public account itself to link
    # directly to the approved website, without a tracker or intermediate host.
    if gated(body):
        return False
    for href in Links(body).websites:
        try:
            url = canonical_url(href)
            if same_organizer_url(identity, url) and not urlsplit(url).query and (
                    urlsplit(url).path == '/' or url == canonical_url(identity)):
                return True
        except ValueError:
            continue
    return False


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
    granted = granted_account(profile)
    if granted:
        # Never take a second account from the profile navigation. Even an
        # author-qualified permalink cannot override a conflicting author.
        author = page.meta.get('article:author')
        if (granted not in owners or (author and not same_account(author, granted))
                or page.conflicting_meta.intersection(('og:url', 'article:author', 'og:description'))):
            raise ValueError('Official post author unconfirmed')
        owners = [granted]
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
        self.observed = set()
        self.lock = Lock()

    @classmethod
    def from_roster(cls, now, *, include_websites=True):
        from mosque_affiliations import REGISTRY, approved
        profiles = [p for p in REGISTRY['mosques'] if approved(p, now)]
        scan = cls({p['id'] for p in profiles})
        if not source_policy.SOCIAL_READS:
            return scan
        for profile in profiles:
            owner = granted_account(profile)
            if owner:
                scan.observe(owner, owner, '', profile)
                continue
            if not include_websites:
                continue
            mosque = reviewed_mosque(profile)
            if mosque.get('public_social_urls'):
                identity = canonical_url(mosque.get('official_url') or mosque['url'])
                scan.observe(identity, identity, '', profile)
        return scan

    def observe(self, source, identity, body, profile):
        if not source_policy.SOCIAL_READS:
            if body and not source_policy.skip_social(identity):
                with self.lock:
                    self.observed.add(profile['id'])
            return
        owner = granted_account(profile)
        if owner:
            if source != owner or identity != owner:
                return
            declared, leads = [owner], []
        else:
            declared, leads = account_links(body, profile)
            if body:
                with self.lock:
                    self.observed.add(profile['id'])
        for owner in declared + leads:
            with self.lock:
                key = (profile['id'], owner)
                entry = (source, identity, owner, profile, owner not in declared)
                old = self.accounts.get(key)
                if old is None or (entry[4], identity, source) < (old[4], old[1], old[0]):
                    self.accounts[key] = entry

    def collect(self, now, read, expand, seconds=90, *, skipped=()):
        if not source_policy.SOCIAL_READS:
            return [], {'enabled': False, 'accounts_known': 0, 'accounts_read': 0}
        # Account reads first, then one post per account per round. A busy
        # page cannot spend the whole window ahead of the other organizers.
        deadline = time.monotonic() + seconds
        failures = (OSError, ValueError, KeyError, TypeError, AssertionError, RecursionError)
        def links(entry):
            owner = entry[2]
            if owner in skipped and granted_account(entry[3]):
                return None, 'accounts_protected'
            if time.monotonic() >= deadline:
                return None, 'deferred'
            try:
                body = read(owner)
                if not body.strip() or gated(body):
                    raise ValueError('Access blocked')
                granted = granted_account(entry[3])
                if granted and not confirmed_account(owner, body, entry[3]):
                    return None, 'accounts_unconfirmed'
                if entry[4] and not reciprocal(body, entry[1]):
                    return None, 'accounts_unconfirmed'
                urls = {}
                for href, _ in Links(body, post_links=bool(granted)).links:
                    try:
                        link = urljoin(owner, href)
                        if post_for(link, owner):
                            urls[canonical_url(link).split('?')[0]] = None
                    except ValueError:
                        continue
                return list(urls), 'accounts_read'
            except failures:
                return None, 'accounts_skipped'

        def post(task):
            (source, identity, owner, profile, _), url = task
            if time.monotonic() >= deadline:
                return [], 'posts_deferred'
            try:
                facts = document(url, read(url), [owner], profile)
                rows = expand(source, identity, url, facts, profile)
                return rows, 'posts_with_facts' if rows else 'posts_skipped'
            except failures:
                return [], 'posts_skipped'

        ordered = sorted(self.accounts.values(), key=lambda e:(e[3]['id'],e[2]))
        if ordered:
            offset = now.date().toordinal() % len(ordered)
            ordered = ordered[offset:] + ordered[:offset]
        result, counts = [], Counter(accounts_known=len(ordered))
        with ThreadPoolExecutor(max_workers=4) as workers:
            pages = []
            for entry, (urls, status) in zip(ordered, workers.map(links, ordered)):
                counts[status] += 1
                if granted_account(entry[3]):
                    counts['granted_accounts'] += 1
                    counts['granted_' + ('accounts_deferred' if status == 'deferred' else status)] += 1
                    if status == 'accounts_read':
                        self.observed.add(entry[3]['id'])
                if urls:
                    pages.append((entry, urls[:20]))
                    if len(urls) > 20:
                        counts['posts_deferred'] += len(urls)-20
            for index in range(20):
                tasks = [(entry, urls[index]) for entry, urls in pages if index < len(urls)]
                if not tasks:
                    break
                for rows, status in workers.map(post, tasks):
                    result.extend(rows)
                    counts[status] += 1
        return result, dict(counts)
