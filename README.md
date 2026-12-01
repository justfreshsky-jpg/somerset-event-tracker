# Islamic Event Tracker

A free, anonymous event finder for Central Jersey residents. The default view shows
reviewed Central Jersey mosque and community events without city, device-location,
or radius controls. Other tabs cover ISNA/ICNA regional and national gatherings, their online programs, and Central Jersey Jummah.

Local venue towns are explicitly listed in `site/filters.js`; this is selected
coverage, not a complete county or mosque directory. National and online programs
can be elsewhere. Unrelated distant local programs are excluded. No account,
location permission, analytics, paid API or build framework is required.

## Checks and local preview

```sh
python3 -m unittest discover -s tests -v
node --test tests/filters.cjs tests/languages.cjs
node --check site/app.js
node --check site/filters.js
python3 -m http.server --bind 127.0.0.1 --directory site 8769
```

The Python tests use fixture facts and mocked source reads. They do not refresh
the catalog or contact organizers. Open `http://127.0.0.1:8769` for a local preview.
After deliberately verifying the source set, `python3 refresh.py` reads the public
sources and prepares `site/events.json`. A manual build is not evidence that the
scheduled workflow ran.

## Refresh and deployment

Daily discovery at 8 a.m. Eastern runs in FreshSky Google Workspace Studio,
independently of the owner's computer. A November 29 cloud test completed and
wrote its published intake row without an approval prompt; the flow is enabled.
Its first scheduled run is due November 30 and is not yet verified. Public-only
research goes to a separate
Google Sheet; the publisher independently checks organizer identity and quoted
date, title, venue and time evidence before importing an event. See
[DISCOVERY.md](DISCOVERY.md). Each discovery event
keeps its actual verification date and expires after seven days without a
successful recheck; a build never makes old research look fresh.

The November 29 production check received HTTP 403 from ICEB and MCNJ, although
their public pages were readable during direct verification. Those readers keep
their normal daily attempts and honest unavailable-source notices. Independently
checked ICEB occurrences can enter through the existing reviewed manifest with
their actual verification timestamp and seven-day expiry. This does not establish
reliable unattended access to those sites; no proxy, paid scraper or access-control
bypass is used.

Discovery now uses reviewed organizer identities and matching structured event
facts where available. Unresolved public candidates have bounded automatic retries;
temporary outages retain previously verified events with their original expiry.
The catalog reports distinct programs, dated occurrences, pending reviews and
unavailable sources separately. This improves verification and makes gaps visible;
it does not make login-only or image-only social posts reliably readable.

`.github/workflows/pages.yml` has one daily schedule, **14:17 UTC** (9:17 a.m.
Eastern Standard Time; 10:17 a.m. Eastern Daylight Time), after Workspace research
and before the private planner's existing evening refresh. GitHub may start scheduled
runs later than their target minute. Pull requests run tests only. Main-branch
pushes, the existing manual trigger, and the nightly schedule run tests, refresh
the catalog, and publish the `site/` directory to GitHub Pages.

Publish source changes through a branch and pull request. Review the diff and
passing checks before merging. Source publication and a successful public Pages
deployment are separate milestones. Verify the workflow's event type, run result,
live catalog timestamp, organizer facts, and signed-out desktop/mobile behavior
after deployment. Do not add another scheduler to prove the existing one works.

## Source contract and outages

`public_sources.py` declares the reviewed organizers and dispatches adapters;
`nbic_source.py` handles the NBIC homepage. Each successful adapter returns the
complete current snapshot for its source. An empty, recognized schedule is a
successful result, including when every event was cancelled. Unrecognized markup,
blocked requests, or network failures raise an error.

`refresh.py` validates and whitelists public event fields, removes cancelled and
postponed entries, deduplicates identical facts, and replaces a source's previous
snapshot after success. Updated dates replace the old snapshot after a verified
reschedule. Ambiguous reschedule text is suppressed rather than guessed.

