"""Shared small access checks for official public sources; no network or state."""
import hashlib
from http.client import IncompleteRead
import re
import time
from urllib.request import HTTPRedirectHandler
from urllib.parse import unquote, urlsplit
from urllib.robotparser import RobotFileParser


def checked_body(response, limit, *, deadline=None):
    """A bounded HTTP read can silently return fewer bytes than Content-Length."""
    if deadline is None or not callable(getattr(type(response), 'read1', None)):
        data = response.read(limit + 1)
    else:
        # Socket inactivity limits alone cannot stop a slow stream. Check
        # between bounded reads and never parse a partial result on timeout.
        buffer = bytearray()
        while len(buffer) <= limit:
            if time.monotonic() >= deadline:
                raise TimeoutError('Source read budget exhausted')
            chunk = response.read1(min(65536, limit + 1 - len(buffer)))
            if not chunk:
                break
            buffer.extend(chunk)
        data = bytes(buffer)
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError('Source read budget exhausted')
    remaining = getattr(response, 'length', None)
    if len(data) <= limit and isinstance(remaining, int) and remaining > 0:
        raise IncompleteRead(b'', remaining)
    return data


def organizer_page_limit(url):
    """Exact reviewed pages share a limit for collection and evidence reads."""
    if url in ('https://www.bmmasjid.org/',
               'https://www.yaseen.org/',
               'https://masjidalislam.org/',
               'https://www.masjidassaburlv.com/',
               'https://islamicswfl.com/events/',
               'https://www.masjidattawheedchicag.org/events'):
        return 3_000_000
    return 2_000_000


# The production feed uses organizer websites, including their own calendars.
# Legacy account parsing remains available for offline compatibility tests only.
SOCIAL_READS = False
SOCIAL_DOMAINS = frozenset("""
facebook.com fb.com fb.me instagram.com threads.net threads.com twitter.com x.com
t.co youtube.com youtu.be bsky.app tiktok.com linkedin.com snapchat.com whatsapp.com
wa.me telegram.me t.me discord.com discord.gg reddit.com
""".split())


def social_host(host):
    host = (host or '').lower().rstrip('.')
    return any(host == name or host.endswith('.' + name) for name in SOCIAL_DOMAINS)


def skip_social(url):
    return not SOCIAL_READS and social_host(urlsplit(url or '').hostname)


TICKET = re.compile(r'https://www\.eventbrite\.com/e/[a-z0-9-]{1,240}-tickets-([0-9]{1,20})')


class RenamedTicket(ValueError):
    def __init__(self, ticket):
        super().__init__('Ticket title changed')
        self.ticket = ticket


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never follow here. Only the listing adapter can initiate a new,
        # independently policy-checked GET for this same numeric ticket.
        old, new = TICKET.fullmatch(req.full_url), TICKET.fullmatch(newurl)
        if (old and new and old[1] == new[1] and req.full_url != newurl
                and code in {301, 302, 307, 308} and hasattr(headers, 'get_all')
                and headers.get_all('Location') == [newurl]):
            raise RenamedTicket(newurl)
        # These readers check policy before fetching. A different path/origin has
        # not received that check, even if urllib would silently follow it.
        raise ValueError('Organizer redirect requires renewed access review')


# Reviewed on 2026-12-10: ISNA's 200 /robots.txt response is its application
# shell, with no robots rules or access challenge. RFC 9309 sections 2.2.1 and
# 2.3.1.5 permit following the parseable rules (none in this exact response).
# Only Rocket Loader's nonce and the two build asset fingerprints vary.
# All other bytes remain pinned: changed rules/challenges still fail closed.
ISNA_EMPTY_ROBOTS_SHA256 = '96d70fa35bbbd8b618788d4ce07e9b6eaadc317a34c8ee967090d5fdcb69261a'


