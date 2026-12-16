"""Supplemental public leads, never approvals or event evidence."""
from collections import Counter
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
import sys
import re

from website_leads import lead_street, lead_url, name_key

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
        classes = (a.get('class') or '').split()
        if tag == 'span' and self.capture == 'name':
            self.depth += 1
        elif tag == 'span' and 'member-card__name' in classes and not self.capture:
            self.capture = 'name'
            self.depth = 1
            self.label = ''
        elif tag == 'a':
            self.href = a.get('href','')
            self.capture = 'address' if 'member-card__addr' in classes else 'link'
            self.labels = {name_key(a.get('aria-label'))}
            self.text = ''
        elif tag == 'img' and self.capture == 'link':
            self.labels.add(name_key(a.get('alt')))

    def handle_data(self, text):
        if self.capture == 'name':
            self.label += text
        elif self.capture:
            self.text += text

    def handle_endtag(self, tag):
        if tag == 'span' and self.capture == 'name':
            self.depth -= 1
            if not self.depth:
                self.capture = None
        if tag != 'a':
            return
        name = name_key(self.label)
        if self.capture == 'address':
            if name and ', NY ' in self.text and lead_street(self.text):
                self.ny.append((name, lead_street(self.text)))
            self.label = ''
        elif self.capture == 'link':
            # A linked logo may have no visible text. Do not combine the
            # accessible name of one link with a different destination.
            labels = self.labels - {''}
            text = name_key(self.text)
            if text:
                self.links.append((text, self.href))
            elif len(labels) == 1:
                self.links.append((labels.pop(), self.href))
        self.capture = None


def member_key(label):
    key = name_key(label)
    core = re.sub(r'^the | (?:inc|incorporated|corp|corporation)$', '', key)
    return core if len(core.split()) >= 3 else key


def council(body, source, batch, places):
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
                and aliases.get(lead_street(c['address'])) == {core(c['name'])} and len(core(c['name'])) >= 10
                for place in places if place.get('coords') and core(place['name']) == core(c['name'])
                and not lead_street(place.get('address')) and name_key(place['name']) != name_key(c['name'])]
    if source != CHICAGO or not parser.links:
        raise ValueError('No council links')
    counts = Counter(member_key(c['name']) for c in batch if c['state']=='IL')
    links = [(member_key(label), href) for label, href in parser.links]
    result = []
    for c in batch:
        key = member_key(c['name'])
        if c['state'] != 'IL' or c['official_url'] or len(key) < 10 or counts[key] != 1:
            continue
        for label, href in links:
            if key == label and (url := lead_url(href)):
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
