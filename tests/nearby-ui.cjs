const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {webcrypto}=require('node:crypto');
function page(navigator={},fetch=()=>new Promise(()=>{})) {
 const elements=new Map();let focused='';
 const get=id=>{if(!elements.has(id))elements.set(id,{value:'',textContent:'',hidden:false,focus(){focused=id;},setAttribute(){},replaceChildren(){},append(){}});return elements.get(id);};
 const context=vm.createContext({document:{getElementById:get,querySelectorAll:()=>[]},navigator,fetch,crypto:webcrypto,TextDecoder,Nearby:require('../site/location.js'),t:s=>s,language:'en',localStorage:{setItem(){throw Error('Location must not be persisted');}}});
 vm.runInContext(fs.readFileSync('site/app.js','utf8'),context);
 return {context,get,focused:()=>focused,run:s=>vm.runInContext(s,context)};
}
test('denied geolocation gives manual fallback without location storage',()=>{
 const p=page({geolocation:{getCurrentPosition(ok,fail){fail({code:1});}}});
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 assert.match(p.get('location-status').textContent,/Location unavailable/);assert.equal(p.focused(),'location-input');
 assert.equal(p.run('area.center'),null);
});
test('late location response cannot replace a later location choice or Central Jersey reset',()=>{
 let success;const p=page({geolocation:{getCurrentPosition(ok){success=ok;}}});
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 p.get('area').value='central';p.get('area').onchange();success({coords:{latitude:40,longitude:-74,accuracy:50}});
 assert.equal(p.run('area.center'),null);assert.equal(p.run('area.value'),'central');
});
test('nearby shards require exact same-site paths and digest before publication',async()=>{
 const body=JSON.stringify({version:2,generated_at:'2026-12-01T12:00:00Z',events:[{id:'new'}],sources:[]});
 const hash=Buffer.from(await webcrypto.subtle.digest('SHA-256',Buffer.from(body))).toString('hex');
 for(const wrong of [false,true]) {
  const requested=[];
  const fetch=async url=>{requested.push(url);if(url==='events.json')return new Promise(()=>{});const text=url==='catalog-index.json'?JSON.stringify({version:1,generated_at:'2026-12-01T12:00:00Z',states:[{state:'NJ',url:'catalog/us-NJ.json',sha256:wrong?'0'.repeat(64):hash,bounds:[39,-75,41,-73]}]}):body;return {ok:true,arrayBuffer:async()=>new TextEncoder().encode(text).buffer,json:async()=>({version:2,events:[],sources:[]})};};
  const p=page({},fetch);
  p.run("catalog={generated_at:'2026-12-01T12:00:00Z',events:[{id:'removed',state:'NJ'},{id:'online',state:'NJ',kind:'online'}],sources:[]};area.value='nearby';area.center=[40,-74];updateFilters=()=>{};");
  await p.run('loadNearby(locationRequest)');
  assert.equal(p.run('catalog.events.length'),2);assert.equal(p.run("catalog.events.some(event=>event.id==='removed')"),wrong);assert.equal(p.run("catalog.events.some(event=>event.id==='online')"),true);assert.equal(p.run('nearbyPartial'),wrong);
  assert.ok(requested.every(url=>!url.includes('?')&&!url.includes('40')));
 }
});
test('unapproved shard path never becomes a network request',async()=>{
 const requested=[];
 const fetch=async url=>{
  requested.push(url);if(url==='events.json')return new Promise(()=>{});
  const text=JSON.stringify({version:1,generated_at:'2026-12-01T12:00:00Z',states:[{state:'NJ',url:'https://other.example/catalog.json',sha256:'0'.repeat(64),bounds:[39,-75,41,-73]}]});
  return {ok:true,arrayBuffer:async()=>new TextEncoder().encode(text).buffer};
 };
 const p=page({},fetch);p.run("catalog={generated_at:'2026-12-01T12:00:00Z',events:[],sources:[]};area.value='nearby';area.center=[40,-74];updateFilters=()=>{};");
 await p.run('loadNearby(locationRequest)');
 assert.equal(p.run('nearbyPartial'),true);assert.deepEqual(requested,['events.json','catalog-index.json']);
});

test('an obsolete failed request cannot mark a newer location partial',async()=>{
 let reject;const fetch=url=>url==='events.json'?new Promise(()=>{}):new Promise((resolve,fail)=>{reject=fail;});
 const p=page({},fetch);p.run("catalog={generated_at:'2026-12-01T12:00:00Z',events:[],sources:[]};area.value='nearby';area.center=[40,-74];updateFilters=()=>{};");
 const pending=p.run('loadNearby(locationRequest)');p.run('locationRequest++;nearbyPartial=false;');reject(Error('late failure'));await pending;
 assert.equal(p.run('nearbyPartial'),false);
});

test('failed replacement lookup clears the previous area and results',async()=>{
 const p=page();p.run("area.value='nearby';area.center=[40,-74];locationData={zips:{},cities:[]};");
 p.get('location-input').value='00000';await p.get('location-form').onsubmit({preventDefault(){}});
 assert.equal(p.run('area.center'),null);assert.match(p.get('location-status').textContent,/Location not found/);
});
test('a stale or invalid catalog index cannot replace a newer base catalog',async()=>{
 for(const generated_at of ['2026-11-30T12:00:00Z','invalid']) {
  const requested=[];const fetch=async url=>{requested.push(url);if(url==='events.json')return new Promise(()=>{});const text=JSON.stringify({version:1,generated_at,states:[]});return {ok:true,arrayBuffer:async()=>new TextEncoder().encode(text).buffer};};
  const p=page({},fetch);p.run("catalog={generated_at:'2026-12-01T12:00:00Z',events:[],sources:[]};area.value='nearby';area.center=[40,-74];updateFilters=()=>{};");
  await p.run('loadNearby(locationRequest)');assert.equal(p.run('nearbyPartial'),true);
 }
});
