"""The reviewed NBIC homepage schedule; yearless dates belong only to 2026."""
import re
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from source_policy import RejectRedirect, robots_policy
from zoneinfo import ZoneInfo

URL = "https://www.nbic.org/"
AGENT = "FreshSkyEventTracker/1.0 (+https://freshskyllc.org)"
ZONE = ZoneInfo("America/New_York")
SECTION = 'id="block-yui_3_17_2_1_1781711974837_2620"'
LIMIT = 8_000_000


class Text(HTMLParser):
    def __init__(self, tags):
        super().__init__()
        self.tags, self.parts, self.rows = tags, None, []

    def handle_starttag(self, tag, attrs):
        if tag in self.tags:
            self.parts = []

    def handle_data(self, text):
        if self.parts is not None:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag in self.tags and self.parts is not None:
            self.rows.append(" ".join("".join(self.parts).split()))
            self.parts = None


def read(url):
    with build_opener(RejectRedirect()).open(Request(url, headers={"User-Agent": AGENT}), timeout=25) as response:
        final = urlsplit(response.url)
        if final.scheme != "https" or final.hostname not in {"nbic.org", "www.nbic.org"}:
            raise ValueError("Unexpected organizer redirect")
        raw = response.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Organizer response is too large")
    return raw.decode("utf-8")


def parse_nbic(html, now):
    block = html.split(SECTION, 1)
    if len(block) != 2:
        raise ValueError("On-site event section changed")
    parser = Text({"p"})
    parser.feed(block[1].split("</div>", 1)[0])
    venue = re.search(r'"mapLat":([-\d.]+),"mapLng":([-\d.]+),"addressTitle":"New Brunswick Islamic Center\s*","addressLine1":"1330 Livingston', html, re.I)
    if not venue:
        raise ValueError("Organizer venue changed")
    common = {"state": "NJ", "city": "North Brunswick", "venue": "New Brunswick Islamic Center",
              "coords": [float(venue[1]), float(venue[2])], "tz": "America/New_York", "url": URL}
    today = now.astimezone(ZONE).date()
    events, recognized = [], 0
    for row in parser.rows:
        match = re.fullmatch(r'([A-Za-z]{3}) (\d{1,2})(?:,? (20\d\d))?\s*[-–]\s*(.{1,160})', row)
        if not match:
            continue
        month, day, year, details = match.groups()
        date = datetime.strptime(f"{month} {day} {year or '2026'}", "%b %d %Y").date()
        recognized += 1
        # A recognized cancellation is a successful empty result, never an outage.
        # Ambiguous reschedule text suppresses the old date; never invent its replacement.
        if date < today or re.search(r'cancel|postpone|reschedul|off.site|virtual|zoom', details, re.I):
            continue
        clock = re.search(r'\s+(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*([ap]m)$', details, re.I)
        title = re.split(r'\s+with\s', details, maxsplit=1, flags=re.I)[0].strip()
        if clock and title == details:
            title = details[:clock.start()].strip()
        events.append(dict(common, id=f"nbic:{date}:{title.casefold()}", title=title,
                           start=date.isoformat(), end=date.isoformat(), kind="local",
                           time=f"{clock[1]}:{clock[2] or '00'} {clock[3].upper()}" if clock else "Confirm time with organizer"))
    if not recognized and not any(re.search(r"no upcoming events", row, re.I) for row in parser.rows):
        raise ValueError("Could not verify the organizer schedule")
    events.extend(parse_community_sections(html, now, common))
    headings = Text({"h2", "h3", "h4"})
    headings.feed(html)
    friday = next((row for row in headings.rows if re.fullmatch(r"Jum(?:aa|mah|uah|a)\s+[\d: &apmAPM.]+", row)), None)
    if friday:
        date = today + timedelta(days=(4 - today.weekday()) % 7)
        times = re.sub(r"^Jum(?:aa|mah|uah|a)\s+", "", friday)
        events.append(dict(common, id=f"nbic:jummah:{date}", title="Jummah", start=date.isoformat(),
                           end=date.isoformat(), kind="jummah", time=times + " · confirm with organizer",
                           validUntil=date.isoformat()))
    return events


def parse_community_sections(html, now, common):
    """Read explicit dates in the reviewed on-site meetup sections only."""
    today = now.astimezone(ZONE).date()
    rows = []
    headings = list(re.finditer(r'<h[234]\b[^>]*>([\s\S]*?)</h[234]>', html, re.I))
    for index, heading in enumerate(headings):
        label = Text({'h3'})
        label.feed('<h3>' + heading[1] + '</h3>')
        title = label.rows[0] if label.rows else ''
        if title not in {'Convert Meetups', 'Suhba'}:
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(html)
        content = Text({'p'})
        content.feed(html[heading.end():end])
        text = ' '.join(content.rows)
        if re.search(r'cancel|postpone|reschedul|off.site|virtual|zoom|\btrip\b', text, re.I):
            continue
        clocks = set(re.findall(r'@(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*([ap]m)\b', text, re.I))
        if len(clocks) != 1:
            continue
        hour, minute, meridiem = next(iter(clocks))
        timing = f'{hour}:{minute or "00"} {meridiem.upper()}'
        for match in re.finditer(r'\b([A-Z][a-z]{2}) (\d{1,2})(?:\s*&\s*(\d{1,2}))?(?:,? (20\d\d))?\b', text):
            month, first, second, year = match.groups()
            # The reviewed yearless homepage schedule is Fall 2026, not a
            # perpetual recurrence or permission to roll dates into next year.
            for day in (first, second):
                if not day:
                    continue
                date = datetime.strptime(f'{month} {day} {year or "2026"}', '%b %d %Y').date()
                if not today <= date <= today + timedelta(days=59):
                    continue
                name = 'Suhba for young professionals' if title == 'Suhba' else title
                rows.append(dict(common, id=f'nbic:{date}:{name.casefold()}', title=name,
                                 start=date.isoformat(), end=date.isoformat(), kind='local', time=timing))
    return rows


def fetch_nbic(now):
    from public_sources import guarded_get
    try:
        rules = robots_policy(guarded_get(URL + "robots.txt", read))
    except HTTPError as error:
        if error.code not in {404, 410}:
            raise
        rules = robots_policy('')
    if not rules.can_fetch(AGENT, URL):
        raise ValueError("Organizer disallows this fetch")
    return parse_nbic(guarded_get(URL, read), now)
