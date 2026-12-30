# Deterministic event and source discovery

The existing Workspace clock dispatches GitHub discovery at 00:00 America/New_York.
Midnight exists on both daylight-saving transitions. Allow up to three hours,
ending before 03:20 Eastern. The ordinary publication and conditional recovery
remain at 03:30 and 04:05. Manual discovery has a 30-minute ceiling. Native run provenance and the real cloud schedule require
separate deployment verification; a fixture or manual preview is not evidence.
Keep a single active discovery owner and preserve the existing public-only intake.
No private Workspace context or private planner content enters research.

## Intake versions and independent verification

The native `health-status` branch contains an atomic URL batch and status-only
receipt. Its SHA-256 binds the exact `discovery-batch.json` bytes to the original
schedule run ID, attempt 1, commit, times and source coverage in `discovery.json`.
The publisher accepts only today's valid original proof, never a manual test or
stale CSV. Legacy CSV/version 1 parsing remains available for fixture compatibility;
the live loader uses only the native version 2 batch:

```json
{"version":2,"events":[],"candidates":[{"source_url":"https://official.example/","url":"https://official.example/events/program"}],"gaps":[]}
```

At most 24,000 URL candidates and 8,000 fixed-reason gaps are accepted. The bounded
collector uses approved official seeds and same-host event index links.
No social platform requests or private sign-ins. No directory bulk
extraction or private sign-in is attempted. It cannot classify a mosque or
synthesize dates. The publisher checks same-host public HTTPS,
reviewed identity and structured Event JSON-LD. Date/time, venue, country, scheduled
status and organizer identity must survive the ordinary independent verifier.
A source must already have an explicitly reviewed timezone; missing timezone or
unstructured evidence remains unapproved. Public text translation is the only AI
step. A generic successful fetch is not event confirmation.

Version 1 observations retain the bounded retry cache. Version 2 URL candidates are
rediscovered by the daily collector; temporary fetch failures preserve still-valid
matching published events with their original timestamps. Changed or conflicting
facts never gain freshness merely through a retry. Missing/stale intake fails the
discovery source instead of reporting a healthy empty scan.

When a shared calendar times out, an event from the retry cache can confirm
only that event. Unrelated listings keep their original timestamps and expiry.
On a readable calendar, retain a prior date only when its own verification
failed temporarily. Complete empty reads, changed details, cancellations and
organizer holds still take precedence. The discovery receipt counts calendars
with mixed results without recording event text or URLs.

For a successful current seed scan, a temporarily unavailable announcement
on the same approved mosque website can be deferred separately. The
hash-checked release carries bounded, date-scoped digests for the exact
organizer, source and page. Recovery skips those pages and their cached
candidates until the next Eastern date. The next scan uses the normal queue,
including the bounded revisit of previously published links. Deferral cannot
extend verification or expiry. Readable withdrawals, cancellations, lost
approvals and organizer holds still win.

Required-role coverage measures completion under this policy. It is separate
from raw successful reads, protected site skips, deferred pages and retained
listings. Missing leads without outage evidence, incomplete seed coverage,
a wholly unreadable page scan and unresolved mixed calendars remain partial.
Discovery diagnostics do not contain event text, exception bodies or URLs.
For an unresolved page limit, the workflow reports only the first 16 hex
characters of the SHA-256 of the seed and actual requested URL, the role,
the observed lower bound and the byte limit. The reader stops at limit + 1.
Compare the fingerprints locally before considering a scoped exception.
The same diagnostic applies during the supplemental organizer scan. Rejected
redirects identify the original seed and the page issuing the redirect by
digest, along with the request role and rejection category. Neither an
oversize response nor a rejected redirect grants protected-skip credit.
Do not expand their failed placeholder links into event evidence.
If a linked index exceeds its limit, a readable seed may offer an explicit
same-organizer export of that index. Only matching, unfiltered export paths
qualify. A category feed or redirected substitute cannot clear the gap.
Use at most one remaining link slot per pass. If both file variants were
advertised and the original export returned 404 or 410, retain a hard
size_limit_alt gap bound to an opaque fingerprint of the index and export. Only the normal same-day recovery can use the alternate
when both variants are still advertised. Denials never activate this path. Require a
single complete calendar with every declared occurrence parseable. Normal independent event
verification still applies. Never substitute for an unreadable seed or policy.

