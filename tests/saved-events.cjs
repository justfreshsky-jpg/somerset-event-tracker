const test=require('node:test'), assert=require('node:assert/strict');
const Tracker=require('../site/filters.js');
const {clean,reference,load,visible}=require('../hosting/saved-events.js');
const now=new Date('2026-12-20T16:00Z'), generated_at='2026-12-20T10:00Z';
const event={id:'site:abc123',source_id:'site',organizer_id:'a',title:'Test',kind:'local',status:'scheduled',
  start:'2026-12-21',end:'2026-12-21',city:'Somerset',state:'NJ',tz:'America/New_York',checked:generated_at,
  expires_at:'2026-12-22T05:00Z',url:'https://example.org/'};
const other={...event,city:'Reno',state:'NV',id:'site:abc456'};
const feed=(...events)=>({version:2,generated_at,events,sources:[{id:'site',last_success:generated_at}]});
const index={version:1,generated_at,states:[{state:'NV',url:'catalog/us-NV.json',sha256:'a'.repeat(64)}]};
test('store minimal references only, reject injected paths and duplicates',()=>{
  assert.deepEqual(reference(event,Tracker),{id:event.id,state:''});
  assert.deepEqual(reference(other,Tracker),{id:other.id,state:'NV'});
  assert.deepEqual(clean([event,event,{id:event.id,state:'../'},null,{id:'https://example.org'}]),[{id:event.id,state:'NJ'}]);
  assert.deepEqual(clean({}),[]);
});
test('fresh cross-state lookup requests only fixed public files and pinned state hashes',async()=>{
 const requests=[];
 const result=await load([event,other].map(e=>reference(e,Tracker)),async (path,limit,hash)=>{
   requests.push([path,hash]);return {'events.json':feed(event),'catalog-index.json':index,'catalog/us-NV.json':feed(other)}[path];
 },now);
 assert.deepEqual(requests,[['catalog-index.json',undefined],['events.json',undefined],['catalog/us-NV.json','a'.repeat(64)]]);
 assert.deepEqual(visible(result,Tracker,now),[event,other]);
 assert.deepEqual(visible(result,Tracker,new Date(event.expires_at)),[]);
});
test('stale shards and unavailable files never supply cards or discard successful reads',async()=>{
 for(const broken of [undefined,{...feed(other),generated_at:'2026-12-19T08:00Z'}]){
  const result=await load([event,other].map(e=>reference(e,Tracker)),async path=>path==='events.json'?feed(event):path==='catalog-index.json'?index:broken,now);
  assert.ok(result.failed);assert.deepEqual(visible(result,Tracker,now),[event]);
 }
});
test('hold, removal, cancellation, expiry and expired Friday times suppress saved dates',async()=>{
 for(const data of [feed(other),feed({...event,status:'cancelled'}),feed({...event,status:'postponed'}),
   feed({...event,expires_at:generated_at}),feed({...event,url:'javascript:alert(1)'}),
   feed({...event,kind:'jummah',time:'1 PM',validUntil:'2026-12-19'}),{...feed(event),organizer_holds:[{organizer_id:'a'}]}]){
   const result=await load([reference(event,Tracker)],async path=>path==='catalog-index.json'?index:data,now);
   assert.equal(result.failed,false);
   assert.deepEqual(visible(result,Tracker,now),[]);
 }
});

test('a cached rollback never restores a withdrawn date or prompts for cleanup',async()=>{
 const data = await load([reference(event,Tracker)],async path=>path==='catalog-index.json'?index:feed(event),now,Date.parse(generated_at)+1000);
 assert.equal(data.failed,true);
 assert.deepEqual(visible(data,Tracker,now),[]);
});

test('a newer state index cannot be combined with an older base listing',async()=>{
 const data = await load([reference(event,Tracker),reference(other,Tracker)],async path=>
   path==='events.json'?{...feed(event),generated_at:'2026-12-19T08:00Z'}:path==='catalog-index.json'?index:feed(other),now);
 assert.equal(data.failed,true);
 assert.deepEqual(visible(data,Tracker,now),[other]);
});

test('app storage receives only event references and handles removal',()=>{
 const vm=require('node:vm'), fs=require('node:fs');
 const values=new Map();
 const key='ummahnear.saved-events.v1';
 const phone={getItem:k=>values.get(k)||'[]',setItem:(k,s)=>values.set(k,s),removeItem:k=>values.delete(k)};
 const context={ummahListStorage:phone,Tracker,t:s=>s,eventText:e=>e.title,dateText:s=>s,
   node:()=>({dataset:{},setAttribute(k,v){this[k]=v;},getAttribute(k){return this[k];},after(){}}),
   document:{getElementById:()=>({}),querySelectorAll:()=>[],addEventListener(){}},window:{addEventListener(){}},setInterval(){}};
 const source=fs.readFileSync('hosting/saved-events.js','utf8');
 vm.runInNewContext(source,context);
 context.saveDateButton(event).onclick();
 assert.equal(values.get(key),JSON.stringify([{id:event.id,state:''}]));
 vm.runInNewContext(source,context);
 const button=context.saveDateButton(event);
 assert.equal(button.getAttribute('aria-pressed'),'true');
 button.onclick();
 assert.equal(values.has(key),false);
});

test('an omitted state means no listings, but a broken state table is never proof of removal',async()=>{
 const items=[reference(other,Tracker)];
 const read=states=>load(items,async path=>{
   assert.equal(path,'catalog-index.json');
   return {...index,states};
 },now);
 const empty=await read([]);
 assert.equal(empty.failed,false);
 assert.deepEqual(visible(empty,Tracker,now),[]);
 for(const bad of [[{}],[{...index.states[0],url:'../events.json'}],[...index.states,...index.states]])
   assert.equal((await read(bad)).failed,true);
});
