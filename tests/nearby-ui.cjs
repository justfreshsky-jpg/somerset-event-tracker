const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const {webcrypto}=require('node:crypto');
function page(navigator={},fetch=()=>new Promise(()=>{}),native=false,tabModes=[],storage) {
 const elements=new Map(),timers=new Map(),listeners=new Map();let focused='',timerId=0;
 const document={documentElement:{hasAttribute:()=>false},visibilityState:'visible',activeElement:null,querySelectorAll:q=>q==="[data-mode]"?tabModes.map((mode,i)=>Object.assign(get("tab-"+mode),{dataset:{mode},offsetTop:i*50})):[],addEventListener:(name,fn)=>listeners.set(name,fn)};
 function element(tag='div',id='') {
  return {tagName:tag,id,value:'',textContent:'',hidden:false,children:[],parentNode:null,
   classList:{add(){},remove(){}},setAttribute(){},
   get firstChild(){return this.children[0];},get options(){return this.children;},
   get isConnected(){return Boolean(this.id || this.parentNode?.isConnected);},
   focus(){focused=this.id;document.activeElement=this;},
   contains(other){return other===this || this.children.some(child=>child.contains(other));},
   replaceChildren(...children){
    if(this.contains(document.activeElement) && document.activeElement!==this)document.activeElement=null;
    for(const child of this.children)child.parentNode=null;
    this.children=[];this.append(...children);
   },
   append(...children){for(const child of children){
    if(child.parentNode)child.parentNode.children=child.parentNode.children.filter(item=>item!==child);
    child.parentNode=this;this.children.push(child);
   }},requestSubmit(){return this.onsubmit({preventDefault(){}});}
  };
 }
 const get=id=>{if(!elements.has(id))elements.set(id,element('div',id));return elements.get(id);};
 document.getElementById=get;document.createElement=element;document.body=get('body');
 for(const id of ['period','event-type','organizer','audience'])get(id).value='all';
 const context=vm.createContext({document,window:{addEventListener:(name,fn)=>listeners.set(name,fn)},navigator,fetch,
  setTimeout:(callback,delay)=>{timers.set(++timerId,{callback,delay});return timerId;},clearTimeout:id=>timers.delete(id),
  ...(native?{HTMLGeolocationElement:function(){}}:{}),
  setInterval:callback=>listeners.set('interval',callback),AbortController,crypto:webcrypto,TextDecoder,URL,
  Nearby:require('../site/location.js'),Tracker:require('../site/filters.js'),t:s=>s,language:'en',locale:()=> 'en-US',
  eventText:(event,key)=>event[key],applyLanguage(){},localStorage:storage || {setItem(){throw Error('Location must not be persisted');}}});
 vm.runInContext(fs.readFileSync('site/app.js','utf8'),context);
 return {context,get,document,focused:()=>focused,dispatch:(name,event)=>listeners.get(name)(event),
  timeout:(delay=12000)=>{for(const entry of [...timers.values()])if(entry.delay===delay)entry.callback();},
  run:s=>vm.runInContext(s,context)};
}
const json = value => ({ok:true,arrayBuffer:async()=>new TextEncoder().encode(JSON.stringify(value)).buffer});
const flush = () => new Promise(resolve=>setImmediate(resolve));
test('denied geolocation gives manual fallback without location storage',()=>{
 const p=page({geolocation:{getCurrentPosition(ok,fail){fail({code:1});}}});
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 assert.match(p.get('location-status').textContent,/Location was not shared/);assert.equal(p.focused(),'location-input');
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

// Permission requests must run in the click handler, before any asynchronous work.
test('location click requests permission synchronously and accepts an in-memory position',()=>{
 let called=0,success;const p=page({geolocation:{getCurrentPosition(ok){called++;success=ok;}}});
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 assert.equal(called,1);assert.equal(p.get('use-location').disabled,true);
 success({coords:{latitude:40.5,longitude:-74.5,accuracy:50}});
 assert.equal(p.get('use-location').disabled,false);assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);
 p.timeout();assert.equal(p.run('locationMessage'),'');
});
test('device location shows the nearest city and full state without transmitting coordinates',async()=>{
 const requested=[];
 const p=page({geolocation:{getCurrentPosition(ok){ok({coords:{latitude:40.5,longitude:-74.5,accuracy:50}});}}},async url=>{
  requested.push(url);if(url==='events.json')return new Promise(()=>{});
  assert.equal(url,'location-data.json');return json({cities:[['Somerset','NJ',40.5,-74.5]],zips:{}});
 });
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();await flush();
 assert.match(p.get('location-status').textContent,/Near Somerset, New Jersey/);
 assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);
 assert.deepEqual(requested,['events.json','location-data.json']);
});
test('a delayed city label cannot overwrite a newer manual choice',async()=>{
 let finish;
 const p=page({geolocation:{getCurrentPosition(ok){ok({coords:{latitude:40.5,longitude:-74.5,accuracy:50}});}}},url=>url==='events.json'?new Promise(()=>{}):new Promise(resolve=>{finish=resolve;}));
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 p.run("setCenter([34,-118],'Los Angeles, CA',true,beginLocation(''))");
 finish(json({cities:[['Somerset','NJ',40.5,-74.5]],zips:{}}));await flush();
 assert.match(p.get('location-status').textContent,/Los Angeles, CA/);
 assert.doesNotMatch(p.get('location-status').textContent,/Somerset/);
});
test('city lookup failure preserves the successful device location and nearby filtering',async()=>{
 const p=page({geolocation:{getCurrentPosition(ok){ok({coords:{latitude:40.5,longitude:-74.5,accuracy:50}});}}},url=>url==='events.json'?new Promise(()=>{}):Promise.reject(Error('offline')));
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();await flush();
 assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);
 assert.match(p.get('location-status').textContent,/Within 30 miles.*Your location/);
});
test('unavailable, timeout, unsupported, thrown and invalid positions keep manual entry and retry usable',()=>{
 for(const failure of ['unavailable','timeout','unsupported','throw','invalid']) {
  const geo=failure==='unsupported'?{}:{geolocation:{getCurrentPosition(ok,fail){
   if(failure==='throw')throw Error('Browser unavailable');
   if(failure==='invalid')return ok({coords:{latitude:NaN,longitude:0}});
   fail({code:failure==='timeout'?3:2});
  }}};
  const p=page(geo);p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
  assert.equal(p.get('use-location').disabled,false);assert.equal(p.focused(),'location-input');assert.equal(p.run('area.center'),null);
  assert.match(p.get('location-status').textContent,failure==='timeout'?/took too long/:/Location unavailable/);
 }
});
test('a slow permission decision restores controls and still accepts the visitor grant',()=>{
 let success;const p=page({geolocation:{getCurrentPosition(ok){success=ok;}}});
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();p.timeout();
 assert.equal(p.get('use-location').disabled,false);assert.match(p.get('location-status').textContent,/Still waiting/);
 success({coords:{latitude:40,longitude:-74,accuracy:50}});assert.deepEqual(Array.from(p.run('area.center')),[40,-74]);
 assert.match(p.get('location-status').textContent,/Within 30 miles/);
});
test('manual lookup cancels a pending device request without leaving the location button disabled',async()=>{
 let success;const p=page({geolocation:{getCurrentPosition(ok){success=ok;}}});
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 p.run("locationData={zips:{'08873':[40.5,-74.5]},cities:[]}");p.get('location-input').value='08873';
 await p.get('location-form').onsubmit({preventDefault(){}});success({coords:{latitude:0,longitude:0,accuracy:50}});p.timeout();
 assert.equal(p.get('use-location').disabled,false);assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);
});

