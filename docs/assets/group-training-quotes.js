(() => {
  'use strict';
  // Public advisory estimates only. Never use this browser total for checkout or staffing.
  const extra = (label, amount, perPerson=false, selected=false) => ({label,amount,perPerson,selected});
  const variant = (name, base, rate, addons={}) => ({name,base,rate,addons});
  const blood = {bloodborne:extra('Bloodborne Pathogens',100)};
  const catalog = {
    '#group-heartsaver': {
      cpr:variant('AHA Heartsaver CPR/AED',350,30,blood),
      'fa-total':variant('AHA Heartsaver First Aid/CPR/AED (Total)',350,30,blood),
      'fa-basic':variant('AHA Heartsaver First Aid/CPR/AED (Basic)',350,30,blood),
      'fa-only':variant('AHA Heartsaver First Aid Only',350,30,blood),
    },
    '#group-family-cpr': {
      practice:variant('AHA Family & Friends CPR Group',350,0,{book:extra('Family & Friends book',4,true)}),
    },
    '#group-arc': {
      inperson:variant('American Red Cross BLS In-Person',350,35,{manual:extra('BLS participant manual',30,true,true)}),
      blended:variant('American Red Cross Blended BLS',250,35),
      challenge:variant('American Red Cross BLS Challenge',250,35),
    },
    '#group-hsi': {
      inperson:variant('HSI BLS In-Person',350,25,{manual:extra('BLS participant manual',20,true,true)}),
      blended:variant('HSI Blended BLS Skills',250,35,{firstaid:extra('Add First Aid at no additional cost',0)}),
      challenge:variant('HSI BLS Challenge',250,25),
    },
  };
  const money = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
  const safeCount = count => /^[1-9][0-9]{0,3}$|^10000$/.test(String(count)) ? Number(count) : null;
  const standardGroupMax = 15, splitGroupSize = 12;
  function estimate(course, count, selected) {
    if (!course) return null;
    const people = safeCount(count);
    if (people === null && (course.rate > 0 || Object.entries(course.addons).some(([key,a])=>a.perPerson&&selected.has(key)))) return null;
    const groups = people === null || people <= standardGroupMax ? 1 : Math.ceil(people/splitGroupSize);
    const rows = [[groups===1?'Group training fee':`Group training fee: ${groups} groups × ${money.format(course.base)}`,groups*course.base]];
    if (course.rate) rows.push([`Participants: ${people} × ${money.format(course.rate)}`,people*course.rate]);
    for (const [key,a] of Object.entries(course.addons)) {
      if (selected.has(key)) rows.push([a.perPerson ? `${a.label}: ${people} × ${money.format(a.amount)}` : a.label,a.amount*(a.perPerson?people:1)]);
    }
    return {rows,groups,total:rows.reduce((sum,row)=>sum+row[1],0)};
  }
  if (typeof module !== 'undefined' && module.exports) {module.exports={catalog,estimate};return;}
  const form = document.querySelector('[data-group-request]');
  const panel = form?.querySelector('[data-group-price-options]');
  if (!panel) return;
  const field = name => form.elements.namedItem(name);
  const select = panel.querySelector('[data-group-quote-variant]');
  const addons = panel.querySelector('[data-group-quote-addons]');
  const lines = panel.querySelector('[data-group-quote-lines]');
  const total = panel.querySelector('[data-group-quote-total]');
  const actions = panel.querySelector('[data-group-quote-actions]');
  const large = panel.querySelector('[data-group-quote-large]');
  const split = panel.querySelector('[data-group-quote-split]');
  const layout = panel.querySelector('[data-group-quote-layout]');
  const dates = form.querySelector('[data-group-date-selector]');
  let current = null, quote = null, familyHash = location.hash;
  function exportQuote(print) {
    if (!quote || !current || !window.GroupQuoteDocument) return;
    const count = safeCount(field('headcount').value);
    const lines = [current.name,`Prepared: ${window.GroupQuoteDocument.easternDate(Date.now())}`,
      count===null?'Participant count: to be confirmed':`Participants: ${count}`,
      ...quote.rows.map(([label,amount])=>label+': '+money.format(amount)),
      (quote.groups>1?'Split-group estimated total: ':'Estimated total: ')+money.format(quote.total),
      ...(quote.groups>1?['Split-group pricing uses up to 12 people per group.','One combined class with additional instructors requires separate pricing.']:[])];
    if (print) window.GroupQuoteDocument.print(lines);
    else window.GroupQuoteDocument.download(lines);
  }
  actions?.querySelector('[data-group-print-quote]')?.addEventListener('click',()=>exportQuote(true));
  actions?.querySelector('[data-group-download-quote]')?.addEventListener('click',()=>exportQuote(false));
  const node = (tag, text) => {const el=document.createElement(tag);el.textContent=text;return el;};
  function showQuote() {
    const checked = new Set([...addons.querySelectorAll('input:checked')].map(el=>el.value));
    quote = estimate(current,field('headcount').value,checked);
    lines.replaceChildren(...(quote?.rows||[]).flatMap(([label,amt])=>[node('dt',label),node('dd',money.format(amt))]));
    if (actions) actions.hidden = !quote;
    const multiple = (quote?.groups||0)>1;
    if (large) large.hidden = !multiple;
    if (split && multiple) split.textContent = `This estimate covers ${quote.groups} groups, with up to 12 per group.`;
    total.textContent = quote ? (multiple?'Split-group estimated total: ':'Estimated total: ')+money.format(quote.total) : 'Enter your headcount to see a total.';
  }
  function showVariant(family) {
    current = family[select.value];
    field('program').value = current.name;
    addons.replaceChildren(...Object.entries(current.addons).map(([key,a])=>{
      const wrapper=node('label',''), input=node('input','');
      input.type='checkbox';input.value=key;input.checked=a.selected;
      wrapper.append(input,' '+a.label+(a.amount ? ' (+'+money.format(a.amount)+(a.perPerson?' per person':'')+')' : ''));
      return wrapper;
    }));
    showQuote();
  }
  function showFamily() {
    if (location.hash === '#group-preferred-date') return;
    familyHash = form.querySelector('[data-group-family]')?.value || location.hash;
    const family = Object.hasOwn(catalog,familyHash) ? catalog[familyHash] : null;
    panel.hidden = !family;
    field('program').readOnly = Boolean(family);
    current = quote = null;
    if (layout) layout.value = 'split';
    const custom = form.querySelector('[data-group-custom-quote]');
    if (custom) custom.hidden = Boolean(family);
    if (!family) return;
    if (dates) dates.open = true;
    select.replaceChildren(...Object.entries(family).map(([key,v])=>{const option=node('option',v.name);option.value=key;return option;}));
    if (familyHash === '#group-heartsaver') select.value='fa-total';
    showVariant(family);
  }
  select.addEventListener('change',()=>{if(!panel.hidden)showVariant(catalog[familyHash]);});
  addons.addEventListener('change',showQuote);
  field('headcount').addEventListener('input',()=>{if(!panel.hidden)showQuote();});
  form.addEventListener('formdata',event=>{
    if (panel.hidden || !current) return;
    const chosen=[...addons.querySelectorAll('input:checked')].map(el=>current.addons[el.value]?.label).filter(Boolean);
    const plan=quote?.groups>1 ? (layout?.value==='instructor'
      ? 'Requested plan: one combined class with additional instructors; please provide a custom quote.'
      : 'Requested plan: split into '+quote.groups+' groups (up to 12 per group).') : '';
    const summary=[plan,chosen.length?'Selected options: '+chosen.join('; '):'',quote?(quote.groups>1?'Website split-group estimate (not a confirmed price): ':'Website estimate (not a confirmed price): ')+money.format(quote.total):''].filter(Boolean).join('\n');
    if (summary) {
      const existing=String(event.formData.get('comments')||'').trim();
      event.formData.set('comments',summary+(existing?'\n\n'+existing:''));
    }
  });
  showFamily();
  window.addEventListener('hashchange',showFamily);
})();
