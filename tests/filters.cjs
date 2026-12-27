const test = require('node:test');
const assert = require('node:assert/strict');
const Tracker = require('../site/filters.js');
const {visibleEvents, ageHours} = Tracker;
const now = new Date('2026-11-29T07:17:00Z');
const source = {id:'example',last_success:now.toISOString(),status:'ok'};
const event = {source_id:'example',title:'Gathering',start:'2026-12-04',end:'2026-12-04',
  state:'NJ',city:'Bridgewater',tz:'America/New_York',kind:'local',coords:null,status:'scheduled'};
const filter = (events,mode='central',sources=[source])=>visibleEvents(events,sources,{mode,now});
test('Central Jersey includes unmapped venues without location permission',()=>assert.equal(filter([event]).length,1));
test('non-Central Jersey local venues are excluded',()=>{
  const trip={...event,city:'Rockaway'};
  assert.equal(filter([trip]).length,0);assert.equal(filter([trip],'all').length,0);
});
test('distant local programs are excluded even from all',()=>assert.equal(filter([{...event,state:'CA'}],'all').length,0));
test('national gatherings can be outside the region',()=>assert.equal(filter([{...event,state:'CA',kind:'national'}],'national').length,1));
test('online events do not need a state or coordinates',()=>{
  const online={...event,kind:'online',state:'',city:''};
  assert.equal(filter([online],'online').length,1);assert.equal(filter([online]).length,1);
});
test('past and cancelled listings disappear',()=>assert.equal(filter([{...event,end:'2026-11-28'},{...event,status:'cancelled'},{...event,status:'postponed'}]).length,0));
test('Friday needs fresh source, expiry, Central Jersey venue and own view',()=>{
 const friday={...event,kind:'jummah',validUntil:'2026-12-04',time:'1 PM',url:'https://example.org/friday'};
 for(const patch of [{time:''},{url:''}])assert.equal(filter([{...friday,...patch}],'jummah').length,0);
 assert.equal(filter([friday]).length,0);assert.equal(filter([friday],'jummah').length,1);
 assert.equal(filter([{...friday,city:'Newark'}],'jummah').length,0);
 assert.equal(filter([friday],'jummah',[{...source,last_success:'2026-11-20T07:00:00Z'}]).length,0);
});
test('age tracks actual source receipt',()=>assert.equal(ageHours({last_success:'2026-11-27T07:17:00Z'},now),48));
test('discovery listings expire even when a build or research run is missed',()=>{
 const found={...event,source_id:'daily-discovery',checked:'2026-11-28T08:00:00Z',expires_at:'2026-12-05T08:00:00Z'};
 assert.equal(filter([found]).length,1);
 assert.equal(filter([{...found,expires_at:now.toISOString()}]).length,0);
 assert.equal(filter([{...found,expires_at:'2026-12-30T08:00:00Z'}]).length,0);
 assert.equal(filter([{...found,checked:'2026-12-01T08:00:00Z'}]).length,0);
 assert.equal(filter([{...found,expires_at:undefined}]).length,0);
});
test('search matches organizer, town and title without widening geographic coverage',()=>{
 const options={mode:'central',now,query:' bridgeWATER '};
 assert.equal(visibleEvents([event],[source],options).length,1);
 assert.equal(visibleEvents([event],[source],{...options,query:'missing'}).length,0);
 assert.equal(visibleEvents([{...event,organizer:'Local mosque'}],[source],{...options,query:'mosque'}).length,1);
 assert.equal(visibleEvents([{...event,state:'CA'}],[source],options).length,0);
});
test('next seven days includes today and six following dates, including ongoing events',()=>{
 const options={mode:'central',now,days:'7'};
 assert.equal(visibleEvents([{...event,start:'2026-12-05',end:'2026-12-05'}],[source],options).length,1);
 assert.equal(visibleEvents([{...event,start:'2026-12-06',end:'2026-12-06'}],[source],options).length,0);
 assert.equal(visibleEvents([{...event,start:'2026-11-28',end:'2026-12-01'}],[source],options).length,1);
});

test('program grouping preserves different venues and occurrence links', () => {
  const T = require('../site/filters.js');
  const base = {organizer:'MCNJ · public community post', title:'Family Night', venue:'Hall', city:'Fords', state:'NJ', kind:'local', tz:'America/New_York'};
  const rows = [{...base,start:'2026-12-01',url:'https://example.org/1'}, {...base,start:'2026-12-08',url:'https://example.org/2'}, {...base,venue:'Park',start:'2026-12-08'}];
  const groups = T.groupPrograms(rows);
  assert.equal(groups.length,2);
  assert.equal(groups[0].occurrences[1].url,'https://example.org/2');
  assert.equal(T.organizerKey(base),'Muslim Community of New Jersey');
  assert.deepEqual(T.eventTypes(base),['Family & Youth']);
  assert.deepEqual(T.eventTypes({...base,title:'Unclassified program'}),['Other programs']);
});

