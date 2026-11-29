import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

URL = "https://www.nbic.org/"
AGENT = "FreshSkyEventTracker/1.0 (+https://freshskyllc.org)"
ZONE = ZoneInfo("America/New_York")


class Paragraphs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = None
        self.rows = []

    def handle_starttag(self, tag, attrs):
        if tag == "p":
            self.parts = []

    def handle_data(self, text):
        if self.parts is not None:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag == "p" and self.parts is not None:
            self.rows.append(" ".join("".join(self.parts).split()))
            self.parts = None


def read(url):
    with urlopen(Request(url, headers={"User-Agent": AGENT}), timeout=25) as response:
        return response.read(2_000_001).decode()


def refresh():
    rules = RobotFileParser()
    rules.parse(read(URL + "robots.txt").splitlines())
    if not rules.can_fetch(AGENT, URL):
        raise ValueError("Organizer disallows this fetch")
    html = read(URL)
    parser = Paragraphs()
    block = html.split('id="block-yui_3_17_2_1_1781711974837_2620"', 1)
    if len(block) != 2:
        raise ValueError("On-site event section changed")
    parser.feed(block[1].split("</div>", 1)[0])
    venue = re.search(r'"mapLat":([-\d.]+),"mapLng":([-\d.]+),"addressTitle":"New Brunswick Islamic Center\s*","addressLine1":"1330 Livingston', html, re.I)
    if not venue:
        raise ValueError("Organizer venue changed")
    now = datetime.now(timezone.utc)
    events = []
    recognized = 0
    for row in parser.rows:
        match = re.fullmatch(r'([A-Za-z]{3}) (\d{1,2})(?:,? (20\d\d))?\s*[-–]\s*(.{1,120})', row)
        if not match:
            continue
        month, day, year, details = match.groups()
        if re.search(r'cancel|postpone|reschedul|off.site|virtual|zoom', details, re.I):
            continue
        date = datetime.strptime(f"{month} {day} {year or '2026'}", "%b %d %Y").date()
        recognized += 1
        if date < now.astimezone(ZONE).date():
            continue
        clock = re.search(r'\s+(1[0-2]|0?[1-9])(?::([0-5]\d))?\s*([ap]m)$', details, re.I)
        title = re.split(r'\s+(?:with\s|\d{1,2}(?=[:ap]))', details, maxsplit=1, flags=re.I)[0].strip()
        events.append({"title": title, "date": date.isoformat(),
                       "time": f"{clock[1]}:{clock[2] or '00'} {clock[3].upper()}" if clock else "Confirm time with organizer",
                       "city": "North Brunswick, NJ", "organizer": "New Brunswick Islamic Center",
                       "coords": [float(venue[1]), float(venue[2])], "url": URL})
    if not recognized:
        raise ValueError("Could not verify the organizer schedule")
    Path("site/events.json").write_text(json.dumps({"checked": now.isoformat(), "events": events}))


if __name__ == "__main__":
    refresh()
