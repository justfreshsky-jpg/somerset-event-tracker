const get = id => document.getElementById(id);
const state = get('state'), city = get('city'), box = get('events');
const cities = new Map();
let center, events, request = 0;
function miles(a,b) {
  const r = Math.PI/180;
  const h = Math.sin((b[0]-a[0])*r/2)**2 + Math.cos(a[0]*r)*Math.cos(b[0]*r)*Math.sin((b[1]-a[1])*r/2)**2;
  return 7917.6 * Math.asin(Math.min(1,Math.sqrt(h)));
}
function node(tag, text) { const n=document.createElement(tag); n.textContent=text; return n; }
function render() {
  if (!events) return;
  box.replaceChildren();
  if (!center) { box.textContent='Select a listed city or use your location.'; return; }
  const today = new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  for (const e of events.filter(e=>e.date>=today && miles(center,e.coords)<=15).sort((a,b)=>a.date.localeCompare(b.date))) {
    const card=node('article',''), link=node('a',e.organizer);
    link.href=e.url; link.rel='noreferrer';
    const date=new Date(e.date+'T12:00:00Z').toLocaleDateString('en-US',{weekday:'short',month:'short',day:'numeric',timeZone:'UTC'});
    card.append(node('small',date+' · '+e.time),node('h3',e.title),node('p',e.city+' · '+miles(center,e.coords).toFixed(1)+' miles'),link);box.append(card);
  }
  if (!box.children.length) box.textContent='No listed events within 15 miles of this location.';
}
function chooseCity() {
  request++; center=cities.get(city.value.trim());
  get('origin').textContent=center?'Within 15 miles of '+city.value+' city center.':'Choose a city from the list.';render();
}
function populate() {
  cities.clear();get('cities').replaceChildren();
  for (const [name,s,lat,lon,id] of places) if(s===state.value) {
    const key=cities.has(name)?name+' ('+id+')':name;
    cities.set(key,[lat,lon]);get('cities').append(new Option(key,key));
  }
  city.value='';chooseCity();
}
for(const s of [...new Set(places.map(p=>p[1]))].sort()) state.add(new Option(s,s));
state.value='NJ';populate();city.value='Somerset';chooseCity();
state.onchange=populate;city.oninput=chooseCity;
get('loc').onclick=()=>{
  const id=++request;
  function fail(){if(id===request){center=null;city.value='';get('origin').textContent='Location unavailable. Choose a city instead.';render();}}
  if(!navigator.geolocation){fail();return;}
  navigator.geolocation.getCurrentPosition(p=>{if(id!==request)return;center=[p.coords.latitude,p.coords.longitude];city.value='';get('origin').textContent='Within 15 miles of your device.';render();},fail,{timeout:10000});
};
fetch('events.json',{cache:'no-cache'}).then(r=>{if(!r.ok)throw Error();return r.json();}).then(data=>{
  events=data.events;get('updated').textContent='Organizer last checked '+new Date(data.checked).toLocaleString()+'.';render();
}).catch(()=>{box.textContent='The event list could not load. Please reload the page.';});
