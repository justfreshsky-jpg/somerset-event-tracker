const test=require('node:test'),assert=require('node:assert/strict');
const {visibleEvents}=require('../site/filters.js');
const base={mode:'central',days:'weekend',now:new Date('2026-12-10T18:00:00Z')};
const row=(date, props={})=>({kind:'local',start:date,end:date,organizer:'Fixture',title:'Gathering',state:'NJ',city:'Somerset',tz:'America/New_York',...props});
test('weekend includes Friday through Sunday, including sessions continuing into Friday',()=>{
 const events=['10','11','12','13','14'].map(d=>row('2026-12-'+d));
 events.push(row('2026-12-10',{end:'2026-12-11'}));
 assert.deepEqual(visibleEvents(events,[],base).map(e=>e.start.slice(-2)),['10','11','12','13']);
 assert.deepEqual(visibleEvents(events,[],{...base,now:new Date('2026-12-14T03:00:00Z')}).map(e=>e.start.slice(-2)),['13']);
 assert.equal(visibleEvents(events,[],{...base,now:new Date('2026-12-14T06:00:00Z')}).length,0);
});
test('saved mosque scope needs the exact ID and respects cancellation, expiry and Friday separation',()=>{
 const session=row('2026-12-11',{state:'TX',city:'Dallas',organizer_id:'one'});
 const source={id:'fixture',last_success:'2026-12-10T12:00:00Z'};
 const fri={...session,kind:'jummah',url:'https://fixture.org/friday',time:'12 PM',source_id:source.id,validUntil:'2026-12-11'};
 const events=[session,{...session,organizer_id:'two'},{...session,status:'cancelled'},fri,
  {...session,expires_at:'2026-12-10T13:00:00Z',checked:'2026-12-10T12:00:00Z'}];
 const scope={...base,area:'saved',savedId:'one'};
 assert.deepEqual(visibleEvents(events,[source],scope),[session]);
 assert.deepEqual(visibleEvents(events,[source],{...scope,mode:'jummah'}),[fri]);
 assert.deepEqual(visibleEvents(events,[source],{...scope,savedId:null}),[]);
 const national={...session,kind:'national',organizer_id:'two'};
 assert.deepEqual(visibleEvents([national],[],{...scope,mode:'national'}),[national]);
});
test('existing local bookmarks join only their own canonical organizer',()=>{
 const registry=require('../data/mosque-affiliations.json').mosques;
 const {savedOrganizer}=require('../site/filters.js');
 for(const id of ['mcgp-events','mcnj-website','alwali-events']){
   const profile=registry.find(p=>p.source_ids.includes(id));
   assert.equal(savedOrganizer(id),profile.id);
   const event=row('2026-12-11',{organizer_id:profile.id});
   assert.deepEqual(visibleEvents([event],[],{...base,area:'saved',savedId:id}),[event]);
   assert.deepEqual(visibleEvents([event],[],{...base,area:'saved',savedId:id+'-2'}),[]);
 }
});