test('all JSON reads time out, abort transport and remain retryable',async()=>{
 for(const path of ['events.json','location-data.json','catalog-index.json','catalog/us-NJ.json']) {
  let signal;
  const p=page({},(url,options)=>{if(url===path)signal=options.signal;return new Promise(()=>{});});
  const pending=p.run(`jsonFile('${path}')`);
  p.timeout(15000);
  await assert.rejects(pending,/timed out/);assert.equal(signal.aborted,true);
  await flush();assert.equal(p.get('retry-catalog').hidden,false);assert.equal(p.get('retry-catalog').disabled,false);
 }
});
test('catalog retry recovers after timeout without duplicating an in-flight read',async()=>{
 let requests=0;
 const p=page({},()=>++requests===1?new Promise(()=>{}):Promise.resolve(json({version:2,generated_at:new Date().toISOString(),events:[],sources:[]})));
 p.timeout(15000);await flush();
 // Some browsers blur the focused button when it is disabled.
 Object.defineProperty(p.get('retry-catalog'),'disabled',{set(value){if(value && p.document.activeElement===this)p.document.activeElement=p.document.body;}});
 p.get('retry-catalog').focus();const retry=p.get('retry-catalog').onclick();p.get('retry-catalog').onclick();await retry;
 assert.equal(requests,2);assert.equal(p.get('retry-catalog').hidden,true);assert.equal(p.get('freshness').hidden,true);
 assert.equal(p.focused(),'period');assert.equal(p.get('result-count').textContent,'0 programs');
});
test('location lookup retry reuses manual input and failed shard retry preserves center',async()=>{
 let attempts=0;
 const p=page({},url=>url==='events.json'?new Promise(()=>{}):++attempts===1?Promise.reject(Error('offline')):Promise.resolve(json({zips:{'08873':[40.5,-74.5]},cities:[]})));
 p.get('area').value='nearby';p.get('area').onchange();p.get('location-input').value='08873';
 await p.get('location-form').requestSubmit();assert.equal(p.get('retry-location').hidden,false);
 p.get('retry-location').onclick();await flush();
 assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);assert.equal(p.get('retry-location').hidden,true);
 p.run("nearbyPartial=true;locationRetry='nearby';loadNearby=async request=>{if(request===locationRequest){nearbyPartial=false;locationRetry='';renderLocationStatus();}};renderLocationStatus();");
 p.get('retry-location').onclick();await flush();
 assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);assert.equal(p.get('retry-location').hidden,true);
});
test('national and online tabs do not claim that their results use the radius',()=>{
 const p=page();p.run("area.value='nearby';area.center=[40,-74];locationRetry='nearby';");
 for(const [mode,expected] of [['central','Within 30 miles'],['national','ISNA & ICNA events are nationwide.'],['online','Online events are not limited by location.'],['jummah','Within 30 miles']]) {
  p.run(`mode.value='${mode}';renderLocationStatus()`);
  assert.ok(p.get('location-status').textContent.startsWith(expected));
  assert.equal(p.get('retry-location').hidden,['national','online'].includes(mode));
 }
});
test('expiry lifecycle preserves unchanged card identity and keyboard focus',()=>{
 const p=page();
 p.run(`const NativeDate=Date;let clock=Date.parse('2026-12-02T14:00:00Z');
 Date=class extends NativeDate {constructor(...args){super(...(args.length?args:[clock]));}static now(){return clock;}};
 const fixture={title:'Family night',organizer:'Fixture mosque',venue:'Hall',city:'Somerset',state:'NJ',kind:'local',tz:'America/New_York',source_id:'fixture',url:'https://example.org/event',start:'2026-12-02',end:'2026-12-02',time:'10 AM',checked:'2026-12-02T13:00:00Z',note:'Bring a book.'};
 catalog={events:[{...fixture,id:'one',expires_at:'2026-12-02T14:01:00Z'}, {...fixture,id:'two',title:'Study circle',expires_at:'2026-12-02T15:00:00Z'}],sources:[]};render();`);
 const cards=()=>p.get('events').children.filter(node=>node.tagName==='article');
 assert.equal(cards().length,2);
 const retained=cards()[1],link=retained.children.find(node=>node.tagName==='a');
 link.focus();p.dispatch('interval');assert.equal(cards()[1],retained);
 p.run("clock=Date.parse('2026-12-02T14:02:00Z')");
 p.document.visibilityState='hidden';p.dispatch('interval');assert.equal(cards().length,2);
 p.document.visibilityState='visible';p.dispatch('visibilitychange');assert.equal(cards().length,1);
 assert.equal(cards()[0],retained);assert.equal(p.document.activeElement,link);
 p.run("clock=Date.parse('2026-12-02T15:01:00Z')");p.dispatch('focus');
 assert.equal(cards().length,0);assert.equal(p.document.activeElement,p.get('events'));assert.equal(p.get('result-count').textContent,'0 programs');
});

