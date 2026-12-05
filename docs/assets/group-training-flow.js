(() => {
  'use strict';
  const url = new URL(location.href);
  const read = (key, limit) => (url.searchParams.get(key) || '').trim().slice(0, limit);
  const program = read('program', 200);
  const scope = read('request_type', 30);
  const alias = /^\/(?:group(?:\.html)?|group-training)\/?$/.test(url.pathname);
  const legacy = /^\/request_group_session(?:\.html)?\/?$/.test(url.pathname);
  const legacyGroup = scope === 'group' || (!scope && /\b(?:group training|on-site group|group skills)\b/i.test(program));
  const canonical = '/group-training.html';
  const attributionKeys = ['utm_source','utm_medium','utm_campaign','utm_content','utm_term','prospect_ref'];
  const scopedKeys = ['program','headcount','format','setting','group_layout','preferred_date','preferred_time',...attributionKeys];
  if (alias || (legacy && legacyGroup)) {
    const next = new URL(canonical, url.origin);
    for (const key of scopedKeys) if (url.searchParams.has(key)) next.searchParams.set(key, read(key, 200));
    const exactBls = /^(?:AHA )?(?:BLS (?:On-Site(?: Group Training)?|Group)|HeartCode BLS Group Skills)$/i.test(program);
    if (exactBls && !read('preferred_date',10) && !read('group_layout',20)) {
      const quote = new URL('/bls-group/', url.origin);
      for (const key of ['format','headcount','setting',...attributionKeys]) if (next.searchParams.has(key)) quote.searchParams.set(key, next.searchParams.get(key));
      if (/^HeartCode/i.test(program)) quote.searchParams.set('format','heartcode');
      location.replace(quote.pathname+quote.search);
      return;
    }
    next.hash = legacy || program ? 'request-form' : url.hash;
    location.replace(next.pathname+next.search+next.hash);
    return;
  }
  if (url.pathname !== canonical) return;
  const form = document.querySelector('[data-group-request]');
  if (!form) return;
  const field = name => form.elements.namedItem(name);
  const defaults = {'#group-other':'','#group-bls':'AHA BLS Group','#group-acls':'AHA ACLS Group','#group-pals':'AHA PALS Group',
    '#group-family-cpr':'AHA Family & Friends CPR Group','#group-heartsaver':'AHA Heartsaver First Aid CPR AED','#group-hsi':'HSI Group Training','#group-arc':'American Red Cross Group Training'};
  const frame = document.querySelector('[data-bls-group-frame]');
  if (frame?.dataset?.src) {
    frame.addEventListener('load', () => {
      try {
        const main = frame.contentDocument.querySelector('main');
        if (main && typeof ResizeObserver === 'function') {
          new ResizeObserver(() => { frame.style.height = (main.offsetHeight + 24) + 'px'; }).observe(main);
        }
      } catch (_) { /* The standalone link remains available if the frame cannot load. */ }
    });
  }
  const select = (hash, initial) => {
    if (hash === '#group-bls' && frame?.dataset?.src && frame.hidden) {
      frame.hidden = false;
      const embedded = new URL(frame.dataset.src, url.origin);
      for (const key of attributionKeys) if (url.searchParams.has(key)) embedded.searchParams.set(key,read(key,200));
      frame.src = embedded.pathname+embedded.search;
    }
    const familySelect=form.querySelector('[data-group-family]');
    if (familySelect && (initial || Object.hasOwn(defaults,hash))) familySelect.value=Object.hasOwn(defaults,hash)?hash:'#group-other';
    if (initial && !Object.hasOwn(defaults,hash) && /^AHA BLS Group$/i.test(program) && familySelect) familySelect.value='#group-bls';
    if (Object.hasOwn(defaults, hash)) field('program').value = defaults[hash];
    else if (initial) field('program').value = program || '';
  };
  const familySelect=form.querySelector('[data-group-family]');
  familySelect?.addEventListener('change',()=>{location.hash=familySelect.value;});
  select(url.hash, true);
  if (typeof window !== 'undefined') window.addEventListener('hashchange', () => select(location.hash, false));
  const count = read('headcount', 10);
  if (/^[1-9]\d{0,3}$|^10000$/.test(count)) field('headcount').value = count;
  const format = {book:'Fully in person with print manuals',heartcode:'HeartCode BLS Online plus hands-on skills'}[read('format',20)];
  const setting = {facility:'Our facility',bus:'910CPR mobile classroom'}[read('setting',20)];
  const context = [];
  if (typeof format === 'string') context.push('Format: '+format);
  if (typeof setting === 'string') context.push('Setting: '+setting);
  const plan=read('group_layout',20);
  if (/^AHA BLS Group$/i.test(program) && Number(count)>15) {
    if (plan==='instructor') context.push('Requested plan: one combined class with additional instructors; please provide a custom quote.');
    if (plan==='split') context.push('Requested plan: split into '+Math.ceil(Number(count)/12)+' groups (up to 12 per group).');
  }
  if (context.length) field('comments').value = context.join('\n');
})();
