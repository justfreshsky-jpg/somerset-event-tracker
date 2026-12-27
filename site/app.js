const get = id => document.getElementById(id);
const mode = {value: 'central'}, box = get('events');
const tabs = [...document.querySelectorAll('[data-mode]')];
function syncTabOrientation() {
  const vertical = tabs.length > 1 && tabs[1].offsetTop !== tabs[0].offsetTop;
  get('mode').setAttribute('aria-orientation', vertical ? 'vertical' : 'horizontal');
  return vertical;
}
if (tabs.length) {
  syncTabOrientation();
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(syncTabOrientation).observe(get('mode'));
}
function selectMode(value) {
  mode.value = value;
  get('format').value = 'all';
  get('format-filter').hidden = value !== 'central';
  for (const tab of tabs) {
    tab.setAttribute('aria-selected', String(tab.dataset.mode === value));
    tab.tabIndex = tab.dataset.mode === value ? 0 : -1;
  }
  get('event-type').value = 'all'; get('organizer').value = 'all';
  box.setAttribute('aria-labelledby', 'tab-' + value);
  updateFilters();
}
for (const tab of tabs) {
  tab.onclick = () => selectMode(tab.dataset.mode);
  tab.onkeydown = event => {
    const vertical = syncTabOrientation();
    const arrows = vertical ? ['ArrowUp','ArrowDown'] : ['ArrowLeft','ArrowRight'];
    if (![...arrows,'Home','End'].includes(event.key)) return;
    event.preventDefault();
    const step = (event.key === arrows[0] ? -1 : 1) * (!vertical && document.documentElement.dir === 'rtl' ? -1 : 1);
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (tabs.indexOf(tab) + step + tabs.length) % tabs.length;
    selectMode(tabs[index].dataset.mode); tabs[index].focus();
  };
}
let catalog = null, loadFailed = false, catalogLoading = false, shown = 12;
let renderedPrograms = '', renderedCards = new Map(), hasOnlineResults = false;
const area = {value:document.documentElement.dataset?.unified==='true'?'nearby':'central', center:null, label:'', approximate:false};
let locationData, locationDataLoading, locationRequest=0, locationMessage='', locationRetry='', nearbyPartial=false;
const loadedStates=new Set();
// Across sections and reloads remember only the public timestamp.
const revisionKey = 'ummahnear.catalog-revision.v1';
function storedRevision() {
  try {
    const value = Number(localStorage.getItem(revisionKey));
    if (Number.isSafeInteger(value) && value > 0 && value <= Date.now()+300000) return value;
  } catch { /* In-memory protection remains available without storage. */ }
  return 0;
}
let latestRevision = storedRevision(), baseRead, filtersReady = false;
function catalogFloor() {
  return Math.max(latestRevision, Date.parse(catalog?.generated_at) || 0);
}
function observeRevision(time) {
  if (!Number.isFinite(time) || time < catalogFloor() || time > Date.now()+300000) throw Error('Invalid revision');
  if (time <= latestRevision) return;
  latestRevision = time;
  if (time > storedRevision()) {
    try { localStorage.setItem(revisionKey,String(time)); } catch { /* This visit only. */ }
  }
  globalThis.recheckSavedDates?.();
  if (!catalog || Date.parse(catalog.generated_at) >= time) return;
  // A newer index may withdraw a listing. Don't keep old cards or state overlays
  // visible while waiting for its matching base file.
  catalog = savedFeed = null;
  loadedStates.clear();
  renderedCards.clear();
  box.replaceChildren();
  get('result-count').textContent = '';
  get('show-more').hidden = true;
  loadCatalog();
}

function syncPublication() {
  const time = storedRevision();
  if (time > catalogFloor()) observeRevision(time);
}
window.addEventListener('storage', event => { if (event.key===revisionKey) syncPublication(); });
window.addEventListener('pageshow', event => { if (event.persisted) syncPublication(); });

async function catalogFile(path,limit,hash) {
  if (path === 'events.json') {
    // Saved and the main list can request the same base during a publication.
    baseRead ??= jsonFile(path,limit).finally(()=>{ baseRead=undefined; });
    const base = await baseRead;
    syncPublication();
    if (base.version !== 2 || !Array.isArray(base.events) || !Array.isArray(base.sources)) throw Error('Invalid catalog');
    observeRevision(Date.parse(base.generated_at));
    return base;
  }
  const data = await jsonFile(path,limit,hash);
  if (path === 'catalog-index.json') {
    syncPublication();
    if (!Nearby.validIndex(data)) throw Error('Invalid index');
    observeRevision(Date.parse(data.generated_at));
  }
  return data;
}

function node(tag, text, className) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (className) item.className = className;
  if (className?.split(' ').includes('original')) item.dir = 'auto';
  return item;
}

