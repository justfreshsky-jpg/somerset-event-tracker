from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hosting.build_events import build


class SectionNavigationTests(unittest.TestCase):
    def test_unified_pages_share_navigation_before_section_controls(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'mosques').mkdir()
            pages = []
            for directory in (root, root / 'mosques'):
                for locale in ('index', 'tr', 'ar', 'ur'):
                    path = directory / (locale + '.html')
                    link = '<a href="/mosques/ur.html" aria-current="page">مساجد</a>'
                    path.write_text('<html><head></head><body><header><div class="bar">'
                                    '<nav aria-label="مرکزی فہرست">' + link + '</nav>'
                                    '</div></header><main></main></body></html>')
                    pages.append(path)
            build(root)
            for path in pages + [root / 'events' / 'index.html']:
                with self.subTest(path=path.relative_to(root)):
                    html = path.read_text()
                    self.assertEqual(html.count('class="section-links"'), 1)
                    self.assertLess(html.index('class="section-links"'), html.index('<header>'))
                    self.assertIn('href="/events-assets/section-nav.css"', html)
                    if path in pages:
                        self.assertIn(link, html)
            self.assertTrue((root / 'events-assets' / 'section-nav.css').is_file())
