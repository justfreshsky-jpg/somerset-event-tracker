# Public nearby browsing

Central Jersey remains the default. Visitors can choose a city and two-letter
state abbreviation or a five-digit ZIP area, or explicitly request browser
location. Coordinates stay in browser memory and are cleared when switching
back to Central Jersey. No location is put in URLs or browser storage.
The host receives ordinary static-file requests, including the relevant state
catalog filename; it does not receive the precise location or search string.

Distances are straight-line Haversine miles with a fixed 20-mile boundary.
Manual selection uses an approximate representative Census place/ZCTA point.
Not all USPS ZIP codes have a Census ZIP area. Ambiguous cities require ZIP.
No city centroid is substituted for missing event venue coordinates.
Online and ISNA/ICNA tabs retain their independent national scope.

`tools/build_locations.py` produces the checked-in offline lookup from the 2026
Census Gazetteer public downloads; source URLs and downloaded ZIP hashes are
recorded in the JSON. Regenerate deliberately, not at every daily event build.
The lookup loads only on manual search. No external geocoder or paid API is used.

The publisher's catalog-index.json has version 1 and states with `state`, `url`, `sha256`,
and `bounds: [south, west, north, east]`. Each relative catalog/us-XX.json is a version 2
event/source catalog. Bounds select potentially intersecting states, including
borders; exact distance then filters events. Each shard is bounded to 2 MB and
SHA-256 checked before merging. Unavailable/mismatched shards leave existing
readable events in place and show an honest partial-load message.

Run `node --test tests/filters.cjs tests/languages.cjs tests/nearby.cjs tests/nearby-ui.cjs`.
The browser QA covers 320/390/768/1280 widths in all four languages, native
keyboard tab movement, clear-filter focus, manual ZIP/city lookup and 200% text.
The denial/stale-callback tests mock geolocation and do not read the user's position.
