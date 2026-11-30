const get = id => document.getElementById(id);
const mode = get('mode'), box = get('events');
let catalog = null, loadFailed = false;

function node(tag, text, className) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (className) item.className = className;
  return item;
}

function checkedText(stamp) {
  if (!stamp) return t('No successful check yet');
  return t('Checked ') + new Date(stamp).toLocaleString(locale(), {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
}

function dateText(date) {
  return new Date(date + 'T12:00:00Z').toLocaleDateString(locale(), {weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'});
}

function render() {
  if (!catalog) return;
  const now = new Date();
  const titles = {central: t('Around Central Jersey'), regional: t('Regional trips'),
    national: t('National gatherings'), online: t('Join online'), jummah: t('Central Jersey Jummah'), all: t('All listings for our community')};
  const notes = {central: t('Selected traditional Sunni mosque and community events in Central Jersey. Mosque cards link to directory evidence. No radius needed.'),
    regional: t('Other New Jersey and Mid-Atlantic events worth considering for a trip.'),
    national: t('National gatherings open to visitors from Central Jersey.'),
    online: t('Online programs you can join from Central Jersey. Check registration and session times.'),
    jummah: t('Reviewed Central Jersey Friday schedules. Confirm with the mosque.'),
    all: t('Central Jersey, regional trips, national gatherings and online programs. Jummah has its own view.')};
  get('view-title').textContent = titles[mode.value];
  get('view-note').textContent = notes[mode.value];
  const events = Tracker.visibleEvents(catalog.events, catalog.sources, {mode: mode.value, now});
  get('result-count').textContent = events.length + (language === 'tr' ? ' etkinlik' : events.length === 1 ? ' listing' : ' listings');
  box.replaceChildren();
  for (const event of events) {
    const source = catalog.sources.find(item => item.id === event.source_id);
    const verification = {last_success: event.checked || source?.last_success};
    const card = node('article', '', 'event');
    const date = dateText(event.start) + (event.end !== event.start ? ' – ' + dateText(event.end) : '');
    const zone = new Intl.DateTimeFormat('en-US', {timeZone: event.tz, timeZoneName: 'short'})
      .formatToParts(new Date(event.start + 'T12:00:00Z')).find(part => part.type === 'timeZoneName').value;
    card.append(node('p', date + ' · ' + event.time + ' (' + zone + ')', 'when'), node('h3', event.title));
    const where = event.kind === 'online' ? t('Online') : [event.venue, event.city, event.state].filter(Boolean).join(' · ');
    card.append(node('p', where, 'where'));
    if (event.note) card.append(node('p', event.note, 'where'));
    if (event.status === 'rescheduled') card.append(node('p', t('Rescheduled — confirm the updated details.'), 'caution'));
    if (source?.status !== 'ok') {
      card.append(node('p', t('Latest organizer check unavailable. Confirm before travelling.'), 'caution'));
    } else if (Tracker.ageHours(verification, now) > 36) {
      card.append(node('p', t('This organizer has not been verified recently. Confirm before travelling.'), 'caution'));
    }
    if (event.kind === 'jummah') card.append(node('p', t('For this Friday only. Check the organizer for changes.'), 'where'));
    card.append(node('small', event.organizer + ' · ' + checkedText(verification.last_success), 'verified'));
    const link = node('a', t('View event and organizer details'));
    link.href = event.url;
    link.rel = 'noreferrer';
    card.append(link);
    if (event.affiliation_url) {
      const affiliation = node('a', t(event.affiliation_label || 'Mosque directory evidence'));
      affiliation.href = event.affiliation_url;
      affiliation.rel = 'noreferrer';
      card.append(node('br'), affiliation);
    }
    box.append(card);
  }
  if (!events.length) {
    const empty = node('div', '', 'empty');
    empty.append(node('h3', mode.value === 'online' ? t('No verified online listings yet') : t('No current listings in this view')));
    empty.append(node('p', t('Our sources cover selected communities. This does not mean there are no events in your area.')));
    if (mode.value !== 'all') {
      const more = node('button', t('Browse all verified listings'));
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
    const held = catalog.mosque_scope?.held_for_affiliation_review?.[source.id] || 0;
    if (held) entry.append(node('p', held + t(' listings held pending mosque-affiliation review. This is not a denomination judgment.')));
    if (source.id === 'daily-discovery') {
      entry.append(node('p', source.status !== 'ok'
        ? t('Daily discovery data needs attention. Retained events keep their actual verification dates.')
        : t('Events found through daily website and public social-media research. Each card shows its own verification date; unrechecked listings expire after seven days.')));
      sources.append(entry);
      continue;
    }
    if (source.status !== 'ok') entry.append(node('p', t('Latest check unavailable; any retained listings keep their original verification date.')));
    else if (Tracker.ageHours(source, now) > 36) entry.append(node('p', t('A fresh check is overdue. Confirm details with this organizer.')));
    else entry.append(node('p', t('Organizer checked successfully.')));
    sources.append(entry);
  }
  const overdue = catalog.sources.filter(source => source.status !== 'ok' ||
    ((source.id !== 'daily-discovery' || source.event_count > 0) && Tracker.ageHours(source, now) > 36));
  const freshness = get('freshness');
  freshness.classList.toggle('warning', !!overdue.length);
  const times = catalog.sources.map(source => Date.parse(source.last_success)).filter(Number.isFinite);
  freshness.textContent = overdue.length
    ? overdue.length + (language === 'tr' ? ' kaynak kontrolü' : overdue.length === 1 ? ' source check needs' : ' source checks need') + t(' attention. Retained listings show when they were last verified.')
    : t('Organizer checks run daily. ') + (times.length ? t('Latest successful check: ') + new Date(Math.max(...times)).toLocaleString(locale()) + '.' : t('No successful check yet.'));
}

mode.onchange = render;

get('language').onchange = () => {
  language = get('language').value === 'tr' ? 'tr' : 'en';
  try { localStorage.setItem('tracker-language', language); } catch {}
  applyLanguage();
  if (catalog) { renderSources(); render(); }
  else if (loadFailed) renderLoadError();
};

function renderLoadError() {
  get('freshness').textContent = t('The catalog could not load. Please try again shortly.');
  get('freshness').classList.add('warning');
  box.replaceChildren(node('p', t('Event information is temporarily unavailable. Please check your organizer directly.'), 'empty'));
}

fetch('events.json', {cache: 'no-cache'}).then(response => {
  if (!response.ok) throw Error('Catalog unavailable');
  return response.json();
}).then(data => {
  if (data.version !== 2 || !Array.isArray(data.events) || !Array.isArray(data.sources)) throw Error('Unexpected catalog');
  catalog = data;
  renderSources();
  render();
}).catch(() => {
  loadFailed = true;
  renderLoadError();
});
