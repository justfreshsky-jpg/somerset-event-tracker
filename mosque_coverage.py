"""Daily public-page coverage, separate from verified event-source success."""
import re
from xml.etree import ElementTree
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import urljoin, urlsplit
from central_mosques import MOSQUES
from source_policy import skip_social

DIRECTORIES = {'www.zabihah.com','prayersconnect.com','www.noormap.com','www.masjidway.com','themasjidapp.org'}


def shared_mosque_reader(roster, read):
    """Reuse only current-run, successful reads of pages used by mosque adapters."""
    adapter_pages = set()
    for mosque in roster:
        if mosque.get('directory_only'):
            continue
        adapter_pages.add(mosque.get('read_url', mosque['url']))
        adapter_pages.update(mosque.get('extra_pages', []))
        adapter_pages.update(rule['url'] for rule in mosque.get('program_rules', []))
    cached_read = lru_cache(maxsize=48)(read)

    def read_page(url):
        return cached_read(url) if url in adapter_pages else read(url)

    return read_page


def inspect(url, read):
    from public_sources import plain
    from refresh import failure_details
    if skip_social(url):
        return {'url':url, 'status':'outside_scope'}
    try:
        body = read(url)
        text = plain(body)
        feed_links=[]
        if body.lstrip().startswith(('<?xml','<rss','<feed')):
            root=ElementTree.fromstring(body)
            feed_links=[n.text.strip() for n in root.findall('./channel/item/link') if n.text]
        links = sorted(set(feed_links) | {urljoin(url, u) for u in re.findall(r'<a\b[^>]*href=["\x27]([^"\x27]+)', body, re.I)
                        if u.startswith(('https://','/'))})
        links = [u for u in links if urlsplit(u).scheme == 'https' and not urlsplit(u).username
                 and not urlsplit(u).query and not urlsplit(u).fragment
                 and urlsplit(u).hostname == urlsplit(url).hostname]
        return {'url':url, 'status':'script_or_empty_page' if len(text) < 160 else 'readable_page',
                'event_coverage':'not_established_by_page_access',
                'discovered_links':[u for u in links if u in feed_links or re.search(r'event|calendar|program|activit|announcement', u,re.I)][:40]}
    except Exception as error:
        return {'url':url, 'status':'unavailable', 'reason':failure_details(error)}


def review(now, read, *, sources=()):
    checked = {s['id']:s for s in sources}
    urls = set()
    groups = []
    results = {}
    from mosque_affiliations import approved_roster
    for m in approved_roster(MOSQUES, now):
        website = m.get('official_url', m['url'])
        declared = [website, *m.get('audit_pages',[]), *m.get('extra_pages',[]),
                    *(r['url'] for r in m.get('program_rules',[]))]
        pages = list(dict.fromkeys(u for u in declared if not skip_social(u)))
        groups.append((m,website,pages)); urls.update(pages)
        # Only the central adapter guarantees every configured required
        # page was read. Reuse its verified empty scans too. A failed
        # adapter is never an invitation to try that site again in an audit.
        source = checked.get(m['id'])
        if source and not m.get('directory_only'):
            if source['status'] != 'ok':
                for url in pages:
                    results[url] = {'url':url, 'status':'unavailable', 'reason':'Calendar verification failed'}
            elif 'first_check' in source or 'morning_check' in source:
                required = {m.get('read_url', m['url']), *m.get('extra_pages', []),
                            *(rule['url'] for rule in m.get('program_rules', []))}
                for url in required.intersection(pages):
                    results[url] = {'url':url, 'status':'checked_by_adapter', 'checked_at':source['last_success']}
    # Avoid concurrent requests (including robots reads) to the same organizer.
    by_host = {}
    for url in sorted(urls - results.keys()):
        by_host.setdefault(urlsplit(url).hostname, []).append(url)

    def inspect_host(pages):
        return {url: inspect(url, read) for url in pages}

    with ThreadPoolExecutor(max_workers=4) as pool:
        for inspected in pool.map(inspect_host, by_host.values()):
            results.update(inspected)
    return {'checked_at':now.isoformat(), 'mosques_reviewed':len(groups),
            'note':'Readable pages are not complete event coverage. Login-only, image-only, undated and conflicting announcements are not automatically imported.',
            'mosques':[{'id':m['id'],'name':m['name'],
                        'official_site_identified':urlsplit(website).hostname not in DIRECTORIES,
                        'pages':[results[u] for u in pages]} for m,website,pages in groups]}
