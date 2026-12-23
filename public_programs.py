"""Public US education calendars and optional web leads. No platform scraping."""
from datetime import datetime
from http.client import HTTPException
from html import unescape
import json
import re
from urllib.parse import urlsplit
import discovery as d

# Only reviewed, single-timezone US chapters. A current venue is still required.
BASE = 'https://www.almaghrib.org/events/'
CHAPTERS = {
    'bay-area':'CA', 'chicago':'IL', 'columbus':'OH', 'dallas':'TX', 'houston':'TX',
    'long-island':'NY', 'maryland':'MD', 'milwaukee':'WI', 'minneapolis':'MN',
    'new-jersey':'NJ', 'new-york-city':'NY', 'orlando':'FL', 'seattle':'WA', 'socal':'CA',
}
SEARCH = ('https://api.gdeltproject.org/api/v2/doc/doc?query=(mosque+OR+masjid+OR+islamic)'
          '+(festival+OR+workshop+OR+conference+OR+iftar)+sourcecountry:US'
          '&mode=artlist&format=json&maxrecords=150&timespan=7d')


def profile(url):
    if not isinstance(url, str) or not url.startswith(BASE):
        return None
    slug = url[len(BASE):]
    state = CHAPTERS.get(slug)
    if not state:
        return None
    city = ('Los_Angeles' if state in ('CA','WA') else
            'Chicago' if state in ('IL','TX','WI','MN') else 'New_York')
    return dict(id='almaghrib-'+slug, name='AlMaghrib', official_host='almaghrib.org',
                identity_url=url, source_ids=[], approval_state='approved', state=state,
                tz='America/'+city, reviewed_at='2026-12-23', expires_at='2027-03-23T00:00:00Z',
                _chapter=slug)


def search_leads(raw, seeds):
    """Search results never verify an event or establish organizer ownership."""
    from cloud_collect import detail_link, public_post, same_organizer_url
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('articles'), list):
        raise ValueError('Unsupported search response')
    sources = {}
    for seed in seeds:
        host = urlsplit(seed).hostname.removeprefix('www.')
        sources[host] = seed if host not in sources else None
    hits = {}
    for article in data['articles'][:150]:
        try:
            page = d.canonical_url(article['url'])
            seed = sources.get(urlsplit(page).hostname.removeprefix('www.'))
            if (seed and page != seed and detail_link(page) and public_post(page)
                    and same_organizer_url(seed,page)):
                hits.setdefault(seed, dict(source_url=seed,url=page))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return list(hits.values())[:16]


def program_events(body, organizer):
    """Join one visible US chapter card to one dated course link on the same page."""
    from event_formats import text, restricted
    if not organizer or not organizer.get('_chapter') or 'AlMaghrib' not in body:
        return []
    clean = re.sub(r'<!--.*?-->|<(script|style|template|noscript)\b[^>]*>.*?</\1>', '', body, flags=re.S|re.I)
    schedule = {}
    for tag in re.findall(r'<a\b[^>]{1,1800}>',clean,re.I):
        attrs = dict(re.findall(r' ([a-z-]+)="([^"]*)"',tag))
        if attrs.get('data-city-slug') != organizer['_chapter'] or attrs.get('class') != 'prow':
            continue
        key = (attrs.get('href'),unescape(attrs.get('data-ga-label','')))
        schedule.setdefault(key,set()).add(attrs.get('data-start',''))
    result = []
    for section in re.findall(r'<section class="sec city-list"[^>]*>(.*?)</section>',clean,re.S)[:2]:
        for card in section.split('<div class="ev-wrap"')[1:33]:
            if (restricted(text(card)) or re.search(r'\b(cancelled|canceled|postponed|rescheduled|sold out|moved|tentative|TBD|TBA)\b',text(card),re.I)
                    or card.count('class="ev-addr"')!=1 or card.count('class="ecard"')!=1):
                continue
            link = re.search(r'<a class="ecard" href="(/courses/[\w-]+)"',card)
            def field(name):
                matches = re.findall('<span class="'+name+'"[^>]*>([^<>]+)</span>',card)
                return text(matches[0]) if len(matches)==1 else ''
            title = field('t')
            if not link or not title or not re.match(r'^(?:Single-day seminar|IlmNight)\b',field('kind')):
                continue
            dates = schedule.get((link[1],'events:'+title),set())
            address = re.fullmatch(r'(\d[^,]{2,110}), ([^,]{2,75}), ([A-Z]{2}) (\d{5})',field('ev-addr'))
            if not address or address[3]!=organizer['state'] or len(dates)!=1:
                continue
            try:
                start = datetime.strptime(next(iter(dates)), '%Y-%m-%d %H:%M:%S')
            except ValueError:
                continue
            if field('when') != start.strftime('%b ')+str(start.day):
                continue
            # The menu provides a date, not an explicit time zone. Keep date only.
            venue = dict(streetAddress=address[1],addressLocality=address[2],addressRegion=address[3],
                         postalCode=address[4],addressCountry='US')
            result.append({'@type':'Event','name':title,'startDate':start.date().isoformat(),
                           'location':{'@type':'Place','address':venue}})
    return result


def optional_leads(now, seeds, read):
    """One public query and one official index. Neither can certify source coverage."""
    from mosque_affiliations import approved
    from cloud_collect import Links
    stats = {'web':'unavailable','education':'unavailable'}
    result = []
    try:
        result = search_leads(read(SEARCH),seeds)
        stats.update(web='ok',web_links=len(result))
    except (OSError, ValueError, TypeError, RecursionError, HTTPException):
        pass
    try:
        index = Links()
        index.feed(read(BASE.rstrip('/')))
        links = set(index.urls)
        pages = [BASE+slug for slug in CHAPTERS if '/events/'+slug in links and approved(profile(BASE+slug),now)]
        if pages:
            result.extend(dict(source_url=url,url=url) for url in pages)
            stats.update(education='ok',chapter_links=len(pages))
    except (OSError, ValueError, TypeError, RecursionError, HTTPException):
        pass
    return result,stats
