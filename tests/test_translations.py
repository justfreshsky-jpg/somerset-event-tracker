import copy
import unittest
from unittest.mock import patch
import subprocess
from translate_events import translate_catalog, chunks, LANGUAGES


class Translations(unittest.TestCase):
    def test_exact_cache_links_changes_and_failure(self):
        event = {'title': 'Family gathering', 'note': 'Registration required.',
                 'url': 'https://example.org/event', 'start': '2026-12-04'}
        catalog = {'events': [copy.deepcopy(event), copy.deepcopy(event)]}
        calls = []
        def translate(text, lang):
            calls.append((text, lang))
            return {'tr': 'Aile: ', 'ar': 'عائلة: ', 'ur': 'خاندان: '}[lang] + text
        cache = translate_catalog(catalog, {}, translate)
        self.assertEqual(len(calls), 6)
        for result in catalog['events']:
            for field, value in event.items():
                self.assertEqual(result[field], value)
            self.assertEqual(set(result['translations']), set(LANGUAGES))
        calls.clear()
        translate_catalog(catalog, cache, translate)
        self.assertEqual(calls, [])
        catalog['events'][0]['title'] = 'Changed gathering'
        def unavailable(*args):
            raise RuntimeError('offline')
        translate_catalog(catalog, cache, unavailable)
        self.assertNotIn('title', catalog['events'][0]['translations']['tr'])
        self.assertEqual(catalog['events'][0]['title'], 'Changed gathering')
        self.assertEqual(catalog['events'][0]['url'], event['url'])
        self.assertEqual(catalog['translation']['complete']['tr'], 1)

    def test_long_notes_and_budget_keep_original(self):
        text = 'Register with the organizer. ' * 100
        self.assertEqual(' '.join(chunks(text)), text.strip())
        self.assertTrue(all(len(c) <= 400 for c in chunks(text)))
        catalog = {'events': [{'title': text}]}
        translate_catalog(catalog, {}, lambda *args: self.fail('past budget'), deadline=0)
        self.assertEqual(catalog['events'][0]['title'], text)
        self.assertNotIn('translations', catalog['events'][0])

    def test_translation_fact_guards_and_reviewed_precedence(self):
        from translate_events import faithful_facts
        self.assertFalse(faithful_facts('Sunday morning', 'ہفتے کی صبح', 'ur'))
        self.assertTrue(faithful_facts('Sunday morning', 'اتوار کی صبح', 'ur'))
        self.assertFalse(faithful_facts('Ages 5–14', '5–15 yaş', 'tr'))
        self.assertFalse(faithful_facts('Check MCMC', 'تحقق', 'ar'))
        self.assertFalse(faithful_facts('Check the date', 'Check the date before you go', 'ur'))
        catalog = {'events': [{'title': 'Sunday morning'}]}
        reviewed = {'Sunday morning': {'tr': 'Pazar sabahı', 'ar': 'صباح الأحد', 'ur': 'اتوار کی صبح'}}
        translate_catalog(catalog, {}, lambda *args: self.fail('reviewed text'), reviewed=reviewed)
        self.assertEqual(catalog['events'][0]['translations']['ur']['title'], 'اتوار کی صبح')
        self.assertEqual(chunks('First sentence. Second sentence.'), ['First sentence.', 'Second sentence.'])

    def test_cache_validation_cannot_bypass_fact_and_script_guards(self):
        from translate_events import key
        catalog = {'events': [{'title': 'Ages 5–14'}]}
        cache = {key('Ages 5–14', 'tr'): '5–15 yaş',
                 key('Ages 5–14', 'ar'): 'Ages 5–14',
                 key('Ages 5–14', 'ur'): '   '}
        active = translate_catalog(catalog, cache, lambda *args: (_ for _ in ()).throw(ValueError()))
        self.assertEqual(active, {})
        self.assertNotIn('translations', catalog['events'][0])
        self.assertEqual(catalog['events'][0]['title'], 'Ages 5–14')

    def test_model_failure_or_bad_facts_uses_bounded_language_fallback(self):
        from translate_events import translator_chain
        calls = []
        def load(pair):
            calls.append(pair)
            return (lambda text, lang: '5–15 yaş') if pair is None else (lambda text, lang: '5–14 yaş')
        translate = translator_chain(load, float('inf'))
        self.assertEqual(translate('Ages 5–14', 'tr'), '5–14 yaş')
        self.assertEqual(calls, [None, 'tr'])
        self.assertEqual(translate('Ages 5–14', 'tr'), '5–14 yaş')
        self.assertEqual(calls, [None, 'tr'])
        with self.assertRaises(ValueError):
            translator_chain(lambda _: self.fail('past deadline'), 0)('Hello', 'tr')
        failed_loads = []
        def broken(pair):
            failed_loads.append(pair)
            raise RuntimeError('unavailable model')
        translate = translator_chain(broken, float('inf'))
        for _ in range(2):
            with self.assertRaises(ValueError): translate('Hello', 'ur')
        self.assertEqual(failed_loads, [None])  # rejected Urdu backend stays disabled

    def test_cancellation_links_and_reviewed_exceptions(self):
        from translate_events import valid_translation
        self.assertFalse(valid_translation('This event is cancelled.', 'Etkinlik bugün yapılacak.', 'tr'))
        self.assertTrue(valid_translation('This event is cancelled.', 'Bu etkinlik iptal edilmiştir.', 'tr'))
        self.assertFalse(valid_translation('Register.', 'Kayıt: https://invented.example/', 'tr'))
        self.assertFalse(valid_translation('Family gathering', 'Family gathering', 'tr'))
        self.assertFalse(valid_translation('Family gathering', 'اجتماع عائلي', 'tr'))
        self.assertFalse(valid_translation('Ages 5–14', 'Ages ٥–١٤', 'ar'))
        self.assertFalse(valid_translation('Family gathering', 'Family gathering،', 'ur'))
        self.assertTrue(valid_translation('(GYM) Sisters Soccer', '(Spor salonu) Kadınlar için futbol', 'tr', reviewed=True))
        self.assertFalse(valid_translation('Hello', '', 'ar', reviewed=True))

    def test_hung_worker_keeps_publication_available_without_rerun(self):
        import translate_events
        for error in [subprocess.TimeoutExpired('worker', 480), subprocess.CalledProcessError(1, 'worker')]:
            with patch.object(translate_events.subprocess, 'run', side_effect=error) as run, patch.object(translate_events, 'worker') as recover:
                translate_events.main()
                self.assertEqual(run.call_args.kwargs['timeout'], 480)
                recover.assert_called_once_with(offline=True)

    def test_stage_deadlines_leave_time_for_translation_fallback_and_deployment(self):
        import re
        from pathlib import Path
        import translate_events
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/pages.yml').read_text()
        publish = workflow.split('\n  publish:\n', 1)[1].split('\n  receipt:\n', 1)[0]
        job_minutes = int(re.search(r'^    timeout-minutes: (\d+)$', publish, re.M)[1])
        stage_minutes = [int(value) for value in re.findall(r'^        timeout-minutes: (\d+)$', publish, re.M)]
        self.assertEqual(len(stage_minutes), 4)
        self.assertGreaterEqual(job_minutes - sum(stage_minutes), 3)
        translation_step = publish.split('name: Translate public titles and notes', 1)[1].split('      - ', 1)[0]
        step_seconds = int(re.search(r'timeout-minutes: (\d+)', translation_step)[1]) * 60
        self.assertLess(translate_events.TRANSLATION_SECONDS, translate_events.WORKER_SECONDS)
        self.assertGreaterEqual(step_seconds - translate_events.WORKER_SECONDS, 60)
