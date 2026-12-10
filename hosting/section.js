import {manualPlace, readPreferences, updatePreferences} from '/prayer-assets/preferences.js';
// Runs only on the combined public site, after the shared preferences module loads.
function connectEventsPreferences() {
  const shared = readPreferences();
  function linkLanguage() {
    const suffix = language === 'en' ? '' : language + '.html';
    document.querySelector('.section-links a[href^="/mosques/"]').href = '/mosques/' + suffix;
    document.querySelector('.section-links a:first-child').href = '/' + suffix;
  }
  const supported = ['en','tr','ar','ur'];
  const requested = new URLSearchParams(location.search).get('lang');
  const selected = supported.includes(requested) ? requested : shared.language;
  if (supported.includes(selected)) {
    language = selected;
    if (selected !== shared.language) updatePreferences({language});
    applyLanguage();
    if (catalog) updateFilters();
  }
  linkLanguage();
  get('language').addEventListener('change', () => {
    updatePreferences({language});
    linkLanguage();
  });
  const place = shared.manualLocation;
  if (place && Nearby.states[place.state] && Nearby.validCoords([place.lat,place.lon])) {
    get('area').value = 'nearby';
    get('area').onchange();
    setCenter([place.lat,place.lon], place.city + ', ' + place.state, true, locationRequest);
  }
  globalThis.addEventListener('ummahnear-manual-place', event => {
    const {coords,label} = event.detail;
    const match = /^(.+), ([A-Z]{2})$/.exec(label);
    if (!match || !Nearby.states[match[2]] || !Nearby.validCoords(coords)) return;
    const [lat,lon] = coords;
    const place = manualPlace(match[1],match[2],lat,lon);
    if (place) updatePreferences({language, manualLocation:place});
  });
}

connectEventsPreferences();
