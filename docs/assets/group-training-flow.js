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
  const scopedKeys = ['program','headcount','format','setting','preferred_date','preferred_time'];
  if (alias || (legacy && legacyGroup)) {
    const next = new URL(canonical, url.origin);
    for (const key of scopedKeys) if (url.searchParams.has(key)) next.searchParams.set(key, read(key, 200));
    const exactBls = /^(?:AHA )?(?:BLS (?:On-Site(?: Group Training)?|Group)|HeartCode BLS Group Skills)$/i.test(program);
    if (exactBls && !read('preferred_date',10)) {
      const quote = new URL('/bls-group/', url.origin);
      for (const key of ['format','headcount','setting']) if (next.searchParams.has(key)) quote.searchParams.set(key, next.searchParams.get(key));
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
  const defaults = {'#group-acls':'AHA ACLS Group','#group-pals':'AHA PALS Group',
    '#group-heartsaver':'AHA Heartsaver First Aid CPR AED','#group-hsi':'HSI Group Training','#group-arc':'American Red Cross Group Training'};
  field('program').value = program || defaults[url.hash] || '';
  const count = read('headcount', 10);
  if (/^[1-9]\d{0,3}$|^10000$/.test(count)) field('headcount').value = count;
  const date = read('preferred_date', 32);
  const time = read('preferred_time', 32);
  if (/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    field('preferred_times').value = date + (/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time) ? ' at '+time+' Eastern' : '');
  }
  const format = {book:'Fully in person with print manuals',heartcode:'HeartCode BLS Online plus hands-on skills'}[read('format',20)];
  const setting = {facility:'Our facility',bus:'910CPR mobile classroom'}[read('setting',20)];
  const context = [];
  if (typeof format === 'string') context.push('Format: '+format);
  if (typeof setting === 'string') context.push('Setting: '+setting);
  if (context.length) field('comments').value = context.join('\n');
})();
