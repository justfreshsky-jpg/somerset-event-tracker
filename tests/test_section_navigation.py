from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hosting.build_events import build


class SectionNavigationTests(unittest.TestCase):
    def test_header_and_section_actions_survive_unified_assembly(self):
        source = """<html><head></head><body><header><nav aria-label="Main">
          <a href="/" aria-current="page">Prayer</a></nav><div>
          <select id="language"></select><button id="reminder-open">Reminders</button>
          <button id="settings-open">Settings</button></div></header>
          <main><button class="location" id="location-open">Location</button>
          <button class="method" id="method-open">Method</button><section id="friday"><h2>Friday</h2></section>
          <section class="card mosque-directory"><h2>Directory</h2></section></main>
          <footer><button id="about-open">Sources</button></footer></body></html>"""
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'mosques').mkdir()
            for section in (root, root / 'mosques'):
                for locale in ('index', 'tr', 'ar', 'ur'):
                    (section / (locale + '.html')).write_text(source)
            build(root)
            for path in root.rglob('*.html'):
                if path.name.startswith('google'):
                    continue
                with self.subTest(page=path.relative_to(root)):
                    html = path.read_text()
                    for token in ('class="site-header"', 'class="site-brand"', 'class="section-links"',
                                  'id="language"', 'class="site-footer"', 'href="mailto:info@ummahnear.com"'):
                        self.assertEqual(html.count(token), 1)
                    self.assertEqual(html.count('mailto:'), 3 if path.parent == root / 'events' else 1)
                    self.assertLess(html.index('class="site-brand"'), html.index('class="section-links"'))
                    self.assertLess(html.index('</header>'), html.index('<main'))
                    if path.parent != root / 'events':
                        for action in ('reminder-open', 'settings-open', 'about-open', 'location-open'):
                            self.assertEqual(html.count(f'id="{action}"'), 1)
                        if path.parent == root / 'mosques':
                            self.assertLess(html.index('class="card mosque-directory"'), html.index('id="friday"'))
            self.assertTrue((root / 'events-assets' / 'section-nav.css').is_file())
