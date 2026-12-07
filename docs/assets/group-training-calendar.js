(function(root,factory){
  'use strict';
  const api=factory();
  if(typeof module==='object'&&module.exports)module.exports=api;
  else api.init(root.document,root.location,root.GroupCalendarPicker);
})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  const attributionKeys=['utm_source','utm_medium','utm_campaign','utm_content','utm_term','prospect_ref'];
  const coursePages={
    '#group-bls':['BLS course & individual schedule','/bls.html'],
    '#group-heartsaver':['First Aid, CPR & AED course','/courses/heartsaver-first-aid-cpr-aed.html'],
    '#group-family-cpr':['Family & Friends CPR course','/family-cpr.html'],
    '#group-arc':['Red Cross courses','/arc.html'],
    '#group-hsi':['HSI courses','/hsi.html'],
    '#group-acls':['ACLS course & individual schedule','/acls.html'],
    '#group-pals':['PALS course & individual schedule','/pals.html'],
  };
  function easternDay(now=new Date()){
    const parts=new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(now);
    const get=type=>parts.find(p=>p.type===type).value;
    return `${get('year')}-${get('month')}-${get('day')}`;
  }
  function dayRange(start){
    const days=new Map(),d=new Date(start+'T00:00:00Z');
    for(let n=0;n<=365;n++){days.set(d.toISOString().slice(0,10),true);d.setUTCDate(d.getUTCDate()+1);}
    return days;
  }
  function attributedLink(path,source){
    const url=new URL(path,source.origin);
    for(const key of attributionKeys)if(source.searchParams.has(key))url.searchParams.set(key,source.searchParams.get(key).slice(0,100));
    return url.pathname+url.search+url.hash;
  }
  function init(doc,location,picker){
    const form=doc?.querySelector('[data-group-request]');
    if(!form)return;
    const source=new URL(location.href),field=name=>form.elements.namedItem(name);
    for(const link of doc.querySelectorAll('a[href]')){
      const target=new URL(link.getAttribute('href'),source);
      if(target.origin===source.origin && ['/group-training.html','/bls-group/'].includes(target.pathname))link.href=attributedLink(target.pathname+target.search+target.hash,source);
    }
    const date=field('preferred_date'),time=field('preferred_time');
    if(!date||!time)return;
    const today=easternDay(),days=dayRange(today),last=[...days.keys()].at(-1);
    date.min=today;date.max=last;
    const initialDate=source.searchParams.get('preferred_date');
    if(days.has(initialDate))date.value=initialDate;
    const initialTime=source.searchParams.get('preferred_time')||'';
    if(/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(initialTime))time.value=initialTime;
    const host=form.querySelector('[data-group-preference-calendar]');
    const summary=doc.getElementById('group-preference-summary');
    let calendar;
    function update(){
      const chosen=days.has(date.value)?date.value:'';
      summary.textContent=chosen?`Requested preference: ${chosen}${time.value?' at '+time.value+' Eastern':''}. Availability still needs confirmation.`:'No date selected. You can still send your request.';
      calendar?.render({minDay:today,maxDay:last,selectedDay:chosen,selectedTime:'',days,starts:[]});
    }
    if(host&&picker)calendar=picker.mount(host,{mode:'preference',onDate:day=>{date.value=day;update();}});
    date.addEventListener('change',update);time.addEventListener('change',update);
    form.querySelector('[data-group-clear-date]')?.addEventListener('click',()=>{date.value='';time.value='';update();});
    function links(){
      const container=form.querySelector('[data-group-course-links]');
      if(!container)return;
      const family=form.querySelector('[data-group-family]')?.value||location.hash;
      const match=coursePages[family];
      container.replaceChildren();
      if(!match)return;
      const link=doc.createElement('a');link.textContent=match[0];link.href=attributedLink(match[1],source);
      container.append(link);
      if(family==='#group-bls'){
        const quote=doc.createElement('a');quote.textContent='BLS group quote & date options';quote.href=attributedLink('/bls-group/',source);
        container.append(' · ',quote);
      }
    }
    links();doc.defaultView?.addEventListener('hashchange',links);
    form.addEventListener('formdata',event=>{
      const chosen=days.has(date.value)?date.value:'';
      const timing=String(event.formData.get('preferred_times')||'').trim();
      const preference=chosen?`Preferred date: ${chosen}${time.value?' at '+time.value+' Eastern':''} (request only)`:(time.value?`Preferred time: ${time.value} Eastern; date to be discussed`:'');
      event.formData.set('preferred_times',[preference,timing].filter(Boolean).join('\n').slice(0,500));
      const tags=attributionKeys.filter(key=>source.searchParams.has(key)).map(key=>`${key}=${source.searchParams.get(key).replace(/[\r\n]/g,' ').slice(0,100)}`);
      if(tags.length){
        const comments=String(event.formData.get('comments')||'').trim();
        event.formData.set('comments',`Request source (URL tags, not verified booking attribution): ${tags.join('; ')}${comments?'\n\n'+comments:''}`.slice(0,2500));
      }
    });
    update();
  }
  return {easternDay,dayRange,attributedLink,init};
});
