"""Bounded readers for public organizer facts. No user accounts or private data."""
import errno
import hashlib
import html
import json
import re
import socket
import time
from contextlib import contextmanager
from http.client import IncompleteRead
from pathlib import Path
from contextvars import ContextVar
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from source_policy import checked_body, RejectRedirect, robots_policy, decode_public, skip_social
from zoneinfo import ZoneInfo

from organizer_exclusions import excluded
from central_mosques import SOURCES as CENTRAL_MOSQUES, fetch_mosque as fetch_central_mosque
from nbic_source import fetch_nbic
from listing_sources import LISTINGS, fetch_listing
from calendar_sources import SOURCES as CALENDARS, fetch_calendar, detail_retry_pace
from community_sources import SOURCES as COMMUNITY, fetch_community, HEDGES_FORM
from mosque_sources import SOURCES as MOSQUES, fetch_mosque
from national_sources import SOURCES as NATIONAL, fetch_national
from local_program_sources import fetch_iceb_calendar
from mosque_program_sources import MCNJ_URL, fetch_mcnj_events
from discovery import SOURCE as DISCOVERY, load_manifest

AGENT = "FreshSkyEventTracker/1.0 (+https://justfreshsky-jpg.github.io/somerset-event-tracker/)"
LIMIT = 2_000_000
SOURCES = [
    {"id": "nbic", "name": "New Brunswick Islamic Center", "url": "https://www.nbic.org/", "state": "NJ", "tz": "America/New_York"},
    {"id": "mcmc", "name": "Muslim Center of Middlesex County", "url": "https://mcmcnj.org/events-calendar/", "state": "NJ", "tz": "America/New_York"},
    {"id": "iceb", "name": "Islamic Center of East Brunswick", "url": "https://www.icebnj.net/events/", "state": "NJ", "tz": "America/New_York"},
    {"id": "mcnj-website", "name": "Muslim Community of New Jersey", "url": MCNJ_URL, "state": "NJ", "tz": "America/New_York"},
    {"id": "mcmc-jummah", "name": "MCMC Friday schedule", "url": "https://mcmcnj.org/wp-content/uploads/2025/12/Mcmc-Prayer-TT_2026_251127_pdf.pdf", "state": "NJ", "tz": "America/New_York"},
    {"id": "iceb-jummah", "name": "ICEB Friday schedule", "url": "https://www.icebnj.net/", "state": "NJ", "tz": "America/New_York"},
    {"id": "myna", "name": "Muslim Youth of North America", "url": "https://os.myna.org/embed/events", "state": "", "tz": "America/New_York"},
    {"id": "isna", "name": "ISNA events", "url": "https://isna.net/upcoming-events", "state": "", "tz": "America/New_York"},
    {"id": "icna-georgia", "name": "ICNA-MAS Southeast Convention", "url": "https://icnaga.org/", "state": "GA", "tz": "America/New_York"},
    {"id": "icna-national", "name": "ICNA-MAS Annual Convention", "url": "https://icnaconvention.org/", "state": "MD", "tz": "America/New_York"},
]
SOURCES.extend(CENTRAL_MOSQUES)
SOURCES.extend(dict(source, state="NJ", tz="America/New_York") for source in LISTINGS)
SOURCES.extend(dict(source, state="NJ", tz="America/New_York") for source in CALENDARS)
SOURCES.extend(dict(source, state="NJ", tz="America/New_York") for source in COMMUNITY)
SOURCES.extend(dict(source, state="NJ", tz="America/New_York") for source in MOSQUES)
SOURCES.extend(dict(source) for source in NATIONAL)
for source in SOURCES:
    source["reuse_basis"] = "Minimal public event facts with official organizer links; no descriptions, images or contact records copied."
SOURCES.append(DISCOVERY)
# Do not spend daily reads on publishers outside the owner's selected scope.
SOURCES = [source for source in SOURCES if not excluded(source) and source['id'] not in
           {'myna', 'mas-chicago', 'msa-national', 'iltdp-online', 'darulislah'}]

