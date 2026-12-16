# Deterministic event and source discovery

The existing Workspace clock dispatches GitHub discovery at 02:00 America/New_York. On
spring-forward day its intended start is 03:00. Native run provenance and the real cloud schedule require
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
Blocked social media and image-only announcements remain gaps; no directory bulk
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

## Confirmation and eligibility

An approved organizer's clear current official announcement is sufficient for an
event. Official calendars, registration platforms and authorized official social
announcements are alternative evidence paths. Mirrors provide availability, not
independent identity confirmation. Unknown or conflicting organizers stay pending.
The public registry is only a dated approval export; detailed review evidence is
kept privately. Approval must be current and explicitly marked approved. Review
identity/source changes when observed, target monthly rechecks and 90-day validity.
No new event row requires a separate owner prompt once its evidence passes policy.

## Source additions and corrections

1. Read repository instructions and reconcile the current default branch and live
   catalog. Preserve other work and existing URLs.
2. Check actual official identity, explicit dates, timezone, venue, status, reuse
   permissions and source-role equivalence. Search snippets alone are insufficient.
3. Add bounded adapters or approved structured candidates. Unreadable social posts,
   image-only schedules and conflicting affiliations remain gaps, not invented facts.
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
run deadline. Only public website leads for known US profiles enter the same
private identity review. Overlapping records do not count as independent votes.

The public publisher also checks official mosque accounts from the reviewed roster,
website links marked rel=me, and sameAs links on matching mosque identities.
Signed-out reads respect robots. The supplemental pass uses four workers, a
90-second admission window and up to 20 distinct post links per account.
Its receipt counts skipped and deferred reads. It accepts an attributable
permalink with explicit event facts, checks the evidence again for publication,
and retains the post link. Blocked, image-only and ambiguous posts cannot renew
an event. The next ordinary scan checks the account again.


The optional country indexes run only with sufficient directory time left.
The US OpenStreetMap query has a 60-second timeout. Compressed and decoded
responses are each capped at 2 MB. Name and street matches still require a
nearby point and competing destinations remain unresolved.

For missing sites the same profile read collects only listed public account
links. The optional signed-out lookup respects access rules and the directory
deadline. A single homepage linked from the account must identify the mosque
and point back to the same account. The batch carries aggregate lookup counts,
the site lead and its original directory reference. Raw account handles are
discarded. A lead cannot approve an organizer, verify a post or renew an event.

When a profile has no website, the collector can also match two independently
maintained directory records. It requires one unambiguous full name, numbered
street, city, state and locations within 120 metres. A known copy of the first
directory or a duplicate of the second cannot corroborate it. The signed-out
account must identify the same organization and location. The intake contains
the second directory reference, an account digest and a match flag. Contradictory
accounts are held. Website evidence takes priority.

Only a current approval for one exact account can make it a required daily
source. Approving that account grants no other profile on the platform. A
blocked read never renews an event. A new post needs its original permalink,
confirmed author and a second read before publication. The local catalog
carries the exact public account on these approvals so consumers can enforce
holds separately for each organizer.

## Daily coverage and supplemental sources

An approved identity contributes its reviewed official source each day. Exact
duplicate URLs share a read. The 8,000-seed guard fails explicitly on overflow.
An attempted site can be unreadable. Keep individual failures in the receipt,
retain existing expiry rules, and rebuild tomorrow's seed list from all current
approvals. After the primary pass, an advertised RSS/Atom feed or a declared
sitemap can supply additional same-organizer URLs within the existing time and
three-primary-candidate limit. Up to two more announcement links per source
share the existing 256-link daily reserve after the primary pass. The publisher
checks each lead before accepting event facts.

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
