(function (root) {
  const regions = {};
  for (const [region, states] of Object.entries({
    Northeast: 'CT ME MA NH RI VT NJ NY PA',
    Midwest: 'IN IL MI OH WI IA KS MN MO NE ND SD',
    South: 'DE DC FL GA MD NC SC VA WV AL KY MS TN AR LA OK TX',
    West: 'AZ CO ID MT NV NM UT WY AK CA HI OR WA'
  })) for (const state of states.split(' ')) regions[state] = region;

  function miles(a, b) {
    const r = Math.PI / 180;
    const h = Math.sin((b[0] - a[0]) * r / 2) ** 2
      + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin((b[1] - a[1]) * r / 2) ** 2;
    return 7917.6 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function ageHours(source, now) {
    const checked = Date.parse(source?.last_success);
    return Number.isFinite(checked) ? (now.getTime() - checked) / 3600000 : Infinity;
  }

  function visibleEvents(events, sources, options) {
    const {mode, state, center, now = new Date()} = options;
    const byId = new Map(sources.map(source => [source.id, source]));
    return events.filter(event => {
      const today = new Intl.DateTimeFormat('en-CA', {
        timeZone: event.tz, year: 'numeric', month: '2-digit', day: '2-digit'
      }).format(now);
      if (event.end < today || ['cancelled', 'postponed'].includes(event.status)) return false;
      if (event.validUntil && event.validUntil < today) return false;
      if (event.kind === 'jummah') {
        if (mode !== 'jummah' || !event.validUntil || ageHours(byId.get(event.source_id), now) > 168) return false;
      } else if (mode === 'jummah') return false;
      if (mode === 'online') return event.kind === 'online';
      if (mode === 'national') return event.kind === 'national';
      if (mode === 'all') return true;
      if (event.kind === 'online') return false;
      if (mode === 'state') return event.state === state;
      if (mode === 'region') return regions[event.state] === regions[state];
      return !!center && !!event.coords && miles(center, event.coords) <= 15;
    }).sort((a, b) => a.start.localeCompare(b.start) || a.title.localeCompare(b.title));
  }

  const api = {regions, miles, ageHours, visibleEvents};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Tracker = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