def reviewed_empty_robots(body, url):
    if url != 'https://isna.net/robots.txt':
        return False
    nonces = re.findall(r'type="([a-f0-9]{24})-(?:text/javascript|module)"', body)
    if len(nonces) != 6 or len(set(nonces)) != 1:
        return False
    nonce = nonces[0]
    setting = 'data-cf-settings="' + nonce + '-|'
    if body.count(nonce) != 7 or body.count(setting) != 1:
        return False
    normalized = re.sub(r'(type=")' + nonce + r'(-(?:text/javascript|module)")', r'\1NONCE\2', body)
    normalized = normalized.replace(setting, 'data-cf-settings="NONCE-|')
    # Build hashes change when ISNA republishes its app; they are not access rules.
    for suffix in ('js', 'css'):
        pattern = r'(/assets/index-)[A-Za-z0-9_-]{8}(\.' + suffix + r')'
        if len(re.findall(pattern, normalized)) == 1:
            normalized = re.sub(pattern, r'\1ASSET\2', normalized)
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest() == ISNA_EMPTY_ROBOTS_SHA256


class ConservativeRobots(RobotFileParser):
    def can_fetch(self, useragent, url):
        if not super().can_fetch(useragent, url): return False
        # stdlib matches the first rule and treats * and $ literally. Add a
        # longest-match guard: broad Allow cannot bypass a specific restriction,
        # while an explicit public-path Allow can override a broad Disallow.
        # Keep the stdlib prerequisite; this guard never widens its access.
        groups = [entry for entry in self.entries if entry.applies_to(useragent)]
        if not groups and self.default_entry: groups = [self.default_entry]
        parts = urlsplit(url); target = unquote(parts.path or '/') + ('?' + unquote(parts.query) if parts.query else '')
        matches = []
        for entry in groups:
            for rule in entry.rulelines:
                path = unquote(rule.path)
                if not path: continue
                end = path.endswith('$'); path = path[:-1] if end else path
                pattern = '^' + re.escape(path).replace(r'\*', '.*') + ('$' if end else '')
                if re.search(pattern, target): matches.append((len(path.encode()), rule.allowance))
        return not matches or max(matches)[1]


def robots_policy(body, url=None):
    if not isinstance(body, str) or len(body.encode('utf-8')) > 128_000:
        raise ValueError('Unreadable robots policy')
    if reviewed_empty_robots(body, url):
        body = ''
    lines = [line.split('#', 1)[0].strip() for line in body.lstrip('\ufeff').splitlines()]
    lines = [line for line in lines if line]
    # Empty/comment-only files are valid. Unknown syntactically valid directives
    # remain available to the standard parser. HTML, JSON and challenge prose do
    # not become an implicit allow-all policy. /captcha is a valid disallow path.
    if (re.search(r'<(?:!doctype|html|body|script|head|title)\b', body, re.I)
            or any(not re.match(r'^[A-Za-z][A-Za-z0-9_-]*\s*:', line) for line in lines)
            or (lines and not any(re.match(r'^(?:user-agent|allow|disallow|sitemap|crawl-delay|request-rate|host)\s*:', line, re.I) for line in lines))):
        raise ValueError('Unreadable robots policy')
    policy = ConservativeRobots()
    policy.parse(body.lstrip('\ufeff').splitlines())
    return policy


def same_organizer_url(source, url):
    """Shared MOHID hosting grants cover one state/city/mosque tenant only."""
    origin, target = urlsplit(source), urlsplit(url)
    host = (origin.hostname or '').removeprefix('www.')
    if host != (target.hostname or '').removeprefix('www.'): return False
    if host != 'mohid.co' and not host.endswith('.mohid.co'): return True
    parts = unquote(origin.path).strip('/').split('/')
    path = unquote(target.path)
    if len(parts) < 3 or any(p in {'.', '..'} for p in parts + path.split('/')): return False
    prefix = '/' + '/'.join(parts[:3])
    return path == prefix or path.startswith(prefix + '/')


def decode_public(raw, headers):
    """Honor published encodings; legacy HTML without one uses browser defaults."""
    charset = headers.get_content_charset()
    if not charset:
        match = re.search(br'<meta\b[^>]*charset\s*=\s*["\']?([A-Za-z0-9_-]+)', raw[:4096], re.I)
        charset = match[1].decode('ascii') if match else None
    if charset:
        return raw.decode(charset)
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        # Do not decode arbitrary binary responses or alter an explicit UTF-8 claim.
        if not re.search(br'<(?:!doctype\s+html|html|head|body)\b', raw[:4096], re.I):
            raise
        return raw.decode('windows-1252')