test('body-read timeout ignores a late response after catalog retry succeeds',async()=>{
 let finishBody,requests=0;
 const p=page({},()=>++requests===1?Promise.resolve({ok:true,arrayBuffer:()=>new Promise(resolve=>{finishBody=resolve;})}):Promise.resolve(json({version:2,generated_at:new Date().toISOString(),events:[],sources:[]})));
 await flush();p.timeout(15000);await flush();
 await p.get('retry-catalog').onclick();assert.equal(p.get('result-count').textContent,'0 programs');
 finishBody(new TextEncoder().encode('{"version":1}').buffer);await flush();
 assert.equal(p.run('catalog.version'),2);assert.equal(p.get('retry-catalog').hidden,true);assert.equal(p.run('loadFailed'),false);
});

test('native location control retries consent and discards results after a manual area change',()=>{
 let reject;
 const p=page({geolocation:{getCurrentPosition(_ok,fail){reject=fail;}}},undefined,true),control=p.get('device-location');
 assert.equal(control.hidden,true);assert.equal(p.get('use-location').hidden,false);
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 reject({code:1});
 assert.equal(control.hidden,false);assert.equal(p.get('use-location').hidden,false);
 control.onclick();
 control.error={code:1};control.onlocation();
 assert.match(p.get('location-status').textContent,/Location was not shared/);
 control.onclick();control.error=null;control.position={coords:{latitude:40,longitude:-74,accuracy:50}};control.onlocation();
 assert.deepEqual(Array.from(p.run('area.center')),[40,-74]);
 assert.equal(control.hidden,true);
 control.onclick();p.get('area').value='central';p.get('area').onchange();control.onlocation();
 assert.equal(p.run('area.center'),null);
});


test('state/city selection uses bundled coordinates, clears old results and ignores late device location',async()=>{
 let success,reads=0;
 const data={cities:[['Somerset','NJ',40.5,-74.5],['New York','NY',40.7,-74]],zips:{}};
 const p=page({geolocation:{getCurrentPosition(ok){success=ok;}}},url=>url==='location-data.json'?(reads++,Promise.resolve(json(data))):new Promise(()=>{}));
 p.get('area').value='nearby';p.get('area').onchange();p.get('use-location').onclick();
 assert.equal(p.get('location-city').disabled,true);
 p.get('location-state').value='NJ';await p.get('location-state').onchange();
 assert.deepEqual(p.get('location-city').options.map(o=>o.value),['','Somerset']);
 p.get('location-city').value='Somerset';p.get('location-city').onchange();
 success({coords:{latitude:0,longitude:0,accuracy:50}});
 assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);assert.equal(p.run('area.approximate'),true);
 assert.match(p.get('location-status').textContent,/Somerset, NJ/);
 await p.get('location-form').requestSubmit();assert.deepEqual(Array.from(p.run('area.center')),[40.5,-74.5]);
 p.get('location-state').value='NY';await p.get('location-state').onchange();
 assert.equal(p.run('area.center'),null);assert.equal(p.get('location-city').value,'');
 assert.deepEqual(p.get('location-city').options.map(o=>o.value),['','New York']);assert.equal(reads,1);
 p.get('area').value='central';p.get('area').onchange();
 assert.equal(p.get('location-state').value,'');assert.equal(p.get('location-city').disabled,true);
});
test('city list failure retries and a state change during loading cannot show obsolete options',async()=>{
 let resolve,reads=0;
 const p=page({},url=>url==='location-data.json'?(++reads===1?Promise.reject(Error('offline')):new Promise(done=>{resolve=done;})):new Promise(()=>{}));
 p.get('area').value='nearby';p.get('area').onchange();p.get('location-state').value='NJ';await p.get('location-state').onchange();
 assert.equal(p.run('locationRetry'),'cities');assert.equal(p.get('location-city').disabled,true);
 p.get('retry-location').onclick();p.get('location-state').value='NY';const later=p.get('location-state').onchange();
 resolve(json({cities:[['Somerset','NJ',40.5,-74.5],['New York','NY',40.7,-74]],zips:{}}));await later;
 assert.equal(reads,2);assert.deepEqual(p.get('location-city').options.map(o=>o.value),['','New York']);
 assert.equal(p.run('locationRetry'),'');assert.equal(p.run('area.center'),null);
});
test('same-name cities are never silently assigned the wrong coordinates',async()=>{
 const p=page();p.run("locationData={cities:[['Aaronsburg','PA',40,-80],['Aaronsburg','PA',41,-77]],zips:{}}");
 p.get('area').value='nearby';p.get('area').onchange();p.get('location-state').value='PA';await p.get('location-state').onchange();
 assert.equal(p.get('location-city').options.length,2);
 p.get('location-city').value='Aaronsburg';p.get('location-city').onchange();
 assert.equal(p.run('area.center'),null);assert.match(p.get('location-status').textContent,/Please use a ZIP/);
});

