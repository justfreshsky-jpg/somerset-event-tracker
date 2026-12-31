# UmmahNear Events

A free, anonymous event finder with Central Jersey as the default audience.
Reviewed mosque programs and Friday schedules share a public pipeline with ISNA/ICNA
gatherings and online programs. Coverage is selected and growing, not a census.
The private family planner consumes a compatible public projection in one direction.
No private records, credentials or account context belong in this repository.

The public navigation is Events, ISNA & ICNA, and Jummah. Events includes online
programs with a visible Online label and an attendance-format filter. Online
attendance is independent of area and location permission; normal verification,
expiry and cancellation rules still apply.

## Public address

Visitors use the unified site at https://ummahnear.com/. Prayer, Mosques and Events share language and manual place preferences. The Events UI is at https://ummahnear.com/events/. Its versioned static files live on the existing Firebase host. The nightly GitHub Pages publisher independently updates event data at https://events.ummahnear.com/. Browser visits to the old Events homepage open the unified Events section, retaining query parameters and fragments. The old gatherings.live domains continue to send requests to the Events host. Public JSON URLs and state shards remain readable at their existing paths.

The Firebase assembly uses the reviewed static Prayer bundle and `hosting/build_events.py`; the bundle contains interface files only. The publisher verifies the Events artifact and legacy feed hashes. The existing release workflow also reads the root interface and all files recorded in the public manifest against the configured `UNIFIED_UI_REVISION` SHA-256. Update that value only after independently verifying the new Firebase release. Revert the host version and its digest together on rollback.

## Source checks and publication

Run fixture tests without contacting organizers or changing live data:

```sh
python3 discovery.py --validate
python3 -m unittest discover -s tests -v
node --test tests/*.cjs
node --check site/app.js
node --check site/filters.js
node --check site/i18n.js
git diff --check
```

Use a feature branch and pull request. Review the exact diff and passing checks
before merging. Only `site/` is deployed to the existing GitHub Pages site.
Source publication, deployment and unattended schedule success are separate evidence.

The existing Workspace clock's directory and discovery runs use separate workflow
concurrency groups. Inactive native timer checks have their own group, so they
cannot replace a waiting automatic publication. Publication, source-push releases
and their receipts remain serialized together. The bounded GitHub concurrency
queue retains waiting runs instead of silently replacing the previous pending
run. Signed claims, current-day gates and deadlines still reject stale work;
this does not add retries, triggers or a second schedule owner.
Do not rerun a publisher merely to test monitoring.
If organizer onboarding runs late, the existing clock can request an update using a verified approval transfer from the same overnight cycle. The publisher reads the latest intake and checks its native origin and completion time against the signed request. An unavailable, older or manual transfer holds the update. The ordinary publication slot can collect a missing daily scan. An existing healthy scan is reused. A code release can recheck a completed same-day owner recovery on main when the scheduled scan is missing. Scheduled jobs continue to require their own automatic evidence.


The approved overnight targets are discovery 00:00, public 03:30, one conditional
public recovery 04:05, private import approximately 04:40, destination verification
04:55, health review 05:00 and suspect-only rechecks about 05:30 America/New_York.
Provider timers are approximate. Actual cloud configuration must be verified
separately; source tests alone do not establish unattended cloud execution.