# Exact public hosts reviewed from the mosque roster; no arbitrary URL fetching.
from central_mosques import MOSQUES as MOSQUE_ROSTER
REVIEWED_MOSQUE_HOSTS = {urlsplit(url).hostname for m in MOSQUE_ROSTER
    for url in [m['url'], m.get('official_url', m['url']), *m.get('extra_pages', []), *m.get('audit_pages', []),
                *(r['url'] for r in m.get('program_rules', []))]}

_robots = {}
_recovery_deadline = ContextVar('recovery_deadline', default=None)


_stops = None
_single_attempt = False
_first_read_deadline = None
_first_timeouts = set()
_policy_timeouts = set()
_deferred_policies = set()


@contextmanager
def publication_access(*, single_attempt=False):
    global _stops, _single_attempt, _first_read_deadline
    _single_attempt = single_attempt
    # Share a single budget across first-read workers, including pagination.
    # Keep first attempts distinct from the stricter deferred-policy reader.
    _first_read_deadline = time.monotonic() + 65 if single_attempt else None
    _first_timeouts.clear()
    _policy_timeouts.clear()
    _deferred_policies.clear()
    _robots.clear()
    _stops = {}
    try:
        yield
    finally:
        _robots.clear()
        _stops = None
        _single_attempt = False
        _first_read_deadline = None
        _first_timeouts.clear()
        _policy_timeouts.clear()
        _deferred_policies.clear()


def read_limits():
    """Transfer only public access stops and already spent transport attempts."""
    return {'stops': dict(_stops or {}), 'timeouts': sorted(_first_timeouts),
            'deferred_policies': sorted(_deferred_policies)}


def apply_read_limits(limits):
    if _stops is not None:
        _stops.update(limits['stops'])
        _first_timeouts.update(limits['timeouts'])
        _deferred_policies.update(limits['deferred_policies'])


def hold_origins(urls):
    """An unavailable handoff may have contained an origin-wide denial."""
    if _stops is not None:
        for url in urls:
            _stops['https://' + urlsplit(url).netloc] = (None, url)


def guarded_get(url, get, **kwargs):
    """Share only denials with the other publication readers. No response bodies."""
    origin = 'https://' + urlsplit(url).netloc
    if _stops is None:
        return get(url, **kwargs)
    for target in (origin, url):
        stop = _stops.get(target)
        if stop:
            code, denied = stop
            if code is None:
                raise ValueError('First read access status unavailable')
            raise HTTPError(denied, code, 'Source access unavailable', {}, None)
    if origin in _deferred_policies and not (
            url == origin + '/robots.txt' and _recovery_deadline.get() is not None):
        raise InconclusivePolicy('Unreadable robots policy')
    try:
        return get(url, **kwargs)
    except HTTPError as error:
        if error.code in {401, 403, 429}:
            # A failed policy or rate limit covers the entire origin. A single
            # page requiring permission says nothing about a different page.
            target = origin if error.code == 429 or url == origin + '/robots.txt' else url
            _stops[target] = (error.code, url)
        raise


class InconclusivePolicy(ValueError):
    """An unreadable public policy, never permission to read the page."""


