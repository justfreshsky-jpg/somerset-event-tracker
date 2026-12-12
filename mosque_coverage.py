"""Daily public-page coverage, separate from verified event-source success."""
import re
from xml.etree import ElementTree
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import urljoin, urlsplit
from central_mosques import MOSQUES

SOCIAL_HOSTS = {'facebook.com','www.facebook.com','instagram.com','www.instagram.com',
                'youtube.com','www.youtube.com','youtu.be','twitter.com','www.twitter.com','x.com'}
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
    try:
        body = read(url)
        text = plain(body)
        social = urlsplit(url).hostname in SOCIAL_HOSTS
        gated = social and bool(re.search(r'log in|login|sign in|sign up|temporarily blocked', text, re.I))
        feed_links=[]
        if body.lstrip().startswith(('<?xml','<rss','<feed')):
            root=ElementTree.fromstring(body)
            feed_links=[n.text.strip() for n in root.findall('./channel/item/link') if n.text]
        links = sorted(set(feed_links) | {urljoin(url, u) for u in re.findall(r'<a\b[^>]*href=["\x27]([^"\x27]+)', body, re.I)
                        if u.startswith(('https://','/'))})
        links = [u for u in links if urlsplit(u).scheme == 'https' and not urlsplit(u).username
                 and not urlsplit(u).query and not urlsplit(u).fragment
                 and (urlsplit(u).hostname == urlsplit(url).hostname or urlsplit(u).hostname in SOCIAL_HOSTS)]
        return {'url':url, 'status':'limited_social_access' if gated or social else 'script_or_empty_page' if len(text) < 160 else 'readable_page',
                'event_coverage':'not_established_by_page_access',
                'discovered_links':[u for u in links if urlsplit(u).hostname in SOCIAL_HOSTS or
                                    u in feed_links or re.search(r'event|calendar|program|activit|announcement', u,re.I)][:40]}
    except Exception as error:
        return {'url':url, 'status':'unavailable', 'reason':failure_details(error)}


def review(now, read):
    urls = set()
    groups = []
    from mosque_affiliations import approved_roster
    for m in approved_roster(MOSQUES, now):
        website = m.get('official_url', m['url'])
        pages = list(dict.fromkeys([website, *m.get('audit_pages',[]),
                    *m.get('extra_pages',[]), *(r['url'] for r in m.get('program_rules',[])),
                    *m.get('public_social_urls',[])]))
        groups.append((m,website,pages)); urls.update(pages)
    # Avoid concurrent requests (including robots reads) to the same organizer.
    by_host = {}
    for url in sorted(urls):
        by_host.setdefault(urlsplit(url).hostname, []).append(url)

    def inspect_host(pages):
        return {url: inspect(url, read) for url in pages}

    results = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for inspected in pool.map(inspect_host, by_host.values()):
            results.update(inspected)
    return {'checked_at':now.isoformat(), 'mosques_reviewed':len(groups),
            'note':'Readable pages are not complete event coverage. Login-only, image-only, undated and conflicting announcements are not automatically imported.',
            'mosques':[{'id':m['id'],'name':m['name'],
                        'official_site_identified':urlsplit(website).hostname not in DIRECTORIES,
                        'pages':[results[u] for u in pages]} for m,website,pages in groups]}
