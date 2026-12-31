"""Build a public catalog while retaining each organizer's last verified snapshot."""
import hashlib
import json
import os
import re
import time
import unicodedata
from collections import Counter
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import discovery
from organizer_exclusions import excluded
from source_policy import skip_social

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "site/events.json"
LIVE_CATALOG = "https://ummahnear.com/events.json"
KINDS = {"local", "regional", "national", "online", "jummah"}
STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())


def failure_details(error):
    detail = type(error).__name__
    if isinstance(error, HTTPError):
        endpoint = 'robots' if urlsplit(error.filename or '').path == '/robots.txt' else 'organizer page'
        return f'{detail} {error.code}; {endpoint}'
    if isinstance(error, (URLError, TimeoutError, ConnectionResetError)):
        from cloud_collect import source_gap
        return detail + '; ' + source_gap(error, '').split(':')[0]
    safe_messages = {
        'ISNA public asset changed', 'ISNA event directory changed', 'ISNA event cards changed',
        'ISNA event fields are not literal facts', 'ISNA full date missing',
        'ISNA venue or date range changed', 'ISNA venue name missing', 'ISNA invalid date',
        'MCGP public calendar changed', 'MCGP public event list missing',
        'MCGP event page identity changed', 'MCGP event sitemap changed',
        'MCGP sitemap size needs review', 'MCGP detail budget exhausted', 'MCGP timezone changed',
        'Unexpected organizer redirect', 'Organizer response is too large',
        'On-site event section changed', 'Organizer venue changed',
        'Could not verify the organizer schedule', 'Organizer disallows this fetch',
        'Organizer destination changed', 'Organizer response exceeded size limit',
        'Organizer disallows automated access', 'Organizer event cards changed',
        'ICEB Friday schedule changed; review required', 'Unreadable robots policy',
        'Organizer redirect requires renewed access review', 'Organizer identity unavailable',
        'Organizer approval unavailable', 'Friday schedule needs review',
        'Reviewed program schedule changed', 'Unreviewed organizer endpoint',
    }
    if isinstance(error, ValueError) and str(error) in safe_messages:
        detail += '; ' + str(error)
    return detail


def stamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def public_url(value):
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Expected a public HTTPS organizer URL")
    return value


# Public campus names, checked against each organizer's own location list.
# https://icpcnj.org/contact/  https://wvmuslim.org/contact-us/  https://icfbayarea.com/contact/
CAMPUS_NAMES = {
    'icpcnj.org': ('Islamic Center of Passaic County (ICPC)', {
        ('NJ', 'clifton', '259 pershing rd'): 'ICPC Clifton',
        ('NJ', 'paterson', '152 derrom ave'): 'ICPC Paterson',
        ('NJ', 'prospect park', '190 haledon ave'): 'ICPC Masjid Younis'}),
    'wvmuslim.org': ('West Valley Muslim Association (WVMA)', {
        ('CA', 'cupertino', '20125 bollinger rd'): 'WVMA · Cupertino Islamic Center',
        ('CA', 'los gatos', '16769 farley rd'): 'WVMA · Los Gatos Islamic Center'}),
    'icfbayarea.com': ('Islamic Center of Fremont (ICF)', {
        ('CA', 'fremont', '4039 irvington ave'): 'ICF Irvington',
        ('CA', 'fremont', '42472 albrae st'): 'ICF Masjid Zakariya'}),
}


def campus_label(row):
    """Only an exact venue match can turn a parent identity into a campus name."""
    host = urlsplit(row['source_url']).hostname.removeprefix('www.')
    if host not in CAMPUS_NAMES:
        return row['organizer']
    from event_formats import address_key
    parent, campuses = CAMPUS_NAMES[host]
    key = (row['state'], address_key(row['city']), address_key(row['venue']))
    return parent if row['kind'] == 'online' else campuses.get(key, parent)


