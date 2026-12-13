"""Supplemental public leads, never approvals or event evidence."""
from collections import Counter
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
import sys
import re
from urllib.parse import urlsplit

from website_leads import name_key, street

CHICAGO = 'https://www.ciogc.org/members-2/'
NEW_YORK = 'https://www.shuranewyork.org/member-network/'


class Members(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.ny = []
        self.label = self.href = ''
        self.capture = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'span' and a.get('class') == 'member-card__name':
            self.capture = 'name'
            self.label = ''
        elif tag == 'a':
            self.href = a.get('href','')
            self.capture = 'address' if a.get('class') == 'member-card__addr' else 'link'
            self.text = ''

    def handle_data(self, text):
        if self.capture == 'name':
            self.label += text
        elif self.capture:
            self.text += text

    def handle_endtag(self, tag):
        if tag == 'span' and self.capture == 'name':
            self.capture = None
        if tag != 'a':
            return
        name = name_key(self.label)
        if self.capture == 'address' and name and ', NY ' in self.text and street(self.text):
            self.ny.append((name,street(self.text)))
            self.label = ''
        elif self.capture == 'link' and name_key(self.text):
            self.links.append((name_key(self.text),self.href))
        self.capture = None


def council(body, source, batch, places):
    from directory_discovery import website
    parser = Members()
    parser.feed(body)
    if source == NEW_YORK:
        if not parser.ny:
            raise ValueError('No network records')
        # This network publishes addresses, not official URLs. Require an
        # independent site lead at that exact street before nominating it.
        verified = set(parser.ny)
        def core(name):
            return re.sub(r' (?:inc|incorporated|corp)$', '', name_key(name))
        aliases = {}
        for name,address in verified:
            aliases.setdefault(address,set()).add(core(name))
        return [dict(place, name=c['name'], candidate_id=c['candidate_id'])
                for c in batch if c['state']=='NY' and not c['official_url'] and c['coords']
                and aliases.get(street(c['address'])) == {core(c['name'])} and len(core(c['name'])) >= 10
                for place in places if place.get('coords') and core(place['name']) == core(c['name'])
                and not street(place.get('address')) and name_key(place['name']) != name_key(c['name'])]
    if source != CHICAGO or not parser.links:
        raise ValueError('No council links')
    counts = Counter(name_key(c['name']) for c in batch if c['state']=='IL')
    result = []
    for c in batch:
        key = name_key(c['name'])
        if c['state'] != 'IL' or c['official_url'] or len(key) < 10 or counts[key] != 1:
            continue
        for label,href in parser.links:
            url = website(href)
            if key == label and url and urlsplit(url).hostname.removeprefix('www.') not in ('ciogc.org','mawaqit.net'):
                result.append(dict(name=c['name'],candidate_id=c['candidate_id'],official_url=url,
                                   directory_url=source,state='IL'))
    return result


def overture(batch):
    # Never give the Parquet decoder a GitHub token or account context.
    target = Path(os.environ['RUNNER_TEMP'])/'overture-reader'
    if not target.is_dir():
        raise ValueError('No optional reader')
    profiles = [{key: c[key] for key in ('candidate_id', 'coords', 'name')}
                for c in batch if c['coords'] and not c['official_url']]
    if not profiles:
        return []
    reader = Path(__file__).with_name('overture_places.py')
    output = subprocess.run([sys.executable,'-B',str(reader)],env={'PYTHONPATH':str(target)},
                            input=json.dumps(profiles).encode(),capture_output=True,timeout=120,check=True)
    return json.loads(output.stdout)
