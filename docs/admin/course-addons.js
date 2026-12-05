(function () {
  'use strict';
  function combine(courses, catalog, inspect) {
    const source = new Map();
    const matched = new Set();
    for (const row of catalog) {
      const id = String(row.course_id);
      source.set(id, source.has(id) ? null : row);
    }
    const record = (course, id, entry) => {
      const valid = entry && Array.isArray(entry.addons);
      return {
        course, id, checkoutName: entry?.course_name || '',
        currency: entry?.currency || '', addons: valid ? inspect(id, entry.addons, entry.active) : [],
        state: !id ? 'No checkout ID on this record' : !source.has(id) ? 'No checkout catalog entry'
          : !valid ? 'Catalog entry needs review'
          : !entry.active ? 'Checkout catalog disabled'
          : !entry.addons.length ? 'No add-ons configured' : 'Add-ons configured'
      };
    };
    const records = courses.map(row => {
      const id = row.enrollware_course_id == null ? '' : String(row.enrollware_course_id);
      if (id) matched.add(id);
      return record(row, id, source.get(id));
    });
    for (const [id, entry] of source) if (!matched.has(id))
      records.push(record({name:entry?.course_name || 'Unmatched checkout entry',course_family:'Checkout entry not linked to a course record'},id,entry));
    return records.sort((a,b) => Number(b.addons.length>0)-Number(a.addons.length>0) || String(a.course.name).localeCompare(String(b.course.name)));
  }
  if (typeof module !== 'undefined') module.exports={combine};
  if (typeof document === 'undefined') return;
  const auth=window.LanderWareAdminAuth;
  const root=document.getElementById('course-records'), list=document.getElementById('course-list');
  const input=document.getElementById('course-find'), status=document.getElementById('course-status');
  let rows=[],generation=0;
  function element(tag,text='',className='') {
    const el=document.createElement(tag);
    el.textContent=text;
    if(className) el.className=className;
    return el;
  }
  function clear() {
    ++generation;rows=[];input.value='';root.hidden=true;list.replaceChildren();
    status.textContent='Sign in to see course records.';
  }
  function money(amount,currency) {
    if(!Number.isSafeInteger(amount)||amount<0||!currency) return 'Price needs review';
    try {return new Intl.NumberFormat('en-US',{style:'currency',currency:currency.toUpperCase()}).format(amount/100)}
    catch {return 'Price needs review'}
  }
  function render() {
    if(!auth?.get()) return clear();
    const query=input.value.trim().toLowerCase();
    const filtered=rows.filter(r=>[r.id,r.course.course_key,r.course.name,r.course.course_family,r.checkoutName,...r.addons.map(a=>a.label)].join(' ').toLowerCase().includes(query));
    list.replaceChildren();
    const summary=element('p',`${filtered.length} of ${rows.length} records`,'dg-muted');
    summary.setAttribute('aria-live','polite');
    list.append(summary);
    for(const r of filtered) {
      const card=element('article','','dg-row');
      card.append(element('h2',r.course.name),element('p',[r.course.course_family,r.id&&'Checkout ID '+r.id,r.state].filter(Boolean).join(' · '),'dg-muted'));
      if(r.checkoutName&&r.checkoutName!==r.course.name) card.append(element('small','Checkout name: '+r.checkoutName));
      if(r.addons.length) {
        const options=element('ul');
        for(const a of r.addons) {
          const li=element('li');
          li.append(element('strong',a.label),element('span',a.state,'dg-tag'),element('small',[money(a.price,r.currency),a.group,a.key].filter(Boolean).join(' · ')));
          options.append(li);
        }
        card.append(options);
      }
      list.append(card);
    }
  }
  async function load() {
    clear();
    if(!auth) return;
    const stamp=generation;
    status.textContent='Loading course records…';
    try {
      const resp=await auth.fetch('https://wktwgcnwdvbebcobgyey.supabase.co/functions/v1/owner-dashboard?view=course-addons');
      const data=await resp.json();
      if(stamp!==generation||!auth.get()) return;
      if(!resp.ok||!Array.isArray(data.courses)||!Array.isArray(data.catalog)||!window.LanderWareCourseAddons) throw Error();
      rows=combine(data.courses,data.catalog,window.LanderWareCourseAddons.inspect);
      status.textContent='Loaded from the checkout catalog. “Shown at checkout” applies only when a session can open the form.';
      root.hidden=false;render();
    } catch {
      if(stamp===generation&&auth.get()) status.textContent='Could not load checkout add-ons. Reload to try again.';
    }
  }
  input.addEventListener('input',render);
  auth?.onLock(clear);
  window.addEventListener('admin-auth-refresh',load);
  window.addEventListener('pageshow',e=>{if(e.persisted) void load()});
  void load();
})();