def collect_direct(sources, now, fetch, cutoff):
    """One late pass for transient gaps. Replay results in catalog order."""
    direct = {item['id'] for item in CENTRAL_MOSQUES} | {
        'mcmc', 'mcmc-jummah', 'iceb', 'iceb-jummah', 'icna-national', 'icna-georgia', 'mcnj-website', 'isna'}
    results, failures, pending = {}, {}, {}
    for source in sources:
        key = source['id']
        if excluded(source) or key not in direct:
            continue
        try:
            results[key] = fetch(key, now)
        except Exception as error:
            failures[key] = error
            if isinstance(error, (InconclusivePolicy, IncompleteRead)) or _temporary_transport(error):
                host = urlsplit(source.get('url', '')).hostname or key
                pending.setdefault(host, []).append((key, time.monotonic() + 5))

    # Keep network work bounded even during a widespread provider outage.
    deadline = min(cutoff, time.monotonic() + 60)
    def retry_host(group):
        # Never compete with another role on the same host. Each worker has
        # its own context, but every group shares the same absolute deadline.
        token = _recovery_deadline.set(deadline)
        attempts = []
        try:
            for key, earliest in group[:2]:
                if earliest >= deadline or time.monotonic() >= deadline:
                    break
                delay = earliest - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                if time.monotonic() >= deadline:
                    break
                try:
                    attempts.append((key, fetch(key, now), None))
                except Exception as error:
                    attempts.append((key, None, error))
            return attempts
        finally:
            _recovery_deadline.reset(token)

    if pending and deadline > time.monotonic():
        with ThreadPoolExecutor(max_workers=4) as pool:
            groups = pool.map(retry_host, list(pending.values())[:8])
            for group in groups:
                for key, rows, error in group:
                    if error is not None:
                        failures[key] = error
                    else:
                        results[key] = rows
                        del failures[key]
                        print(f'{key}: verified on deferred source read.')

    def read(key, checked):
        if key in failures:
            raise failures[key]
        return results[key] if key in results else fetch(key, checked)
    return read


def _temporary_transport(error):
    if isinstance(error, HTTPError):
        return False
    reason = error.reason if isinstance(error, URLError) else error
    return (isinstance(reason, (TimeoutError, socket.timeout, ConnectionResetError))
            or isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN
            or type(reason) is OSError and reason.errno in {errno.ETIMEDOUT, errno.ECONNRESET, errno.ECONNABORTED})


def _read(url, binary=False):
    request = Request(url, headers={"User-Agent": AGENT, "Accept": "text/html,application/json"})
    deadline = _first_read_deadline if _single_attempt else _recovery_deadline.get()
    for attempt in range(2):
        timeout = 15 if deadline is None else min(10, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError('Source read budget exhausted')
        try:
            with build_opener(RejectRedirect()).open(request, timeout=timeout) as response:
                result = urlsplit(response.geturl())
                if result.scheme != "https" or result.hostname != urlsplit(url).hostname:
                    raise ValueError("Organizer destination changed")
                limit = 3_000_000 if result.hostname in {"uecnj.org", "alfalahcenter.org"} else LIMIT
                body = checked_body(response, limit, deadline=deadline)
                if len(body) > limit:
                    raise ValueError("Organizer response exceeded size limit")
                return body if binary else decode_public(body, response.headers)
        except IncompleteRead:
            if _single_attempt:
                _first_timeouts.add(url)
            raise
        except OSError as error:
            # Retry an idempotent read once; access, TLS identity and content
            # failures never qualify. Every attempt keeps the same safety limits.
            if _single_attempt and _temporary_transport(error):
                _first_timeouts.add(url)
            if _single_attempt or url in _first_timeouts or deadline is not None or attempt or not _temporary_transport(error):
                raise
            time.sleep(1)
            pace = detail_retry_pace.get()
            if pace is not None:
                pace()


def read_public(url, binary=False):
    parsed = urlsplit(url)
    if parsed.hostname == 'docs.google.com' and url != HEDGES_FORM:
        raise ValueError('Unreviewed public registration page')
    if skip_social(url) or parsed.scheme != "https" or parsed.hostname not in REVIEWED_MOSQUE_HOSTS | {
        "www.ichcnj.org", "www.mcscmasjid.org", "isbri.org", "tawheeddawahnj.org", "masjidullah-plainfield.org", "www.icobnj.org", "www.icoewing.org", "www.iscj.org", "dinj.org", "ismcnj.org", "icmcmasjid.org", "ummahapp.io", "ummahx.org", "www.eventbrite.com", "uecnj.org",
        "www.themuslimcenter.org", "cair-nj.org", "docs.google.com", "www.darulislah.org",
        "mcmcnj.org", "www.icebnj.net", "os.myna.org", "icnaga.org", "icnaconvention.org",
        "isna.net", "masconvention.org", "maschicagonfp.regfox.com", "www.msanational.org", "mcnjonline.com"
    }:
        raise ValueError("Unreviewed organizer endpoint")
    origin = parsed.scheme + "://" + parsed.netloc
    if origin not in _robots:
        try:
            policy_url = origin + "/robots.txt"
            # Audit pages, calendars and Friday schedules share one policy
            # outcome per origin per pass. Only the bounded late pass resets it.
            phase = (origin, _recovery_deadline.get() is not None)
            if phase in _policy_timeouts:
                raise TimeoutError('Policy timeout in this pass')
            try:
                body = guarded_get(policy_url, _read)
            except (OSError, ValueError, IncompleteRead) as error:
                if phase[1] and origin in _deferred_policies:
                    hold_origins([url])
                elif _stops is not None and (_temporary_transport(error) or isinstance(error, IncompleteRead)):
                    _policy_timeouts.add(phase)
                raise
            try:
                rules = robots_policy(body, policy_url)
                _deferred_policies.discard(origin)
            except ValueError as error:
                # A late check may re-read only the policy. Never retry a
                # challenge, a denial or a document with unparsed directives.
                if (len(body.encode('utf-8')) > 128_000 or re.search(
                        r'user-agent|allow|denied|blocked|forbidden|challenge|captcha|'
                        r'verify|human|rate limit|too many|sign.in|log.in|unauthorized|access|security|\b(?:401|403|429)\b', body, re.I)):
                    hold_origins([url])
                    raise
                if _stops is not None:
                    if phase[1]:
                        hold_origins([url])
                    else:
                        _deferred_policies.add(origin)
                raise InconclusivePolicy('Unreadable robots policy') from error
        except HTTPError as error:
            # Only a genuinely missing policy permits an empty rule set.
            # Authentication denials, rate limits and server failures stay gaps.
            if error.code not in {404, 410} or _recovery_deadline.get() is not None:
                raise
            rules = robots_policy('')
        _robots[origin] = rules
    if not _robots[origin].can_fetch(AGENT, url):
        raise ValueError("Organizer disallows automated access")
    return guarded_get(url, _read, binary=binary)


def plain(value):
    value = re.sub(r"<(script|style)\b[^>]*>[\s\S]*?</\1>", " ", value, flags=re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value)).split())