def normalize(event, source, checked):
    """Whitelist the public schema; reject malformed facts instead of guessing."""
    if excluded(event) or excluded(source):
        return None
    if any(skip_social(event.get(key)) for key in discovery.URL_FIELDS) or skip_social(source.get('url')):
        return None
    status = event.get("status", "scheduled")
    if status not in {"scheduled", "cancelled", "postponed", "rescheduled"}:
        raise ValueError("Unknown event status")
    if status in {"cancelled", "postponed"}:
        return None
    first = date.fromisoformat(event["start"])
    last = date.fromisoformat(event.get("end") or event["start"])
    if last < first:
        raise ValueError("Event ends before it starts")
    title = str(event["title"]).strip()
    if not title or len(title) > 160:
        raise ValueError("Invalid event title")
    kind = event.get("kind", "local")
    state = event.get("state", source.get("state", ""))
    if kind not in KINDS or (state not in STATES and kind != "online"):
        raise ValueError("Invalid event scope")
    tz = event.get("tz", source["tz"])
    ZoneInfo(tz)
    coords = event.get("coords")
    if coords is not None:
        if (not isinstance(coords, (list, tuple)) or len(coords) != 2
                or not all(isinstance(n, (int, float)) for n in coords)
                or not -90 <= coords[0] <= 90 or not -180 <= coords[1] <= 180):
            raise ValueError("Invalid venue coordinates")
        coords = list(coords)
    result = {"source_id": source["id"], "title": title, "start": first.isoformat(),
              "end": last.isoformat(), "time": str(event.get("time") or "Confirm time with organizer")[:300],
              "tz": tz, "kind": kind, "state": state, "city": str(event.get("city", ""))[:100],
              "venue": str(event.get("venue", ""))[:160], "coords": coords,
              "organizer": source["name"], "url": public_url(event.get("url") or source["url"]),
              "checked": checked, "status": status}
    if source['id'] == 'community-discovery':
        from community_sources import program_identity
        owner = program_identity(result)
        if not owner or event.get('organizer_id', owner[0]) != owner[0]:
            return None
        result['organizer'] = owner[1]
    if event.get("note"):
        result["note"] = str(event["note"])[:300]
    if "validUntil" in event:
        result["validUntil"] = date.fromisoformat(event["validUntil"]).isoformat()
    if source['id'] == discovery.SOURCE['id']:
        reviewed = discovery.published_fields(event)
        # My Calendar on this site labels missing venues as virtual. Snapshots
        # have no join evidence and must not restore these as Online events.
        if kind == 'online' and discovery.fayetteville_event(reviewed['url']):
            return None
        for key in ('organizer', 'checked', 'verified_at', 'expires_at', 'provenance',
                    'registry_id', 'source_url', 'identity_url', 'evidence_url'):
            result[key] = reviewed[key]
        result['organizer'] = campus_label(reviewed)
        # ICF's event template and official contact page disagree on the Albrae
        # street number. Never send directions to either number by guessing.
        from event_formats import address_key
        host = urlsplit(reviewed['source_url']).hostname.removeprefix('www.')
        if (host == 'icfbayarea.com' and result['state'] == 'CA' and address_key(result['city']) == 'fremont'
                and address_key(result['venue'].split(',')[0]) == '42412 albrae st'):
            result.update(venue='Confirm venue with organizer', coords=None)
        # Legacy snapshots have a start only, derived from the faulty metadata.
        # Retain the listing and its original expiry, but never repeat that clock.
        from cloud_discovery import icpc_detail, iscc_detail, UNKNOWN_TIME
        if ((host == 'icpcnj.org' and icpc_detail(result['url']) or iscc_detail(reviewed))
                and re.fullmatch(r'\d{1,2}:\d\d [AP]M', result['time'])):
            result['time'] = UNKNOWN_TIME
    if source['id'] != discovery.SOURCE['id']:
        verified = stamp(checked)
        limit_day = min(last, date.fromisoformat(result.get('validUntil', last.isoformat())))
        end_boundary = datetime.combine(limit_day + timedelta(days=1), datetime.min.time(), ZoneInfo(tz)).astimezone(timezone.utc)
        result['verified_at'] = verified.isoformat()
        expiry = min(verified + timedelta(days=7), end_boundary)
        if event.get('expires_at'):
            expiry = min(expiry, stamp(event['expires_at']))
        result['expires_at'] = expiry.isoformat()
    if kind == "jummah" and "validUntil" not in result:
        raise ValueError("Friday times need an explicit validity date")
    identity = str(event.get("id") or "|".join(str(result[k]) for k in
                   ("title", "start", "end", "time", "venue", "city", "kind")))
    result["id"] = (identity if event.get("source_id") == source["id"] and identity.startswith(source["id"] + ":")
                    else source["id"] + ":" + hashlib.sha256(identity.encode()).hexdigest()[:20])
    return result


