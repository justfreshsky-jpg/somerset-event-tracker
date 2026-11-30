const get = id => document.getElementById(id);
const mode = {value: 'central'}, box = get('events');
const tabs = [...document.querySelectorAll('[data-mode]')];
function selectMode(value) {
  mode.value = value;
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
    if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
    event.preventDefault();
    const step = (event.key === 'ArrowLeft' ? -1 : 1) * (document.documentElement.dir === 'rtl' ? -1 : 1);
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (tabs.indexOf(tab) + step + tabs.length) % tabs.length;
    selectMode(tabs[index].dataset.mode); tabs[index].focus();
  };
}
let catalog = null, loadFailed = false, shown = 12;

function node(tag, text, className) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (className) item.className = className;
  if (className?.split(' ').includes('original')) item.dir = 'auto';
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
  const titles = {central: t('Around Central Jersey'),
    national: t('ISNA & ICNA gatherings'), online: t('Join online'), jummah: t('Central Jersey Jummah'), all: t('All listings for our community')};
  const notes = {central: t('Selected mosque and community events in Central Jersey. No radius needed.'),
    national: t('ISNA & ICNA gatherings open to visitors from Central Jersey.'),
    online: t('Online programs you can join from Central Jersey. Check registration and session times.'),
    jummah: t('Reviewed Central Jersey Friday schedules. Confirm with the mosque.'),
    all: t('Central Jersey, regional trips, national gatherings and online programs. Jummah has its own view.')};
  get('view-title').textContent = titles[mode.value];
  get('view-note').textContent = notes[mode.value];
  const dated = Tracker.visibleEvents(catalog.events, catalog.sources, {mode: mode.value, now, query: get('search').value, days: get('period').value, language, town:get('town').value, audience:get('audience').value});
  const events = Tracker.groupPrograms(dated.filter(event =>
    (get('event-type').value === 'all' || Tracker.eventTypes(event).includes(get('event-type').value)) &&
    (get('organizer').value === 'all' || Tracker.organizerKey(event) === get('organizer').value)));

  get('result-count').textContent = events.length + (language === 'ur' ? ' پروگرام' : language === 'ar' ? ' فعالية' : language === 'tr' ? ' etkinlik' : events.length === 1 ? ' program' : ' programs');
  box.replaceChildren();
  get('show-more').hidden = events.length <= shown;
  if (mode.value === 'jummah') {
    const directory = node('details'); directory.append(node('summary', t('Mosque websites and schedules')));
    const query = get('search').value.trim().toLocaleLowerCase();
    for (const mosque of catalog.mosques || []) {
      if (query && ![mosque.name,mosque.city,mosque.address].join(' ').toLocaleLowerCase().includes(query)) continue;
      const p = node('p', mosque.name + ' · ' + mosque.city + ' · ');
      const a = node('a', t('Website and details')); a.href = mosque.url; a.rel = 'noreferrer'; p.append(a); directory.append(p);
    }
    box.append(directory);
  }
  let day = '';
  for (const event of events.slice(0, shown)) {
    if (day !== event.start) { day = event.start; box.append(node('h3', dateText(day), 'day-heading')); }
    const source = catalog.sources.find(item => item.id === event.source_id);
    const verification = {last_success: event.checked || source?.last_success};
    const card = node('article', '', 'event');
    const date = dateText(event.start) + (event.end !== event.start ? ' – ' + dateText(event.end) : '');
    const zone = new Intl.DateTimeFormat('en-US', {timeZone: event.tz, timeZoneName: 'short'})
      .formatToParts(new Date(event.start + 'T12:00:00Z')).find(part => part.type === 'timeZoneName').value;
    card.append(node('p', date + ' · ' + event.time + ' (' + zone + ')', 'when'), node('h3', eventText(event, 'title'), 'original'));
    const where = event.kind === 'online' ? t('Online') : [event.venue, event.city, event.state].filter(Boolean).join(' · ');
    if(event.kind!=='jummah')card.append(node('p', t(Tracker.scheduleKind(event)), 'schedule-label'));
    card.append(node('p', where, 'where original'));
    card.append(node('small', t('Registration, fees and age limits: check the source.'), 'where'));
    if (event.note) {
      const details = node('details');
      details.append(node('summary', t('Before you go')), node('p', eventText(event, 'note'), 'where original'));
      card.append(details);
    }
    if (language !== 'en') {
      const translated = event.translations?.[language];
      card.append(node('small', translated?.title && (!event.note || translated.note)
        ? t('Automatic translation — confirm details with the organizer.')
        : t('Some translations are unavailable. Original text is shown.'), 'where'));
      if (translated) {
        const original = node('details');
        original.append(node('summary', t('Show original text')), node('p', event.title, 'original'));
        if (event.note) original.append(node('p', event.note, 'original'));
        card.append(original);
      }
    }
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
    const correction=node('a',t('Report a correction'),'correction'); correction.href=Tracker.correctionUrl(event); card.append(correction);

    if (event.occurrences.length > 1) {
      const dates = node('details');
      dates.append(node('summary', t('More dates') + ' (' + (event.occurrences.length - 1) + ')'));
      for (const occurrence of event.occurrences.slice(1)) {
        const row = node('p'), occurrenceLink = node('a', dateText(occurrence.start) + ' · ' + occurrence.time);
        occurrenceLink.href = occurrence.url; occurrenceLink.rel = 'noreferrer';
        row.append(occurrenceLink, node('small', ' · ' + checkedText(occurrence.checked)));
        dates.append(row);
      }
      card.append(dates);
    }
    box.append(card);
  }
  if (!events.length) {
    const empty = node('div', '', 'empty');
    empty.append(node('h3', get('search').value.trim() || ['period','town','audience','event-type','organizer'].some(id=>get(id).value!=='all') ? t('No matching events. Try clearing your filters.') : mode.value === 'online' ? t('No verified online listings yet') : t('No current listings in this view')));
    empty.append(node('p', t('Our sources cover selected communities. This does not mean there are no events in your area.')));
    if (mode.value !== 'all') {
      const more = node('button', t('Clear filters'));
      more.type = 'button';
      more.onclick = clearFilters;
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
  renderCoverage();
  const overdue = catalog.sources.filter(source => source.status !== 'ok' ||
    ((source.id !== 'daily-discovery' || source.event_count > 0) && Tracker.ageHours(source, now) > 36));
  const freshness = get('freshness');
  freshness.classList.toggle('warning', !!overdue.length);
  const times = catalog.sources.map(source => Date.parse(source.last_success)).filter(Number.isFinite);
  freshness.textContent = overdue.length
    ? overdue.length + (language === 'ur' ? ' ذرائع کی جانچ' : language === 'ar' ? ' من فحوص المصادر' : language === 'tr' ? ' kaynak kontrolü' : overdue.length === 1 ? ' source check needs' : ' source checks need') + t(' attention. Retained listings show when they were last verified.')
    : t('Organizer checks run daily. ') + (times.length ? t('Latest successful check: ') + new Date(Math.max(...times)).toLocaleString(locale()) + '.' : t('No successful check yet.'));
}

function renderCoverage() {
  const target=get('coverage-list'); target.replaceChildren();
  const coverage=catalog.mosque_source_coverage;
  if(!coverage){target.append(node('p',t('Coverage details unavailable.')));return;}
  target.append(node('p',checkedText(coverage.checked_at)));
  const labels={readable_page:'Readable page; coverage may be incomplete',unavailable:'Could not check',limited_social_access:'Social access limited',script_or_empty_page:'Needs manual review'};
  for(const mosque of coverage.mosques || []) {
    const details=node('details'); details.append(node('summary',mosque.name));
    if(!mosque.official_site_identified)details.append(node('p',t('Official website not identified.')));
    for(const page of mosque.pages || []) {
      const row=node('p'),link=node('a',page.url);link.href=page.url;link.rel='noreferrer';
      row.append(node('span',t(labels[page.status] || 'Needs manual review')+' · '),link);details.append(row);
    }
    target.append(details);
  }
}

function updateFilters() {
  shown = 12;
  if (catalog) {
    const selected = get('organizer').value;
    const scoped = Tracker.visibleEvents(catalog.events, catalog.sources, {mode: mode.value});
    get('organizer').replaceChildren(node('option', t('All organizers')));
    get('organizer').firstChild.value = 'all';
    for (const label of [...new Set(scoped.map(Tracker.organizerKey))].sort()) {
      const option = node('option', label); option.value = label; get('organizer').append(option);
    }
    get('organizer').value = [...get('organizer').options].some(o => o.value === selected) ? selected : 'all';
    get('event-type').disabled = mode.value === 'jummah';
    get('audience').disabled=mode.value==='jummah'; if(mode.value==='jummah')get('audience').value='all';
    get('town').disabled=['national','online'].includes(mode.value);if(get('town').disabled)get('town').value='all';
    get('organizer').disabled = mode.value === 'jummah';
  }
  render();
}
function clearFilters() { get('search').value = ''; get('period').value = 'all'; get('event-type').value = 'all'; get('organizer').value = 'all'; get('town').value='all'; get('audience').value='all'; updateFilters(); }

get('town').onchange=updateFilters; get('audience').onchange=updateFilters;
get('event-type').onchange = updateFilters;
get('organizer').onchange = updateFilters;
get('search').oninput = updateFilters;
get('period').onchange = updateFilters;
get('clear').onclick = clearFilters;
get('show-more').onclick = () => { shown += 12; render(); };

get('language').onchange = () => {
  language = ['en', 'tr', 'ar', 'ur'].includes(get('language').value) ? get('language').value : 'en';
  try { localStorage.setItem('tracker-language', language); } catch {}
  applyLanguage();
  if (catalog) { renderSources(); updateFilters(); }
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
  for(const label of [...new Set(data.events.filter(Tracker.isCentral).map(e=>e.city))].sort()){const option=node('option',label);option.value=label;get('town').append(option);}
  for(const label of [...Object.keys(Tracker.audienceRules),'Not specified']){const option=node('option',label);option.value=label;option.setAttribute('data-i18n','');get('audience').append(option);}
  for (const label of [...Object.keys(Tracker.typeRules), 'Other programs']) {
    const option = node('option', label); option.value = label; option.setAttribute('data-i18n', ''); get('event-type').append(option);
  }
  for (const label of [...new Set(data.events.map(Tracker.organizerKey))].sort()) {
    const option = node('option', label); option.value = label; get('organizer').append(option);
  }
  applyLanguage();
  renderSources();
  updateFilters();
}).catch(() => {
  loadFailed = true;
  renderLoadError();
});