The publisher can also recheck up to eight seed failures within a shared
35-second budget. Eligible failures are plain page-size gaps and rejected
redirects on the reviewed Bothell and Detroit seeds. Start again at the
approved seed, never at the rejected destination. The Detroit seed links
directly to its HTTPS calendar. Prefer it to the obsolete HTTP redirect.
Only the measured Las Vegas homepage uses the existing 3 MB tier there. Each requires a verified current automatic batch, a
matching seed self-link and current approval. This does not retry protected
outages or authorize an alternative export. Original discovery coverage is
preserved as native_receipt_coverage when an extra read takes place.
Only successful guarded reads count toward effective native_coverage.
Any remaining gap stays unresolved. The scheduled receipt is never rewritten.

A renamed Morris County ticket can change its slug once. Require the same
HTTPS host, ticket ID, a fresh policy-checked read, one matching canonical
event URL, exact organizer and the usual date and venue checks.

The reviewed Brooklyn move is bound to one existing organizer grant. Its old
robots endpoint points at a homepage. Never interpret that as permission.
Require a permanent redirect to the exact reviewed root, independent policy
checks on the new origin, and matching name and full address in collection
and publication. Only the current run can use the new host. A changed target
or identity stays unresolved. A denied read is a protected skip under the
original obligation and never grants event evidence or fresh verification.

A gateway error returned in place of a calendar cannot clear events. Explicit
gateway outages use the existing dated deferral rules. Unknown HTML and
malformed exports remain unresolved.

Al-Wali reads only posts whose reviewed window includes the Eastern day.
An expired post cannot block another program. When every window has ended,
report a review gap. An empty inventory cannot certify a successful scan.

A later successful automatic publication replaces the earlier daily delivery
receipt even if it remains partial. Its real counts and digest travel together.

## Confirmation and eligibility

An approved organizer's clear current official announcement is sufficient for an
event. Official calendars and organizer-linked registration pages can provide
event evidence. Mirrors provide availability, not
independent identity confirmation. Unknown or conflicting organizers stay pending.
The public registry is only a dated approval export; detailed review evidence is
kept privately. Approval must be current and explicitly marked approved. Review
identity/source changes when observed. The national reviewer targets weekly
checks. The 30-day backstop for stale review receipts is separate. Approved
exports keep their original expiry until a successful review.
No new event row requires a separate owner prompt once its evidence passes policy.

## Source additions and corrections

1. Read repository instructions and reconcile the current default branch and live
   catalog. Preserve other work and existing URLs.
2. Check actual official identity, explicit dates, timezone, venue, status, reuse
   permissions and source-role equivalence. Search snippets alone are insufficient.
3. Add bounded adapters or approved structured candidates. Unreadable social posts,
   unsupported image-only schedules and missing eligibility remain gaps.
4. Run README checks, review the public-only diff and publish through a normal PR.
5. Verify the deployment separately and later record original automatic receipts.

Directory discovery is not an unrestricted data license. In particular, do not
assume Zabihah offers a free bulk national export. Retain targeted evidence links
and use permitted access only. No new accounts, contact messages, registrations,
paid services, credentials or family/school content are authorized by this source
workflow. National expansion is bounded by measured free capacity and does not
change the private planner's Central Jersey projection.

When a Prayers Connect profile lacks a website, the directory job searches the
attributed East Coast Muslim open data and one optional anonymous Wikidata
country query for official websites. Both are lookup sources only. Matching
requires a location within 120 metres and an exact normalized name or street
address. Conflicting website links stay unresolved. The original profile stays
intact and separate references travel with its digest-verified daily batch.
Workspace independently checks organizer identity, address and eligibility
before an official website can enter daily event discovery. During the interval
between midnight and ordinary publication, a source push without usable
same-day discovery leaves the current catalog online.