test('simple cards keep source links and organized addresses without duplicate zones or boilerplate',()=>{
 const p=page();
 p.run(`const RealDate=Date;Date=class extends RealDate {constructor(...args){super(...(args.length?args:['2099-12-02T14:00:00Z']));}static now(){return RealDate.parse('2099-12-02T14:00:00Z');}};catalog={events:[{id:'fixture',title:'Unity Banquet',organizer:'ISNA events',venue:'Hilton, 3050 Bristol St.',city:'Costa Mesa',state:'CA',kind:'national',tz:'America/New_York',source_id:'fixture',url:'https://example.org/event',start:'2099-12-05',end:'2099-12-05',time:'5:30 - 8PM EST',checked:'2099-12-01T13:00:00Z',expires_at:'2099-12-08T13:00:00Z',note:'Check registration and fees.'}],sources:[]};mode.value='national';render();`);
 const card=p.get('events').children.find(node=>node.tagName==='article');assert.ok(card);
 const schedule=card.children.find(node=>node.className==='when');
 assert.equal(schedule.children.at(-1).textContent,'5:30 - 8PM EST');
 assert.ok(!schedule.children.some(node=>node.className==='schedule-label'));
 const address=card.children.find(node=>node.className==='where event-location').children.find(node=>node.tagName==='a');
 assert.equal(address.textContent,'3050 Bristol St., Costa Mesa, CA');
 assert.equal(card.children.find(node=>node.className==='where event-location').children[0].textContent,'Open in Google Maps:');
 const destination=new URL(address.href);assert.equal(destination.origin,'https://www.google.com');assert.equal(destination.searchParams.get('api'),'1');
 assert.equal(destination.searchParams.get('query'),'3050 Bristol St., Costa Mesa, CA');assert.equal(address.rel,'noopener noreferrer');
 assert.deepEqual(card.children.filter(node=>node.tagName==='a').map(node=>node.href),['https://example.org/event']);
 const text=card.children.map(node=>node.textContent).join(' ');
 assert.doesNotMatch(text,/Published date|registration|Checked|correction|\(EST\)/);

 p.get('period').value='7';p.get('audience').value='Families';p.get('clear').onclick();
 assert.equal(p.get('period').value,'all');assert.equal(p.get('audience').value,'all');assert.equal(p.focused(),'period');
});

test('address lines retain source wording without repeating city/state or showing physical addresses online',()=>{
 const p=page();
 for(const [event,expected] of [
  [{venue:'Hilton, 3050 Bristol St. Costa Mesa, CA 92626',city:'Costa Mesa',state:'CA'},['3050 Bristol St. Costa Mesa, CA 92626']],
  [{venue:'DIWAN, 379 Princeton-Hightstown Road, Building 2',city:'East Windsor',state:'NJ'},['379 Princeton-Hightstown Road, Building 2','East Windsor, NJ']],
  [{venue:'685 Parkway Avenue',city:'Ewing',state:'NJ'},['685 Parkway Avenue','Ewing, NJ']],
  [{venue:'',city:'Ewing',state:'NJ'},['Ewing, NJ']],
  [{venue:'New Brunswick Islamic Center',city:'North Brunswick',state:'NJ'},['North Brunswick, NJ']],
  [{kind:'online',venue:'Unused physical address',city:'Ewing',state:'NJ'},['Online']]
 ]){p.context.addressFixture=event;assert.deepEqual(Array.from(p.run('locationLines(addressFixture)')),expected);}
 const html=fs.readFileSync('site/index.html','utf8');
 assert.doesNotMatch(html,/id="sources"|<footer>|Organizers and coverage|More public events and mosque directories|Free · No account · No tracking|Suggest an event or correction/);
});