def identity(*parts):
    return hashlib.sha256("|".join(str(part) for part in parts).encode()).hexdigest()[:24]


def event(title, start, *, end=None, time="Confirm time with organizer", tz="America/New_York",
          kind="local", state="NJ", city="", venue="", coords=None, url="", event_id=None):
    title = plain(title)
    start = date.fromisoformat(start).isoformat()
    end = date.fromisoformat(end or start).isoformat()
    if end < start:
        raise ValueError("Organizer end date precedes start date")
    if not title or len(title) > 180:
        raise ValueError("Unrecognized event title")
    return {"id": event_id or identity(url, title, start, time), "title": title,
            "start": start, "end": end, "time": time, "tz": tz, "kind": kind,
            "state": state, "city": city, "venue": venue, "coords": coords, "url": url}


def cancelled(title):
    return bool(re.search(r"\b(cancel(?:led|ed|lation)?|postponed|reschedul\w*)\b", title, re.I))


def parse_mcmc(body, now):
    feed = json.loads(body)
    if feed.get("status") != "connected" or not isinstance(feed.get("events"), list):
        raise ValueError("Organizer calendar disconnected")
    rows = []
    for item in feed["events"]:
        title = str(item.get("title", ""))
        if cancelled(title):
            continue
        location = str(item.get("location") or "").strip()
        room = re.fullmatch(r"(?:MCMC(?: (?:gym|cafe|musallah))?|1000 Hoes (?:Lane|Ln)(?:,? Piscataway.*)?|gym|cafe|musallah)", location, re.I)
        marked_room = re.match(r"^[({](?:gym|cafe|musallah)[)}]", title, re.I)
        if not (room or (not location and marked_room)):
            continue  # A city or organizer alone does not establish the venue.
        stamp = str(item.get("datetime", ""))
        if not re.match(r"\d{4}-\d\d-\d\dT", stamp):
            raise ValueError("Organizer event datetime changed")
        start = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if start.tzinfo is None:
            raise ValueError("Organizer event timezone missing")
        local = start.astimezone(ZoneInfo("America/New_York"))
        if local.date() < now.astimezone(ZoneInfo("America/New_York")).date():
            continue
        row = event(title, local.date().isoformat(), time=local.strftime("%I:%M %p").lstrip("0"),
                    city="Piscataway", venue="MCMC, 1000 Hoes Lane East", coords=[40.5297205, -74.4681158],
                    url="https://mcmcnj.org/events-calendar/")
        if re.match(r"^[({]gym[)}]", title, re.I):
            row["note"] = "Gym programs may require membership and can change the same day. Confirm access with MCMC."
        relative = re.search(r"After\s+['’]?(Asr|Isha|Maghrib|Maghreb)\b", title, re.I)
        if relative:
            row["time"] = "After " + relative[1] + " — confirm with organizer"
            row["note"] = "The program names a prayer-relative start; the calendar's fixed clock may differ."
        rows.append(row)
    return rows


