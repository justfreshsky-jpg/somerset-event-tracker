"""Publisher editorial scope; exclusions are not legal or affiliation findings."""
import re
import unicodedata
from urllib.parse import unquote, urlsplit

FIELDS = ('id', 'source_id', 'name', 'organizer', 'title', 'url', 'source_url',
          'identity_url', 'evidence_url', 'website_host', 'event_host')


def excluded(record):
    for key in FIELDS:
        value = unicodedata.normalize('NFKC', unquote(str(record.get(key, '')))).casefold()
        value = re.sub(r'[‐‑–—]', '-', value)
        if re.search(r'\bcair\b|\bcouncil on american[\s-]+islamic relations\b', value):
            return True
        if key.endswith('_host') or key.endswith('_url') or key == 'url':
            try:
                host = urlsplit(value if '://' in value else 'https://' + value).hostname or ''
            except ValueError:
                continue
            if any(re.fullmatch(r'cair(?:[a-z]{2}|chicago|florida)', part) for part in host.split('.')):
                return True
    return False
