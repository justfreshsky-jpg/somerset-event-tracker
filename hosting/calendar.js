// Build a single occurrence locally. Never invent a start time for a published date.
(function (root) {
  const compact = date => date.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
  const text = value => String(value || '').replace(/\\/g, '\\\\')
    .replace(/[\r\n]+/g, '\\n').replace(/[,;]/g, char => '\\' + char);

  function fold(line) {
    const encoder = new TextEncoder();
    let result = '', length = 0;
    for (const char of line) {
      const bytes = encoder.encode(char).length;
      if (length + bytes > 75) { result += '\r\n '; length = 1; }
      result += char;
      length += bytes;
    }
    return result;
  }

  function instant(date, hour, minute, period, zone) {
    if (hour < 1 || hour > 12 || minute > 59 || !zone) return null;
    const local = date + 'T' + String(hour % 12 + (period === 'PM' ? 12 : 0)).padStart(2, '0') +
      ':' + String(minute).padStart(2, '0') + ':00';
    const wall = Date.parse(local + 'Z');
    const format = new Intl.DateTimeFormat('sv-SE', {timeZone:zone, year:'numeric',
      month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'});
    const localText = ms => format.format(ms).replace(' ', 'T');
    // Offsets on both sides of a clock change detect nonexistent or ambiguous local times.
    const matches = new Set();
    for (const delta of [-86400000, 86400000]) {
      const probe = wall + delta;
      const candidate = wall - (Date.parse(localText(probe) + 'Z') - probe);
      if (localText(candidate) === local) matches.add(candidate);
    }
    return matches.size === 1 ? new Date([...matches][0]) : null;
  }

  function timed(event) {
    if (event.start !== event.end) return null;
    const m = String(event.time).toUpperCase().match(/^(\d{1,2})(?::(\d{2}))?\s*(AM|PM)?(?:\s*[-–]\s*(\d{1,2})(?::(\d{2}))?\s*(AM|PM))?(?:\s*— CONFIRM END TIME)?$/);
    if (!m || !(m[3] || m[6])) return null;
    try {
      const start = instant(event.start, +m[1], +(m[2] || 0), m[3] || m[6], event.tz);
      const end = m[4] && instant(event.end, +m[4], +(m[5] || 0), m[6], event.tz);
      if (!start || (m[4] && (!end || end <= start))) return null;
      return {start, end};
    } catch { return null; }
  }

  function calendar(event, title, address, now = new Date()) {
    const validDate = s => /^\d{4}-\d{2}-\d{2}$/.test(s) && Number.isFinite(Date.parse(s)) &&
      new Date(s).toISOString().startsWith(s + 'T');
    if (!event.id || !/^https:\/\/[^\s]+$/i.test(event.url) ||
        !validDate(event.start) || !validDate(event.end) || event.end < event.start ||
        !['scheduled','rescheduled'].includes(event.status) ||
        !(Date.parse(event.expires_at) > now && Date.parse(event.verified_at) <= now)) return null;
    const clock = timed(event);
    const lines = ['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//UmmahNear//Events//EN','BEGIN:VEVENT',
      'UID:' + text(event.id) + '@ummahnear.com','DTSTAMP:' + compact(now)];
    if (clock) {
      lines.push('DTSTART:' + compact(clock.start));
      if (clock.end) lines.push('DTEND:' + compact(clock.end));
    } else {
      lines.push('DTSTART;VALUE=DATE:' + event.start.replaceAll('-', ''),
        'DTEND;VALUE=DATE:' + compact(new Date(Date.parse(event.end) + 86400000)).slice(0, 8),
        'TRANSP:TRANSPARENT');
    }
    lines.push('SUMMARY:' + text(title), 'LOCATION:' + text(address),
      'DESCRIPTION:' + text([event.organizer, event.time, event.note, event.url].filter(Boolean).join('\n')),
      'URL:' + event.url, 'END:VEVENT','END:VCALENDAR');
    const start = clock ? clock.start.getTime() : Date.parse(event.start);
    const end = clock ? clock.end?.getTime() || start : Date.parse(event.end) + 86400000;
    const draft = {title, address, start, end, allDay:!clock,
      notes:[event.organizer,event.time,event.url].filter(Boolean).join('\n')};
    const stamp = ms => compact(new Date(ms)).slice(0,clock ? 16 : 8);
    const google = new URL('https://calendar.google.com/calendar/render');
    google.search = new URLSearchParams({action:'TEMPLATE',text:title,location:address,
      details:draft.notes, dates:stamp(start)+'/'+stamp(end)});
    return {dateOnly:!clock, draft, google:google.href, data:lines.map(fold).join('\r\n') + '\r\n'};
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = calendar;
  else root.eventCalendar = calendar;
})(globalThis);