def parse_iceb(body, now):
    cards = re.split(r'<div class="em-event em-item\b', body)[1:]
    if not cards:
        if re.search(r"No (?:upcoming )?events", plain(body), re.I):
            return []
        raise ValueError("Organizer event cards changed")
    rows = []
    for card in cards:
        link = re.search(r'class="em-item-title"><a href="(https://www\.icebnj\.net/events/[^"<>]+)">([^<]+)</a>', card)
        if not link:
            raise ValueError("Organizer event link changed")
        if cancelled(plain(link[2])):
            continue
        def field(name):
            match = re.search(r'class="em-item-meta-line em-event-' + name + r'[^\"]*">([\s\S]*?)</div>', card)
            return plain(match[1]) if match else ""
        if not re.search(r"402 New Brunswick Ave.*East Brunswick", field("location"), re.I):
            continue
        start = datetime.strptime(field("date"), "%B %d, %Y").date()
        if start < now.astimezone(ZoneInfo("America/New_York")).date():
            continue
        timing = field("time") or "Confirm time with organizer"
        relative = re.search(r"After\s+['’]?(Fajr|Asr|Isha|Maghrib|Maghreb)\b", plain(link[2]), re.I)
        if relative:
            timing = "After " + relative[1] + " — confirm with organizer"
        row = event(link[2], start.isoformat(), time=timing,
                    city="East Brunswick", venue="ICEB, 402 New Brunswick Avenue", coords=[40.41525, -74.41068],
                    url=html.unescape(link[1]), event_id=identity(link[1]))
        if relative:
            row["note"] = "The program names a prayer-relative start; the calendar's fixed clock may differ."
        rows.append(row)
    return rows


def parse_myna(body, now):
    cards = list(re.finditer(r'<h2\b[^>]*><a[^>]+href="(/embed/events/[a-f0-9-]+)"[^>]*>([^<]+)</a></h2>\s*<p[^>]*>([^<]+)</p>\s*<p[^>]*>([^<]+)</p>', body, re.I))
    if not cards:
        if re.search(r"No (?:upcoming )?events", plain(body), re.I):
            return []
        raise ValueError("Organizer camp directory changed")
    rows = []
    zones = {"FL": "America/New_York", "VA": "America/New_York", "TX": "America/Chicago", "CA": "America/Los_Angeles", "IN": "America/Indiana/Indianapolis"}
    for card in cards:
        link, title, dates, location = card.groups()
        if re.search(r"\btest\b", title, re.I) or cancelled(plain(title)):
            continue
        place = re.fullmatch(r"(.+), (FL|VA|TX|CA|IN)", plain(location))
        if not place:
            continue  # New venue/timezone needs review before publication.
        parts = re.split(r"\s+[–-]\s+", plain(dates))
        end = datetime.strptime(parts[-1], "%b %d, %Y").date()
        first = parts[0] if re.search(r", \d{4}$", parts[0]) else parts[0] + ", " + str(end.year)
        start = datetime.strptime(first, "%b %d, %Y").date()
        if start > end:
            raise ValueError("Organizer camp date range needs review")
        if end < now.astimezone(ZoneInfo(zones[place[2]])).date():
            continue
        rows.append(event(title, start.isoformat(), end=end.isoformat(), kind="regional", state=place[2],
                          city=place[1], tz=zones[place[2]], url="https://os.myna.org" + link, event_id=link.rsplit("/", 1)[1]))
    return rows