test('schedules separate dates, named sessions and prayer times without inventing clock details',()=>{
 const p=page();
 p.context.fixture={start:'2026-12-04',end:'2026-12-04',tz:'America/New_York',time:'First: talk 12:00 PM, khutbah 12:25 PM, iqamah 12:30 PM · Second: talk 1:00 PM, khutbah 1:25 PM, iqamah 1:30 PM'};
 let schedule=p.run('eventSchedule(fixture)');
 assert.deepEqual(schedule.children.filter(n=>n.tagName==='h4').map(n=>n.textContent),['First session','Second session']);
 assert.deepEqual(schedule.children.filter(n=>n.tagName==='dl').map(n=>n.children.map(c=>c.textContent)),[['Talk','12:00 PM EST'],['Khutbah','12:25 PM EST'],['Iqamah','12:30 PM EST'],['Talk','1:00 PM EST'],['Khutbah','1:25 PM EST'],['Iqamah','1:30 PM EST']]);
 assert.ok(!schedule.children.some(n=>n.className==='schedule-label'));
 p.context.fixture.time='First Adhan: 1:05 PM · Khutbah: 1:10 PM · Iqamah: 1:35 PM';
 schedule=p.run('eventSchedule(fixture)');
 assert.equal(schedule.children.filter(n=>n.tagName==='h4').length,0);
 assert.equal(schedule.children.find(n=>n.tagName==='dl').children[0].textContent,'First adhan');
 p.context.fixture.time='Khutbah at 12:00 PM, 1:00 PM and 1:45 PM';
 assert.deepEqual(p.run('eventSchedule(fixture)').children.at(-1).children.map(n=>n.textContent),['Khutbah','12:00 PM EST','1:00 PM EST','1:45 PM EST']);
 for(const [time,expected] of [['12:40 & 1:40 · confirm with organizer','12:40 & 1:40 EST · confirm with organizer'],['<img src=x onerror=alert(1)>','<img src=x onerror=alert(1)>']]) {
  p.context.fixture.time=time;schedule=p.run('eventSchedule(fixture)');
  assert.equal(schedule.children.filter(n=>n.className==='schedule-value original').map(n=>n.textContent).join(' · '),expected);
 }
 for (const [time, expected] of [['6:00 PM','6:00 PM EST'],['7:00–8:30 PM','7:00–8:30 PM EST'],['7:00 PM — confirm end time','7:00 PM EST — confirm end time'],['6:00 PM PST','6:00 PM PST']]) {
  p.context.fixture.time=time;
  assert.equal(p.run('eventSchedule(fixture)').children.at(-1).textContent,expected);
 }
 p.context.fixture.start='2026-07-04';
 p.context.fixture.time='6:00 PM';
 assert.equal(p.run('eventSchedule(fixture)').children.at(-1).textContent,'6:00 PM EDT');
 p.context.fixture.time='After Isha — confirm with organizer';
 assert.equal(p.run('eventSchedule(fixture)').children.at(-1).textContent,'After Isha');
 p.context.fixture.end='2026-12-06';
 assert.match(p.run('eventSchedule(fixture)').children[1].textContent,/^Until /);
});

test('online format explains its independent scope and resets on clear or tab changes',()=>{
 const p=page();p.get('format').value='online';
 p.run("area.value='nearby';area.center=null;locationRetry='nearby';renderLocationStatus();");
 assert.equal(p.get('location-status').textContent,'Online events are not limited by location.');
 assert.equal(p.get('retry-location').hidden,true);
 p.run('clearFilters()');assert.equal(p.get('format').value,'all');assert.equal(p.focused(),'period');
 p.get('format').value='online';p.run("selectMode('jummah')");
 assert.equal(p.get('format').value,'all');assert.equal(p.get('format-filter').hidden,true);
 p.run("selectMode('central')");assert.equal(p.get('format-filter').hidden,false);
});

test('nearby explains the online exception only for matching results and updates cached cards',()=>{
 const p=page();
 p.get('format').value='all';
 p.run(`const example={title:'Local class',organizer:'Center',kind:'local',tz:'America/New_York',start:'2099-03-04',end:'2099-03-04',
      url:'https://example.org/event/class',city:'New York',state:'NY',coords:[40.71,-74]};
   catalog={events:[example,{...example,title:'Remote class',kind:'online',city:'Los Angeles',state:'CA',coords:null},
     {...example,title:'Distant class',city:'Los Angeles',state:'CA',coords:[34,-118]}],sources:[]};
   render();`);
 const cards=()=>p.get('events').children.filter(n=>n.tagName==='article');
 const badge=()=>cards().flatMap(card=>card.children.filter(n=>n.className==='format-badge').map(n=>n.textContent));
 const status=()=>p.get('location-status').textContent;
 assert.deepEqual(badge(),['Online']);
 p.run("Object.assign(area,{value:'nearby',center:[40.71,-74],label:'New York, NY'});updateFilters();");
 assert.equal(cards().length,2);
 assert.match(status(),/Within 30 miles.*New York, NY/);
 assert.match(status(),/Online events are not limited by location/);
 assert.deepEqual(badge(),['0 mi','Online · No distance limit']);
 p.get('format').value='in-person'; p.get('format').onchange();
 assert.equal(cards().length,1);
 assert.doesNotMatch(status(),/Online/);
 p.get('format').value='all'; p.get('format').onchange();
 p.get('period').value='1'; p.get('period').onchange();
 assert.doesNotMatch(status(),/Online/);
 p.run("clearFilters();area.value='central';area.center=null;updateFilters()");
 assert.deepEqual(badge(),['Online']);
});

test('regular and saved cards distinguish direct links from organizer calendars and general pages',async()=>{
 const generated_at=new Date(Date.now()-60000).toISOString(), expires_at=new Date(Date.now()+86400000).toISOString();
 const day=expires_at.slice(0,10);
 const links=[
   ['/events-calendar/?view=month','Organizer calendar'],
   ['/calendar','Organizer calendar'],
   ['/','Organizer page'],
   ['/current-activities','Organizer page'],
   ['/events/','Organizer page'],
   ['/events/month/','Organizer page'],
   ['/event/class/2026-12-21','Event details'],
   ['/event-details/lecture','Event details'],
   ['/events/family-night/?id=6','Event details']
 ];
 const events=links.map(([path],i)=>({id:'test:'+i,title:'Class '+i,organizer:'Center',city:'Somerset',state:'NJ',
    kind:'local',start:day,end:day,tz:'America/New_York',status:'scheduled',checked:generated_at,expires_at,
    url:'https://example.org'+path,evidence_url:'https://example.org/events?ical=1'}));
 const feed={version:2,generated_at,events,sources:[]};
 const p=page({},async path=>json(path==='catalog-index.json'?{version:1,generated_at,states:[]}:feed));
 p.context.localStorage.getItem=()=>JSON.stringify(events.map(({id})=>({id,state:''})));
 p.get('saved-dates').querySelectorAll=()=>[];
 p.get('saved-events').showModal=function(){this.open=true;};
 p.run(fs.readFileSync('hosting/saved-events.js','utf8'));
 await flush();
 p.get('saved-events-open').onclick(); await flush();
 for(const id of ['events','saved-dates']){
   const result=p.get(id).children.filter(n=>n.tagName==='article').map(card=>{
     const link=card.children.find(n=>n.tagName==='a');
     return [link.href,link.textContent];
   });
   assert.deepEqual(result,links.map(([path,label])=>['https://example.org'+path,label]),id);
 }
});