Before refreshing, the builder reads the existing live public catalog and its
local fallback. When an individual organizer is unavailable, it retains that
source's newest verified snapshot with its **original** `last_success` timestamp,
records the failed attempt, and still updates other sources. The website warns
about an unavailable check or a verification older than 36 hours. A failed build
or deployment leaves the previous website in place; its age warning still works.
If the live catalog cannot be read or validated and any organizer check also
fails, the build stops before writing or deploying. This prevents an older
committed fallback from replacing newer published facts. A complete successful
refresh can still publish when the previous live catalog is unavailable.

Friday schedules require an explicit validity date and disappear after that date
or after seven days without a successful source check. Dates without a year in
NBIC's reviewed Fall Schedule belong only to 2026. The adapter never rolls those
dates forward to a new season. Unclear times are labeled for organizer confirmation.

## Adding and correcting sources

Use an organizer's official public source; verify its identity, dates, timezone,
venue, event scope, robots rules, and applicable reuse restrictions before adding
an adapter. Publish short event facts and source links, not copied descriptions,
flyers, photographs, or attendee information. Preserve source disagreements as
uncertainty or omit the disputed entry until resolved.

Adapters expose `fetch_events(source_id, now)` and return public records with
`title`, `start`, `end`, `time`, `tz`, `kind`, `state`, `city`, `venue`, `coords`, and
`url`. Optional fields are a stable `id`, `status`, `note`, and `validUntil`.
Kinds are `local`, `regional`, `national`, `online`, and `jummah`. The builder owns
verification timestamps and source IDs. Keep online events separate from physical
venue distance filters. Add a focused fixture test for each source format.

Visitors can use the correction email link on the site. Verify a reported change
against the organizer before changing the adapter or data. Do not automatically
send messages, import unreviewed research samples, or add a payment service.

Only the static `site/` directory is deployed. Keep credentials, account records,
permission correspondence, personal information, and local machine files outside
this public repository. The intended new operating cost is $0; changing providers
or introducing a paid service requires a separate review of cost and approval.

## Community posts and event platforms

`listing_sources.py` adds reviewed MCNJ and Al Falah public UmmahX posts,
ICMC organizer listings on Eventbrite, and a UECNJ online information session.
Each nightly run rereads these public pages; the URLs are a curated source set,
not a claim of exhaustive social-media discovery. Only short event facts and
links are stored. No social account, attendee data, flyer or description is imported.
MCNJ uses explicitly listed dates through December 27, 2026 and prayer-relative
timing. Unmapped venues are classified by their reviewed town, never guessed distance.
The UECNJ session uses its explicit Zoom venue instead of its generic offline
schema label. New reviewed URLs can also enter through the daily discovery manifest.

Ummah's public New Jersey discovery page is reread nightly to find new listed
programs. Online imports are limited to reviewed US hosts; physical listings
must have a US Mid-Atlantic venue. Session times remain explicitly unconfirmed
when the platform represents a series or ambiguous time window. Ummah and UmmahX
are distinct services. Zabihah is linked as a mosque-discovery resource, not an
event feed or proof of an organizer affiliation. Organizer websites and their
public social links remain the final source for registration and changes.

## Expanded community calendars

The nightly source set also reads MCGP's public upcoming-event list.
MCGP dates come from actual published calendar occurrences;
promotional date tags and all-day placeholders are not treated as event times.
Prayer-relative starts retain the organizer's wording, and duplicate cards for
the same Hikam session are combined. MCGP's official event sitemap now supplies
public detail pages beyond its short first list. Up to 300 exact event links are
checked with four workers; only actual published occurrences within 90 days are
included. Removed pages are dropped and temporary failures retain the dated snapshot.

ICEB's own pagination now supplies its dated youth, reading, family and educational
programs beyond the first six cards. The reader follows only linked official pages,
with a 20-page limit, four workers and a 60-day horizon. NBIC's reviewed community
sections add explicitly listed convert meetups and young-professional gatherings;
yearless dates remain confined to the reviewed Fall 2026 schedule.

MCNJ's official event directory is checked daily for newly published festival,
bazaar, family and community programs. It requires a full published date, clock
time and reviewed venue, then checks the exact event page for title and cancellation
notices. Old festivals are not rolled into another year. The directory had no
current upcoming cards at the November 29 review. These improvements use the same
daily publisher and do not change the geographic categories or interface grouping.

