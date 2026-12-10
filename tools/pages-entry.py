"""Point legacy human page visits at the unified UI. Feed files stay on Pages."""
from pathlib import Path

site = Path(__file__).resolve().parents[1] / 'site'
home = site / 'index.html'
page = home.read_text().replace('https://events.ummahnear.com/"', 'https://ummahnear.com/events/"')
page = page.replace('<base href="/">', '''<base href="/">
  <script>
    if (location.hostname === 'events.ummahnear.com') {
      const target = new URL('https://ummahnear.com/events/');
      target.search = location.search;
      target.hash = location.hash;
      // Old browsers may have cached the previous permanent redirect back here.
      // A fresh migration query avoids that cached URL while retaining deep links.
      if (!target.searchParams.has('section')) target.searchParams.set('section', 'events');
      location.replace(target.href);
    }
  </script>''')
page = page.replace('class="brand" href="/events/"', 'class="brand" href="https://ummahnear.com/events/"')
home.write_text(page)
(site / 'events').mkdir(exist_ok=True)
(site / 'events/index.html').write_text(page)