def parse_convention(source_id, body, now):
    text = plain(body)
    # A status notice can replace the old date/venue hero entirely. It must clear
    # the old snapshot rather than fail into retention of a cancelled gathering.
    if re.search(r"(?:convention.{0,80}\b(?:cancelled|canceled|postponed|rescheduled)\b|\b(?:cancelled|canceled|postponed|rescheduled)\b.{0,80}convention)", text, re.I):
        return []
    if source_id == "icna-georgia":
        if not re.search(r"18\s*(?:–|-|to)\s*20 December 2026", text, re.I) or "Duluth" not in text or "Gas South Convention Center" not in text:
            raise ValueError("Convention dates or city changed; review required")
        row = event("ICNA-MAS Southeast Convention", "2026-12-18", end="2026-12-20", kind="regional", state="GA", city="Duluth", venue="Gas South Convention Center, 6400 Sugarloaf Parkway", url="https://icnaga.org/")
    else:
        current_date = re.search(r'class="[^\"]*elementor-element-fd3062c\b[^\"]*"[^>]*>[\s\S]*?<h1\b[^>]*>([\s\S]*?)</h1>', body)
        current_venue = re.search(r'class="[^\"]*elementor-element-562567f\b[^\"]*"[^>]*>[\s\S]*?<h1\b[^>]*>([\s\S]*?)</h1>', body)
        if not current_date or not current_venue or not re.fullmatch(r"May 29\s*th\s*to 31\s*st\s*, 2027", plain(current_date[1]), re.I) or not re.fullmatch(r"Baltimore\s+Convention Center", plain(current_venue[1]), re.I):
            raise ValueError("Convention dates or venue changed; review required")
        row = event("ICNA-MAS Annual Convention", "2027-05-29", end="2027-05-31", kind="national", state="MD", city="Baltimore", venue="Baltimore Convention Center", url="https://icnaconvention.org/")
    return [row] if row["end"] >= now.astimezone(ZoneInfo(row["tz"])).date().isoformat() else []


def parse_jummah(source_id, body, now):
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    friday = today + timedelta(days=(4 - today.weekday()) % 7)
    validity = today + timedelta(days=7)
    if source_id == "mcmc-jummah":
        # The exact organizer PDF was visually reviewed; a changed PDF requires a new review.
        if hashlib.sha256(body).hexdigest() != "f043a6aa58342357968c13575c2aa450c65ba24db6fc629d9e286126df771ffc":
            raise ValueError("MCMC timetable changed; review required")
        if not date(2026, 11, 6) <= friday <= date(2026, 12, 31):
            return []
        row = event("Jummah", friday.isoformat(), time="Khutbah at 12:00 PM, 1:00 PM and 1:45 PM", kind="jummah", city="Piscataway", venue="MCMC, 1000 Hoes Lane East", coords=[40.5297205, -74.4681158], url=next(s["url"] for s in SOURCES if s["id"] == source_id))
        validity = min(validity, date(2026, 12, 31))
    else:
        text = plain(body)
        times = []
        for service in ("First", "Second"):
            match = re.search(service + r" Jummah English Bayan: ((?:1[0-2]|[1-9]):[0-5]\d) pm Khutbah: ((?:1[0-2]|[1-9]):[0-5]\d) pm Iqamah: ((?:1[0-2]|[1-9]):[0-5]\d) pm", text, re.I)
            if not match:
                raise ValueError("ICEB Friday schedule changed; review required")
            times.append(f"{service}: talk {match[1]} PM, khutbah {match[2]} PM, iqamah {match[3]} PM")
        row = event("Jummah", friday.isoformat(), time=" · ".join(times), kind="jummah", city="East Brunswick", venue="ICEB, 402 New Brunswick Avenue", coords=[40.41525, -74.41068], url="https://www.icebnj.net/")
    row["validUntil"] = validity.isoformat()
    return [row]


