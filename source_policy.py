"""Shared small access checks for official public sources; no network or state."""
import hashlib
import re
from urllib.request import HTTPRedirectHandler
from urllib.robotparser import RobotFileParser


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # These readers check policy before fetching. A different path/origin has
        # not received that check, even if urllib would silently follow it.
        raise ValueError('Organizer redirect requires renewed access review')


# Reviewed on 2026-12-02: ISNA's 200 /robots.txt response is its application
# shell, with no robots rules or access challenge. RFC 9309 sections 2.2.1 and
# 2.3.1.5 permit following the parseable rules (none in this exact response).
# Only Rocket Loader's repeated, hex-only nonce varies; every other byte is pinned.
ISNA_EMPTY_ROBOTS_SHA256 = '8e2312c08352f7250d6074e4a419b44196fcf152e1a28821476c75aa464b2948'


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
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest() == ISNA_EMPTY_ROBOTS_SHA256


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
    policy = RobotFileParser()
    policy.parse(body.lstrip('\ufeff').splitlines())
    return policy