def snapshots(catalog):
    """Accept the original beta catalog as a dated NBIC fallback during migration."""
    if not isinstance(catalog, dict):
        return {}
    if catalog.get("version") == 2:
        return {s["id"]: {"last_success": s.get("last_success"),
                          # A newer partial or empty community snapshot may
                          # withdraw a program without advancing last_success.
                          "snapshot_at": ((catalog.get('generated_at') or s.get('last_success'))
                                          if s['id']=='community-discovery' else s.get('snapshot_at')),
                          "events": [e for e in catalog.get("events", []) if e.get("source_id") == s["id"]]}
                for s in catalog.get("sources", []) if s.get("id") and
                (s.get("last_success") or (s['id'] == discovery.SOURCE['id'] and s.get('snapshot_at'))
                 or (s['id']=='community-discovery' and catalog.get('generated_at')))}
    if catalog.get("checked") and isinstance(catalog.get("events"), list):
        return {"nbic": {"last_success": catalog["checked"], "events": [
            dict(e, start=e["date"], end=e["date"], state="NJ", tz="America/New_York", kind="local")
            for e in catalog["events"]]}}
    return {}


def validate_live_catalog(catalog):
    """A readable JSON response is not necessarily a usable live fallback."""
    if not isinstance(catalog, dict):
        raise ValueError("Malformed live catalog")
    if catalog.get("version") == 2:
        sources, events = catalog["sources"], catalog["events"]
        if not isinstance(sources, list) or not sources or not isinstance(events, list):
            raise ValueError("Malformed live catalog collections")
        by_id = {}
        for source in sources:
            key = source["id"]
            if not isinstance(key, str) or not key or key in by_id:
                raise ValueError("Malformed live source ID")
            by_id[key] = source
            if source["last_success"] is not None:
                stamp(source["last_success"])
            if key == discovery.SOURCE['id']:
                discovery.instant(source['snapshot_at'])
        for event in events:
            source = by_id[event["source_id"]]
            if not source["last_success"]:
                raise ValueError("Live event has no verified snapshot")
            normalize(event, source, source["last_success"])
    else:
        previous = snapshots(catalog)["nbic"]
        stamp(previous["last_success"])
        source = {"id": "nbic", "name": "New Brunswick Islamic Center",
                  "url": "https://www.nbic.org/", "tz": "America/New_York"}
        for event in previous["events"]:
            normalize(event, source, previous["last_success"])


def previous_catalogs(path=OUTPUT, live_url=LIVE_CATALOG, *, nationwide=False):
    catalogs = []
    live_available = False
    try:
        catalogs.append(json.loads(path.read_text()))
    except (OSError, ValueError):
        pass
    if live_url:
        try:
            with urlopen(Request(live_url, headers={"User-Agent": "FreshSkyEventTracker/1.0"}), timeout=15) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("Oversize catalog")
            if nationwide:
                from catalog_recovery import complete_previous
                live = complete_previous(raw)
            else:
                live = json.loads(raw)
            validate_live_catalog(live)
            catalogs.append(live)
            live_available = True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            print("Complete live catalog unavailable; cannot establish the published baseline.")
    return catalogs, live_available


def cancellation_key(event, source):
    """Exact official event identity; no titles or links enter the retained marker."""
    try:
        source_url = discovery.canonical_url(event.get('source_url') or source['url'])
        url = discovery.canonical_url(event.get('evidence_url') or event.get('url') or source['url'])
    except ValueError:
        return None
    host = urlsplit(source_url).hostname.removeprefix('www.')
    if (urlsplit(url).hostname.removeprefix('www.') != host or urlsplit(url).path in ('', '/')
            or url == source_url):
        return None
    values = (host, url, event['start'], event.get('end') or event['start'],
              ' '.join(re.findall(r'\w+', event['title'].casefold())))
    return hashlib.sha256('\n'.join(values).encode()).hexdigest()


