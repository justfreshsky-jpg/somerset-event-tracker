"""Refresh the optional phone advisory from signed-out US listings only."""
import argparse
import json
import os
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, build_opener

from source_policy import RejectRedirect, checked_body

PACKAGE = 'com.ummahnear.mobile'
APPLE_ID = 6846975780
APPLE = f'https://itunes.apple.com/lookup?id={APPLE_ID}&country=us'
APPLE_BUNDLE = f'https://itunes.apple.com/lookup?bundleId={PACKAGE}&country=us'
PLAY = f'https://play.google.com/store/apps/details?id={PACKAGE}&hl=en_US&gl=US'
LIVE = 'https://events.ummahnear.com/mobile-releases.json'
SITE = Path('site/mobile-releases.json')
CACHE = Path('.cache/mobile-releases.json')
PLATFORMS = ('ios', 'android')


def require(condition):
    if not condition:
        raise ValueError('unconfirmed public release')


def number(value):
    require(isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{0,3}(?:\.(?:0|[1-9][0-9]{0,3})){2}', value))
    return tuple(map(int, value.split('.')))


def unique_object(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj))
    return obj


def decode(raw):
    require(len(raw) <= 128)
    values = json.loads(raw, object_pairs_hook=unique_object)
    require(isinstance(values, dict) and set(values) == set(PLATFORMS))
    for value in values.values():
        number(value)
    return values


def save(path, values):
    payload = (json.dumps(values, separators=(',', ':')) + '\n').encode()
    decode(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(payload)
    tmp.replace(path)


def read(url):
    limit = {APPLE: 256_000, APPLE_BUNDLE: 256_000, PLAY: 2_500_000, LIVE: 128}[url]
    req = Request(url, headers={'User-Agent': 'UmmahNear/1.0 (+https://ummahnear.com/)',
                                'Cache-Control': 'no-cache', 'Accept-Language': 'en-US'})
    deadline = time.monotonic() + 6
    with build_opener(RejectRedirect()).open(req, timeout=5) as response:
        require(response.status == 200 and response.url == url)
        data = checked_body(response, limit, deadline=deadline)
        require(0 < len(data) <= limit)
        return data


def apple_version(raw):
    info = json.loads(raw, object_pairs_hook=unique_object)
    require(info['resultCount'] == 1)
    app, = info['results']
    require(app['kind'] == 'software' and app['trackId'] == APPLE_ID
            and app['bundleId'] == PACKAGE and app['sellerName'].upper() == 'FRESH SKY LLC'
            and app['price'] == 0 and app['currency'] == 'USD')
    link = urlsplit(app['trackViewUrl'])
    require(link.scheme == 'https' and link.netloc == 'apps.apple.com'
            and link.path.startswith('/us/app/') and link.path.endswith(f'/id{APPLE_ID}'))
    published = datetime.fromisoformat(app['currentVersionReleaseDate'].replace('Z', '+00:00'))
    require(published <= datetime.now(timezone.utc))
    return app['version']


class PlayPage(HTMLParser):
    """Read inert JSON only. No script execution or version searches in visible text."""
    def __init__(self):
        super().__init__()
        self.metadata = []
        self.products = []
        self.script = None

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self.script = dict(attrs).get('type', '')

    def handle_endtag(self, tag):
        if tag == 'script':
            self.script = None

    def handle_data(self, data):
        if self.script == 'application/ld+json':
            entry = json.loads(data, object_pairs_hook=unique_object)
            if entry.get('@type') == 'SoftwareApplication':
                self.metadata.append(entry)
        elif self.script is not None and data.startswith("AF_initDataCallback({key: 'ds:5',"):
            payload = data.split('data:', 1)[1].rsplit(', sideChannel:', 1)[0]
            self.products.append(json.loads(payload, object_pairs_hook=unique_object)[1][2])


def play_version(raw):
    page = PlayPage()
    page.feed(raw.decode('utf-8'))
    page.close()
    meta, = page.metadata
    product, = page.products
    url = urlsplit(meta['url'])
    require(url.scheme == 'https' and url.netloc == 'play.google.com'
            and url.path.startswith('/store/apps/details') and parse_qs(url.query)['id'] == [PACKAGE])
    require(meta['operatingSystem'] == 'ANDROID' and meta['author']['name'] == 'Fresh Sky LLC'
            and meta['name'] == product[0][0] and meta['name'].startswith('UmmahNear')
            and product[37][0] == 'Fresh Sky LLC' and product[77] == [PACKAGE])
    offer, = meta['offers']
    require(offer['price'] == '0' and offer['priceCurrency'] == 'USD'
            and offer['availability'] == 'https://schema.org/InStock')
    # Main application's current version only. A changed Play schema must fail closed.
    variants, = product[112]['141'][0]
    version, = variants
    require(meta.get('softwareVersion', version) == version)
    return version


def refresh(base, cache, pins, fetch):
    result = base.copy()
    try:
        live = decode(fetch(LIVE))
    except Exception:
        print('::warning::Mobile advisory read unavailable. Using validated fallback.')
        live = {}
    for key, url, parse in [('ios', APPLE, apple_version), ('android', PLAY, play_version)]:
        # The served version may have been intentionally rolled back.
        # A superseded cache must never undo that decision.
        prior = (live or cache or base)[key]
        result[key] = prior
        pin = pins.get(key)
        try:
            if pin:
                if pin != 'hold':
                    require(number(pin) <= number(prior))
                    result[key] = pin
                print(f'{key} automatic advance paused')
                continue
            # The US ID lookup can lag the bundle lookup after release.
            # Both must independently identify the same free production app.
            for endpoint in ((url, APPLE_BUNDLE) if key == 'ios' else (url,)):
                try:
                    confirmed = parse(fetch(endpoint))
                    if number(confirmed) > number(prior):
                        result[key] = confirmed
                        break
                except Exception:
                    if endpoint != APPLE:
                        raise
        except Exception:
            # Never echo store HTML, exception bodies or request details to Actions.
            print(f'::warning::{key} release unconfirmed. Keeping prior advisory.')
    return result


def verify(expected):
    try:
        return read(LIVE) == expected
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--refresh', action='store_true')
    mode.add_argument('--preview', action='store_true')
    mode.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    base = decode(SITE.read_bytes())
    if args.verify:
        for delay in (0, 5, 10):
            time.sleep(delay)
            if verify(SITE.read_bytes()):
                print('Mobile advisory bytes verified', base)
                return
        raise SystemExit('::warning::Could not verify the served mobile advisory.')
    try:
        with CACHE.open("rb") as file:
            cache = decode(file.read(129))
    except (OSError, ValueError):
        cache = None
    pins = {key: os.getenv(key.upper() + '_NOTICE_PIN') for key in PLATFORMS}
    updated = refresh(base, cache, pins, read)
    print('Mobile advisory', updated)
    if args.refresh:
        save(SITE, updated)
        if updated != cache:
            save(CACHE, updated)
            if os.getenv('GITHUB_OUTPUT'):
                with open(os.environ['GITHUB_OUTPUT'], 'a') as out:
                    print('changed=true', file=out)


if __name__ == '__main__':
    main()
