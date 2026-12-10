"""Build the public Events section into a fresh unified hosting directory."""
from pathlib import Path
from shutil import copyfile
import sys

SITE = Path(__file__).resolve().parents[1] / 'site'
ASSETS = ('app.js', 'filters.js', 'location.js', 'i18n.js', 'style.css',
          'favicon.png', 'apple-touch-icon.png')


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
    html = html.replace('<div class="hero">', navbar + '\n    <div class="hero">')
    html = html.replace('href="/events/"><span class="brand-mark"', 'href="/"><span class="brand-mark"')
    html = html.replace('dir="ltr">UmmahNear Events</bdi>', 'dir="ltr">UmmahNear</bdi>')
    for name in ASSETS:
        for attr in ('href', 'src'):
            html = html.replace(f'{attr}="{name}?', f'{attr}="/events-assets/{name}?')
            html = html.replace(f'{attr}="/{name}"', f'{attr}="/events-assets/{name}"')
    copyfile(Path(__file__).with_name('section.js'), assets / 'section.js')
    html = html.replace('</body>', '<script type="module" src="/events-assets/section.js"></script>\n</body>')
    (page / 'index.html').write_text(html)
    verification = Path(__file__).with_name('googlef2bb048b400574bf.html')
    copyfile(verification, destination / verification.name)


if __name__ == '__main__':
    build(Path(sys.argv[1]))
