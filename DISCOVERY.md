# Deterministic event and source discovery

The approved cloud flow starts at 02:00 America/New_York. On spring-forward day its
intended start is 03:00. Native run provenance and the real cloud schedule require
separate deployment verification; a fixture or manual preview is not evidence.
Keep a single active discovery owner and preserve the existing public-only intake.
No private Workspace context or private planner content enters research.

## Intake versions and independent verification

The published CSV columns remain `run_started_at,public_event_batch_json`.
Version 1 batches with `events` and `gaps` remain readable for migration. The new
version 2 shape is:

```json
{"version":2,"events":[],"candidates":[{"source_url":"https://official.example/","url":"https://official.example/events/program"}],"gaps":[]}
```

At most 80 URL candidates and 40 fixed-reason gaps are accepted. The cloud collector
must use approved official seeds and permitted linked indexes/feeds. It cannot
classify a mosque or synthesize dates. The publisher checks same-host public HTTPS,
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
