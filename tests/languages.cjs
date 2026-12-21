const test = require('node:test'), assert = require('node:assert/strict');
const vm = require('node:vm'), fs = require('node:fs');
const code = fs.readFileSync('site/i18n.js','utf8');
function load(saved, blocked=false) {
  const heading={textContent:'Gather with your community'}, controls={setAttribute(){}}, events={setAttribute(){}}, select={};
  const document={documentElement:{},querySelectorAll:()=>[heading],querySelector:()=>controls,getElementById:id=>id==='events'?events:select};
  const context=vm.createContext({document,localStorage:{getItem(){if(blocked)throw Error('blocked');return saved;}}});
  vm.runInContext(code,context);return {context,document,heading};
}
test('all language choices apply, restore original English and set direction',()=>{
  const {context,document,heading}=load('ar');
  assert.equal(document.documentElement.dir,'rtl');assert.equal(document.documentElement.lang,'ar');
  assert.equal(heading.textContent,'التقوا بأفراد مجتمعكم');
  for(const lang of ['tr','en','ar','ur','en']) {
    vm.runInContext(`language='${lang}';applyLanguage()`,context);
    assert.equal(document.documentElement.lang,lang);assert.equal(document.documentElement.dir,['ar','ur'].includes(lang)?'rtl':'ltr');
  }
  assert.equal(heading.textContent,'Gather with your community');
  assert.equal(vm.runInContext('Object.keys(Turkish).every(key => Boolean(Arabic[key]) && Boolean(Urdu[key]))',context),true);
});
test('only the combined site describes saving a nearby city in all languages',()=>{
  const {context,document}=load('en');
  const note={id:'device-location-note',textContent:'Device location stays in this tab.'};
  document.querySelectorAll=()=>[note];
  document.documentElement.dataset={unified:'true'};
  const translations=new Set();
  for (const lang of ['en','tr','ar','ur']) {
    vm.runInContext(`language='${lang}';applyLanguage()`,context);
    assert.notEqual(note.textContent,vm.runInContext("t('Device location stays in this tab.')",context));
    translations.add(note.textContent);
  }
  assert.equal(translations.size,4);
});
test('invalid or blocked saved preference keeps site usable',()=>{
  assert.equal(load('invalid').document.documentElement.lang,'en');
  const {context,document}=load(null,true);vm.runInContext("language='ar';applyLanguage()",context);
  assert.equal(document.documentElement.lang,'ar');
});

test('Urdu preference survives reload and uses translated UI with Gregorian dates',()=>{
 const {context,document,heading}=load('ur');
 assert.equal(document.documentElement.lang,'ur');
 assert.equal(document.documentElement.dir,'rtl');
 assert.equal(heading.textContent,'اپنی برادری کے ساتھ مل بیٹھیں');
 assert.equal(vm.runInContext('locale()',context),'ur-PK-u-ca-gregory');
 assert.equal(vm.runInContext("t('National gatherings')",context),'ملک گیر اجتماعات');
});

test('event titles and notes follow selection with safe original fallback',()=>{
 const {context}=load('tr');
 context.event={title:'Family night',note:'Bring a book.',url:'https://example.org/event',translations:{tr:{title:'Aile gecesi',note:'Bir kitap getirin.'},ar:{title:'أمسية عائلية'},ur:{title:'خاندانی شام'}}};
 for(const [lang,title] of [['tr','Aile gecesi'],['ar','أمسية عائلية'],['ur','خاندانی شام'],['en','Family night']]) {
   vm.runInContext(`language='${lang}'`,context);
   assert.equal(vm.runInContext("eventText(event,'title')",context),title);
 }
 vm.runInContext("language='ur'",context);
 assert.equal(vm.runInContext("eventText(event,'note')",context),'Bring a book.');
 assert.equal(context.event.url,'https://example.org/event');
});

test('retry and independent scope wording are available in all four languages',()=>{
 const {context}=load('en');
 for(const message of ['Online · No distance limit','Organizer calendar','Organizer page','Event details',
   'Save event','Saved','Saved events','Close','Remove',
   'Choose Save event on a date to see it here.','Some saved dates could not be checked.',
   'Some dates are past or no longer listed.','Clear unavailable dates','Changes last only in this tab.',
   'Remove a saved date first.','Format','All formats','In person','Near','Language','Muslim events','Time','Until','First session','Second session','Third session','Talk','Khutbah','Iqamah','Adhan','First adhan','After Fajr','After Isha','After Maghrib','After Asr','Confirm time with organizer','Time unconfirmed — check organizer','Choose area','Open in Google Maps:','Location','Find Muslim events','Near you · Across the U.S. · Daily updates','Contact','Audience','Check each event’s link for full details and updates.','Set or change location','Device location stays in this tab.','City or ZIP code','Browse by state and city','Clear saved city','More than one place matches. Add a state or use a ZIP.','State','City or town','Choose a state','Choose a state first','Choose a city','Loading cities…','City list could not load. Try again or enter a ZIP.','Try again','ISNA & ICNA events are nationwide.','Online events are not limited by location.']) {
  context.message=message;
  for(const lang of ['en','tr','ar','ur']) {
   vm.runInContext(`language='${lang}'`,context);
   const translated=vm.runInContext('t(message)',context);
   assert.equal(typeof translated,'string');assert.ok(translated.length);
   if(lang==='en')assert.equal(translated,message);else assert.notEqual(translated,message);
  }
 }
});


test('UmmahNear brand keeps each selected-language calendar title',()=>{
 const titles={en:'Muslim Community Calendar',tr:'Müslüman Topluluğu Takvimi',ar:'تقويم المجتمع المسلم',ur:'مسلم برادری کا کیلنڈر'};
 for(const [lang,title] of Object.entries(titles)) {
  const {document}=load(lang);
  assert.equal(document.title,'UmmahNear Events · '+title);
 }
});

test('unified Events uses the shared language before rendering any results',()=>{
  const document={documentElement:{dataset:{unified:'true'}},querySelectorAll:()=>[],querySelector:()=>({setAttribute(){}}),getElementById:()=>({setAttribute(){}})};
  for(const [search,shared,expected] of [['','ur','ur'],['?lang=tr','ar','tr'],['?lang=xx','ar','ar'],['','bad','en']]){
    const context=vm.createContext({document,URLSearchParams,location:{search},
      localStorage:{getItem:key=>key==='ummahnear.preferences.v1'?JSON.stringify({version:1,language:shared}):'en'}});
    vm.runInContext(code,context);
    assert.equal(document.documentElement.lang,expected);
  }
});
