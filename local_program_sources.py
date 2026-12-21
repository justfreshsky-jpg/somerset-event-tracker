"""Follow the ICEB calendar's own public next-page links, within a short horizon."""
import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import timedelta
from zoneinfo import ZoneInfo

ICEB_CALENDAR = 'https://www.icebnj.net/events/'
MAX_PAGES = 20


def fetch_iceb_calendar(now, read):
    from public_sources import parse_iceb
    today = now.astimezone(ZoneInfo('America/New_York')).date()
    horizon = (today + timedelta(days=59)).isoformat()
    pending, seen, events = {ICEB_CALENDAR}, set(), {}
    # The calendar currently has eight six-item pages. Bound future growth;
    # only published occurrences are read, never inferred weekly recurrences.
    with ThreadPoolExecutor(max_workers=4) as pool:
        while pending and len(seen) < MAX_PAGES:
            urls = sorted(pending, key=lambda u: int(u.rsplit('=', 1)[1]) if '?pno=' in u else 1)
            urls = urls[:MAX_PAGES - len(seen)]
            pending.difference_update(urls)
            seen.update(urls)
            # ThreadPoolExecutor does not inherit the caller's recovery deadline.
            pages = [pool.submit(copy_context().run, read, url) for url in urls]
            for page_result in pages:
                body = page_result.result()
                for row in parse_iceb(body, now):
                    if row['start'] <= horizon:
                        events[row['id']] = row
                for page in re.findall(r'href=["\x27]/events/\?pno=([1-9]\d{0,2})["\x27]', body):
                    url = ICEB_CALENDAR if page == '1' else ICEB_CALENDAR + '?pno=' + page
                    if url not in seen:
                        pending.add(url)
    return list(events.values())