function connectPreferences(p,prefs,rememberNearbyCity) {
 const listeners=new Map(),area=p.get('area');
 Object.assign(p.context,{
   location:{search:''},URLSearchParams,CustomEvent,rememberNearbyCity,
   readPreferences:()=>({...prefs}),manualPlace:(city,state,lat,lon)=>({city,state,lat,lon}),
   updatePreferences:change=>{
     if ('manualLocation' in change) prefs.nearbyLocation=null;
     Object.assign(prefs,change);
   },
   dispatchEvent:event=>listeners.get(event.type)(event),
   addEventListener:(name,fn)=>listeners.set(name,fn)
 });
 p.document.documentElement.hasAttribute=key=>key==='data-unified';
 p.document.querySelector=()=>({});
 p.get('language').addEventListener=()=>{};
 area.addEventListener=(name,fn)=>listeners.set('area-'+name,fn);
 const section=fs.readFileSync('hosting/section.js','utf8').replace(/^import .*?;\n/,'');
 p.run(section);
 return listeners;
}
test('shared city restores a compact nearby view and clearing cancels late GPS without clearing language',()=>{
 let gps;
 const p=page({geolocation:{getCurrentPosition(ok){gps=ok;}}});
 const prefs={language:'tr',manualLocation:{city:'Sammamish',state:'WA',lat:47.6,lon:-122}};
 const listeners=connectPreferences(p,prefs),area=p.get('area');
 assert.equal(area.value,'nearby');assert.equal(p.get('location-editor').open,false);
 assert.equal(p.get('location-input').value,'Sammamish, WA');
 assert.equal(p.get('clear-location').hidden,false);
 area.value='central';area.onchange();listeners.get('area-change')();
 area.value='nearby';area.onchange();listeners.get('area-change')();
 assert.deepEqual(Array.from(p.run('area.center')),[47.6,-122]);
 p.get('use-location').onclick();p.get('clear-location').onclick();
 gps({coords:{latitude:40,longitude:-74,accuracy:50}});
 assert.equal(p.run('area.center'),null);assert.equal(area.value,'nearby');
 assert.equal(prefs.manualLocation,null);assert.equal(prefs.language,'tr');
 assert.equal(p.focused(),'location-input');assert.equal(p.get('clear-location').hidden,true);
 prefs.manualLocation={city:'New York',state:'NY',lat:40.7,lon:-74};
 listeners.get('pageshow')({persisted:true});
 assert.match(p.get('location-status').textContent,/New York, NY/);
 prefs.manualLocation=null;listeners.get('storage')({key:'ummahnear.preferences.v1'});
 assert.equal(area.value,'nearby');assert.equal(p.run('area.center'),null);
});

test('device location filters precisely but reopening restores the shared city and leaves the reminder town alone',async()=>{
 const town={city:'Seattle',state:'WA',lat:47.61,lon:-122.33};
 const prefs={manualLocation:town};
 const p=page({geolocation:{getCurrentPosition(ok){ok({coords:{latitude:40.5123,longitude:-74.5432,accuracy:50}});}}},
   url=>url==='location-data.json'?json({cities:[['Somerset','NJ',40.5,-74.5]],zips:{}}):new Promise(()=>{}));
 connectPreferences(p,prefs,(directory,lat,lon)=>{
   if (lat!==40.5123 || lon!==-74.5432 || directory.cities[0][0]!=='Somerset') return null;
   return prefs.nearbyLocation={city:'Somerset',state:'NJ',lat:40.5,lon:-74.5};
 });
 p.get('use-location').onclick();await flush();
 assert.deepEqual(Array.from(p.run('area.center')),[40.5123,-74.5432]);
 assert.equal(prefs.manualLocation,town);
 const reopened=page(),listeners=connectPreferences(reopened,prefs);
 assert.deepEqual(Array.from(reopened.run('area.center')),[40.5,-74.5]);
 assert.match(reopened.get('location-status').textContent,/Somerset, NJ/);
 prefs.nearbyLocation={city:'Chicago',state:'IL',lat:41.88,lon:-87.62};
 listeners.get('storage')({key:'ummahnear.preferences.v1'});
 assert.match(reopened.get('location-status').textContent,/Chicago, IL/);
 prefs.nearbyLocation=null;
 listeners.get('pageshow')({persisted:true});
 assert.match(reopened.get('location-status').textContent,/Seattle, WA/);
});
test('a delayed directory cannot save a city after the shared location was cleared',async()=>{
 let finish;
 const p=page({geolocation:{getCurrentPosition(ok){ok({coords:{latitude:40.5,longitude:-74.5}});}}},
   url=>url==='events.json'?new Promise(()=>{}):new Promise(resolve=>{finish=resolve;}));
 const prefs={nearbyLocation:{city:'Chicago',state:'IL',lat:41.88,lon:-87.62}};
 connectPreferences(p,prefs,()=>prefs.nearbyLocation={city:'Somerset',state:'NJ',lat:40.5,lon:-74.5});
 assert.equal(p.get('clear-location').hidden,false);
 p.get('use-location').onclick();p.get('clear-location').onclick();
 finish(json({cities:[['Somerset','NJ',40.5,-74.5]],zips:{}}));await flush();
 assert.equal(prefs.nearbyLocation,null);
 assert.equal(p.get('area').value,'nearby');
});
test('a ZIP keeps its leading zero and identity through selection, reopening and resubmission',async()=>{
 const prefs={nearbyLocation:{city:'Seattle',state:'WA',lat:47.61,lon:-122.33}};
 const fetch=url=>url==='location-data.json'?json({cities:[['Nearby','NJ',40.5,-74.5]],zips:{'08873':[40.51,-74.52]}}):new Promise(()=>{});
 const p=page({},fetch);connectPreferences(p,prefs);
 p.get('area').value='nearby';p.get('area').onchange();
 p.get('location-input').value='08873';await p.get('location-form').requestSubmit();
 assert.deepEqual(prefs.manualLocation,{city:'ZIP 08873',state:'US',lat:40.51,lon:-74.52});
 assert.equal(prefs.nearbyLocation,null);
 const reopened=page({},fetch);connectPreferences(reopened,prefs);
 assert.match(reopened.get('location-status').textContent,/ZIP 08873, US/);
 assert.equal(reopened.get('location-input').value,'08873');
 await reopened.get('location-form').requestSubmit();
 assert.deepEqual(Array.from(reopened.run('area.center')),[40.51,-74.52]);
});

