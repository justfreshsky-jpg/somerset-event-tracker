import {manualPlace, readPreferences, rememberNearbyCity, updatePreferences} from '/prayer-assets/preferences.js';
// Runs only on the combined public site, after the shared preferences module loads.
function connectEventsPreferences() {
  const shared = readPreferences();
  // The page's base URL serves the shared catalog. Keep this jump inside the current locale and filters.
  const resultsLink = document.querySelector('.results-shortcut');
  resultsLink.href = location.href;
  resultsLink.hash = 'view-title';
  const title = get('view-title');
  title.tabIndex = -1;
  resultsLink.onclick = event => {
    if (location.hash !== '#my-mosque' || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    title.focus({preventScroll:true});
    title.scrollIntoView({block:'start'});
  };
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
  const currentCity = prefs => prefs.nearbyLocation || prefs.manualLocation;
  let savedCity = currentCity(shared);
  const clearCity = get('clear-location');
  function changeArea(value) {
    get('area').value = value;
    get('area').onchange();
  }
  function restoreCity() {
    const place = savedCity;
    if (!place || !Nearby.validCoords([place.lat,place.lon])) return;
    const zip = place.state === 'US' && /^ZIP [0-9]{5}$/.test(place.city);
    if (!zip && !Nearby.states[place.state]) return;
    changeArea('nearby');
    const label = place.city + ', ' + place.state;
    get('location-input').value = zip ? place.city.slice(4) : label;
    setCenter([place.lat,place.lon], label, true, locationRequest);
  }
  // The shared lookup saves only the public city center. Keep the reminder town intact.
  area.rememberNearbyCity = (directory,lat,lon) => {
    const place = rememberNearbyCity(directory,lat,lon);
    if (place) {
      savedCity = place;
      clearCity.hidden = false;
    }
    return place;
  };
  function writeCity(place) {
    updatePreferences({manualLocation:place});
    savedCity = place;
    clearCity.hidden = !place;
  }
  clearCity.hidden = !savedCity;
  syncMosque();
  if (location.hash === '#my-mosque' && area.saved) changeArea('saved');
  else if (savedCity) restoreCity();
  else changeArea('nearby');
  globalThis.addEventListener('hashchange', () => {
    if (location.hash !== '#my-mosque') return;
    syncMosque();
    if (area.saved && area.value !== 'saved') changeArea('saved');
  });
  get('area').addEventListener('change', () => {
    if (area.value !== 'saved' && location.hash === '#my-mosque' && globalThis.history) {
      history.replaceState(history.state, '', location.href.split('#')[0]);
    }
    if (area.value === 'nearby') restoreCity();
  });
  clearCity.onclick = () => {
    writeCity(null);
    changeArea('nearby');
    get('location-input').value = '';
    get('location-input').focus();
  };
  globalThis.addEventListener('ummahnear-manual-place', event => {
    const {coords,label} = event.detail;
    if (!Nearby.validCoords(coords)) return;
    if (/^[0-9]{5}$/.test(label)) {
      writeCity(manualPlace('ZIP ' + label,'US',...coords));
      return;
    }
    const match = /^(.+), ([A-Z]{2})$/.exec(label);
    if (match && Nearby.states[match[2]]) writeCity(manualPlace(match[1],match[2],...coords));
  });
  // Navigation history can restore the old document after another section changed the city.
  const syncSavedCity = () => {
    const place = currentCity(readPreferences());
    if (JSON.stringify(savedCity || null) === JSON.stringify(place || null)) return;
    savedCity = place;
    clearCity.hidden = !place;
    if (area.value === 'saved') return;
    if (place) restoreCity();
    else if (area.value === 'nearby') changeArea('nearby');
  };
  globalThis.addEventListener('pageshow', event => { if (event.persisted) { syncSavedCity(); syncMosque(); } });
  globalThis.addEventListener('storage', event => {
    if (event.key === 'ummahnear.preferences.v1' || event.key === null) syncSavedCity();
    if (event.key === 'ummahnear.saved-mosque.v1' || event.key === null) syncMosque();
  });
}

connectEventsPreferences();

// The Mosques section owns this preference. Never copy it into a share URL.
function syncMosque() {
  const picker = get('area');
  const previous = area.saved;
  let saved = null;
  try {
    const raw = localStorage.getItem('ummahnear.saved-mosque.v1');
    const record = raw?.startsWith('{') ? JSON.parse(raw) : {id:raw,state:''};
    if (typeof record.id === 'string' && /^[a-z0-9_-]{1,120}$/i.test(record.id) &&
        (record.state === '' || Object.hasOwn(Nearby.states,record.state))) {
      saved = {id:record.id,state:record.state};
    }
  } catch { /* This optional choice is unavailable with storage disabled. */ }
  area.saved = saved;
  const group = picker.closest?.('label');
  if (group) group.hidden = !saved;
  const option = [...picker.options].find(o=>o.value==='saved');
  if (saved && !option) {
    const item = node('option', 'My mosque');
    item.value = 'saved';
    item.setAttribute('data-i18n','');
    picker.append(item);
    applyLanguage();
  }
  if (!saved) option?.remove();
  if (area.value === 'saved' && (previous?.id !== saved?.id || previous?.state !== saved?.state)) {
    picker.value = saved ? 'saved' : 'nearby';
    picker.onchange();
  }
}
