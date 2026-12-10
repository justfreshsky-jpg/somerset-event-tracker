"""Build the public Events section into a fresh unified hosting directory."""
from pathlib import Path
from shutil import copyfile
import re
import sys

SITE = Path(__file__).resolve().parents[1] / 'site'
ASSETS = ('app.js', 'filters.js', 'location.js', 'i18n.js', 'style.css',
          'favicon.png', 'apple-touch-icon.png')


NAV_STYLES = '<link rel="stylesheet" href="/events-assets/section-nav.css">'


def align_prayer_navigation(destination):
    # Keep the translated labels, links and current-page marker from the Prayer bundle.
    for section in (destination, destination / 'mosques'):
        for filename in ('index.html', 'tr.html', 'ar.html', 'ur.html'):
            path = section / filename
            html = path.read_text()
            menus = list(re.finditer(r'<nav aria-label="[^"]+">.*?</nav>', html, re.DOTALL))
            if len(menus) != 1 or html.count('<header>') != 1 or html.count('</head>') != 1:
                raise ValueError(f'Unexpected navigation in {path.relative_to(destination)}')
            menu = menus[0]
            nav = menu.group().replace('<nav ', '<nav class="section-links" ', 1)
            html = html[:menu.start()] + html[menu.end():]
            html = html.replace('<header>', nav + '\n    <header>')
            path.write_text(html.replace('</head>', NAV_STYLES + '\n  </head>'))


def build(destination):
    page = destination / 'events'
    assets = destination / 'events-assets'
    for directory in (page, assets):
        if directory.exists():
            raise ValueError(f'Assembly path already exists: {directory.name}')
    page.mkdir(parents=True)
    assets.mkdir()
    for name in ASSETS:
        copyfile(SITE / name, assets / name)
    html = (SITE / 'index.html').read_text()
    navbar = ('<nav class="section-links" aria-label="UmmahNear">'
              '<a href="/" data-i18n>Prayer</a><a href="/mosques/" data-i18n>Mosques</a>'
              '<a href="/events/" aria-current="page" data-i18n>Events</a></nav>')
    html = html.replace('<html lang="en">', '<html lang="en" data-unified="true">')
    html = html.replace('https://events.ummahnear.com/', 'https://ummahnear.com/events/')
    html = html.replace('<main>', navbar + '\n<main>')
    html = html.replace('</head>', NAV_STYLES + '\n</head>')
    html = html.replace('href="/events/"><span class="brand-mark"', 'href="/"><span class="brand-mark"')
    html = html.replace('dir="ltr">UmmahNear Events</bdi>', 'dir="ltr">UmmahNear</bdi>')
    for name in ASSETS:
        for attr in ('href', 'src'):
            html = html.replace(f'{attr}="{name}?', f'{attr}="/events-assets/{name}?')
            html = html.replace(f'{attr}="/{name}"', f'{attr}="/events-assets/{name}"')
    copyfile(Path(__file__).with_name('calendar.js'), assets / 'calendar.js')
    html = html.replace('<script src="/events-assets/app.js', '<script src="/events-assets/calendar.js"></script>\n<script src="/events-assets/app.js')
    copyfile(Path(__file__).with_name('section-nav.css'), assets / 'section-nav.css')
    if (destination / 'index.html').exists():
        align_prayer_navigation(destination)
    copyfile(Path(__file__).with_name('section.js'), assets / 'section.js')
    html = html.replace('</body>', '<script type="module" src="/events-assets/section.js"></script>\n</body>')
    (page / 'index.html').write_text(html)
    verification = Path(__file__).with_name('googlef2bb048b400574bf.html')
    copyfile(verification, destination / verification.name)


if __name__ == '__main__':
    build(Path(sys.argv[1]))