test('generic mosque shortcut uses only a valid local choice and preserves the manual city',()=>{
 const section=fs.readFileSync('hosting/section.js','utf8').replace(/^import .*?;\n/,'');
 for(const [hash,record,expected] of [
   ['#my-mosque','local-id','saved'],
   ['#my-mosque','{"id":"state-id","state":"WA"}','saved'],
   ['#my-mosque','{"id":"state-id","state":"ZZ"}','nearby'],
   ['#my-mosque',null,'nearby'],
   ['#my-mosque=foreign-id','local-id','nearby'],
   ['','local-id','nearby']
 ]) {
   const p=page({});
   const changes=new Map();
   const prefs={manualLocation:{city:'Sammamish',state:'WA',lat:47.6,lon:-122}};
   Object.assign(p.context,{
     location:{search:'',hash},URLSearchParams,
     readPreferences:()=>prefs,updatePreferences:()=>assert.fail('unexpected write'),
     localStorage:{getItem:()=>record},addEventListener:(k,fn)=>changes.set(k,fn)
   });
   const jump={};
   p.document.querySelector=()=>jump;
   p.get('language').addEventListener=()=>{};
   p.get('area').addEventListener=(k,fn)=>changes.set(k,fn);
   p.run(section);
   assert.equal(p.get('area').value,expected);
   assert.equal(p.get('clear-location').hidden,false);
   assert.equal(p.get('view-title').tabIndex,-1);
   if (!hash && record) {
     p.context.location.hash='#my-mosque';
     changes.get('hashchange')();
     assert.equal(p.get('area').value,'saved');
     let stopped=false;
     p.get('view-title').scrollIntoView=()=>{};
     jump.onclick({preventDefault(){stopped=true;}});
     assert.equal(stopped,true);
     assert.equal(p.focused(),'view-title');
     let replaced;
     p.context.location.href='https://example.org/events/?lang=ar#my-mosque';
     p.context.history={replaceState:(_,__,href)=>{replaced=href;}};
     p.get('area').value='central';p.get('area').onchange();changes.get('change')();
     assert.equal(replaced,'https://example.org/events/?lang=ar');
     p.context.location.hash='';
     jump.onclick({preventDefault(){assert.fail('regular jump should use native history');}});
   }
   if (expected==='saved'){
     prefs.manualLocation={city:'Somerset',state:'NJ',lat:40.5,lon:-74.5};
     changes.get('pageshow')({persisted:true});
     assert.equal(p.get('area').value,'saved');
     p.get('area').value='nearby';p.get('area').onchange();changes.get('change')();
     assert.equal(p.get('location-input').value,'Somerset, NJ');
   }
 }
});

test('stacked tabs respond to vertical arrows even in RTL',()=>{
 const p=page({},undefined,false,['central','national','jummah']);
 p.document.documentElement.dir='rtl';
 p.get('tab-central').onkeydown({key:'ArrowDown',preventDefault(){}});
 assert.equal(p.focused(),'tab-national');
 p.get('tab-national').onkeydown({key:'ArrowUp',preventDefault(){}});
 assert.equal(p.focused(),'tab-central');
});

test('distance follows the visitor across pages without retaining a location',()=>{
 const values=new Map();
 const storage={getItem:key=>values.get(key)??null,setItem:(key,value)=>values.set(key,value)};
 const reopen=()=>page({},undefined,false,[],storage).get('radius');
 const radius=reopen();
 assert.equal(radius.value,'30');
 radius.value='50';radius.onchange();
 assert.deepEqual([...values.values()],['50']);
 assert.equal(reopen().value,'50');
 values.set([...values.keys()][0],'100');
 assert.equal(reopen().value,'30');
 assert.equal(page().get('radius').value,'30');
});

test('opening the next page lands on its first event, past old headings and cards',()=>{
 const p=page();
 p.run(`const NativeDate=Date;const clock=Date.parse('2026-12-02T14:00:00Z');
 Date=class extends NativeDate {constructor(...args){super(...(args.length?args:[clock]));}static now(){return clock;}};
 const entry={organizer:'Test',venue:'Hall',city:'Somerset',state:'NJ',kind:'local',tz:'America/New_York',source_id:'fixture',
   url:'https://example.org/event',start:'2026-12-02',end:'2026-12-02',time:'10 AM',checked:'2026-12-02T13:00:00Z',expires_at:'2026-12-02T15:00:00Z'};
 catalog={events:Array.from({length:15},(_,i)=>({...entry,id:String(i),title:'Meeting '+i})),sources:[]};render();`);
 const cards=()=>p.get('events').children.filter(node=>node.tagName==='article');
 assert.equal(cards().length,12);
 p.get('show-more').onclick();
 assert.equal(cards().length,15);
 assert.equal(p.document.activeElement,cards()[12]);
});