def retained_cancellations(catalogs, now):
    markers = {}
    for catalog in catalogs:
        if not isinstance(catalog, dict):
            continue
        records = catalog.get('cancellations', [])
        if not isinstance(records, list) or len(records) > 1000:
            raise ValueError('Invalid cancellation history')
        for record in records:
            if (not isinstance(record, dict) or set(record) != {'key', 'verified_at', 'expires_at'}
                    or not isinstance(record['key'], str) or not re.fullmatch(r'[0-9a-f]{64}', record['key'])):
                raise ValueError('Invalid cancellation record')
            verified, expires = discovery.instant(record['verified_at']), discovery.instant(record['expires_at'])
            if not verified < expires <= verified + timedelta(days=366) or verified > now:
                raise ValueError('Invalid cancellation times')
            if now < expires:
                old = markers.get(record['key'])
                if old is None or discovery.instant(old['verified_at']) < verified:
                    markers[record['key']] = dict(record)
                if len(markers) > 1000:
                    raise ValueError('Cancellation history capacity requires review')
    return markers


def remember_cancellation(markers, event, source, now):
    from cloud_discovery import reviewed_identity
    source_url = event.get('source_url') if source['id'] == discovery.SOURCE['id'] else source['url']
    event = dict(event, source_url=source_url)
    if not reviewed_identity(dict(event, source_url=source_url), now):
        return
    key = cancellation_key(event, source)
    if key is None:
        return
    end = date.fromisoformat(event.get('end') or event['start'])
    expires = datetime.combine(end + timedelta(days=1), datetime.min.time(),
                               ZoneInfo(event.get('tz') or source['tz'])).astimezone(timezone.utc)
    if not now < expires <= now + timedelta(days=366):
        return
    markers[key] = dict(key=key, verified_at=now.isoformat(), expires_at=expires.isoformat())
    if len(markers) > 1000:
        raise ValueError('Cancellation history capacity requires review')


