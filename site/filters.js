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

  function visibleEvents(events, sources, options) {
    const {mode, now = new Date()} = options;
    const query = String(options.query || '').trim().toLocaleLowerCase();
    const days = Number(options.days);
    const byId = new Map(sources.map(source => [source.id, source]));
    return events.filter(event => {
      const today = new Intl.DateTimeFormat('en-CA', {
        timeZone: event.tz, year: 'numeric', month: '2-digit', day: '2-digit'
      }).format(now);
      if (!relevant(event)) return false;
      if (query && ![event.title, event.translations?.[options.language]?.title, event.translations?.[options.language]?.note, event.organizer, event.venue, event.city, event.state].filter(Boolean).join(' ').toLocaleLowerCase().includes(query)) return false;
      if ([7, 30].includes(days)) {
        const last = new Date(today + 'T12:00:00Z');
        last.setUTCDate(last.getUTCDate() + days - 1);
        if (event.start > last.toISOString().slice(0, 10)) return false;
      }
      if (event.end < today || ['cancelled', 'postponed'].includes(event.status)) return false;
      if (event.source_id === 'daily-discovery') {
        const checked = Date.parse(event.checked), expiry = Date.parse(event.expires_at);
        if (!Number.isFinite(checked) || !Number.isFinite(expiry) || checked > now.getTime() ||
            expiry <= now.getTime() || expiry > checked + 7 * 86400000) return false;
      }
      if (event.validUntil && event.validUntil < today) return false;
      if (event.kind === 'jummah') {
        if (mode !== 'jummah' || !event.validUntil || ageHours(byId.get(event.source_id), now) > 168) return false;
      } else if (mode === 'jummah') return false;
      if (mode === 'online') return event.kind === 'online';
      if (mode === 'national') return ['regional', 'national'].includes(event.kind);
      if (mode === 'all') return true;
      if (event.kind === 'online') return false;
      return isCentral(event) && !['regional', 'national'].includes(event.kind);
    }).sort((a, b) => a.start.localeCompare(b.start) || a.title.localeCompare(b.title));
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
      const key = JSON.stringify([organizerKey(event), event.title.toLowerCase(), event.venue, event.city, event.state, event.kind, event.tz]);
      if (!groups.has(key)) groups.set(key, {...event, occurrences: []});
      groups.get(key).occurrences.push(event);
    }
    return [...groups.values()];
  }

  const api = {isCentral, relevant, ageHours, visibleEvents, organizerKey, eventTypes, typeRules, groupPrograms};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Tracker = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
