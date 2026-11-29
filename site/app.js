const get = id => document.getElementById(id);
const state = get('state'), city = get('city'), mode = get('mode'), box = get('events');
const cities = new Map();
let center = null, catalog = null, locationRequest = 0;

function node(tag, text, className) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (className) item.className = className;
  return item;
}

function checkedText(stamp) {
  if (!stamp) return 'No successful check yet';
  return 'Checked ' + new Date(stamp).toLocaleString(undefined, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
}

function dateText(date) {
  return new Date(date + 'T12:00:00Z').toLocaleDateString(undefined, {weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'});
}

function render() {
  if (!catalog) return;
  const now = new Date(), region = Tracker.regions[state.value];
  const titles = {near: 'Upcoming nearby', state: 'Events in ' + state.value, region: 'Across the ' + region,
    national: 'National gatherings', online: 'Join from anywhere', jummah: 'Nearby Jummah', all: 'All verified listings'};
  get('view-title').textContent = titles[mode.value];
  const nearby = ['near', 'jummah'].includes(mode.value);
  get('view-note').textContent = nearby ? 'Distance is straight-line from your chosen location, including across state borders.'
    : mode.value === 'national' ? 'Gatherings the organizer identifies as national. Browse all listings for local and regional events.'
    : mode.value === 'online' ? 'Only events explicitly offered online by their organizer.'
    : mode.value === 'all' ? 'Selected sources across the US. Jummah times have their own nearby view.'
    : 'Based on the event venue, with coverage limited to the organizers below.';
  const events = Tracker.visibleEvents(catalog.events, catalog.sources, {mode: mode.value, state: state.value, center, now});
  get('result-count').textContent = events.length + (events.length === 1 ? ' listing' : ' listings');
  box.replaceChildren();
  if (nearby && !center) {
    box.append(node('p', 'Choose a listed city or use your location to see nearby gatherings.', 'empty'));
    return;
  }
  for (const event of events) {
    const source = catalog.sources.find(item => item.id === event.source_id);
    const card = node('article', '', 'event');
    const date = dateText(event.start) + (event.end !== event.start ? ' – ' + dateText(event.end) : '');
    const zone = new Intl.DateTimeFormat('en-US', {timeZone: event.tz, timeZoneName: 'short'})
      .formatToParts(new Date(event.start + 'T12:00:00Z')).find(part => part.type === 'timeZoneName').value;
    card.append(node('p', date + ' · ' + event.time + ' (' + zone + ')', 'when'), node('h3', event.title));
    const where = event.kind === 'online' ? 'Online' : [event.venue, event.city, event.state].filter(Boolean).join(' · ');
    card.append(node('p', where + (nearby && event.coords ? ' · ' + Tracker.miles(center, event.coords).toFixed(1) + ' miles' : ''), 'where'));
    if (event.note) card.append(node('p', event.note, 'where'));
    if (event.status === 'rescheduled') card.append(node('p', 'Rescheduled — confirm the updated details.', 'caution'));
    if (source?.status !== 'ok') {
      card.append(node('p', 'Latest organizer check unavailable. Confirm before travelling.', 'caution'));
    } else if (Tracker.ageHours(source, now) > 36) {
      card.append(node('p', 'This organizer has not been verified recently. Confirm before travelling.', 'caution'));
    }
    if (event.kind === 'jummah') card.append(node('p', 'For this Friday only. Check the organizer for changes.', 'where'));
    card.append(node('small', event.organizer + ' · ' + checkedText(source?.last_success), 'verified'));
    const link = node('a', 'View organizer details →');
    link.href = event.url;
    link.rel = 'noreferrer';
    card.append(link);
    box.append(card);
  }
  if (!events.length) {
    const empty = node('div', '', 'empty');
    empty.append(node('h3', mode.value === 'online' ? 'No verified online listings yet' : 'No current listings in this view'));
    empty.append(node('p', 'Our sources cover selected communities. This does not mean there are no events in your area.'));
    if (mode.value !== 'all') {
      const more = node('button', 'Browse all verified listings');
      more.type = 'button';
      more.onclick = () => {mode.value = 'all'; render();};
      empty.append(more);
    }
    box.append(empty);
  }
}

function renderSources() {
  const now = new Date(), sources = get('sources');
  sources.replaceChildren();
  for (const source of catalog.sources) {
    const entry = node('div', '', 'source'), link = node('a', source.name);
    link.href = source.url;
    link.rel = 'noreferrer';
    entry.append(link, node('p', [source.state, checkedText(source.last_success)].filter(Boolean).join(' · ')));
    if (source.status !== 'ok') entry.append(node('p', 'Latest check unavailable; any retained listings keep their original verification date.'));
    else if (Tracker.ageHours(source, now) > 36) entry.append(node('p', 'A fresh check is overdue. Confirm details with this organizer.'));
    else entry.append(node('p', 'Organizer checked successfully.'));
    sources.append(entry);
  }
  const overdue = catalog.sources.filter(source => source.status !== 'ok' || Tracker.ageHours(source, now) > 36);
  const freshness = get('freshness');
  freshness.classList.toggle('warning', !!overdue.length);
  const times = catalog.sources.map(source => Date.parse(source.last_success)).filter(Number.isFinite);
  freshness.textContent = overdue.length
    ? overdue.length + (overdue.length === 1 ? ' source check needs' : ' source checks need') + ' attention. Retained listings show when they were last verified.'
    : 'Organizer checks run nightly. ' + (times.length ? 'Latest successful check: ' + new Date(Math.max(...times)).toLocaleString() + '.' : 'No successful check yet.');
}

function chooseCity() {
  locationRequest++;
  center = cities.get(city.value.trim()) || null;
  get('origin').textContent = center ? 'Within 15 miles of ' + city.value + ' city center.' : 'Choose a city from the list, or use your location.';
  render();
}

function populate() {
  cities.clear();
  get('cities').replaceChildren();
  for (const [name, area, lat, lon, id] of places) if (area === state.value) {
    const key = cities.has(name) ? name + ' (' + id + ')' : name;
    cities.set(key, [lat, lon]);
    get('cities').append(new Option(key, key));
  }
  city.value = '';
  chooseCity();
}

for (const area of Object.keys(Tracker.regions).sort()) state.add(new Option(area, area));
state.value = 'NJ';
populate();
city.value = 'Somerset';
chooseCity();
state.onchange = populate;
city.oninput = chooseCity;
mode.onchange = render;
get('loc').onclick = () => {
  const request = ++locationRequest;
  get('origin').textContent = 'Finding your location…';
  function fail() {
    if (request !== locationRequest) return;
    center = null;
    city.value = '';
    get('origin').textContent = 'Location unavailable. Choose a city and state instead.';
    render();
  }
  if (!navigator.geolocation) return fail();
  navigator.geolocation.getCurrentPosition(position => {
    if (request !== locationRequest) return;
    center = [position.coords.latitude, position.coords.longitude];
    city.value = '';
    if (mode.value !== 'jummah') mode.value = 'near';
    get('origin').textContent = 'Within 15 miles of your device. Choose a state separately for State or Region browsing.';
    render();
  }, fail, {timeout: 10000, maximumAge: 300000});
};

fetch('events.json', {cache: 'no-cache'}).then(response => {
  if (!response.ok) throw Error('Catalog unavailable');
  return response.json();
}).then(data => {
  if (data.version !== 2 || !Array.isArray(data.events) || !Array.isArray(data.sources)) throw Error('Unexpected catalog');
  catalog = data;
  renderSources();
  render();
}).catch(() => {
  get('freshness').textContent = 'The catalog could not load. Please try again shortly.';
  get('freshness').classList.add('warning');
  box.replaceChildren(node('p', 'Event information is temporarily unavailable. Please check your organizer directly.', 'empty'));
});