ICMC's organizer page is checked for newly published Eventbrite listings each
night, with reviewed later dates also included. A source's short first page no
longer means keeping only the original three event URLs. All additions still
require explicit dates, scheduled status, the expected organizer and a venue.
Counts represent dated listings, including individual occurrences of recurring
programs. These are selected verified sources, not exhaustive internet coverage.

Darul Islah's official calendar supplies dated occurrences over the next 60 days,
with bounded pagination. Missing event venues and contradictory clock times are
identified on the cards. Al-Wali's organizer-published UmmahX posts add tutoring,
breakfast and Chai Chat, using only explicit dates within the reviewed season.
The public MCMC/MCNJ UmmahX pages refresh four reviewed recurring programs; they
do not automatically approve every new program or platform-generated recurrence.
Freehaven's December anniversary has one card with a separate childcare note.
The MCMC book talk is checked against its exact public registration announcement;
the tracker never submits that form. No social login or paid API is used.

MAS's official convention site now supplies its current linked RegFox convention
registration, and MSA National's public event directory supplies current program
pages. These are separate reviewed non-mosque organizers. The MSA conference at
MASCON is a parallel program within the same gathering, not another convention.
Venue-local timezones are retained; conflicting or multi-day session clocks remain
unconfirmed. These readers run with the existing daily publisher and do not submit
registrations. ISNA's script-only page and the MAS retreat's insufficient structured
facts remain coverage gaps.

## Languages

The language selector offers English, Turkish, Arabic and Urdu. Arabic and Urdu
use right-to-left layouts and Gregorian event dates. The choice is saved locally.
Titles and short organizer notes are automatically translated during the existing
daily public build with the MIT-licensed `facebook/m2m100_418M` model, pinned to
an exact revision. Inference runs locally on the standard public GitHub Actions
runner, which is free; no paid API, inference subscription, or visitor translation
request is used. Only public catalog text is processed. Venue names, source URLs,
dates and organizer identities remain unchanged. Every translated card labels the
machine translation and offers original text; original links remain authoritative.

The current catalog has a source-text-specific translation dictionary to correct
religious terminology, names and weekday errors found in model samples. New text
uses sentence-level inference with number, weekday and acronym checks. These
checks reduce errors but cannot guarantee translation quality.
Only exact text matches reuse a small translation cache. Changed text is translated
again, and new events are included automatically. Missing/failed translations
show the original with an explicit notice and retry on the next build. The build
has a bounded translation budget and never truncates long source notes silently.
Translation is an aid, not verification of event facts or a human-reviewed rendition.
The event catalog integrity receipt covers the translated fields too. Models are
not stored in Actions cache or deployed; only the small current-text result cache
is retained. The publisher remains on its existing 14:17 UTC schedule.

Mosque eligibility remains enforced by the publisher using the reviewed affiliation
registry. Affiliation classifications, evidence badges and review counts are not
shown in the public interface or exported event JSON. The publisher also strips
legacy affiliation fields from retained snapshots. Organizer event links remain
visible. The reviewed registry is backend source configuration; it is not a secret
store and the repository is public.

## Browsing

Search event titles, organizers, venues and towns within the selected category.
Optional next-7/30-day filters use each event’s local date and include ongoing
programs. Cards load in groups of 12 with Show more; the result count includes
all matches. Expand Before you go for organizer notes. All browsing runs locally
in the visitor’s browser without accounts, analytics or a search service.

Program browsing keeps geographic scopes intact and groups matching organizer/title/venue programs under their next date. Each additional occurrence retains its own source link and verification date. Optional organizer and overlapping event-type filters run locally; type suggestions use title keywords, with unmatched items under Other programs. No exact-time filter or new scheduler is introduced.

## Deployment health receipt

The existing publication workflow writes `health.json` with hashes of the exact
public files and current source-check coverage. Its final `receipt` job writes
only minimal public status to `public.json` on the separate `health-status` branch.
The signed-out raw GitHub URL supplies the expected receipt digest independently
of Pages, so a cloud checker needs no GitHub token or Actions API access. The
checker compares that digest with the served receipt and its exact public files.

