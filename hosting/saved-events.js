// Save individual dates. Only the current public catalogs can supply card text or links.
(function () {
  const key = 'ummahnear.saved-events.v1';
  const limit = 200;
  function clean(value) {
    const found = new Map();
    if (Array.isArray(value)) for (const item of value) {
      if (typeof item?.id !== 'string' || !/^[\w.-]+:[\w.:-]{1,160}$/.test(item.id) ||
          typeof item.state !== 'string' || !/^(?:[A-Z]{2})?$/.test(item.state)) continue;
      found.set(item.id, {id:item.id, state:item.state});
      if (found.size === limit) break;
    }
    return [...found.values()];
  }

  function reference(event, tracker) {
    return {id:event.id, state:tracker.relevant(event) ? '' : event.state};
  }

  async function load(items, read, now, floor = 0) {
    const groups = new Map(), result = {feeds:[], failed:false};
    for (const {id,state} of clean(items)) {
      if (!groups.has(state)) groups.set(state, new Set());
      groups.get(state).add(id);
    }
    function accept(data,state,revision) {
      const time = Date.parse(data?.generated_at);
      if (data?.version !== 2 || !Number.isFinite(time) || time < floor || time > now.getTime()+300000 ||
          data.generated_at !== revision || !Array.isArray(data.events) || !Array.isArray(data.sources)) throw Error();
      const held = new Set((data.organizer_holds || []).map(row=>row.organizer_id));
      const events = data.events.filter(e=>groups.get(state).has(e.id) && (!state || state===e.state) &&
        !held.has(e.organizer_id) && /^https:\/\//.test(e.url) && ['scheduled','rescheduled'].includes(e.status));
      result.feeds.push({events, sources:data.sources});
    }
    if (!groups.size) return result;
    try {
      const index = await read('catalog-index.json',100000);
      const time = Date.parse(index.generated_at);
      if (index.version !== 1 || !Array.isArray(index.states) || index.states.length > 51 ||
          !(time >= floor && time <= now.getTime()+300000)) throw Error();
      if (groups.has('')) {
        try {
          const base = await read('events.json',8000000);
          // An older index cannot authorize state data after a new base publication.
          if (Date.parse(base.generated_at) > time) return {feeds:[],failed:true};
          accept(base,'',index.generated_at);
        } catch { result.failed = true; }
        groups.delete('');
      }
      const states = groups.keys();
      async function worker() {
        for (const state of states) {
          try {
            const entry = index.states.find(row=>row.state===state);
            if (!entry || entry.url !== 'catalog/us-'+state+'.json' || !/^[a-f0-9]{64}$/.test(entry.sha256)) throw Error();
            accept(await read(entry.url,2000000,entry.sha256),state,index.generated_at);
          } catch { result.failed = true; }
        }
      }
      await Promise.all([worker(),worker(),worker()]);
    } catch { result.failed = true; }
    return result;
  }

  function visible(result, tracker, now) {
    const dates = [];
    for (const {events,sources} of result.feeds) for (const event of events) {
      const options = {now,mode:event.kind==='jummah' ? 'jummah' : 'all'};
      // Reuse the same venue-local validity and Friday timetable rules outside the default area.
      if (!tracker.relevant(event)) Object.assign(options,{
        mode:event.kind==='jummah' ? 'jummah' : 'central',area:'saved',savedId:event.organizer_id
      });
      try {
        if (Number.isFinite(Date.parse(event.expires_at)) && tracker.visibleEvents([event],sources,options).length) dates.push(event);
      } catch { result.failed = true; }
    }
    return dates.sort((a,b)=>a.start.localeCompare(b.start) || a.title.localeCompare(b.title));
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {clean,reference,load,visible};
    return;
  }
  const opener = document.getElementById('saved-events-open');
  const dialog = document.getElementById('saved-events');
  const list = document.getElementById('saved-dates');
  const close = document.getElementById('saved-close');
  const status = document.getElementById('save-status');
  let items = readItems(), sequence = 0, latest, shown = '', temporary = false;
  function readItems() {
    try {
      const rows = (globalThis.ummahListStorage || localStorage).getItem(key);
      return clean(JSON.parse(rows));
    } catch { return []; }
  }
  function has(id) { return items.some(item=>item.id===id); }
  function sync() {
    for (const button of document.querySelectorAll('[data-save-date]')) {
      const active = has(button.dataset.saveDate);
      button.textContent = active ? '✓ '+t('Saved') : t('Save event');
      button.setAttribute('aria-pressed',String(active));
    }
  }
  function store(next, origin) {
    items = next;
    status.textContent = '';
    document.getElementById('saved-notice').textContent = '';
    try {
      const storage = globalThis.ummahListStorage || localStorage;
      if (items.length) storage.setItem(key,JSON.stringify(items));
      else storage.removeItem(key);
      temporary = false;
    } catch {
      temporary = true;
      const note = dialog.open ? document.getElementById('saved-notice') : status;
      note.textContent = t('Changes last only in this tab.');
      if (!dialog.open) origin.after(note);
    }
    sync();
  }
  globalThis.saveDateButton = event => {
    const ref = reference(event,Tracker);
    const button = node('button',has(ref.id) ? '✓ '+t('Saved') : t('Save event'),'save-date');
    button.type = 'button';
    button.dataset.saveDate = ref.id;
    button.setAttribute('aria-description',eventText(event,'title')+' · '+dateText(event.start));
    button.setAttribute('aria-pressed',String(has(ref.id)));
    button.onclick = () => {
      const removing = button.getAttribute('aria-pressed') === 'true';
      if (!temporary) items = readItems();
      if (removing) store(items.filter(i=>i.id!==ref.id),button);
      else if (has(ref.id)) sync();
      else if (items.length < limit && clean([ref]).length) store([...items,ref],button);
      else {
        button.after(status);
        status.textContent = t('Remove a saved date first.');
      }
    };
    return button;
  };
  function draw() {
    if (!dialog.open || !latest) return;
    const rows = visible(latest,Tracker,new Date()).filter(e=>has(e.id));
    const ids = new Set(rows.map(e=>e.id));
    const signature = JSON.stringify([language,...ids]);
    if (shown===signature) return;
    shown = signature;
    const focused = [...list.querySelectorAll('.forget-date')].indexOf(document.activeElement);
    const inside = list.contains(document.activeElement);
    list.replaceChildren();
    if (!items.length) list.append(node('p',t('Choose Save event on a date to see it here.')));
    else if (latest.failed) {
      const retry = node('button',t('Try again'));
      retry.onclick = refresh;
      list.append(node('p',t('Some saved dates could not be checked.')),retry);
      // No automatic removals on failure. Provide an explicit, two-step local cleanup.
      const unavailable = node('details');
      const remove = node('button',t('Remove'));
      remove.onclick = () => {
        store(items.filter(i=>ids.has(i.id)));
        latest.failed = false;
        shown = '';
        draw();
      };
      unavailable.append(node('summary',t('Clear unavailable dates')+' ('+(items.length-ids.size)+')'),remove);
      list.append(unavailable);
    } else if (rows.length < items.length) {
      const clear = node('button',t('Clear unavailable dates'));
      clear.onclick = () => { store(items.filter(i=>ids.has(i.id))); shown=''; draw(); };
      list.append(node('p',t('Some dates are past or no longer listed.')),clear);
    }
    for (const event of rows) {
      const card = node('article','','event');
      card.append(node('p',event.organizer,'mosque-name original'),node('h3',eventText(event,'title'),'original'),eventSchedule(event));
      const place = locationLines(event).join(', ');
      if (place) card.append(node('p',place,'original'));
      if (event.status==='rescheduled') card.append(node('p',t('Rescheduled — confirm the updated details.'),'caution'));
      const link = node('a',t('Event details'));
      link.href = event.url;
      link.rel = 'noreferrer';
      const remove = node('button',t('Remove'),'forget-date');
      remove.setAttribute('aria-description',eventText(event,'title')+' · '+dateText(event.start));
      remove.onclick = () => { store(items.filter(i=>i.id!==event.id)); draw(); };
      card.append(link,remove);
      list.append(card);
    }
    if (inside) {
      const buttons = list.querySelectorAll('.forget-date');
      (buttons[Math.min(focused,buttons.length-1)] || close).focus();
    }
  }
  async function refresh() {
    const request = ++sequence;
    latest = null;
    shown = '';
    if (list.contains(document.activeElement)) close.focus();
    list.replaceChildren(node('p',t('Checking the event catalog…')));
    const result = await load(items,jsonFile,new Date(),Math.max(Date.parse(catalog?.generated_at)||0,nearbyRevision));
    if (request !== sequence || !dialog.open) return;
    latest = result;
    draw();
  }
  opener.hidden = false;
  opener.onclick = () => { dialog.showModal(); refresh(); };
  close.onclick = () => dialog.close();
  dialog.onclose = () => { ++sequence; latest=null; list.replaceChildren(); opener.focus(); };
  function synchronize() {
    if (!temporary) items = readItems();
    sync();
    if (dialog.open) refresh();
  }
  window.addEventListener('storage',e=>{ if (!e.key || e.key===key) synchronize(); });
  window.addEventListener('pageshow',e=>{ if (e.persisted) synchronize(); });
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden && dialog.open) refresh(); });
  setInterval(draw,60000);
})();
