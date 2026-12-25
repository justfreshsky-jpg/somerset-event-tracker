(function(root) {
  const radiusMiles = 30, earthMiles = 3958.7613;
  const validCoords = p => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite) && Math.abs(p[0]) <= 90 && Math.abs(p[1]) <= 180;
  function miles(a,b) {
    if (!validCoords(a) || !validCoords(b)) return Infinity;
    const rad = v => v * Math.PI / 180, dlat = rad(b[0]-a[0]), dlon = rad(b[1]-a[1]);
    const h = Math.sin(dlat/2)**2 + Math.cos(rad(a[0]))*Math.cos(rad(b[0]))*Math.sin(dlon/2)**2;
    return 2*earthMiles*Math.asin(Math.sqrt(Math.min(1, Math.max(0,h))));
  }
  const radius = value => [20, 30, 50].includes(Number(value)) ? Number(value) : radiusMiles;
  function intersects(center, bounds, distance) {
    if (!validCoords(center) || !Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(Number.isFinite)) return false;
    const lat = radius(distance) / earthMiles * 180 / Math.PI;
    const lon = lat / Math.max(0.01, Math.cos((Math.abs(center[0])+lat)*Math.PI/180));
    return bounds[2] >= center[0]-lat && bounds[0] <= center[0]+lat && [-360,0,360].some(shift => bounds[3]+shift >= center[1]-lon && bounds[1]+shift <= center[1]+lon);
  }
  const fold = text => String(text).normalize('NFKD').replace(/[\u0300-\u036f.]/g,'').toLowerCase().replace(/\s+/g,' ').trim();
  function lookup(data, input) {
    const query = fold(input).replace(/[٠-٩۰-۹]/g, digit => String(digit.charCodeAt(0) & 15)).replace(/،/g, ',');
    const zip = query.match(/^(\d{5})(?:-\d{4})?$/)?.[1];
    if (zip) return validCoords(data.zips[zip]) ? [{label:zip, coords:data.zips[zip]}] : [];
    if (query.length < 2) return [];
    const parts = query.split(',').map(part => part.trim());
    if (parts.length > 2) return [];
    let city = parts[0], state;
    if (parts.length === 2) {
      state = stateCodes.get(parts[1]);
      if (!state) return [];
    } else if (!data.cities.some(row => fold(row[0]) === city)) {
      for (const [suffix, code] of stateCodes) {
        if (city.endsWith(' ' + suffix)) {
          city = city.slice(0, -suffix.length).trim();
          state = code;
          break;
        }
      }
    }
    return data.cities.filter(row => fold(row[0]) === city && (!state || row[1] === state))
      .map(row => ({label:row[0]+', '+row[1], coords:row.slice(2)}));
  }
  const states = {AL:'Alabama',AK:'Alaska',AZ:'Arizona',AR:'Arkansas',CA:'California',CO:'Colorado',CT:'Connecticut',DE:'Delaware',DC:'District of Columbia',FL:'Florida',GA:'Georgia',HI:'Hawaii',ID:'Idaho',IL:'Illinois',IN:'Indiana',IA:'Iowa',KS:'Kansas',KY:'Kentucky',LA:'Louisiana',ME:'Maine',MD:'Maryland',MA:'Massachusetts',MI:'Michigan',MN:'Minnesota',MS:'Mississippi',MO:'Missouri',MT:'Montana',NE:'Nebraska',NV:'Nevada',NH:'New Hampshire',NJ:'New Jersey',NM:'New Mexico',NY:'New York',NC:'North Carolina',ND:'North Dakota',OH:'Ohio',OK:'Oklahoma',OR:'Oregon',PA:'Pennsylvania',RI:'Rhode Island',SC:'South Carolina',SD:'South Dakota',TN:'Tennessee',TX:'Texas',UT:'Utah',VT:'Vermont',VA:'Virginia',WA:'Washington',WV:'West Virginia',WI:'Wisconsin',WY:'Wyoming'};
  const stateCodes = new Map(Object.entries(states).flatMap(([code, name]) => [[fold(name), code], [fold(code), code]]));
  function nearestCity(data, coords) {
    if (!validCoords(coords)) return null;
    let closest = null, distance = 20;
    for (const row of data.cities) {
      if (!states[row[1]]) continue;
      const candidate = miles(coords, row.slice(2));
      if (candidate < distance) {
        distance = candidate;
        closest = {label: row[0] + ', ' + states[row[1]]};
      }
    }
    return closest;
  }
  // Every state with listings has an entry. Validate the whole index before
  // treating an omitted state as empty or advancing the active revision.
  function validIndex(index) {
    return index?.version === 1 && Array.isArray(index.states) && index.states.length <= 51 &&
      index.states.every(row => typeof row?.state === 'string' && Object.hasOwn(states,row.state) &&
        row.url === 'catalog/us-' + row.state + '.json' && /^[a-f0-9]{64}$/.test(row.sha256)) &&
      new Set(index.states.map(row => row.state)).size === index.states.length;
  }
  const api = {validIndex, states, radius, radiusMiles, earthMiles, validCoords, miles, intersects, lookup, nearestCity};
  if (typeof module !== 'undefined' && module.exports) module.exports=api; else root.Nearby=api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
