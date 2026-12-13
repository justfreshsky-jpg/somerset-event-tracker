# Public nearby browsing

Central Jersey is the default for first-time visitors. The Nearby location form
accepts a city name, city and state, or a ZIP. It also offers an optional
state/city list and an explicit device-location button. On the unified site, a
chosen manual city is saved locally for Prayer, Mosques and Events. Clear saved
city removes that preference and returns Events to Central Jersey. Device
coordinates stay in tab memory and are cleared on return to Central Jersey.
The host receives ordinary static-file requests, including the relevant state
catalog filename; it does not receive the precise location or search string.

Distances are straight-line Haversine miles with a 30-mile default and optional 20 or 50 mile boundaries.
Manual selection uses an approximate representative Census place/ZCTA point.
Not all USPS ZIP codes have a Census ZIP area. Ambiguous cities require a state or ZIP.
No city centroid is substituted for missing event venue coordinates.
Online and ISNA/ICNA tabs retain their independent national scope.

`tools/build_locations.py` produces the checked-in offline lookup from the 2026
Census Gazetteer public downloads; source URLs and downloaded ZIP hashes are
recorded in the JSON. Regenerate deliberately, not at every daily event build.
The lookup loads for a place search or to label a requested device position. Browser locations never go to an external geocoder.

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

Location requests remain synchronous with a button click. A browser that already
blocks location will not show a new permission prompt: the page explains the site
permission setting and keeps manual entry available. Denied permission, unavailable
location and timeouts have separate translated messages. After 12 seconds, the page
restores the button and explains manual entry even if an embedded browser is silent.
A visitor can still grant permission later; a response cannot replace a subsequent
manual choice or new location request. No browser/OS permission
is changed by the application.
