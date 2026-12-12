import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from refresh import build_catalog, main, normalize, previous_catalogs, failure_details, coverage

NOW = datetime(2026, 11, 29, 7, 17, tzinfo=timezone.utc)
SOURCE = {"id": "example", "name": "Example Center", "url": "https://example.org/",
          "state": "NJ", "tz": "America/New_York", "reuse_basis": "Public event facts"}
EVENT = {"id": "gathering", "title": "Community gathering", "start": "2026-12-04",
         "time": "7:30 PM", "city": "Somerset", "venue": "Example Center",
         "coords": [40.5, -74.5], "kind": "local"}


class CatalogTests(unittest.TestCase):
    def test_publication_needs_current_completed_discovery(self):
        import discovery
        from refresh import require_current_discovery
        today = NOW.isoformat()
        catalog = {'generated_at': today, 'sources': []}
        source = {'id': discovery.SOURCE['id'], 'snapshot_at': today, 'status': 'ok'}
        for rows in ([], [dict(source, status='error')], [dict(source, snapshot_at='yesterday')]):
            with self.assertRaises(RuntimeError):
                require_current_discovery(dict(catalog, sources=rows))
        for status in ('ok', 'partial'):
            require_current_discovery(dict(catalog, sources=[dict(source, status=status)]))

    def test_coverage_separates_occurrences_from_programs_and_new_additions(self):
        item = dict(EVENT, source_id='nbic', organizer='New Brunswick Islamic Center')
        old = {'version': 2, 'generated_at': NOW.isoformat(), 'events': [item]}
        catalog = {'events': [item, dict(item, start='2026-12-11'), dict(item, title='New program')],
                   'sources': [{'id': 'nbic', 'status': 'ok'}, {'id': 'other', 'status': 'error'}],
                   'discovery': {'checked_at': NOW.isoformat(), 'candidates': 2, 'accepted': 0, 'pending': 2}}
        coverage(catalog, [None, old])
        self.assertEqual(catalog['coverage']['dated_listings'], 3)
        self.assertEqual(catalog['coverage']['distinct_programs'], 2)
        self.assertEqual(catalog['coverage']['new_programs_since_previous_build'], 1)
        self.assertEqual(catalog['coverage']['organizers_with_events'], 1)
        self.assertEqual(catalog['coverage']['unavailable_sources'], ['other'])
        self.assertEqual(catalog['discovery']['status'], 'needs_review')

    def test_diagnostics_reveal_only_known_validation_messages_and_endpoint_kind(self):
        self.assertIn('On-site event section changed', failure_details(ValueError('On-site event section changed')))
        self.assertEqual(failure_details(ValueError('untrusted response or private detail')), 'ValueError')
        self.assertEqual(failure_details(HTTPError('https://example.org/robots.txt?secret=hidden',403,'hidden',None,None)), 'HTTPError 403; robots')

    def build(self, rows, old=(), now=NOW):
        return build_catalog([SOURCE], lambda source, when: rows, old, now)

    def test_successful_empty_replaces_previous_snapshot(self):
        old = self.build([EVENT], now=NOW-timedelta(days=1))
        result = self.build([], [old])
        self.assertEqual(result["events"], [])
        self.assertEqual(result["sources"][0]["status"], "ok")
        self.assertEqual(result["sources"][0]["last_success"], NOW.isoformat())

    def test_cancelled_and_postponed_events_are_removed(self):
        result = self.build([dict(EVENT, status="cancelled"), dict(EVENT, status="postponed")])
        self.assertEqual(result["events"], [])
        self.assertEqual(result["sources"][0]["status"], "ok")

    def test_rescheduled_snapshot_replaces_old_date(self):
        old = self.build([EVENT], now=NOW-timedelta(days=1))
        result = self.build([dict(EVENT, start="2026-12-11", status="rescheduled")], [old])
        self.assertEqual([e["start"] for e in result["events"]], ["2026-12-11"])
        self.assertEqual(result["events"][0]["status"], "rescheduled")

    def test_carteret_directory_keeps_official_link_and_reports_unavailable_source(self):
        from public_sources import SOURCES
        from catalog_export import export
        quba = next(s for s in SOURCES if s['id'] == 'quba-carteret')
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            site = Path(tmp)
            output = site / 'events.json'
            stack.enter_context(patch('refresh.OUTPUT', output))
            clock = stack.enter_context(patch('refresh.datetime', wraps=datetime))
            clock.now.return_value = datetime(2026, 12, 10, tzinfo=timezone.utc)
            stack.enter_context(patch('organizer_approvals.install_remote'))
            stack.enter_context(patch('refresh.previous_catalogs', return_value=([], True)))
            # This single-source directory fixture has no automatic discovery batch.
            stack.enter_context(patch.dict('os.environ', GITHUB_EVENT_NAME='pull_request'))
            stack.enter_context(patch('public_sources.SOURCES', [quba]))
            stack.enter_context(patch('public_sources.fetch_events', side_effect=OSError('unavailable')))
            stack.enter_context(patch('mosque_coverage.review', return_value={}))
            main()
            export(site)
            for path in [output, site / 'catalog/us-NJ.json']:
                ids = {m['id'] for m in json.loads(path.read_text())['mosques']}
                self.assertTrue(ids)
                self.assertIn(quba['id'], ids)
                directory = json.loads(path.read_text())['mosques']
                self.assertEqual(next(m['url'] for m in directory if m['id'] == quba['id']), 'https://masjidqubanj.org/')
            sources = json.loads(output.read_text())['sources']
            self.assertEqual([(s['id'], s['status']) for s in sources], [(quba['id'], 'error')])

    def test_source_failure_preserves_dates_and_stable_id(self):
        old = self.build([EVENT], now=NOW-timedelta(days=1))
        def unavailable(*args):
            raise OSError("unavailable")
        result = build_catalog([SOURCE], unavailable, [old], NOW)
        self.assertEqual(result["events"][0], old["events"][0])
        self.assertEqual(result["sources"][0]["last_success"], old["sources"][0]["last_success"])
        self.assertEqual(result["sources"][0]["last_attempt"], NOW.isoformat())
        self.assertEqual(result["sources"][0]["status"], "error")

    def test_http_failure_logs_status_without_response_details(self):
        def unavailable(*args):
            raise HTTPError("https://example.org/?token=not-for-output", 403,
                            "Response detail not for output", None, None)
        output = io.StringIO()
        with redirect_stdout(output):
            build_catalog([SOURCE], unavailable, [], NOW)
        self.assertIn("HTTPError 403", output.getvalue())
        self.assertNotIn("example.org", output.getvalue())
        self.assertNotIn("Response detail", output.getvalue())

    def test_partial_failure_does_not_block_another_source(self):
        second = dict(SOURCE, id="second", name="Second Center")
        old = self.build([EVENT], now=NOW-timedelta(days=1))
        def fetch(source, now):
            if source == "example":
                raise OSError("unavailable")
            return [dict(EVENT, title="Second event")]
        result = build_catalog([SOURCE, second], fetch, [old], NOW)
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual([s["status"] for s in result["sources"]], ["error", "ok"])
        self.assertEqual(result["sources"][1]["last_success"], NOW.isoformat())

    def test_newest_verified_source_snapshot_wins(self):
        oldest = self.build([EVENT], now=NOW-timedelta(days=3))
        newest = self.build([dict(EVENT, title="Updated event")], now=NOW-timedelta(days=1))
        def unavailable(*args):
            raise OSError("unavailable")
        result = build_catalog([SOURCE], unavailable, [newest, oldest], NOW)
        self.assertEqual(result["events"][0]["title"], "Updated event")

    def test_failure_without_previous_success_has_no_freshness_claim(self):
        result = self.build([dict(EVENT, coords=[999, 0])])
        self.assertEqual(result["events"], [])
        self.assertIsNone(result["sources"][0]["last_success"])
        self.assertEqual(result["sources"][0]["status"], "error")

    def test_duplicate_facts_are_collapsed_even_with_different_ids(self):
        self.assertEqual(len(self.build([EVENT, dict(EVENT, id="duplicate")])["events"]), 1)

    def test_distinct_simultaneous_events_are_retained(self):
        result = self.build([EVENT, dict(EVENT, title="Another gathering")])
        self.assertEqual(len(result["events"]), 2)

    def test_output_contains_only_public_schema(self):
        result = self.build([dict(EVENT, internal_note="not for publication", note="Registration required")])
        self.assertNotIn("internal_note", result["events"][0])
        self.assertEqual(result["events"][0]["note"], "Registration required")

    def test_friday_needs_explicit_expiry(self):
        with self.assertRaises(ValueError):
            normalize(dict(EVENT, kind="jummah"), SOURCE, NOW.isoformat())

    def test_online_event_needs_no_physical_venue(self):
        result = self.build([dict(EVENT, kind="online", coords=None, state="")])
        self.assertEqual(result["events"][0]["kind"], "online")

    def test_unsafe_event_link_is_rejected(self):
        result = self.build([dict(EVENT, url="javascript:alert(1)")])
        self.assertEqual(result["events"], [])

    def test_bad_cached_catalog_does_not_prevent_refresh(self):
        result = self.build([EVENT], [None, [], {"version": 2, "sources": [None]},
                                    {"version": 2, "sources": [{"id": "example", "last_success": 42}]}])
        self.assertEqual(len(result["events"]), 1)

    def test_combined_outage_preserves_existing_output(self):
        old = self.build([EVENT], now=NOW-timedelta(days=3))
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "events.json"
            original = json.dumps(self.build([dict(EVENT, title="Newer published event")])).encode()
            output.write_bytes(original)
            with patch("refresh.OUTPUT", output), patch("refresh.previous_catalogs", return_value=([old], False)), \
                    patch("organizer_approvals.install_remote"), \
                    patch("public_sources.SOURCES", [SOURCE]), patch("public_sources.fetch_events", side_effect=OSError("unavailable")):
                with self.assertRaisesRegex(RuntimeError, "preserving the published catalog"):
                    main()
            self.assertEqual(output.read_bytes(), original)
            self.assertFalse(output.with_suffix(".tmp").exists())

    def test_complete_sources_cannot_publish_without_live_cancellation_history(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "events.json"
            with patch("refresh.OUTPUT", output), patch("refresh.previous_catalogs", return_value=([], False)), \
                    patch("organizer_approvals.install_remote"), \
                    patch("public_sources.SOURCES", [dict(SOURCE, id="nbic")]), \
                    patch("public_sources.fetch_events", return_value=[EVENT]) as fetch:
                with self.assertRaisesRegex(RuntimeError, 'Live cancellation history unavailable'):
                    main()
                fetch.assert_not_called()
            self.assertFalse(output.exists())

    def test_live_catalog_requires_usable_schema_not_just_json(self):
        valid = self.build([EVENT])
        bad_event = dict(valid, events=[{"source_id": "example", "title": "Missing date"}])
        bodies = [b"not json", b"{}", b"[]", json.dumps(bad_event).encode(), json.dumps(valid).encode()]
        local = MagicMock()
        local.read_text.return_value = json.dumps(valid)
        for body in bodies:
            with self.subTest(body=body[:40]):
                response = MagicMock()
                response.__enter__.return_value.read.return_value = body
                with patch("refresh.urlopen", return_value=response):
                    catalogs, available = previous_catalogs(path=local)
                expected = body == bodies[-1]
                self.assertEqual(available, expected)
                self.assertEqual(len(catalogs), 2 if expected else 1)


if __name__ == "__main__":
    unittest.main()
