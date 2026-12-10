import {manualPlace, readPreferences, updatePreferences} from '/prayer-assets/preferences.js';
// Runs only on the combined public site, after the shared preferences module loads.
function connectEventsPreferences() {
  const shared = readPreferences();
  // The page's base URL serves the shared catalog. Keep this jump inside the current locale and filters.
  const resultsLink = document.querySelector('.results-shortcut');
  resultsLink.href = location.href;
  resultsLink.hash = 'view-title';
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
  let savedCity = shared.manualLocation;
  const clearCity = get('clear-location');
  function changeArea(value) {
    get('area').value = value;
    get('area').onchange();
  }
  function restoreCity() {
    const place = savedCity;
    if (!place || !Nearby.states[place.state] || !Nearby.validCoords([place.lat,place.lon])) return;
    changeArea('nearby');
    const label = place.city + ', ' + place.state;
    get('location-input').value = label;
    setCenter([place.lat,place.lon], label, true, locationRequest);
  }
  function writeCity(place) {
    updatePreferences({manualLocation:place});
    savedCity = place;
    clearCity.hidden = !place;
  }
  clearCity.hidden = !savedCity;
  restoreCity();
  get('area').addEventListener('change', () => {
    if (area.value === 'nearby') restoreCity();
  });
  clearCity.onclick = () => {
    writeCity(null);
    changeArea('central');
    get('area').focus();
  };
  globalThis.addEventListener('ummahnear-manual-place', event => {
    const {coords,label} = event.detail;
    const match = /^(.+), ([A-Z]{2})$/.exec(label);
    const place = match && Nearby.states[match[2]] && Nearby.validCoords(coords)
      ? manualPlace(match[1],match[2],...coords) : null;
    writeCity(place);
  });
  // Navigation history can restore the old document after another section changed the city.
  const syncSavedCity = () => {
    const place = readPreferences().manualLocation;
    if (JSON.stringify(savedCity || null) === JSON.stringify(place || null)) return;
    savedCity = place;
    clearCity.hidden = !place;
    if (place) restoreCity();
    else if (area.value === 'nearby') changeArea('central');
  };
  globalThis.addEventListener('pageshow', event => { if (event.persisted) syncSavedCity(); });
  globalThis.addEventListener('storage', event => {
    if (event.key === 'ummahnear.preferences.v1' || event.key === null) syncSavedCity();
  });
}

connectEventsPreferences();