def build_catalog(sources, fetcher, catalogs, now, *, earlier=None, initial=None):
    checked = now.astimezone(timezone.utc).isoformat()
    cancellations = retained_cancellations(catalogs, now)
    previous = {}
    for catalog in catalogs:
        try:
            candidates = snapshots(catalog)
        except (KeyError, TypeError, AttributeError):
            continue
        for key, snapshot in candidates.items():
            try:
                revision = 'snapshot_at' if key in (discovery.SOURCE['id'], 'community-discovery') else 'last_success'
                if stamp(snapshot[revision]) > now:
                    continue
                if key not in previous or stamp(snapshot[revision]) > stamp(previous[key][revision]):
                    previous[key] = snapshot
                elif key == 'community-discovery' and stamp(snapshot[revision]) == stamp(previous[key][revision]):
                    present = {e['id'] for e in snapshot['events']}
                    previous[key]['events'] = [e for e in previous[key]['events'] if e['id'] in present]
                elif key == 'isna' and stamp(snapshot[revision]) == stamp(previous[key][revision]):
                    # An incomplete directory can remove withdrawn URLs without
                    # advancing verification. Never resurrect them from a tie.
                    urls = {row['url'] for row in snapshot['events']}
                    previous[key]['events'] = [row for row in previous[key]['events'] if row['url'] in urls]
            except (AttributeError, TypeError, ValueError):
                continue
    result = {"version": 2, "generated_at": checked, "sources": [], "events": []}
    for source in sources:
        if excluded(source):
            continue
        record = {k: source[k] for k in ("id", "name", "url", "state", "tz", "reuse_basis", "coverage_group", "role") if k in source}
        record.update(last_attempt=checked, last_success=None, status="error", event_count=0)
        try:
            verified = checked
            if earlier and source['id'] in earlier:
                verified, proof, rows = earlier[source['id']]
                record.update(morning_check=proof, last_attempt=verified)
            elif initial and source['id'] in initial:
                verified, proof, rows = initial[source['id']]
                record.update(last_attempt=verified)
                if rows is None:
                    raise ValueError('First read unavailable')
                record['first_check'] = proof
            else:
                rows = fetcher(source["id"], now)
            if not isinstance(rows, list):
                raise ValueError("Adapter did not return a verified snapshot")
            if source['id'] != discovery.SOURCE['id']:
                for row in rows:
                    if row.get('status') == 'cancelled':
                        remember_cancellation(cancellations, row, source, now)
            events = [item for row in rows if (item := normalize(row, source, verified))]
            record.update(last_success=verified, status="ok")
            if source['id'] == 'community-discovery':
                from community_sources import ProgramBatch
                if isinstance(rows, ProgramBatch) and (rows.unavailable or rows.disputed):
                    # Restore only unreadable programs. Changed, cancelled or
                    # disputed sessions do not inherit an old venue or clock.
                    for old_row in previous.get(source['id'], {}).get('events', []):
                        if old_row.get('title') not in rows.unavailable:
                            continue
                        try:
                            kept = normalize(old_row, source, old_row['checked'])
                            if kept and stamp(kept['checked']) <= now < stamp(kept['expires_at']):
                                events.append(kept)
                        except (ValueError, TypeError, KeyError, AttributeError):
                            continue
                    # A dated, empty partial replaces withdrawn rows without
                    # reporting the failed read as a new verification.
                    prior = previous.get(source['id'], {}).get('last_success')
                    oldest = min((e['checked'] for e in events), key=stamp, default=prior)
                    record.update(status='partial', message='Community program evidence incomplete.',
                                  last_success=oldest)
            if source['id'] == discovery.SOURCE['id']:
                record['snapshot_at'] = checked
                from cloud_discovery import UNAVAILABLE_URLS, CANCELLED_EVENTS, REPORT, SKIPPED_MOSQUE_SOURCES
                for row in CANCELLED_EVENTS:
                    remember_cancellation(cancellations, row, source, now)
                from cloud_discovery import (RESOLVED_URLS, calendar_resolved, DEFERRED_PAGES,
                                             DEFERRED_OCCURRENCES, occurrence, page_pair, prior_dates)
                fresh = {row['id'] for row in events}
                resolved = RESOLVED_URLS | {discovery.canonical_url(row['evidence_url']) for row in events}
                retained = []
                prior = previous.get(source['id'], {}).get('events', [])
                dates = prior_dates(prior)
                for row in prior:
                    url = discovery.canonical_url(row['evidence_url'])
                    if row['id'] in fresh or calendar_resolved(url, row, resolved, dates) or excluded(row) or not discovery.eligible(row, now):
                        continue
                    # A failed or missing page is not an authoritative empty
                    # scan. Only an actual cloud scan can assert a missing lead.
                    if (url in UNAVAILABLE_URLS or row.get('source_url') in SKIPPED_MOSQUE_SOURCES
                            or REPORT.get('checked_at') == checked):
                        kept = normalize(row, source, row['checked'])
                        if kept is not None:
                            retained.append(kept)
                if retained:
                    from cloud_discovery import CONFIRMED_DETAILS, detail_key
                    events = retained + events
                    current = REPORT.get('checked_at') == checked
                    deferred = [row for row in retained if current and occurrence(row) in DEFERRED_OCCURRENCES]
                    REPORT['deferred_occurrences'] = len(deferred)
                    unresolved = [row for row in retained if row['source_url'] not in SKIPPED_MOSQUE_SOURCES
                                  and not (current and (page_pair(row) in DEFERRED_PAGES
                                                        or occurrence(row) in DEFERRED_OCCURRENCES
                                                        or detail_key(row) in CONFIRMED_DETAILS))]
                    REPORT['unresolved_retained'] = len(unresolved)
                    if unresolved:
                        from cloud_discovery import PAGE_ISSUES, PARTIAL_CALENDARS
                        reasons = Counter()
                        for row in unresolved:
                            pair = page_pair(row)
                            reason = ('mixed_calendar' if pair[1] in PARTIAL_CALENDARS
                                      else PAGE_ISSUES.get(pair, 'no_outage_proof'))
                            reasons[reason] += 1
                        REPORT['unresolved_reasons'] = dict(sorted(reasons.items()))
                        record.update(status='partial', message='Some discovery sources are unavailable; previous verification dates are retained.')
                if REPORT.get('page_scan_incomplete'):
                    record.update(status='partial', message='Discovery source coverage is incomplete.')
                REPORT['retained_after_outage'] = len(retained)
                # Only standalone grants are required social sources. A
                # previously recorded policy skip is accounted for below.
                social_counts = REPORT.get('official_social', {})
                if (social_counts.get('granted_accounts', 0) !=
                        social_counts.get('granted_accounts_read', 0) + social_counts.get('granted_accounts_protected', 0)):
                    record.update(status='partial', message='Discovery source coverage is incomplete.')
                for prefix in ('native', 'new_organizer'):
                    coverage = REPORT.get(prefix + '_coverage')
                    if not coverage:
                        continue
                    skips = REPORT.get(prefix + '_mosque_skips', 0)
                    # The native receipt pairs each source scan with an identity check.
                    scan_count = coverage['required'] / 2 if prefix == 'native' else coverage['required']
                    if coverage['successful'] + skips != coverage['required'] or skips >= scan_count:
                        record.update(status='partial', message='Discovery source coverage is incomplete.')
        except Exception as error:
            failure = failure_details(error)
            print(f"{source['id']}: check failed ({failure}); retaining original verification dates.")
            events = []
            old = previous.get(source["id"])
            if old:
                try:
                    from isna_source import IncompleteDirectory
                    held = (error.held_urls if source['id'] == 'isna' and isinstance(error, IncompleteDirectory)
                            else ())
                    events = [item for row in old["events"] if not held or row['url'] not in held
                              if (item := normalize(row, source, row['checked'] if source['id']=='community-discovery'
                                                    else old["last_success"]))]
                    record["last_success"] = old["last_success"]
                    if source['id'] == discovery.SOURCE['id']:
                        record['snapshot_at'] = old['snapshot_at']
                except (KeyError, TypeError, ValueError):
                    events = []
            record["message"] = "Organizer check unavailable. Confirm current details directly."
        if source['id'] == discovery.SOURCE['id']:
            record.setdefault('snapshot_at', None)
            events = [event for event in events if discovery.eligible(event, now)]
            record['last_success'] = min((event['checked'] for event in events), default=None)
            if record['status'] == 'ok' and not events:
                record['message'] = 'No current reviewed discovery events.'
        events = [event for event in events if stamp(event['checked']) <= now < stamp(event['expires_at'])]
        # Exact duplicates disappear even if an organizer gives them different IDs.
        unique = {}
        for event in events:
            key = tuple(str(event[k]).casefold() for k in
                        ("title", "start", "end", "time", "venue", "city", "kind"))
            if source['id'] == discovery.SOURCE['id']:
                # Online and multi-state programs can share every other fact.
                key += (event['state'], event['organizer'].casefold(),
                        urlsplit(event['source_url']).hostname.removeprefix('www.'))
            unique[key] = event
        record["event_count"] = len(unique)
        result["sources"].append(record)
        result["events"].extend(unique.values())
    by_source = {source['id']: source for source in result['sources']}
    if len(cancellations) > 1000:
        raise ValueError('Cancellation history capacity requires review')
    result['events'] = [event for event in result['events']
                        if cancellation_key(event, by_source[event['source_id']]) not in cancellations]
    result['cancellations'] = sorted(cancellations.values(), key=lambda record: record['key'])
    result['events'] = deduplicate_sources(result['events'], result['sources'])
    for source in result['sources']:
        retained = [e for e in result['events'] if e['source_id'] == source['id']]
        source['event_count'] = len(retained)
        if source['id'] == discovery.SOURCE['id']:
            source['last_success'] = min((event['checked'] for event in retained), default=None)
    result["events"].sort(key=lambda e: (e["start"], e["title"], e["source_id"]))
    return result


