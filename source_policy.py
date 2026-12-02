"""Shared small access checks for official public sources; no network or state."""
import re
from urllib.request import HTTPRedirectHandler
from urllib.robotparser import RobotFileParser


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # These readers check policy before fetching. A different path/origin has
        # not received that check, even if urllib would silently follow it.
        raise ValueError('Organizer redirect requires renewed access review')


def robots_policy(body):
    if not isinstance(body, str) or len(body.encode('utf-8')) > 128_000:
        raise ValueError('Unreadable robots policy')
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