The status keeps the latest successful deployment and seven UTC dates of original
scheduled outcomes. Native GitHub run identity/time, job results, receipt hash and
coverage establish the evidence; event content, account names and credentials are
never included. A scheduled run's first attempt is retained even if a later manual
rerun succeeds. Push/manual results can update the latest deployment but cannot
prove that the daily schedule worked. A failed/skipped verification or publication
records its outcome while retaining the last successful deployment.

Only the final receipt job has repository-content write permission. It uses the
workflow's existing short-lived GitHub token inside Actions; no credentials leave
GitHub. The status branch contains only `public.json` and cannot trigger the
main-branch publisher. Pull requests still run tests only, and the publication
steps and 14:17 UTC schedule are unchanged. If a workflow never starts, remains
stuck, or is cancelled before its receipt job runs, missing completion evidence
detects the overdue update but cannot distinguish those causes. No publisher is
rerun to test monitoring. Discovery and private planner receipts remain separate.

Publisher exclusions are enforced before source fetching and at event publication,
including discovery candidates and retained snapshots. CAIR and its chapters are
outside the publisher’s editorial scope; this is not a legal designation.

## Central Jersey tabs and shared catalog

Central Jersey events, national gatherings, online programs and Central Jersey
Jummah have separate accessible tabs. Regional trips are excluded from the served
catalog. Search, dates and organizer controls remain secondary refinements.
The private planner consumes the same public catalog in one direction only.

Six additional reviewed organizer sites are checked daily: ISCJ, Da’awatul Islamia
of Somerset, Islamic Circle of Mercer County, Islamic Society of Monmouth County,
Islamic Center of Old Bridge and Islamic Center of Ewing. Exact Friday blocks and
explicit structured event dates are parsed; Ewing’s published weekly activities
are labeled as schedule projections. Up to six linked event/program detail pages
per added site are checked. Missing or changed Friday markup fails visibly.
Image-only posters, inaccessible social posts and unclear directory identities
remain gaps. This is expanding coverage, not a census of every mosque.

The next Central Jersey expansion adds MCSC (Hillsborough), ISBR (Basking Ridge),
Tawheed Dawah Center (Edison), Masjidullah (Plainfield), and ICHC (Flemington) to
the existing daily publisher. The directory also includes six already-monitored
communities that were missing from its website list; their readers are not duplicated.
ISBR's official prayer page supplies labeled Friday adhan/khutbah/iqamah times.
ICHC's explicitly dated 2026 weekly schedule supplies bounded, labeled projections
only within that year. Current organizer addresses take precedence over old directory
addresses. Suspended classes, missing years and conflicting Friday clocks are not
converted into events. Official activity/event pages are reread daily where configured;
image-only and login-only social announcements remain coverage gaps. This is a
reviewed expansion, not a complete census of every Central Jersey mosque.

## Current scope (November 30, 2026)

Local events and Friday schedules are limited to reviewed Central Jersey mosques.
Non-mosque programs are limited to ISNA and ICNA, including their jointly hosted
conventions. ILTDP, standalone MAS/MSA programs and MYNA are outside this scope.
The scope is enforced after cached-event recovery as well as for new discoveries.
ISNA's public website bundle contains its literal upcoming-event list; the reader
follows the current linked asset daily without executing JavaScript. Contradictory
venue labels are omitted. Mobile tabs stay visible in a two-column grid without sliding; organizer choices
follow the selected tab, and mosque-directory names/towns are searchable.

## Automatic recovery (November 30)

The single existing workflow schedule now offers hourly attempts at minute17
from14:17 through22:17UTC. The14:17 target and15:47 health deadline remain;
late recovery is recorded honestly. This replaces the single daily cron entry,
not a second scheduler. GitHub may delay or drop scheduled events, so this
improves recovery but cannot guarantee service during a provider outage.

Each attempt first checks today's original automatic run proof, complete required
source coverage, and the exact served receipt and asset hashes. After a healthy
automatic update, later attempts skip tests, translation and publication. Missing,
failed, partial or stale results allow another bounded attempt. A later original
scheduled run can repair the day's failed receipt; manual reruns and push builds
never become automatic proof. The existing workflow concurrency serializes all
publishers, and skipped recovery probes do not overwrite receipts.