The directory pass also queries [OpenStreetMap](https://www.openstreetmap.org/copyright)
(© OpenStreetMap contributors, ODbL) and [DBpedia](https://www.dbpedia.org/resources/sparql/)
(Wikipedia-derived data) through the University of Freiburg's public QLever service.
Each optional index uses a fixed query, one bounded response and the existing
run deadline. Public location matches and website leads for known US profiles
enter separate checks. Overlapping records do not count as independent votes.

## Directory-only locations

The daily collection can supply a matching location reference from East Coast
Muslim, OpenStreetMap or a rotating Overture Maps group. It compares full names
or published aliases, numbered streets, city, state and a 350-metre campus
limit. Repeated addresses, ambiguous references and known copies are withheld.
The resulting reference is a lead only.

The public reader accepts an optional complete list of dated public places in
the existing version 2 snapshot. Only a current entry with a matching ID and
public directory link can reach the state files. The reader drops expired,
held, suspended and overlapping entries. Apply this step after all event and
venue work. Never use these records in organizer selection, Friday times, event
attribution or the legacy feed. A new empty list clears older places.

Release the compatible reader first. Roll back the producer first and confirm
a fresh snapshot without the optional field before reverting this reader.

Organizer websites supply event evidence. Production skips social accounts,
posts and social links during directory enrichment, source checks, event
verification and fallback publication. A missing website remains an open
lead for the next permitted directory or website pass. An older account
grant never counts as a successful website scan.

The optional country indexes run only with sufficient directory time left.
The US OpenStreetMap query has a 60-second timeout. Compressed and decoded
responses are each capped at 2 MB. Name and street matches still require a
nearby point and competing destinations remain unresolved.

## Daily coverage and supplemental sources

An approved identity contributes its reviewed official source each day. Exact
duplicate URLs share a read. The 8,000-seed guard fails explicitly on overflow.
An attempted site can be unreadable. Keep individual failures in the receipt,
retain existing expiry rules, and rebuild tomorrow's seed list from all current
approvals. After the primary pass, an advertised RSS/Atom feed or a declared
sitemap can supply additional same-organizer URLs within the existing time and
three-primary-candidate limit. Up to four additional announcements per source
share a rotating 384-link daily reserve after the primary pass. Hard limits
on total candidates, batch bytes and the publication job still apply. Up to
24 host groups can run in parallel. Read one page per group at a time.

A successful calendar read can be supplemented by its site's advertised
news feed. Rotate eligible links from complete published calendar responses,
feeds and declared sitemap details through the same reserve. A removed
calendar can still be replaced only by a calendar index from a sitemap.
These links are leads only. Publication requires a fresh official read.
On mixed pages a separate visible article needs its own explicit date and
matching street address. Overlap with structured titles or dates, uncertain
status or competing announcements holds the extra entry.

The national discovery reader can look 90 days ahead, including today.
Existing expiry limits, cancellations and access checks still apply. It
can resolve a unique local calendar venue reference and fill in a missing
city or state from the exact approved street and ZIP. Conflicts stay out.
Only current approved sources with a successful scan may revisit previously
productive same-organizer calendar links. Cache these links for under seven
days, revisit at most one per source and 64 total, and verify facts anew.

Look for same-site calendar embeds, event navigation labels, accessible
image captions and single-page text PDF flyers linked directly by the
approved source. Recheck the current parent for withdrawal or cancellation. The PDF reader is optional,
pinned by hash, and runs locally with two concurrent readers at most. It
accepts a single title, complete date and labeled postal address. Unreadable documents grant no verification.
Count fresh contributing mosques separately from retained dates and Friday
times. Report read failures by category without paths or response text.

### Counting national coverage

Keep the approved organizer count, observed sites, pages yielding candidates,
and published listings separate. A readable homepage may yield no dated program.
The collector preserves the approved calendar and its first readable linked
page, then considers sibling announcements even when the seed is itself the
calendar. Additional details rotate within the existing request limits. A www
alias must still pass organizer, tenant, HTTPS, network and robots checks.

The publisher verifies explicit calendar occurrences independently. A shared
feed can carry several different programs on the same day. A conflicting
status for the same program or a calendar-wide cancellation still blocks it.
A missing venue point prevents radius matching but does not discard a verified
state listing.

In the main feed, the original coverage fields and discovery.published refer
to the compatibility projection. coverage.nationwide counts the combined
catalog before splitting, including each dated listing once. Its program and
mosque counts are separate. discovery.accepted counts verified observations
before deduplication. discovery.page_outcomes distinguishes lead pages with
candidates, pages without any, rejected pages and unavailable pages. Discovery
diagnostics remain in data and monitoring, outside visitor cards.

The existing directory stage checks the [Chicago council](https://www.ciogc.org/members-2/)
and [New York network](https://www.shuranewyork.org/member-network/) under their
robots policies. Chicago links require an unambiguous state/name match. New York
address records can support matching a corporate suffix variant in an independent
index. An association record alone never qualifies an organizer.

The optional [Overture Places](https://docs.overturemaps.org/guides/places/)
reader uses the public STAC release and geographically partitioned data. It
rotates through at most 36 row groups per day, matching missing public profiles
locally. The child process has no account tokens, a 128 MB transfer ceiling
and a 120 second timeout. Range requests use only fixed public data hosts. The
dependency is installed from pinned optional wheels in runner temporary storage.
If the reader is unavailable, the regular checks continue. No device coordinates
or private records are used. Source metadata and license notices are in the
[Overture Places guide](https://docs.overturemaps.org/guides/places/) and
[release catalog](https://stac.overturemaps.org/catalog.json). The Places data
is offered under CDLA Permissive 2.0 and Apache 2.0. No raw extract is published.

Venue enrichment uses a hash-checked directory snapshot at most 48 hours old.
An official event venue must match a unique public street and town. Off-site
matches also require corroboration from the US Census Geocoder. Census
interpolations never supply a final point. Missing or conflicting evidence
leaves the listing outside radius results. Distance uses the event venue.
The browser never calls the geocoder. Coverage is limited to readable sources.

## Additional website matching and national capacity

Unresolved profiles participate in the same daily lookup. The three open datasets
share the published QLever endpoint and one robots check. The job skips denied
paths and spaces queries. It never sends a venue, search string or user location.
Directory leads may also use the English OpenStreetMap name, a council's labeled
website link or a normalized postal abbreviation. Conflicts still block a lead.
Rotating open-map groups use a stride coprime to the group count, so a short run
cannot permanently favor the same first group.

Already reviewed website identities can use limited spelling and declared
acronym variants in ordinary text alongside the full postal address. A current
approved directory host can additionally identify itself by an exact document
title containing its declared, host-matching acronym and the reviewed city and
state, with a matching ZIP if shown. This does not set a location or approve a
new identity. Check actual venue evidence separately. Event evidence,
eligibility grants, expiry, cancellations and the local feed stay separate.
The 2,001-site test exercises daily seed selection and three synthetic leads per
site. Another test checks state output and preservation on overflow. These are
capacity checks. Actual successful reads, approvals and dated events are distinct.

Normalize both approved seed and page keys for comparison, including ordinary
trailing slashes. Reject failed raw and canonical seed identifiers. For mixed
calendars, an independently unreadable occurrence on an approved, scanned
site can be deferred only by source, page, date, title and detail URL. Count
these separately. Never let it grant a skip to other entries on the calendar
or mark the whole calendar deferred. Do not advance verification or expiry.


### Public web and educational programs

One fixed US events news query to the GDELT DOC service supplies up to 16
official detail links. Only unique current source hosts qualify. No user,
location, search history or private organizer inputs enter the query.
AlMaghrib chapter links are restricted to the reviewed US list and the
current chapter index. Match the dated menu entry and the same chapter's
visible title, day, course link, program type and US postal venue. Leave
unconfirmed times unspecified. Optional reads never add successful required
roles. Search results and third-party ticket sites cannot grant authority.

Use only public post captions actually reproduced in organizer HTML. Do
not request Facebook or Instagram pages, execute embeds or use logins.
An optional local GNU Ocrad process reads small, directly advertised PNG
flyers. No neural model, external upload or retained images. Use only the
three-line card format and recheck the parent link, status and approved
venue. Other images still require accessible text. The disposable runner
extracts the pinned Ubuntu package without installing a service.

### Rechecking rotated events

When rotation omits an unexpired listing, use the same approved site's current
scan before revisiting its original link. Give each host up to four slots in
expiry order. Spare slots may cover up to four additional pages per host.
Keep the shared 32-page ceiling, deferrals, cancellations and expiry unchanged.

ISNA's public script tag and literal directory may use different quote styles.
Require one same-origin build asset. Never execute it. Only literal details
cards supply events. The known registration-only format stays outside this
adapter. Allow one bounded late pass for transient reads under the existing
access policy. Failed checks retain their original dates. Diagnostics are
limited to fixed error categories.

### Directory availability

Prayers Connect supplies the primary inventory. If the optional East Coast Muslim
policy or index cannot be read, leave that provider alone for this pass. Continue
with primary profiles and approved independent website lookups. Omit secondary
place and social evidence. Report 1/2 directory inputs and preserve the separate
profile counts. No intake establishes an approval.

An authorized manual workflow dispatch with primary_directory_only set to true
skips the optional provider entirely and collects primary profiles. It leaves
event discovery, publication, scheduled proof and timers alone. The output is
manual. Check its digest, coverage and downstream review separately.