async function savedPage() {
 const older=new Date(Date.now()-120000).toISOString(), newer=new Date(Date.now()-60000).toISOString();
 const expires_at=new Date(Date.now()+86400000).toISOString(), day=expires_at.slice(0,10);
 const events=['one','two'].map(id=>({id:'fixture:'+id,organizer_id:'fixture',organizer:'Center',
   title:id,kind:'local',status:'scheduled',city:'Somerset',state:'NJ',tz:'America/New_York',
   start:day,end:day,checked:older,expires_at,url:'https://example.org/'+id}));
 const state={revision:older,offline:false,stored:JSON.stringify(events.map(({id})=>({id,state:''})))};
 const storage={getItem:key=>key==='ummahnear.saved-events.v1'?state.stored:null,
   setItem:(key,s)=>{if(key==='ummahnear.saved-events.v1') state.stored=s;},removeItem:()=>{state.stored=null;}};
 const p=page({},async path=>{
   if(state.offline) throw Error('offline');
   const generated_at=state.revision;
   if(path==='catalog-index.json')return json({version:1,generated_at,states:[]});
   if(state.block)await state.block;
   return json({version:2,generated_at,events:generated_at===older?events:[],sources:[]});
 },false,[],storage);
 p.get('saved-dates').querySelectorAll=()=>[];
 p.get('saved-events').showModal=function(){this.open=true;};
 p.run(fs.readFileSync('hosting/saved-events.js','utf8'));
 await flush();
 const rows=()=>p.get('saved-dates').children;
 const cards=()=>rows().filter(n=>n.tagName==='article');
 const open=async()=>{p.get('saved-events-open').onclick();await flush();};
 return {p,state,older,newer,rows,cards,open};
}

test('offline Saved only offers retry and restores both dates after reconnection',async()=>{
 const {state,rows,cards,open}=await savedPage();
 const before=state.stored;
 state.offline=true;
 await open();
 assert.deepEqual(rows().map(n=>n.tagName),['p','button']);
 assert.equal(rows()[1].textContent,'Try again');
 state.offline=false;
 await rows()[1].onclick();
 assert.equal(cards().length,2);
 assert.equal(state.stored,before);
});

test('a verified empty publication removes withdrawn dates from both views and cannot roll back',async()=>{
 const {p,state,older,newer,rows,cards,open}=await savedPage();
 await open();
 assert.equal(cards().length,2);
 state.revision=newer;
 await open();
 assert.equal(cards().length,0);
 assert.equal(rows()[1].textContent,'Clear unavailable dates');
 assert.equal(p.get('result-count').textContent,'0 programs');
 state.revision=older;
 await open();
 assert.equal(cards().length,0);
 assert.equal(rows()[1].textContent,'Try again');
 assert.equal(JSON.parse(state.stored).length,2);
});

test('a late Saved read cannot restore cards after Nearby sees a newer publication',async()=>{
 const {p,state,newer,rows,cards,open}=await savedPage();
 let release;
 state.block=new Promise(resolve=>{release=resolve;});
 await open();
 state.block=null;
 state.revision=newer;
 await p.run("area.value='nearby';area.center=[40,-74];loadNearby(locationRequest)");
 release();await flush();await flush();
 assert.equal(cards().length,0);
 assert.equal(rows()[1].textContent,'Try again');
});

test('distance follows other tabs and back navigation without a storage write loop',()=>{
 let stored='30';
 const p=page({},undefined,false,[],{getItem:()=>stored,setItem:()=>assert.fail('Unexpected write')});
 stored='50';
 p.dispatch('storage',{key:'ummahnear.radius.v1'});
 assert.equal(p.get('radius').value,'50');
 stored='20';
 p.dispatch('pageshow',{persisted:true});
 assert.equal(p.get('radius').value,'20');
 stored=null;
 p.dispatch('storage',{key:null});
 assert.equal(p.get('radius').value,'30');
});

test('a malformed index cannot invalidate the last confirmed catalog or offer bulk removal',async()=>{
 const {p,state,newer,rows,open}=await savedPage();
 const read=p.context.fetch;
 p.context.fetch=async path=>path==='catalog-index.json'?json({version:1,generated_at:newer,states:[{}]}):read(path);
 state.revision=newer;
 await open();
 assert.equal(rows()[1].textContent,'Try again');
 assert.equal(p.get('result-count').textContent,'2 programs');
});

test('a reopened page rejects a withdrawn publication without storing any date or location details',async()=>{
 const stamps=new Map();
 const storage={getItem:key=>stamps.get(key)??null,setItem:(k,v)=>stamps.set(k,v)};
 const start=time=>page({},async()=>json({version:2,generated_at:new Date(time).toISOString(),events:[],sources:[]}),false,[],storage);
 const time=Date.now()-60000;
 const current=start(time);await flush();
 assert.equal(current.get('result-count').textContent,'0 programs');
 assert.deepEqual([...stamps],[['ummahnear.catalog-revision.v1',String(time)]]);
 const rollback=start(time-1000);await flush();
 assert.equal(rollback.run('catalog'),null);
 assert.equal(rollback.run('loadFailed'),true);
 assert.equal(stamps.get('ummahnear.catalog-revision.v1'),String(time));
});