def deduplicate_sources(events, sources):
    """Prefer current direct adapters to matching reviewed discovery records."""
    by_source = {source['id']: source for source in sources}
    def words(value):
        return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', value).casefold())
    # A calendar or export can carry several titled programs on one day.
    # A single-event permalink still identifies revised wording across adapters.
    titles = {}
    for event in events:
        if event['source_id'] == discovery.SOURCE['id']:
            key = (discovery.canonical_url(event['url']), event['start'])
            titles.setdefault(key, set()).add(words(event['title']))

    def keys(event):
        facts = ('facts', words(event['title']), event['start'], event['state'], words(event['city']),
                 words(event['venue']), words(event['time']))
        if event['kind'] == 'online':
            facts += (words(event['organizer']),)
        result = {facts}
        source_url = event.get('source_url') or by_source[event['source_id']]['url']
        try:
            url = discovery.canonical_url(event['url'])
            # A shared calendar/homepage URL is not an event's canonical identity.
            if url != discovery.canonical_url(source_url) and len(titles.get((url, event['start']), ())) <= 1:
                result.add(('url', url, event['start']))
        except ValueError:
            pass  # Existing adapters retain their own URL validation policy.
        return result
    result = [event for event in events if event['source_id'] != discovery.SOURCE['id']]
    reviewed = sorted((event for event in events if event['source_id'] == discovery.SOURCE['id']),
                      key=lambda event: event['checked'], reverse=True)
    # Index already accepted keys once instead of reparsing every URL and
    # title for every comparison in a nationwide catalog.
    indexed = {}

    def add(row):
        for key in keys(row):
            indexed.setdefault(key, {})[row['id']] = row

    for row in result:
        add(row)
    for event in reviewed:
        matches = {identifier: row for key in keys(event)
                   for identifier, row in indexed.get(key, {}).items()}.values()
        if any((old['source_id'] != discovery.SOURCE['id'] and by_source[old['source_id']]['status'] == 'ok')
               or stamp(old['checked']) >= stamp(event['checked']) for old in matches):
            continue
        if matches:
            removed = {old['id'] for old in matches}
            result = [old for old in result if old['id'] not in removed]
            for old in matches:
                for key in keys(old):
                    indexed[key].pop(old['id'], None)
        result.append(event)
        add(event)
    return result


