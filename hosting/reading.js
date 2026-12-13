// Local, optional reading preference shared by all public sections.
(() => {
  const key = 'ummahnear.large-text';
  const button = document.getElementById('reading-size');
  const root = document.documentElement;
  const labels = {en:'Large text',tr:'Büyük yazı', ar:'نص كبير', ur:'بڑا متن'};
  const label = () => {
    button.title = labels[root.lang] || labels.en;
    button.setAttribute('aria-label', button.title);
  };
  function apply(enabled) {
    root.classList.toggle('large-text',enabled);
    button.setAttribute('aria-pressed',String(enabled));
  }
  function sync() {
    try { apply(localStorage.getItem(key)==='1'); } catch { /* Tab only. */ }
  }
  label();
  sync();
  button.hidden = false;
  new MutationObserver(label).observe(root,{attributes:true,attributeFilter:['lang']});
  button.addEventListener('click',()=>{
    const enabled = !root.classList.contains('large-text');
    apply(enabled);
    try { if(enabled) localStorage.setItem(key,'1'); else localStorage.removeItem(key); } catch { /* Tab only. */ }
  });
  addEventListener('pageshow',e=>{if(e.persisted)sync();});
  addEventListener('storage',e=>{if(!e.key || e.key===key)sync();});
})();
