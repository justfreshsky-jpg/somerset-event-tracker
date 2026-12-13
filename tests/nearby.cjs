const test=require('node:test'), assert=require('node:assert/strict'), fs=require('node:fs');
const N=require('../site/location.js'),T=require('../site/filters.js');
const now=new Date('2026-12-01T12:00:00Z'),source={id:'a',last_success:now.toISOString()};
const event={id:'a:1',source_id:'a',title:'Family night',organizer:'Mosque',start:'2026-12-02',end:'2026-12-02',tz:'America/New_York',state:'NY',city:'New York',kind:'local',coords:[40.7,-74],checked:now.toISOString(),expires_at:'2026-12-08T12:00:00Z'};
test('device city confirmation uses the nearest bundled place and never labels a distant location',()=>{
 const data=JSON.parse(fs.readFileSync('site/location-data.json'));
 const somerset=N.lookup(data,'Somerset, NJ')[0];
 assert.deepEqual(N.nearestCity(data,somerset.coords),{label:'Somerset, New Jersey'});
 assert.equal(N.nearestCity(data,[0,0]),null);
 assert.equal(N.nearestCity(data,[NaN,0]),null);
 assert.deepEqual(N.nearestCity({cities:[['Farther','NJ',40,-74],['Closer','NY',40.1,-74]]},[40.1,-74]),{label:'Closer, New York'});
});
test('distance handles boundary, invalid positions and antimeridian',()=>{
 const edge=[20/N.earthMiles*180/Math.PI,0];
 assert.ok(Math.abs(N.miles([0,0],edge)-20)<1e-10);
 assert.ok(N.miles([0,0],[edge[0]+.00001,0])>20);
 assert.equal(N.miles(null,[0,0]),Infinity);assert.equal(N.miles([NaN,0],[0,0]),Infinity);
 assert.ok(N.miles([0,179.99],[0,-179.99])<2);
 assert.equal(N.intersects([40,-74],[39.9,-74.1,40.1,-73.9]),true);
 assert.equal(N.intersects([40,-74],[34,-118,35,-117]),false);
 assert.equal(N.intersects([0,179.99],[-.1,-180,.1,-179.9]),true);
});
test('nearby crosses state borders, excludes unknown coordinates and leaves national/online tabs independent',()=>{
 const options={mode:'central',now,area:'nearby',center:[40.7,-74]};
 assert.equal(T.visibleEvents([event],[source],{mode:'central',now}).length,0);
 assert.equal(T.visibleEvents([event],[source],options).length,1);
 for(const coords of [null,[0,0],undefined])assert.equal(T.visibleEvents([{...event,coords}],[source],options).length,0);
 assert.equal(T.visibleEvents([event],[source],{...options,center:null}).length,0);
 assert.equal(T.visibleEvents([{...event,kind:'national',coords:[34,-118]}],[source],{...options,mode:'national'}).length,1);
 assert.equal(T.visibleEvents([{...event,kind:'online',coords:null,state:''}],[source],{...options,mode:'online'}).length,1);
});
test('ordinary event expiry and pending location never widen results',()=>{
 assert.equal(T.visibleEvents([{...event,expires_at:now.toISOString()}],[source],{mode:'central',now,area:'nearby',center:event.coords}).length,0);
});
test('offline real Census lookup preserves ZIP zeros and disambiguates city/state',()=>{
 const data=JSON.parse(fs.readFileSync('site/location-data.json'));
 assert.ok(data.cities.length>30000);assert.ok(Object.keys(data.zips).length>33000);
 assert.equal(N.lookup(data,'08873')[0].label,'08873');assert.equal(N.lookup(data,'8873').length,0);
 assert.equal(N.lookup(data,'Somerset, NJ')[0].label,'Somerset, NJ');
 assert.ok(N.lookup(data,'Springfield').length>1);
 for (const input of ['Sammamish','Sammamish Washington','Sammamish, WA','Sammamish، Washington'])
   assert.equal(N.lookup(data,input)[0].label,'Sammamish, WA');
 assert.deepEqual(N.lookup(data,'٠٨٨٧٣'),N.lookup(data,'08873'));
 assert.deepEqual(N.lookup(data,'۰۸۸۷۳-۱۲۳۴'),N.lookup(data,'08873'));
 assert.equal(N.lookup(data,'Somerset, ZZ').length,0);
 assert.ok(N.lookup(data,'New York, NY').length);assert.equal(N.lookup(data,'nonsense, NJ').length,0);
});

test('state picker covers all 50 states and DC with actual bundled places',()=>{
 const data=JSON.parse(fs.readFileSync('site/location-data.json'));
 assert.equal(Object.keys(N.states).length,51);
 assert.deepEqual([...new Set(data.cities.map(row=>row[1]))].sort(),Object.keys(N.states).sort());
 for(const code of Object.keys(N.states)) assert.ok(data.cities.some(row=>row[1]===code && N.validCoords(row.slice(2))));
});
test('the same selected radius controls state files and exact venue distance',()=>{
 assert.equal(N.radius(),30);
 assert.equal(N.radius('100'),30);
 for(const miles of [20,30,50]) for(const delta of [-.01,0,.01]){
  const coords=[(miles+delta)/N.earthMiles*180/Math.PI,0];
  const options={mode:'central',now,area:'nearby',center:[0,0],radius:String(miles)};
  assert.equal(N.intersects(options.center,[...coords,...coords],options.radius),delta<=0);
  assert.equal(T.visibleEvents([{...event,coords}],[source],options).length,Number(delta<=0));
 }
});