def _priority_pages(key, read):
    """Serial reads inside one adapter, with no extra policy or host attempts."""
    last = None
    retried = False

    def page(url):
        nonlocal last, retried
        if last is not None:
            wait = 1 - (time.monotonic() - last)
            if wait > 0:
                time.sleep(wait)
        try:
            return read(url)
        except HTTPError as error:
            # A 502 on the actual GET, never a robots response, rate limit,
            # redirect or instruction to back off. Retry that exact path only.
            if (key != 'isbr' or retried or not _single_attempt or error.code != 502
                    or error.geturl() != url or not re.fullmatch(r'https://isbri[.]org/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+/?', url)
                    or any(h.lower() in {'retry-after', 'location', 'www-authenticate', 'cf-mitigated'}
                           for h in error.headers or ())
                    or time.monotonic() + 15 > _first_read_deadline):
                raise
            retried = True
            time.sleep(5)
            try:
                return read(url)
            except (OSError, IncompleteRead) as second:
                # Never pass an exhausted gateway retry to a second worker.
                if _temporary_transport(second) or isinstance(second, IncompleteRead):
                    raise error from second
                raise
        finally:
            last = time.monotonic()
    return page


def fetch_events(source_id, now, *, mosque_reader=None, prior_events=(), prior_report=None):
    if source_id in {s["id"] for s in CENTRAL_MOSQUES}:
        read = mosque_reader or read_public
        if source_id in {'ichc', 'isbr'}:
            read = _priority_pages(source_id, read)
        return fetch_central_mosque(source_id, now, read)
    if source_id in {source['id'] for source in NATIONAL}:
        return fetch_national(source_id, now, read_public)
    if source_id == DISCOVERY['id']:
        from cloud_discovery import load
        from official_social import DailyPosts
        return load_manifest(now) + load(now, DailyPosts.from_roster(now), prior_events=prior_events, prior_report=prior_report)
    if source_id in {source['id'] for source in MOSQUES}:
        return fetch_mosque(source_id, now, read_public)
    if source_id in {source['id'] for source in COMMUNITY}:
        return fetch_community(source_id, now, read_public)
    if source_id in {source['id'] for source in CALENDARS}:
        return fetch_calendar(source_id, now, read_public,
                              history=Path(__file__).parent / '.cache/mcgp-expired.json')
    if source_id in {source["id"] for source in LISTINGS}:
        return fetch_listing(source_id, now, read_public)
    if source_id == "isna":
        from isna_source import fetch_isna
        return fetch_isna(now, read_public)
    if source_id == "nbic":
        return fetch_nbic(now)
    if source_id == "iceb":
        return fetch_iceb_calendar(now, read_public)
    if source_id == "mcnj-website":
        return fetch_mcnj_events(now, read_public)
    source = next((item for item in SOURCES if item["id"] == source_id), None)
    if not source:
        raise ValueError("Unknown organizer")
    url = "https://mcmcnj.org/wp-json/mcmc/v1/events" if source_id == "mcmc" else source["url"]
    body = read_public(url, binary=source_id == "mcmc-jummah")
    if source_id in ("mcmc-jummah", "iceb-jummah"):
        return parse_jummah(source_id, body, now)
    parser = {"mcmc": parse_mcmc, "iceb": parse_iceb, "myna": parse_myna}.get(source_id)
    return parser(body, now) if parser else parse_convention(source_id, body, now)
