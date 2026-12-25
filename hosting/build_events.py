"""Build the public Events section into a fresh unified hosting directory."""
from pathlib import Path
from shutil import copyfile
import re
import sys

SITE = Path(__file__).resolve().parents[1] / 'site'
ASSETS = ('app.js', 'filters.js', 'location.js', 'i18n.js', 'style.css',
          'favicon.png', 'apple-touch-icon.png')


NAV_STYLES = '<link rel="stylesheet" href="/events-assets/section-nav.css?v=access2"><script defer src="/events-assets/reading.js"></script>'


LANGUAGE_NAMES = {
    'en': ('Language', 'Contact'), 'tr': ('Dil', 'İletişim'),
    'ar': ('اللغة', 'تواصل معنا'), 'ur': ('زبان', 'رابطہ'),
}


def required(pattern, html):
    matches = list(re.finditer(pattern, html, re.DOTALL))
    if len(matches) != 1:
        raise ValueError(f'Expected one {pattern!r} in public section, found {len(matches)}')
    return matches[0]


def masthead(nav, lang='en', dynamic=False):
    label = LANGUAGE_NAMES[lang][0]
    home = '/' if lang == 'en' else '/' + lang + '.html'
    translate = ' data-i18n' if dynamic else ''
    options = ''.join(
        f'<option value="{code}" lang="{code}"' + (' selected' if code == lang else '') + f'>{name}</option>'
        for code, name in [('en', 'English'), ('tr', 'Türkçe'), ('ar', 'العربية'), ('ur', 'اردو')]
    )
    return (
        '<header class="site-header"><div class="site-bar">'
        f'<a class="site-brand" href="{home}"><span aria-hidden="true">✵</span><bdi>UmmahNear</bdi></a>'
        '<button id="reading-size" type="button" aria-pressed="false" hidden dir="ltr"><span>A</span>A</button>'
        f'<label class="site-language"><span{translate}>{label}</span><select id="language">{options}</select></label>'
        f'</div>{nav}</header>'
    )


def footer(lang='en', about='', dynamic=False):
    translate = ' data-i18n' if dynamic else ''
    return (f'<footer class="site-footer" dir="ltr"><a href="mailto:info@ummahnear.com" dir="auto"{translate}>'
            f'{LANGUAGE_NAMES[lang][1]}</a>{about}<span>© 2026 UmmahNear</span></footer>')


def align_prayer_sections(destination):
    for section in (destination, destination / 'mosques'):
        for lang in LANGUAGE_NAMES:
            path = section / ('index.html' if lang == 'en' else lang + '.html')
            html = path.read_text()
            original = required(r'<header>.*?</header>', html)[0]
            nav = required(r'<nav aria-label="[^"]+">.*?</nav>', original)[0]
            nav = nav.replace('<nav ', '<nav class="section-links" ', 1)
            actions = required(r'</select\s*>(.*?</button>)[\s]*</div>', original)[1].strip()
            html = html.replace(original, masthead(nav, lang))
            # Reminders and calculation settings belong with the prayer schedule.
            method = required(r'<button class="method" id="method-open">.*?</button>', html)[0]
            html = html.replace(method, '<div class="schedule-options">' + method + '<div class="prayer-actions">' + actions + '</div></div>')
            old_footer = required(r'<footer>.*?</footer>', html)[0]
            about = required(r'<button id="about-open">.*?</button>', old_footer)[0]
            html = html.replace(old_footer, footer(lang, about))
            if section != destination:
                # Put the directory within reach even when there are no nearby Friday times yet.
                directory = required(r'<section class="card mosque-directory".*?</section>', html)[0]
                friday = required(r'<section id="friday".*?</section>', html)[0]
                friday_title = required(r'<h2>([^<]+)</h2>', friday)[1]
                html = html.replace(directory, '').replace(friday, directory + friday)
                link = f'<a class="friday-shortcut" href="#friday">{friday_title}</a>'
                location = required(r'<button class="location" id="location-open">.*?</button>', html)[0]
                html = html.replace(location, location + link)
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
    original = required(r'<main>\s*<header>.*?</header>', html)[0]
    title = required(r'<h1[^>]*>.*?</h1>', original)[0]
    intro = required(r'<p class="intro"[^>]*>.*?</p>', original)[0]
    jump = '<a class="results-shortcut" href="/events/#view-title" data-i18n>Browse events</a>'
    saved = (
        '<button type="button" id="saved-events-open" hidden aria-haspopup="dialog" data-i18n>Saved events</button>'
        '<dialog id="saved-events" aria-labelledby="saved-title">'
        '<div class="saved-head"><h2 id="saved-title" data-i18n>Saved events</h2>'
        '<button id="saved-close" type="button" autofocus data-i18n>Close</button></div>'
        '<p id="saved-notice" role="status"></p><div id="saved-dates"></div></dialog>'
        '<span role="status" id="save-status"></span>'
    )
    html = html.replace(original, masthead(navbar, dynamic=True) + '\n<main class="events-main">'
                        + f'<div class="events-mast">{title}<div class="event-shortcuts">{saved}{jump}</div>{intro}</div>')
    html = html.replace('id="view-title"', 'id="view-title" tabindex="-1"')
    original_footer = required(r'<footer class="content-note".*?</footer>\s*</main>', html)[0]
    html = html.replace(original_footer, '</main>' + footer(dynamic=True))
    html = html.replace('</head>', NAV_STYLES + '\n</head>')
    for name in ASSETS:
        for attr in ('href', 'src'):
            html = html.replace(f'{attr}="{name}?', f'{attr}="/events-assets/{name}?')
            html = html.replace(f'{attr}="/{name}"', f'{attr}="/events-assets/{name}"')
    copyfile(Path(__file__).with_name('reading.js'), assets / 'reading.js')
    copyfile(Path(__file__).with_name('saved-events.js'), assets / 'saved-events.js')
    copyfile(Path(__file__).with_name('calendar.js'), assets / 'calendar.js')
    html = html.replace('<script src="/events-assets/app.js', '<script src="/events-assets/calendar.js"></script>\n<script src="/events-assets/saved-events.js"></script>\n<script src="/events-assets/app.js')
    copyfile(Path(__file__).with_name('section-nav.css'), assets / 'section-nav.css')
    if (destination / 'index.html').exists():
        align_prayer_sections(destination)
    copyfile(Path(__file__).with_name('section.js'), assets / 'section.js')
    html = html.replace('</body>', '<script type="module" src="/events-assets/section.js"></script>\n</body>')
    (page / 'index.html').write_text(html)
    verification = Path(__file__).with_name('googlef2bb048b400574bf.html')
    copyfile(verification, destination / verification.name)


if __name__ == '__main__':
    build(Path(sys.argv[1]))