def check_publication(catalog):
    from publication_quality import screen
    return screen(catalog, CAMPUS_NAMES, campus_label, cancellation_key)


def coverage(catalog, previous):
    """Count distinct programs separately from recurring dated occurrences."""
    from mosque_affiliations import REGISTRY, evidence, organizer_profile
    def organizer(event):
        # Use the identity already assigned at verification, including on
        # export runners without the in-memory national organizer roster.
        if event.get('organizer_id'):
            return event['organizer_id']
        profile = organizer_profile(event)
        if profile:
            return profile['id']
        link = evidence(event)
        return next((m['id'] for m in REGISTRY['mosques'] if m['id'] == link), event['organizer'])
    def program(event):
        return (organizer(event), *(re.sub(r'[\W_]+', '', str(event.get(key, '')).casefold())
                                    for key in ('title', 'city')))
    programs = {program(event) for event in catalog['events']}
    newest = max((old for old in previous if isinstance(old, dict) and old.get('version') == 2
                  and isinstance(old.get('events'), list) and isinstance(old.get('generated_at'), str)),
                 key=lambda old: old.get('generated_at', ''), default=None)
    earlier = {program(event) for event in newest['events']} if newest else None
    cloud = catalog.get('discovery', {})
    cloud['published'] = sum(event['source_id'] == discovery.SOURCE['id'] for event in catalog['events'])
    cloud['status'] = ('unavailable' if not cloud.get('checked_at') else 'verified' if cloud.get('accepted')
                       else 'needs_review' if cloud.get('candidates') else 'empty')
    catalog['coverage'] = {
        'dated_listings': len(catalog['events']), 'distinct_programs': len(programs),
        'new_programs_since_previous_build': len(programs - earlier) if earlier is not None else None,
        'organizers_with_events': len({organizer(event) for event in catalog['events']}),
        'unavailable_sources': [source['id'] for source in catalog['sources'] if source['status'] != 'ok'],
        'pending_discovery': cloud.get('pending', 0),
    }
    if 'state_directory' in catalog:
        mosque_ids = {m['id'] for m in REGISTRY['mosques']}
        mosques = {e['organizer_id'] for e in catalog['events'] if e.get('organizer_id') in mosque_ids}
        def dates(snapshot):
            return {(program(e), e['start']) for e in snapshot['events'] if e['kind'] != 'jummah'}
        zone = ZoneInfo('America/New_York')
        today = stamp(catalog['generated_at']).astimezone(zone).date()
        fresh = {e['organizer_id'] for e in catalog['events']
                 if e['kind'] != 'jummah' and e.get('organizer_id') in mosque_ids
                 and stamp(e['checked']).astimezone(zone).date() == today}
        catalog['coverage']['nationwide'] = {
            'mosques_with_fresh_events': len(fresh),
            'new_dated_events_since_previous_build': len(dates(catalog) - dates(newest)) if newest else None,
            'dated_listings': len(catalog['events']),
            'distinct_programs': len(programs),
            'new_programs_since_previous_build': catalog['coverage']['new_programs_since_previous_build'],
            'mosques_with_listings': len(mosques),
            'discovery_listings': cloud['published'],
            'without_coordinates': sum(e['kind'] == 'local' and not e.get('coords') for e in catalog['events']),
        }