After missing native runs, the December 3 repair changes only the hour spelling
of the six UTC cron entries (for example, `6` to `06`) under the active owner's
linked commit identity. This follows GitHub's documented cron-change repair for
[an enabled schedule that stopped running](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows#scheduled-workflow-stopped-running).
It preserves every time and the existing workflow identity. Both runtime gates
accept only the six approved slots in either spelling. Actor/registration trouble
is a repair hypothesis, not an established root cause; the previous re-enable and
cron edit did not establish recovery. A successful source-push deployment cannot
prove this repair worked. The next native scheduled receipts remain required.

The existing public workflow uses six UTC candidates: two for discovery and four
for publication across both DST seasons. Discovery's native original clock event
owns at most one batch per Eastern date. Its 24-worker event collector admits at
most 8,000 already approved official seeds and 24,000 URL leads. This resource
guard is separate from the 4,000-profile directory-discovery batch. Each seed
normally uses two content reads (2 MB each, 3 MB for exact pages in
`source_policy.organizer_page_limit`, or NBIC's reviewed 8 MB content limit), with
up to three additional official-link fallbacks when necessary. A removed sole calendar link
may also use one same-host sitemap explicitly declared in robots.txt; nested
sitemap crawls and unrelated URLs are not followed. Requests have eight-second
timeouts. Midnight collection has at most one hour and stops before 03:20 Eastern;
recovery collection has three minutes. A subprocess deadline adds 15 seconds for
shutdown, inside the existing 65-minute discovery job limit. Failed
reads remain partial coverage; they never become a healthy empty scan. Coverage
also includes one monthly identity check per approved organizer. After day 30,
only a fresh match during a successful original automatic scan can cover an
overdue identity. This check never renews the underlying approval. Pending
identities stay excluded. Expired and held identities cannot pass or publish.

The collector reuses the approved page and checks its exact destination, title
and reviewed identifying details. Directory identities require the reviewed
name and full address on the exact approved page. ISNA also requires the
existing linked event parser to pass. Only MCMC needs an extra same-origin
homepage read after its connected feed passes, under the same policy and
deadline. A failed identity check leaves that obligation incomplete. The
worker exports aggregate counts only. A manual scan, later publication or
recovery cannot grant or carry forward a monthly match. On the next day an
overdue identity must be checked again until its private review is renewed.
The existing expiry, eligibility, conflict and access rules remain in force.
The publisher expands structured URL candidates with 24 bounded workers. MCMC’s
index role uses its existing official connected event feed; the publisher still
verifies that feed independently. An empty connected feed is a valid empty scan.

Discovery atomically saves `discovery.json` and `discovery-batch.json` on the existing
`health-status` branch. The public receipt writer preserves these files. The automatic publisher
requires today's original automatic proof and exact batch hash; a missing new batch
cannot fall back silently to the retired CSV. During initial cutover, a push may
report missing discovery until the first genuine native midnight run. Turn off Studio's
old discovery schedule at cutover, and switch the existing Workspace checker to
this receipt. If the midnight clock event is missed, the existing conditional 04:05
public recovery first collects only a missing current-day discovery receipt, then
publishes. Existing partial or successful receipts are never replaced. No new
clock event, timer or schedule owner is added. No manual seed or publisher retry establishes unattended success.

An owner-authorized `workflow_dispatch` on `main` may run fresh discovery and
publication immediately. The collector verifies the actual original attempt with
GitHub before reading organizers. It saves `latest_manual` in `discovery.json` and
a separate `discovery-manual-batch.json`; it does not replace scheduled entries or
the automatic batch. Only the same manual workflow run, attempt and source commit
may consume that batch. Pushes and scheduled publishers continue to require the
automatic batch. A later automatic collection preserves the separate manual
record. Public deployment receipts keep `event: workflow_dispatch`, and monitoring
still reports missing automatic evidence until an actual scheduled run succeeds.

ISNA currently serves its public application shell at `/robots.txt`. A reviewed
exception accepts only that exact response at `https://isna.net/robots.txt`, pinned
by SHA-256 after normalizing the seven occurrences of its one hex-only Rocket
Loader nonce. The response has no robots directives. Any other HTML change fails
closed; ordinary robots rules still apply, and HTTP denials or failed reads never
reach the exception. This follows the parseable-rule handling in
[RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html#section-2.3.1.5), also described
for HTML responses in [Google's crawler documentation](https://developers.google.com/crawling/docs/robots-txt/robots-txt-spec#file-format).
It establishes no event facts: every event still needs the official index and
literal dates and venue evidence. Other HTML policies remain unreadable.
Discovery uses the same existing ISNA parser for its index and one linked asset,
within the two-content-read bound, with robots and host checks on both reads. It
executes no JavaScript. A fully parsed index with no current events is a healthy
empty scan; missing or changed literal fields remain a source failure.

When linked event pages are removed or calendar feeds are empty, discovery may
try up to four already linked official calendar/program pages in total, stopping
at the first readable alternative within the same deadline. Normally only the
homepage and one linked page are read. Even if several menu entries are broken,
no more than five content pages are read, plus one declared sitemap when used.
When that sole link is broken, a calendar index from the organizer-declared sitemap
may supply the replacement; old occurrences still fail the normal date checks.
HTML calendar indexes take priority over their export feeds. Denials and policy
failures stay failures; an empty response alone never proves an empty calendar.
If an official page links only calendar exports and explicitly advertises its
Events Calendar API, the collector may read that namespace and its published GET
collection instead (three content reads including the homepage). Complete,
validated zero-event responses count as empty scans. Missing fields, partial
pagination, denials and unreadable policies remain gaps. At most ten feed entries
are examined and the existing three-lead limit remains; event facts still require
the publisher's independent detail-page verification. No guessed endpoints or
additional requests to unlinked services are allowed.
A conservative denial guard supplements Python's first-match robots parser for
blocked paths and wildcard/query restrictions. It can decline an allowed exception
but never broadens access beyond the standard parser.

Discovery now shares the publisher's temporary-transport classification: a timeout,
connection reset or temporary DNS failure may retry the same GET once after one
second, within the existing overall deadline. HTTP errors (including 429), TLS
failures, access policy failures and changed content are never retried. The bounded
content reads, per-read size limits and process deadline stay unchanged on retries.
Failed source scans retain only a finite error code and an opaque source hash in
the existing batch gaps. Raw exceptions and response bodies are never exported.
The December 3 ISNA scan passed a later read-only check; its earlier manual failure
cannot be diagnosed exactly because that older collector discarded its exception.
This recovery change does not turn that failed scan into successful coverage.

The existing discovery runner checks twelve priority roles immediately before
publication. They cover MCMC and ICEB events and Friday times, ICNA national,
MCNJ, ICMC Mercer, ISMC, MCSC, Tawheed Edison, ICHC and ISBR. Five workers share the same
65-second budget. Required calendars precede optional site audits. Audits reuse
the verified calendar result for its required pages, including verified empty
calendars, and do not retry a failed adapter.
This first attempt runs on primary publications and source releases only. It
uses the regular public adapters and serializes requests to the same organizer.
The publisher accepts only bounded public facts from its own workflow output,
for the same main commit, event, run, original attempt and Eastern date. The
first read must be at most five minutes old. Approval is checked again before
using the data. A missing expected transfer holds the early hosts for this run so
an access stop cannot be lost. A complete empty result
can remove an old listing. A changed timetable or denied read stays a failure.
A timeout leaves the role for the publisher on a different runner. Its direct
GET omits the already spent immediate retry. Only the bounded late pass may
recheck an inconclusive robots response. A valid policy must allow the page.
Rate limits, challenges and explicit access denials do not qualify.
ICHC and ISBR calendar reads are spaced a second apart. Only on the first
pass, a 502 on an ISBR calendar page may retry the same path once after five
seconds if the shared deadline allows a full read. No policy retry, alternate
host or repeat calendar scan is allowed for this error. Backoff instructions
and access stops still apply. ICHC's schedule year limits its projections.
Failures keep still-valid listings with the original expiry. The 04:05 pass
can reuse the verified 03:30 results under the existing receipt checks and
does not start another early read. There is no new schedule, job or artifact.

For publication, the due gate permits only the season's 03:30 and 04:05 candidates and rejects starts
outside 03:30–04:34 Eastern. A candidate skips publication only after original
native automatic completion, complete required coverage and matching served bytes.
Push/manual runs deploy but cannot establish unattended operation. Concurrency
serializes publishers. No second publisher or paid runner is introduced.

Publication has a 45-minute job limit. Source collection has a fifteen-minute step
limit; exceeding it fails the run and leaves the live catalog intact, rather than
claiming fresh coverage. Translation dependency installation is limited to two
minutes and may fail without stopping publication. Translation has its own bounded
fallback below, plus a nine-minute step limit. Deployment has a sixteen-minute
step limit and still makes only one creation request. These step limits total 42
minutes, leaving three minutes for setup, cache operations, export and upload.
A publish job started at 04:05 is bounded to 04:50. Its preceding due gate,
discovery recovery and verification can add up to eight minutes before that job;
provider queue delays can add more. Private imports must use their bounded
deferred check when that public revision is still pending. The December 2 push
took 5m03s for publication, including 3m38s source collection and 34s translation;
this single observation is not an unattended reliability guarantee.

Pages deployment uses the upload action's artifact ID and verifies its exact run,
attempt, commit and name through the run-scoped REST artifact list. The existing
12-read budget also covers inconsistent index responses during upload. Only a
complete list with one exact match permits creation. An identity mismatch or
oversized list stops publication. It then makes
one OIDC-authenticated Pages deployment request and polls that deployment for up
to fifteen minutes, including signed-out verification. Automatic request retries are disabled. A missing artifact fails
before creation; an ambiguous creation response or timeout requires reconciliation
before another deployment. This avoids the separate Twirp artifact index lookup
that failed after a successful upload. The implementation follows the official
[upload output](https://github.com/actions/upload-pages-artifact/blob/v3/action.yml)
and [Pages action API](https://github.com/actions/deploy-pages/blob/v4/src/internal/api-client.js).

## Public data contract

`refresh.py` reads approved adapters and independently verifies discovery evidence.
`translate_events.py` translates only public titles and notes during publication.
Reviewed exact-text phrases take precedence, then a validated cache, then pinned
local M2M100. Turkish and Arabic have a lazily loaded Marian fallback when the
primary fails or changes protected facts. Urdu keeps M2M100 and original text:
the tested Marian Urdu and small Qwen candidates produced incorrect wording and
were not enabled. This is model redundancy, not three independent hosted services.
No API key, hosted inference request, visitor query, or private NUI content is used.

Cached and generated outputs must preserve digits, weekdays, acronyms, source URLs
and cancellation indicators, contain the expected script, and differ from untranslated
source text. These checks cannot prove semantic accuracy. Version-controlled reviewed
phrases allow deliberate translations of acronyms and written-out numerals. Cache keys
include exact source text, language and model revisions. Translation has a shared
seven-minute soft budget and an eight-minute process limit; a failed or hung worker falls
back to reviewed/cached/original text so fresh event publication can continue.
Original facts and source links are never replaced by generated facts.

The enabled fallback smoke check used four public phrases per language on a Mac mini
CPU (model loads approximately 8 seconds Turkish / 5 seconds Arabic, inference under
one second per language). It is not a native-speaker quality certification or a GitHub
runner capacity benchmark. The Arabic Friday omission was rejected by the weekday
check. See [model attribution and limits](MODEL-NOTICES.md).
`catalog_export.py` then writes:

- `events.json`: version 2 compatible Central Jersey plus approved ISNA/ICNA projection;
- `catalog-index.json`: version 1 state entries with relative URL, SHA-256 and bounds;
- `catalog/us-XX.json`: version 2 state catalogs, each bounded to 2 MB.

Every event has a real `checked`/`verified_at` timestamp and `expires_at`. Ordinary
events expire no later than seven days after verification, their end date, or a
published validity date. Organizer approval expiry also caps every exported event,
including cached and discovered rows. Discovery provenance accepts a positive
expiry of at most seven days; shorter approval caps survive fallback reads.
Consumers also remove ended events. A blocked request never renews a
verification timestamp. Recognized empty calendars replace old snapshots; access
errors retain only still-valid records. Cancellation and reschedule ambiguity cannot
be overridden by stale JSON-LD. Unknown venue coordinates are null, not guessed.

Clear official cancellations suppress matching copies across direct sources and
discovery, including later outage fallbacks. Discovery requires one exact official
`EventCancelled` object with matching title, dates, time and venue; conflicting
reschedule wording stays pending. An explicit cancellation from an approved direct
adapter is also accepted. The catalog retains at most 1,000 opaque cancellation
keys (official host, event URL, dates and normalized title), verification times and
end-of-event expiries. No event text or links are stored in those markers. The
publisher requires a valid read of the live catalog to preserve that history;
when unavailable it leaves the published catalog intact. Local fixture builds
remain network-free. Cancellation does not make incomplete source coverage healthy.

An organizer's presence is not approval: the public registry contains explicit
approval state and dated expiry, with 90-day maximum review validity. Detailed
review evidence remains outside the public checkout. Existing uncertain cases are
pending. This does not erase historical Git commits or make existing public
history private. Discovery cannot approve its own organizer.

## Coverage and monitoring

Readable pages are not proof that events were parsed. `health.json` hashes exact
public assets, catalog index and state shards. Only baseline assets and bounded,
allowlisted supplemental paths are accepted. Minimal native workflow receipts go
to the existing `health-status` branch; no event text or private identifiers appear.

Coverage counts independent required role groups. Only explicitly configured
interchangeable sources may share a `coverage_group` and `role`; distinct event
calendars and Friday schedules remain separate requirements. Most current adapters
still have one required source. Do not label an unrelated working page a fallback.
Each publication checks an organizer's pages sequentially while different hosts can run in parallel.
The mosque adapter can reuse an exact official page fetched successfully by the page audit
in that publication. A failed read supplies no content, so the adapter reads the official
page independently under the same access rules. Only the full adapter can verify events
or confirm an empty schedule. Page bodies are held in memory for that build only.
Social accounts and posts are outside the website-only collection scope. Known pending
or explicitly held unapproved organizers are not fetched or counted as required.
Unexpected unmapped source IDs remain failed obligations. Expired or malformed
previously approved identities stay required failures and cannot publish. This
scope correction is not evidence that a blocked source recovered. ISNA/ICNA use
the same dated approval and exact 90-day limit as mosque identities; migration
preserves their existing November 30 review date without renewing it.

## Access, scope and cost

Use official calendar feeds, structured events, organizer pages and authorized
public announcements. Honor robots and reuse restrictions; no login bypass,
proxy scraper, private social access or unsupported bulk directory copy. All source
readers share a bounded robots-policy parser: HTML, challenge prose, malformed
policies, authentication denials and server failures remain access gaps. Only
404/410 missing policies use an empty rule set. Collector redirects recheck the
destination policy; direct publishers reject unchecked redirects. Store
short public facts and links, not flyers, photographs or attendee information.
Non-mosque publishers remain limited to ISNA/ICNA. Existing editorial exclusions
apply to new rows and retained snapshots alike; they are not legal designations.

## Private organizer review attestations

The existing owner-controlled, publicly readable intake now has a separate
`organizer-approval-snapshot` contract. Its private producer supplies a full
snapshot of the 25 already approved IDs through the existing prepend-row action.
Only the existing registered Apps Script daily checker trigger can produce a new
`APPS_SCRIPT_REGISTERED_TRIGGER` attestation after private trigger/handler and
health-receipt validation. Studio only transports the saved native snapshot,
preserving its timestamps for at most 48 hours. Studio's `AUTOMATED` flag is rejected:
its test control also reports that value. This remains an owner-produced attestation,
not independent Google execution proof; no private trigger identifier is exported.
Event batches, unknown IDs, changed hosts and pending organizers cannot grant
approval. Public state contains only IDs, state, dates and opaque evidence hashes;
detailed reasoning stays private.

The existing write-capable discovery job synchronizes this metadata before each
due publication, after the private 03:05 Eastern transport opportunity. The existing
05:00 daily checker reviews one organizer for the following transport cycle. The
native midnight source collector only loads saved policy and retains its original date
guards. The metadata step never rewrites an automatic discovery receipt. No cron,
permission or account is added. Source-push deployment remains separate from
unattended evidence.

`organizer-approvals.json` and its SHA-256 marker live on the existing
`health-status` branch. Both are read at one pinned branch revision and replaced
atomically while preserving other stage files. A conflict hold remains sticky;
unavailable evidence or intake transport never renews dates or clears holds.
Transport failures retain the last verified policy and record `unavailable`.
Monthly age and 90-day expiry checks remain required. Missing or corrupt durable
state/marker blocks publication rather than reverting to an older approval.

Before enabling this source, prepare reviewed **configuration only** outside Git:

```sh
python3 organizer_approvals.py --seed /path/outside/checkout/approval-seed
```

Review the exact 25 known IDs, all unavailable/null records, absent observation
timestamps and marker hash. Initialize only those two files in one compare-and-swap
commit to the existing status branch, preserving its complete current tree. Refuse
initialization if either file exists. This is not an automatic receipt or a policy
renewal. The private flow remains a separate reviewed activation; until its first
real snapshot, a recognized legacy event row preserves the initial configuration.

Every exported event carries its approved `organizer_id`. The minimal
`organizer_holds` list contains only organizer IDs, configured source IDs and
reviewed official hosts for held or expired previously approved identities. It
lets the private importer clear held cached facts without interpreting an ordinary
source outage as a policy change. Previously approved identities remain required
source obligations after a hold or expiry.

Target additional cost is $0. Keep standard free public Actions/Pages and existing
Workspace services; no auto-upgrade, new account or paid API. Pause source expansion
before runtime, storage or provider quotas threaten the existing daily update.
UI language choices are English, Turkish, Arabic and Urdu; original source links
remain authoritative. National coverage must be described as partial until sources
are actually onboarded and observed updating automatically.

## Automatic discovery of additional mosque sources

The separate `directory-discover` job shares the existing overnight clock events
and uses the same native original-run guard. It adds no timer and cannot block
publication from existing sources. It reads Prayers Connect's advertised US
sitemap and East Coast Muslim's explicitly licensed open download daily, then
rotates through at most 4,000 Prayers Connect identity pages with four workers.
Collection has a 90-minute read budget and is killed after 5,415 seconds within
the 95-minute job. Late starts stop by 03:20 Eastern; conditional recovery gets
only three minutes and cannot monopolize publication. The first
live read on December 3 found 3,379 US mosque profile links plus 793 open East
Coast directory records; those overlap and are not a unique mosque census.
Directory links are discovery leads, not approved events or affiliation proof.

Prayers Connect explicitly permits search indexing in its
[robots policy](https://prayersconnect.com/robots.txt). Only directory links and
short identity/address/official-website facts are retained; no descriptions,
religious tags, contacts, photographs, prayer times or personal information are
exported. East Coast Muslim's separately attributed layer is under
[ODbL](https://eastcoastmuslim.com/open-data/), including OpenStreetMap contributors.
The state shards carry attribution and the original directory links. Zabihah's
[API terms](https://www.zabihah.com/developers/terms) prohibit systematic bulk
extraction; this job does not crawl or copy that directory.

`directory-candidates.json`, its SHA-256 marker, `directory-payload.json` and
bounded `directories/us-XX-N.json` shards are committed atomically on the existing
status branch. The payload's exact byte digest is bound to the original native
run receipt. It contains the inventory manifest and the current identity batch.
Native schedules and authorized manual runs remain distinct. Initial reviewed
configuration can contain real reads with empty schedule/manual receipts; it is
never automatic proof. A failed index read preserves prior data and timestamps
and records incomplete coverage. Failed profile reads are omitted from the new
batch. Two successful index roles do not imply every optional profile was readable.

The existing private Workspace reviewer consumes a pinned, hash-verified native
batch, stores affiliation reasoning privately and exports a version-2 minimal
approval snapshot. This consumer accepts only explicit dated grants, never a
directory tag or a candidate's own claim. The 25 existing identities retain
their original contract. New identities use bounded private Workspace storage and execution time;
there is no fixed ten-organizer admission cap. Previously held identities, including legacy
hosts and subdomains, cannot bypass their hold through a new directory identifier.
Omission from a complete new snapshot creates a sticky hold; unavailable transport
cannot renew or clear it. Identity/address/source changes require separate review.

Approved additions join the existing daily official-source collector and strict
JSON-LD event verifier. Explicit official event coordinates, or an exact official
street address matching a privately reviewed venue, enable the 20-mile state
catalog. Unknown coordinates remain excluded from nearby results. The compatible
NUI catalog still contains Central Jersey and ISNA/ICNA; other states appear only
in public state shards. The native private clock reviews candidates in bounded slots before publication,
then transfers its minimal approval snapshot. The publisher scans organizers
approved after the midnight collection in one additional 120-second pass inside
the existing publication job, then independently verifies official event facts.
This avoids an automatic extra-day delay for qualifying new organizers. It does
not replace the original midnight receipt, admit pending identities, or guarantee
that every directory candidate finishes review that night. Incomplete additional
source reads mark publication coverage partial; they cannot become healthy empty scans.


## Workspace clock and nationwide capacity

The fixed ten-organizer ceiling is removed. Minimal approved profiles and event
candidates have explicit byte/runtime safeguards; capacity failures are visible
and cannot silently discard pending events or renew verification timestamps.
The directory inventory is refreshed daily, with up to 4,000 permitted profiles
rotating per pass. All currently approved event sources are included in daily
collection; discovery of every US organizer is not a completeness claim.

The optional FreshSky Workspace clock sends signed `repository_dispatch` claims.
`SCHEDULE_OWNER=workspace` selects that clock and makes legacy GitHub cron events
no-ops. Leave this variable unset until the private native trigger and its
repository-only authorization are ready. `WORKSPACE_CLOCK_SECRET` must match the
private checker secret. Neither credentials nor private review evidence belongs
in this repository. Original provider event names remain visible in receipts;
manual runs and retries never become unattended proof.

Workspace publishes only minimal approved profiles through the existing public
intake, using a complete manifest and ordered, hashed parts. Missing, changed or
mixed parts retain the previous durable policy. Detailed organizer evidence stays
in the restricted Workspace store. Activation requires both consumer and producer
releases, private access checks and test delivery doubles. Two consecutive real
overnight cycles are still required before describing the service as stable.

Directory profile batches now interleave represented states instead of filling a
whole batch from New Jersey and New York. Nearby states take the first turns in
each round, while other states also receive turns within the 4,000-profile,
90-minute budget. The former cursor resets once when the first successful scan
saves the new ordering; later scans resume the rotation. This broadens discovery
opportunities, not organizer approval or guaranteed event coverage. Private
eligibility review and official event verification remain mandatory.

The owner-authorized midnight expansion allows at most 4,000 profile attempts
per pass. At the observed 508 seconds per 500 profiles, 4,000 projects to about
68 minutes; the 90-minute deadline leaves about 22 minutes of margin. This is an
estimate, not unattended proof or a guarantee every site is readable. The current
3,379-entry directory fits in one pass; inventory growth beyond 4,000 still rotates.
Four workers, at least one second between requests per host and provider robots
rules remain unchanged. Both private readers and the public handoff now use an
8 MB ceiling. GitHub files over 1 MB are read through their immutable blob SHA.

Midnight replaces 02:00 on the existing Workspace clock and the two seasonal
native cron candidates (04:00/05:00 UTC); it adds no trigger. Publication stays
03:30, recovery 04:05, private refresh approximately 04:40, verification 04:55 and
health review approximately 05:00/05:30 Eastern. Midnight is unambiguous on both
DST transition dates. The private queue admits work for at most 90 seconds and
resumes saved candidates in the next existing slot; the 210-second review budget,
20 MB restricted Workspace store, eligibility checks and approval expiry remain.
Deploy compatible private readers before the larger producer, and switch the
private clock only after the public midnight verifier is on main. No manual run
proves unattended success. Required daily event checks remain separate from
optional directory reads, and publication never waits for directory onboarding.

An explicit owner-requested organizer review may supply an
`APPS_SCRIPT_OWNER_MANUAL` minimal approval snapshot through the same verified
intake. It is valid eligibility evidence, not an automatic discovery, publication
or health receipt. Manual publication still requires its own original workflow
run and exact collection hash; automatic receipts and schedules stay unchanged.

The event verifier follows at most three same-site HTTPS redirects, including
www and trailing-slash canonicalization, after checking each destination's robots
policy. Cross-site redirects, private targets, loops and unreadable policy remain
blocked. Discovery prefers published calendar exports and event detail links.
New source formats include JSON-LD type arrays, HTML microdata, explicit iCalendar
occurrences and dated heading announcements that explicitly name the verified
mosque as venue. Unsupported recurrence, image-only text, uncertain dates and
unverified venues remain gaps; no AI, paid service or invented event is used.
Original organizer detail and evidence links survive publication and daily refresh.

### Publication delivery and failed-role recovery

Each publication now receives a distinct Pages build version: an unreferenced Git
commit with the exact reviewed source tree and source commit as its parent. Its
message binds the run and attempt. The existing discovery job creates this small
metadata object with its existing repository permission; no source branch moves,
no event records are committed, and the publisher keeps read-only contents access.
This avoids reusing a Pages build identifier when successive clock events share
one source commit. The publisher validates that identity before its single Pages
creation request. Within the fifteen-minute deadline it then checks the
receipt and every manifest hash, signed out, on both public domains. An old served
catalog fails publication rather than becoming a successful delivery receipt.
Neither polling nor a stale destination causes another deployment request.

The existing 04:05 recovery rechecks only failed source roles from the hash-bound
same-day batch. Successful source leads and coverage remain intact; unresolved
identity roles, denied access and unreadable sources stay incomplete. A failed
or unchanged recovery keeps the original receipt and verification time. A batch
with only protected skips or identity gaps starts no recovery collector. Gaps
remain visible to monitoring. Reordering candidates cannot renew a receipt.
A truncated iCalendar feed missing its closing marker may use the existing
second transport attempt. An incomplete export never withdraws a listing.
No timer or quota increases.
The publisher reads discovery and its batch at one immutable health-status commit
through its existing GitHub authorization, avoiding stale or mixed CDN reads.
Organizer readers honor explicit legacy HTML encodings and retry a temporary
network failure once. Certificate failures, robots denials and invalid content do
not qualify, and failed reads never renew event verification.

### National directory feed capacity

The directory receipt records completed profile checks and aggregate exclusions by
provider category. A matched, visible US school, commercial place, jumuah-only
site or non-jami site completes its check and contributes no exported candidate.
Unknown kinds, hidden profiles, mismatched identities and failed reads remain
incomplete. Earlier receipts counted exported candidates as successful checks.

Prayers Connect lists its US mosque profiles separately in the
[`?part=mosques` sitemap](https://prayersconnect.com/sitemaps/United%20States?part=mosques).
The country page can contain only prayer times. An empty profile inventory
preserves the prior batch with its original timestamps and records incomplete
coverage. Only the exact mosque sitemap has a 32 MB
limit, with chunked reads checked against the existing deadline. Individual
profiles and the other directory download retain their 2 MB limits; robots
policies retain 128 KB. Non-mosque URLs are discarded. The 4,000-profile rotation,
12,000-row guard, 8 MB Workspace handoff, pacing and schedules are unchanged.
A larger readable directory does not approve an organizer or establish complete
Sunni coverage; private eligibility and current official event evidence still apply.


## Recovery within the existing daily jobs

The directory job tries a failed policy or index read again after five and
thirty seconds only for temporary connection problems or incomplete transfers
within its original deadline. A short response with outstanding bytes cannot
authorize a page read. A failed or malformed index preserves the prior batch
and timestamps with incomplete coverage. Both current indexes and usable
profile evidence are still required. A manual payload is never relabeled as an
automatic directory receipt.

After the primary event scan, a full collection with time remaining can revisit
up to 24 temporarily unreachable hosts once, one seed per host, within a shared
40-second window. Short recovery jobs do not add this pass. During publication,
up to four independent hosts can share the existing 60-second late check window
(eight hosts total, two roles each). Access denials on robots and HTTP 429 stop
other protected reads on the origin for that publication. A denied detail page
stops further reads of that URL. Calendar detail reads to the same host are
paced sequentially and stop on a rate limit. Unreadable evidence never counts
as a verified empty result.

A rotating feed may omit an existing announcement. The publisher can add up
to 32 previously published evidence URLs (four per host) to today's verification
queue. Only eligible, unexpired entries from the hash-verified public baseline
whose source was successfully scanned and is still approved may supply a URL.
Each page goes through the normal identity, event, cancellation and expiry
checks. Missing or failed reads cannot advance verification timestamps.

## Previous-evening preparation (December 8)

The existing Workspace clock prepares the next morning's directory at 17:00
Eastern. The private reviewer carries that publication cycle across midnight,
checks all due profiles within the unchanged free runtime reserve, and verifies
its minimal approval export. Only then may the clock start the 02:00 event scan
(03:00 on spring-forward day). That scan synchronizes the latest approved
organizers before collecting their event sources. The 03:30 publication and
04:05 conditional recovery retain their existing times; NUI and monitoring keep
their existing schedules and scopes. Unavailable sources remain pending evidence,
not approvals. A missed preparation dependency prevents a new automatic publisher
claim and is reported by existing failure-only monitoring.

Directory receipts use the following publication date for the evening batch;
original run IDs and actual timestamps are unchanged. The same registered
Workspace clock is the sole active owner. Eight dormant GitHub seasonal candidates
cover the four stages; old midnight expressions remain accepted only for receipt
compatibility during cutover. A successful capacity test is not proof of a live
cycle. Rolling quota is not reset or waived during activation, so the first
transition can still defer when earlier work consumed that allowance.

The daily publisher checks approved websites, calendars and announcement pages.
The directory, page audit, retry queue and publication paths exclude social
accounts and posts. Legacy account fixtures remain offline. An observed website
counts once per approved mosque even when several pages are readable. A page
read alone never verifies an event. A missing website cannot be replaced by a
social profile.

## Reading controls and saved-mosque events

The combined header offers a local large-type toggle. The existing bookmark from
Mosques enables My mosque under Choose area. Only a public state file is needed
for a state bookmark. Validate its index, digest and current identity before
showing results. A missing or expired match must not widen to a different
community. Keep national gatherings separate. This weekend uses the venue's
Friday through Sunday dates. The Share action passes the published occurrence
and its original source to the device share sheet, with a copy fallback. It
does not include the user's location or saved preferences.

The optional map reader includes the full campus matching radius and can
recognize exact published names even without a mosque keyword. Shared listing
hosts are leads only. The account rotation visits every possible start for a
stable list, even when only one check fits. Existing access, evidence, expiry
and exclusion rules remain in force. A state directory may include active
approved organizers outside the central list with a unique current directory
match on name and official site. Directory-only streets remain unpublished.


### Calendar detail checks

The MCGP reader checks the live list and sitemap on each publication.
It accepts up to 400 distinct detail links and budgets 300 detail requests
after accounting for current list items and unchanged, verified past events.
Revalidations count toward the same budget. Exhaustion fails the source and
saves only confirmed expiry progress for the next ordinary pass. For a
truncated Wix stylesheet it can revalidate the same public detail once with a
date parameter, within the existing pacing, robots and time limits. It still
requires the original event slug. An incomplete read fails the source check.

A separate bounded Actions cache outside the published site holds only hashed
URL and sitemap-version pairs and check dates for confirmed past events. It
never stores page content or grants freshness to listings. Active, changed,
undated or ambiguous details require fresh reads. Entries expire after seven
days. A missing cache causes a normal complete walk.

### Morning source recovery

The first automatic publication checks all required roles. At the 04:05 Eastern
recovery, the publisher can keep a direct role already verified in the 03:30
publication. The previous release must match both the latest deployment and
today's scheduled record, including its exact hashes, run, attempt, event and
commit. Both runs must be first attempts on the same commit. Only an unchanged,
currently approved role with the complete, unexpired snapshot can qualify. A
verified empty result remains empty. The source keeps its original attempt
and verification dates and records the earlier run under `morning_check`.
Daily coverage can therefore include two automatic runs. A transfer cannot
be chained. Pushes, manual runs, stale data and failed checks never supply
that credit. Discovery always requires the current scan.

Concurrent dates share one in-flight read of the same URL. Challenges, short
HTTP bodies and incomplete calendar exports do not confirm an empty calendar
or a change of identity. Retry only eligible transient gaps within the existing
time budget. Preserve access controls. When the same program link covers
several dates, a decision for one established date does not cancel the rest.
A confirmed cancellation or ambiguous reschedule still takes priority.

### Public program discovery

The existing overnight collector follows public program links from approved
organizers, including campus, school, youth and community calendars. It can
recognize public service days, camps, retreats, bazaars and fundraisers.
Directory prayer sites are leads only. A listing alone grants neither event
eligibility nor a Friday timetable. New signed-off directory records may have
a lifetime of up to 180 days. The reader honors each original expiry, including
shorter existing grants. The fixed registry and seven-day event limit are unchanged.

A dated event on an approved site can link to a supported ticket page when
the organizer matches. The site remains the evidence. The reader also handles
structured offers and public iCalendar display names. It never copies a calendar
contact. For eligible social announcements mirrored on an organizer website,
the website itself must publish the event facts. No social or ticket platform
scraping is enabled. Private calendars and restricted notices are held.

The two email links on Events open a visitor's own email app to suggest public
links for review. They cannot grant organizer access, publish events or read mail.

## Optional phone update notice

Each normal Pages publication refreshes `site/mobile-releases.json` from the public US Apple lookup and the signed-out Google Play US listing. If the numeric Apple lookup fails or has no advance, one US bundle-ID lookup runs under the same identity, price and release-date checks. A hold or pin bypasses both. Phones compare the two version strings locally. No device identifiers, credentials, links, user records or app submissions enter this check. Publication does not need a per-version PR. Run `python3 mobile_releases.py --preview` for a read-only comparison.

Use full US production distribution for automatic announcements. The public Play listing does not disclose rollout percentage. **Before** any staged, restricted or exceptional rollout, set the affected repository variable (`ANDROID_NOTICE_PIN` or `IOS_NOTICE_PIN`) to the last generally available version. Keep it pinned until full US availability is verified. Use a known earlier version for withdrawal, or `hold` to freeze. Clear the variable to resume automatic advancement. A pin cannot announce a newer version. Never use a review, test or beta build as rollout evidence.

Each store must match this product and its free US offer. Unavailable or changed responses retain the previous verified version from the live file or restored cache, with the reviewed file as the initial fallback. A readback after deploy compares the exact bytes. Check the Actions warnings if either listing or readback fails. The next publication checks again. The optional notice is independent of the calendar receipt and uses no separate timer.

### Nationwide program and venue checks

The collector keeps the primary source pass ahead of all optional expansion.
An organizer can advertise a single event sitemap through a same-host sitemap
index. Only a declared event partition at the site root qualifies. Follow at
most one child, with its own access checks, no recursion or redirects.
A successful news feed without event links can coexist with this index.
A refusal or a broken feed stops optional expansion along that path.
Direct public program slugs can use the existing optional slots. Each site
rotates up to four at a time. After three slots per source, at most 384 extra leads fit across the batch.

A public URL alone grants nothing. Both extraction and verification resolve
a shared venue only within its own JSON-LD graph, using a unique Place ID,
a local fragment or the exact evidence URL plus that fragment. Never fetch
a reference. The original organizer, cancellation and expiry checks apply.

Exact single-event ticket metadata and a small set of independently checked
public addresses can resolve missing venue points. Off-site points require
the matching organizer and street, source and identity links, and an
independent fresh Census match using the existing time and lookup allowance.
Conflicting, ambiguous or missing coordinates stay out of distance results.
Directory coverage, successful source reads and published programs remain
separate counts. Roll back by reverting the source commit through review.

### Publication checks for event cards

The shared program reader matches each reviewed organizer page to its
individual program, place, format, date and clock. Each public card names
only its host. On a failed detail read, only that program can reuse its
eligible prior dates, with their original verification and expiry. Changed
or conflicting details are withheld. Other programs can still publish.

Before export, the publisher checks fresh and retained occurrences together
after approval and location resolution. It checks link safety, clock and
zone consistency, freshness, withdrawals, known campus/address/point
conflicts and contradictory attendance evidence. It collapses duplicate
facts and withholds conflicting occurrences. A held conflict marks its
source partial. Check the aggregate reasons in the build log, the source
counts and the served state files. These checks neither infer an address
from a mosque name nor independently verify a source's claims.

Use synthetic tests in tests/test_publication_quality.py for changed
venues, mixed outages and retained occurrences. To revert, restore the
previous reviewed publisher through the normal release workflow. Leave
the previous verification dates and cancellation history in place.