function locationLines(event) {
  if(event.kind === 'online') return [t('Online')];
  const venue=String(event.venue || '').trim();
  const street=venue.match(/(?:^|,\s*)(\d[\w-]*\s+.+)$/)?.[1] || '';
  const lines=street ? [street] : [];
  const normalized=' '+street.toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ')+' ';
  const locality=[event.city,event.state].filter(Boolean).filter(part=>!normalized.includes(' '+part.toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ')+' '));
  if(locality.length) lines.push(locality.join(', '));
  return lines;
}

function organizerLink(event) {
  // The publisher's URL is the visitor link. Evidence can be a raw calendar export.
  let url;
  try { url = new URL(event.url); } catch { return null; }
  if (url.protocol !== 'https:' || url.username || url.password) return null;
  const path = url.pathname.toLowerCase().replace(/\/+$/, '');
  let label = t('Organizer page');
  if (/\/(?:events?-)?calendar$/.test(path)) label = t('Organizer calendar');
  else if (/^\/(?:events?|event-details|upcoming-events)\/[^/]+(?:\/\d{4}-\d{2}-\d{2})?$/.test(path) &&
           !/\/(?:list|month|week|day|today|upcoming|archive|category|page|\d{4})$/.test(path)) {
    label = t('Event details');
  }
  const link = node('a', label);
  link.href = event.url;
  link.rel = 'noreferrer';
  return link;
}

function calendarLink(event) {
  if (!globalThis.eventCalendar) return null;
  const entry = eventCalendar(event, eventText(event, 'title'), locationLines(event).join(', '));
  if (!entry) return null;
  const button = node('button', t(entry.dateOnly ? 'Save date to calendar' : 'Add to calendar'), 'calendar-link');
  button.type = 'button';
  button.onclick = () => {
    if (!(Date.parse(event.expires_at)>Date.now())) { render(); return; }
    if (globalThis.openDeviceCalendar?.(entry.draft, showOptions)) return;
    showOptions();
  };
  function showOptions() {
    const dialog = node('dialog','','calendar-options');
    dialog.setAttribute('aria-label',button.textContent);
    const google = node('a','Google Calendar');
    google.href = entry.google;
    google.rel = 'noreferrer noopener';
    if (!globalThis.openDeviceCalendar) google.target = '_blank';
    const file = node('a',t('Calendar file')+' (.ics)');
    file.download = 'UmmahNear-' + event.start + '.ics';
    const url = URL.createObjectURL(new Blob([entry.data],{type:'text/calendar;charset=utf-8'}));
    file.href = url;
    const close = node('button',t('Close'));
    close.onclick = () => dialog.close();
    dialog.onclose = () => {
      dialog.remove();
      URL.revokeObjectURL(url);
      if(button.isConnected) button.focus();
    };
    dialog.append(node('h2',button.textContent),node('p',entry.draft.title),google);
    if (!globalThis.openDeviceCalendar) dialog.append(file);
    dialog.append(close);
    document.body.append(dialog);
    dialog.showModal();
  };
  return button;
}

function eventSchedule(event, dateLink) {
  const schedule = node('div', '', 'when');
  const date = node(dateLink ? 'a' : 'p', dateText(event.start), 'schedule-date');
  if (dateLink) { date.href = dateLink; date.rel = 'noreferrer'; }
  schedule.append(date);
  if (event.end && event.end !== event.start) schedule.append(node('p', t('Until') + ' ' + dateText(event.end), 'schedule-end'));
  const time = String(event.time || '').trim();
  if (!time) return schedule;
  const zone = event.tz && new Intl.DateTimeFormat('en-US', {timeZone:event.tz, timeZoneName:'short'})
    .formatToParts(new Date(event.start + 'T12:00:00Z')).find(part => part.type === 'timeZoneName').value;
  const hasZone = /\b(?:[ECMP][DS]?T|AK[DS]T|H[DS]T|UTC|GMT)\b/i.test(time);
  function withZone(value) {
    if (!zone || hasZone) return value;
    // Place the zone after the clock or range, ahead of any organizer note.
    return value.replace(/\b(?:\d{1,2}:\d{2}(?:\s*[AP]M)?|\d{1,2}\s*[AP]M)(?=$|\s+[—–-]\s+[^\d])/i, '$& ' + zone);
  }
  for (const part of time.split(/\s*·\s*/)) {
    const session = part.match(/^(First|Second|Third):\s*(.+)$/i);
    if (session) schedule.append(node('h4', t({first:'First session',second:'Second session',third:'Third session'}[session[1].toLowerCase()]), 'schedule-session'));
    for (const item of (session ? session[2] : part).split(/,\s*(?=(?:talk|khutbah|iqamah?|adhan)\b)/i)) {
      const pair = item.match(/^(Talk|Khutbah|Iqamah?|(?:First )?Adhan)(?:\s+at\s+|:?\s+)(.+)$/i);
      if (pair) {
        const label = {talk:'Talk',khutbah:'Khutbah',iqama:'Iqamah',iqamah:'Iqamah',adhan:'Adhan','first adhan':'First adhan'}[pair[1].toLowerCase()];
        const row = node('dl', '', 'schedule-row');
        row.append(node('dt', t(label)));
        const values = pair[2].split(/,\s*|\s+and\s+/);
        // Split only explicit clock lists; never guess a missing AM/PM or alter source wording.
        const times = values.every(value => /^\d{1,2}:\d{2}\s*[AP]M$/i.test(value)) ? values : [pair[2]];
        for (const value of times) row.append(node('dd', withZone(value), 'schedule-value original'));
        schedule.append(row);
      } else {
        const prayer = item.match(/^After (Fajr|Isha|Maghrib|Maghreb|Asr)(?: — confirm with organizer)?$/i);
        const value = prayer ? t('After ' + ({fajr:'Fajr',isha:'Isha',maghrib:'Maghrib',maghreb:'Maghrib',asr:'Asr'}[prayer[1].toLowerCase()])) : t(item);
        schedule.append(node('p', withZone(value), 'schedule-value original'));
      }
    }
  }
  return schedule;
}

function dateText(date) {
  return new Date(date + 'T12:00:00Z').toLocaleDateString(locale(), {weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'});
}

// Keep an explicitly saved mosque separate from the radius cache. Only the
// requested state file is downloaded. Never put the mosque ID in a request.
let savedFeed = null;
function currentFeed(now = new Date()) {
  if (area.value !== 'saved' || mode.value === 'national') return catalog;
  if (savedFeed && savedFeed.expires > now.getTime()) return savedFeed;
  return {events:[], sources:[]};
}

async function loadSavedMosque(request) {
  savedFeed = null;
  const saved = area.saved;
  if (!catalog || !saved || area.value !== 'saved') return;
  locationMessage = 'Loading mosque…';
  updateFilters();
  try {
    let data = catalog;
    if (saved.state) {
      const index = await catalogFile('catalog-index.json',100000);
      if (request !== locationRequest) return;
      if (!catalog || Date.parse(index.generated_at) < catalogFloor()) return;
      const entry = index.states.find(row=>row.state===saved.state);
      if (!entry) throw Error();
      data = await jsonFile(entry.url,2000000,entry.sha256);
      if (data.version !== 2 || data.generated_at !== index.generated_at) throw Error();
    }
    if (request !== locationRequest) return;
    if (!catalog || Date.parse(data.generated_at) < catalogFloor()) return;
    const mosque = data.mosques?.find(m=>m.id===saved.id);
    const expires = mosque?.expires_at ? Date.parse(mosque.expires_at) : saved.state ? NaN : Infinity;
    if (!mosque || !(expires > Date.now()) || !Array.isArray(data.events) || !Array.isArray(data.sources) ||
        data.organizer_holds?.some(row=>row.organizer_id===Tracker.savedOrganizer(saved.id))) throw Error();
    savedFeed = {events:data.events, sources:data.sources, name:mosque.name, expires};
    locationMessage = '';
  } catch {
    if (request !== locationRequest) return;
    locationMessage = 'Saved mosque unavailable';
    locationRetry = 'saved';
  }
  updateFilters();
}

function shareInvitation(event) {
  const button = node('button', t('Share'), 'share-invitation');
  button.type = 'button';
  button.setAttribute('aria-label', t('Share')+' · '+eventText(event,'title'));
  button.onclick = async () => {
    if ((area.value==='saved' && mode.value!=='national' && !currentFeed().name) ||
        !Tracker.visibleEvents([event],currentFeed().sources,{mode:mode.value,area:area.value,
        savedId:area.saved?.id,center:area.center,radius:chosenRadius()}).length) { render(); return; }
    const schedule = eventSchedule(event);
    const text = [eventText(event,'title'), event.organizer,
      ...Array.from(schedule.children, line=>Array.from(line.children, el=>el.textContent).join(' ') || line.textContent),
      event.kind==='online' ? t('Online') : locationLines(event).join(', ')].filter(Boolean).join('\n');
    const url = event.url;
    if (typeof navigator.share === 'function') {
      try { await navigator.share({text,url}); return; }
      catch (error) { if (error.name==='AbortError') return; }
    }
    const invitation = text+'\n'+url;
    try {
      await navigator.clipboard.writeText(invitation);
      button.textContent=t('Copied');
      setTimeout(()=>{button.textContent=t('Share');},3000);
    } catch {
      // Some in-app browsers disable both native sharing and clipboard access.
      window.prompt(t('Copy invitation'),invitation);
    }
  };
  return button;
}

function matchingPrograms(now = new Date()) {
  const feed = currentFeed(now);
  const dated = Tracker.visibleEvents(feed.events, feed.sources, {savedId:area.saved?.id,mode: mode.value, now, days: get('period').value, language, audience:get('audience').value, format:get('format').value, area:area.value, center:area.center,radius:chosenRadius()});
  return Tracker.groupPrograms(dated.filter(event =>
    (get('event-type').value === 'all' || Tracker.eventTypes(event).includes(get('event-type').value)) &&
    (get('organizer').value === 'all' || Tracker.organizerKey(event) === get('organizer').value)));
}

function render() {
  if (!catalog) return;
  const now = new Date();
  const titles = {central: t('Around Central Jersey'),
    national: t('ISNA & ICNA'), online: t('Join online'), jummah: t('Jummah'), all: t('All listings for our community')};
  const notes = {central: t('Selected mosque and community events in Central Jersey. No radius needed.'),
    national: t('ISNA & ICNA open to visitors from Central Jersey.'),
    online: t('Online programs you can join from Central Jersey. Check registration and session times.'),
    jummah: t('Reviewed Central Jersey Friday schedules. Confirm with the mosque.'),
    all: t('Central Jersey, regional trips, national gatherings and online programs. Jummah has its own view.')};
  get('view-title').textContent = area.value === 'nearby' && ['central','jummah'].includes(mode.value) ? radiusLabel() + (mode.value === 'jummah' ? ' · '+t('Jummah') : '') : titles[mode.value];
  if(mode.value==='central') get('view-title').textContent=t(get('format').value==='online'?'Online':'Events');
  get('view-note').textContent = area.value === 'nearby' && ['central','jummah'].includes(mode.value) ? t('Our sources cover selected communities. This does not mean there are no events in your area.') : notes[mode.value];
  const events = matchingPrograms(now);
  renderedPrograms = JSON.stringify(events);
  hasOnlineResults = events.some(event => event.kind === 'online');
  renderLocationStatus();
  const activeCardControl = box.contains(document.activeElement) ? document.activeElement : null;
  const nextCards = new Map();

  get('result-count').textContent = events.length + (language === 'ur' ? ' پروگرام' : language === 'ar' ? ' فعالية' : language === 'tr' ? ' etkinlik' : events.length === 1 ? ' program' : ' programs');
  box.replaceChildren();
  get('show-more').hidden = events.length <= shown;
  let day = '';
  for (const event of events.slice(0, shown)) {
    const byDistance = area.value === 'nearby' && !!area.center && ['central','jummah'].includes(mode.value);
    if (!byDistance && day !== event.start) { day = event.start; box.append(node('h3', dateText(day), 'day-heading')); }
    const badge = event.kind === 'online' ? t(area.value === 'nearby' ? 'Online · No distance limit' : 'Online') : byDistance
      ? new Intl.NumberFormat(locale(), {style:'unit',unit:'mile',maximumFractionDigits:1}).format(Nearby.miles(area.center,event.coords)) : '';
    const key = language + badge + JSON.stringify(event);
    const existing = renderedCards.get(key);
    if (existing) { nextCards.set(key, existing); box.append(existing); continue; }
    const card = node('article', '', 'event');
    card.append(node('p', event.organizer, 'mosque-name original'));
    if (badge) card.append(node('span', badge, 'format-badge'));
    card.append(node('h3', eventText(event, 'title'), 'original'), eventSchedule(event));
    const lines=locationLines(event);
    if(lines.length) {
      const location=node('div','','where event-location');
      if(event.kind!=='online' && /^\d/.test(lines[0])) {
        const addressText=lines.join(', ');
        location.append(node('span',t('Open in Google Maps:'),'location-label'));
        const address=node('a',addressText,'map-address original');
        address.href='https://www.google.com/maps/search/?api=1&query='+encodeURIComponent(addressText);
        address.target='_blank';address.rel='noopener noreferrer';
        address.setAttribute('aria-label',t('Open in Google Maps:')+' '+addressText);
        location.append(address);
      } else {
        location.append(node('span',t('Location'),'location-label'));
        for(const line of lines) location.append(node('span',line,'location-line original'));
      }
      card.append(location);
    }
    if (language !== 'en' && event.translations?.[language]?.title) {
      const original = node('details');
      original.append(node('summary', t('Show original text')), node('p', event.title, 'original'));
      card.append(original);
    }
    if (event.status === 'rescheduled') card.append(node('p', t('Rescheduled — confirm the updated details.'), 'caution'));
    const link = organizerLink(event);
    if (link) card.append(link);
    const calendar = calendarLink(event);
    if (document.documentElement.dataset?.unified === 'true' && /^https:\/\//.test(event.url)) {
      const actions = node('div', '', 'event-actions');
      if (globalThis.saveDateButton) actions.append(saveDateButton(event));
      if (calendar) actions.append(calendar);
      actions.append(shareInvitation(event));
      card.append(actions);
    } else if (calendar) card.append(calendar);

    if (event.occurrences.length > 1) {
      const dates = node('details');
      dates.append(node('summary', t('More dates') + ' (' + (event.occurrences.length - 1) + ')'));
      for (const occurrence of event.occurrences.slice(1)) {
        dates.append(eventSchedule({...event, ...occurrence}, occurrence.url));
        const calendar = calendarLink(occurrence);
        if (globalThis.saveDateButton) dates.append(saveDateButton(occurrence));
        if (calendar) dates.append(calendar);
      }
      card.append(dates);
    }
    nextCards.set(key, card);
    box.append(card);
  }
  if (!events.length) {
    const empty = node('div', '', 'empty');
    empty.append(node('h3', ['period','audience','event-type','organizer','format'].some(id=>get(id).value!=='all') ? t('No matching events. Try clearing your filters.') : mode.value === 'online' ? t('No verified online listings yet') : t(area.value === 'nearby' ? 'No verified listings available here yet' : 'No current listings in this view')));
    empty.append(node('p', t('Our sources cover selected communities. This does not mean there are no events in your area.')));
    if (mode.value !== 'all') {
      const more = node('button', t('Clear filters'));
      more.type = 'button';
      more.onclick = clearFilters;
      empty.append(more);
    }
    box.append(empty);
  }
  renderedCards = nextCards;
  if (activeCardControl) (activeCardControl.isConnected ? activeCardControl : box).focus({preventScroll:true});
}

function recheckExpiry() {
  if (catalog && document.visibilityState !== 'hidden' && JSON.stringify(matchingPrograms()) !== renderedPrograms) render();
}
document.addEventListener('visibilitychange', recheckExpiry);
window.addEventListener('focus', recheckExpiry);
setInterval(recheckExpiry, 60000);

function updateFilters() {
  shown = 12;
  if (catalog) {
    const selected = get('organizer').value;
    const feed = currentFeed();
    const scoped = Tracker.visibleEvents(feed.events, feed.sources, {savedId:area.saved?.id,mode: mode.value, format:get('format').value, area:area.value, center:area.center,radius:chosenRadius()});
    get('organizer').replaceChildren(node('option', t('All organizers')));
    get('organizer').firstChild.value = 'all';
    for (const label of [...new Set(scoped.map(Tracker.organizerKey))].sort()) {
      const option = node('option', label); option.value = label; get('organizer').append(option);
    }
    get('organizer').value = [...get('organizer').options].some(o => o.value === selected) ? selected : 'all';
    get('event-type').disabled = mode.value === 'jummah';
    get('audience').disabled=mode.value==='jummah'; if(mode.value==='jummah')get('audience').value='all';
  }
  render();
}
function clearFilters() { get('format').value='all'; get('period').value = 'all'; get('event-type').value = 'all'; get('organizer').value = 'all';  get('audience').value='all'; updateFilters(); get('period').focus(); }

get('format').onchange=updateFilters;
get('audience').onchange=updateFilters;
get('event-type').onchange = updateFilters;
get('organizer').onchange = updateFilters;
get('period').onchange = updateFilters;
get('clear').onclick = clearFilters;
get('show-more').onclick = () => {
  const firstNew = shown;
  shown += 12;
  render();
  const item = Array.from(renderedCards.values())[firstNew];
  if (!item) { box.focus(); return; }
  item.tabIndex = -1;
  item.focus();
};

function chosenRadius() { return Nearby.radius(get('radius').value); }
function radiusLabel() { return t('Within ' + chosenRadius() + ' miles'); }
// Only the selected distance is saved. No device position or search query.
const radiusKey = 'ummahnear.radius.v1';
function storedRadius() {
  try { return String(Nearby.radius(localStorage.getItem(radiusKey))); }
  catch { return null; }
}
function applyRadius() {
  updateFilters();
  renderLocationStatus();
  if(area.value === 'nearby' && area.center) loadNearby(++locationRequest);
}
function syncRadius() {
  const value = storedRadius();
  if (value && value !== get('radius').value) {
    get('radius').value = value;
    applyRadius();
  }
}
get('radius').value = storedRadius() || String(Nearby.radius());
get('radius').onchange = () => {
  try { localStorage.setItem(radiusKey, String(chosenRadius())); } catch { /* Session only. */ }
  applyRadius();
};
window.addEventListener('storage', event => { if (!event.key || event.key === radiusKey) syncRadius(); });
window.addEventListener('pageshow', event => { if (event.persisted) syncRadius(); });
function renderLocationStatus() {
  if(area.value==='saved' && mode.value!=='national'){
    const feed=currentFeed();
    get('radius-control').hidden=true;
    get('retry-location').hidden=locationRetry!=='saved';
    get('location-status').textContent=feed.name || t(locationMessage || 'Saved mosque unavailable');
    return;
  }
  const independentScope = ['national','online'].includes(mode.value) || mode.value==='central' && get('format').value==='online';
  get('radius-control').hidden = independentScope || area.value !== 'nearby';
  get('retry-location').hidden = !locationRetry || independentScope || area.value !== 'nearby';
  get('location-status').textContent = area.value !== 'central' && independentScope
    ? t(mode.value === 'national' ? 'ISNA & ICNA events are nationwide.' : 'Online events are not limited by location.')
    : locationMessage ? t(locationMessage) : area.center
    ? radiusLabel() + ' · ' + (area.deviceCity ? t('Near') + ' ' + area.label : area.label || t('Your location')) + ' · ' + t(area.approximate ? 'Approximate area center' : 'Straight-line distance')
      + (hasOnlineResults && mode.value === 'central' ? '\n' + t('Online events are not limited by location.') : '')
      + (nearbyPartial ? '\n' + t('Some nearby listings could not load. Try again.') : '')
    : '';
}
async function jsonFile(path, limit=2000000, hash) {
  const controller = new AbortController();
  let timer;
  const timeout = new Promise((resolve, reject) => {
    timer = setTimeout(() => { controller.abort(); reject(Error('Request timed out')); }, 15000);
  });
  try {
    return await Promise.race([timeout, (async () => {
      const source = document.documentElement?.dataset?.unified === 'true'
        ? new URL(path, 'https://events.ummahnear.com/').href : path;
      const response=await fetch(source,{cache:'no-cache',signal:controller.signal,credentials:'omit',referrerPolicy:'no-referrer'});
      if(!response.ok) throw Error('Unavailable');
      const bytes=await response.arrayBuffer();
      if(bytes.byteLength>limit) throw Error('Too large');
      if(hash) {
        const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),n=>n.toString(16).padStart(2,'0')).join('');
        if(digest!==hash) throw Error('Revision mismatch');
      }
      return JSON.parse(new TextDecoder().decode(bytes));
    })()]);
  } finally { clearTimeout(timer); }
}
async function loadNearby(request) {
  if(!catalog || !area.center) return;
  let partial=false;
  try {
    const index=await catalogFile('catalog-index.json',100000);
    if(request!==locationRequest || area.value!=='nearby') return;
    const revision=Date.parse(index.generated_at);
    if(!catalog || revision < catalogFloor()) return;
    for(const entry of index.states) {
      if(request!==locationRequest || area.value!=='nearby') return;
      if(!Nearby.intersects(area.center,entry.bounds,chosenRadius()) || loadedStates.has(entry.sha256)) continue;
      try {
        const data=await jsonFile(entry.url,2000000,entry.sha256);
        if(data.version!==2 || data.generated_at!==index.generated_at || !Array.isArray(data.events) || !Array.isArray(data.sources)) throw Error('Invalid catalog');
        if(request!==locationRequest || area.value!=='nearby') return;
        if(!catalog || revision < catalogFloor()) return;
        catalog.events=[...new Map([...catalog.events.filter(event=>event.state!==entry.state || event.kind==='online'),...data.events].map(event=>[event.id,event])).values()];
        catalog.sources=[...new Map([...catalog.sources,...data.sources].map(source=>[source.id,source])).values()];
        loadedStates.add(entry.sha256);
      } catch { partial=true; }
    }
  } catch { partial=true; }
  if(request===locationRequest) {nearbyPartial=partial;locationRetry=partial?'nearby':'';updateFilters();}
}
function setCenter(coords,label,approximate,request) {
  if(request!==locationRequest || area.value!=='nearby' || !Nearby.validCoords(coords)) return;
  Object.assign(area,{center:coords,label,approximate,deviceCity:false});locationMessage='';
  const editor = get('location-editor');
  const returnFocus = editor.open && editor.contains(document.activeElement);
  editor.open = false;
  get('location-browse').open = false;
  if (returnFocus) get('location-summary').focus();
  updateFilters();renderLocationStatus();loadNearby(request);
}
get('area').onchange=()=>{
  locationRequest++;area.value=get('area').value;area.center=null;area.label='';locationMessage='';locationRetry='';nearbyPartial=false;
  get('use-location').disabled=false;
  get('location-editor').hidden = area.value !== 'nearby';
  get('location-editor').open = area.value === 'nearby';
  get('location-browse').open = false;
  if(area.value==='saved') loadSavedMosque(locationRequest);
  else savedFeed=null;
  updateFilters();renderLocationStatus();
  if(area.value!=='nearby') {get('location-input').value='';get('location-state').value='';renderCityChoices();}
};
function beginLocation(message) {
  const request=++locationRequest;area.center=null;area.label='';locationRetry='';nearbyPartial=false;
  get('use-location').disabled=false;
  locationMessage=message;updateFilters();renderLocationStatus();return request;
}
for (const [code,name] of Object.entries(Nearby.states).sort((a,b)=>a[1].localeCompare(b[1],'en'))) {
  const option=node('option',name);option.value=code;get('location-state').append(option);
}
async function loadLocationData() {
  if(locationData) return locationData;
  if(!locationDataLoading) locationDataLoading=jsonFile('location-data.json',4000000)
    .then(data=>{locationData=data;return data;}).finally(()=>{locationDataLoading=null;});
  return locationDataLoading;
}
function renderCityChoices() {
  const state=get('location-state').value,city=get('location-city'),selected=city.value;
  const names=locationData ? [...new Set(locationData.cities.filter(row=>row[1]===state).map(row=>row[0]))].sort((a,b)=>a.localeCompare(b,'en')) : [];
  const placeholder=node('option',t(!state ? 'Choose a state first' : 'Choose a city'));placeholder.value='';
  city.replaceChildren(placeholder);
  for(const name of names) {const option=node('option',name);option.value=name;city.append(option);}
  city.value=names.includes(selected)?selected:'';city.disabled=!names.length;
}
get('location-state').onchange=async()=>{
  const request=beginLocation(locationData ? 'Choose a city' : 'Loading cities…');get('location-input').value='';get('location-city').value='';renderCityChoices();
  if(!get('location-state').value) {locationMessage='';renderLocationStatus();return;}
  try {await loadLocationData();if(request===locationRequest) {renderCityChoices();locationMessage='Choose a city';renderLocationStatus();}}
  catch {if(request===locationRequest){locationMessage='City list could not load. Try again or enter a ZIP.';locationRetry='cities';renderLocationStatus();}}
};
function setManualCenter(match,request) {
  setCenter(match.coords,match.label,true,request);
  if (document.documentElement.hasAttribute('data-unified') && request === locationRequest) {
    globalThis.dispatchEvent(new CustomEvent('ummahnear-manual-place',{detail:match}));
  }
}
get('location-city').onchange=()=>{
  const request=beginLocation('Choose a city');
  const city=get('location-city').value,state=get('location-state').value;
  get('location-input').value='';
  if(!city || !locationData) return;
  const matches=Nearby.lookup(locationData,city+', '+state);
  if(matches.length!==1) {locationMessage='More than one place matches. Please use a ZIP.';get('location-editor').open=true;renderLocationStatus();get('location-input').focus();return;}
  setManualCenter(matches[0],request);
};
renderCityChoices();
get('location-form').onsubmit=async event=>{
  event.preventDefault();
  if(!get('location-input').value.trim() && get('location-city').value) {get('location-city').onchange();return;}
  const input = get('location-input').value;
  const request=beginLocation('Finding your area…');
  get('location-state').value='';renderCityChoices();
  try {
    await loadLocationData();
    const matches=Nearby.lookup(locationData,input);
    if(request!==locationRequest) return;
    if(matches.length!==1) {locationMessage=matches.length ? 'More than one place matches. Add a state or use a ZIP.' : 'Location not found. Use a five-digit ZIP or city, state abbreviation.';renderLocationStatus();return;}
    setManualCenter(matches[0],request);
  } catch {if(request===locationRequest){locationMessage='Location lookup could not load. Try again or use your location.';locationRetry='lookup';renderLocationStatus();}}
};
get('retry-location').onclick=()=>{
  if(area.value==='saved'){locationRetry='';loadSavedMosque(++locationRequest);return;}
  const action=locationRetry;locationRetry='';renderLocationStatus();
  get('location-editor').open = true;
  get('location-input').focus();
  if(action==='cities') {get('location-browse').open=true;get('location-state').focus();get('location-state').onchange();}
  else if(action==='lookup') get('location-form').requestSubmit();
  else if(action==='nearby') loadNearby(++locationRequest);
};
function requestDeviceLocation(acquire){
  get('location-state').value='';renderCityChoices();
  const request=beginLocation('Finding your location…');
  get('use-location').disabled=true;
  let settled=false;
  // Permission decisions can take longer than the position-acquisition timeout.
  // Restore controls without discarding a visitor's later permission grant.
  const timeout=setTimeout(()=>{
    if(!settled && request===locationRequest){
      get('use-location').disabled=false;
      locationMessage='Still waiting for location. You can enter a city or ZIP instead.';
      renderLocationStatus();
    }
  },12000);
  const failed=error=>{if(!settled && request===locationRequest){
    settled=true;clearTimeout(timeout);
    get('use-location').disabled=false;
    if (error?.code===1 && 'HTMLGeolocationElement' in globalThis) get('device-location').hidden=false;
    locationMessage=error?.code===1 ? 'Location was not shared. Try again or enter a city or ZIP.'
      : error?.code===3 ? 'Location took too long. Try again or enter a city or ZIP.'
      : 'Location unavailable. Check device Location Services, or enter a city or ZIP.';
    get('location-editor').open=true;renderLocationStatus();get('location-input').focus();
  }};
  if(!navigator.geolocation || globalThis.isSecureContext===false) return failed();
  try {
    acquire(position=>{
      if(settled || request!==locationRequest) return;
      const coords=[position?.coords?.latitude,position?.coords?.longitude];
      if(!Nearby.validCoords(coords)) return failed();
      settled=true;clearTimeout(timeout);
      get('use-location').disabled=false;
      get('device-location').hidden=true;
      get('location-input').value='';
      setCenter(coords,'',position.coords.accuracy>1609,request);
      // Name the nearest bundled city locally; never send coordinates to a geocoder.
      loadLocationData().then(data=>{
        if(request!==locationRequest || area.value!=='nearby') return;
        const saved=area.rememberNearbyCity?.(data,...coords);
        const city=saved ? {label:saved.city+', '+(Nearby.states[saved.state] || saved.state)} : Nearby.nearestCity(data,coords);
        if(city) {area.label=city.label;area.deviceCity=true;renderLocationStatus();}
      }).catch(()=>{}); // Nearby events still work when the city list is unavailable.
    },failed,{enableHighAccuracy:false,maximumAge:0,timeout:10000});
  } catch { failed(); }
}
get('use-location').onclick=()=>requestDeviceLocation((ok,fail,options)=>navigator.geolocation.getCurrentPosition(ok,fail,options));
// Browser-owned consent offers denied-permission recovery in supporting browsers.
// No autolocate/watch: location is requested only by the visitor's click.
if ('HTMLGeolocationElement' in globalThis) {
  const control=get('device-location');
  // A browser can expose the element but never return a position. Use the
  // normal tap request first and offer browser consent recovery on denial.
  control.hidden=true;
  get('use-location').hidden=false;
  let receive;
  control.onclick=()=>requestDeviceLocation((ok,fail)=>{receive=()=>{
    if(control.position) ok(control.position);
    else if(control.error) fail(control.error);
  };});
  control.onlocation=()=>receive?.();
}

get('language').onchange = () => {
  language = ['en', 'tr', 'ar', 'ur'].includes(get('language').value) ? get('language').value : 'en';
  try { localStorage.setItem('tracker-language', language); } catch {}
  applyLanguage();renderCityChoices();renderLocationStatus();
  if (catalog) updateFilters();
  else if (loadFailed) renderLoadError();
};

function renderLoadError() {
  get('freshness').hidden = false;
  get('freshness').textContent = t('The catalog could not load. Please try again shortly.');
  get('freshness').classList.add('warning');
  box.replaceChildren(node('p', t('Event information is temporarily unavailable. Please check your organizer directly.'), 'empty'));
  get('retry-catalog').hidden = false;
}

async function loadCatalog() {
  if (catalogLoading) return;
  catalogLoading = true; loadFailed = false;
  const retry = get('retry-catalog'), retryHadFocus = document.activeElement === retry;
  retry.disabled = true;
  get('freshness').hidden = false;
  get('freshness').classList.remove('warning');
  get('freshness').textContent = t('Checking the event catalog…');
  try {
    const data = await catalogFile('events.json', 8000000);
    if (Date.parse(data.generated_at) < catalogFloor()) throw Error('Older catalog');
    catalog = data;
    if (!filtersReady) {
      for(const label of [...Object.keys(Tracker.audienceRules),'Not specified']){const option=node('option',label);option.value=label;option.setAttribute('data-i18n','');get('audience').append(option);}
      for (const label of [...Object.keys(Tracker.typeRules), 'Other programs']) {
        const option = node('option', label); option.value = label; option.setAttribute('data-i18n', ''); get('event-type').append(option);
      }
      filtersReady = true;
    }
    applyLanguage();
    get('freshness').hidden = true;
    updateFilters();
    retry.hidden = true;
    if(area.center) loadNearby(locationRequest);
    if(area.value==='saved') loadSavedMosque(locationRequest);
  } catch {
    loadFailed = true;
    renderLoadError();
  } finally {
    catalogLoading = false; retry.disabled = false;
    if (retryHadFocus && (document.activeElement === retry || document.activeElement === document.body))
      (loadFailed ? retry : get('period')).focus();
  }
}
get('retry-catalog').onclick = loadCatalog;
loadCatalog();
