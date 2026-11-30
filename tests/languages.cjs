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
  for(const lang of ['tr','en','ar','en']) {
    vm.runInContext(`language='${lang}';applyLanguage()`,context);
    assert.equal(document.documentElement.lang,lang);assert.equal(document.documentElement.dir,lang==='ar'?'rtl':'ltr');
  }
  assert.equal(heading.textContent,'Gather with your community');
  assert.equal(vm.runInContext('Object.keys(Turkish).every(key => Boolean(Arabic[key]))',context),true);
});
test('invalid or blocked saved preference keeps site usable',()=>{
  assert.equal(load('invalid').document.documentElement.lang,'en');
  const {context,document}=load(null,true);vm.runInContext("language='ar';applyLanguage()",context);
  assert.equal(document.documentElement.lang,'ar');
});