def require_current_discovery(catalog):
    source = next((s for s in catalog['sources'] if s['id'] == discovery.SOURCE['id']), {})
    if source.get('status') not in {'ok', 'partial'} or source.get('snapshot_at') != catalog['generated_at']:
        raise RuntimeError('Current automatic discovery batch unavailable; preserving the published catalog.')


def main():
    from public_sources import publication_access
    with publication_access():
        publish_catalog()


def publish_catalog():
    import organizer_approvals as approvals
    from public_sources import SOURCES, collect_direct, fetch_events, read_public
    from central_mosques import MOSQUES
    from mosque_coverage import review, shared_mosque_reader
    now = datetime.now(timezone.utc)
    recovery_cutoff = time.monotonic() + 10 * 60  # leave headroom in the 15-minute collection step
    saved = approvals.install_remote(now)
    previous, live_available = previous_catalogs(nationwide=True)
    if not live_available:
        raise RuntimeError('Live cancellation history unavailable; preserving the published catalog.')
    from mosque_affiliations import publication_sources, read_approved_source, approved_roster
    sources = publication_sources(SOURCES, now)
    roster = approved_roster(MOSQUES, now)
    read_page = shared_mosque_reader(roster, read_public)
    from first_reads import receive
    initial = receive(now, os.environ)

    prior_report = previous[-1].get('discovery') if previous else None
    if not isinstance(prior_report, dict) or prior_report.get('checked_at') != previous[-1]['generated_at']:
        prior_report = None

    def fetch_source(source_id, checked):
        # The final catalog is the hash-checked live baseline. Only its public
        # evidence URLs can supplement rotating leads, never its facts as new data.
        return fetch_events(source_id, checked, mosque_reader=read_page,
                            prior_events=previous[-1]['events'], prior_report=prior_report)

    def approved_fetch(source_id, checked):
        return read_approved_source(source_id, checked, fetch_source)

    from morning_roles import proven_roles
    baseline = previous[-1] if previous else {}
    earlier = proven_roles(baseline, baseline.pop('_deployment_status', {}), sources, now, os.environ)
    pending = [s for s in sources if s['id'] not in earlier and s['id'] not in initial]
    reader = collect_direct(pending, now, approved_fetch, recovery_cutoff)
    catalog = build_catalog(sources, reader, previous, now, earlier=earlier, initial=initial)
    if earlier:
        print(f'Same-morning verified roles: {len(earlier)}. Current checks: {len(pending)}.')
    from cloud_discovery import REPORT
    from workspace_clock import AUTOMATIC_EVENTS
    if os.environ.get('GITHUB_EVENT_NAME') in AUTOMATIC_EVENTS:
        require_current_discovery(catalog)
    catalog['discovery'] = dict(REPORT)
    from mosque_affiliations import apply
    apply(catalog, now)
    catalog['mosques'] = [
        {key: mosque[key] for key in ('id', 'name', 'url', 'city', 'address')}
        for mosque in roster if not mosque.get('directory_link_retired')
    ]
    # Pass the same verified approval snapshot to the state exporter across build steps.
    from catalog_export import directory_rows
    from mosque_affiliations import REGISTRY
    catalog['state_directory'] = directory_rows(catalog['mosques'], REGISTRY['mosques'], now)
    import venue_points
    venue_points.apply(catalog, now)
    approvals.add_places(catalog['state_directory'], saved, now)
    withheld = check_publication(catalog)
    print('Publication checks, withheld by reason:', withheld)
    coverage(catalog, previous)
    # Required calendar reads have priority over optional site audits.
    catalog['mosque_source_coverage'] = review(now, read_page, sources=catalog['sources'])
    temporary = OUTPUT.with_suffix(".tmp")
    temporary.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(OUTPUT)
    print(f"Built catalog: {len(catalog['events'])} dated records from {len(catalog['sources'])} organizer sources.")


if __name__ == "__main__":
    main()
