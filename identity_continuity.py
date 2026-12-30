"""Check the identity behind a current grant, without editing or extending it."""
import html
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from event_formats import VisibleMarkup, visible_markup

# Exact reviewed landing page, document title and separate public identity facts.
# These are not venue data and must never be used for affiliation or admission.
PAGES = {
    'mcgp': ('https://www.themuslimcenter.org/event-list', 'Events | mcgp',
             'Muslim Center of Greater Princeton', '2030 Old Trenton'),
    'darulislah': ('https://www.darulislah.org/', 'Darul Islah · Muslim Society of Bergen County',
                   '320 Fabry Terrace Teaneck'),
    'iscj': ('https://www.iscj.org/', 'ISCJ — Islamic Society of Central Jersey',
             '4145 Route 1 South and Promenade Blvd Monmouth Junction'),
    'mcsc': ('https://www.mcscmasjid.org/', 'MCSC - Home',
             'Muslim Center of Somerset County', '26 New Amwell Road Hillsborough'),
    'masjidullah-plainfield': ('https://masjidullah-plainfield.org/', 'MASJIDULLAH',
                               '321 Grant Avenue Plainfield'),
    'ichc': ('https://www.ichcnj.org/', 'Islamic Center of Hunterdon County - Home',
             '304 NJ-12 Flemington'),
    'quba-carteret': ('https://masjidqubanj.org/', 'Masjid Quba — Carteret, NJ',
                      '70 Essex Street Carteret'),
    'icna-national': ('https://icnaconvention.org/', 'ICNA-MAS Annual Convention',
                      'Baltimore Convention Center'),
    'icna': ('https://icna.org/', 'Islamic Circle of North America (ICNA)',
             'Tax Exempt ID 11-2925751'),
    'icna-georgia': ('https://icnaga.org/', 'ICNA GA', 'ICNA-MAS Southeast Convention'),
    # The approved adapter must also parse the uniquely linked event asset.
    'isna': ('https://isna.net/upcoming-events', 'Islamic Society of North America - ISNA'),
    'mcmc': ('https://mcmcnj.org/', 'MCMC'),
}


def age(profile, now):
    try:
        t = datetime.fromisoformat(profile['reviewed_at'].replace('Z', '+00:00'))
        t = t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)
        return (now.date() - t.date()).days
    except (KeyError, AttributeError, TypeError, ValueError):
        return -1


class Settings(VisibleMarkup):
    """Keep only literal settings in executable, top-level script tags."""
    def __init__(self):
        super().__init__()
        self.assignments = []
        self.capture = False

    def handle_starttag(self, tag, attrs):
        self.capture = not self.skip and tag == 'script' and not attrs
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        self.capture = False
        super().handle_endtag(tag)

    def handle_data(self, value):
        if self.capture and value.strip().startswith('window.MCMCData'):
            self.assignments.append(value.strip())
        super().handle_data(value)


def mcmc_settings(body):
    parser = Settings()
    parser.feed(body)
    parser.close()
    if len(parser.assignments) != 1:
        return False
    match = re.fullmatch(r'window\.MCMCData\s*=\s*(.+);', parser.assignments[0], re.S)
    if not match:
        return False

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError('Duplicate field')
        return dict(pairs)
    data = json.loads(match[1], object_pairs_hook=unique)
    settings = data['themeSettings']
    return (data['siteUrl'] == 'https://mcmcnj.org' and data['siteTitle'] == 'MCMC'
            and settings['about']['body'].startswith('The Muslim Center of Middlesex County (MCMC) ')
            and settings['footer']['contact']['address'] == settings['organization']['contactAddress']
            == '1000 Hoes Lane, Piscataway, NJ 08854')


def matches(profile, url, body):
    from cloud_collect import readable_page
    from cloud_discovery import folded, plain
    from dynamic_organizers import matches_homepage
    if urlsplit(url).hostname.removeprefix('www.') != profile['official_host']:
        return False
    visible = visible_markup(body)
    if re.search(r'access denied|verify you are human|just a moment|security check|checking your browser', plain(visible), re.I):
        return False
    if profile.get('_directory_profile'):
        return (url == profile['source_urls'][-1] and not profile.get('_pending_root')
                and matches_homepage(profile, visible))
    key = profile['id']
    expected, title, *claims = PAGES[key]
    if url != expected:
        return False
    head = re.search(r'<head\b[^>]*>(.*?)</head>', visible, re.I | re.S)
    if not head:
        return False
    titles = re.findall(r'<title\b[^>]*>([^<]+)</title>', head[1], re.I)
    if len(titles) != 1:
        return False
    value = html.unescape(titles[0]).strip()
    if key in ('icna-national', 'icna'):
        value = value.split(' – ', 1)[0]
    if folded(value) != folded(title):
        return False
    if key == 'mcmc':
        return mcmc_settings(body)
    if key == 'isna':
        from isna_source import AssetLinks
        links = AssetLinks()
        links.feed(body)
        links.close()
        return len(links.links) == 1
    text = ' ' + folded(plain(visible[head.end():])) + ' '
    return bool(readable_page(visible) and all(' '+folded(fact)+' ' in text for fact in claims))


def due_profiles(now):
    from mosque_affiliations import REGISTRY, ORGANIZERS, approved
    from cloud_collect import MCMC_FEED
    due = {}
    for p in REGISTRY['mosques'] + ORGANIZERS:
        if not approved(p, now) or p.get('_outside_discovery') or age(p, now) <= 30:
            continue
        if p.get('_directory_profile'):
            if not p.get('address') or not p.get('source_urls'):
                continue
            url = p['source_urls'][-1]
        elif p['id'] in PAGES:
            url = MCMC_FEED if p['id'] == 'mcmc' else PAGES[p['id']][0]
            if p['id'] == 'darulislah':
                url = 'https://darulislah.org/'
        else:
            continue
        # A shared seed cannot authenticate two distinct organizations.
        due[url] = p if url not in due else None
    return due