All work remains on free standard GitHub-hosted runners for this public source
repository. No private planner data, new credential, cloud account, paid runner,
Mac task or extra Google trigger is added. Existing monitoring remains independent.

## Mosque website and public-social coverage (November 30)

Every existing roster entry now has a daily page-access receipt in
`events.json` → `mosque_source_coverage`, including its reviewed official pages
and linked public social accounts. This uses the existing cloud publisher, not a
new timer. Readable HTML is explicitly **not** proof of complete event coverage:
social login/JavaScript shells, robots restrictions, transport failures, missing
official sites, image-only announcements and conflicting/undated schedules remain
gaps. Discovered public program/social links are recorded for source review;
unreviewed links never become verified event facts automatically.

The event readers additionally check reviewed ISCJ Sanad, Al Falah, Iqra Academy
and Monroe schedules each day. Regular occurrences are labelled projections,
limited to 35 days, and capped by any published term end. Changed expected facts
fail the source rather than silently extending an old schedule. Conflicting
Sanad Shafi'i 1 times, expired/yearless LiT courses, old Carteret announcements,
conflicting Carteret weekly times, and suspended Masjidullah classes are omitted.
Private NUI consumes only approved public catalog fields through its existing
nightly import and separate family publication; no private data flows back.

## Browsing and source transparency

Simple mobile tabs remain visible. Today, town and title-based audience filters
help narrow results; audience labels are hints, not admission requirements.
Regular schedule projections are distinguished from published dates. Fees,
registration and age eligibility remain organizer-confirmed facts. Correction
links compose an email containing only public event fields and request an official
source; corrections require review. The expandable coverage panel lists observed
access gaps without claiming that readable pages contain every event. Reviewed
RSS/iCalendar endpoints join the existing daily coverage scan; old feed entries
and publication dates never become new event occurrences.

## Scheduled-run registration repair

On November 30, push publications succeeded but no native schedule receipt was
created after November 29. Repository Actions and the workflow were enabled.
The cron expression was rewritten equivalently under the authenticated repository
owner to refresh its schedule association. The single schedule still targets
14:17 UTC with hourly recovery through 22:17 UTC; no timer or credential was added.
This repairs registration, but only a subsequent original `schedule` run with
complete coverage and matching served hashes establishes unattended recovery.

## Overnight update and verified Friday display (December 1)

The existing schedule now starts at **2:00 a.m. America/New_York** daily, with
hourly recovery through 10:00 a.m. and no further publication after a verified
automatic success. The health deadline is 90 minutes after the target. GitHub
may delay starts; the skipped spring-forward 2 a.m. target advances to 3 a.m.
This supersedes the earlier 14:17 UTC schedule above. Workspace discovery remains
at 8 a.m.; the overnight publisher uses the latest available research and rereads
its organizer sources itself. No extra job, service or cost is introduced.

Jummah shows only current, source-linked schedules with verified times. Directory-only
mosques and unavailable schedule placeholders are omitted, matching the private planner.

## Coordinated overnight window (December 1, supersedes earlier times)

Discovery starts at 2:30 a.m. Eastern. Public publication targets 3:30 a.m.,
with a 4:30 a.m. recovery attempt only if required. Private publication follows
around 4:30 a.m.; health review and suspect rechecks target 5–5:30 a.m.
Provider timers are approximate; late delivery is recorded honestly.

## Source monitoring display

Source failure counts, retained-listing warnings and technical coverage gaps are
kept in backend receipts and health monitoring, superseding earlier UI notices.
Visitors still see original verification dates and organizer links. Catalog-load
errors remain visible when the page cannot show events.

## UTC schedule compatibility repair (December 1)

The existing workflow now registers UTC candidates at 07:30, 08:30 and 09:30.
An America/New_York gate permits only 03:30–04:59 Eastern and skips the extra
seasonal candidate before source reads. Existing verified-success suppression and
publisher concurrency remain. This removes timezone-specific schedule registration
as a dependency; it is a compatibility repair, not proof of the cause or recovery.
Only a future native scheduled receipt establishes unattended operation.