test('search finds selected-language titles and notes as well as originals',()=>{
 const translated={...event,translations:{tr:{title:'Aile buluşması',note:'Kitap getirin.'},ur:{title:'خاندانی اجتماع'}}};
 for (const [language,query] of [['tr','buluşması'],['tr','kitap'],['ur','خاندانی'],['tr','Gathering']]) {
  assert.equal(visibleEvents([translated],[source],{mode:'central',now,language,query}).length,1);
 }
 assert.equal(visibleEvents([translated],[source],{mode:'central',now,language:'en',query:'buluşması'}).length,0);
});

test('mosque acronyms, accents, today and explicit audience narrow results',()=>{
 const e={title:'Sisters Qur’an study',organizer:'Islamic Society of Central Jersey',source_id:'iscj',start:'2026-11-30',end:'2026-11-30',state:'NJ',city:'Monmouth Junction',tz:'America/New_York',kind:'local',status:'scheduled'};
 const options={mode:'central',now:new Date('2026-11-30T15:00:00Z'),query:'ISCJ sisters',days:'1',audience:'Women',town:'Monmouth Junction'};
 assert.equal(Tracker.visibleEvents([e],[],options).length,1);
 assert.equal(Tracker.visibleEvents([e],[],{...options,audience:'Men'}).length,0);
 assert.equal(Tracker.visibleEvents([{...e,start:'2026-12-01',end:'2026-12-01'}],[],options).length,0);
 assert.equal(Tracker.searchText('İSLAMİ Şafii'),Tracker.searchText('islami safii'));
 assert.deepEqual(Tracker.audiences({...e,title:'Open program'}),['Not specified']);
});
test('correction drafts contain only supplied public facts and preserve source links',()=>{
 const e={title:'Quran & reflection',start:'2026-12-01',url:'https://example.org/event?day=1&slot=2',note:'Regular schedule projection'};
 const u=new URL(Tracker.correctionUrl(e));assert.equal(u.protocol,'mailto:');assert(u.searchParams.get('body').includes(e.url));assert.equal(Tracker.scheduleKind(e),'Regular schedule — confirm date');
});


test('description search and Arabic/Urdu keyboard variants preserve other filters',()=>{
 const item={...event,note:'Bring a notebook.',translations:{ar:{title:'قُرْآن كريم'},ur:{title:'بچوں کی کلاس'}}};
 const options={mode:'central',now};
 for(const [language,query] of [['en','notebook'],['tr','notebook'],['ar','قران'],['ar','قــرآن'],['ur','كي كلاس']])
  assert.equal(visibleEvents([item],[source],{...options,language,query}).length,1);
 assert.equal(visibleEvents([{...item,status:'cancelled'}],[source],{...options,query:'notebook'}).length,0);
 assert.equal(visibleEvents([{...item,state:'CA'}],[source],{...options,query:'notebook'}).length,0);
 assert.equal(visibleEvents([item],[source],{...options,query:'missing'}).length,0);
});

test('online attendance ignores radius and missing location but preserves expiry and cancellation',()=>{
 const online={...event,kind:'online',state:'CA',city:'Remote',coords:null,checked:now.toISOString(),expires_at:'2026-12-06T07:17:00Z'};
 for(const center of [null,[40.5,-74.5],[34,-118]]){
  const options={mode:'central',now,area:'nearby',center};
  assert.equal(visibleEvents([online],[source],options).length,1);
  assert.equal(visibleEvents([online],[source],{...options,format:'in-person'}).length,0);
  assert.equal(visibleEvents([online],[source],{...options,format:'online'}).length,1);
  assert.equal(visibleEvents([{...online,status:'cancelled'},{...online,expires_at:now.toISOString()}],[source],options).length,0);
 }
 assert.equal(visibleEvents([event,online],[source],{mode:'central',now,format:'online'}).length,1);
 assert.equal(visibleEvents([event,online],[source],{mode:'central',now,format:'in-person'}).length,1);
 assert.equal(visibleEvents([online],[source],{mode:'jummah',now}).length,0);
});
test('nearby sorts by miles before dates and puts online last',()=>{
 const rows=[{...event,title:'Online',kind:'online'},{...event,title:'Away',coords:[40.2,-74]},
 {...event,title:'Close',coords:[40.01,-74],start:'2026-12-05',end:'2026-12-05'}];
 assert.deepEqual(visibleEvents(rows,[source],{mode:'central',area:'nearby',center:[40,-74],now}).map(e=>e.title),['Close','Away','Online']);
});
