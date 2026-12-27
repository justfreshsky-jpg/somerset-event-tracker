(function (root) {
  // Reviewed venue towns, not a distance boundary or a claim of complete coverage.
  const centralTowns = new Set(['Carteret', 'Jamesburg', 'Parlin', 'South River', 'Metuchen', 'Hamilton Township', 'Basking Ridge', 'Plainfield', 'Somerset', 'Franklin Township', 'New Brunswick', 'North Brunswick',
    'Piscataway', 'East Brunswick', 'South Brunswick', 'South Brunswick Township', 'Monmouth Junction',
    'Woodbridge Township', 'Fords', 'Edison', 'Bridgewater', 'Somerville', 'Hillsborough', 'Princeton',
    'Trenton', 'Lawrenceville', 'Hamilton', 'West Windsor', 'West Windsor Township', 'Princeton Junction',
    'East Windsor', 'East Windsor Township', 'Freehold', 'Marlboro', 'Middletown',
    'Ewing', 'Lawrence Township', 'Mercerville', 'Old Bridge Township', 'Old Bridge', 'Sayreville', 'Perth Amboy', 'Flemington', 'Toms River', 'Jackson']);
  const isCentral = event => event.state === 'NJ' && centralTowns.has(event.city);
  const relevant = event => ['regional', 'national', 'online'].includes(event.kind) || isCentral(event);

  function ageHours(source, now) {
    const checked = Date.parse(source?.last_success);
    return Number.isFinite(checked) ? (now.getTime() - checked) / 3600000 : Infinity;
  }

  function searchText(value) {
    return String(value || '').toLocaleLowerCase('en-US').normalize('NFKD').replace(/\p{M}/gu, '').replace(/ـ/g, '').replace(/ı/g, 'i').replace(/ی/g, 'ي').replace(/ک/g, 'ك');
  }
  const aliases = {'Islamic Society of Central Jersey':'ISCJ', 'Muslim Center of Middlesex County':'MCMC', 'Muslim Center of Greater Princeton':'MCGP', 'Islamic Center of East Brunswick':'ICEB', 'Muslim Community of New Jersey':'MCNJ', 'New Brunswick Islamic Center':'NBIC', 'Islamic Society of Basking Ridge':'ISBR'};
  const audienceRules = {'Children':/\bchildren|\bkids|middle school|junior/i, 'Youth':/\byouth|\bteen|high school/i, 'Women':/\bwomen|\bladies|\bsisters|\bgirls/i, 'Men':/\bmen[’'s]*\b|\bbrothers|\bboys/i, 'Families':/\bfamil(?:y|ies)\b/i, 'Seniors':/\bseniors?\b/i};
  function audiences(event) { const found=Object.keys(audienceRules).filter(k=>audienceRules[k].test(event.title)); return found.length?found:['Not specified']; }
  function scheduleKind(event) { return /regular schedule|schedule projection/i.test(event.note || '') ? 'Regular schedule — confirm date' : 'Published date'; }
  function correctionUrl(event) {
    return 'mailto:corrections@ummahnear.com?subject='+encodeURIComponent('Event correction: '+event.title)+'&body='+encodeURIComponent('Public event: '+event.title+'\nDate: '+event.start+'\nSource: '+event.url+'\n\nWhat needs correcting?\nPlease include an official source link. Do not include private family or school information.');
  }

  // Older directory bookmarks use the source ID. Join only reviewed keys,
  // never similar names or locations. Keep existing bookmarks usable.
  function savedOrganizer(id) {
    const aliases = {'mcgp-events':'mcgp', 'mcnj-website':'mcnj', 'alwali-events':'alwali'};
    return Object.hasOwn(aliases,id) ? aliases[id] : id;
  }

  function visibleEvents(events, sources, options) {
    const {mode, now = new Date()} = options;
    const nearby = options.area === 'nearby' && ['central','jummah'].includes(mode);
    const location = typeof Nearby !== 'undefined' ? Nearby : (typeof require === 'function' ? require('./location.js') : null);
    const query = searchText(options.query).trim();
    const days = Number(options.days);
    const byId = new Map(sources.map(source => [source.id, source]));
    const localDates = new Map();
    const selected = options.area === 'saved' && ['central','jummah'].includes(mode);
    const distance = event => nearby && location && event.kind !== 'online'
      ? location.miles(options.center,event.coords) : Infinity;
    return events.filter(event => {
      if (!localDates.has(event.tz)) localDates.set(event.tz, new Intl.DateTimeFormat('en-CA', {
        timeZone: event.tz, year: 'numeric', month: '2-digit', day: '2-digit'
      }).format(now));
      const today = localDates.get(event.tz);
      if (selected) {
        if (!options.savedId || event.organizer_id !== savedOrganizer(options.savedId) || !['local','online','jummah'].includes(event.kind)) return false;
      } else if (nearby && event.kind !== 'online') {
        if (!location || !location.validCoords(options.center) || location.miles(options.center,event.coords) > location.radius(options.radius) + 1e-9) return false;
      } else if (!relevant(event)) return false;
      if (options.format === 'online' && event.kind !== 'online' || options.format === 'in-person' && event.kind === 'online') return false;
      const haystack=searchText([event.title, event.note, event.translations?.[options.language]?.title, event.translations?.[options.language]?.note, event.organizer, aliases[event.organizer], event.source_id, event.venue, event.city, event.state].filter(Boolean).join(' '));
      if (query && !query.split(/\s+/).every(word=>haystack.includes(word))) return false;
      if (options.town && options.town !== 'all' && event.city !== options.town) return false;
      if (options.audience && options.audience !== 'all' && !audiences(event).includes(options.audience)) return false;
      if (options.days === 'weekend') {
        // Friday through Sunday, inclusive, using each venue's local date.
        const sunday = new Date(today + 'T12:00:00Z');
        sunday.setUTCDate(sunday.getUTCDate() + (7 - sunday.getUTCDay()) % 7);
        if (event.start > sunday.toISOString().slice(0,10)) return false;
        sunday.setUTCDate(sunday.getUTCDate() - 2);
        if (event.end < sunday.toISOString().slice(0,10)) return false;
      }
      if ([1, 7, 30].includes(days)) {
        const last = new Date(today + 'T12:00:00Z');
        last.setUTCDate(last.getUTCDate() + days - 1);
        if (event.start > last.toISOString().slice(0, 10)) return false;
      }
      if (event.end < today || ['cancelled', 'postponed'].includes(event.status)) return false;
      if (event.expires_at || event.source_id === 'daily-discovery') {
        const checked = Date.parse(event.checked), expiry = Date.parse(event.expires_at);
        if (!Number.isFinite(checked) || !Number.isFinite(expiry) || checked > now.getTime() ||
            expiry <= now.getTime() || expiry > checked + 7 * 86400000) return false;
      }
      if (event.validUntil && event.validUntil < today) return false;
      if (event.kind === 'jummah') {
        if (mode !== 'jummah' || !event.validUntil || !event.time?.trim() || !/^https:\/\//.test(event.url || '') || !Number.isFinite(ageHours(byId.get(event.source_id), now)) || ageHours(byId.get(event.source_id), now) < 0 || ageHours(byId.get(event.source_id), now) > 168) return false;
      } else if (mode === 'jummah') return false;
      if (mode === 'online') return event.kind === 'online';
      if (mode === 'national') return ['regional', 'national'].includes(event.kind);
      if (mode === 'all') return true;
      if (event.kind === 'online') return mode === 'central';
      return selected || nearby || (isCentral(event) && !['regional', 'national'].includes(event.kind));
    }).sort((a, b) => distance(a) - distance(b) || a.start.localeCompare(b.start) || a.title.localeCompare(b.title));
  }

  function organizerKey(event) {
    const name = event.organizer.split(' · ')[0];
    const aliases = {'MCNJ': 'Muslim Community of New Jersey', 'MCMC': 'Muslim Center of Middlesex County'};
    if (event.source_id === 'community-discovery') return event.venue.includes('1000 Hoes') ? aliases.MCMC : aliases.MCNJ;
    return aliases[name] || name;
  }
  const typeRules = {
    'Family & Youth': /family|youth|kids|children|mommy|tutor|junior/i,
    'Education': /\bclass(?:es)?\b|lecture|quran|qur.an|reading|writing|book|workshop|study|fiqh|hadith|learning/i,
    'Culture & Social': /social|chai|suhba|meetup|breakfast|game|cocoa|gathering/i,
    'Festivals': /festival|bazaar|eid|celebration/i,
    'Sports & Wellness': /sport|soccer|pilates|martial|fitness|wellness|ping pong|taekwondo/i,
    'Community Service': /volunteer|fundrais|charity|food pantry|service|banquet/i
  };
  function eventTypes(event) {
    const matches = Object.keys(typeRules).filter(key => typeRules[key].test(event.title));
    return matches.length ? matches : ['Other programs'];
  }
  function groupPrograms(events) {
    const groups = new Map();
    for (const event of events) {
      const key = JSON.stringify([organizerKey(event), event.title.toLowerCase(), event.venue, event.city, event.state, event.kind, event.tz, scheduleKind(event)]);
      if (!groups.has(key)) groups.set(key, {...event, occurrences: []});
      groups.get(key).occurrences.push(event);
    }
    return [...groups.values()];
  }

  const api = {savedOrganizer, isCentral, relevant, ageHours, visibleEvents, organizerKey, eventTypes, typeRules, groupPrograms, searchText, audiences, audienceRules, scheduleKind, correctionUrl};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Tracker = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
