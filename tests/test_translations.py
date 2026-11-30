import copy
import unittest
from translate_events import translate_catalog, chunks, LANGUAGES


class Translations(unittest.TestCase):
    def test_exact_cache_links_changes_and_failure(self):
        event = {'title': 'Family gathering', 'note': 'Register before Friday.',
                 'url': 'https://example.org/event', 'start': '2026-12-04'}
        catalog = {'events': [copy.deepcopy(event), copy.deepcopy(event)]}
        calls = []
        def translate(text, lang):
            calls.append((text, lang))
            return lang + ': ' + text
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
